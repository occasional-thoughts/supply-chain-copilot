"use strict";
// Every piece of text from the server is put on the page as plain text (textContent), never parsed as markup.
// Scenario names, customer names and the assistant's answer are untrusted text.

const $ = (id) => document.getElementById(id);
// The login token lives in sessionStorage: it disappears when the tab closes. (localStorage would keep it for good.)
// The page's content policy (script-src 'self') is what keeps other scripts from reading it.
sessionStorage.removeItem("copilot-key");  // the shared API key of earlier versions is gone
const state = { token: sessionStorage.getItem("copilot-token") || "", role: "", username: "", scenarios: [], selected: "baseline" };

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "onclick") node.addEventListener("click", v);
    else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c);
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}), "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const body = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const message = body && body.error ? body.error.message : `request failed (${response.status})`;
    const error = new Error(message);
    error.status = response.status;
    error.code = body && body.error ? body.error.code : "";
    if (response.status === 401 && state.token && path !== "/auth/login") logOut("Your session has ended. Please log in again.");
    throw error;
  }
  return body;
}

function showError(message) {
  const banner = $("banner");
  banner.textContent = message;
  banner.hidden = !message;
}

const pct = (ratio) => `${(100 * ratio).toFixed(1)}%`;
const signed = (n) => (n > 0 ? `+${n}` : `${n}`);
const money = (n) => Math.round(n).toLocaleString();

// ---- connection --------------------------------------------------------------

async function checkHealth() {
  const pill = $("health");
  try {
    const health = await (await fetch("/health")).json();
    pill.textContent = health.erp === "reachable" ? "API up, ERP reachable" : "API up, ERP unreachable";
    pill.className = "pill " + (health.erp === "reachable" ? "ok" : "bad");
  } catch {
    pill.textContent = "API unreachable";
    pill.className = "pill bad";
  }
}

function applyRole() {
  const loggedIn = Boolean(state.token);
  $("login").hidden = loggedIn;
  $("session").hidden = !loggedIn;
  $("who").textContent = loggedIn ? `${state.username} (${state.role})` : "";
  const canAsk = state.role === "planner" || state.role === "approver";
  $("question").disabled = !canAsk;
  $("send").disabled = !canAsk;
  $("question").placeholder = canAsk
    ? "What if the Chennai port is closed for 20 days?"
    : loggedIn ? "Your role (viewer) can read plans but not ask the assistant." : "Log in to ask the assistant.";
}

function logOut(message = "") {
  state.token = ""; state.role = ""; state.username = ""; state.scenarios = []; state.selected = "baseline";
  sessionStorage.removeItem("copilot-token");
  applyRole();
  renderScenarioList();
  $("kpi-table").querySelector("tbody").replaceChildren();
  $("detail").hidden = true;
  showError(message || "Log in to continue.");
}

async function start() {
  try {
    const me = await api("/auth/me");
    state.username = me.username; state.role = me.role;
  } catch {
    return;  // api() already logged out on 401 and showed why
  }
  applyRole();
  await refresh();
}

async function refresh(selectId) {
  showError("");
  try {
    const page = await api("/scenarios?page_size=500");
    state.scenarios = page.data;
    if (selectId) state.selected = selectId;
    if (state.selected !== "baseline" && !state.scenarios.some((s) => s.id === state.selected)) state.selected = "baseline";
    renderScenarioList();
    await renderKpiTable();
    await renderDetail();
  } catch (error) {
    showError(error.message);
  }
}

// ---- scenario list and KPI table --------------------------------------------------

function select(id) {
  state.selected = id;
  renderScenarioList();
  renderKpiTable();
  renderDetail();
}

function renderScenarioList() {
  const list = $("scenario-list");
  list.replaceChildren();
  const entries = [{ id: "baseline", name: "Current baseline", status: "" }, ...state.scenarios];
  for (const s of entries) {
    const title = el("div", {}, el("span", { class: "id" }, s.id === "baseline" ? "Baseline" : s.id));
    if (s.status) title.append(el("span", { class: `tag ${s.status}` }, s.status));
    const li = el("li", { class: s.id === state.selected ? "selected" : "", onclick: () => select(s.id) }, title);
    li.append(el("div", { class: "sub" }, s.id === "baseline" ? "what the ERP says today" : s.name));
    list.append(li);
  }
}

