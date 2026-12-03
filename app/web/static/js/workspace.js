/* Workspace: the run list, the three views of a run, and the live event stream.
 *
 * The server owns the run. This page asks for a conversation's state, then follows
 * its event stream: a full `sync` first, then only what changed. Closing the tab does
 * not stop a run, and reopening it picks the run up again from the same `sync`.
 */
(function () {
  "use strict";
  const { api, h, formatSize, formatDuration, formatWhen } = window.RA;

  const $ = (id) => document.getElementById(id);
  const el = {
    workspace: $("workspace"), threadList: $("thread-list"), newTask: $("new-task"),
    title: $("run-title"), sub: $("run-sub"), monitor: $("monitor"), transcript: $("transcript"),
    approval: $("approval"), approvalText: $("approval-text"), approve: $("approve"), changes: $("request-changes"),
    prompt: $("prompt"), send: $("send"), stop: $("stop"), composer: $("composer"), note: $("composer-note"),
    fileList: $("file-list"), filesCount: $("files-count"), filter: $("file-filter"), preview: $("preview"),
    dropzone: $("dropzone"), input: $("file-input"), clear: $("clear-uploads"), pick: $("pick-files"), attach: $("attach"), attachments: $("attachments"),
    email: $("user-email"), signOut: $("sign-out"),
    toast: $("toast"), sidebarToggle: $("sidebar-toggle"),
  };

  const state = {
    threads: [], currentId: null, running: false, startedAt: null,
    entries: [], plan: null, files: [], approval: null,
    pending: new Set(), pendingFor: null, tab: "monitor", selectedFile: null, stream: null, streamFor: null,
  };

  // ---- Small helpers ------------------------------------------------------

  let toastTimer;
  function toast(text, kind) {
    el.toast.textContent = text;
    el.toast.dataset.kind = kind || "";
    el.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.toast.hidden = true; }, 5000);
  }

  function fail(error) { toast(error.message || String(error), "error"); }
  const current = () => state.threads.find((t) => t.id === state.currentId) || null;

  // ---- Threads ------------------------------------------------------------

  async function loadThreads() {
    state.threads = await api("/api/threads");
    renderThreads();
  }

  function renderThreads() {
    el.threadList.replaceChildren();
    if (!state.threads.length) {
      el.threadList.append(h("p", { class: "hint", style: "padding:var(--space-3)", text: "No runs yet. Start a new task." }));
      return;
    }
    for (const thread of state.threads) {
      const row = h("div", { class: "thread", role: "listitem", tabindex: "0", "aria-current": String(thread.id === state.currentId) }, [
        h("div", { style: "min-width:0" }, [
          h("div", { class: "thread-title", text: thread.title }),
          h("div", { class: "thread-meta", text: (thread.running ? "Running · " : "") + formatWhen(thread.updated_at) }),
        ]),
        h("button", {
          class: "thread-delete", type: "button", "aria-label": "Delete " + thread.title, text: "Delete",
          onclick: (event) => { event.stopPropagation(); removeThread(thread); },
        }),
      ]);
      row.addEventListener("click", () => openThread(thread.id));
      row.addEventListener("keydown", (event) => { if (event.key === "Enter") openThread(thread.id); });
      el.threadList.append(row);
    }
  }

  async function removeThread(thread) {
    if (!confirm("Delete “" + thread.title + "” and its files? This cannot be undone.")) return;
    try {
      await api("/api/threads/" + encodeURIComponent(thread.id), { method: "DELETE" });
      if (state.currentId === thread.id) { closeStream(); state.currentId = null; resetView(); }
      await loadThreads();
      if (!state.currentId && state.threads.length) openThread(state.threads[0].id);
    } catch (error) { fail(error); }
  }

  function resetView() {
    Object.assign(state, { entries: [], plan: null, files: [], approval: null, running: false, startedAt: null, selectedFile: null });
    history.replaceState(null, "", location.pathname);
    renderAll();
  }

  async function newTask() {
    closeStream();
    state.currentId = null;
    resetView();
    renderThreads();
    el.prompt.focus();
    el.workspace.dataset.sidebar = "closed";
  }

  async function openThread(id) {
    closeStream();
    state.currentId = id;
    el.workspace.dataset.sidebar = "closed";
    history.replaceState(null, "", "#" + encodeURIComponent(id));
    renderThreads();
    try {
      applySync(await api("/api/threads/" + encodeURIComponent(id)));
      if (state.running) openStream(id);
    } catch (error) {
      fail(error);
      state.currentId = null;
      resetView();
    }
  }

  // ---- Event stream -------------------------------------------------------

  function closeStream() {
    if (state.stream) state.stream.close();
    state.stream = null;
    state.streamFor = null;
  }

  function openStream(id) {
    closeStream();
    const source = new EventSource("/api/threads/" + encodeURIComponent(id) + "/events");
    state.stream = source;
    state.streamFor = id;
    source.onmessage = (message) => {
      if (state.streamFor !== id) return;
      const event = JSON.parse(message.data);
      switch (event.type) {
        case "sync": applySync(event); break;
        case "entries": applyEntries(event.entries); break;
        case "plan": state.plan = event.plan; renderMonitor(); break;
        case "files": state.files = event.files; renderFiles(); break;
        case "approval": state.approval = event.approval; renderApproval(); renderComposer(); break;
        case "done": finishRun(id); break;
      }
    };
    source.onerror = () => {
      // EventSource retries by itself; if the run ended in the meantime the next
      // `sync` says so. Closing here avoids a retry loop against a dead connection.
      if (source.readyState === EventSource.CLOSED && state.streamFor === id) finishRun(id);
    };
  }

  async function finishRun(id) {
    closeStream();
    if (state.currentId !== id) return;
    state.running = false;
    try { applySync(await api("/api/threads/" + encodeURIComponent(id))); } catch (error) { fail(error); }
    loadThreads().catch(() => {});
  }

  function applySync(data) {
    state.running = !!data.running;
    state.startedAt = data.started_at;
    state.entries = data.entries || [];
    state.plan = data.plan;
    state.files = data.files || [];
    state.approval = data.approval;
    renderAll();
  }

  function applyEntries(changed) {
    for (const entry of changed) state.entries[entry.i] = entry;
    renderTranscript(changed);
    renderMonitor();
    renderComposer();
  }

  // ---- Rendering ----------------------------------------------------------

  function renderAll() {
    renderHeader();
    renderApproval();
    renderMonitor();
    renderTranscript();
    renderFiles();
    renderComposer();
    renderTab();
  }

  function renderHeader() {
    const thread = current();
    el.title.textContent = thread ? thread.title : "New task";
    const bits = [];
    if (state.running) bits.push("Running");
    else if (state.approval) bits.push("Waiting for your approval");
    else if (state.entries.length) bits.push("Idle");
    if (thread) bits.push("Started " + formatWhen(thread.created_at));
    el.sub.textContent = bits.join(" · ");
  }

  function renderApproval() {
    const waiting = !!state.approval && !state.running;
    el.approval.hidden = !waiting;
    if (waiting) el.approvalText.textContent = state.approval.message;
    renderHeader();
  }

  function renderComposer() {
    el.send.disabled = state.running;
    el.stop.hidden = !state.running;
    el.prompt.placeholder = state.approval
      ? "Approve above, or describe what should change about the plan."
      : state.entries.length ? "Ask a follow-up." : "Describe the task. Include the disease or target, and what a good answer looks like.";
    el.note.textContent = state.running
      ? "Running. Stop it to send something else."
      : "Enter sends, Shift+Enter adds a line. Drop or paste files here to attach them.";
    renderAttachments();
  }

  // Files already uploaded to this task. They are sent to the agents with the next
  // message, so showing them beside the message box is what makes that visible.
  function renderAttachments() {
    // Only files not yet sent with a message; once sent they live in the Files tab.
    const uploads = state.pendingFor === state.currentId ? state.files.filter((f) => f.role === "upload" && state.pending.has(f.key)) : [];
    el.attachments.hidden = !uploads.length;
    el.attachments.replaceChildren(...uploads.map((f) => h("span", { class: "attachment", title: f.name + " (" + formatSize(f.size) + ")" }, [
      h("span", { text: f.name }),
      h("button", { type: "button", "aria-label": "Remove " + f.name, text: "×", disabled: state.running, onclick: () => removeUpload(f) }),
    ])));
  }

  async function removeUpload(file) {
    try {
      state.files = await api("/api/threads/" + encodeURIComponent(state.currentId) + "/uploads/file?key=" + encodeURIComponent(file.key), { method: "DELETE" });
      state.pending.delete(file.key);
      if (state.selectedFile === file.key) { state.selectedFile = null; el.preview.replaceChildren(h("div", { class: "preview-body muted", text: "Select a file to preview it." })); }
      renderFiles();
      renderAttachments();
    } catch (error) { fail(error); }
  }

  // Summary tab -----------------------------------------------------------

  function chip(status, label) { return h("span", { class: "chip", "data-state": status, text: label || status }); }
  const STEP_LABEL = { pending: "Pending", active: "In progress", done: "Done", blocked: "Blocked", skipped: "Skipped" };

  let monitorKey = null;
  const CARD_VARIANTS = { report: "Report", plan: "Plan for review", error: "", notice: "" };

  function activityTable(rows) {
    return h("table", { class: "table activity" }, [
      h("thead", {}, h("tr", {}, [h("th", { text: "Agent" }), h("th", { text: "Status" }), h("th", { class: "num", text: "Time" }), h("th", { class: "num", text: "Tool calls" }), h("th", { text: "Latest action" })])),
      h("tbody", {}, rows.map((b) => h("tr", { "data-selectable": "", onclick: () => jumpToBlock(b) }, [
        h("td", { text: b.title }),
        h("td", {}, b.status === "pending" ? chip("active", "Running") : (b.failed_tools ? chip("error", b.failed_tools + " failed") : chip("done", "Done"))),
        h("td", { class: "num", text: b.duration != null ? formatDuration(b.duration) : "" }),
        h("td", { class: "num", text: b.tool_count || "" }),
        h("td", { class: "muted", text: b.last_tool || "" }),
      ]))),
    ]);
  }

  // The task monitor: plan progress while a run is in flight. It is built only while
  // running, so it appears when work starts and is gone once the run settles.
  function taskMonitor() {
    const box = h("section", { class: "task-monitor", "aria-label": "Task monitor" });
    box.append(h("div", { class: "section-title", text: "Task monitor" }));
    const plan = state.plan;
    if (!plan) {
      box.append(h("p", { class: "muted" }, [h("span", { class: "live", text: "Working" }), " The plan appears here once it is approved."]));
      return box;
    }
    const percent = plan.total ? Math.round((100 * plan.done) / plan.total) : 0;
    if (plan.goal) box.append(h("div", { class: "goal", text: plan.goal }));
    box.append(h("div", { class: "progress" }, [
      h("span", { class: "mono", text: plan.done + " of " + plan.total + " steps resolved" }),
      h("div", { class: "bar", role: "progressbar", "aria-valuenow": percent, "aria-valuemin": 0, "aria-valuemax": 100 }, h("span", { style: "width:" + percent + "%" })),
      h("span", { class: "live", text: "Working" }),
    ]));
    if (plan.constraints && plan.constraints.length) {
      box.append(h("div", { class: "conditions" }, [
        h("b", { text: "Your approval conditions" }),
        h("ul", {}, plan.constraints.map((c) => h("li", { text: c }))),
      ]));
    }
    box.append(h("table", { class: "table" }, [
      h("thead", {}, h("tr", {}, [h("th", { text: "#" }), h("th", { text: "Step" }), h("th", { text: "Status" }), h("th", { text: "Note" })])),
      h("tbody", {}, plan.steps.map((s) => h("tr", {}, [
        h("td", { class: "step-num", text: s.number }),
        h("td", { text: s.title }),
        h("td", {}, chip(s.status, STEP_LABEL[s.status])),
        h("td", { class: "muted", text: s.note }),
      ]))),
    ]));
    return box;
  }

  // Summary: the conversation by turn. Your message, then what the agents did in
  // response (one row per agent), with the plan and the report shown in full where
  // they were produced. The task monitor closes the list while a run is going.
  // Once every plan step is resolved, or the report is being written, only the
  // summary agent is left, so the monitor has nothing more to show.
  function monitorVisible() {
    if (!state.running) return false;
    if (state.plan && state.plan.total && state.plan.done >= state.plan.total) return false;
    return !state.entries.some((e) => e && e.variant === "report" && e.status === "pending");
  }

  function renderMonitor() {
    const showMonitor = monitorVisible();
    const key = JSON.stringify([
      showMonitor, showMonitor ? state.plan : null,
      state.entries.map((e) => !e ? 0 : e.kind === "user" ? [e.text] :
        CARD_VARIANTS[e.variant] !== undefined ? [e.variant, e.status, e.html] :
        [e.title, e.status, e.duration, e.tool_count, e.failed_tools, e.last_tool]),
    ]);
    if (key === monitorKey) return;
    monitorKey = key;
    const scroller = el.monitor.parentElement;
    const stick = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 160;
    const root = el.monitor;
    root.replaceChildren();

    if (!state.entries.length) {
      root.append(emptyState());
      if (showMonitor) root.append(taskMonitor());
      return;
    }

    let rows = [];
    const flush = () => { if (rows.length) { root.append(activityTable(rows)); rows = []; } };
    for (const entry of state.entries) {
      if (!entry) continue;
      if (entry.kind === "user") {
        flush();
        root.append(h("div", { class: "turn-user" }, [h("small", { text: "You" }), h("span", { text: entry.text })]));
      } else if (CARD_VARIANTS[entry.variant] !== undefined) {
        flush();
        const label = CARD_VARIANTS[entry.variant];
        if (label) root.append(h("div", { class: "section-title", text: label + (entry.status === "pending" ? " (writing)" : "") }));
        root.append(h("div", { class: "report-view", html: entry.html }));
      } else {
        rows.push(entry);
      }
    }
    flush();
    if (showMonitor) root.append(taskMonitor());
    if (stick) scroller.scrollTop = scroller.scrollHeight;
  }

  function emptyState() {
    const examples = [
      "Give the harmonised CLP classification and the NIOSH exposure limits for acetone (CAS 67-64-1), with sources.",
      "For the compounds in my uploaded table, predict ADMET endpoints and flag the ones outside the applicability domain.",
      "Find structural analogues of this SMILES among ECHA registered substances and say whether read-across is defensible.",
    ];
    return h("div", { class: "empty" }, [
      h("h2", { text: "Nothing has run in this task yet" }),
      h("p", { text: "Write a request below. For a multi-step question the planner drafts a workflow first, and nothing runs until you approve it. Upload your own data on the Files tab before you send." }),
      h("p", { class: "muted", text: "Examples to start from:" }),
      h("ul", {}, examples.map((text) => h("li", {}, h("button", { type: "button", text, onclick: () => { el.prompt.value = text; el.prompt.focus(); } })))),
    ]);
  }

  function jumpToBlock(block) {
    selectTab("conversation");
    const node = el.transcript.querySelector('[data-index="' + block.i + '"]');
    if (node) { node.open = true; node.scrollIntoView({ block: "start" }); }
  }

  // Transcript ------------------------------------------------------------

  const blockNodes = new Map();

  function renderTranscript(changed) {
    const root = el.transcript;
    const nearBottom = el.transcript.parentElement.scrollHeight - el.transcript.parentElement.scrollTop - el.transcript.parentElement.clientHeight < 160;
    if (!changed) { root.replaceChildren(); blockNodes.clear(); }
    const list = changed || state.entries;
    if (!state.entries.length) {
      root.append(h("p", { class: "muted", text: "The conversation will appear here." }));
      return;
    }
    if (changed && root.firstElementChild && root.firstElementChild.tagName === "P") root.replaceChildren();

    for (const entry of list) {
      if (!entry) continue;
      let node = blockNodes.get(entry.i);
      if (entry.kind === "user") {
        if (!node) {
          node = h("div", { class: "turn-user" }, [h("small", { text: "You" }), h("span", { text: entry.text })]);
          place(root, node, entry.i);
          blockNodes.set(entry.i, node);
        }
        continue;
      }
      if (!node) {
        node = h("details", { class: "block", "data-index": entry.i }, [
          h("summary", {}, [h("span", { class: "block-title" }), h("span", { class: "chip" }), h("span", { class: "block-meta" })]),
          h("div", { class: "block-body" }),
        ]);
        node.open = entry.status === "pending" || entry.variant !== "activity";
        // `toggle` fires asynchronously for the `open` set above too, so listen only
        // after it has: otherwise every block would count as touched by the reader.
        setTimeout(() => node.addEventListener("toggle", () => { node.dataset.touched = "1"; }), 0);
        place(root, node, entry.i);
        blockNodes.set(entry.i, node);
      }
      updateBlock(node, entry);
    }
    if (changed && nearBottom && state.tab === "conversation") {
      el.transcript.parentElement.scrollTop = el.transcript.parentElement.scrollHeight;
    }
  }

  function place(root, node, index) {
    // Entries arrive in order, so appending is right except when one is filled in late.
    const next = [...blockNodes.entries()].filter(([i]) => i > index).sort((a, b) => a[0] - b[0])[0];
    if (next) root.insertBefore(node, next[1]); else root.append(node);
  }

  function updateBlock(node, entry) {
    node.dataset.variant = entry.variant;
    const [title, status, meta] = node.querySelector("summary").children;
    title.textContent = entry.title;
    const running = entry.status === "pending";
    status.textContent = running ? "Running" : "Done";
    status.dataset.state = running ? "active" : "done";
    status.hidden = entry.variant === "error" || entry.variant === "notice";
    const parts = [];
    if (entry.tool_count) parts.push(entry.tool_count + (entry.tool_count === 1 ? " call" : " calls"));
    if (entry.duration != null) parts.push(formatDuration(entry.duration));
    meta.textContent = parts.join(" · ");
    const body = node.querySelector(".block-body");
    if (body.dataset.html !== entry.html) {
      // Keep the open/closed state of tool entries the reader has expanded.
      const open = [...body.querySelectorAll("details[open]")].map((d) => [...d.parentNode.children].indexOf(d));
      body.innerHTML = entry.html;
      body.dataset.html = entry.html;
      const entries = body.querySelectorAll(":scope > details, :scope > section > details");
      open.forEach((index) => { if (entries[index]) entries[index].open = true; });
    }
    // An activity block folds away once it finishes, unless the reader opened or closed it.
    if (!running && entry.variant === "activity" && !node.dataset.touched && node.open && node.dataset.wasRunning) {
      node.open = false;
      delete node.dataset.touched;
    }
    if (running) node.dataset.wasRunning = "1";
  }

  // Files -----------------------------------------------------------------

  function fileTable(files, role) {
    const generated = role === "output";
    return h("table", { class: "table" }, [
      h("thead", {}, h("tr", {}, [
        h("th", { text: "Name" }), h("th", { class: "num", text: "Size" }), h("th", { class: "num", text: "Modified" }), h("th", {}),
        generated ? null : h("th", {}),
      ])),
      h("tbody", {}, files.map((f) => h("tr", { "data-selectable": "", "aria-selected": String(f.key === state.selectedFile), onclick: () => previewFile(f) }, [
        h("td", { style: "overflow-wrap:anywhere", text: f.name }),
        h("td", { class: "num", text: formatSize(f.size) }),
        h("td", { class: "num", text: formatWhen(f.modified) }),
        h("td", {}, h("a", { href: fileUrl(f), "aria-label": "Download " + f.name, text: "Download", onclick: (e) => e.stopPropagation() })),
        generated ? null : h("td", {}, h("button", { class: "link-button", type: "button", "aria-label": "Remove " + f.name, text: "Remove", disabled: state.running, onclick: (e) => { e.stopPropagation(); removeUpload(f); } })),
      ]))),
    ]);
  }

  function renderFiles() {
    el.filesCount.textContent = state.files.length ? " " + state.files.length : "";
    const query = el.filter.value.trim().toLowerCase();
    const match = (f) => !query || f.name.toLowerCase().includes(query);
    const uploads = state.files.filter((f) => f.role === "upload");
    const outputs = state.files.filter((f) => f.role !== "upload");
    el.clear.disabled = !uploads.length;
    el.fileList.replaceChildren();

    const group = (title, all, role, empty) => {
      const shown = all.filter(match);
      el.fileList.append(h("div", { class: "section-title", text: title + " (" + all.length + ")" }));
      el.fileList.append(shown.length ? fileTable(shown, role) : h("p", { class: "muted", text: all.length ? "No file matches the filter." : empty }));
    };
    group("Uploaded by you", uploads, "upload", "Nothing uploaded. Drop files above or use Attach files next to the message box.");
    group("Generated by the agents", outputs, "output", "Nothing generated yet. Tables, figures and reports the agents write appear here.");
  }

  const fileUrl = (f, inline) => "/api/threads/" + encodeURIComponent(state.currentId) + "/file?key=" + encodeURIComponent(f.key) + (inline ? "&inline=true" : "");

  async function previewFile(file) {
    state.selectedFile = file.key;
    renderFiles();
    const body = h("div", { class: "preview-body" }, h("span", { class: "muted", text: "Loading" }));
    el.preview.replaceChildren(
      h("div", { class: "preview-head" }, [h("b", { text: file.name }), h("a", { href: fileUrl(file), text: "Download" })]),
      body,
    );
    try {
      const data = await api("/api/threads/" + encodeURIComponent(state.currentId) + "/preview?key=" + encodeURIComponent(file.key));
      if (state.selectedFile !== file.key) return;
      body.replaceChildren();
      if (data.type === "image") body.append(h("img", { src: fileUrl(file, true), alt: file.name }));
      else if (data.type === "text") body.append(h("pre", { text: data.text }), data.truncated ? h("p", { class: "hint", text: "Showing the first part of the file." }) : null);
      else if (data.type === "table") {
        body.append(
          data.note ? h("p", { class: "hint", text: data.note }) : null,
          h("table", {}, [
            h("thead", {}, h("tr", {}, data.columns.map((c) => h("th", { text: c, title: c })))),
            h("tbody", {}, data.rows.map((r) => h("tr", {}, r.map((c) => h("td", { text: c, title: c }))))),
          ]),
          data.truncated ? h("p", { class: "hint", text: "Showing the first " + data.rows.length + " rows." }) : null,
        );
      } else body.append(h("p", { class: "muted", text: data.message || "No preview." }));
    } catch (error) { body.textContent = error.message; }
  }

  async function uploadFiles(fileList) {
    if (!fileList.length) return;
    try {
      if (!state.currentId) {
        const created = await api("/api/threads", { method: "POST" });
        state.threads.unshift(created);
        state.currentId = created.id;
        history.replaceState(null, "", "#" + encodeURIComponent(created.id));
        renderThreads();
      }
      const form = new FormData();
      for (const file of fileList) form.append("uploads", file);
      const out = await api("/api/threads/" + encodeURIComponent(state.currentId) + "/uploads", { method: "POST", body: form });
      const before = new Set(state.files.map((f) => f.key));
      if (state.pendingFor !== state.currentId) { state.pending = new Set(); state.pendingFor = state.currentId; }
      for (const f of out.files) if (f.role === "upload" && !before.has(f.key)) state.pending.add(f.key);
      state.files = out.files;
      renderFiles();
      renderAttachments();
      renderHeader();
      toast(out.saved.length ? "Uploaded " + out.saved.join(", ") + (out.skipped.length ? ". Already present: " + out.skipped.join(", ") : "") : "Those files are already uploaded.");
    } catch (error) { fail(error); }
  }

  // Tabs ------------------------------------------------------------------

  function selectTab(tab) {
    state.tab = tab;
    renderTab();
    if (tab === "conversation") el.transcript.parentElement.scrollTop = el.transcript.parentElement.scrollHeight;
  }

  function renderTab() {
    for (const button of document.querySelectorAll("[data-tab]")) {
      button.setAttribute("aria-selected", String(button.dataset.tab === state.tab));
      $("panel-" + button.dataset.tab).hidden = button.dataset.tab !== state.tab;
    }
  }

  // ---- Actions ------------------------------------------------------------

  async function send(text) {
    text = (text || "").trim();
    if (!text || state.running) return;
    try {
      if (!state.currentId) {
        const created = await api("/api/threads", { method: "POST" });
        state.threads.unshift(created);
        state.currentId = created.id;
        history.replaceState(null, "", "#" + encodeURIComponent(created.id));
      }
      const id = state.currentId;
      await api("/api/threads/" + encodeURIComponent(id) + "/messages", { json: { text } });
      el.prompt.value = "";
      state.pending = new Set();
      state.running = true;
      state.approval = null;
      renderThreads();
      renderAll();
      openStream(id);
      if (state.tab === "files") selectTab("monitor");
    } catch (error) { fail(error); }
  }

  async function approve() {
    el.approve.disabled = true;
    try {
      await api("/api/threads/" + encodeURIComponent(state.currentId) + "/approve", { method: "POST" });
      state.running = true;
      state.approval = null;
      renderAll();
      openStream(state.currentId);
    } catch (error) { fail(error); } finally { el.approve.disabled = false; }
  }

  async function stop() {
    try {
      await api("/api/threads/" + encodeURIComponent(state.currentId) + "/stop", { method: "POST" });
      toast("Stopping after the current tool call.");
    } catch (error) { fail(error); }
  }

  el.composer.addEventListener("submit", (event) => { event.preventDefault(); send(el.prompt.value); });
  el.prompt.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); send(el.prompt.value); }
  });
  el.approve.addEventListener("click", approve);
  el.changes.addEventListener("click", () => {
    selectTab("conversation");
    el.prompt.placeholder = "Describe what should change about the plan, then send.";
    el.prompt.focus();
  });
  el.stop.addEventListener("click", stop);
  el.newTask.addEventListener("click", newTask);
  el.filter.addEventListener("input", renderFiles);
  el.pick.addEventListener("click", () => el.input.click());
  el.attach.addEventListener("click", () => el.input.click());
  // The message box takes files too: dropped, or pasted (a screenshot or a copied file).
  for (const type of ["dragenter", "dragover"]) el.composer.addEventListener(type, (e) => { if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) { e.preventDefault(); el.composer.dataset.over = "true"; } });
  for (const type of ["dragleave", "drop"]) el.composer.addEventListener(type, () => { el.composer.dataset.over = "false"; });
  el.composer.addEventListener("drop", (e) => { if (e.dataTransfer && e.dataTransfer.files.length) { e.preventDefault(); uploadFiles([...e.dataTransfer.files]); } });
  el.prompt.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData ? e.clipboardData.files : [])];
    if (files.length) { e.preventDefault(); uploadFiles(files); }
  });
  el.input.addEventListener("change", () => { uploadFiles([...el.input.files]); el.input.value = ""; });
  el.clear.addEventListener("click", async () => {
    if (!state.currentId || !confirm("Remove the files you uploaded to this task?")) return;
    try { state.files = await api("/api/threads/" + encodeURIComponent(state.currentId) + "/uploads", { method: "DELETE" }); renderFiles(); } catch (error) { fail(error); }
  });
  for (const type of ["dragenter", "dragover"]) el.dropzone.addEventListener(type, (e) => { e.preventDefault(); el.dropzone.dataset.over = "true"; });
  for (const type of ["dragleave", "drop"]) el.dropzone.addEventListener(type, (e) => { e.preventDefault(); el.dropzone.dataset.over = "false"; });
  el.dropzone.addEventListener("drop", (e) => uploadFiles([...e.dataTransfer.files]));
  el.signOut.addEventListener("click", async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); location.href = "/login"; });
  el.sidebarToggle.addEventListener("click", () => { el.workspace.dataset.sidebar = el.workspace.dataset.sidebar === "open" ? "closed" : "open"; });
  for (const button of document.querySelectorAll("[data-tab]")) button.addEventListener("click", () => selectTab(button.dataset.tab));
  window.matchMedia("(max-width: 900px)").addEventListener("change", (m) => { el.sidebarToggle.style.display = m.matches ? "" : "none"; });
  if (window.matchMedia("(max-width: 900px)").matches) el.sidebarToggle.style.display = "";

  // ---- Start --------------------------------------------------------------

  (async function init() {
    const wantedTab = new URLSearchParams(location.search).get("tab");
    if (["monitor", "conversation", "files"].includes(wantedTab)) state.tab = wantedTab;
    try {
      const me = await api("/api/me");
      if (!me.signed_in) { location.href = "/login"; return; }
      el.email.textContent = me.email;
      await loadThreads();
      const wanted = decodeURIComponent(location.hash.slice(1));
      const start = state.threads.find((t) => t.id === wanted) || state.threads[0];
      if (start) await openThread(start.id); else renderAll();
    } catch (error) { fail(error); }
  })();
  // The runs column is user-resizable: drag the edge, or focus it and use the arrow
  // keys; double-click resets. The width is a per-browser preference, so it lives in
  // localStorage and the page works the same without it.
  (function () {
    const handle = $("sidebar-resizer");
    if (!handle) return;
    const MIN = 200, MAX = 560, DEFAULT = 272, KEY = "chemsafe.sidebarWidth";
    const clamp = (n) => Math.max(MIN, Math.min(MAX, Math.round(n)));
    const apply = (n) => {
      const width = clamp(n);
      el.workspace.style.setProperty("--sidebar-w", width + "px");
      handle.setAttribute("aria-valuenow", String(width));
      return width;
    };
    const save = (n) => { try { localStorage.setItem(KEY, String(n)); } catch (_) { /* optional */ } };
    let saved = NaN;
    try { saved = parseInt(localStorage.getItem(KEY), 10); } catch (_) { /* optional */ }
    apply(Number.isFinite(saved) ? saved : DEFAULT);

    let current = DEFAULT;
    // Listeners go on the window while dragging, so the drag keeps working when the
    // pointer leaves the thin handle or crosses the iframe-free main column.
    const move = (event) => { current = apply(event.clientX - el.workspace.getBoundingClientRect().left); };
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
      delete el.workspace.dataset.resizing;
      save(current);
    };
    handle.addEventListener("pointerdown", (event) => {
      if (event.button !== undefined && event.button !== 0) return;
      event.preventDefault();
      el.workspace.dataset.resizing = "true";
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", stop);
      window.addEventListener("pointercancel", stop);
    });
    handle.addEventListener("dblclick", () => { current = apply(DEFAULT); save(current); });
    handle.addEventListener("keydown", (event) => {
      const step = event.shiftKey ? 48 : 16;
      if (event.key === "ArrowLeft") current = apply(current - step);
      else if (event.key === "ArrowRight") current = apply(current + step);
      else return;
      event.preventDefault();
      save(current);
    });
    current = parseInt(handle.getAttribute("aria-valuenow"), 10) || DEFAULT;
  })();
})();
