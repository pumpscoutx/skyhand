// "Model" settings: pick how Skyhand thinks, connect it, prove it works.
// Shared by the extension (ui/app.js) and the desktop app (desktop/web): keep
// the two copies identical (tests/test_desktop.py checks).
//
// api = { request(msg) -> Promise<reply>, on(fn(msg)), openUrl(url) }

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const ICONS = {
  plan: '<path d="M12 3l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.4 6.8 19.1l1-5.8L3.5 9.2l5.9-.9z"/>',
  signin: '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3"/>',
  key: '<circle cx="7.5" cy="15.5" r="4.5"/><path d="M10.7 12.3 20 3M16 7l3 3M14 9l2 2"/>',
  local: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
  custom: '<path d="M4 6h16M4 12h16M4 18h10"/><circle cx="18" cy="18" r="2"/>',
  demo: '<path d="M8 5v14l11-7z"/>',
};

export function mountModels(root, api) {
  let st = null; // models.state
  let open = null; // choice id being configured
  let draft = {}; // { key, model, base_url }
  let tested = {}; // choice id -> models.tested
  let busy = "";
  let browsing = false; // show every provider (always, until a real model is connected)

  let more = false; // nothing connected yet: the first few ways to start, the others behind one click
  const FIRST = 3;

  root.innerHTML = `
    <div class="card group models">
      <div class="models-head"><h3>Model</h3><span class="model-chip" data-ready="false"><i></i><span></span></span></div>
      <div class="row models-now"><p class="muted models-current"></p><button class="link models-change" hidden>Change</button></div>
      <div class="choices" role="list"></div>
      <div class="configure" hidden></div>
      <details class="models-why"><summary>Can I use my Gemini subscription?</summary><p class="muted"></p></details>
    </div>`;
  const $ = (s) => root.querySelector(s);

  function render() {
    if (!st) {
      $(".models-current").textContent = "Loading…";
      return;
    }
    const cur = st.current;
    const chip = $(".model-chip");
    chip.dataset.ready = String(cur.ready);
    chip.querySelector("span").textContent = cur.ready ? "Ready" : "Needs setup";
    $(".models-current").innerHTML = cur.ready
      ? `Using <b>${esc(cur.name)}</b>${cur.model ? ` · <code>${esc(cur.model)}</code>` : ""}${cur.key_source ? ` <span class="faint">· key in ${esc(cur.key_source)}</span>` : ""}`
      : "Connect one of these and you're ready. It takes a minute, once.";
    if (cur.ready && cur.vendor && cur.vendor.endsWith("-plan")) $(".models-current").innerHTML = `Using your <b>${esc(cur.name)}</b>${cur.model && cur.model !== "default" ? ` · <code>${esc(cur.model)}</code>` : ""}`;
    $(".models-why p").textContent = st.not_possible;
    // Connected to a real model: keep the card to one line until the user wants to change it.
    const settled = cur.ready && cur.choice !== "fake" && !browsing && !open;
    $(".models-change").hidden = !settled;
    $(".choices").hidden = settled;
    $(".models-why").hidden = settled;

    const few = !cur.ready && !more && !(open && st.choices.findIndex((c) => c.id === open) >= FIRST);
    $(".choices").innerHTML = st.choices.filter((c, i) => !few || i < FIRST).map((c) => {
      const active = cur.choice === c.id;
      const plan = c.plan || {};
      const planOk = c.kind === "plan" && plan.installed && plan.signed_in;
      const state = c.kind === "plan" ? (planOk ? "Connected" : plan.installed ? "Sign in" : "Connect")
        : c.kind === "local" ? (c.running ? "Running" : "Not running")
        : c.kind === "demo" ? "No key" : c.key_saved ? `Connected ${esc(c.key_hint)}` : c.kind === "signin" ? "Sign in" : "Add key";
      return `<button class="choice" role="listitem" data-id="${c.id}" data-active="${active}" data-open="${open === c.id}">
        <span class="choice-icon"><svg viewBox="0 0 24 24">${ICONS[c.kind]}</svg></span>
        <span class="choice-body"><b>${esc(c.name)}${c.badge ? `<em>${esc(c.badge)}</em>` : ""}</b><span>${esc(c.blurb)}</span></span>
        <span class="choice-state" data-ok="${c.kind === "demo" || c.key_saved || !!c.running || planOk}">${active ? "In use" : state}</span>
      </button>`;
    }).join("");
    if (few && st.choices.length > FIRST) {
      $(".choices").insertAdjacentHTML("beforeend", `<button class="link models-more" type="button">More ways to connect</button>`);
      $(".models-more").onclick = () => { more = true; render(); };
    }
    for (const b of root.querySelectorAll(".choice")) b.addEventListener("click", () => toggle(b.dataset.id));
    $(".models-change").onclick = () => { browsing = true; render(); };
    renderConfigure();
  }

  function toggle(id) {
    open = open === id ? null : id;
    const c = st.choices.find((x) => x.id === id);
    draft = { key: "", model: st.current.choice === id ? st.current.model : c.default_model, base_url: c.kind === "custom" ? c.base_url : "" };
    render();
    if (open) {
      root.querySelector(".configure").scrollIntoView({ block: "nearest", behavior: "smooth" });
      if (c.kind === "local" || c.key_saved || (c.kind === "plan" && c.plan && c.plan.signed_in)) test();
    }
  }

  function renderConfigure() {
    const box = $(".configure");
    const c = open && st.choices.find((x) => x.id === open);
    if (!c) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const t = tested[c.id];
    const models = t && t.ok ? [...new Set([...(t.vision || []), ...c.suggested.filter((m) => (t.models || []).includes(m))])] : [];
    const list = [...new Set([...c.suggested, ...models, ...(t && t.ok ? t.models : [])])].slice(0, 300);
    const keyRow = c.kind === "key" || c.kind === "signin" || c.kind === "custom";
    const plan = c.plan || {};
    const planReady = c.kind === "plan" && plan.installed && plan.signed_in;
    box.innerHTML = `
      ${c.kind === "plan" && !planReady ? `
        <button class="btn primary wide connect"${busy ? " disabled" : ""}><svg viewBox="0 0 24 24">${ICONS.plan}</svg>${busy === "connect" ? "Connecting…" : plan.installed ? `Sign in to your ${esc(c.name)}` : `Connect your ${esc(c.name)}`}</button>
        <p class="muted small">${plan.installed ? "Opens the official sign-in page in your browser." : "Installs the maker's official app, then opens its sign-in page in your browser."} Your sign-in stays with that app: Skyhand never sees it.</p>` : ""}
      ${c.kind === "signin" ? `
        <button class="btn primary wide signin"><svg viewBox="0 0 24 24">${ICONS.signin}</svg>Sign in with ${esc(c.name)}</button>
        <p class="muted small">Opens ${esc(c.name)} in your browser. Approve, and Skyhand gets its own key on your account. You can revoke it there any time.</p>
        <div class="or"><span>or paste a key</span></div>` : ""}
      ${c.kind === "custom" ? `<label class="field"><span>Server address</span><input class="m-url" spellcheck="false" placeholder="https://api.groq.com/openai/v1" value="${esc(draft.base_url)}"></label>` : ""}
      ${keyRow ? `<label class="field"><span>${c.kind === "custom" ? "API key (if the server needs one)" : "API key"}
          ${c.key_url ? `<a class="link getkey" href="#">Get a key ↗</a>` : ""}</span>
          <input class="m-key" type="password" autocomplete="off" spellcheck="false" value="${esc(draft.key)}" placeholder="${c.key_saved ? `Saved (${esc(c.key_hint)}) · paste to replace` : esc(c.key_prefix ? c.key_prefix + "…" : "Paste your key")}"></label>` : ""}
      ${c.kind === "local" && !c.running ? `<p class="notice">${esc(c.name)} isn't running. ${c.id === "ollama" ? `Install it from ollama.com, then run <code>ollama pull ${esc(c.suggested[0] || "qwen2.5vl:7b")}</code>.` : "Open LM Studio and start its local server."}</p>` : ""}
      ${c.kind !== "demo" && (c.kind !== "plan" || planReady) ? `<label class="field"><span>Model</span>
          <input class="m-model" list="m-list-${c.id}" spellcheck="false" value="${esc(draft.model)}" placeholder="${esc(c.default_model || "model id")}">
          <datalist id="m-list-${c.id}">${list.map((m) => `<option value="${esc(m)}">`).join("")}</datalist></label>
          <p class="faint small">Fast models that can see images work best. ${t && t.ok && t.models.length ? `${t.models.length} models on this account${t.vision && t.vision.length ? `, ${t.vision.length} see images` : ""}.` : ""}</p>` : ""}
      ${t ? `<p class="test-result" data-ok="${t.ok}">${esc(t.message)}${t.credit ? ` · ${esc(t.credit)}` : ""}</p>` : ""}
      <div class="row">
        ${c.key_saved && keyRow ? `<button class="link forget">Remove saved key</button>` : "<span></span>"}
        <span class="row tight">
          ${c.kind !== "demo" && (c.kind !== "plan" || planReady) ? `<button class="btn ghost test"${busy ? " disabled" : ""}>${busy === "test" ? "Testing…" : "Test"}</button>` : ""}
          ${c.kind === "plan" && !planReady ? "" : `<button class="btn primary use"${busy ? " disabled" : ""}>`}${c.kind === "plan" && !planReady ? "" : `${busy === "save" ? "Saving…" : st.current.choice === c.id ? "Save" : c.kind === "plan" ? "Use my plan" : "Use this model"}</button>`}
        </span>
      </div>`;
    const on = (sel, ev, fn) => box.querySelector(sel)?.addEventListener(ev, fn);
    on(".m-key", "input", (e) => (draft.key = e.target.value.trim()));
    on(".m-model", "input", (e) => (draft.model = e.target.value.trim()));
    on(".m-url", "input", (e) => (draft.base_url = e.target.value.trim()));
    on(".m-key", "keydown", (e) => e.key === "Enter" && test());
    on(".getkey", "click", (e) => { e.preventDefault(); api.openUrl(c.key_url); });
    on(".signin", "click", signin);
    on(".connect", "click", connect);
    on(".test", "click", test);
    on(".use", "click", save);
    on(".forget", "click", forget);
  }

  async function call(msg) {
    try {
      const r = await api.request(msg);
      if (r.type === "models.error" || r.type === "error") throw new Error(r.message);
      return r;
    } catch (e) {
      tested[open] = { ok: false, message: e.message || String(e) };
      return null;
    }
  }

  async function test() {
    if (!open) return;
    busy = "test";
    renderConfigure();
    const r = await call({ type: "models.test", choice: open, key: draft.key, model: draft.model, base_url: draft.base_url });
    if (r) tested[r.choice] = r;
    busy = "";
    renderConfigure();
  }

  async function save() {
    if (!open) return;
    const id = open;
    busy = "save";
    renderConfigure();
    const c = st.choices.find((x) => x.id === id);
    // Prove it first, unless it's the demo: a saved model that cannot answer is worse than none.
    if (c.kind !== "demo") {
      const r = await call({ type: "models.test", choice: id, key: draft.key, model: draft.model, base_url: draft.base_url });
      if (r) tested[id] = r;
      if (!r || !r.ok) {
        busy = "";
        renderConfigure();
        return;
      }
    }
    const r = await call({ type: "models.save", choice: id, key: draft.key, model: draft.model, base_url: draft.base_url });
    busy = "";
    if (r) {
      st = r;
      open = null;
      browsing = false;
      draft = {};
    }
    render();
  }

  async function forget() {
    const r = await call({ type: "models.forget", choice: open });
    if (r) {
      st = r;
      delete tested[open];
    }
    render();
  }

  async function signin() {
    const r = await call({ type: "models.signin", choice: open });
    if (r && r.url) {
      api.openUrl(r.url);
      tested[open] = { ok: true, message: "Finish signing in in your browser. This updates by itself." };
    }
    renderConfigure();
  }

  async function connect() {
    const id = open;
    busy = "connect";
    renderConfigure();
    const r = await call({ type: "models.plan.connect", choice: id });
    busy = "";
    if (r) tested[id] = { ok: r.step !== "failed", message: r.message };
    if (r && r.step === "connected") await refresh();
    else renderConfigure();
  }

  async function refresh() {
    const r = await call({ type: "models.state" });
    if (r) st = r;
    render();
  }

  api.on((msg) => {
    if (msg.type === "models.signed_in") {
      if (open) tested[open] = { ok: msg.ok, message: msg.message };
      const isPlan = msg.choice && st && (st.choices.find((x) => x.id === msg.choice) || {}).kind === "plan";
      if (msg.ok && !isPlan) { open = null; browsing = false; }
      // A plan that just connected stays open: pick its model, then "Use my plan".
      refresh().then(() => { if (msg.ok && isPlan && open === msg.choice) test(); });
    }
  });
  render();
  refresh();
  return { refresh };
}
