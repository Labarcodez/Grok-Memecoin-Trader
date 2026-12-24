from __future__ import annotations

import numpy as np

from swarm.agents.base import Agent
from swarm.learn.stats import cluster_bootstrap_mean, diff_of_means


class Warden(Agent):
    name = "W.A.R.D.E.N"
    role = "Edge monitor: measures whether the desk actually makes money after costs, and stops it when it is proven not to"
    kind = "rules"
    subscribes = ("exec.fill", "learn.outcome")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.trades: list[dict] = []        # realized paper trades (broker)
        self.shadow: list[dict] = []        # simulated returns of gate-passing candidates, traded or not
        self.baseline: list[dict] = []      # simulated returns of a random sample of ALL eligible candidates (what 'no model' earns)
        self._seen_closed = 0
        self._last_eval_n = -1
        self._last_eval_t = -1e18
        self.verdict = "collecting"
        self.summary: dict = {}
        self.equity_curve: list[tuple[float, float]] = []

    def handle(self, m) -> None:
        if m.kind == "fill" and m.payload["side"] == "sell":
            self._pull_closed()
        elif m.kind == "outcome":
            p = m.payload
            row = {"case": p["case"], "mint": p["mint"], "ret": p.get("shadow_ret"), "creator": str(p.get("creator_id")), "t": p.get("t", 0.0)}
            if row["ret"] is not None:
                if p.get("passes_gate"):
                    self.shadow.append(row)
                if p.get("sampled"):
                    self.baseline.append(row)

    def _pull_closed(self) -> None:
        cl = self.ctx.broker.closed
        for c in cl[self._seen_closed:]:
            meta = c.get("meta") or {}
            if meta.get("lane") == "trench":     # the trench desk keeps its own score; this monitor judges the model strategy
                continue
            self.trades.append({"case": c["case"], "ret": c["ret_net"], "pnl": c["pnl_usd"], "cost": c["cost_usd"], "reason": c["reason"],
                                "hold_s": c["hold_s"], "creator": str(meta.get("creator_id")), "t": c["closed_t"]})
        if len(cl) > self._seen_closed:
            self._seen_closed = len(cl)
            # the cluster bootstrap costs O(n); evaluating on every close would make a long run quadratic. Evaluate on every
            # close while the sample is small, then at geometric spacing (about every 5% more trades); on_tick flushes the rest.
            n = len(self.trades)
            if n < 50 or n - self._last_eval_n >= max(5, int(0.05 * n)):
                self.evaluate()

    # ---- the verdict ----------------------------------------------------------------------------
    def evaluate(self) -> dict:
        pol = self.ctx.policy.get("discipline")
        n = len(self.trades)
        r = np.array([t["ret"] for t in self.trades]) if n else np.array([])
        ci = cluster_bootstrap_mean(r, [t["creator"] for t in self.trades]) if n >= 5 else {"mean": float(r.mean()) if n else None, "lo": None, "hi": None, "n": n, "n_clusters": 0}
        sh = np.array([t["ret"] for t in self.shadow]) if self.shadow else np.array([])
        bs = np.array([t["ret"] for t in self.baseline]) if self.baseline else np.array([])
        edge_vs_random = diff_of_means(sh, [t["creator"] for t in self.shadow], bs, [t["creator"] for t in self.baseline]) \
            if len(sh) >= 30 and len(bs) >= 100 else None
        pnl = np.array([t["pnl"] for t in self.trades]) if n else np.array([])
        gains, losses = pnl[pnl > 0].sum() if n else 0.0, -pnl[pnl < 0].sum() if n else 0.0
        reasons: list[str] = []
        if n < pol["bench_min_trades"]:
            status = "collecting"
            reasons.append(f"{n} closed paper trades; the verdict needs at least {pol['bench_min_trades']}")
        elif ci["hi"] is not None and ci["hi"] < pol["bench_ci_upper_below"]:
            status = "negative"
            reasons.append(f"mean net return {ci['mean']:+.1%} with 95% CI [{ci['lo']:+.1%}, {ci['hi']:+.1%}]: even the upper bound is below {pol['bench_ci_upper_below']:+.0%}")
        elif ci["lo"] is not None and ci["lo"] > 0 and n >= pol["ready_min_trades"]:
            status = "positive"
            reasons.append(f"mean net return {ci['mean']:+.1%}, 95% CI [{ci['lo']:+.1%}, {ci['hi']:+.1%}] excludes zero over {n} trades")
        else:
            status = "inconclusive"
            reasons.append(f"mean net return {ci['mean']:+.1%} with 95% CI [{ci['lo']:+.1%}, {ci['hi']:+.1%}] does not exclude zero")
        enabled = not (status == "negative" and pol["bench_when_negative"])
        prev = (self.verdict, self.summary.get("trading_enabled"))
        self.verdict = status
        eq = self.ctx.equity()
        self.summary = {
            "status": status, "n_trades": n, "trading_enabled": enabled, "reasons": reasons,
            "mean_ret": ci["mean"], "ci_lo": ci["lo"], "ci_hi": ci["hi"], "n_clusters": ci.get("n_clusters", 0),
            "hit_rate": float((r > 0).mean()) if n else None, "median_ret": float(np.median(r)) if n else None,
            "profit_factor": float(gains / losses) if losses > 0 else None,
            "realized_pnl_usd": float(pnl.sum()) if n else 0.0, "equity_usd": eq, "start_usd": self.ctx.broker.start_usd,
            "shadow_n": len(sh), "shadow_mean": float(sh.mean()) if len(sh) else None,
            "baseline_n": len(bs), "baseline_mean": float(bs.mean()) if len(bs) else None,
            "edge_vs_random": edge_vs_random,
            "live_ready": status == "positive",
            "live_ready_note": ("NOT READY for real money. Needs >= %d closed trades with the 95%% CI above zero, and paper fills "
                                "ignore MEV, failed transactions and queue position (see broker.py)." % pol["ready_min_trades"]) if status != "positive"
            else "Statistically positive on paper only. Paper fills are optimistic; run small and verify fills before trusting it.",
        }
        self._last_eval_n, self._last_eval_t = n, self.ctx.now()
        self.ctx.flags["trading_enabled"] = enabled and not self.ctx.flags.get("halted", False)
        self.ctx.flags["benched"] = status == "negative" and pol["bench_when_negative"]
        if (status, enabled) != prev or n % 10 == 0:
            self.say("edge", dict(self.summary))
        return self.summary

    def on_tick(self, now: float) -> None:
        self._pull_closed()
        if not self.summary or (len(self.trades) != self._last_eval_n and now - self._last_eval_t >= 300.0):
            self.evaluate()
