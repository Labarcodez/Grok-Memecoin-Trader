"""Research table for the learner with MANY decision times, not just T=120/300.

For every token and every decision time T in TS where it is still on the bonding curve and has traded recently, build causal
features from the bars that closed by T and the net return the desk would book entering at T+latency under several exit rules
(``swarm.rules.simulate_path``, the code that trades). Output: <work>/cand_multit.parquet.
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import duckdb
import numpy as np
import pandas as pd

import swarm  # noqa: F401
from swarm.rules import simulate_path

WORK = "/home/claude/data/work"
HF = "/home/claude/data/hf"
TS = (120, 240, 360, 540, 720, 960, 1200, 1500)
BASE = {"curve_exit_pct": 90.0, "trail_pullback": 0.15, "hard_stop": 0.30, "max_hold_min": 30, "dead_tape_min": 4, "latency_s": 60}
ARMS = {"r0": {}, "r5": {"trail_pullback": 0.99, "hard_stop": 0.99}, "r2": {"trail_pullback": 0.40, "hard_stop": 0.50}}
G: dict = {}


def _init(bars, meta, posts):
    G["bars"], G["meta"], G["posts"] = bars, meta, posts


def _feat(b: dict, T: int, meta: tuple) -> dict | None:
    end = b["off"] + 60
    k = int(np.searchsorted(end, T, side="right"))          # bars that have closed by T
    if k < 2:
        return None
    sl = slice(0, k)
    tc, px, cv, vs = b["trade_count"][sl], b["price_close"][sl], b["curve"][sl], b["v_sol"][sl]
    tot = tc.sum()
    if tot < 5:
        return None
    last_t = end[k - 1]
    if T - last_t > 180 or tc[-3:].sum() == 0:
        return None                                       # the tape is dead: not a candidate
    if cv[-1] >= 99.0:
        return None
    bv, sv = b["buy_volume_sol"][sl], b["sell_volume_sol"][sl]
    w = lambda a, n: float(a[-n:].sum())                  # noqa: E731
    p0 = px[0] if px[0] > 0 else np.nan
    n3 = min(3, k)
    def ret(n):
        j = max(k - 1 - n, 0)
        return float(px[-1] / px[j] - 1) if px[j] > 0 else 0.0
    hi = float(np.max(px))
    f = dict(T=T, n_bars=k, since_last=float(T - last_t), trades=float(tot), trades_l3=w(tc, 3), trades_l1=w(tc, 1),
             vol=float(bv.sum() + sv.sum()), vol_l3=w(bv, 3) + w(sv, 3), vol_l1=w(bv, 1) + w(sv, 1),
             buy_ratio=float(bv.sum() / max(bv.sum() + sv.sum(), 1e-9)), buy_ratio_l3=float(w(bv, 3) / max(w(bv, 3) + w(sv, 3), 1e-9)),
             net_flow=float(bv.sum() - sv.sum()), net_flow_l3=w(bv, 3) - w(sv, 3),
             curve=float(cv[-1]), d_curve1=float(cv[-1] - cv[max(k - 2, 0)]), d_curve3=float(cv[-1] - cv[max(k - 4, 0)]),
             d_curve5=float(cv[-1] - cv[max(k - 6, 0)]), ret1=ret(1), ret3=ret(3), ret5=ret(5), ret_all=float(px[-1] / p0 - 1) if p0 == p0 else 0.0,
             dd_high=float(px[-1] / hi - 1), mcap=float(b["mcap"][k - 1]), v_sol=float(vs[-1]), wallets=float(b["unique_wallets"][sl].max()),
             wallets_l3=float(b["unique_wallets"][max(k - 3, 0):k].sum()), big_buy=float(b["largest_buy_sol"][sl].max()), big_sell=float(b["largest_sell_sol"][sl].max()),
             vol_accel=float((w(bv, n3) + w(sv, n3)) / max(n3, 1) / max((bv.sum() + sv.sum()) / k, 1e-9)),
             c_tok=meta[0], c_rug=meta[1], init_buy=meta[2], dev_pct=meta[3], snipe=meta[4], mayhem=meta[5], cashback=meta[6])
    return f


def _one(job):
    mint, grad, s2g = job
    b = G["bars"].get(mint)
    if b is None:
        return []
    meta = G["meta"][mint]
    post = G["posts"].get(mint) if grad else None
    s2g_f = s2g if (s2g is not None and s2g == s2g) else float("inf")
    rules = [{**BASE, **a} for a in ARMS.values()]
    rows = []
    path = (b["off"], b["price_close"], b["curve"], b["v_sol"])
    for T in TS:
        if grad and s2g_f <= T + 60:
            continue
        f = _feat(b, T, meta)
        if f is None:
            continue
        rets = [simulate_path(r, *path, T, s2g=s2g_f, grad=grad, post=post)[0] for r in rules]
        if rets[0] != rets[0]:
            continue
        f["mint"] = mint
        f["grad"] = int(grad)
        for kname, v in zip(ARMS, rets):
            f[kname] = v
        rows.append(f)
    return rows


def main(out: str = f"{WORK}/cand_multit.parquet") -> None:
    con = duckdb.connect(f"{WORK}/work.duckdb", read_only=True)
    tok = con.execute("SELECT * FROM tok WHERE split IN ('train','val','test')").fetchdf()
    tok["ts"] = (pd.to_datetime(tok["detected_at"], utc=True) - pd.Timestamp(0, tz="UTC")).dt.total_seconds()
    bars = con.execute("""SELECT b.mint, off, trade_count, buy_volume_sol, sell_volume_sol, largest_buy_sol, largest_sell_sol, unique_wallets,
                          price_close, curve, mcap, v_sol FROM bars b JOIN tok USING (mint) WHERE tok.split IN ('train','val','test') ORDER BY b.mint, off""").fetchdf()
    cols = ["off", "trade_count", "buy_volume_sol", "sell_volume_sol", "largest_buy_sol", "largest_sell_sol", "unique_wallets", "price_close", "curve", "mcap", "v_sol"]
    bd = {m: {c: g[c].to_numpy(float) for c in cols} for m, g in bars.groupby("mint", sort=False)}
    nz = lambda v: 0.0 if v is None or v != v else float(v)    # noqa: E731
    meta = {r.mint: (nz(r.creator_past_tokens), nz(r.creator_past_rugs), nz(r.initial_buy_sol), nz(r.dev_buy_pct), nz(r.launch_snipe_delta_sol),
                     nz(r.is_mayhem), nz(r.is_cashback)) for r in tok.itertuples(index=False)}
    gm = tok.loc[tok["grad"].fillna(False).astype(bool), "mint"].tolist()
    con.register("gm", pd.DataFrame({"mint": gm}))
    rows = con.execute(f"""SELECT p.mint, list(p.seconds_since_graduation ORDER BY p.seconds_since_graduation), list(p.price_usd ORDER BY p.seconds_since_graduation)
                           FROM '{HF}/postgard_snapshots.parquet' p JOIN gm USING (mint) WHERE p.seconds_since_graduation <= 2700 AND p.price_usd > 0 GROUP BY p.mint""").fetchall()
    posts = {m: (np.asarray(a, float), np.asarray(b_, float)) for m, a, b_ in rows}
    jobs = [(r.mint, bool(r.grad) if r.grad == r.grad and r.grad is not None else False, r.s2g) for r in tok.itertuples(index=False)]
    with Pool(2, initializer=_init, initargs=(bd, meta, posts)) as pool:
        res = pool.map(_one, jobs, chunksize=500)
    df = pd.DataFrame([r for rr in res for r in rr])
    info = tok[["mint", "split", "ts", "creator_id"]]
    df = df.merge(info, on="mint", how="left")
    df.to_parquet(out)
    print("rows", len(df), "->", out)
    print(df.groupby(["split", "T"]).agg(n=("mint", "size"), grad=("grad", "mean"), r0=("r0", "mean"), r5=("r5", "mean")).round(3).to_string())


if __name__ == "__main__":
    main(*sys.argv[1:])
