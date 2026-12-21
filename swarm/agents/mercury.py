from __future__ import annotations

from swarm.agents.base import Agent
from swarm.rules import exit_reason


class Mercury(Agent):
    name = "M.E.R.C.U.R.Y"
    role = "Exit manager: watches every open position bar by bar with the same exit rules the counterfactual validator replays"
    kind = "rules"
    subscribes = ("exec.fill",)

    def __init__(self, ctx):
        super().__init__(ctx)
        self.st: dict[str, dict] = {}        # case -> {peak, entry_t, last_end, signalled}

    def handle(self, m) -> None:
        p = m.payload
        if p["side"] == "buy":
            tok = self.ctx.market.get(p["mint"])
            pos = self.ctx.broker.positions.get(p["case"])
            ref = pos.entry_spot if pos else p["price"]
            self.st[p["case"]] = {"peak": ref, "entry_t": p["t"], "entry_spot": ref, "last_end": p["t"], "signalled": False}
            if tok is not None and tok.grad_ts is not None and self.ctx.flags.get("parity"):
                # offline convention: a token that migrated inside the latency window is booked flat at the entry price
                self._signal(p["case"], p["mint"], "grad_in_latency", immediate=True)
            elif tok is not None and self.ctx.mode == "replay" and tok.cols and tok.n and tok.n >= len(tok.cols["off"]):
                # the recorded feed for this token already ended before the order filled (a sparse token whose last bar closed inside the
                # latency window): nothing will ever call on_feed_end for it, so the position is closed the way the offline simulator does
                self._signal(p["case"], p["mint"], "no_more_bars")
        elif p["case"] not in self.ctx.broker.positions:
            self.st.pop(p["case"], None)

    def _signal(self, case: str, mint: str, reason: str, immediate: bool = False) -> None:
        st = self.st.get(case)
        if st is None or st["signalled"]:
            return
        st["signalled"] = True
        self.say("exit_signal", {"case": case, "mint": mint, "reason": reason, "fraction": 1.0, "immediate": immediate}, corr=case)

    def on_bar(self, tok, k: int) -> None:
        ctx = self.ctx
        rule = ctx.policy.get("exit")
        parity = bool(ctx.flags.get("parity"))
        for case, pos in list(ctx.broker.positions.items()):
            if pos.mint != tok.mint:
                continue
            st = self.st.get(case)
            if st is None or st["signalled"]:
                continue
            end_s = float(tok.cols["off"][k]) + 60.0 + tok.created_ts          # absolute end time of this closed bar
            if end_s <= st["entry_t"] + 1e-9:
                continue                                                      # bars that closed before the fill are not part of the hold
            price = float(tok.cols["price_close"][k])
            if (not parity) and tok.grad_ts is not None:
                price = tok.mark_price(ctx.now())
            st["peak"] = max(st["peak"], price)
            pos.peak_price = st["peak"]
            if float(tok.cols["off"][k]) + tok.created_ts - st["last_end"] >= rule["dead_tape_min"] * 60:
                return self._signal(case, tok.mint, "dead_tape")
            why = exit_reason(rule, price=price, peak=st["peak"], entry_price=st["entry_spot"], curve=float(tok.cols["curve"][k]),
                              end_s=end_s, entry_s=st["entry_t"])
            if why:
                self._signal(case, tok.mint, why)
            st["last_end"] = end_s

    def on_feed_end(self, tok) -> None:
        """Replay only: the corpus has no bars after a token's last bar (they stop at migration or after 30 minutes), which the
        offline simulator books as an exit one latency after the last bar. Live feeds never 'end'; dead-tape and time stops apply."""
        for case, pos in list(self.ctx.broker.positions.items()):
            if pos.mint == tok.mint and case in self.st:
                self._signal(case, tok.mint, "no_more_bars")

    def on_tick(self, now: float) -> None:
        """Live: a position whose token has printed no bar for ``dead_tape_min`` minutes is closed."""
        if self.ctx.mode != "live":
            return
        rule = self.ctx.policy.get("exit")
        for case, pos in list(self.ctx.broker.positions.items()):
            st = self.st.get(case)
            tok = self.ctx.market.get(pos.mint)
            if st is None or st["signalled"] or tok is None:
                continue
            if now - max(st["last_end"], tok.last_end_ts) >= rule["dead_tape_min"] * 60:
                self._signal(case, pos.mint, "dead_tape")