let kpiSeq = 0;
async function renderKpiTable() {
  const body = $("kpi-table").querySelector("tbody");
  const seq = ++kpiSeq;  // a newer render supersedes this one, so a slow old response cannot overwrite it
  const nodes = [];
  const ids = state.scenarios.slice(-9).map((s) => s.id);
  let rows;
  try {
    rows = ids.length ? await api("/compare?" + ids.map((i) => `ids=${encodeURIComponent(i)}`).join("&")) : null;
    if (!rows) {
      const base = await api("/scenarios/baseline/kpis");
      rows = [{ scenario_id: null, name: "Baseline", kpis: base.kpis, late_orders_delta: 0, newly_late: [], recovered: [], extra_cost: 0 }];
    }
  } catch (error) {
    showError(error.message);
    return;
  }
  if (seq !== kpiSeq) return;
  for (const r of rows) {
    const id = r.scenario_id || "baseline";
    const isBase = id === "baseline";
    const delta = r.late_orders_delta;
    const tr = el("tr", { class: id === state.selected ? "selected" : "", onclick: () => select(id) });
    tr.append(
      el("td", {}, isBase ? "Baseline" : `${id}  ${r.name}`),
      el("td", { class: "num" }, pct(r.kpis.on_time_rate)),
      el("td", { class: "num" }, String(r.kpis.orders_late)),
      el("td", { class: "num " + (delta > 0 ? "worse" : delta < 0 ? "better" : "") }, isBase ? "" : signed(delta)),
      el("td", { class: "num" }, String(r.kpis.total_late_days)),
      el("td", { class: "num" }, isBase ? "" : String(r.newly_late.length)),
      el("td", { class: "num" }, isBase ? "" : String(r.recovered.length)),
      el("td", { class: "num" }, isBase ? "" : money(r.extra_cost)),
    );
    nodes.push(tr);
  }
  body.replaceChildren(...nodes);
}

// ---- scenario detail and approval -------------------------------------------------

