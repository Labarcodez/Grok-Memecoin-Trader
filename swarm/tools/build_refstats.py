"""Reference statistics for out-of-distribution checks and score ranks, from the TRAIN / VALIDATION blocks only.

Writes ml/models/ref_stats.json:
  features[T][name] = [p1, p5, p50, p95, p99]  (train block, eligible standard-curve launches)
  val_quantiles[T]  = 101 points of the validation distribution of calibrated p_grad (rank_pct for the dashboard)
  reliability[T]    = score bins with the validation graduation rate and its Wilson 95% interval
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import swarm  # noqa: F401  (sets sys.path for mememl)
from mememl.data.launch import LIVE_FEATURES


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return float(max(c - h, 0.0)), float(min(c + h, 1.0))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/home/claude/data/work")
    ap.add_argument("--out", default=str(swarm.ML / "models" / "ref_stats.json"))
    a = ap.parse_args()
    out = {"features": {}, "val_quantiles": {}, "note": "train block only for feature ranges; validation block for score quantiles"}
    for T in (120, 300):
        d = pd.read_parquet(f"{a.work}/launch_T{T}.parquet")
        tr = d[(d.split == "train") & d.std_curve]
        out["features"][str(T)] = {f: [float(x) for x in np.nanquantile(tr[f].to_numpy(float), [0.01, 0.05, 0.5, 0.95, 0.99])]
                                   for f in LIVE_FEATURES}
        p = pd.read_parquet(f"{a.work}/preds_launch_T{T}_live_grad.parquet", columns=["mint", "split", "p_cal"])
        v = p[p.split == "val"].merge(d[d.std_curve][["mint"]], on="mint")
        out["val_quantiles"][str(T)] = [float(x) for x in np.quantile(v.p_cal, np.linspace(0, 1, 101))]
        vv = v.merge(d[["mint", "grad"]], on="mint")
        edges = np.quantile(vv.p_cal, [0, .5, .75, .9, .95, .97, .98, .99, .995, 1.0])
        edges[0], edges[-1] = 0.0, 1.0
        rel = []
        for lo, hi in zip(edges[:-1], edges[1:]):
            s_ = vv[(vv.p_cal >= lo) & (vv.p_cal <= hi if hi >= 1 else vv.p_cal < hi)]
            n, k = len(s_), int(s_.grad.sum())
            wlo, whi = _wilson(k, n)
            rel.append({"lo": float(lo), "hi": float(hi), "n": n, "rate": k / max(n, 1), "wilson_lo": wlo, "wilson_hi": whi})
        out.setdefault("reliability", {})[str(T)] = rel
    Path(a.out).write_text(json.dumps(out))
    print("wrote", a.out, Path(a.out).stat().st_size, "bytes")


if __name__ == "__main__":
    main()
