# Integration guide for your IT team

For: a fictional customer, "Acme Manufacturing" (synthetic, for the portfolio project).
Audience: the people who run your ERP and your network. No supply chain knowledge needed.

## What this connects

```
 your ERP  --(read-only HTTP)-->  Copilot API  -->  what-if scenarios
                                      |
                                      +--(signed webhook)-->  your systems, when a plan change is approved
```

The Copilot only READS from your ERP. It never writes back. A planner creates scenarios in the Copilot,
and nothing changes in the Copilot's baseline until a named person approves one.

## What we need from your ERP

A read-only API user with a key, and these endpoints (the mock ERP in this repo shows the exact shape).
All lists must be paginated (`page`, `page_size`) and return `total` and `total_pages`.

| Endpoint | What it must return |
|---|---|
| `GET /meta` | the business date to plan from (`plan_start`) |
| `GET /items` | id, name, kind (finished, subassembly, raw), lead_time_days, lot_size, safety_stock, supplier_id, ship_mode |
| `GET /suppliers` | id, name, port, country, lead_time_days |
| `GET /bom` | parent_id, component_id, qty_per |
| `GET /orders` | id, customer, item_id, qty, due_date |
| `GET /inventory` | item_id, on_hand |
| `GET /receipts` | id, item_id, qty, due_date (purchase orders already placed) |

Authentication: send the key in an `X-API-Key` header. Everything except `/health` needs it. (This is the ERP side. The Copilot API uses logins and roles, below.)

Network: the Copilot calls your ERP from one fixed address. Please allow that address to reach the ERP's HTTPS port.

## How the Copilot reads your data

1. It calls `/meta`, then every list endpoint, 500 rows per page, until `page >= total_pages`.
2. It checks the data is consistent (no unknown item ids, no negative stock, no loops in the bill of materials).
   If something is wrong it stops and reports the problem instead of planning on bad data.
3. `POST /baseline/refresh` on the Copilot repeats this on demand. Scenarios that were already approved are re-applied on top of the fresh data.

## Logging in to the Copilot API

Every person or system gets a user with one of three roles: `viewer` (read), `planner` (+ create scenarios, ask the assistant), `approver` (+ commit, refresh the baseline,
webhooks, audit logs). Users are created by whoever runs the server (`scripts/create_user.py`); there is no sign-up endpoint. For a system integration, create a user for it
with the lowest role that does the job.

```
curl -X POST https://copilot.example/auth/login -H "Content-Type: application/json" \
  -d '{"username": "priya", "password": "..."}'
# -> {"access_token": "eyJ...", "token_type": "bearer", "expires_in": 1800, "username": "priya", "role": "approver"}
```

Send the token on every other call: `Authorization: Bearer <token>`. It expires after 30 minutes; log in again. A wrong password, an unknown user and a disabled user all
get the same 401. Five wrong passwords lock that username for five minutes (429 with a `Retry-After` header). Requests are limited per address (300 a minute) and
bodies to 1 MiB; the assistant allows 6 questions a minute per user.

## Using the Copilot API

Full reference: `docs/openapi-copilot.json` (import it into Postman or Swagger), or open `/docs` on the running service.

Create a scenario:

```
curl -X POST https://copilot.example/scenarios \
  -H "Authorization: Bearer YOUR_TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "Chennai port closed 10 days",
       "changes": [{"type": "PortClosure", "port": "Chennai", "start": "2027-01-04", "days": 10}]}'
```

Then: `GET /scenarios/{id}/kpis`, `GET /scenarios/{id}/orders?late_only=true`, `GET /compare?ids=SC-001&ids=SC-002`.
Approve one (approver role only): `POST /scenarios/{id}/commit` with no body. The approver recorded is the logged-in user.

Ask the planning assistant a plain-language question: `POST /agent/chat` with `{"question": "What if the Chennai port is closed for 20 days?"}`.
It returns the answer, the scenarios it created, the steps it took, and any figure it could not trace to a calculation. It can only create draft scenarios;
there is no way for it to approve one. It runs a language model, so allow up to a minute. A web page for planners is served at `/ui/`.

## Webhooks: knowing when a plan changes

Register a URL: `POST /webhooks` with `{"url": "https://your-system.example/hooks/copilot"}`.
The response contains a `secret`. It is shown ONCE, so store it. Needs the approver role. The address must be public: `localhost`, private ranges, link-local
(`169.254.x.x`) and reserved addresses are refused, and the name is looked up again before every delivery. Redirects are not followed.

When a scenario is approved, we send a POST:

```
{"event": "scenario.committed", "scenario_id": "SC-001", "scenario_name": "...",
 "baseline_version": 2, "approved_by": "priya", "committed_at": "2027-01-04T09:31:03+00:00"}
```

Headers: `X-Copilot-Event` and `X-Copilot-Signature: sha256=<hex>`.

Always check the signature before trusting a message. Anyone can send a POST to your URL; only we know the secret.

```python
import hashlib, hmac

def is_genuine(secret: str, raw_body: bytes, signature_header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header or "")
```

Use the raw bytes of the body exactly as received, not a re-serialised copy.
Answer with any 2xx status when you have accepted the event. Network errors and 5xx answers are retried
(3 attempts); 4xx answers are not. The result of every delivery appears in `GET /events`.

## Errors

Every error has the same shape, so you can handle them in one place:

```
{"error": {"code": "scenario_not_found", "message": "scenario SC-999 does not exist"}}
```

| Status | Meaning | What to do |
|---|---|---|
| 401 | not logged in, or the token is invalid or expired | log in again |
| 403 | your role is too low for this route | use a user with the needed role |
| 413 | request body over 1 MiB | send less |
| 429 | too many requests or login attempts | wait for `Retry-After` seconds |
| 404 | scenario, order or item does not exist | check the id |
| 409 | scenario already committed | create a new scenario instead |
| 422 | request did not match the format | `error.details` lists each field and the problem |
| 503 | the Copilot cannot reach your ERP | check the ERP is up and the key is right |

`GET /health` (no login) shows whether the Copilot is up and whether it can reach the ERP.

## Before go-live checklist

- [ ] Read-only ERP API user created; key stored in a secret manager, not in code
- [ ] Copilot's address allowed through your firewall
- [ ] `/meta` returns today's business date
- [ ] Row counts from the ERP match what you expect (the Copilot logs them on load)
- [ ] Webhook receiver verifies the signature
- [ ] Someone owns the signing secret and the ERP key (rotating the signing secret logs everyone out), and creates and disables users
- [ ] HTTPS in front of the Copilot (a reverse proxy); the service itself does not terminate TLS
- [ ] Someone looks at the monitoring: Prometheus alert rules exist but nothing sends them anywhere yet, so they must be wired to a pager or mailbox, or a person must watch the Alerts page
- [ ] Backups copied off the machine (the stack writes a daily backup next to the database; a restore was tested, an off-site copy is not provided)
- [ ] If a reverse proxy is used: configure how the Copilot learns the real client address, or all users share one rate-limit budget
- [ ] A named owner for `docs/runbook.md`

## What this prototype does not do yet

See `LIMITATIONS.md` and `docs/security-week4.md`: no HTTPS of its own, no multi-factor sign-in, no four-eyes approval (an approver can approve their own scenario),
rate limits that live in one process's memory, and it is a single instance (the load test in `docs/load-test-week5.md` shows it slowing down between 10 and 25 busy users and levelling off near 48 requests a second; `docs/runbook.md` says what to do when things break, and which procedures were actually drilled). It has not had an outside security review. Put it behind HTTPS and a firewall before anyone outside the team can reach it.
