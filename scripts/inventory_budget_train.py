"""Train the learning agent on the shared-budget game. Usage:

    .venv/bin/python scripts/inventory_budget_train.py <seed> [timesteps]

Writes the agent to $COPILOT_DATA_DIR/inventory-budget/ppo-seed<seed>.zip. The agent only ever practises on the 200 learning items
and the learning period (see copilot/inventory/protocol.py). Hyperparameters are PPO defaults chosen before any scoring and not tuned.
"""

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
    from copilot.inventory.protocol import split_items
    from copilot.inventory.sim import Costs
    from copilot.realdata.paths import data_dir, olist_parquet

    seed = int(sys.argv[1])
    steps = int(sys.argv[2]) if len(sys.argv) > 2 else 1_500_000
    pools = build_pools(pd.read_parquet(olist_parquet() / "deliveries.parquet"))
    train_items, _ = split_items(ev.load_items(data_dir() / "m5-clean", 300))
    costs = Costs()
    env = make_vec_env(lambda: BudgetEnv(train_items, pools, costs), n_envs=8, seed=seed, vec_env_cls=SubprocVecEnv)
    env = VecNormalize(env, norm_obs=False, norm_reward=True, gamma=0.995)
    model = PPO("MlpPolicy", env, seed=seed, n_steps=512, batch_size=512, gamma=0.995, gae_lambda=0.95, learning_rate=3e-4,
                policy_kwargs=dict(net_arch=[64, 64], log_std_init=-1.0), verbose=0, device="cpu")
    out = data_dir() / "inventory-budget"
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    done = 0
    while done < steps:
        model.learn(total_timesteps=100_000, reset_num_timesteps=False)
        done += 100_000
        print(f"seed {seed}: {done:,} steps, {time.time() - started:.0f}s", flush=True)
    model.save(out / f"ppo-seed{seed}")
    env.save(str(out / f"ppo-seed{seed}-vecnorm.pkl"))
    print("saved")


if __name__ == "__main__":
    main()
