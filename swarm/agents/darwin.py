from __future__ import annotations

import math

from swarm.affect import Affect, Ledger, clamp
from swarm.agents.base import Agent

ALL = ["F.R.I.D.A.Y", "H.O.M.E.R", "O.R.A.C.L.E", "S.E.N.T.I.N.E.L", "S.P.E.C.T.E.R", "S.A.G.E", "V.E.R.O.N.I.C.A", "K.A.R.E.N", "A.P.O.L.L.O",
       "M.E.R.C.U.R.Y", "W.A.R.D.E.N", "E.V.O.L.V.E", "A.T.L.A.S", "J.A.R.V.I.S", "D.A.R.W.I.N"]
SCALE = 0.20                       # a +/-20% net return is a full-strength reward or punishment


class Darwin(Agent):
    name = "D.A.R.W.I.N"
    role = ("Selection pressure: scores every agent's calls against what not trading would have earned, keeps each agent's trust and mood, "
            "benches advisors that keep hurting the desk, tracks the desk's own mood, and ends a life when the bankroll is gone")
    kind = "rules"
    subscribes = ("learn.outcome", "exec.fill")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.affect = Affect(ctx.policy.get("affect"), ctx.broker.start_usd)
        self.ledger = Ledger(ctx.policy.get("ledger"), ALL)
        self.life = 1
        self.lives: list[dict] = [{"life": 1, "born_t": None, "start_usd": ctx.broker.start_usd, "peak_usd": ctx.broker.start_usd, "trades": 0,
                                   "died_t": None, "end_usd": None, "cause": None, "pnl_usd": 0.0}]
        self._seen_closed = 0
        self.base_rate = [0.02, 50.0]        # running graduation rate (rate, weight) for the oracle's skill score
        self.n_case_rewards = 0
        self.last_trigger = "start"

    # ---- helpers ------------------------------------------------------------------------------------
    def _cfg_on(self) -> bool:
        return bool(self.ctx.policy.get("ledger.enabled"))

    def ruin_equity(self) -> float:
        lim = self.ctx.policy.get("limits")
        return lim["min_notional_usd"] / max(lim["per_trade_notional_frac"], 1e-9)

    # ---- messages ---------------------------------------------------------------------------------
    def handle(self, m) -> None:
        if m.kind == "outcome":
            self._on_outcome(m.payload)
        elif m.kind == "fill" and m.payload["side"] == "sell":
            self._on_sell()

    # ---- per-candidate rewards, once the counterfactual is known -------------------------------------
    def _on_outcome(self, p: dict) -> None:
        if not self._cfg_on():
            return
        r = p.get("shadow_ret")
        y = 1.0 if p.get("y") else 0.0
        rate, w = self.base_rate
        self.base_rate = [(rate * w + y) / (w + 1.0), min(w + 1.0, 3000.0)]
        rec = self.ctx.records.get(p["case"])
        if rec is None:
            return
        t = self.ctx.now()
        led = self.ledger
        # O.R.A.C.L.E: Brier skill of its graduation probability against the running base rate (needs only the label)
        sc = rec.get("scores")
        if sc and sc.get("p_grad") is not None:
            b0 = (y - self.base_rate[0]) ** 2
            b = (y - float(sc["p_grad"])) ** 2
            self._reward("O.R.A.C.L.E", clamp((b0 - b) / max(b0, 1e-4) * 0.5, -1.0, 1.0), "graduation score vs base rate", t)
        if r is None or not math.isfinite(float(r)):
            return
        v = clamp(float(r) / SCALE, -1.0, 1.0)             # what trading this candidate would have returned, scaled
        self.n_case_rewards += 1
        sf, an, na, ch, vl = (rec.get(k) or {} for k in ("safety", "anomaly", "narrative", "challenge", "valuation"))
        pol = self.ctx.policy.policy
        if sf.get("hard_flags"):
            self._reward("S.E.N.T.I.N.E.L", -v, "hard safety flag (reward = loss avoided)", t)
        if an and an.get("score", 0) > pol["entry"]["launch"]["max_anomaly"]:
            self._reward("S.P.E.C.T.E.R", -v, "tape anomaly veto", t)
        if ch and ch.get("stance") in ("veto", "downgrade"):
            self._reward("K.A.R.E.N", -v * (1.0 - float(ch.get("size_mult", 0.0))), f"red team {ch['stance']}", t)
        if vl and vl.get("action") in ("enter", "probe"):
            self._reward("S.A.G.E", v, f"{vl['action']} advice vs outcome", t)
        elif vl and vl.get("action") == "skip" and float(vl.get("mu", 0.0)) > 0.0:
            self._reward("S.A.G.E", -v * 0.5, "skipped a candidate it rated positive", t)
        if rec.get("proposal") is not None:
            pr = rec["proposal"]
            if pr.get("approve"):
                self._reward("V.E.R.O.N.I.C.A", v * 0.5, "approved a proposal", t)
            else:
                self._reward("V.E.R.O.N.I.C.A", -v * 0.25, "declined a proposal", t)

    def _reward(self, name: str, r: float, why: str, t: float) -> None:
        ev = self.ledger.reward(name, r, why, t)
        if ev:
            self.say("reward", {"event": f"{name} {ev.upper()}", "rewards": {name: float(r)}, "why": self.ledger.events[-1]["why"]})
            self.last_trigger = f"{name} {ev}"

    # ---- a paper trade closed: team reward, mood, lives ------------------------------------------------
    def _on_sell(self) -> None:
        ctx = self.ctx
        cl = ctx.broker.closed
        t = ctx.now()
        new = cl[self._seen_closed:]
        if not new:
            return
        self._seen_closed = len(cl)
        sage = ctx.agents.get("S.A.G.E")
        for c in new:
            if (c.get("meta") or {}).get("lane") == "trench":     # the trench desk learns from these itself
                self.lives[-1]["trades"] += 1
                self.lives[-1]["pnl_usd"] += float(c["pnl_usd"])
                continue
            ret = float(c["ret_net"])
            rec = ctx.records.get(c["case"], {})
            vl = rec.get("valuation") or {}
            origin = "probe" if vl.get("action") == "probe" else "exploit"
            if sage is not None:
                sage.record_trade(origin, ret)
            self.lives[-1]["trades"] += 1
            self.lives[-1]["pnl_usd"] += float(c["pnl_usd"])
            if self._cfg_on():
                pred = vl.get("mu") if vl.get("action") in ("enter", "probe") else None
                eq = ctx.equity()
                self.affect.on_close(t, ret, pred, eq)
                self.lives[-1]["peak_usd"] = max(self.lives[-1]["peak_usd"], eq)
                team = clamp(ret / SCALE, -1.0, 1.0)
                rewards = {}
                for a in ("F.R.I.D.A.Y", "H.O.M.E.R", "A.P.O.L.L.O", "M.E.R.C.U.R.Y", "W.A.R.D.E.N", "E.V.O.L.V.E", "A.T.L.A.S", "J.A.R.V.I.S", "D.A.R.W.I.N"):
                    self.ledger.reward(a, team, f"team result of {c['symbol']}", t)
                    rewards[a] = team
                if origin == "exploit":                               # an exploit entry is S.A.G.E's own claim; a probe is allowed to lose
                    ev = self.ledger.reward("S.A.G.E", team, f"exploit trade {c['symbol']} closed {ret:+.1%}", t)
                    rewards["S.A.G.E"] = team
                    if ev:
                        self.say("reward", {"event": f"S.A.G.E {ev.upper()}", "rewards": {"S.A.G.E": team}, "why": self.ledger.events[-1]["why"]})
                self.say("reward", {"event": f"{c['symbol']} closed {ret:+.1%} ({origin})", "rewards": rewards, "case": c["case"]}, corr=c["case"])
                self.say("mood", {"mood": self.affect.snapshot(t), "trigger": f"{c['symbol']} closed {ret:+.1%}"}, corr=c["case"])
        self._maybe_die()

    def on_tick(self, now: float) -> None:
        if self._cfg_on():
            self.affect.on_equity(now, self.ctx.equity())
        self._maybe_die()
        if self.lives[0]["born_t"] is None:
            self.lives[0]["born_t"] = now

    # ---- lives ----------------------------------------------------------------------------------------
    def _maybe_die(self) -> None:
        ctx = self.ctx
        if not ctx.policy.get("lives.enabled") or ctx.broker.positions:
            return
        apollo = ctx.agents.get("A.P.O.L.L.O")
        if apollo is not None and any(o["side"] == "buy" for o in apollo.pending):
            return
        eq = ctx.equity()
        if eq >= self.ruin_equity():
            return
        t = ctx.now()
        cur = self.lives[-1]
        cur.update({"died_t": t, "end_usd": eq, "cause": f"bankroll ${eq:.2f} is below the ${self.ruin_equity():.2f} needed to fund a minimum position"})
        refill = ctx.policy["sleeve_start_usd"] - eq
        ctx.broker.refill(refill)
        self.life += 1
        self.lives.append({"life": self.life, "born_t": t, "start_usd": ctx.policy["sleeve_start_usd"], "peak_usd": ctx.policy["sleeve_start_usd"],
                           "trades": 0, "died_t": None, "end_usd": None, "cause": None, "pnl_usd": 0.0})
        self.affect.reset_for_new_life()
        self.affect.peak = float(ctx.policy["sleeve_start_usd"])
        for s in self.ledger.agents.values():                       # a new life is a clean slate for status, not for what was learned
            s.recent.clear()
        self.say("life", {"event": "died", "life": cur["life"], "text": f"life {cur['life']} ended after {cur['trades']} trades with ${eq:.2f}: {cur['cause']}. "
                          f"Life {self.life} starts with a fresh ${ctx.policy['sleeve_start_usd']:.0f} sleeve and everything learned so far"})
        self.last_trigger = f"life {cur['life']} ended"

    # ---- dashboard ----------------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        t = self.ctx.now()
        return {"affect": self.affect.snapshot(t), "ledger": self.ledger.table(), "events": list(self.ledger.events)[-12:], "life": self.life,
                "lives": [dict(x) for x in self.lives[-8:]], "ruin_equity": round(self.ruin_equity(), 2), "case_rewards": self.n_case_rewards,
                "history": [list(h) for h in list(self.affect.history)[-120:]], "trigger": self.last_trigger,
                "enabled": {"ledger": self._cfg_on(), "affect": bool(self.ctx.policy.get("affect.enabled")), "lives": bool(self.ctx.policy.get("lives.enabled"))}}
