"""Tara's Windows panel. All methods should be called from Tk's main thread."""

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk


PAPER, WHITE, LINE = "#F7F8FB", "#FFFFFF", "#DEE2EA"
INK, MUTED, IRIS, DEEP = "#1D2537", "#535F76", "#5041C9", "#382AA5"
LILAC, GREEN, RED = "#EEECFF", "#086758", "#AD302E"


class Panel:
    def __init__(self, root, on_request, on_voice, on_stop, on_decision, on_close):
        self.root = root
        self._request, self._mic = on_request, on_voice
        self._abort, self._answer = on_stop, on_decision
        self._waiting = False
        self._last = None
        self._state = "off"
        self._mode = tk.StringVar(root, value="act")
        scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self.px = p = lambda n: max(1, round(n * scale))
        self.body = tkfont.Font(root=root, family="Segoe UI", size=11)
        self.strong = tkfont.Font(root=root, family="Segoe UI", size=10, weight="bold")
        self.small = tkfont.Font(root=root, family="Segoe UI", size=10)
        self.title = tkfont.Font(root=root, family="Segoe UI", size=19, weight="bold")
        self.subhead = tkfont.Font(root=root, family="Segoe UI", size=13, weight="bold")
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        width, height = min(p(510), sw - p(24)), min(p(690), sh - p(86))
        self.compact = height < p(590)
        self.pad = gap = p(12 if self.compact else 18)
        root.title("Tara")
        root.configure(bg=PAPER)
        root.geometry(f"{width}x{height}")
        root.minsize(min(width, p(438)), min(height, p(552)))
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(2, weight=1)

        header = tk.Frame(root, bg=PAPER)
        header.grid(row=0, sticky="ew", padx=gap, pady=(gap, p(10)))
        logo = tk.Canvas(header, width=p(38), height=p(38), bg=PAPER, highlightthickness=0)
        logo.pack(side="left", padx=(0, p(9)))
        self._logo(logo)
        tk.Label(header, text="Tara", bg=PAPER, fg=INK, font=self.title).pack(side="left")
        self._button(header, "Stop  ·  Esc", self._stop, "#FDE8E6", RED, "#FBD5D1").pack(side="right")

        self.banner = tk.Frame(root, bg=LILAC)
        self.banner.grid(row=1, sticky="ew", padx=gap, pady=(0, p(10)))
        self.banner.columnconfigure(1, weight=1)
        self.orb = tk.Canvas(self.banner, width=p(44), height=p(44), highlightthickness=0)
        self.orb.grid(row=0, column=0, rowspan=2, padx=(p(11), p(9)), pady=p(9))
        self.mic_title = tk.Label(self.banner, font=self.strong, anchor="w", fg=INK, bd=0)
        self.mic_title.grid(row=0, column=1, sticky="sw")
        self.mic_hint = tk.Label(self.banner, font=self.small, anchor="w", fg=MUTED, bd=0)
        self.mic_hint.grid(row=1, column=1, sticky="nw")
        self.toggle = self._button(self.banner, "Enable voice", self._toggle, IRIS, WHITE, DEEP)
        self.toggle.grid(row=0, column=2, rowspan=2, padx=p(10))

        surface = self._surface(root)
        surface.grid(row=2, padx=gap, sticky="nsew")
        surface.rowconfigure(0, weight=1)
        surface.columnconfigure(0, weight=1)
        self.history = self._viewer(surface, WHITE, self.body, 1, p(14))
        self.history.tag_configure("body", foreground=INK, spacing3=p(5))
        self.history.tag_configure("note", foreground=MUTED, font=self.small, spacing3=p(4))
        self.history.tag_configure("warning", foreground="#8D4518", spacing3=p(5))
        self.labels = {
            "user": ("You", IRIS), "reply": ("Tara", GREEN),
            "plan": ("Plan", IRIS), "error": ("Needs attention", RED),
            "progress": ("Working", MUTED), "status": ("Status", MUTED),
            "confirm": ("Action to review", "#8D4518"),
        }
        for kind, (_, color) in self.labels.items():
            self.history.tag_configure(kind, font=self.strong, foreground=color,
                                       spacing1=p(7), spacing3=p(2))
        self.welcome = tk.Frame(surface, bg=WHITE)
        tk.Label(self.welcome, text="What would you like to do?", font=self.subhead,
                 fg=INK, bg=WHITE).pack()
        self.welcome_note = tk.Label(self.welcome, font=self.small, bg=WHITE, fg=MUTED)
        self.welcome_note.pack(pady=(p(4), 0))
        self.welcome.place(relx=.5, rely=.5, anchor="center")

        self.review = tk.Frame(root, bg="#FFF6E5", highlightthickness=1,
                               highlightbackground="#E9CD9E")
        self.review.columnconfigure(0, weight=1)
        tk.Label(self.review, text="Allow this action?", bg="#FFF6E5", fg="#78400A",
                 font=self.strong).grid(row=0, column=0, sticky="w", padx=p(12), pady=(p(7), 0))
        detail = tk.Frame(self.review, bg="#FFF6E5")
        detail.grid(row=1, column=0, sticky="ew")
        detail.columnconfigure(0, weight=1)
        self.question = self._viewer(detail, "#FFF6E5", self.small, 3, p(12))
        choices = tk.Frame(self.review, bg="#FFF6E5")
        choices.grid(row=2, column=0, sticky="e", padx=p(10), pady=(0, p(8)))
        self.cancel = self._button(choices, "Cancel", lambda: self._decide(False), WHITE, INK, LILAC)
        self.cancel.pack(side="left", padx=(0, p(8)))
        self._button(choices, "Allow once", lambda: self._decide(True), IRIS, WHITE, DEEP).pack(side="left")

        tools = tk.Frame(root, bg=PAPER)
        tools.grid(row=4, sticky="ew", padx=gap, pady=p(8))
        self.modes = []
        for key, label in (("act", "Act"), ("guide", "Guide")):
            b = tk.Radiobutton(tools, text=label, value=key, variable=self._mode, bg=WHITE,
                               indicatoron=False, relief="flat", offrelief="flat", bd=0,
                               font=self.strong, selectcolor=LILAC, activebackground=LILAC,
                               takefocus=True, highlightthickness=1, highlightbackground=LINE,
                               highlightcolor=IRIS, cursor="hand2", padx=p(11), pady=p(4),
                               command=self._mode_changed)
            b.pack(side="left")
            self.modes.append(b)
        self.mode_note = tk.Label(tools, font=self.small, fg=MUTED, bg=PAPER)
        self.mode_note.pack(side="right")
        self._mode_changed()

        self.composer = self._surface(root)
        self.composer.grid(row=5, sticky="ew", padx=gap, pady=(0, gap))
        self.composer.columnconfigure(0, weight=1)
        self.entry = tk.Text(self.composer, height=2, width=1, wrap="word", font=self.body,
                             fg=INK, bg=WHITE, insertbackground=IRIS, insertwidth=2,
                             undo=True, bd=0, highlightthickness=0, padx=p(10), pady=p(8))
        self.entry.grid(row=0, column=0, sticky="ew")
        self.send = self._button(self.composer, "Send", self._submit, IRIS, WHITE, DEEP)
        self.send.grid(row=0, column=1, padx=(0, p(9)))
        self.entry.bind("<Return>", self._enter)
        self.entry.bind("<KP_Enter>", self._enter)
        self.entry.bind("<Tab>", lambda e: self._tab(e, False))
        self.entry.bind("<Shift-Tab>", lambda e: self._tab(e, True))
        self.entry.bind("<FocusIn>", lambda e: self.composer.configure(highlightbackground=IRIS))
        self.entry.bind("<FocusOut>", lambda e: self.composer.configure(highlightbackground=LINE))
        root.bind("<Escape>", self._stop)
        root.protocol("WM_DELETE_WINDOW", on_close)
        self.voice("off")
        self.entry.focus_set()

    @staticmethod
    def _surface(parent):
        return tk.Frame(parent, bg=WHITE, highlightthickness=1, highlightbackground=LINE)

    def _button(self, parent, text, action, bg, fg, hover):
        b = tk.Button(parent, text=text, command=action, font=self.strong, fg=fg, bg=bg,
                      activebackground=hover, activeforeground=fg, relief="flat", bd=0,
                      highlightthickness=1, highlightcolor=INK, highlightbackground=parent["bg"],
                      takefocus=True, cursor="hand2", padx=self.px(10), pady=self.px(6))
        b.bind("<Return>", lambda e: (b.invoke(), "break")[1])
        b.bind("<Enter>", lambda e: b.configure(bg=hover))
        b.bind("<Leave>", lambda e: b.configure(bg=bg))
        return b

    def _viewer(self, parent, bg, font, height, margin):
        scroll = ttk.Scrollbar(parent, orient="vertical")
        box = tk.Text(parent, height=height, width=1, wrap="word", state="disabled",
                      font=font, fg=INK, bg=bg, relief="flat", bd=0, padx=margin,
                      pady=self.px(6), highlightthickness=0, spacing2=self.px(2),
                      selectbackground="#D9D4FD", selectforeground=INK, takefocus=True)
        def scrolling(first, last):
            if float(first) > 0 or float(last) < 1:
                scroll.grid(row=0, column=1, sticky="ns")
            else:
                scroll.grid_remove()
            scroll.set(first, last)
        scroll.configure(command=box.yview)
        box.configure(yscrollcommand=scrolling)
        box.grid(row=0, column=0, sticky="nsew")
        return box

    def _logo(self, c):
        s = self.px(38) / 38
        c.create_oval(s, s, 37*s, 37*s, fill=IRIS, outline="")
        for x, y, r, color in ((17, 20, 12, WHITE), (27, 11, 4, "#BEB7FF")):
            points = [(0,-1),(.16,-.24),(1,0),(.16,.24),(0,1),(-.16,.24),(-1,0),(-.16,-.24)]
            c.create_polygon(*[v*s for dx, dy in points for v in (x+dx*r, y+dy*r)],
                             fill=color, outline="")

    def mode(self):
        return self._mode.get()

    def _mode_changed(self):
        act = self.mode() == "act"
        self.modes[0].configure(fg=DEEP if act else MUTED)
        self.modes[1].configure(fg=MUTED if act else DEEP)
        self.mode_note.configure(text="Take action in apps" if act else "Explain steps only")
        self.welcome_note.configure(text="Speak or type a request." if act else "Ask for step-by-step guidance.")

    def voice(self, state):
        title, hint, button, bg, color = {
            "off": ("Microphone off", "Turn on voice to speak.", "Enable voice", LILAC, IRIS),
            "starting": ("Starting voice", "Preparing the microphone.", "Cancel", LILAC, IRIS),
            "standby": ("Voice ready", "Say “Hey Tara” to begin.", "Mute", "#E0F6EF", GREEN),
            "listening": ("Listening", "Speak now or give a follow-up.", "Mute", "#E0F6EF", GREEN),
        }[state]
        self._state = state
        self.banner.configure(bg=bg)
        self.mic_title.configure(text=title, bg=bg, fg=color)
        self.mic_hint.configure(text=hint, bg=bg)
        self.toggle.configure(text=button, highlightbackground=bg)
        c = self.orb
        c.delete("all")
        c.configure(bg=bg)
        s = self.px(44) / 44
        c.create_oval(1*s, 1*s, 43*s, 43*s, fill=WHITE, outline="")
        heights = (3, 7, 12, 8, 4) if state == "listening" else (2, 5, 8, 5, 2)
        for i, h in enumerate(heights):
            x = (10 + 6*i)*s
            c.create_line(x, (22-h)*s, x, (22+h)*s, fill=color, width=3*s, capstyle="round")

    def show(self, kind, message):
        if kind == "dismiss":
            self._dismiss()
            return
        if kind not in self.labels:
            kind = "status"
        text = str(message).strip()
        if not text:
            return
        self.welcome.place_forget()
        box = self.history
        follow = box.yview()[1] >= .985 or kind in ("confirm", "user")
        box.configure(state="normal")
        if self._last == kind == "progress":
            box.delete("progress_start", "end-1c")
        if kind == "progress":
            box.mark_set("progress_start", "end-1c")
            box.mark_gravity("progress_start", "left")
        style = "note" if kind in ("status", "progress") else "warning" if kind == "confirm" else "body"
        box.insert("end-1c", self.labels[kind][0] + "\n", kind)
        box.insert("end-1c", text + "\n", style)
        box.configure(state="disabled")
        if follow:
            box.see("end")
        self._last = kind
        if kind == "confirm":
            self._waiting = True
            self.question.configure(state="normal")
            self.question.delete("1.0", "end")
            self.question.insert("1.0", text)
            self.question.configure(state="disabled")
            self.question.yview_moveto(0)
            for widget in (self.send, self.entry, *self.modes):
                widget.configure(state="disabled")
            self.review.grid(row=3, column=0, sticky="ew", padx=self.pad, pady=(self.px(8), 0))
            self.cancel.focus_set()

    def _dismiss(self):
        if self._waiting:
            self._waiting = False
            self.review.grid_remove()
            for widget in (self.send, self.entry, *self.modes):
                widget.configure(state="normal")
            self.entry.focus_set()

    def _decide(self, approved):
        if self._waiting:
            self._dismiss()
            self._answer(approved)

    def _toggle(self):
        self._mic(self._state == "off")

    def _stop(self, event=None):
        self._dismiss()
        self._abort()
        return "break"

    def _submit(self):
        text = self.entry.get("1.0", "end-1c").strip()
        if text and not self._waiting:
            self.entry.delete("1.0", "end")
            self.entry.edit_reset()
            self.entry.focus_set()
            self._request(text, self.mode())

    def _enter(self, event):
        if event.state & 1:
            self.entry.insert("insert", "\n")
        else:
            self._submit()
        return "break"

    @staticmethod
    def _tab(event, reverse):
        widget = event.widget
        (widget.tk_focusPrev() if reverse else widget.tk_focusNext()).focus_set()
        return "break"
