"""Research table for the learner: every eligible launch candidate (T=120 and T=300) with its net return under several exit rules.

Uses the SAME simulator code that trades (swarm.rules.simulate_path), so a return here is what the desk would book.
Output: <work>/cand_arms.parquet (one row per candidate x T, columns r0..r5 = net return of each exit arm).
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import duckdb
import numpy as np
import pandas as pd

import swarm  # noqa: F401  (puts the vendored ml package on sys.path)
from swarm.rules import simulate_path

WORK = "/home/claude/data/work"
HF = "/home/claude/data/hf"
BASE = {"curve_exit_pct": 90.0, "trail_pullback": 0.15, "hard_stop": 0.30, "max_hold_min": 30, "dead_tape_min": 4, "latency_s": 60}
ARMS = {
    "r0": {},                                                   # the desk's current rule
    "r1": {"trail_pullback": 0.25},
    "r2": {"trail_pullback": 0.40, "hard_stop": 0.50},
    "r3": {"curve_exit_pct": 80.0},
    "r4": {"curve_exit_pct": 95.0},
    "r5": {"trail_pullback": 0.99, "hard_stop": 0.99},          # no stop: hold to the curve exit or the end of the bars
}
_G: dict = {}


def _init(paths, posts, rules):
    _G["paths"], _G["posts"], _G["rules"] = paths, posts, rules


def _one(args):
    mint, T, grad, s2g = args
    p = _G["paths"].get(mint)
    if p is None:
        return [np.nan] * len(_G["rules"])
    post = _G["posts"].get(mint) if grad else None
    out = []
    for rule in _G["rules"]:
        r, _, _ = simulate_path(rule, *p, T, s2g=s2g if s2g == s2g and s2g is not None else float("inf"), grad=grad, post=post)
        out.append(r)
    return out


def main(out: str = f"{WORK}/cand_arms.parquet") -> None:
    con = duckdb.connect(f"{WORK}/work.duckdb", read_only=True)
    frames = []
    for T in (120, 300):
        d = pd.read_parquet(f"{WORK}/launch_T{T}.parquet")
        d["T"] = T
        frames.append(d)
    cand = pd.concat(frames, ignore_index=True)
    cand = cand[cand["split"].isin(["train", "val", "test"])].reset_index(drop=True)
    mints = cand["mint"].unique().tolist()
    con.register("sel", pd.DataFrame({"mint": mints}))
    bars = con.execute("SELECT b.mint, off, price_close, curve, v_sol FROM bars b JOIN sel USING (mint) ORDER BY b.mint, off").fetchdf()
    paths = {m: (g["off"].to_numpy(float), g["price_close"].to_numpy(float), g["curve"].to_numpy(float), g["v_sol"].to_numpy(float))
             for m, g in bars.groupby("mint", sort=False)}
    gm = cand.loc[cand["grad"].fillna(False).astype(bool), "mint"].unique().tolist()
    con.register("gm", pd.DataFrame({"mint": gm}))
    rows = con.execute(f"""SELECT p.mint, list(p.seconds_since_graduation ORDER BY p.seconds_since_graduation), list(p.price_usd ORDER BY p.seconds_since_graduation)
                           FROM '{HF}/postgard_snapshots.parquet' p JOIN gm USING (mint) WHERE p.seconds_since_graduation <= 2700 AND p.price_usd > 0 GROUP BY p.mint""").fetchall()
    posts = {m: (np.asarray(a, float), np.asarray(b, float)) for m, a, b in rows}
    rules = [{**BASE, **ARMS[k]} for k in ARMS]
    jobs = [(r.mint, int(r.T), bool(r.grad) if r.grad == r.grad and r.grad is not None else False, r.s2g) for r in cand.itertuples(index=False)]
    with Pool(2, initializer=_init, initargs=(paths, posts, rules)) as pool:
        res = pool.map(_one, jobs, chunksize=2000)
    arr = np.asarray(res, float)
    for i, k in enumerate(ARMS):
        cand[k] = arr[:, i]
    cand["ts"] = (pd.to_datetime(cand["detected_at"], utc=True) - pd.Timestamp(0, tz="UTC")).dt.total_seconds()
    cand.to_parquet(out)
    print("rows", len(cand), "->", out)
    print(cand.groupby(["split", "T"])[list(ARMS)].agg(["mean", "median"]).round(4).T.to_string())


if __name__ == "__main__":
    main(*sys.argv[1:])
