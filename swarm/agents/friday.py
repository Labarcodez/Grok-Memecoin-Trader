from __future__ import annotations

import numpy as np

from swarm.agents.base import Agent
from swarm.features import launch_features

TOLERANCE_S = 90  # the models were trained at exactly T; a wake-up later than T + 90s is skipped, not scored


class Friday(Agent):
    name = "F.R.I.D.A.Y"
    role = "Market scanner: watches every new pair and wakes the desk at each model decision age"
    kind = "rules"

    def on_new_token(self, tok) -> None:
        ctx = self.ctx
        ctx.funnel["new_pairs"] += 1
        pol = ctx.policy.get("entry.launch")
        if not pol["enabled"] or ctx.mode == "live":     # live: the engine fetches the data first, then calls wake()
            return
        for T in pol["decision_seconds"]:
            ctx.schedule(tok.created_ts + T, lambda tok=tok, T=T: self.guard(self._wake, tok, T))

    def wake(self, tok, T: int) -> None:
        self.guard(self._wake, tok, T)

    def _wake(self, tok, T: int) -> None:
        ctx = self.ctx
        pol = ctx.policy.get("entry.launch")
        if not pol["enabled"] or not tok.n or tok.mint not in ctx.market.tokens:
            return
        lag = ctx.now() - (tok.created_ts + T)
        if lag > TOLERANCE_S:
            ctx.funnel["missed_window"] += 1       # the loop woke too late: the models were trained at exactly T
            return
        self._evaluate(tok, T, pol)

    def _evaluate(self, tok, T: int, pol: dict) -> None:
        ctx = self.ctx
        feats = launch_features(tok.bars(), T)
        if feats is None:
            ctx.funnel["no_bars"] += 1
            return
        ctx.funnel["checked"] += 1
        b = tok.bars()
        m = (np.asarray(b["off"], float) + 60) <= T
        tc_all = np.asarray(b["trade_count"], float)[m]
        # live candles carry no trade counts: the batched pool snapshot's count (buys+sells so far) stands in for them
        n_trades = float(np.nansum(tc_all)) if np.isfinite(tc_all).any() else float(tok.meta.get("trades_by_T") or 0.0)
        if n_trades < pol["min_trades"]:
            ctx.funnel["rejected_inactive"] += 1
            return
        if tok.grad_ts is not None and tok.grad_ts - tok.created_ts <= T:
            ctx.funnel["rejected_already_graduated"] += 1
            return
        i = int(np.flatnonzero(m)[np.argmax(np.asarray(b["off"], float)[m])])
        tape = {}
        if "largest_buy_sol" in b and len(b["largest_buy_sol"]):
            lb = np.asarray(b["largest_buy_sol"], float)[m]
            tape["largest_buy_share"] = float(np.nanmax(lb) / max(feats["vol_total"], 1e-9)) if np.isfinite(lb).any() else None
        if "unique_wallets" in b and "trade_count" in b:
            w = np.asarray(b["unique_wallets"], float)[m]
            tc = np.asarray(b["trade_count"], float)[m]
            tape["wallets_per_trade"] = float(np.nansum(w) / max(np.nansum(tc), 1)) if np.isfinite(tc).any() else None
        case = f"{tok.mint}:{T}"      # the full mint: a truncated id could collide and merge two decisions
        snap = {"price": float(np.asarray(b["price_close"], float)[i]), "mcap_sol": float(np.asarray(b["mcap"], float)[i]),
                "curve": float(np.asarray(b["curve"], float)[i]), "v_sol": float(np.asarray(b["v_sol"], float)[i]),
                "vol_total": feats["vol_total"], "t": ctx.now()}
        rec = {"case": case, "mint": tok.mint, "symbol": tok.symbol, "name": tok.name, "T": T, "created_ts": tok.created_ts,
               "decided_t": ctx.now(), "features": feats, "snapshot": snap, "meta": dict(tok.meta), "traded": False}
        ctx.records[case] = rec
        ctx.funnel["candidates"] += 1
        self.say("candidate", {"case": case, "mint": tok.mint, "symbol": tok.symbol, "name": tok.name, "phase": "curve", "T": T,
                               "age_s": ctx.now() - tok.created_ts, "features": feats, "snapshot": snap, "meta": dict(tok.meta),
                               "tape": tape})
