/* RegenAgro — small helpers. Pages work without JS; this adds conveniences. */
(function () {
  "use strict";
  const csrf = () => (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] ||
    (JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRFToken"] || "");

  function toast(msg, cls) {
    const box = document.getElementById("toasts");
    if (!box) return;
    const t = document.createElement("div");
    t.className = "toast " + (cls || "");
    t.textContent = msg;
    box.appendChild(t);
    setTimeout(() => t.remove(), 4000);
  }
  window.toast = toast;

  // fade out server-side messages
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("#toasts .toast").forEach((t) => setTimeout(() => t.remove(), 5000));
  });

  async function post(url, data) {
    const body = new FormData();
    Object.entries(data || {}).forEach(([k, v]) => body.append(k, v));
    const r = await fetch(url, { method: "POST", body, headers: { "X-CSRFToken": csrf() }, credentials: "same-origin" });
    if (!r.ok) throw new Error((await r.text()).slice(0, 200) || r.statusText);
    return r;
  }
  window.postForm = post;

  // ------------------------------------------------------------------ reminders
  document.addEventListener("change", async (e) => {
    const sw = e.target.closest("input[data-toggle-url]");
    if (!sw) return;
    const li = sw.closest(".rem");
    try {
      const r = await post(sw.dataset.toggleUrl, { completed: sw.checked ? "1" : "0" });
      const data = await r.json();
      li.classList.toggle("done", sw.checked);
      if (data.next) toast("Done. Next one: " + data.next);
      if (!document.body.classList.contains("show-completed") && sw.checked) setTimeout(() => li.remove(), 500);
    } catch (err) { sw.checked = !sw.checked; toast("Could not save: " + err.message, "error"); }
  });

  // drag a reminder onto another day
  let dragged = null;
  document.addEventListener("dragstart", (e) => {
    const li = e.target.closest && e.target.closest(".rem[draggable=true]");
    if (!li) return;
    dragged = li; li.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", li.dataset.id);
  });
  document.addEventListener("dragend", () => { if (dragged) dragged.classList.remove("dragging"); dragged = null;
    document.querySelectorAll(".drag-over").forEach((d) => d.classList.remove("drag-over")); });
  document.addEventListener("dragover", (e) => {
    const day = e.target.closest && e.target.closest(".rem-day[data-date]");
    if (!day || !dragged) return;
    e.preventDefault();
    document.querySelectorAll(".drag-over").forEach((d) => d !== day && d.classList.remove("drag-over"));
    day.classList.add("drag-over");
  });
  document.addEventListener("drop", async (e) => {
    const day = e.target.closest && e.target.closest(".rem-day[data-date]");
    if (!day || !dragged) return;
    e.preventDefault();
    const li = dragged;
    try {
      await post(li.dataset.moveUrl, { due_date: day.dataset.date });
      location.reload();
    } catch (err) { toast("Could not move: " + err.message, "error"); }
  });

  // ------------------------------------------------------------------ planner: Kanban cards and calendar entries
  // A card dropped on a column changes its status (and its board, on the All board's rows);
  // dropped on a board link in the sub-navigation it moves to that board.
  let card = null;
  document.addEventListener("dragstart", (e) => {
    const c = e.target.closest && e.target.closest(".kcard[draggable=true], .cal-entry[draggable=true]");
    if (!c) return;
    card = c; c.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", c.dataset.id);
  });
  document.addEventListener("dragend", () => { if (card) card.classList.remove("dragging"); card = null;
    document.querySelectorAll(".drag-over").forEach((d) => d.classList.remove("drag-over")); });
  const dropTarget = (e) => {
    if (!card || !e.target.closest) return null;
    if (card.classList.contains("cal-entry")) return e.target.closest(".plan-cal td[data-date]");
    return e.target.closest(".kcol[data-status]") || e.target.closest(".subnav a[href*='/planner/b/']");
  };
  document.addEventListener("dragover", (e) => {
    const t = dropTarget(e);
    if (!t) return;
    e.preventDefault();
    document.querySelectorAll(".drag-over").forEach((d) => d !== t && d.classList.remove("drag-over"));
    t.classList.add("drag-over");
  });
  document.addEventListener("drop", async (e) => {
    const t = dropTarget(e);
    if (!t) return;
    e.preventDefault();
    const c = card;
    let data;
    if (t.matches("td[data-date]")) data = { due_date: t.dataset.date };
    else if (t.matches(".kcol")) { data = { status: t.dataset.status }; if (t.dataset.area) data.area = t.dataset.area; }
    else data = { area: t.getAttribute("href").split("/planner/b/")[1].replace("/", "") };
    try {
      const r = await post(c.dataset.moveUrl, data);
      const d = await r.json().catch(() => ({}));
      if (d.next) toast("Done. Next one: " + d.next);
      if (t.matches(".kcol")) { t.querySelector(".kcards").appendChild(c); c.classList.toggle("done", data.status === "done"); }
      else if (t.matches("td[data-date]")) t.appendChild(c);
      else { c.remove(); toast("Moved to " + t.textContent.trim()); }
    } catch (err) { toast("Could not move: " + err.message, "error"); }
  });

  // .ics drop zone
  document.addEventListener("DOMContentLoaded", () => {
    const zone = document.querySelector(".ics-drop");
    if (!zone) return;
    const input = zone.querySelector("input[type=file]");
    const send = async (file) => {
      if (!file) return;
      zone.textContent = "Importing " + file.name + "…";
      try {
        const r = await post(zone.dataset.url, { file });
        const d = await r.json();
        toast(d.message || "Imported");
        setTimeout(() => location.reload(), 700);
      } catch (err) { toast("Import failed: " + err.message, "error"); }
    };
    ["dragenter", "dragover"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, () => zone.classList.remove("over")));
    zone.addEventListener("drop", (e) => { e.preventDefault(); send(e.dataTransfer.files[0]); });
    if (input) input.addEventListener("change", () => send(input.files[0]));
  });

  // close other open ⋮ menus
  document.addEventListener("click", (e) => {
    document.querySelectorAll("details.menu[open]").forEach((d) => { if (!d.contains(e.target)) d.removeAttribute("open"); });
  });

  // confirm buttons
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (f.dataset.confirm && !confirm(f.dataset.confirm)) e.preventDefault();
  });

  // ------------------------------------------------------------------ library: paste & drop files
  document.addEventListener("DOMContentLoaded", () => {
    const qa = document.getElementById("quickadd");
    if (!qa) return;
    const ta = qa.querySelector("textarea");
    ta.addEventListener("focus", () => { qa.classList.add("open"); ta.classList.add("expanded"); });
    document.addEventListener("click", (e) => { if (!qa.contains(e.target)) { qa.classList.remove("open"); if (!ta.value) ta.classList.remove("expanded"); } });
    document.addEventListener("keydown", (e) => {
      const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
      if (!typing && (e.key === "a")) { e.preventDefault(); ta.focus(); }
      if (!typing && (e.key === "/")) { e.preventDefault(); const q = document.getElementById("q"); if (q) q.focus(); }
      if (e.key === "Escape") { document.activeElement.blur(); qa.classList.remove("open"); }
    });
    const fileInput = qa.querySelector("input[type=file]");
    const list = document.getElementById("qa-files-list");
    if (fileInput && list) fileInput.addEventListener("change", () => {
      list.textContent = Array.from(fileInput.files).map((f) => f.name).join(", ");
    });
    // drop files anywhere on the library page
    let depth = 0;
    document.addEventListener("dragenter", (e) => { if (e.dataTransfer.types.includes("Files")) { depth++; document.body.classList.add("dragging"); } });
    document.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) document.body.classList.remove("dragging"); });
    document.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("Files")) e.preventDefault(); });
    document.addEventListener("drop", (e) => {
      if (!e.dataTransfer.files.length) return;
      e.preventDefault(); depth = 0; document.body.classList.remove("dragging");
      fileInput.files = e.dataTransfer.files; qa.classList.add("open");
      list.textContent = Array.from(fileInput.files).map((f) => f.name).join(", ");
      qa.requestSubmit ? qa.requestSubmit() : qa.submit();
    });
  });

  // auto-refresh while library items are processing
  document.addEventListener("DOMContentLoaded", () => {
    if (document.querySelector("[data-processing]")) setTimeout(() => location.reload(), 4000);
  });

  // ------------------------------------------------------------------ simple "add another row" for inline formsets
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-add-row]");
    if (!btn) return;
    e.preventDefault();
    const prefix = btn.dataset.addRow;
    const total = document.getElementById(`id_${prefix}-TOTAL_FORMS`);
    const tpl = document.getElementById(`${prefix}-empty`);
    const n = parseInt(total.value, 10);
    const html = tpl.innerHTML.replace(/__prefix__/g, n);
    tpl.insertAdjacentHTML("beforebegin", html);
    total.value = n + 1;
  });
})();

