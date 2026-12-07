# Walkthrough: step 8, the web UI and the assistant endpoint

## What was added

* `POST /agent/chat` in `src/copilot/api/app.py`: runs the agent on a question and returns the answer, the steps it
  took, the scenarios it created, and any figures it could not trace.
* A static page in `src/copilot/ui/` (index.html, style.css, app.js) served at `/ui/`.
* `scripts/dev_up.sh`: starts the mock ERP and the API together.
* `tests/test_chat_and_ui.py`.

## Reading order

1. `ChatIn`, `ChatOut` in `src/copilot/api/schemas.py`. The shape of the endpoint.
2. `agent_chat` in `src/copilot/api/app.py`. Notice what is under the lock and what is not, and why.
3. `tests/test_chat_and_ui.py`. Each test is one promise the endpoint makes.
4. `src/copilot/ui/app.js`: `api()`, then `refresh()`, then `renderKpiTable()`, then `ask()`.
5. Run `scripts/dev_up.sh`, open http://127.0.0.1:8000/, and use it while reading the code.

## Ideas to be able to explain

* Why the page is static files served by the same API (no second server, no CORS).
* Why every server string goes in with `textContent`, and what the test `never_writes_server_text_as_html` protects.
* Why `agent_chat` does not hold the lock while the model thinks.
* Why the UI has an "Approve" button but the assistant has no commit tool: the human is the gate.
* The two UI bugs found by using it in a browser: the timer overwriting the answer after it arrived, and
  tables that cleared before they refilled. Why is "stop the clock before rendering" the right fix?
* Why `[hidden] { display: none !important; }` is needed.

## Self-test questions

1. A scenario is named `<img src=x onerror=alert(1)>`. Trace what happens from the API to the screen.
2. If two chat questions arrive at once, which parts run one at a time and which in parallel?
3. What does `ungrounded` mean in the response, and what does the UI do with it?
4. Why does the UI send the API key from the browser, and what would you change for real users?
5. What does the table show if there are 12 scenarios?
6. What would you need to add so the assistant remembers the previous question?
