"""Writes ops/grafana/dashboards/copilot.json. The dashboard is generated from this short description so it can be reviewed
as code (a Grafana export is thousands of lines of noise). Run:  .venv/bin/python scripts/build_dashboard.py"""

import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
panels = []
_id = [0]


def panel(kind, title, exprs, x, y, w, h, unit="short", legends=None, description="", thresholds=None, decimals=None):
    _id[0] += 1
    targets = [
        {"datasource": DS, "expr": e, "legendFormat": (legends or [""] * len(exprs))[i], "refId": chr(65 + i), "instant": kind == "stat"}
        for i, e in enumerate(exprs)
    ]
    defaults = {"unit": unit}
    if decimals is not None:
        defaults["decimals"] = decimals
    if thresholds:
        defaults["thresholds"] = {"mode": "absolute", "steps": thresholds}
    if kind == "stat":
        defaults["mappings"] = []
    panels.append({
        "id": _id[0], "type": kind, "title": title, "description": description, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": targets,
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": ({"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "background"} if kind == "stat" else {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}),
    })


GOOD_IF_ONE = [{"color": "red", "value": None}, {"color": "green", "value": 1}]
# ---- top row: is it alive?
panel("stat", "API up", ['up{job="copilot-api"}'], 0, 0, 4, 4, thresholds=GOOD_IF_ONE, description="1 when Prometheus can scrape the API")
panel("stat", "Mock ERP up", ['up{job="mock-erp"}'], 4, 0, 4, 4, thresholds=GOOD_IF_ONE)
panel("stat", "Database reachable", ["copilot_database_up"], 8, 0, 4, 4, thresholds=GOOD_IF_ONE, description="Checked by the API at every scrape")
panel("stat", "Baseline version", ["copilot_baseline_version"], 12, 0, 4, 4, description="Goes up by one for every committed scenario or refresh")
panel("stat", "Draft scenarios", ['copilot_scenarios{status="draft"}'], 16, 0, 4, 4)
panel("stat", "Commits (all time)", ["sum(copilot_commits_total)"], 20, 0, 4, 4)
# ---- traffic, errors, latency
panel("timeseries", "Requests per second, by route", ['sum by (route) (rate(http_requests_total{job="copilot-api"}[1m]))'], 0, 4, 12, 8, unit="reqps", legends=["{{route}}"])
panel("timeseries", "Responses by status class", ['sum by (status) (rate(http_requests_total{job="copilot-api"}[1m]))'], 12, 4, 12, 8, unit="reqps", legends=["{{status}}"],
      description="2xx fine. 4xx are the caller's fault (401 not logged in, 403 role, 429 limited). 5xx are ours: anything here is a problem.")
panel("timeseries", "Server error rate (5xx share of requests)",
      ['sum(rate(http_requests_total{job="copilot-api",status=~"5.."}[5m])) / clamp_min(sum(rate(http_requests_total{job="copilot-api"}[5m])), 0.001)'],
      0, 12, 8, 8, unit="percentunit", legends=["5xx share"], thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 0.05}])
panel("timeseries", "Latency (seconds), all routes except the assistant",
      [f'histogram_quantile({q}, sum by (le) (rate(http_request_duration_seconds_bucket{{job="copilot-api",route!="/agent/chat"}}[5m])))' for q in (0.5, 0.95, 0.99)],
      8, 12, 8, 8, unit="s", legends=["p50", "p95", "p99"], description="The assistant waits for a local language model for seconds to a minute, so it is left out here.")
panel("timeseries", "p95 latency by route", ['histogram_quantile(0.95, sum by (le, route) (rate(http_request_duration_seconds_bucket{job="copilot-api"}[5m])))'], 16, 12, 8, 8, unit="s", legends=["{{route}}"])
panel("timeseries", "Requests being handled right now", ['http_requests_in_flight{job="copilot-api"}'], 0, 20, 8, 7, legends=["in flight"],
      description="The API handles one planning job at a time (one lock). A line that stays above 1 means requests are queueing.")
# ---- security
panel("timeseries", "Logins per second", ["sum by (result) (rate(copilot_logins_total[1m]))"], 8, 20, 8, 7, unit="ops", legends=["{{result}}"])
panel("timeseries", "Refusals per second", ["sum by (scope) (rate(copilot_rate_limited_total[1m]))", "rate(copilot_access_denied_total[1m])"], 16, 20, 8, 7, unit="ops", legends=["rate limited: {{scope}}", "role too low (403)"])
# ---- dependencies
panel("timeseries", "ERP baseline loads (seconds, average)", ["rate(copilot_erp_load_seconds_sum[10m]) / clamp_min(rate(copilot_erp_load_seconds_count[10m]), 0.0001)"], 0, 27, 8, 7, unit="s", legends=["average load time"])
panel("timeseries", "ERP loads and webhook deliveries (per minute)", ["sum by (result) (increase(copilot_erp_loads_total[1m]))", "sum by (result) (increase(copilot_webhook_deliveries_total[1m]))"], 8, 27, 8, 7, legends=["ERP load {{result}}", "webhook {{result}}"])
panel("timeseries", "Assistant questions (per minute)", ["sum by (outcome) (increase(copilot_agent_questions_total[1m]))"], 16, 27, 8, 7, legends=["{{outcome}}"])

dashboard = {
    "uid": "copilot-overview", "title": "Supply Chain Copilot: service overview", "tags": ["copilot"], "timezone": "browser",
    "schemaVersion": 39, "version": 1, "refresh": "15s", "time": {"from": "now-1h", "to": "now"},
    "panels": panels, "templating": {"list": []}, "annotations": {"list": []},
}
out = Path(__file__).resolve().parent.parent / "ops" / "grafana" / "dashboards" / "copilot.json"
out.write_text(json.dumps(dashboard, indent=2) + "\n")
print(f"wrote {out.relative_to(out.parents[3])}: {len(panels)} panels")
