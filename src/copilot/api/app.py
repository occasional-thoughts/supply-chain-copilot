"""The Copilot API.

It pulls the customer's data from the ERP over HTTP, lets clients create and
compare what-if scenarios, and only changes the baseline when a named person
approves a scenario. Approval triggers signed webhooks.

Who may do what (the role is checked on every request, from the database):
    viewer    read scenarios, plans, comparisons
    planner   + create and change what-if scenarios, ask the assistant
    approver  + commit to the baseline, refresh it, webhooks, read the audit logs
Log in at POST /auth/login to get a token; send it as "Authorization: Bearer <token>".
The named approver on a commit is the logged-in user, never a name the client types.

Run it with scripts/dev_up.sh, which creates the secrets and demo users on first use (see README), or by hand:
    COPILOT_JWT_SECRET=<48+ random characters> ERP_API_KEY=... ERP_BASE_URL=http://127.0.0.1:8100 \\
    .venv/bin/uvicorn copilot.api.app:app --port 8000
Then open http://127.0.0.1:8000/docs
"""

from __future__ import annotations

import os
import secrets
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from pathlib import Path

import httpx
import structlog
from fastapi import BackgroundTasks, Depends, FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.exc import DBAPIError
from fastapi.staticfiles import StaticFiles

from copilot.observability import ApiMetrics, install_observability
from copilot.agent import Agent, LLMClient, OllamaClient, Toolbox
from copilot.api.erp_client import ErpClient, ErpError
from copilot.api.repository import Repository, WebhookRecord
from copilot.api.schemas import (
    AddChangesIn,
    ChatIn,
    ChatOut,
    ChatFigureOut,
    ChatSourceOut,
    ChatStepOut,
    CommitIn,
    CommitOut,
    IncidentDecisionIn,
    IncidentDecisionOut,
    IncidentIn,
    IncidentOut,
    CompareRowOut,
    CreateScenarioIn,
    EventOut,
    FixOut,
    HealthOut,
    KpisOut,
    LoginIn,
    MeOut,
    OrderResultOut,
    PlannedOrderOut,
    ScenarioOut,
    SecurityEventOut,
    TokenOut,
    WebhookCreatedOut,
    WebhookIn,
    WebhookOut,
)
from copilot.api.security import (
    Gate,
    Principal,
    RateLimiter,
    RequestLimits,
    Role,
    SecurityHeaders,
    SecuritySettings,
    TokenService,
    clean_for_log,
    require_role,
    spend_time_like_a_password_check,
    too_many,
    verify_password,
)
from copilot.api.webhooks import WebhookDispatcher, check_webhook_target, resolve_host
from copilot.response import Incident, IncidentBook, IncidentStateError, StaleIncident, approve as approve_incident, investigate, memo_markdown, reject as reject_incident
from copilot.scenarios import Scenario, ScenarioStore, change_from_dict, compare, propose_fixes
from copilot.web_common import (
    ApiError,
    ErrorResponse,
    error_body,
    Page,
    PageParams,
    install_error_handlers,
    paginate,
)

log = structlog.get_logger("copilot.api")

NOT_FOUND = {404: {"model": ErrorResponse, "description": "Scenario not found"}}
INCIDENT_NOT_FOUND = {404: {"model": ErrorResponse, "description": "Incident not found"}}

# Documented on every protected route, so the OpenAPI spec shows them.
STANDARD_ERRORS = {
    401: {"model": ErrorResponse, "description": "Not logged in, or the token is invalid or expired"},
    403: {"model": ErrorResponse, "description": "Logged in, but the role is too low for this route"},
    422: {"model": ErrorResponse, "description": "The request did not match the expected format"},
    429: {"model": ErrorResponse, "description": "Too many requests; see the Retry-After header"},
}


_LOGIN_RESULTS = {"login_ok": "ok", "login_failed": "failed", "login_blocked": "blocked"}
_ALARMING = {"login_failed", "login_blocked", "access_denied"}