/* ---------------------------------------------------------------- Phase 4: tooltips, bed map, PWA, push */
(function () {
  "use strict";
  const csrf = () => (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] ||
    (JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRFToken"] || "");

  // ------------------------------------------------------------ hover / tap tooltip for [data-tip] (charts, map)
  let tip;
  function showTip(el, x, y) {
    if (!tip) { tip = document.createElement("div"); tip.id = "tip"; document.body.appendChild(tip); }
    tip.textContent = el.dataset.tip;
    tip.style.display = "block";
    const r = tip.getBoundingClientRect();
    tip.style.left = Math.max(6, Math.min(x + 12, innerWidth - r.width - 6)) + "px";
    tip.style.top = Math.max(6, y - r.height - 12) + "px";
  }
  const hideTip = () => { if (tip) tip.style.display = "none"; };
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    if (el && el.dataset.tip && !document.querySelector(".bedmap .dragging")) showTip(el, e.clientX, e.clientY); else hideTip();
  });
  document.addEventListener("focusin", (e) => {
    const el = e.target.closest && e.target.closest("svg [data-tip]");
    if (el) { const r = el.getBoundingClientRect(); showTip(el, r.left + r.width / 2, r.top); }
  });
  document.addEventListener("focusout", hideTip);
  addEventListener("scroll", hideTip, { passive: true });

  // ------------------------------------------------------------ bed map: zoom, and drag-to-arrange for managers
  document.addEventListener("click", (e) => {
    const z = e.target.closest("[data-zoom]");
    if (!z) return;
    const svg = document.getElementById("bedmap");
    const cur = parseFloat(svg.style.getPropertyValue("--zoom") || "1");
    const next = Math.max(1, Math.min(6, cur * (z.dataset.zoom === "1" ? 1.5 : 1 / 1.5)));
    svg.style.setProperty("--zoom", next.toFixed(2));
  });

  document.addEventListener("DOMContentLoaded", () => {
    const svg = document.querySelector(".bedmap.editing");
    if (!svg) return;
    const beds = [...svg.querySelectorAll(".bed")];
    const turnBtn = document.getElementById("map-turn");
    const status = document.getElementById("map-status");
    let selected = null, drag = null, dirty = false;
    const snap = (v) => Math.round(v * 2) / 2;
    const toFt = (e) => { const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse()); return [p.x, p.y]; };
    function draw(g) {
      const x = +g.dataset.x, y = +g.dataset.y, w = +g.dataset.w, h = +g.dataset.h;
      const r = g.querySelector("rect"), t = g.querySelector("text");
      r.setAttribute("x", x); r.setAttribute("y", y); r.setAttribute("width", w); r.setAttribute("height", h);
      const cx = x + w / 2, cy = y + h / 2;
      t.setAttribute("x", cx); t.setAttribute("y", cy);
      if (g.dataset.v) t.setAttribute("transform", `rotate(-90 ${cx} ${cy})`); else t.removeAttribute("transform");
    }
    function changed() { dirty = true; status.textContent = "Unsaved changes"; }
    function select(g) {
      beds.forEach((b) => b.classList.toggle("selected", b === g));
      selected = g; turnBtn.disabled = !g;
    }
    svg.addEventListener("pointerdown", (e) => {
      const g = e.target.closest(".bed");
      const frame = e.target.closest(".frame text") && e.target.closest(".frame");
      if (!g && !frame) { select(null); return; }
      e.preventDefault();
      const [fx, fy] = toFt(e);
      const group = g ? [g] : beds.filter((b) => b.dataset.block === frame.dataset.block);
      drag = { fx, fy, group, frame, start: group.map((b) => [+b.dataset.x, +b.dataset.y]),
               fstart: frame ? [...frame.querySelectorAll("rect,text")].map((n) => [+n.getAttribute("x"), +n.getAttribute("y")]) : null };
      if (g) select(g);
      group.forEach((b) => b.classList.add("dragging"));
      svg.setPointerCapture(e.pointerId);
    });
    svg.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const [fx, fy] = toFt(e);
      const dx = snap(fx - drag.fx), dy = snap(fy - drag.fy);
      drag.group.forEach((b, i) => { b.dataset.x = drag.start[i][0] + dx; b.dataset.y = drag.start[i][1] + dy; draw(b); });
      if (drag.frame) [...drag.frame.querySelectorAll("rect,text")].forEach((n, i) => {
        n.setAttribute("x", drag.fstart[i][0] + dx); n.setAttribute("y", drag.fstart[i][1] + dy); });
      if (dx || dy) drag.moved = true;
    });
    const end = () => {
      if (!drag) return;
      drag.group.forEach((b) => b.classList.remove("dragging"));
      if (drag.moved) { changed(); if (!drag.frame) svg.querySelectorAll(".frame").forEach((f) => f.style.opacity = ".35"); }
      drag = null;
    };
    svg.addEventListener("pointerup", end);
    svg.addEventListener("pointercancel", end);
    turnBtn.addEventListener("click", () => {
      if (!selected) return;
      const g = selected, w = +g.dataset.w, h = +g.dataset.h;
      const cx = +g.dataset.x + w / 2, cy = +g.dataset.y + h / 2;
      g.dataset.w = h; g.dataset.h = w; g.dataset.v = g.dataset.v ? "" : "1";
      g.dataset.x = snap(cx - h / 2); g.dataset.y = snap(cy - w / 2);
      draw(g); changed();
    });
    document.getElementById("map-save").addEventListener("click", async (e) => {
      const positions = beds.map((b) => ({ id: +b.dataset.id, x: +b.dataset.x, y: +b.dataset.y, v: !!b.dataset.v }));
      const body = new FormData();
      body.append("positions", JSON.stringify(positions));
      status.textContent = "Saving…";
      try {
        const r = await fetch(e.target.dataset.url, { method: "POST", body, credentials: "same-origin",
          headers: { "X-CSRFToken": csrf(), Accept: "application/json" } });
        if (!r.ok) throw new Error(r.statusText);
        const data = await r.json();
        dirty = false;
        location.href = location.pathname + "?edit=1&saved=" + data.saved;
      } catch (err) { status.textContent = "Could not save: " + err.message; }
    });
    addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
  });

  // ------------------------------------------------------------ PWA: service worker, install button, offline banner
  if ("serviceWorker" in navigator && location.protocol !== "file:") {
    addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
  }
  let installEvent = null;
  addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault(); installEvent = e;
    document.querySelectorAll("[data-install]").forEach((b) => (b.hidden = false));
  });
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-install]");
    if (!b || !installEvent) return;
    installEvent.prompt();
    await installEvent.userChoice;
    installEvent = null; b.hidden = true;
  });
  function offline(on) {
    let el = document.getElementById("offline-banner");
    if (on && !el) {
      el = document.createElement("div"); el.id = "offline-banner"; el.className = "offline-banner";
      el.innerHTML = "<span>Offline — showing the last copy saved on this device</span>";
      document.body.appendChild(el);
    } else if (!on && el) el.remove();
  }
  addEventListener("offline", () => offline(true));
  addEventListener("online", () => offline(false));
  document.addEventListener("DOMContentLoaded", () => { if (!navigator.onLine) offline(true); });

  // ------------------------------------------------------------ push notifications (profile page)
  const b64ToBytes = (s) => {
    const raw = atob((s + "=".repeat((4 - (s.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, (c) => c.charCodeAt(0));
  };
  async function pushState(box) {
    const st = box.querySelector("[data-push-state]");
    const on = box.querySelector("[data-push-on]"), off = box.querySelector("[data-push-off]");
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
      st.textContent = /iPhone|iPad/.test(navigator.userAgent)
        ? "On iPhone/iPad, first add this app to your Home Screen (Share → Add to Home Screen), open it from there, then come back here."
        : "This browser can't receive push notifications.";
      on.hidden = true; return;
    }
    if (Notification.permission === "denied") {
      st.textContent = "Notifications are blocked for this site in your browser settings."; on.hidden = true; return;
    }
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    st.textContent = sub ? "✅ This device gets notifications." : "This device doesn't get notifications yet.";
    on.hidden = !!sub; off.hidden = !sub;
  }
  document.addEventListener("DOMContentLoaded", () => {
    const box = document.querySelector("[data-push-box]");
    if (!box) return;
    pushState(box);
    box.querySelector("[data-push-on]").addEventListener("click", async () => {
      try {
        if ((await Notification.requestPermission()) !== "granted") throw new Error("permission not given");
        const reg = await navigator.serviceWorker.ready;
        const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(box.dataset.key) });
        const body = new FormData();
        body.append("subscription", JSON.stringify(sub));
        body.append("label", navigator.userAgentData?.platform || navigator.platform || "");
        const r = await fetch(box.dataset.subscribeUrl, { method: "POST", body, credentials: "same-origin", headers: { "X-CSRFToken": csrf() } });
        if (!r.ok) throw new Error(await r.text());
        location.reload();
      } catch (err) { window.toast && toast("Could not turn on notifications: " + err.message, "error"); }
    });
    box.querySelector("[data-push-off]").addEventListener("click", async () => {
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.getSubscription();
      if (sub) {
        const body = new FormData(); body.append("endpoint", sub.endpoint);
        await fetch(box.dataset.unsubscribeUrl, { method: "POST", body, credentials: "same-origin", headers: { "X-CSRFToken": csrf() } });
        await sub.unsubscribe();
      }
      location.reload();
    });
  });
})();

