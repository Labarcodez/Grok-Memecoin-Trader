"""Pre-register the launch-entry thresholds from the VALIDATION block only (never the test block).

For each decision time T the entry gate is "calibrated p_grad >= q-th validation quantile" over eligible, standard-curve
launches. The quantile (top 3%) is a prior choice, not tuned on returns: the offline evaluation found no selection with a
positive net return, so the point of trading this gate on paper is to gather forward evidence, not to harvest a known edge.

    python -m swarm.tools.calibrate_policy --work /home/claude/data/work
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/home/claude/data/work")
    ap.add_argument("--top-pct", type=float, default=3.0)
    a = ap.parse_args()
    out = {}
    for T in (120, 300):
        d = pd.read_parquet(f"{a.work}/launch_T{T}.parquet", columns=["mint", "split", "std_curve", "grad", "ret_net"])
        p = pd.read_parquet(f"{a.work}/preds_launch_T{T}_live_grad.parquet", columns=["mint", "split", "p_cal"])
        m = d.merge(p[["mint", "p_cal"]], on="mint")
        v = m[(m.split == "val") & m.std_curve]
        thr = float(np.quantile(v.p_cal, 1 - a.top_pct / 100))
        out[str(T)] = {"min_p_grad": round(thr, 5), "val_n": int(len(v)), "val_base_rate": float(v.grad.mean()),
                       "val_hit_rate_at_thr": float(v[v.p_cal >= thr].grad.mean()), "top_pct": a.top_pct,
                       "val_mean_ret_at_thr": float(v[v.p_cal >= thr].ret_net.mean())}
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
