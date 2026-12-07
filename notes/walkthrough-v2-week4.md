# Walkthrough: Version 2, week 4 (security and API hardening)

Read in this order. Tick the CHECKLIST boxes only when you can explain the item without these notes. Results and scan output: `docs/security-week4.md`.

## What was there before
One shared API key for the whole API, and a commit that took an `approved_by` name typed by the caller. Anyone with the key could commit as anyone. That is
authentication without authorisation, and it was the caveat I wrote down at the end of week 3.

## 1. Authentication and authorisation are different questions
`src/copilot/api/security.py`. Authentication: who are you? (`POST /auth/login`, password, token.) Authorisation: what may you do? (`require_role`, on every route.)
Keep the two apart in your head: a perfect login system with no role checks lets every logged-in person do everything.

## 2. Passwords
Stored as a salted scrypt hash (`hash_password`, `verify_password`). Salt: the same password gives a different hash for each user, so one cracked hash does not crack others.
scrypt is deliberately slow and memory-hungry, which is what makes guessing expensive. I used the standard library rather than the passlib library the checklist names,
because passlib is no longer maintained and breaks with current bcrypt releases. The cost settings sit inside each stored hash, so they can be raised later.

## 3. Tokens
A token is a signed note saying "this is ann, issued at X, expires at Y". The server signs it with a secret only it knows; anyone can read it but nobody can change it without breaking the signature.
Things that go wrong, all in the tests: accepting `alg: none` (no signature at all), letting the token choose its algorithm, not checking expiry, trusting a role written inside the token.
Decision worth being able to defend: the token holds only the username; the role is read from the database on every request, so removing someone's access works immediately.
Cost: one small database read per request. Missing: refresh tokens and revoking a single token.

## 4. Roles and the matrix test
Viewer reads, planner creates and asks the assistant, approver commits. `tests/test_security.py::test_role_matrix` calls every route as every caller and checks the exact status.
`test_every_route_is_either_public_or_has_a_role...` fails if someone adds a route without a role check. The table in the test is written by hand on purpose.

## 5. Identity comes from the token, never from the request
The old `approved_by` and `by` fields are gone and sending them is a 422. The audit log now says who really did it. This is also the answer to "mass assignment": unknown fields are refused, not ignored.

## 6. Abuse limits
Rate limits (per address, per user for the assistant, strict for login), a lockout after five wrong passwords, a size limit on request bodies checked twice (header and while streaming), number ranges.
Honest limits: in memory and per process; the lockout can be used to annoy a real user.

## 7. Webhook addresses (SSRF)
A webhook is "the server calls a URL someone gave it". If that someone can pick `http://169.254.169.254/` the server fetches internal things for them. The check refuses private, loopback and reserved addresses,
including disguised forms (`127.1`, `2130706433`, `::ffff:127.0.0.1`), at registration and again at delivery. Gap: the name could change between check and connection.

## 8. Audit
`events` is what changed in the plans. `security_events` is logins, failures, refusals and webhook changes. Two tables so that logging in does not depend on the ERP being up.
Missing: tamper-evidence. Whoever can write to the database can edit the log.

## 9. Scans
`scripts/security_scan.sh`: pip-audit (known vulnerabilities in installed packages) and bandit (risky code patterns). Read `docs/security-week4.md` for what each found and why I accepted the bandit B608 findings in the offline data code.

## 10. What the hostile tests found in my own code
Five bugs, listed in `docs/security-week4.md` (a huge number caused a 500; a username with a trailing newline passed; a cut-off body was reported as 400; a NUL character would break PostgreSQL; the ERP client trusted paging).
The lesson: I would not have found them by reading my own code. Write the nasty test first.

## Self-test questions
1. A user is demoted from approver to viewer five minutes ago and still holds a token that was issued as an approver. What happens on their next commit, and why?
2. Why does the login endpoint do a password hash even when the username does not exist?
3. What does `alg: none` mean, and which line of code stops it? What would an attacker gain if it were accepted?
4. Why is the role not stored inside the token? Name one cost of that choice.
5. The old commit took `approved_by` in the body. Describe an attack that needed nothing but the shared key. Which check stops it now?
6. Five wrong passwords lock a username. Describe how an attacker could use that against a real user, and what limits the damage.
7. The size limit is checked from `Content-Length` and again while the body streams in. What does each check catch that the other misses?
8. Explain SSRF to someone who has never heard of it, using the webhook feature. Why check the address again at delivery time?
9. Why are the audit logs in two tables? What is the first thing you would do to make them tamper-evident?
10. bandit reported SQL-from-strings in the data preparation code. Why did I not fix those, and what must stay true for that judgement to be right?
11. pip-audit's first run listed 11 advisories. What were they against, and why did that not mean the project had vulnerable dependencies?
12. An approver can approve the scenario they created. Which OWASP risk is that, what is the usual control, and why did I leave it out?