/* Form fields that only apply to some choices: <div data-show-if="life_cycle=perennial"> or "crop!=3,7".
   Hidden fields still submit; the server clears values that don't apply. */
(function () {
  "use strict";
  function apply(form) {
    form.querySelectorAll("[data-show-if]").forEach((box) => {
      const m = box.dataset.showIf.match(/^([\w-]+)(!?=)(.*)$/);
      if (!m) return;
      const el = form.elements[m[1]];
      if (!el) return;
      const hit = m[3].split(",").includes(el.value || "");
      box.classList.toggle("hidden", m[2] === "=" ? !hit : hit);
    });
  }
  document.addEventListener("DOMContentLoaded", () => document.querySelectorAll("form").forEach((f) => {
    if (f.querySelector("[data-show-if]")) apply(f);
  }));
  document.addEventListener("change", (e) => {
    const f = e.target.form;
    if (f && f.querySelector("[data-show-if]")) apply(f);
  });
})();

// ------------------------------------------------------------------ voice dictation (browser speech-to-text)
// A 🎤 button beside long-text boxes. Uses the browser's own recogniser, so nothing is sent to our server; where
// it isn't supported (e.g. Firefox) the button simply isn't shown. On a phone the keyboard's own mic works too.
(function () {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return;
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("textarea[name=q], textarea[name=notes], textarea[name=statement], textarea[data-dictate]").forEach((ta) => {
      if (ta.dataset.dictateDone) return;
      ta.dataset.dictateDone = "1";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "dictate";
      btn.textContent = "🎤";
      btn.title = "Dictate: press, speak, press again to stop";
      btn.setAttribute("aria-label", "Dictate");
      ta.insertAdjacentElement("afterend", btn);
      let rec = null, base = "";
      const stop = () => { if (rec) { rec.stop(); } };
      btn.addEventListener("click", () => {
        if (rec) { stop(); return; }
        rec = new SR();
        rec.lang = document.documentElement.lang || "en-US";
        rec.interimResults = true;
        rec.continuous = true;
        base = ta.value && !/\s$/.test(ta.value) ? ta.value + " " : ta.value;
        rec.onresult = (e) => {
          let text = "";
          for (let i = 0; i < e.results.length; i++) text += e.results[i][0].transcript;
          ta.value = base + text;
          ta.dispatchEvent(new Event("input", { bubbles: true }));
        };
        rec.onend = () => { rec = null; btn.classList.remove("on"); btn.textContent = "🎤"; };
        rec.onerror = () => { rec = null; btn.classList.remove("on"); btn.textContent = "🎤"; };
        btn.classList.add("on");
        btn.textContent = "⏹";
        rec.start();
      });
    });
  });
})();