let detailSeq = 0;
async function renderDetail() {
  const detail = $("detail");
  const seq = ++detailSeq;
  if (state.selected === "baseline") { detail.hidden = true; return; }
  let scenario, orders;
  try {
    scenario = await api(`/scenarios/${encodeURIComponent(state.selected)}`);
    orders = await api(`/scenarios/${encodeURIComponent(state.selected)}/orders?late_only=true&page_size=500`);
  } catch (error) {
    showError(error.message);
    return;
  }
  if (seq !== detailSeq) return;
  detail.hidden = false;
  $("detail-title").textContent = `${scenario.id}: ${scenario.name}`;
  $("detail-meta").textContent =
    `${scenario.status}` + (scenario.parent_id ? `, a fix tested on ${scenario.parent_id}` : "") +
    (scenario.committed_by ? `, approved by ${scenario.committed_by}` : "");
  const changes = $("detail-changes");
  changes.replaceChildren();
  for (const c of scenario.changes) {
    const { type, ...rest } = c;
    changes.append(el("li", {}, el("strong", {}, type), " " + Object.entries(rest).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ")));
  }
  const approve = $("approve");
  const mayApprove = state.role === "approver";  // the server enforces this; hiding the button is only courtesy
  approve.hidden = scenario.status !== "draft" || !mayApprove;
  $("approve-box").hidden = scenario.status !== "draft" || !mayApprove;
  approve.onclick = () => approveScenario(scenario);

  const body = $("orders-table").querySelector("tbody");
  const rowsOut = [];
  const worst = orders.data.slice().sort((a, b) => b.late_days - a.late_days || a.order_id.localeCompare(b.order_id)).slice(0, 15);
  for (const o of worst) {
    const tr = el("tr");
    tr.append(
      el("td", {}, o.order_id), el("td", {}, o.customer), el("td", {}, o.item_id), el("td", {}, o.due_date),
      el("td", {}, o.ready_date), el("td", { class: "num worse" }, String(o.late_days)),
      el("td", {}, o.cause_chain[o.cause_chain.length - 1] || ""),
    );
    rowsOut.push(tr);
  }
  if (!worst.length) rowsOut.push(el("tr", {}, el("td", { colspan: "7" }, "No late orders in this scenario.")));
  body.replaceChildren(...rowsOut);
}

async function approveScenario(scenario) {
  if (!window.confirm(`Approve ${scenario.id} (${scenario.name}) as the new baseline?\n\nIt will be recorded as approved by ${state.username}.`)) return;
  try {
    const out = await api(`/scenarios/${encodeURIComponent(scenario.id)}/commit`, { method: "POST" });
    await refresh(scenario.id);
    showError("");
    addMessage("bot", `${scenario.id} approved by ${out.approved_by}. The baseline is now version ${out.baseline_version}.`);
  } catch (error) {
    showError(error.message);
  }
}

// ---- assistant chat --------------------------------------------------------------

const EXAMPLES = [
  "What if the Chennai port is closed for 20 days, and what can we do about it?",
  "How much worse is a 30 day Chennai closure than a 10 day one?",
  "Which orders are hurt most if Mumbai closes for 3 weeks?",
];

function addMessage(kind, text) {
  const node = el("div", { class: `msg ${kind}` });
  node.textContent = text;
  $("transcript").append(node);
  node.scrollIntoView({ block: "nearest" });
  return node;
}

function renderReply(node, reply) {
  node.className = "msg bot";
  node.textContent = reply.answer;
  if (reply.ungrounded.length) {
    node.append(el("div", { class: "warn" }, `Check these figures: ${reply.ungrounded.join(", ")} could not be traced to any calculation the assistant ran.`));
  }
  if ((reply.sources || []).length) {
    const list = el("ul");
    for (const src of reply.sources) {
      const figures = reply.figures.filter((f) => f.origin !== "question" && f.refs.includes(src.ref)).map((f) => f.text);
      const args = Object.keys(src.arguments || {}).length ? " " + JSON.stringify(src.arguments) : "";
      list.append(el("li", {}, `[${src.ref}] `, el("code", {}, src.tool), args, src.headline ? `: ${src.headline}` : "", figures.length ? `  (figures: ${figures.join(", ")})` : ""));
    }
    node.append(el("details", { open: "" }, el("summary", {}, `Sources (${reply.sources.length})`), list));
  }
  if (reply.scenarios_created.length) {
    const box = el("div", { class: "created" }, "Created: ");
    for (const id of reply.scenarios_created) box.append(el("button", { type: "button", class: "secondary", onclick: () => select(id) }, id));
    node.append(box);
  }
  if (reply.steps.length) {
    const list = el("ul");
    for (const s of reply.steps) {
      const args = Object.keys(s.arguments || {}).length ? " " + JSON.stringify(s.arguments) : "";
      const item = el("li", {}, el("code", {}, s.kind === "final" ? "answer" : s.action || s.kind), args + (s.summary ? "  " + s.summary : ""));
      list.append(item);
    }
    node.append(el("details", {}, el("summary", {}, `What the assistant did (${reply.steps.length} steps)`), list));
  }
}

async function ask(question) {
  const send = $("send");
  send.disabled = true;
  addMessage("user", question);
  const pending = addMessage("bot pending", "Working on it…");
  const started = Date.now();
  const timer = setInterval(() => { pending.textContent = `Working on it… ${Math.round((Date.now() - started) / 1000)}s`; }, 1000);
  let reply = null;
  let failure = null;
  try {
    reply = await api("/agent/chat", { method: "POST", body: JSON.stringify({ question }) });
  } catch (error) {
    failure = error;
  } finally {
    clearInterval(timer);  // stop the clock before anything else touches the bubble
  }
  if (reply) {
    renderReply(pending, reply);
    await refresh(reply.scenarios_created[0]);
  } else {
    pending.className = "msg bot";
    pending.textContent = failure.code === "llm_unavailable"
      ? `The language model is not reachable. Is Ollama running? (${failure.message})`
      : failure.message;
  }
  send.disabled = false;
}

// ---- wiring ------------------------------------------------------------------

$("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const out = await api("/auth/login", { method: "POST", body: JSON.stringify({ username: $("username").value.trim(), password: $("password").value }) });
    state.token = out.access_token;
    sessionStorage.setItem("copilot-token", state.token);
    $("password").value = "";
    showError("");
    checkHealth();
    await start();
  } catch (error) {
    $("password").value = "";
    showError(error.message);
  }
});
$("logout").addEventListener("click", () => logOut("Logged out."));
$("ask").addEventListener("submit", (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  if (question.length < 3) return;
  $("question").value = "";
  ask(question);
});
$("question").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); $("ask").requestSubmit(); }
});
for (const text of EXAMPLES) {
  $("examples").append(el("button", { type: "button", class: "secondary", onclick: () => { $("question").value = text; $("question").focus(); } }, text));
}
checkHealth();
applyRole();
if (state.token) start(); else showError("Log in to continue.");
