// Isolated extension world. Re-injection must preserve the open draft's identity.
(() => {
  "use strict";
  if (typeof globalThis.taraMail === "function") return;
  const drafts = new WeakMap(), threads = new WeakMap();
  let busy = false;
  const all = (el, selector) => Array.from(el.querySelectorAll(selector));
  const visible = el => el && el.isConnected && el.getClientRects().length &&
    el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
  const guard = (ok, message) => { if (!ok) throw new Error(message); };
  const one = (items, message) => { guard(items.length === 1, message); return items[0]; };
  const clean = text => text.replace(/\r\n?/g, "\n");
  const foreground = () => guard(window === top && location.origin === "https://mail.google.com" &&
    document.visibilityState === "visible" && document.hasFocus(), "Keep Gmail in the foreground.");
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  async function waitFor(check, timeout, message) {
    const end = performance.now() + timeout;
    do {
      foreground();
      const result = check();
      if (result) return result;
      await pause(180);
    } while (performance.now() < end);
    throw new Error(message);
  }
  function button(el, name) {
    return one(all(el, 'button,[role="button"]').filter(b => visible(b) &&
      b.innerText.trim() === name && !b.disabled && b.getAttribute("aria-disabled") !== "true"),
    "Could not identify a unique enabled " + name + " button.");
  }
  function form() {
    const subject = one(all(document, 'input[name="subjectbox"]'), "Keep exactly one new compose window open.");
    const dialog = subject.closest('[role="dialog"]');
    guard(visible(dialog) && visible(subject), "Expand the compose window.");
    const body = one(all(dialog, '[contenteditable="true"][role="textbox"][aria-label="Message Body" i]'),
      "Could not verify the message editor.");
    const to = one(all(dialog, 'input[aria-label="To recipients" i],textarea[name="to"],input[name="to"]:not([type="hidden"])'),
      "Could not verify the To field.");
    guard(visible(body) && !subject.disabled && !to.disabled, "The draft is not editable.");
    return {dialog, subject, body, to};
  }
  const markers = '.dL,[data-attachment-id],[data-attachment-name],a[download],a[href*="view=att"],' +
    '[aria-label^="Remove attachment" i],[data-tooltip^="Remove attachment" i]';
  function checkFiles(dialog, names, previous) {
    guard(!dialog.querySelector('[role="progressbar"],progress,[aria-busy="true"],[aria-label*="uploading" i]'),
      "An upload or another draft change is pending.");
    const cards = all(dialog, '.dL,[data-attachment-id],[data-attachment-name]')
      .filter(c => !c.parentElement.closest('.dL,[data-attachment-id],[data-attachment-name]'));
    guard(cards.length === names.length && all(dialog, markers).every(el => cards.some(c => c.contains(el))),
      "The attachment list cannot be verified.");
    const actual = cards.map(c => {
      const link = one(all(c, "a[href]").filter(visible), "Attachment upload is unverified.");
      guard(visible(c) && !c.querySelector('[role="alert"]'), "Attachment status is unclear.");
      return c.getAttribute("data-attachment-name") || link.getAttribute("download") ||
        link.getAttribute("title") || link.innerText.trim();
    });
    guard(new Set(names).size === names.length && names.every(name => actual.includes(name)) &&
      (!previous || previous.length === cards.length && previous.every(c => cards.includes(c))),
    "Attachments changed or are still uploading.");
    return cards;
  }
  function checkText(f, expected) {
    const {dialog, to, subject, body} = f;
    const chips = all(dialog, '[email],[data-hovercard-id],[data-email]')
      .filter(el => !body.contains(el) && !el.parentElement.closest('[email],[data-hovercard-id],[data-email]'));
    const extra = 'input[name="cc" i],textarea[name="cc" i],input[name="bcc" i],textarea[name="bcc" i],' +
      'input[aria-label="Cc recipients" i],input[aria-label="Bcc recipients" i]';
    guard(!all(dialog, extra).some(el => visible(el) || el.value) && !to.value.trim(),
      "Remove CC, BCC and any unfinished recipient.");
    const row = to.closest('tr,[role="row"],.aoD') || to.parentElement;
    const hidden = all(dialog, 'input[type="hidden"][name="to" i]').filter(el => el.value);
    const address = expected?.to;
    const chip = chips[0];
    guard(chips.length === (expected ? 1 : 0) && (!expected || row.contains(chip) &&
      (chip.getAttribute("email") || chip.getAttribute("data-hovercard-id") || chip.getAttribute("data-email")) === address) &&
      hidden.length <= (expected ? 1 : 0) && hidden.every(el => el.value === address),
    "Could not verify exactly one intended recipient in To.");
    guard(!body.querySelector('a,img,blockquote,table,iframe,object,.gmail_signature,[hidden],[aria-hidden="true"]') &&
      all(body, "*").every(el => /^(BR|DIV|SPAN)$/.test(el.tagName)) &&
      subject.value === (expected?.subject || "") &&
      (expected?.body ? clean(body.innerText) === expected.body &&
        body.textContent.replace(/[\r\n]/g, "") === expected.body.replace(/\n/g, "") :
        !body.textContent && !body.innerText.trim()), "Draft text changed or contains unsupported formatting.");
  }
  function setText(el, value) {
    el.focus();
    if (el.isContentEditable) el.innerText = value;
    else el.value = value;
    el.dispatchEvent(new InputEvent("input", {bubbles:true, inputType:"insertText", data:value}));
  }
  function review() {
    const rows = [];
    for (const row of all(document, '[role="main"] tr.zA').filter(visible)) {
      const subject = row.querySelector(".bog"), sender = row.querySelector(".yW [email]");
      const rect = row.getBoundingClientRect();
      if (!visible(sender) || !visible(subject) || rect.bottom <= 0 || rect.top >= innerHeight) continue;
      const id = threads.get(row) || crypto.randomUUID();
      threads.set(row, id);
      rows.push({id, sender:sender.getAttribute("email"), subject:subject.innerText.trim(),
        unread:row.classList.contains("zE")});
    }
    return {ok:true, rows, message:"Read " + rows.length + " visible thread headers."};
  }
  function sentNotice() {
    return all(document, '[role="alert"],[role="status"]').some(el => visible(el) &&
      /^Message sent\.?($|\s)/i.test(el.innerText.trim()));
  }
  async function handle(op) {
    foreground();
    guard(op && typeof op === "object", "Missing Gmail request.");
    if (op.action === "review") return review();
    if (op.action === "trash") throw new Error("Trash is disabled. Review and move messages in Gmail.");
    if (op.action === "compose") {
      guard(!document.querySelector('input[name="subjectbox"]'), "Close all existing drafts first.");
      button(document, "Compose").click();
      await waitFor(() => all(document, 'input[name="subjectbox"]').some(visible), 5000,
        "Compose did not open. Check Gmail.");
      const f = form();
      checkText(f, null);
      checkFiles(f.dialog, []);
      const draftId = crypto.randomUUID();
      drafts.set(f.dialog, {...f, draftId, path:location.pathname, cards:[], filled:false, sealed:false});
      return {ok:true, draftId, message:"Opened a blank draft."};
    }
    const f = form(), state = drafts.get(f.dialog);
    function current() {
      foreground();
      const live = form();
      guard(state && state.draftId === op.expectedId && state.path === location.pathname &&
        !state.sealed && Object.keys(live).every(key => live[key] === state[key]),
      "This is not the original available draft. Check Gmail manually.");
    }
    current();
    const draftId = state.draftId;
    const {to, subject, body} = op;
    guard(typeof to === "string" && /^[^\s<>,;@]+@[^\s<>,;@]+\.[^\s<>,;@]+$/.test(to) &&
      typeof subject === "string" && subject.trim() && !/[\r\n]/.test(subject) &&
      typeof body === "string" && body.trim(), "One email address, subject and plain text body are required.");
    const expected = {to, subject, body:clean(body)};
    const files = op.attachments ?? [];
    guard(Array.isArray(files), "Invalid attachment list.");
    const names = files.map(file => typeof file === "string" ? file : file?.name);
    guard(names.every(n => typeof n === "string" && n.trim() && !/[\\/\x00-\x1f]/.test(n)) &&
      new Set(names).size === names.length, "Invalid or duplicate attachment name.");
    if (op.action === "fill") {
      guard(!state.filled && visible(f.to), "This draft is already filled or the To field is hidden.");
      checkText(f, null);
      checkFiles(f.dialog, []);
      setText(f.to, to);
      f.to.dispatchEvent(new KeyboardEvent("keydown", {key:"Enter",code:"Enter",keyCode:13,which:13,bubbles:true}));
      await pause(350);
      current();
      checkText(f, {to,subject:"",body:""});
      checkFiles(f.dialog, []);
      setText(f.subject, subject);
      current();
      checkText(f, {to,subject,body:""});
      setText(f.body, expected.body);
      await pause(350);
      current();
      checkText(f, expected);
      checkFiles(f.dialog, []);
      state.filled = true;
      return {ok:true,draftId,message:"Filled and checked the unsent draft."};
    }
    guard(state.filled, "Fill a new draft first.");
    checkText(f, expected);
    if (op.action === "attach") {
      guard(op.approved === true && files.length && !state.uploaded, "File upload needs separate approval.");
      checkFiles(f.dialog, [], state.cards);
      const input = one(all(f.dialog, 'input[type="file"]:not([disabled]):not([webkitdirectory])'),
        "No unique file picker belongs to this draft.");
      guard(!input.files.length && (input.multiple || files.length === 1), "File picker unavailable.");
      const transfer = new DataTransfer();
      for (const file of files) {
        guard(typeof file?.base64 === "string", "Missing attachment bytes.");
        const bytes = Uint8Array.from(atob(file.base64), c => c.charCodeAt(0));
        transfer.items.add(new File([bytes],file.name,{type:file.type || "application/octet-stream"}));
      }
      current();
      checkText(f, expected);
      state.uploaded = true;
      input.files = transfer.files;
      input.dispatchEvent(new Event("change", {bubbles:true}));
      state.cards = await waitFor(() => {
        current();
        checkText(f, expected);
        try { return checkFiles(f.dialog, names); } catch { return null; }
      }, 30000, "Could not verify upload. Check Gmail manually before continuing.");
      return {ok:true,draftId,message:"Verified the attachment names in the draft."};
    }
    guard(!state.uploaded || state.cards.length, "Unverified upload. Review this draft manually.");
    checkFiles(f.dialog, names, state.cards);
    if (op.action === "inspect") return {ok:true,draftId,message:"Draft matches the supplied details."};
    guard(op.action === "send" && op.approved === true, "Sending needs separate approval.");
    guard(!sentNotice(), "Wait for the previous sent notice to close.");
    const send = button(f.dialog, "Send");
    current();
    checkText(f, expected);
    checkFiles(f.dialog, names, state.cards);
    state.sealed = true;
    send.click();
    try {
      await waitFor(() => !visible(f.dialog) && sentNotice(), 10000, "Unconfirmed");
    } catch {
      throw new Error("Send was clicked once. Delivery is unconfirmed. Check Sent and do not retry automatically.");
    }
    return {ok:true,draftId,message:"Gmail displayed a sent confirmation."};
  }
  globalThis.taraMail = async op => {
    if (busy) return {ok:false,message:"A Gmail action is already running."};
    busy = true;
    try { return await handle(op); }
    catch (error) {
      return {ok:false,message:error?.constructor === Error ? error.message : "Gmail could not verify the operation."};
    } finally { busy = false; }
  };
})();
