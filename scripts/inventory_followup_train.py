"""Follow-up experiment 1: the agent adjusts the TUNED formula, not the untuned one. Usage:

    .venv/bin/python scripts/inventory_followup_train.py <seed> [timesteps]

Same network, same PPO settings as scripts/inventory_budget_train.py, nothing re-tuned. Two differences, both fixed before training:
'answer 0' now means the tuned formula for the nearest of the budget shares 0.5/0.7/0.9 (settings from tuned.json), and practice
budgets are drawn around those three shares (+-0.05) instead of anywhere between 0.4 and 1.0. Writes ppo-tuned-seed<seed>.zip.
"""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def main() -> None:
    import pandas as pd
    from stable_baselines3 import PPO
    from stable_baselines3.common.env_util import make_vec_env
    from stable_baselines3.common.vec_env import SubprocVecEnv, VecNormalize

    from copilot.inventory import evaluate as ev
    from copilot.inventory.budget_env import BudgetEnv
    from copilot.inventory.leadtimes import build_pools
    from copilot.inventory.portfolio import Heuristic
    from copilot.inventory.protocol import BETAS, split_items
    from copilot.inventory.sim import Costs
    from copilot.realdata.paths import data_dir, olist_parquet

    seed = int(sys.argv[1])
    steps = int(sys.argv[2]) if len(sys.argv) > 2 else 1_500_000
    out = data_dir() / "inventory-budget"
    tuned = json.loads((out / "tuned.json").read_text())
    bases = {float(b): Heuristic(t["zs"], t["qs"], t["mode"], t["aware"]) for b, t in tuned.items()}
    pools = build_pools(pd.read_parquet(olist_parquet() / "deliveries.parquet"))
    train_items, _ = split_items(ev.load_items(data_dir() / "m5-clean", 300))
    costs = Costs()
    env = make_vec_env(lambda: BudgetEnv(train_items, pools, costs, bases=bases, train_betas=BETAS), n_envs=8, seed=seed, vec_env_cls=SubprocVecEnv)
    env = VecNormalize(env, norm_obs=False, norm_reward=True, gamma=0.995)
    model = PPO("MlpPolicy", env, seed=seed, n_steps=512, batch_size=512, gamma=0.995, gae_lambda=0.95, learning_rate=3e-4,
                policy_kwargs=dict(net_arch=[64, 64], log_std_init=-1.0), verbose=0, device="cpu")
    started, done = time.time(), 0
    while done < steps:
        model.learn(total_timesteps=100_000, reset_num_timesteps=False)
        done += 100_000
        print(f"seed {seed}: {done:,} steps, {time.time() - started:.0f}s", flush=True)
    model.save(out / f"ppo-tuned-seed{seed}")
    print("saved")


if __name__ == "__main__":
    main()