def create_app(
    jwt_secret: str | None = None,
    erp_client: ErpClient | None = None,
    repository: Repository | None = None,
    dispatcher: WebhookDispatcher | None = None,
    llm: LLMClient | None = None,
    security: SecuritySettings | None = None,
    resolver=resolve_host,
    advisor=None,
    incident_search: dict | None = None,
    incident_llm: LLMClient | None = None,
) -> FastAPI:
    settings = security or SecuritySettings.from_env()
    secret = jwt_secret or settings.jwt_secret
    if not secret:
        raise RuntimeError("COPILOT_JWT_SECRET is not set. Set it (48+ random characters), or pass jwt_secret=... when creating the app.")
    tokens = TokenService(secret, settings.token_minutes, settings.token_clock)  # refuses a short secret

    if erp_client is None:
        erp_url, erp_key = os.environ.get("ERP_BASE_URL"), os.environ.get("ERP_API_KEY")
        if not erp_url or not erp_key:
            raise RuntimeError("ERP_BASE_URL and ERP_API_KEY must be set (or pass erp_client=...).")
        erp_client = ErpClient(httpx.Client(base_url=erp_url), erp_key)
    repo = repository or Repository(os.environ.get("COPILOT_DATABASE_URL") or os.environ.get("COPILOT_DB_PATH", "copilot.db"))
    sender = dispatcher or WebhookDispatcher()
    assistant_llm = llm or OllamaClient(
        model=os.environ.get("COPILOT_MODEL", "qwen3:8b"),
        base_url=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"),
    )

    # The language model may write the short summary at the top of a decision memo (checked, with a template fallback). Opt in:
    narrator = incident_llm or (assistant_llm if os.environ.get("COPILOT_INCIDENT_NARRATION") == "1" else None)

    if advisor is None and os.environ.get("COPILOT_STOCK_ADVISOR") == "1":  # opt in: needs the M5 and Olist data folder on this machine
        try:
            from copilot.inventory.advisor import StockAdvisor

            advisor = StockAdvisor.from_data()
            reason = "" if advisor else "data folder not found"
        except Exception as exc:  # a missing library or data folder must not stop the service
            reason = f"{type(exc).__name__}: {exc}"[:200]
        if advisor is None:
            log.warning("stock_advisor_unavailable", reason=reason)

    app = FastAPI(
        title="Supply Chain Disruption Copilot API",
        version="1.0.0",
        description=(
            "Create what-if scenarios on top of the customer's baseline plan, compare them, "
            "and commit one to the baseline with a named approver. "
            "Log in at POST /auth/login and send the token as 'Authorization: Bearer <token>'. "
            "Roles: viewer (read), planner (+ create scenarios, ask the assistant), approver (+ commit, webhooks, audit logs). "
            "Only /health and /auth/login need no token. Lists are paginated. "
            "Errors always look like {\"error\": {\"code\": ..., \"message\": ...}}."
        ),
    )
    install_error_handlers(app)

    @app.exception_handler(DBAPIError)
    async def _database_down(request: Request, exc: DBAPIError) -> JSONResponse:
        # The database is unreachable or refused the request. Say so plainly (503: try again later) instead of a
        # generic 500, and log one short line instead of a stack trace for every request that arrives meanwhile.
        log.error("database_unavailable", reason=type(exc.orig).__name__ if exc.orig else type(exc).__name__, path_template=getattr(request.scope.get("route"), "path", None))
        return JSONResponse(status_code=503, content=error_body("database_unavailable", "the database cannot be reached right now; try again shortly"))

    state = SimpleNamespace(store=None, book=IncidentBook())
    investigation_slot = threading.Lock()  # one investigation at a time: each takes seconds of CPU
    lock = threading.RLock()  # one request at a time touches the store and the database
    limiter = RateLimiter(settings.limiter_clock) if settings.limiter_clock else RateLimiter()

    def find_user(username: str):
        with lock:
            return repo.get_user(username)

    def security_log(event: str, username: str, detail: str = "") -> None:
        username, detail = clean_for_log(username, 64), clean_for_log(detail, 300)
        with lock:
            repo.add_security_event(event, username, detail)
        log.warning("security_event", kind=event, username=username, detail=detail) if event in _ALARMING else log.info(
            "security_event", kind=event, username=username, detail=detail
        )
        if event in _LOGIN_RESULTS:
            metrics.logins.labels(_LOGIN_RESULTS[event]).inc()
        elif event == "access_denied":
            metrics.denied.inc()

    app.state.gate = Gate(tokens, find_user, security_log)
    app.state.limiter = limiter
    viewer, planner, approver = require_role(Role.viewer), require_role(Role.planner), require_role(Role.approver)
    # Last added = outermost: headers wrap everything, then the size and rate limits see the raw request first.
    app.add_middleware(RequestLimits, max_body_bytes=settings.max_body_bytes, limiter=limiter, per_minute=settings.ip_per_minute)
    app.add_middleware(SecurityHeaders)
    metrics = install_observability(app, "copilot-api", settings.metrics_token, ApiMetrics)  # added last = outermost
    metrics.database_up.set_function(lambda: 1 if repo.ping() else 0)
    metrics.baseline_version.set_function(lambda: state.store.baseline_version if state.store else 0)
    metrics.scenarios.labels("draft").set_function(lambda: sum(s.status == "draft" for s in state.store.list()) if state.store else 0)
    metrics.incidents_open.set_function(lambda: state.book.open_count())
    metrics.scenarios.labels("committed").set_function(lambda: sum(s.status == "committed" for s in state.store.list()) if state.store else 0)

    # ---- helpers -----------------------------------------------------------

    def load_from_erp():
        """Read the whole baseline from the ERP, timed and counted. A failure becomes a 503."""
        started = time.perf_counter()
        try:
            raw = erp_client.load_dataset()
        except ErpError as exc:
            metrics.erp_loads.labels("failed").inc()
            log.error("erp_load_failed", reason=str(exc)[:200])
            raise ApiError(503, "erp_unavailable", str(exc)) from exc
        took = time.perf_counter() - started
        metrics.erp_loads.labels("ok").inc()
        metrics.erp_load_seconds.observe(took)
        log.info("erp_loaded", seconds=round(took, 2), orders=len(raw.customer_orders), items=len(raw.items))
        return raw

    def get_store() -> ScenarioStore:
        """Load the baseline from the ERP the first time it is needed."""
        with lock:
            if state.store is None:
                raw = load_from_erp()
                state.store = repo.load_into_store(raw) if repo.has_saved_state() else ScenarioStore(raw)
                repo.save(state.store)
                state.book = load_incidents()
            return state.store

    def load_incidents() -> IncidentBook:
        """Incidents saved before a restart. One that was still being investigated cannot continue: the work was lost with the process."""
        incidents = [Incident.from_dict(d) for d in repo.load_incidents()]
        for incident in incidents:
            if incident.status in ("received", "investigating"):
                incident.status, incident.error = "failed", "the service restarted during the investigation; investigate again"
                repo.save_incident(incident.to_dict())
        return IncidentBook(incidents)

    def find(store: ScenarioStore, scenario_id: str) -> Scenario:
        try:
            return store.get(scenario_id)
        except KeyError:
            raise ApiError(404, "scenario_not_found", f"scenario {scenario_id} does not exist") from None

    def plan_target(store: ScenarioStore, scenario_id: str) -> str | None:
        """'baseline' means the current baseline; anything else must be a real scenario."""
        if scenario_id == "baseline":
            return None
        find(store, scenario_id)
        return scenario_id

    def scenario_out(sc: Scenario) -> ScenarioOut:
        return ScenarioOut(
            id=sc.id, name=sc.name, parent_id=sc.parent_id, status=sc.status,
            changes=[c.to_dict() for c in sc.changes], committed_by=sc.committed_by,
        )

    def parse_changes(raw: list[dict]):
        try:
            return [change_from_dict(d) for d in raw]
        except (ValueError, KeyError, TypeError) as exc:
            raise ApiError(422, "invalid_change", f"could not read a change: {exc}") from exc

    # ---- system ------------------------------------------------------------

    @app.get("/health", response_model=HealthOut, responses={503: {"model": HealthOut, "description": "The database cannot be reached"}}, tags=["system"])
    def health(response: Response) -> HealthOut:
        """Is the service up, and can it reach its database and the ERP? No login needed.

        A database that cannot be reached is a 503 (the service cannot do its job: a load balancer or container
        health check should take it out). An ERP that cannot be reached is only reported: the service still answers
        for everything it already has.
        """
        database_ok = repo.ping()
        if not database_ok:
            response.status_code = 503
        return HealthOut(
            status="ok" if database_ok else "degraded",
            erp="reachable" if erp_client.ping() else "unreachable",
            database="reachable" if database_ok else "unreachable",
        )

    @app.post("/baseline/refresh", dependencies=[Depends(approver)], responses={**STANDARD_ERRORS, 503: {"model": ErrorResponse}}, tags=["baseline"])
    def refresh_baseline(who: Principal = Depends(approver)) -> dict:
        """Pull fresh data from the ERP. Committed scenarios are re-applied on top of it."""
        with lock:
            store = get_store()
            raw = load_from_erp()
            store.replace_raw_baseline(raw, by=who.username)
            repo.save(store)
            return {"baseline_version": store.baseline_version, "plan_start": store.baseline.plan_start.isoformat()}

    # ---- logging in ----------------------------------------------------------------

    @app.post(
        "/auth/login", response_model=TokenOut,
        responses={401: {"model": ErrorResponse, "description": "Wrong username or password"}, 422: STANDARD_ERRORS[422], 429: STANDARD_ERRORS[429]},
        tags=["auth"],
    )
    def login(body: LoginIn, request: Request):
        """Exchange a username and password for a token (valid for a short time).

        Wrong username, wrong password and a disabled account all give the same answer, so the endpoint cannot be used
        to find out which usernames exist. Attempts are limited per address, and a username with too many recent
        failures is refused for a while.
        """
        ip = request.client.host if request.client else "unknown"
        username = body.username.strip().lower()
        wait = limiter.check(f"login-ip:{ip}", settings.login_per_minute, 60)
        if wait:
            metrics.rate_limited.labels("login_address").inc()
            raise too_many(wait)
        fail_key = f"login-fail:{username}"
        wait = limiter.peek(fail_key, settings.login_failures, settings.login_failure_window)
        if wait:
            security_log("login_blocked", username, f"too many failures; from {ip}")
            metrics.rate_limited.labels("login_username").inc()
            raise too_many(wait)
        user = find_user(username)
        # The password check takes tens of milliseconds on purpose, so it runs outside the lock.
        if user is not None and user.active:
            ok = verify_password(body.password, user.password_hash)
        else:
            spend_time_like_a_password_check(body.password)
            ok = False
        if not ok:
            limiter.check(fail_key, settings.login_failures, settings.login_failure_window)
            security_log("login_failed", username, f"from {ip}")
            raise ApiError(401, "invalid_credentials", "wrong username or password")
        limiter.reset(fail_key)
        security_log("login_ok", username, f"from {ip}")
        return TokenOut(
            access_token=tokens.issue(user.username), expires_in=int(tokens.lifetime.total_seconds()),
            username=user.username, role=user.role,
        )

    @app.get("/auth/me", response_model=MeOut, responses={401: STANDARD_ERRORS[401]}, tags=["auth"])
    def me(who: Principal = Depends(viewer)):
        """Who the server thinks you are, and your role. The web page uses it to show only what you may do."""
        return MeOut(username=who.username, role=who.role.name)

    @app.get("/security-events", response_model=Page[SecurityEventOut], dependencies=[Depends(approver)], responses=STANDARD_ERRORS, tags=["audit"])
    def list_security_events(params: PageParams = Depends(), event: str | None = None):
        """Logins, failed logins, refused requests and webhook changes, newest first. Approver role only."""
        with lock:
            rows = [SecurityEventOut(**e) for e in repo.list_security_events() if event is None or e["event"] == event]
        return paginate(rows, params)

    # ---- scenarios -----------------------------------------------------------

    @app.get("/scenarios", response_model=Page[ScenarioOut], dependencies=[Depends(viewer)], responses=STANDARD_ERRORS, tags=["scenarios"])
    def list_scenarios(params: PageParams = Depends(), status: str | None = Query(None, description="draft or committed")):
        with lock:
            rows = [scenario_out(s) for s in get_store().list() if status is None or s.status == status]
        return paginate(rows, params)

    @app.post(
        "/scenarios", status_code=201, response_model=ScenarioOut, dependencies=[Depends(planner)],
        responses={**STANDARD_ERRORS, 404: NOT_FOUND[404]}, tags=["scenarios"],
    )
    def create_scenario(body: CreateScenarioIn, response: Response, who: Principal = Depends(planner)):
        """Create a scenario. The baseline is never touched."""
        changes = parse_changes(body.changes)
        with lock:
            store = get_store()
            if body.parent_id is not None:
                find(store, body.parent_id)
            try:
                scenario = store.create(body.name, changes, parent_id=body.parent_id, by=who.username)
            except ValueError as exc:
                raise ApiError(422, "invalid_change", str(exc)) from exc
            repo.save(store)
            response.headers["Location"] = f"/scenarios/{scenario.id}"
            return scenario_out(scenario)

    @app.get("/scenarios/{scenario_id}", response_model=ScenarioOut, dependencies=[Depends(viewer)], responses={**STANDARD_ERRORS, **NOT_FOUND}, tags=["scenarios"])
    def get_scenario(scenario_id: str):
        with lock:
            return scenario_out(find(get_store(), scenario_id))

    @app.post("/scenarios/{scenario_id}/changes", response_model=ScenarioOut, dependencies=[Depends(planner)], responses={**STANDARD_ERRORS, **NOT_FOUND, 409: {"model": ErrorResponse, "description": "Scenario already committed"}}, tags=["scenarios"])
    def add_changes(scenario_id: str, body: AddChangesIn, who: Principal = Depends(planner)):
        changes = parse_changes(body.changes)
        with lock:
            store = get_store()
            if find(store, scenario_id).status == "committed":
                raise ApiError(409, "already_committed", "a committed scenario cannot be edited")
            try:
                scenario = store.add_changes(scenario_id, changes, by=who.username)
            except ValueError as exc:
                raise ApiError(422, "invalid_change", str(exc)) from exc
            repo.save(store)
            return scenario_out(scenario)

    # ---- plans, comparison and fixes -----------------------------------------

    @app.get("/scenarios/{scenario_id}/kpis", response_model=KpisOut, dependencies=[Depends(viewer)], responses={**STANDARD_ERRORS, **NOT_FOUND}, tags=["plans"])
    def scenario_kpis(scenario_id: str):
        """Headline numbers for a scenario. Use the id `baseline` for the baseline plan."""
        with lock:
            store = get_store()
            target = plan_target(store, scenario_id)
            return KpisOut(scenario_id=scenario_id, kpis=store.plan_of(target).kpis())

    @app.get("/scenarios/{scenario_id}/orders", response_model=Page[OrderResultOut], dependencies=[Depends(viewer)], responses={**STANDARD_ERRORS, **NOT_FOUND}, tags=["plans"])
    def scenario_orders(
        scenario_id: str,
        params: PageParams = Depends(),
        late_only: bool = Query(False, description="Only orders that miss their due date"),
        item_id: str | None = None,
    ):
        """Customer orders with their feasible ready date and, when late, the root cause."""
        with lock:
            store = get_store()
            result = store.plan_of(plan_target(store, scenario_id))
            rows = [
                OrderResultOut(
                    order_id=r.order.id, customer=r.order.customer, item_id=r.order.item_id, qty=r.order.qty,
                    due_date=r.order.due_date, ready_date=r.ready_date, late_days=r.late_days,
                    cause_chain=r.cause_chain,
                )
                for r in result.order_results
                if (not late_only or r.late_days > 0) and (item_id is None or r.order.item_id == item_id)
            ]
        return paginate(rows, params)

    @app.get("/scenarios/{scenario_id}/planned-orders", response_model=Page[PlannedOrderOut], dependencies=[Depends(viewer)], responses={**STANDARD_ERRORS, **NOT_FOUND}, tags=["plans"])
    def scenario_planned_orders(
        scenario_id: str,
        params: PageParams = Depends(),
        item_id: str | None = None,
        action: str | None = Query(None, description="make or buy"),
        late_only: bool = False,
    ):
        """What the planner proposes to make or buy."""
        with lock:
            store = get_store()
            result = store.plan_of(plan_target(store, scenario_id))
            rows = [
                PlannedOrderOut(
                    id=po.id, item_id=po.item_id, action=po.action, qty=po.qty, need_date=po.need_date,
                    release_date=po.release_date, receipt_date=po.receipt_date, late_days=po.late_days,
                )
                for po in result.planned_orders
                if (item_id is None or po.item_id == item_id)
                and (action is None or po.action == action)
                and (not late_only or po.late_days > 0)
            ]
        return paginate(rows, params)

    @app.get("/compare", response_model=list[CompareRowOut], dependencies=[Depends(viewer)], responses={**STANDARD_ERRORS, **NOT_FOUND}, tags=["plans"])
    def compare_scenarios(
        ids: list[str] = Query(..., max_length=10, description="Scenario ids to compare (repeat the parameter)"),
        against: str | None = Query(None, description="Scenario to measure against. Default: the baseline."),
    ):
        """Side by side: the reference first, then each scenario."""
        with lock:
            store = get_store()
            for scenario_id in ids + ([against] if against else []):
                find(store, scenario_id)
            rows = compare(store, ids, against=against)
        return [
            CompareRowOut(
                scenario_id=r.scenario_id, name=r.name, kpis=r.kpis, on_time_rate_delta=r.on_time_rate_delta,
                late_orders_delta=r.late_orders_delta, newly_late=r.newly_late, recovered=r.recovered,
                extra_cost=r.extra_cost,
            )
            for r in rows
        ]

    @app.get("/scenarios/{scenario_id}/proposed-fixes", response_model=list[FixOut], dependencies=[Depends(viewer)], responses={**STANDARD_ERRORS, **NOT_FOUND}, tags=["plans"])
    def proposed_fixes(scenario_id: str):
        """Rule-based suggestions for orders the scenario made later. Create them as child scenarios to test them."""
        with lock:
            store = get_store()
            find(store, scenario_id)
            fixes = propose_fixes(store, scenario_id)
        return [FixOut(name=f.name, rationale=f.rationale, changes=[c.to_dict() for c in f.changes]) for f in fixes]

    # ---- the approval gate -------------------------------------------------

    @app.post(
        "/scenarios/{scenario_id}/commit", response_model=CommitOut, dependencies=[Depends(approver)],
        responses={
            **STANDARD_ERRORS, **NOT_FOUND,
            403: {"model": ErrorResponse, "description": "A named approver is required"},
            409: {"model": ErrorResponse, "description": "Already committed"},
        },
        tags=["approval"],
    )
    def commit_scenario(scenario_id: str, background: BackgroundTasks, body: CommitIn | None = None, who: Principal = Depends(approver)):
        """Make the scenario the new baseline. Approver role only. The approver named in the audit log and the webhook is the logged-in user."""
        with lock:
            store = get_store()
            scenario = find(store, scenario_id)
            try:
                store.commit(scenario_id, who.username)
            except PermissionError as exc:
                raise ApiError(403, "approver_required", str(exc)) from exc
            except ValueError as exc:
                raise ApiError(409, "already_committed", str(exc)) from exc
            repo.save(store)
            event = {
                "event": "scenario.committed",
                "scenario_id": scenario_id,
                "scenario_name": scenario.name,
                "baseline_version": store.baseline_version,
                "approved_by": who.username,
                "committed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            hooks = repo.list_webhooks()
            version = store.baseline_version
        metrics.commits.inc()
        log.info("scenario_committed", scenario_id=scenario_id, approved_by=who.username, baseline_version=version)
        for hook in hooks:
            background.add_task(notify, hook, event)
        return CommitOut(scenario_id=scenario_id, baseline_version=version, approved_by=who.username)

    def notify(hook: WebhookRecord, event: dict) -> None:
        try:  # checked again now: the name may point somewhere else than when it was registered
            check_webhook_target(hook.url, resolver, settings.allow_private_webhooks)
        except ValueError as exc:
            ok, detail = False, f"blocked: {exc}"
        else:
            ok, detail = sender.deliver(hook, event)
        metrics.webhooks.labels("delivered" if ok else "failed").inc()
        if not ok:
            log.warning("webhook_failed", webhook_id=hook.id, detail=detail[:200])
        with lock:
            store = get_store()
            store.record_event(
                "webhook_delivered" if ok else "webhook_failed", event["scenario_id"], "system", f"{hook.id}: {detail}"
            )
            repo.save(store)

    # ---- incidents: a disruption notice, an investigation, a decision memo, a human decision ---------------------------

    def incident_out(incident: Incident) -> IncidentOut:
        return IncidentOut(**incident.to_dict())

    def find_incident(incident_id: str) -> Incident:
        get_store()
        try:
            return state.book.get(incident_id)
        except KeyError:
            raise ApiError(404, "incident_not_found", f"incident {incident_id} does not exist") from None

    def run_investigation(incident_id: str, actor: str, target: float | None, max_cost: float | None) -> None:
        """Runs after the response has been sent. Only one at a time; the search itself runs without holding the store lock."""
        started = time.perf_counter()
        with investigation_slot:
            with lock:
                incident, store = state.book.get(incident_id), get_store()
            investigate(store, incident, actor, lock, narrator, target, max_cost, **(incident_search or {}))
            with lock:
                repo.save(store)
                repo.save_incident(incident.to_dict())
        metrics.incident_seconds.observe(time.perf_counter() - started)
        metrics.incidents.labels(incident.status).inc()
        log.info("incident_investigated", incident_id=incident_id, status=incident.status, seconds=round(time.perf_counter() - started, 1))

    @app.post(
        "/incidents", status_code=202, response_model=IncidentOut, dependencies=[Depends(planner)],
        responses={**STANDARD_ERRORS, 422: {"model": ErrorResponse}, 429: {"model": ErrorResponse, "description": "Too many incidents are being investigated"}},
        tags=["incidents"],
    )
    def report_incident(body: IncidentIn, background: BackgroundTasks, response: Response, who: Principal = Depends(planner)):
        """Report a disruption. The system investigates in the background and ends with a decision memo; poll GET /incidents/{id}.
        It changes nothing in the baseline: a person with the approver role decides."""
        with lock:
            store = get_store()
            ports = {s.port.lower(): s.port for s in store.baseline.suppliers.values()}
            port = ports.get(body.port.lower())
            if port is None:
                raise ApiError(422, "unknown_port", f"no supplier ships through {body.port!r}; known ports: {', '.join(sorted(ports.values()))}")
            if sum(i.status in ("received", "investigating") for i in state.book.list()) >= 3:
                raise ApiError(429, "too_many_incidents", "three incidents are already being investigated; try again in a minute")
            incident = state.book.create(body.kind, port, body.days, body.start_in_days, body.source, body.note, who.username)
            repo.save_incident(incident.to_dict())
            store.record_event("incident_received", "-", who.username, incident.id)
            repo.save(store)
            out = incident_out(incident)
        response.headers["Location"] = f"/incidents/{incident.id}"
        background.add_task(run_investigation, incident.id, who.username, body.target_on_time_percent, body.max_cost)
        return out

    @app.get("/incidents", response_model=Page[IncidentOut], dependencies=[Depends(viewer)], responses=STANDARD_ERRORS, tags=["incidents"])
    def list_incidents(params: PageParams = Depends(), status: str | None = Query(None)):
        with lock:
            get_store()
            rows = [incident_out(i) for i in state.book.list() if status is None or i.status == status]
        return paginate(rows, params)

    @app.get("/incidents/{incident_id}", response_model=IncidentOut, dependencies=[Depends(viewer)], responses={**STANDARD_ERRORS, **INCIDENT_NOT_FOUND}, tags=["incidents"])
    def get_incident(incident_id: str):
        with lock:
            return incident_out(find_incident(incident_id))

    @app.get(
        "/incidents/{incident_id}/memo", dependencies=[Depends(viewer)], responses={**STANDARD_ERRORS, **INCIDENT_NOT_FOUND},
        response_class=Response, tags=["incidents"],
    )
    def get_incident_memo(incident_id: str):
        """The decision memo as plain markdown, for pasting into an email or a ticket."""
        with lock:
            text = memo_markdown(find_incident(incident_id))
        return Response(text, media_type="text/markdown; charset=utf-8")

    @app.post(
        "/incidents/{incident_id}/reinvestigate", status_code=202, response_model=IncidentOut, dependencies=[Depends(planner)],
        responses={**STANDARD_ERRORS, **INCIDENT_NOT_FOUND, 409: {"model": ErrorResponse}}, tags=["incidents"],
    )
    def reinvestigate_incident(incident_id: str, background: BackgroundTasks, who: Principal = Depends(planner)):
        """Run the investigation again (for example after the baseline changed). Not allowed once a decision has been made."""
        with lock:
            incident = find_incident(incident_id)
            if incident.status in ("received", "investigating", "approved", "rejected"):
                raise ApiError(409, "incident_state", f"incident {incident_id} is {incident.status} and cannot be investigated again")
            incident.status = "received"
            repo.save_incident(incident.to_dict())
            out = incident_out(incident)
        background.add_task(run_investigation, incident_id, who.username, None, None)
        return out

    @app.post(
        "/incidents/{incident_id}/approve", response_model=IncidentDecisionOut, dependencies=[Depends(approver)],
        responses={**STANDARD_ERRORS, **INCIDENT_NOT_FOUND, 409: {"model": ErrorResponse, "description": "Not awaiting approval, or the baseline changed since the memo"}},
        tags=["incidents"],
    )
    def approve_incident_route(incident_id: str, background: BackgroundTasks, body: IncidentDecisionIn | None = None, who: Principal = Depends(approver)):
        """Make the recommended response the new baseline. Approver role only; the approver named is the logged-in user."""
        with lock:
            store = get_store()
            incident = find_incident(incident_id)
            try:
                version = approve_incident(store, incident, who.username, body.note if body else "")
            except StaleIncident as exc:
                raise ApiError(409, "stale_incident", str(exc)) from exc
            except IncidentStateError as exc:
                raise ApiError(409, "incident_state", str(exc)) from exc
            repo.save(store)
            repo.save_incident(incident.to_dict())
            event = {
                "event": "scenario.committed", "scenario_id": incident.response_scenario_id, "incident_id": incident.id,
                "scenario_name": f"{incident.id}: recommended response", "baseline_version": version, "approved_by": who.username,
                "committed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            hooks = repo.list_webhooks()
        metrics.commits.inc()
        metrics.incidents.labels("approved").inc()
        log.info("incident_approved", incident_id=incident_id, approved_by=who.username, baseline_version=version)
        for hook in hooks:
            background.add_task(notify, hook, event)
        return IncidentDecisionOut(incident_id=incident_id, status="approved", baseline_version=version, decided_by=who.username)

    @app.post(
        "/incidents/{incident_id}/reject", response_model=IncidentDecisionOut, dependencies=[Depends(approver)],
        responses={**STANDARD_ERRORS, **INCIDENT_NOT_FOUND, 409: {"model": ErrorResponse}}, tags=["incidents"],
    )
    def reject_incident_route(incident_id: str, body: IncidentDecisionIn | None = None, who: Principal = Depends(approver)):
        """Close the incident without changing the baseline. Approver role only."""
        with lock:
            store = get_store()
            incident = find_incident(incident_id)
            try:
                reject_incident(store, incident, who.username, body.note if body else "")
            except IncidentStateError as exc:
                raise ApiError(409, "incident_state", str(exc)) from exc
            repo.save(store)
            repo.save_incident(incident.to_dict())
        metrics.incidents.labels("rejected").inc()
        log.info("incident_rejected", incident_id=incident_id, rejected_by=who.username)
        return IncidentDecisionOut(incident_id=incident_id, status="rejected", decided_by=who.username)


    # ---- the planning assistant ----------------------------------------------

    @app.post(
        "/agent/chat", response_model=ChatOut, dependencies=[Depends(planner)],
        responses={**STANDARD_ERRORS, 503: {"model": ErrorResponse, "description": "The ERP or the language model is unreachable"}},
        tags=["assistant"],
    )
    def agent_chat(body: ChatIn, who: Principal = Depends(planner)):
        """Ask the planning assistant a question. It can only create what-if scenarios.

        It cannot approve, commit, delete or refresh anything: there is no such tool. It runs a local language
        model, so a question can take from a few seconds to about a minute. Each question starts fresh (no memory).
        """
        wait = limiter.check(f"chat:{who.username}", settings.chat_per_minute, 60)
        if wait:  # each question occupies the local model for seconds to a minute: a person cannot ask a hundred a minute
            metrics.rate_limited.labels("assistant").inc()
            raise too_many(wait)
        with lock:
            store = get_store()
        toolbox = Toolbox(store, actor=f"agent for {who.username}", lock=lock, after_write=lambda: repo.save(store), advisor=advisor)
        result = Agent(assistant_llm, toolbox).run(body.question)  # not under the lock: only each tool call is
        metrics.agent_questions.labels(result.stopped_because).inc()
        if result.stopped_because == "model_error":
            raise ApiError(503, "llm_unavailable", result.answer)
        with lock:
            store.record_event(
                "agent_question", (result.scenarios_created or ["-"])[0], f"agent for {who.username}",
                f"{body.question[:150]} (created {', '.join(result.scenarios_created) or 'nothing'})",
            )
            repo.save(store)
        steps = [
            ChatStepOut(
                kind=st.kind, action=st.action, arguments=st.arguments,
                summary=str((st.result or {}).get("headline", "")) or st.error,
            )
            for st in result.steps
        ]
        return ChatOut(
            answer=result.answer, scenarios_created=result.scenarios_created, steps=steps,
            ungrounded=result.ungrounded, stopped_because=result.stopped_because,
            sources=[ChatSourceOut(ref=x.ref, tool=x.tool, arguments=x.arguments, headline=x.headline) for x in result.sources],
            figures=[ChatFigureOut(text=f.text, origin=f.origin, refs=list(f.refs)) for f in result.figures],
        )

    # ---- audit log and webhooks -------------------------------------------

    @app.get("/events", response_model=Page[EventOut], dependencies=[Depends(approver)], responses=STANDARD_ERRORS, tags=["audit"])
    def list_events(params: PageParams = Depends(), event: str | None = None):
        """Who did what and when, newest first."""
        with lock:
            rows = [EventOut(**e) for e in reversed(get_store().events) if event is None or e["event"] == event]
        return paginate(rows, params)

    @app.post("/webhooks", status_code=201, response_model=WebhookCreatedOut, dependencies=[Depends(approver)], responses=STANDARD_ERRORS, tags=["webhooks"])
    def register_webhook(body: WebhookIn, who: Principal = Depends(approver)):
        """Register a URL to receive signed `scenario.committed` events."""
        try:
            check_webhook_target(body.url, resolver, settings.allow_private_webhooks)
        except ValueError as exc:
            raise ApiError(422, "invalid_url", str(exc)) from exc
        record = WebhookRecord(f"WH-{secrets.token_hex(4)}", body.url, body.secret or secrets.token_urlsafe(24))
        with lock:
            repo.add_webhook(record)
        security_log("webhook_registered", who.username, f"{record.id} -> {record.url[:200]}")
        return WebhookCreatedOut(id=record.id, url=record.url, secret=record.secret)

    @app.get("/webhooks", response_model=list[WebhookOut], dependencies=[Depends(approver)], responses=STANDARD_ERRORS, tags=["webhooks"])
    def list_webhooks():
        with lock:
            return [WebhookOut(id=w.id, url=w.url) for w in repo.list_webhooks()]

    @app.delete("/webhooks/{webhook_id}", status_code=204, dependencies=[Depends(approver)], responses={**STANDARD_ERRORS, 404: {"model": ErrorResponse}}, tags=["webhooks"])
    def delete_webhook(webhook_id: str, who: Principal = Depends(approver)):
        with lock:
            if not repo.delete_webhook(webhook_id):
                raise ApiError(404, "webhook_not_found", f"webhook {webhook_id} does not exist")
        security_log("webhook_deleted", who.username, webhook_id)
        return Response(status_code=204)

    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    if ui_dir.is_dir():
        app.mount("/ui", StaticFiles(directory=ui_dir, html=True), name="ui")

        @app.get("/", include_in_schema=False)
        def home() -> RedirectResponse:
            return RedirectResponse("/ui/")

    return app


def _default_app() -> FastAPI:
    configured = os.environ.get("COPILOT_JWT_SECRET") and os.environ.get("ERP_BASE_URL") and os.environ.get("ERP_API_KEY")
    return create_app() if configured else FastAPI(title="Copilot API (not configured)")


app = _default_app()
