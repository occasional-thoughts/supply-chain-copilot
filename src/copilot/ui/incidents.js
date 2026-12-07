"use strict";
// Incidents page. Every piece of text from the server goes on the page as plain text (textContent), never as markup.
// Incident notes, port names and the memo's summary can all be untrusted.

const $ = (id) => document.getElementById(id);
sessionStorage.removeItem("copilot-key");
const state = { token: sessionStorage.getItem("copilot-token") || "", role: "", username: "", incidents: [], selected: "", timer: null };
const WORKING = ["received", "investigating"];
const NO_REINVESTIGATE = [...WORKING, "approved", "rejected"];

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
  const type = response.headers.get("content-type") || "";
  const body = response.status === 204 ? null : type.includes("json") ? await response.json().catch(() => null) : await response.text();
  if (!response.ok) {
    const error = new Error(body && body.error ? body.error.message : `request failed (${response.status})`);
    error.status = response.status;
    error.code = body && body.error ? body.error.code : "";
    if (response.status === 401 && state.token && path !== "/auth/login") logOut("Your session has ended. Please log in again.");
    throw error;
  }
  return body;
}

function showError(message) {
  $("banner").textContent = message;
  $("banner").hidden = !message;
}

const money = (n) => Math.round(n).toLocaleString();
const words = (status) => status.replaceAll("_", " ");

// ---- connection and login ----------------------------------------------------------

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
  const canReport = state.role === "planner" || state.role === "approver";
  for (const id of ["port", "days", "start", "report-send"]) $(id).disabled = !canReport;
  $("report-hint").textContent = canReport
    ? "The system investigates on its own (seconds to under a minute) and changes nothing until an approver decides."
    : loggedIn ? "Your role (viewer) can read incidents but not report them." : "Log in to report an incident.";
}

function logOut(message = "") {
  clearTimeout(state.timer);
  state.token = ""; state.role = ""; state.username = ""; state.incidents = []; state.selected = "";
  sessionStorage.removeItem("copilot-token");
  applyRole();
  renderList();
  renderMemo();
  showError(message || "Log in to continue.");
}

async function start() {
  try {
    const me = await api("/auth/me");
    state.username = me.username; state.role = me.role;
  } catch {
    return;
  }
  applyRole();
  await refresh();
}

// ---- the list ----------------------------------------------------------------------

async function refresh() {
  clearTimeout(state.timer);
  if (!state.token) return;
  try {
    state.incidents = (await api("/incidents?page_size=200")).data;
    if (state.selected && !state.incidents.some((i) => i.id === state.selected)) state.selected = "";
    showError("");
    renderList();
    renderMemo();
  } catch (error) {
    showError(error.message);
  }
  if (state.incidents.some((i) => WORKING.includes(i.status))) state.timer = setTimeout(refresh, 3000);
}

function select(id) {
  state.selected = id;
  $("copy-note").textContent = "";
  renderList();
  renderMemo();
}

function renderList() {
  const list = $("incident-list");
  list.replaceChildren();
  $("incident-empty").hidden = state.incidents.length > 0 || !state.token;
  for (const i of state.incidents) {
    const title = el("div", {}, el("span", { class: "id" }, i.id), el("span", { class: `tag ${i.status}` }, words(i.status)));
    const li = el("li", { class: i.id === state.selected ? "selected" : "", onclick: () => select(i.id) }, title);
    li.append(el("div", { class: "sub" }, `${i.port} closed ${i.days} days, reported by ${i.created_by}`));
    list.append(li);
  }
}

// ---- the memo ----------------------------------------------------------------------

function rows(table, data) {
  table.querySelector("tbody").replaceChildren(...data.map((cells) => {
    const tr = el("tr", cells.picked ? { class: "picked" } : {});
    cells.values.forEach((v, n) => tr.append(el("td", { class: n === 0 && cells.firstText ? "" : "num" }, String(v))));
    return tr;
  }));
}

function listOf(id, items) {
  $(id).replaceChildren(...items.map((t) => el("li", {}, t)));
}