/* Offline write queue: the service worker keeps log forms submitted without a connection; show how many are
   waiting and ask it to send them whenever the phone is online again. */
(function () {
  if (!("serviceWorker" in navigator)) return;
  let bar;
  function show(n) {
    if (!n) { if (bar) bar.remove(); bar = null; return; }
    if (!bar) {
      bar = document.createElement("div");
      bar.className = "offline-queue";
      bar.setAttribute("role", "status");
      document.body.prepend(bar);
    }
    bar.textContent = "📥 " + n + " entr" + (n === 1 ? "y" : "ies") + " saved on this phone, waiting to send" +
      (navigator.onLine ? "…" : " (offline)");
  }
  const ask = (msg) => navigator.serviceWorker.ready.then((r) => r.active && r.active.postMessage(msg)).catch(() => {});
  navigator.serviceWorker.addEventListener("message", (e) => { if (e.data && e.data.type === "queue") show(e.data.count); });
  addEventListener("online", () => ask("flush-queue"));
  addEventListener("load", () => { ask("queue-count"); if (navigator.onLine) ask("flush-queue"); });
})();

/* Markdown fields (textarea[data-md]): show the formatted text by default, with a button to edit the source. */
(function () {
  const csrf = () => (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] ||
    (document.querySelector("input[name=csrfmiddlewaretoken]") || {}).value || "";
  function setup(ta) {
    if (ta.dataset.mdReady) return;
    ta.dataset.mdReady = "1";
    const view = document.createElement("div");
    view.className = "prose md-view";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "md-toggle small";
    ta.before(view);
    view.after(btn);
    let editing = false;
    async function show() {
      editing = false;
      ta.hidden = true;
      view.hidden = false;
      btn.textContent = "✎ Edit";
      if (!ta.value.trim()) { editing = true; return edit(); }
      try {
        const body = new URLSearchParams({ text: ta.value });
        const r = await fetch("/md-preview/", { method: "POST", body, credentials: "same-origin",
                                                headers: { "X-CSRFToken": csrf() } });
        if (!r.ok) throw 0;
        view.innerHTML = await r.text();
      } catch (e) { return edit(); }
    }
    function edit() {
      editing = true;
      ta.hidden = false;
      view.hidden = true;
      btn.textContent = ta.value.trim() ? "👁 Formatted view" : "";
      btn.hidden = !ta.value.trim();
      ta.focus();
    }
    ta.addEventListener("input", () => { if (editing) { btn.hidden = !ta.value.trim(); btn.textContent = "👁 Formatted view"; } });
    btn.addEventListener("click", () => (editing ? show() : edit()));
    btn.hidden = false;
    if (ta.hasAttribute("autofocus")) edit(); else show();
  }
  const init = (root) => (root || document).querySelectorAll("textarea[data-md]").forEach(setup);
  document.addEventListener("DOMContentLoaded", () => init());
  document.addEventListener("htmx:load", (e) => init(e.target));
})();
