"""Train the 1-minute "quick sell" candidate that the live desk paper-tests in the shadow (swarm/shadow.py).

Decide 60 s after launch from the live features only, fill one minute later, sell at +10%, -10%, a 15% pullback, 80% curve or after
10 minutes. Target: the simulated net return is positive. Fit on the TRAIN block, early stopping and threshold (top 1% of scores) on
VAL, TEST reported. Needs the corpus: set MEMEML_HF_DIR and MEMEML_WORK_DIR.

This setup was the survivor of a search over hundreds of alternatives, so its numbers are optimistic by construction. It is a
hypothesis to test forward on live paper data, not a proven edge.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "ml")]
import lightgbm as lgb  # noqa: E402

from mememl import config as C  # noqa: E402
from mememl.data import launch as L  # noqa: E402
from mememl.eval import bootstrap_mean  # noqa: E402
from swarm.rules import simulate_path  # noqa: E402
from swarm.shadow import RULE, T  # noqa: E402

PARAMS = dict(objective="binary", num_leaves=15, learning_rate=0.02, min_data_in_leaf=200, feature_fraction=0.7,
              bagging_fraction=0.8, bagging_freq=1, lambda_l2=10.0, verbosity=-1, seed=7, deterministic=True, num_threads=4)
TOP = 0.01


def main() -> None:
    con = L.connect()
    if not con.execute("select count(*) from information_schema.tables where table_name = 'bars'").fetchone()[0]:
        L.prepare_tables(con)
    df = L.build_launch_dataset(con, T)
    df = df[df.std_curve & df.ret_net.notna()].sort_values("mint").reset_index(drop=True)
    con.register("sel", df[["mint"]])
    bars = con.execute("select b.mint, off, price_close, curve, v_sol from bars b join sel using (mint) order by b.mint, off").fetchdf()
    paths = {m: tuple(g[c].to_numpy(float) for c in ("off", "price_close", "curve", "v_sol")) for m, g in bars.groupby("mint", sort=False)}
    post = L.post_paths(con, df.mint[df.grad].tolist())
    df["y"] = [simulate_path(RULE, *paths[r.mint], T, s2g=r.s2g if r.s2g == r.s2g else np.inf, grad=bool(r.grad), post=post.get(r.mint))[0]
               for r in df.itertuples()]
    tr, va, te = (df[(df.split == s) & df.y.notna()] for s in ("train", "val", "test"))
    F = list(L.LIVE_FEATURES)
    m = lgb.train(PARAMS, lgb.Dataset(tr[F], (tr.y > 0).astype(int)), 1500, valid_sets=[lgb.Dataset(va[F], (va.y > 0).astype(int))],
                  callbacks=[lgb.early_stopping(100, verbose=False)])
    thr = float(np.quantile(m.predict(va[F]), 1 - TOP))
    report = {}
    for name, d in (("val", va), ("test", te)):
        pick = d[m.predict(d[F]) >= thr]
        mean, lo, hi = bootstrap_mean(pick.y.to_numpy(), groups=pick.creator_id.to_numpy())
        report[name] = {"picks": int(len(pick)), "mean_net": round(float(mean), 4), "ci95": [round(float(lo), 4), round(float(hi), 4)],
                        "mean_without_best_3": round(float(np.sort(pick.y.to_numpy())[:-3].mean()), 4),
                        "buy_everything_mean_net": round(float(d.y.mean()), 4)}
        print(name, report[name])
    out = C.MODELS_DIR / f"scalp_T{T}"
    out.mkdir(parents=True, exist_ok=True)
    m.save_model(str(out / "model.txt"))
    (out / "bundle.json").write_text(json.dumps({"task": "binary", "features": F, "threshold": thr, "T_seconds": T, "exit_rule": RULE,
                                                 "offline": report}, indent=1), newline="\n")


if __name__ == "__main__":
    main()
