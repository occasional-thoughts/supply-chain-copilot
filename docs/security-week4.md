# Security and API hardening, week 4 (7 Dec 2026)

What was added, how it is tested, what the scans found, and what is still not done. Written to be read by someone who
does not trust me yet. Everything claimed as tested is in `tests/test_security.py`; run `scripts/security_scan.sh` for the scans.

## Who may do what

Three roles. A role can do everything the roles below it can.

| Role | Can | Cannot |
|---|---|---|
| viewer | read scenarios, plans, comparisons, proposed fixes | create anything, ask the assistant, see audit logs |
| planner | + create scenarios, add changes, ask the assistant | commit, refresh the baseline, manage webhooks, read audit logs |
| approver | + commit to the baseline, refresh it, manage webhooks, read both audit logs | create or change users (done only by whoever runs the server) |

Not logged in: only `GET /health` and `POST /auth/login`.

How it works:

- `POST /auth/login` checks the password (scrypt hash, salted, never stored in clear) and returns a signed token (JWT, HS256, 30 minutes).
- Every request carries `Authorization: Bearer <token>`. The server checks the signature, the expiry and the issuer, then looks the user up
  in the database. **The role comes from the database on every request, not from the token**, so demoting or disabling someone works at once.
- The person named in the audit log and in the webhook as the approver is the logged-in user. The old `approved_by` field and the `by` field
  are gone, and a request that sends them is refused (422), so a client can no longer say who it is.
- The assistant acts as `agent for <user>`. It still has no commit tool at all; the planner role is what lets someone ask it questions.

## What the tests prove

`tests/test_security.py`, 144 tests (the whole suite: 563 passed, 5 skipped; the API, database and security tests also pass on PostgreSQL, 205 of 205).

| Check | How |
|---|---|
| Every role against every route | `test_role_matrix`: 18 routes x (not logged in, viewer, planner, approver), exact status for each. 72 calls. |
| No route can forget its check | `test_every_route_is_either_public_or_has_a_role...` lists the app's routes and compares them with a hand-written table. A new route without a role fails the build. |
| Refused calls change nothing | planner commits, viewer creates, planner adds a webhook: baseline, scenarios, webhooks and audit log checked afterwards |
| Role changes take effect at once | promote/demote/disable a user and reuse the same token |
| Bad tokens | expired, wrong secret, flipped signature, swapped payload with old signature, `alg: none`, HS512 signed with the right key, wrong issuer, missing exp / sub, subject not a string, unknown user, garbage, 5,000 characters. All get the same 401 and the same message. |
| Wrong ways of sending credentials | `Basic`, `Token`, empty `Bearer`, the old `X-API-Key` header |
| Login | wrong password / unknown user / disabled user give the identical answer; five wrong passwords lock that username for five minutes (even for the right password), another user is unaffected, a good login clears the count; 10 attempts a minute per address; extra, missing and oversized fields refused |
| Timing | an unknown username still pays for a password hash (a decoy), so response time does not reveal which usernames exist (tested by checking the decoy runs; not a timing measurement) |
| Rate limits | 300 requests a minute per address (429 with `Retry-After`, recovers after the window), 6 assistant questions a minute per user, a refused question never reaches the model, limiter memory is bounded |
| Size limits | oversized body refused from the header, a lying `Content-Length` and a chunked body with no header cut off mid-stream (413), field limits (name 120, 50 changes, question 500, page size 500, 10 ids) |
| Injection-style input | SQL (`'; DROP TABLE`), HTML (`<script>`, `<img onerror>`), template (`{{7*7}}`), path (`../../etc/passwd`), unicode, in names, ids, filters, usernames and passwords: stored and returned as plain text, tables intact, never a 500 |
| Strange values in changes | 10**30 days, negative, text, NaN, infinity, huge strings, wrong types, unknown types: always a clean 422 |
| Webhook addresses pointing inward | 23 URLs: localhost, 127.1, decimal and hex IPs, `169.254.169.254`, 10.x, 192.168.x, `[::1]`, IPv4-mapped IPv6, credentials in the URL, bad ports, `file:`, `gopher:`. Checked again at delivery time, redirects not followed. |
| Hostile ERP | not JSON, wrong shape, endless paging: an ERP error (503), not a crash or an endless loop |
| Audit | logins, failures, lockouts, refusals and webhook changes are in `GET /security-events` with who and when; no password or token ever appears; a newline in a username cannot forge a log line; the log survives a restart and has no edit or delete route |
| Passwords and secrets | salted hash, damaged stored hashes mean "no", password rules, no API to create or promote users, no secret written in any project file (scan), `.env.local` ignored, app refuses to start with no secret or one shorter than 32 characters |

### Bugs the abuse tests found in my own code

Writing hostile tests found five real problems. All fixed, each with a test.

1. A scenario with `"days": 10000000000000000000000000000000` ended in a 500 (integer overflow in the date arithmetic). Numbers in changes now have limits (days up to 3,650, quantities up to a billion, premiums finite and non-negative).
2. `1e400` (infinity) and `NaN` in a change did the same. Same fix.
3. A username ending in a newline passed the username rule (`$` in a regular expression matches before a trailing newline). Now `fullmatch`.
4. FastAPI turns a body that is cut off mid-read into a 400, so my "too large" answer showed up as 400. The size limiter now replaces whatever the app answers with the 413.
5. A NUL character in a scenario name would pass on SQLite and make PostgreSQL refuse the row (a 500). Control characters in names are now refused up front (422).

