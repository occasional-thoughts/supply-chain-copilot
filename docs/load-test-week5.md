# Load test, week 5 (7 Dec 2026)

What was measured, how, and what it does and does not tell you. The raw Locust CSVs are in `loadtest/results/20261207-091921/`
(and `default-limits/`). Re-run with `loadtest/run.sh` (needs `scripts/up.sh` running).

## What was tested

- The Copilot API in its container, backed by PostgreSQL in its own container, reading from the mock ERP container. The same
  stack as `docker-compose.yml`.
- Simulated people, 3 viewers for every planner. Each logs in once, then waits 0.5 to 2 seconds between actions and picks from:
  baseline KPIs (most often), scenario list, late orders, planned orders, compare, health, a second login, and (planners only)
  create a scenario and read its KPIs.
- Not tested: the assistant (`/agent/chat`, it waits on a local language model and is limited to 6 questions a minute per user),
  and commits (each one changes the baseline for everyone).
- Steps of 1, 5, 10, 25, 50 and 100 users, 45 seconds each. For the test the per-address rate limits were raised
  (`run.sh` does this and puts the defaults back), otherwise the limiter would stop the test at about 5 requests a second.

## Results

| Users | Requests | Failures | Median ms | 95th pct ms | 99th pct ms | Slowest ms | Requests/s | API CPU at snapshot | API memory |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 31 | 0 | 15 | 120 | 370 | 375 | 0.7 | 6.5% | 106 MiB |
| 5 | 162 | 0 | 16 | 350 | 720 | 746 | 3.6 | 10.3% | 251 MiB |
| 10 | 308 | 0 | 15 | 150 | 520 | 553 | 6.9 | 4.8% | 348 MiB |
| 25 | 746 | 0 | 18 | 690 | 940 | 1,218 | 16.7 | 74.4% | 655 MiB |
| 50 | 1,320 | 0 | 170 | 940 | 1,300 | 1,624 | 29.5 | 34.9% | 1.05 GiB |
| 100 | 2,166 | 1 | 680 | 1,800 | 2,600 | 3,060 | 48.5 | 46.3% | 1.11 GiB |

CPU is a single `docker stats` sample taken near the end of each step, so it is a hint, not a measurement.

## What the numbers say

- Up to 10 simulated people the service answers in about 15 ms at the median. The slow tail (95th percentile of 150 to 350 ms)
  comes from the occasional expensive request such as creating a scenario, which re-plans the whole network.
- Somewhere between 10 and 25 users the tail starts to grow; between 25 and 50 the median itself moves from 18 ms to 170 ms.
  That is the knee. I did not run steps in between, so I cannot say where exactly.
- Throughput stops growing near 48 requests a second. Doubling users from 50 to 100 gave 1.6 times the throughput and 4 times
  the median latency. Requests queue.
- One request in 2,166 failed at 100 users: `RemoteDisconnected` on a baseline KPI call.
  I did not find the cause. It is the sort of thing a connection backlog or keep-alive race produces, but I have not shown that, so treat it as unexplained.
- Memory grows with users (106 MiB to 1.1 GiB). I did not check whether it comes back down afterwards, so I cannot say there is no leak.

Why throughput saturates is not measured, only suspected: the service uses one global lock around scenario work, so requests
are served one at a time for the expensive part. The code reads this way, and the CPU figures (API container at 35 to 74% CPU in the busy steps, database under 2%)
fit it, but I did not profile it. The database is not the bottleneck at this size.

## With the default limits

One short run, 10 users for 40 seconds, with the limits as shipped:

- 289 requests, 7.3 a second, which stays just under the 300 a minute per-address limit.
- 20 of 20 repeat logins failed with 429. The login limit is 10 a minute per address and the 10 first logins used it all up.
  Each first login also took about 370 ms median (password hashing is deliberately slow).
- Everything else succeeded.

This matters outside the test. All these users share one address, as people behind one office proxy or one load balancer
would. Nothing here trusts `X-Forwarded-For` (on purpose), so behind a proxy every real user counts against one 300 a minute
and 10 logins a minute budget until that is configured. Ten people logging in around the same time would already be refused.

## What this does not show

- The generator ran on the same laptop as the containers, in a Linux VM with 5.8 GiB of memory. Both compete for the same CPU, so real numbers
  on separate machines would be somewhat better, but I cannot say by how much.
- The data is the 40-product synthetic network, not a customer's. A real network with 100 times the items would plan much more slowly.
- 45 seconds a step is a short test. It says nothing about hours of running, memory over time or slow leaks (no soak test).
- Only one container of the API, as shipped. I did not test more than one (the in-memory rate limiter and the global lock are both per process, so
  several would behave differently).
- The user mix is my guess at how people use it, not observed usage.
- No claim is made about a number of users it "supports". The honest summary is: comfortable for a handful of planners,
  visibly slower at 50 people acting every second or so, and I would not offer it to more than that without profiling the lock first.
