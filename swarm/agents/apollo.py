from __future__ import annotations

from swarm.agents.base import Agent
from swarm.broker import InsufficientCash


class Apollo(Agent):
    name = "A.P.O.L.L.O"
    role = "Paper executor: turns approved decisions and exit signals into simulated fills after the modelled latency. Holds no keys and signs nothing"
    kind = "rules"
    subscribes = ("risk.decision", "exit.signal")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.pending: list[dict] = []        # orders waiting for their fill time

    # ---- messages -> pending orders ------------------------------------------------------------
    def handle(self, m) -> None:
        ctx, p = self.ctx, m.payload
        lat = ctx.policy.get("exit.latency_s")
        if m.kind == "decision":
            if p["action"] != "enter":
                return
            oid = ctx.broker.next_id()
            self.pending.append({"oid": oid, "side": "buy", "case": p["case"], "mint": p["mint"], "usd": p["size_usd"],
                                 "stop": p["stop_pct"], "due": ctx.now() + lat, "decided": ctx.now(), "reason": "entry"})
            self.say("order", {"order_id": oid, "case": p["case"], "mint": p["mint"], "side": "buy", "reason": "entry",
                               "usd": p["size_usd"], "due": ctx.now() + lat}, corr=p["case"], reply_to=m.id)
        elif m.kind == "exit_signal":
            case = p["case"]
            if case not in ctx.broker.positions or any(o["case"] == case and o["side"] == "sell" for o in self.pending):
                return
            oid = ctx.broker.next_id()
            self.pending.append({"oid": oid, "side": "sell", "case": case, "mint": p["mint"], "fraction": p["fraction"],
                                 "due": ctx.now() + (0 if p.get("immediate") else lat), "decided": ctx.now(), "reason": p["reason"]})
            self.say("order", {"order_id": oid, "case": case, "mint": p["mint"], "side": "sell", "reason": p["reason"],
                               "fraction": p["fraction"], "due": ctx.now() + lat}, corr=case, reply_to=m.id)

    # ---- fills ----------------------------------------------------------------------------------
    def settle(self, mint: str | None = None) -> None:
        """Fill every pending order that is due. Called on each closed bar, on settle events and on every tick."""
        now = self.ctx.now()
        due = [o for o in self.pending if o["due"] <= now + 1e-9 and (mint is None or o["mint"] == mint)]
        if not due:
            return
        ids = {o["oid"] for o in due}
        self.pending = [o for o in self.pending if o["oid"] not in ids]
        for o in due:
            self.guard(self._fill, o)

    def next_due(self) -> float | None:
        return min((o["due"] for o in self.pending), default=None)

    def on_bar(self, tok, k: int) -> None:
        self.settle(tok.mint)

    def on_tick(self, now: float) -> None:
        self.settle()

    def _fill(self, o: dict) -> None:
        ctx = self.ctx
        tok = ctx.market.get(o["mint"])
        parity = bool(ctx.flags.get("parity"))
        if tok is None or not tok.n:
            return
        spot = tok.last_close if o.get("reason") == "grad_in_latency" or (parity and o["side"] == "buy") \
            else tok.mark_price(ctx.now(), interp=parity)
        venue = "curve" if (parity or tok.phase == "curve") else "dex"
        v = tok.v_reserve(ctx.now()) if not parity else float(tok.view("v_sol")[-1])
        if o["side"] == "buy":
            if tok.phase == "dex" and not parity:
                self.say("note", {"text": f"{tok.symbol}: buy cancelled, the token migrated during the latency window"}, corr=o["case"])
                return
            try:
                f = ctx.broker.buy(o["case"], o["mint"], tok.symbol, o["usd"], spot, v, ctx.now(), stop_pct=o["stop"], venue=venue,
                                   reason="entry", meta={"creator_id": ctx.records.get(o["case"], {}).get("meta", {}).get("creator_id"),
                                                         "category": ctx.records.get(o["case"], {}).get("narrative", {}).get("category", "other"),
                                                         "T": ctx.records.get(o["case"], {}).get("T"),
                                                         "ai": (ctx.records.get(o["case"], {}).get("ai_review") or {}).get("stance")})
            except (InsufficientCash, ValueError) as e:
                self.say("note", {"text": f"{tok.symbol}: buy refused: {e}"}, corr=o["case"])
                return
            rec = ctx.records.get(o["case"])
            if rec is not None:
                rec["traded"] = True
                rec["entry"] = {"t": f.t, "price": f.price, "spot": f.spot, "usd": o["usd"]}
            ctx.funnel["entries"] += 1
            self.say("fill", self._fill_payload(f), corr=o["case"])
        else:
            if o["case"] not in ctx.broker.positions:
                return
            f = ctx.broker.sell(o["case"], o["fraction"], spot, v, ctx.now(), venue=venue, reason=o["reason"])
            self.say("fill", self._fill_payload(f), corr=o["case"])
            if o["case"] not in ctx.broker.positions:
                ctx.funnel["exits"] += 1
                closed = ctx.broker.closed[-1]
                rec = ctx.records.get(o["case"])
                if rec is not None:
                    rec["closed"] = {k: closed[k] for k in ("closed_t", "pnl_usd", "ret_net", "reason", "hold_s", "cost_usd")}

    @staticmethod
    def _fill_payload(f) -> dict:
        return {"order_id": f.order_id, "case": f.case, "mint": f.mint, "side": f.side, "price": f.price, "qty": f.qty,
                "usd": f.usd, "t": f.t, "fee_usd": f.fee_usd, "tip_usd": f.tip_usd, "impact_bps": f.impact_bps, "venue": f.venue,
                "reason": f.reason, "net_usd": f.net_usd}
