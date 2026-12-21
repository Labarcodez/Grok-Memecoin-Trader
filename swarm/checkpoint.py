"""Checkpoint / resume for the live loop.

The desk is a long-running process, but processes die (a restarted laptop, a GitHub Actions job hitting its time limit). A checkpoint
carries everything that is *evidence or money* across the gap: the paper broker (cash, positions, closed trades), the edge monitor's
trade lists, the learner's label history, the policy with its validated changes, the open decision records, funnel counters and
the tokens still being tracked. It is a pickle of plain Python / numpy objects written atomically, versioned, and ignored (the desk
starts fresh and says so) if it cannot be read. Only load checkpoints this desk wrote itself.
"""
from __future__ import annotations

import os
import pickle
import time
from pathlib import Path

from swarm.fsutil import replace_retry

VERSION = 3
# agent name -> attributes that must survive a restart
AGENT_STATE = {
    "A.P.O.L.L.O": ["pending"],
    "M.E.R.C.U.R.Y": ["st"],
    "W.A.R.D.E.N": ["trades", "shadow", "baseline", "_seen_closed", "_last_eval_n", "_last_eval_t", "verdict", "summary", "equity_curve"],
    "E.V.O.L.V.E": ["due", "labels", "n_labelled", "_since_recal", "recent_ood", "recent_p", "psi", "_pid", "proposals"],
    "A.T.L.A.S": ["log"],
    "V.E.R.O.N.I.C.A": ["day", "day_start_equity", "peak_equity"],
    "H.O.M.E.R": ["index"],
    "O.R.A.C.L.E": ["recal"],
    "S.A.G.E": ["models", "cache", "mu_win", "rng", "counts", "calib", "base", "skill", "trades", "prior_info"],
    "D.A.R.W.I.N": ["affect", "ledger", "life", "lives", "_seen_closed", "base_rate", "n_case_rewards", "last_trigger"],
    "J.A.R.V.I.S": ["trade_paths", "fills", "equity_series", "banners", "mkt_counts", "t_first", "digests", "creators"],
}
KEEP_RECORD_S = 6000.0


def save(ctx, engine, path: str | Path) -> Path:
    path = Path(path)
    now = ctx.now()
    recs = {c: r for c, r in ctx.records.items()
            if now - r.get("created_ts", now) < KEEP_RECORD_S or r.get("traded") and not r.get("closed")}
    blob = {
        "v": VERSION, "saved_at": now,
        "broker": ctx.broker, "policy": ctx.policy.policy, "records": recs, "funnel": dict(ctx.funnel), "flags": dict(ctx.flags),
        "tokens": dict(ctx.market.tokens), "sol_usd": ctx.market.sol_usd,
        "agents": {n: {a: getattr(ctx.agents[n], a) for a in attrs if hasattr(ctx.agents[n], a)}
                   for n, attrs in AGENT_STATE.items() if n in ctx.agents},
        "engine": {"pool_of": engine.pool_of, "exact_ts": engine.exact_ts, "prepped": engine.prepped,
                   "grad_cache": engine.grad_cache, "stats": dict(engine.stats),
                   "anchored": set(engine.anchored)},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as f:
        pickle.dump(blob, f, protocol=pickle.HIGHEST_PROTOCOL)
    replace_retry(tmp, path)
    return path


def load(ctx, engine, path: str | Path) -> dict | None:
    """Restore into a freshly built desk. Returns a small summary, or None when there is nothing usable."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        with path.open("rb") as f:
            blob = pickle.load(f)  # noqa: S301 - written by this desk only
        if blob.get("v") != VERSION:
            return None
        ctx.broker = blob["broker"]
        ctx.policy.policy = blob["policy"]
        ctx.records.update(blob["records"])
        ctx.funnel.update(blob["funnel"])
        ctx.flags.update(blob["flags"])
        ctx.market.tokens.update(blob["tokens"])
        ctx.market.sol_usd = blob["sol_usd"]
        for n, attrs in blob["agents"].items():
            if n in ctx.agents:
                for a, v in attrs.items():
                    setattr(ctx.agents[n], a, v)
        e = blob["engine"]
        engine.pool_of.update(e["pool_of"]); engine.exact_ts.update(e["exact_ts"]); engine.prepped |= e["prepped"]
        engine.grad_cache.update(e["grad_cache"]); engine.stats.update(e["stats"])
        engine.anchored |= set(e.get("anchored", ()))
        # re-point the recalibration the policy remembers
        for T, rc in (ctx.policy.policy.get("model", {}).get("recal") or {}).items():
            if rc:
                ctx.agents["O.R.A.C.L.E"].recal[int(T)] = rc
        return {"saved_ago_s": time.time() - blob["saved_at"], "positions": len(ctx.broker.positions),
                "closed": len(ctx.broker.closed), "tokens": len(ctx.market.tokens), "labels": {k: len(v) for k, v in
                ctx.agents["E.V.O.L.V.E"].labels.items()}}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}
