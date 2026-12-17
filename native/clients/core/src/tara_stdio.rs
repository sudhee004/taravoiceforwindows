//! Opt-in, one-task pipe for Tara's trusted local UI. Only a user decision
//! on stdin can authorize the current prompt; model output is never input.
use std::io::{self, BufRead, Read, Write};
use std::sync::mpsc::{Receiver, TryRecvError, sync_channel};
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::json;

use crate::backend::Backends;
use crate::fakes;
use crate::lines::{self, Line};
use crate::privacy::{CaptureScope, TargetBinding, private_display};
use crate::protocol::{BrainEvent, ConfirmReply, ConfirmRequest, Mode, WireCommand};
use crate::runner::{Args, FAKE_TARGET, RunHooks, parse_args};
use crate::session::{Client, ClientConfig};
use crate::transport::{WsTransport, loopback_addr};

const STOP: &str = "Stopped by the user.";
const TIMEOUT: &str = "Approval timed out. No permission was granted.";
const CLOSED: &str = "The control channel closed or sent an invalid decision.";
const DECLINED: &str = "Permission declined.";
const WRONG_TARGET: &str = "The selected app instance changed. Select it again.";
const POLL: Duration = Duration::from_millis(50);

fn output(value: serde_json::Value) -> Result<(), String> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}").and_then(|_| out.flush()).map_err(|_| CLOSED.to_string())
}

