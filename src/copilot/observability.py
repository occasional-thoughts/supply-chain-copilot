"""Seeing what a running service is doing: structured logs, metrics, request ids.

Logs answer "what happened to this request?" (one JSON line per request, with an id that also appears on every other line
written while handling it). Metrics answer "how is the service doing overall?" (request counts, latency, errors, logins) and
are scraped by Prometheus from /metrics.

What is deliberately never logged or labelled: request bodies, query strings, passwords, tokens, Authorization headers.
Metric labels use the route TEMPLATE ("/scenarios/{scenario_id}"), never the real path, so one scanner trying a million
different URLs cannot create a million time series.
"""

from __future__ import annotations

import hmac
import logging
import re
import sys
import time
import uuid
from typing import Any, Callable

import structlog
from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest

log = structlog.get_logger("copilot")

_REDACT = {"password", "token", "access_token", "authorization", "secret", "password_hash", "jwt", "api_key", "x-api-key"}
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
# Time buckets in seconds: fine at the fast end (most requests), coarse at the slow end (planning a big scenario).
LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)


# ---- logging -----------------------------------------------------------------


def _redact(logger, method_name, event_dict: dict[str, Any]) -> dict[str, Any]:
    for key in list(event_dict):
        if key.lower() in _REDACT:
            event_dict[key] = "[redacted]"
    return event_dict


def configure_logging(service: str, level: str = "INFO", stream=None) -> None:
    """One JSON object per line on stdout, for both our own logs and the libraries' (uvicorn, sqlalchemy...)."""
    add_service = lambda logger, name, event_dict: {**event_dict, "service": service}  # noqa: E731
    shared: list[Callable] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        add_service,
        _redact,
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,  # so tests can capture logs
    )
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, structlog.processors.JSONRenderer()],
            foreign_pre_chain=shared,
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    logging.getLogger("uvicorn.access").disabled = True  # our middleware writes a better line per request
    for noisy in ("httpx", "httpcore"):  # one INFO line for every call to the ERP would drown the real events
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---- metrics -----------------------------------------------------------------


class Metrics:
    """The numbers every service exposes (requests, latency, in flight). Each app has its own registry, so tests can
    build many apps."""

    def __init__(self, service: str) -> None:
        self.registry = CollectorRegistry()
        r = self.registry
        self.requests = Counter("http_requests_total", "Requests handled", ["method", "route", "status"], registry=r)
        self.duration = Histogram("http_request_duration_seconds", "Time to answer a request", ["method", "route"], buckets=LATENCY_BUCKETS, registry=r)
        self.in_flight = Gauge("http_requests_in_flight", "Requests being handled right now", registry=r)
        Gauge("service_info", "Which service this is", ["service"], registry=r).labels(service=service).set(1)

    def render(self) -> bytes:
        return generate_latest(self.registry)


class ApiMetrics(Metrics):
    """Plus what only the Copilot API knows. (Kept out of the mock ERP: a gauge that is always 0 there would look like a failure.)"""

    def __init__(self, service: str) -> None:
        super().__init__(service)
        r = self.registry
        self.logins = Counter("copilot_logins_total", "Login attempts", ["result"], registry=r)
        self.denied = Counter("copilot_access_denied_total", "Requests refused because the role was too low", registry=r)
        self.rate_limited = Counter("copilot_rate_limited_total", "Requests refused by a login or assistant rate limit (the per-address limit shows as status 429 in http_requests_total)", ["scope"], registry=r)
        self.commits = Counter("copilot_commits_total", "Scenarios committed to the baseline", registry=r)
        self.webhooks = Counter("copilot_webhook_deliveries_total", "Webhook deliveries", ["result"], registry=r)
        self.erp_loads = Counter("copilot_erp_loads_total", "Baseline loads from the ERP", ["result"], registry=r)
        self.erp_load_seconds = Histogram("copilot_erp_load_seconds", "Time to load the baseline from the ERP", buckets=LATENCY_BUCKETS, registry=r)
        self.agent_questions = Counter("copilot_agent_questions_total", "Questions put to the assistant", ["outcome"], registry=r)
        self.database_up = Gauge("copilot_database_up", "1 if the database answers, else 0 (checked at each scrape)", registry=r)
        self.baseline_version = Gauge("copilot_baseline_version", "Current baseline version (0 until the first request loads it)", registry=r)
        self.scenarios = Gauge("copilot_scenarios", "Scenarios by status", ["status"], registry=r)
        self.incidents = Counter("copilot_incidents_total", "Incidents that finished an investigation or a decision, by result", ["result"], registry=r)
        self.incidents_open = Gauge("copilot_incidents_open", "Incidents received, being investigated or awaiting a decision", registry=r)
        self.incident_seconds = Histogram("copilot_incident_investigation_seconds", "Time to investigate one incident", buckets=(1, 2, 5, 10, 20, 30, 60, 120, 300), registry=r)


# ---- the middleware ----------------------------------------------------------


class Observability:
    """Outermost layer: times every request, counts it, writes one log line, tags it with a request id."""

    QUIET = {"/metrics", "/health"}  # polled every few seconds; logged at debug so they do not drown real traffic

    def __init__(self, app, metrics: Metrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        wanted = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = wanted if _REQUEST_ID.match(wanted) else uuid.uuid4().hex  # a client may bring its own id, but only a tame one
        tokens = structlog.contextvars.bind_contextvars(request_id=request_id)
        status = 500
        started = time.perf_counter()
        self.metrics.in_flight.inc()

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            elapsed = time.perf_counter() - started
            self.metrics.in_flight.dec()
            route = getattr(scope.get("route"), "path", None) or "unmatched"  # the template, not the real path
            method = scope["method"]
            self.metrics.requests.labels(method, route, str(status)).inc()
            self.metrics.duration.labels(method, route).observe(elapsed)
            principal = (scope.get("state") or {}).get("principal")
            fields = dict(
                request_id=request_id, method=method, route=route, status=status, duration_ms=round(elapsed * 1000, 1),
                user=getattr(principal, "username", None), client=(scope.get("client") or ("-",))[0],
            )
            if scope["path"] in self.QUIET and status < 400:
                log.debug("request", **fields)
            elif status >= 500:
                log.error("request", **fields)
            elif status >= 400:
                log.warning("request", **fields)
            else:
                log.info("request", **fields)
            structlog.contextvars.reset_contextvars(**tokens)  # put back what was bound before (matters if one request calls another in-process)


def install_observability(app: FastAPI, service: str, metrics_token: str | None, metrics_class: type[Metrics] = Metrics) -> Metrics:
    """Add the middleware and the /metrics route. /metrics needs `Authorization: Bearer <metrics_token>`; with no token
    configured it does not exist at all (404). Add this LAST so it wraps every other middleware."""
    metrics = metrics_class(service)
    app.state.metrics = metrics

    @app.get("/metrics", include_in_schema=False)
    def scrape(request: Request) -> Response:
        header = request.headers.get("authorization", "")
        given = header[7:] if header.lower().startswith("bearer ") else ""
        if not metrics_token or not hmac.compare_digest(given.encode(), metrics_token.encode()):
            status = 404 if not metrics_token else 401
            return Response(status_code=status)
        return Response(metrics.render(), media_type=CONTENT_TYPE_LATEST)

    app.add_middleware(Observability, metrics=metrics)
    return metrics