Also found by reading, not by a test first: the ERP client trusted the other side's paging. A faulty ERP claiming a billion pages kept the loop running. It now stops at 200 pages.

## The scans

Run with `scripts/security_scan.sh` (exit code 0 only if everything is clean).

| Scan | Result | Notes |
|---|---|---|
| pip-audit (installed packages) | no known vulnerabilities | The first run reported 11 advisories, all against `pip` itself (25.1.1), the installer, not a dependency of the project. Upgraded pip to the current release; clean afterwards. It asks the PyPI advisory database, so it only knows published problems. |
| bandit, request-handling code (`api`, `scenarios`, `agent`, `web_common`, `mock_erp`) | clean at medium and above | One finding at first: `dbcopy.py` built a SQL statement with an f-string. The table names were fixed literals, so it was not exploitable, but I replaced it with fixed full statements. |
| bandit, everything else, medium and above | clean with B608 skipped | B608 ("SQL built from strings") fires on 15 DuckDB queries in `src/copilot/realdata`. Their text is built from local file paths and numeric constants chosen by the person running the batch script. No web request reaches them. This is a judgement, stated here so you can check it; the request-handling scan has no exception. |
| bandit, low severity | 10 findings left alone | 6 `assert` statements (internal invariants), 1 `try/except/pass`, 3 uses of `random` in the synthetic-data generators. None is security-relevant. |

## OWASP API Security Top 10 (2023), one by one

| Risk | Status |
|---|---|
| API1 Broken object-level authorisation | Not applicable in the way it usually bites: all scenarios belong to one planning team and every logged-in user may read all of them. There is no per-user ownership and no tenants. If two customers shared one server, this would be the first thing to build. |
| API2 Broken authentication | Handled: salted scrypt, pinned algorithm, expiry, lockout, decoy hash, same answer for every failure, 12-character minimum. Not done: multi-factor, refresh tokens, revoking one token (disable the user to cut access at once; otherwise a token lives until it expires), password reset flow. |
| API3 Broken object property-level authorisation | Handled: inputs forbid unknown fields (no mass assignment), outputs are explicit models, the password hash is never returned, a webhook secret is shown once. |
| API4 Unrestricted resource consumption | Handled: body size, per-address and per-user rate limits, field and number limits, page size cap. Not done: limits are in memory and per process (several servers would each count separately, a restart forgets); one global lock serialises all work, so one slow scenario slows everyone; no cap on total scenarios stored. |
| API5 Broken function-level authorisation | Handled and tested route by route (the role matrix). |
| API6 Unrestricted access to sensitive business flows | Commit is approver-only and the assistant has no commit tool. Not done: four-eyes. An approver can approve a scenario they created themselves. |
| API7 Server-side request forgery | Handled for webhooks (see tests). Not covered: DNS rebinding between the check and the connection (the name could be changed in that gap). Closing it means connecting to the address that was checked. |
| API8 Security misconfiguration | Headers set (nosniff, no framing, no referrer, no-store on API answers, a strict content policy on the web page), no CORS, no default secrets, secrets only from the environment. Not done: HTTPS (needs a reverse proxy in front), HSTS, trusting `X-Forwarded-For` (deliberately not trusted, so behind a proxy every client looks like one address until that is configured). `/docs` is public, which suits development, not production. |
| API9 Improper inventory management | One version, one spec exported by `scripts/export_openapi.py` (it now documents 401, 403 and 429). Nothing else is exposed. |
| API10 Unsafe consumption of APIs | The ERP's answers are treated as untrusted: timeouts, a page cap, shape errors become a 503, and the data is validated before use. Webhook receivers are covered by API7. |

## Secrets

- No secret is in any project file. A test scans every text file for private keys, cloud and API key formats and long literal passwords.
- `COPILOT_JWT_SECRET` (at least 32 characters) and `ERP_API_KEY` come from the environment only. The app refuses to start without one, or with a short one.
- `scripts/dev_up.sh` creates `.env.local` on first run with random secrets and random demo passwords (permissions 600, listed in `.gitignore`). `.env.example` holds placeholders only.
- This project folder is not a git repository of its own yet (the enclosing home-folder repository does not track it), so "never committed" is true today because nothing has been committed. When the repository is created in week 5, `.gitignore` already covers `.env`, `.env.*` and the database files. **A secret that has once been pushed must be treated as leaked and replaced, even if the commit is deleted later.**
- Webhook signing secrets are stored in the database in clear, because the server must use them to sign. Anyone who can read the database can read them.

## What this does not claim

- It has not had an outside security review or a penetration test. The abuse tests are the ones I thought of.
- Rate limiting and the account lockout can be used against the real user: someone who knows a username can lock it out by typing wrong passwords (for five minutes at a time). That is the usual trade-off; the per-address limit slows an attacker down but does not stop one with many addresses.
- Login tokens sit in the browser's `sessionStorage`. A script injected into the page could read them. The content policy (`script-src 'self'`) and the fact that all server text goes on the page as plain text are the defences; there is no cookie-based alternative to compare with.
- The audit logs live in the same database as the data. Whoever can write to the database can change them. A hash chain or a separate write-only store would fix that.
- Transport encryption is not handled here.