function renderMemo() {
  const incident = state.incidents.find((i) => i.id === state.selected);
  $("nothing-selected").hidden = Boolean(incident);
  $("memo").hidden = !incident;
  if (!incident) return;
  const memo = incident.memo;
  $("memo-title").textContent = `${incident.id}: ${incident.port} closed ${incident.days} days` + (incident.start_in_days ? `, starting in ${incident.start_in_days} days` : "");
  let status = `${words(incident.status)}, reported by ${incident.created_by} (${incident.source})`;
  if (incident.decided_by) status += `; ${incident.status === "approved" ? "approved" : "rejected"} by ${incident.decided_by}` + (incident.decision_note ? `: "${incident.decision_note}"` : "");
  $("memo-status").textContent = status;
  $("memo-error").hidden = !incident.error;
  $("memo-error").textContent = incident.error;
  const working = WORKING.includes(incident.status);
  $("memo-headline").textContent = memo ? memo.headline + (memo.summary_source === "language model" ? "  (summary written by the language model and checked against the numbers)" : "") : working ? "Investigating… this page updates by itself." : "";

  const mayDecide = state.role === "approver";
  const decidable = ["awaiting_approval", "no_action_needed", "no_response_found"].includes(incident.status);
  $("decision-box").hidden = !(mayDecide && decidable);
  $("approve").hidden = incident.status !== "awaiting_approval";
  $("approval-effect").textContent = memo && memo.approval_effect ? memo.approval_effect : "";
  $("again-box").hidden = NO_REINVESTIGATE.includes(incident.status) || !(state.role === "planner" || state.role === "approver");
  $("copy").hidden = !memo;
  $("approve").onclick = () => decide(incident, "approve");
  $("reject").onclick = () => decide(incident, "reject");
  $("again").onclick = () => again(incident);
  $("copy").onclick = () => copyMemo(incident);

  for (const id of ["impact-table", "options-table", "standard-table"]) $(id).querySelector("tbody").replaceChildren();
  $("recommendation").hidden = true;
  listOf("causes", []);
  listOf("assumptions", []);
  if (!memo) return;

  const i = memo.impact;
  const impact = [{ values: ["Normal plan", i.late_before, `${i.on_time_before}%`], firstText: true }, { values: [`With ${memo.situation.port} closed`, i.late_after_disruption, `${i.on_time_after_disruption}%`], firstText: true }];
  rows($("impact-table"), impact);
  listOf("causes", memo.root_causes.map((c) => `${c.material}: ${c.orders_made_later} orders made later`));
  listOf("assumptions", memo.assumptions);

  const r = memo.recommendation;
  if (!r) return;
  $("recommendation").hidden = false;
  $("rec-summary").textContent = `${r.fixes.length} changes leave ${r.late_orders} orders late (${r.on_time_percent}% on time) for an extra cost of ${money(r.extra_cost)}; ${r.orders_rescued} orders rescued. ` +
    `Target ${r.target_on_time_percent}% on time: ${r.target_reached ? "reached" : "NOT reached"}. Saved as scenario ${r.scenario_id}.`;
  listOf("rec-fixes", r.fixes);
  rows($("options-table"), memo.options.map((o) => ({ values: [o.changes, o.late_orders, `${o.on_time_percent}%`, money(o.extra_cost), o.selected ? "recommended" : ""], picked: o.selected })));
  rows($("standard-table"), memo.standard_fixes.map((s) => ({ values: [s.name, s.late_orders, `${s.on_time_percent}%`, money(s.extra_cost)], firstText: true })));
}

// ---- actions -----------------------------------------------------------------------

async function decide(incident, verb) {
  const note = $("decision-note").value.trim();
  const text = verb === "approve"
    ? `Approve the recommended response to ${incident.id} as the new baseline?\n\nThe closure itself also becomes part of the baseline. It will be recorded as approved by ${state.username}.`
    : `Reject ${incident.id}? The baseline will not change.`;
  if (!window.confirm(text)) return;
  try {
    const out = await api(`/incidents/${encodeURIComponent(incident.id)}/${verb}`, { method: "POST", body: JSON.stringify({ note }) });
    $("decision-note").value = "";
    await refresh();
    showError("");
    if (out.baseline_version) $("memo-status").textContent += `. The baseline is now version ${out.baseline_version}.`;
  } catch (error) {
    showError(error.status === 409 ? `${error.message}` : error.message);
    await refresh();
  }
}

async function again(incident) {
  try {
    await api(`/incidents/${encodeURIComponent(incident.id)}/reinvestigate`, { method: "POST" });
    await refresh();
  } catch (error) {
    showError(error.message);
  }
}

async function copyMemo(incident) {
  try {
    const text = await api(`/incidents/${encodeURIComponent(incident.id)}/memo`);
    await navigator.clipboard.writeText(text);
    $("copy-note").textContent = "Copied.";
  } catch (error) {
    $("copy-note").textContent = "Could not copy: " + error.message;
  }
}

// ---- wiring ------------------------------------------------------------------------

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
$("report").addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = { port: $("port").value.trim(), days: Number($("days").value), start_in_days: Number($("start").value), source: "web page" };
  $("report-send").disabled = true;
  try {
    const incident = await api("/incidents", { method: "POST", body: JSON.stringify(body) });
    state.selected = incident.id;
    showError("");
    await refresh();
  } catch (error) {
    showError(error.message);
  } finally {
    $("report-send").disabled = !(state.role === "planner" || state.role === "approver");
  }
});
checkHealth();
applyRole();
if (state.token) start(); else showError("Log in to continue.");
