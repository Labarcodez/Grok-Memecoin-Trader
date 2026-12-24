"""Teach the trench desk from past coins.

Rebuilds, from the public Pumpfun_Memecoin_Corpus, the same moments the live desk looks at (new, almost migrated, migrated), describes
them with the same features() function, and works out what each selling style would have earned. Small LightGBM models trained on the
older launches become the desk's starting knowledge. The newest launches are held back: the desk's own buying logic is replayed on them
with and without that knowledge, and the result is written to swarm/trench_models/meta.json.

    python -m swarm.tools.train_trenches --corpus ../corpus [--live data/trench_data.jsonl]

Needs duckdb and pandas as well as the desk's requirements. The past prices are one-minute bars, so the simulated fills are
approximations: where one bar crosses both the stop and the target, the stop is assumed.
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import tempfile
import time
from collections import deque
from pathlib import Path

import numpy as np

from swarm.market import SUPPLY
from swarm.trenches import CHECKS, EXITS, FEATURES, MIN_DEX_RESERVE_USD, STAGES, TAUGHT_DIR, TrenchDesk, features, net_return

SOL_USD = 60.0                      # the live desk measures market cap at today's SOL price
USD = 5.0                           # the size of a trench buy
VT0, VS0, CURVE = 1_073e6, 30.0, 793.1e6
P0 = VS0 / VT0                      # SOL per token at creation
START, TRAIN_END, VAL_END, TEST_START = "2026-07-04 13:12:00+00", "2026-07-08 00:00:00+00", "2026-07-10 00:00:00+00", "2026-07-11 00:00:00+00"
OUTAGE = "2026-07-11 20:04:00+00"


def price_at(v_sol: float) -> float:
    return v_sol * v_sol / (VS0 * VT0)


def progress_at(v_sol: float) -> float:
    return min(max((VT0 - VS0 * VT0 / v_sol) / CURVE, 0.0), 1.0)


def simulate(path: list, t_entry: float, entry: float) -> dict[str, tuple[float, float, str, float]]:
    """{style: (exit price, reserve, venue, seconds held)} for a buy at ``entry``, walking (end, high, low, close, reserve, venue) bars."""
    out, open_ = {}, dict(EXITS)
    peak, last, moved = entry, entry, t_entry
    row = None
    for row in path:
        end, hi, lo, cl, reserve, venue = row
        before = peak
        peak = max(peak, hi)
        if cl != last or hi != lo:
            moved = end
        last = cl
        for name, x in list(open_.items()):
            stop, sale = entry * (1.0 - x["stop"]), None
            if lo <= stop:
                sale = (stop + lo) / 2.0          # a falling price is noticed late: between the stop and the worst print
            elif x["trail"] is not None and before >= entry * (1.0 + x["arm"]) and lo <= before * (1.0 - x["trail"]):
                sale = (before * (1.0 - x["trail"]) + lo) / 2.0
            elif x["tp"] is not None and hi >= entry * (1.0 + x["tp"]):
                sale = entry * (1.0 + x["tp"])
            elif x["trail"] is not None and peak >= entry * (1.0 + x["arm"]) and cl <= peak * (1.0 - x["trail"]):
                sale = cl
            elif end - t_entry >= x["max_s"] or end - moved >= x["quiet_s"]:
                sale = cl
            if sale is not None:
                out[name] = (sale, reserve, venue, end - t_entry)
                del open_[name]
        if not open_:
            break
    for name in open_:                            # the record ends: sell at the last price seen
        out[name] = (row[3], row[4], row[5], row[0] - t_entry) if row else (entry, VS0, "curve", 0.0)
    return out


def outcomes(path: list, t_entry: float, entry: float, v_in: float, venue_in: str) -> tuple[list, list]:
    sims = simulate(path, t_entry, entry) if path else {}
    rets, held = [], []
    for name in EXITS:
        sale, reserve, venue, secs = sims.get(name, (entry, v_in, venue_in, 0.0))
        rets.append(net_return(USD, entry, sale, v_in, reserve, venue_in, venue, SOL_USD))
        held.append(secs)
    return rets, held


# ---- reading the corpus ------------------------------------------------------------------------------------------------------
def read(corpus: Path, limit: int | None = None):
    import duckdb
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'; SET threads=4; SET memory_limit='5GB'")
    f = {n: (corpus / f"{n}.parquet").as_posix() for n in ("tokens", "snapshots", "postgard_snapshots")}
    end = con.execute(f"SELECT max(detected_at) FROM '{f['tokens']}'").fetchone()[0].isoformat()
    con.execute(f"""CREATE TEMP TABLE toks AS
        WITH t AS (SELECT mint, detected_at, creator, lower(coalesce(symbol, '')) AS sym, coalesce(initial_buy_sol, 0) AS dev,
                          epoch(graduated_at) - epoch(detected_at) AS grad_s
                   FROM '{f['tokens']}'
                   WHERE NOT coalesce(is_mayhem_mode, FALSE) AND detected_at >= TIMESTAMPTZ '{START}'
                     AND detected_at <= TIMESTAMPTZ '{end}' - INTERVAL 2 HOUR
                     AND NOT (detected_at >= TIMESTAMPTZ '{OUTAGE}' - INTERVAL 2 HOUR AND detected_at < TIMESTAMPTZ '{OUTAGE}'))
        SELECT mint, epoch(detected_at) AS t0, dev, grad_s,
               count(*) OVER (PARTITION BY creator ORDER BY detected_at RANGE BETWEEN INTERVAL 24 HOUR PRECEDING AND CURRENT ROW) AS launches,
               count(*) OVER (PARTITION BY sym ORDER BY detected_at RANGE BETWEEN INTERVAL 6 HOUR PRECEDING AND CURRENT ROW) AS tickers,
               CASE WHEN detected_at < TIMESTAMPTZ '{TRAIN_END}' THEN 0 WHEN detected_at < TIMESTAMPTZ '{VAL_END}' THEN 1
                    WHEN detected_at >= TIMESTAMPTZ '{TEST_START}' THEN 2 ELSE 3 END AS split
        FROM t""")
    if limit:
        con.execute(f"DELETE FROM toks WHERE hash(mint) % 1000 >= {int(limit)}")
    toks = con.execute("SELECT * FROM toks ORDER BY mint").fetchnumpy()
    bars = con.execute(f"""SELECT s.mint, epoch(s.bucket_start) - t.t0 AS off, s.bucket_seconds AS len, s.price_high AS hi, s.price_low AS lo,
               s.price_close AS cl, s.v_sol_eob / 1e9 AS v, s.trade_count AS n, s.buy_count AS b, s.sell_count AS sl,
               s.buy_volume_sol + s.sell_volume_sol AS vol
        FROM '{f['snapshots']}' s JOIN toks t USING (mint) WHERE s.phase IN (1, 2) AND s.price_close > 0 ORDER BY s.mint, off""").fetchnumpy()
    post = con.execute(f"""SELECT p.mint, t.grad_s + p.seconds_since_graduation AS off, p.seconds_since_graduation AS since, p.price_native AS px,
               p.liquidity_usd AS liq, p.price_usd / p.price_native AS sol, coalesce(p.volume_5m, 0) AS v5, coalesce(p.buys_5m, 0) AS b5,
               coalesce(p.sells_5m, 0) AS s5, p.price_change_5m AS chg
        FROM '{f['postgard_snapshots']}' p JOIN toks t USING (mint)
        WHERE t.grad_s IS NOT NULL AND p.price_native > 0 AND p.price_usd > 0 AND p.liquidity_usd > 0 AND p.dex_id = 'pumpswap'
          AND p.seconds_since_graduation <= 5600 ORDER BY p.mint, off""").fetchnumpy()
    return toks, bars, post


def spans(mints: np.ndarray) -> dict:
    """mint -> slice, for columns already sorted by mint."""
    if not len(mints):
        return {}
    cuts = np.flatnonzero(mints[1:] != mints[:-1]) + 1
    edges = np.concatenate(([0], cuts, [len(mints)]))
    return {mints[a]: slice(a, b) for a, b in zip(edges[:-1], edges[1:])}


def candidates(toks, bars, post):
    """Yield (split, decision wall time, stage, features, [return per style], [seconds held per style])."""
    bs, ps = spans(bars["mint"]), spans(post["mint"])
    num = lambda a: np.ma.filled(np.ma.asarray(a, dtype=float), 0.0)
    for i, mint in enumerate(toks["mint"]):
        sl = bs.get(mint)
        if sl is None:
            continue
        dev, t0, split = float(toks["dev"][i]), float(toks["t0"][i]), int(toks["split"][i])
        launches, tickers = int(toks["launches"][i]), int(toks["tickers"][i])
        off, ln = num(bars["off"][sl]), num(bars["len"][sl])
        end = off + ln
        n = num(bars["n"][sl])
        untraded = np.cumsum(n) == 0             # the record ignores the creator's own buy until somebody else trades
        v = num(bars["v"][sl])
        hi, lo, cl = num(bars["hi"][sl]), num(bars["lo"][sl]), num(bars["cl"][sl])
        bought = price_at(VS0 + dev)
        v = np.where(untraded, VS0 + dev, v)
        hi, lo, cl = (np.where(untraded, bought, a) for a in (hi, lo, cl))
        buys, sells, vol = num(bars["b"][sl]), num(bars["sl"][sl]), num(bars["vol"][sl])
        vol_c, n_c, b_c, s_c = np.cumsum(vol), np.cumsum(n), np.cumsum(buys), np.cumsum(sells)
        peak = np.maximum.accumulate(np.maximum(hi, max(P0, bought)))
        prog = np.array([progress_at(x) if x > 0 else 0.0 for x in v])
        done = np.flatnonzero(prog >= 0.999)
        grad = int(done[0]) if len(done) else len(v)                  # first bar after which the coin has left the curve
        pl = ps.get(mint)
        dex = []
        if pl is not None:
            px, liq, poff = num(post["px"][pl]), num(post["liq"][pl]), num(post["off"][pl])
            dex = [(poff[j], px[j], px[j], px[j], max(liq[j] / 2.0, MIN_DEX_RESERVE_USD), "dex") for j in range(len(px))]

        def path_after(k: int) -> list:
            stop = end[k] + 3800.0
            rows = [(end[j], hi[j], lo[j], cl[j], v[j], "curve") for j in range(k + 1, min(grad, len(v))) if end[j] <= stop]
            if grad < len(v):
                rows += [r for r in dex if end[k] < r[0] <= stop]
            return rows

        def curve_candidate(stage: str, k: int):
            age = float(end[k])
            earlier = np.flatnonzero(end <= age - 60.0)
            state = {"price": cl[k], "age_s": age, "progress": prog[k], "p0": P0, "price_1m": cl[earlier[-1]] if len(earlier) else P0,
                     "peak": peak[k], "vol_sol": vol_c[k], "vol_1m": vol[k] * 60.0 / ln[k], "trades": n_c[k], "trades_1m": n[k] * 60.0 / ln[k],
                     "buys": b_c[k], "sells": s_c[k], "dev_sol": dev, "supply": SUPPLY}
            entry = cl[k] + ((cl[k + 1] - cl[k]) * 5.0 / ln[k + 1] if k + 1 < len(cl) else 0.0)     # filled 5 s after the decision
            x = features(state, launches, tickers, None, SOL_USD)
            rets, held = outcomes(path_after(k), age + 5.0, entry, v[k], "curve")
            return split, t0 + age, stage, x, rets, held

        for age in (60.0, 120.0):
            k = int(np.searchsorted(end, age + 1.0)) - 1
            if 0 <= k < grad and prog[k] < CHECKS["almost"][0] and age - end[k] < 30.0:
                yield curve_candidate("new", k)
        for level in CHECKS["almost"]:
            hit = np.flatnonzero(prog >= level)
            if len(hit) and hit[0] < grad:
                yield curve_candidate("almost", int(hit[0]))

        if pl is None:
            continue
        since, sol = num(post["since"][pl]), num(post["sol"][pl])
        v5, b5, s5 = num(post["v5"][pl]), num(post["b5"][pl]), num(post["s5"][pl])
        chg = num(post["chg"][pl])
        for after in CHECKS["migrated"]:
            j = int(np.searchsorted(since, after))
            if j >= len(since) or since[j] >= after + 120.0:
                continue
            price = px[j]
            move = chg[j] / 100.0
            trades, volume = b5[j] + s5[j], (v5[j] / sol[j] if sol[j] > 0 else 0.0)
            state = {"price": price, "age_s": float(poff[j]), "progress": 1.0, "p0": price / (1.0 + move) if move > -0.99 else price,
                     "price_1m": None, "peak": max(price, peak[min(grad, len(peak) - 1)]), "vol_sol": volume, "vol_1m": volume / 5.0,
                     "trades": trades, "trades_1m": trades / 5.0, "buys": b5[j], "sells": s5[j], "liquidity_usd": liq[j], "dev_sol": dev,
                     "supply": SUPPLY}
            x = features(state, launches, tickers, None, SOL_USD)
            later = [r for r in dex if poff[j] < r[0] <= poff[j] + 3800.0]
            entry = price + ((later[0][3] - price) * min(5.0 / max(later[0][0] - poff[j], 5.0), 1.0) if later else 0.0)
            rets, held = outcomes(later, poff[j] + 5.0, entry, max(liq[j] / 2.0, MIN_DEX_RESERVE_USD), "dex")
            yield split, t0 + float(poff[j]), "migrated", x, rets, held


def live_rows(path: Path):
    """Finished candidates the running desk logged: they join the training set, never the held-back test."""
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            if len(r["x"]) == len(FEATURES) and r["stage"] in STAGES:
                yield 0, float(r["t"]), r["stage"], np.asarray(r["x"], float), [r["ret"][e] for e in EXITS], [0.0] * len(EXITS)
        except (ValueError, KeyError, TypeError):
            continue


# ---- training and testing ----------------------------------------------------------------------------------------------------
def train(X, Y, split, stage_id):
    import lightgbm as lgb
    models = {}
    for si, stage in enumerate(STAGES):
        tr, va = (stage_id == si) & (split == 0), (stage_id == si) & (split == 1)
        leaf = 200 if tr.sum() > 20_000 else 50
        params = {"objective": "regression", "num_leaves": 15, "learning_rate": 0.02, "min_data_in_leaf": leaf, "lambda_l2": 10.0,
                  "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1, "verbosity": -1, "seed": 7}
        for ei, style in enumerate(EXITS):
            y = np.clip(Y[:, ei], -0.99, 3.0)
            dtr = lgb.Dataset(X[tr], y[tr], free_raw_data=False)
            models[(stage, style)] = lgb.train(params, dtr, 3000, valid_sets=[lgb.Dataset(X[va], y[va], reference=dtr)],
                                               callbacks=[lgb.early_stopping(150, verbose=False)])
    return models


def replay(rows: list, models: dict, precision: float | None, gap_s: float = 180.0, seed: int = 7) -> dict:
    """Run the desk's own pick() over past candidates in time order, learning from each outcome only once it is known.

    ``precision=None`` is the desk with no lessons from history (what it did before)."""
    with tempfile.TemporaryDirectory() as tmp:
        desk = TrenchDesk(None, None, tmp, gap_s=gap_s, seed=seed, load=False, taught=None)
    if precision is not None:
        from swarm.learn.bayes import BayesLin
        prior = np.zeros(len(FEATURES) + 1)
        prior[-1] = 1.0
        desk.models = {s: {e: BayesLin(len(prior), prior, precision, 0.5, 0.999) for e in EXITS} for s in STAGES}
    taught = {}
    if precision is not None:
        for si, stage in enumerate(STAGES):
            idx = [i for i, r in enumerate(rows) if r[1] == stage]
            if idx:
                X = np.stack([rows[i][2] for i in idx])
                preds = {e: np.clip(models[(stage, e)].predict(X), -1.0, 3.0) for e in EXITS}
                for n, i in enumerate(idx):
                    taught[i] = {e: float(preds[e][n]) for e in EXITS}
    zero = dict.fromkeys(EXITS, 0.0)
    bought = {s: [] for s in STAGES}
    waiting: list = []
    for i, (t, stage, x, rets, held) in enumerate(rows):
        while waiting and waiting[0][0] <= t:
            _, _, s, e, xv, r = heapq.heappop(waiting)
            desk.models[s][e].update(xv, min(max(r, -0.99), 3.0))
        h = taught.get(i, zero)
        style, _pred, confident, take = desk.pick(t, stage, x, h)
        if take:
            desk.last_buy[stage] = t
            bought[stage].append(rets[list(EXITS).index(style)])
        for k, e in enumerate(EXITS):
            heapq.heappush(waiting, (t + 5.0 + held[k], i * 3 + k, stage, e, np.append(x, h[e]), rets[k]))
    return bought


def stat(values: list) -> dict:
    a = np.asarray(values, float)
    if not len(a):
        return {"n": 0}
    half = 1.96 * a.std(ddof=1) / np.sqrt(len(a)) if len(a) > 1 else float("nan")
    return {"n": len(a), "mean": round(float(a.mean()), 4), "ci95": [round(float(a.mean() - half), 4), round(float(a.mean() + half), 4)],
            "win_rate": round(float((a > 0).mean()), 4)}


def main() -> None:
    ap = argparse.ArgumentParser(description="Teach the trench desk from past coins")
    ap.add_argument("--corpus", required=True, help="folder with tokens, snapshots and postgard_snapshots parquet files")
    ap.add_argument("--live", help="data/trench_data.jsonl from a running desk, added to the training set")
    ap.add_argument("--out", default=str(TAUGHT_DIR))
    ap.add_argument("--sample", type=int, help="use only this many coins per thousand (for a quick trial)")
    a = ap.parse_args()
    t0 = time.time()
    toks, bars, post = read(Path(a.corpus), a.sample)
    print(f"{len(toks['mint']):,} coins, {len(bars['mint']):,} price bars, {len(post['mint']):,} after-migration prices ({time.time() - t0:.0f}s)",
          flush=True)
    data = list(candidates(toks, bars, post))
    del bars, post
    extra = list(live_rows(Path(a.live))) if a.live else []
    data += extra
    split = np.array([d[0] for d in data])
    stage_id = np.array([STAGES.index(d[2]) for d in data])
    X = np.stack([d[3] for d in data]).astype(np.float32)
    Y = np.array([d[4] for d in data], float)
    print(f"{len(data):,} moments to learn from ({time.time() - t0:.0f}s)", flush=True)
    for si, s in enumerate(STAGES):
        print(f"  {s:9} train {int(((stage_id == si) & (split == 0)).sum()):>7,}  check {int(((stage_id == si) & (split == 1)).sum()):>7,}"
              f"  held back {int(((stage_id == si) & (split == 2)).sum()):>7,}", flush=True)
    models = train(X, Y, split, stage_id)

    def block(which: int) -> list:
        return sorted(((d[1], d[2], d[3], d[4], d[5]) for d in data if d[0] == which), key=lambda r: r[0])

    check, held_back = block(1), block(2)
    tried = {}
    for p in (5.0, 20.0, 80.0, 320.0):                # how firmly to believe history: chosen on the check days, not the held-back ones
        got = [replay(check, models, p, seed=s) for s in range(3)]
        tried[p] = float(np.mean([v for g in got for s in STAGES for v in g[s]]))
        print(f"  belief {p:>5}: mean buy on check days {tried[p]:+.4f}", flush=True)
    precision = max(tried, key=tried.get)

    results = {}
    cold = [replay(held_back, models, None, seed=s) for s in range(5)]
    warm = [replay(held_back, models, precision, seed=s) for s in range(5)]
    for s in STAGES:
        rows = [r for r in held_back if r[1] == s]
        results[s] = {"every_coin": stat([float(np.mean(r[3])) for r in rows]),
                      "bought_without_history": stat([v for g in cold for v in g[s]]),
                      "bought_with_history": stat([v for g in warm for v in g[s]])}
        # five runs repeat largely the same coins: report the average run's size so the interval is not five times too narrow
        for key, runs in (("bought_without_history", cold), ("bought_with_history", warm)):
            one = stat(runs[0][s])
            results[s][key].update(n=one.get("n", 0), ci95=one.get("ci95"))
    print(json.dumps(results, indent=1), flush=True)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    for (stage, style), m in models.items():
        text = m.model_to_string().replace("\r\n", "\n")
        digest.update(text.encode())
        (out / f"{stage}_{style}.txt").write_bytes(text.encode("utf-8"))
    meta = {"id": digest.hexdigest()[:12], "features": list(FEATURES), "precision": precision, "coins": len(toks["mint"]),
            "moments": len(data), "live_moments": len(extra), "launches": f"{START[:10]} to 2026-07-14 (held back from {TEST_START[:10]})",
            "held_back": results,
            "notes": "Simulated from one-minute prices, after fees and price impact. The held-back days have been used by earlier tests of "
                     "this project, so only forward paper trading is fresh evidence. pump.fun only, no Mayhem coins."}
    (out / "meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"saved to {out} ({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    main()
