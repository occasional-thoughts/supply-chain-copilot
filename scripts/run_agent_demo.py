"""Ask the agent a question, using a local model through Ollama, and print everything it did.

Run from the project folder (Ollama must be running):
    .venv/bin/python scripts/run_agent_demo.py "What if the Chennai port closes for 20 days?"
    .venv/bin/python scripts/run_agent_demo.py --model qwen3:14b "..."

The agent can only create what-if scenarios. It has no way to change the real plan.
"""

import argparse
import json
import time

from copilot.agent import Agent, OllamaClient, Toolbox
from copilot.data import generate_dataset
from copilot.scenarios import ScenarioStore


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("question", nargs="?", default="What happens if the Chennai port is closed for 20 days, and what should we do about it?")
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--stock", action="store_true", help="also offer the stock advice tool (needs the M5 + Olist data folder)")
    args = parser.parse_args()

    store = ScenarioStore(generate_dataset(seed=42))
    advisor = None
    if args.stock:
        from copilot.inventory.advisor import StockAdvisor

        advisor = StockAdvisor.from_data()
        print("stock advice tool:", "on" if advisor else "NOT available (data folder missing)")
    agent = Agent(OllamaClient(model=args.model), Toolbox(store, advisor=advisor))
    print(f"model: {args.model}\nquestion: {args.question}\n")

    started = time.time()
    result = agent.run(args.question)
    elapsed = time.time() - started

    for number, step in enumerate(result.steps, start=1):
        if step.kind == "tool":
            print(f"step {number}: {step.action}({json.dumps(step.arguments)})")
        elif step.kind == "error":
            print(f"step {number}: ERROR {step.error}")
        else:
            print(f"step {number}: final answer")
    print(f"\nstopped because: {result.stopped_because}   time: {elapsed:.0f}s")
    print(f"scenarios created: {result.scenarios_created}")
    print(f"numbers or ids not found in any tool result: {result.ungrounded or 'none'}")
    print(f"baseline version (must still be 1): {store.baseline_version}\n")
    print("ANSWER:\n" + result.answer)


if __name__ == "__main__":
    main()