fn event(kind: &str, message: &str) -> Result<(), String> {
    output(json!({"event":kind, "message":message}))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Response {
    id: Option<String>,
    approved: Option<bool>,
    stop: Option<bool>,
}

fn read_responses() -> Receiver<Response> {
    let (tx, rx) = sync_channel(2);
    std::thread::spawn(move || {
        let mut input = io::stdin().lock();
        loop {
            let mut line = String::new();
            if input.by_ref().take(4096).read_line(&mut line).is_err() || !line.ends_with('\n') {
                return;
            }
            let Ok(reply) = serde_json::from_str::<Response>(&line) else { return };
            if tx.send(reply).is_err() {
                return;
            }
        }
    });
    rx
}

enum Question {
    Capture,
    Safety(String),
    Action(Box<WireCommand>, serde_json::Value),
}

struct Prompt {
    id: String,
    question: Question,
    deadline: Instant,
    approved: bool,
}

pub(crate) struct Bridge {
    rx: Receiver<Response>,
    pending: Option<Prompt>,
    target: String,
    deadline: Instant,
    pub(crate) active: bool,
}

impl Bridge {
    fn ask(&mut self, question: Question, message: &str, limit: Duration) -> Result<(), String> {
        if self.pending.is_some() || limit.is_zero() || message.trim().is_empty() {
            return Err("Conflicting or invalid approval request.".into());
        }
        let kind = match &question {
            Question::Capture => "capture",
            Question::Safety(_) => "safety",
            Question::Action(_, _) => "action",
        };
        // Opaque per-prompt challenges also reject stale replies across restarts.
        use std::hash::{BuildHasher, RandomState};
        let id = format!("{:016x}", RandomState::new().hash_one(Instant::now()));
        let deadline = (Instant::now() + limit).min(self.deadline);
        let mut payload = json!({"event":"confirm", "kind":kind, "id":id, "message":message,
            "timeout_ms":deadline.saturating_duration_since(Instant::now()).as_millis()});
        if let Question::Action(_, details) = &question {
            for field in ["op", "target_name", "target_role", "key", "text"] {
                payload[field] = details[field].clone();
            }
        }
        output(payload)?;
        self.pending = Some(Prompt { id, question, deadline, approved: false });
        Ok(())
    }

    /// Nonblocking. Keep servicing Esc and updates while waiting. Unknown,
    /// duplicate, expired or unsolicited responses can never authorize input.
    fn poll(&mut self) -> Result<(), String> {
        if Instant::now() >= self.deadline {
            return Err("Task timed out.".into());
        }
        if self.pending.as_ref().is_some_and(|p| Instant::now() >= p.deadline) {
            return Err(TIMEOUT.into());
        }
        loop {
            match self.rx.try_recv() {
                Err(TryRecvError::Empty) => return Ok(()),
                Err(TryRecvError::Disconnected) => return Err(CLOSED.into()),
                Ok(r) if r.stop == Some(true) => return Err(STOP.into()),
                Ok(r) => {
                    let p = self.pending.as_mut().ok_or(CLOSED)?;
                    if r.stop.is_some() || p.approved || r.id.as_ref() != Some(&p.id) {
                        return Err(CLOSED.into());
                    }
                    match r.approved {
                        Some(true) => p.approved = true,
                        Some(false) => return Err(DECLINED.into()),
                        None => return Err(CLOSED.into()),
                    }
                }
            }
        }
    }

    pub(crate) fn safety_reply(&mut self, denied: bool) -> Option<ConfirmReply> {
        let prompt = self.pending.as_ref()?;
        if let Question::Safety(id) = &prompt.question
            && (denied || prompt.approved)
        {
            let confirm_id = id.clone();
            self.pending = None;
            return Some(ConfirmReply { confirm_id, approved: !denied });
        }
        None
    }

    pub(crate) fn check(&mut self) -> Result<Option<ConfirmReply>, String> {
        self.poll()?;
        Ok(self.safety_reply(false))
    }

    pub(crate) fn confirm(&mut self, r: &ConfirmRequest) -> Result<(), String> {
        if !r.countdown_s.is_finite() || r.countdown_s <= 0.5 || r.summary.trim().is_empty() {
            return Err("Invalid safety request.".into());
        }
        self.ask(
            Question::Safety(r.confirm_id.clone()),
            &format!("Safety review for {}: {}", self.target, r.summary),
            Duration::from_secs_f64(r.countdown_s.min(60.0) - 0.5),
        )
    }

    pub(crate) fn allow_action(
        &mut self, cmd: &WireCommand, line: &Line, role: &str, name: &str,
    ) -> Result<bool, String> {
        if let Some(p) = self.pending.as_ref() {
            if !matches!(&p.question, Question::Action(c, _) if **c == *cmd) {
                return Err("A different command replaced the requested action.".into());
            }
            if !p.approved {
                return Ok(false);
            }
            self.pending = None;
            return Ok(true);
        }
        let app = self.target.to_lowercase();
        let app = app.strip_suffix(".exe").unwrap_or(&app);
        let browser = matches!(app, "chrome" | "msedge" | "brave" | "firefox" | "opera" | "vivaldi");
        let editor = app == "notepad";
        let mut key = String::new();
        let mut text = "";
        let op = match line {
            Line::Press { keys } if browser => {
                key = keys.join("+");
                if !matches!(key.as_str(), "ctrl+tab" | "ctrl+shift+tab" | "ctrl+pgup" | "ctrl+pgdn") {
                    return Err("This keyboard action is outside Tara's approved navigation controls.".into());
                }
                "press"
            }
            Line::Scroll { .. } => "scroll",
            Line::Type { text: value } | Line::TypeElement { text: value, .. }
                if editor && !value.is_empty() && !value.chars().any(char::is_control) => {
                text = value;
                "type"
            }
            Line::PressElement { .. } if !name.trim().is_empty() && (role == "tab"
                || matches!(name.to_lowercase().as_str(), "settings" | "file" | "home" | "help" | "view")) => "click",
            _ => return Err("Unsupported background action. No input was posted.".into()),
        };
        let details = json!({"op":op, "key":key, "text":text, "target_role":role, "target_name":name});
        let element = if role.is_empty() { String::new() } else { format!(" ({role}: {name})") };
        self.ask(
            Question::Action(Box::new(cmd.clone()), details),
            &format!("Allow this action once in {}? {}{}", self.target, cmd.line, element),
            Duration::from_secs(20),
        )?;
        Ok(false)
    }

    pub(crate) fn observe(&self, e: &BrainEvent, mode: Mode) -> Result<(), String> {
        match e {
            BrainEvent::Commands(_) | BrainEvent::ConfirmRequest(_) | BrainEvent::AxQuery(_) if !self.active =>
                Err("Unexpected request before the task started.".into()),
            BrainEvent::Label(l) => {
                if self.pending.is_some() && matches!(l.label.as_str(), "Paused" | "Listening") {
                    return Err("The task ended during approval.".into());
                }
                event("progress", &l.label)
            }
            BrainEvent::Say(s) => event("reply", &s.text),
            BrainEvent::Error(e) => Err(format!("Planner error: {}", e.message)),
            BrainEvent::TaskUpdated(t) => {
                if self.pending.is_some() && matches!(t.state.as_str(), "done" | "stopped") {
                    return Err("The task ended during approval.".into());
                }
                event("progress", &format!("Task: {}", t.state))
            }
            BrainEvent::Commands(batch) => {
                // The planner sends exactly one command per request and gives
                // the client 30 s to acknowledge it. Never authorize a batch.
                if mode == Mode::Background && (batch.cmds.len() != 1 || self.pending.is_some()) {
                    return Err("Background control requires a single reviewed action.".into());
                }
                for cmd in &batch.cmds {
                    if let Ok(line) = lines::parse(&cmd.line)
                        && line.posts_input()
                    {
                        if mode == Mode::DryRun {
                            event("progress", &format!("Preview only: {}", cmd.line))?;
                        } else {
                            event("progress", &format!("Proposed action: {}", cmd.line))?;
                        }
                    }
                }
                Ok(())
            }
            _ => Ok(()),
        }
    }
}

fn request(args: &[String]) -> Result<(Args, u32), String> {
    let [flag, pid, rest @ ..] = args else { return Err("Expected --target-pid PID.".into()) };
    if flag != "--target-pid" { return Err("Expected --target-pid PID.".into()); }
    let pid = pid.parse::<u32>().ok().filter(|p| *p != 0).ok_or("Invalid target PID.")?;
    let a = parse_args(rest)?;
    let name = a.private.as_deref().ok_or("A private app is required.")?;
    if name.trim() != name || name.is_empty() || name.contains(['/', '\\', ':']) || name.chars().any(char::is_control) {
        return Err("Invalid private app name.".into());
    }
    if a.text.is_none() || !(1..=3600).contains(&a.seconds) {
        return Err("Provide --text and a timeout of 1 to 3600 seconds.".into());
    }
    // No name resolution or remote connections for this opt-in bridge.
    if !(a.brain.starts_with("ws://127.0.0.1:") || a.brain.starts_with("ws://[::1]:")) {
        return Err("A literal loopback endpoint is required.".into());
    }
    loopback_addr(&a.brain)?;
    Ok((a, pid))
}

type Prepare = fn(&Args, TargetBinding) -> Result<(Backends, RunHooks), String>;

fn run(args: &[String], find: fn(&str) -> Result<TargetBinding, String>, prepare: Prepare) -> Result<(), String> {
    let (a, pid) = request(args)?;
    let token = std::env::var("TARA_SESSION_TOKEN").ok();
    if !a.fake && token.as_deref().is_none_or(str::is_empty) {
        return Err("An authenticated local planner is required.".into());
    }
    let target = a.private.as_deref().ok_or(WRONG_TARGET)?;
    let binding = if a.fake { FAKE_TARGET } else { find(target)? };
    if binding.pid != pid { return Err(WRONG_TARGET.into()); }
    let mut ui = Bridge {
        rx: read_responses(),
        pending: None,
        target: target.to_owned(),
        deadline: Instant::now() + Duration::from_secs(a.seconds),
        active: false,
    };
    let sharing = if a.fake { "synthetic frames only" } else { "the app's visible windows and accessible controls" };
    let message = format!(
        "Allow this task to share {sharing} for {target} (PID {pid}) with the planner at {} in {} mode? \
         Stop with Tara or press Esc twice. Esc may not reach Tara in an administrator window.",
        a.brain, a.mode.as_str()
    );
    ui.ask(Question::Capture, &message, Duration::from_secs(60))?;
    loop {
        ui.poll()?;
        if ui.pending.as_ref().is_some_and(|p| p.approved) {
            ui.pending = None;
            break;
        }
        std::thread::sleep(POLL);
    }

    let (b, hooks) = if a.fake {
        (fakes::backends(Some(binding)).0, RunHooks::fake())
    } else {
        prepare(&a, binding)?
    };
    if hooks.target != binding || b.probe.start_time(pid) != Some(binding.start_time) {
        return Err(WRONG_TARGET.into());
    }
    let display = private_display(binding, &b.capture.displays(), &b.capture.windows()).ok_or(WRONG_TARGET)?;
    let mut cfg = ClientConfig::new("freefall-windows/0.1");
    cfg.mode = a.mode;
    cfg.scope = CaptureScope::Private { display, binding, name: target.into() };
    ui.poll()?;
    let transport = WsTransport::connect_with_token(&a.brain, Duration::from_secs(5), token.as_deref())?;
    let mut c = Client::new(cfg, transport, b);
    c.set_user_monitor(hooks.user_events);
    c.tara = Some(ui);
    c.poll_user()?;
    if c.stopped() { return Err(STOP.into()); }
    c.start(Duration::from_secs(5))?;
    c.poll_user()?;
    if c.stopped() { return Err(STOP.into()); }
    if !c.capture_once()? { return Err(WRONG_TARGET.into()); }
    c.poll_user()?;
    if c.stopped() { return Err(STOP.into()); }
    c.send_text(a.text.as_deref().ok_or("Missing request.")?)?;
    c.tara.as_mut().ok_or(CLOSED)?.active = true;
    event("progress", &format!("Reading {target} in {} mode.", a.mode.as_str()))?;

    let mut last_frame = Instant::now();
    let mut shown = 0;
    loop {
        c.poll_user()?;
        if c.stopped() { return Err(STOP.into()); }
        let update = c.pump(POLL)?;
        if c.stopped() { return Err(STOP.into()); }
        for r in &c.results[shown..] {
            if !r.ok {
                return Err(format!("Step refused: {}", r.error.as_deref().unwrap_or("unknown error")));
            }
            let via = r.observed.as_ref().and_then(|o| o["via"].as_str()).unwrap_or("noop");
            if via != "noop" {
                event("progress", &format!("Step acknowledged ({via})."))?;
            }
        }
        shown = c.results.len();
        if let Some(BrainEvent::TaskUpdated(t)) = update {
            match t.state.as_str() {
                "done" => return Ok(()),
                "stopped" => return Err("Planner stopped the task.".into()),
                _ => {}
            }
        }
        if last_frame.elapsed() >= Duration::from_secs(1) {
            c.poll_user()?;
            if c.stopped() { return Err(STOP.into()); }
            if !c.capture_once()? { return Err(WRONG_TARGET.into()); }
            last_frame = Instant::now();
        }
    }
}

pub fn main(args: &[String], find: fn(&str) -> Result<TargetBinding, String>, prepare: Prepare) -> i32 {
    let (kind, message, code) = match run(args, find, prepare) {
        Ok(()) => ("done", "Planner reported the task finished.".to_string(), 0),
        Err(e) if e == STOP || e == DECLINED => ("stopped", e, 1),
        Err(e) => ("error", e, 1),
    };
    let _ = event(kind, &message);
    code
}
