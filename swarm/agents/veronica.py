from __future__ import annotations

import copy

from swarm import risk
from swarm.agents.base import Agent

NEEDED = ("scores", "safety", "anomaly", "narrative", "valuation")


class Veronica(Agent):
    name = "V.E.R.O.N.I.C.A"
    role = "Risk and policy desk: gathers every opinion on a candidate, applies the written policy, sizes the position, owns policy changes"
    kind = "rules"
    subscribes = ("model.scores", "safety.report", "micro.anomaly", "narrative.report", "redteam.challenge", "atlas.validation",
                  "warden.edge", "learn.proposal", "model.value")

    def __init__(self, ctx, needed: tuple = NEEDED):
        super().__init__(ctx)
        self.needed = needed
        self.parts: dict[str, dict] = {}
        self.proposals: dict[str, dict] = {}      # case -> approved proposal waiting for the red team
        self.pending_params: dict[str, dict] = {}  # pid -> param_proposal payload (so an accepted validation can be applied)
        self.day = None
        self.day_start_equity = ctx.broker.start_usd
        self.peak_equity = ctx.broker.start_usd
        ctx.finalizers.append(self.sweep)

    # ---- bookkeeping --------------------------------------------------------------------------
    def _roll_day(self) -> None:
        d = int(self.ctx.now() // 86400)
        eq = self.ctx.equity()
        if d != self.day:
            self.day, self.day_start_equity = d, eq
            if self.ctx.flags.get("halted") and str(self.ctx.flags.get("halt_reason", "")).startswith("daily loss"):
                self.ctx.flags["halted"], self.ctx.flags["halt_reason"] = False, ""    # a daily-loss halt lasts until the next UTC day
        self.peak_equity = max(self.peak_equity, eq)

    def handle(self, m) -> None:
        if m.kind == "challenge":
            return self._decide(m.payload)
        if m.kind == "validation":
            return self._on_validation(m.payload)
        if m.kind == "edge":
            return self._on_edge(m.payload)
        if m.kind == "param_proposal":
            return self.note_param_proposal(m.payload)
        case = m.payload["case"]
        self.parts.setdefault(case, {"t": self.ctx.now()})[m.kind] = m.payload
        if all(k in self.parts[case] for k in self.needed):
            self._propose(case)

    def sweep(self) -> None:
        """Cases that never completed (an agent faulted) are decided with what arrived: missing scores means reject."""
        now = self.ctx.now()
        for case in [c for c, v in self.parts.items() if now - v["t"] > 30]:
            self._propose(case, partial=True)

    def _pending_buys(self) -> list[dict]:
        ctx = self.ctx
        ap = ctx.agents.get("A.P.O.L.L.O")
        out = []
        for o in (ap.pending if ap else []):
            if o["side"] != "buy":
                continue
            r = ctx.records.get(o["case"], {})
            out.append({"value_usd": float(o["usd"]), "creator": r.get("meta", {}).get("creator_id"),
                        "category": (r.get("narrative") or {}).get("category")})
        return out

    # ---- proposal -----------------------------------------------------------------------------
    def _propose(self, case: str, partial: bool = False) -> None:
        parts = self.parts.pop(case, None)
        if parts is None:
            return
        self._roll_day()
        ctx = self.ctx
        rec = ctx.records.get(case, {})
        mint = rec.get("mint", "")
        for k in NEEDED:
            if k in parts:
                rec[k] = {kk: vv for kk, vv in parts[k].items() if kk not in ("case", "mint")}
        pol = ctx.policy.policy
        ent = pol["entry"]["launch"]
        sc, sf, an, na = (parts.get(k) for k in NEEDED[:4])
        reasons, hard = [], []
        T = rec.get("T", 120)
        gates: dict[str, bool | None] = {"safety": None, "model": None, "tape": None, "risk": None}
        # ---- safety (S.E.N.T.I.N.E.L) ----
        if sf is None:
            hard.append("safety report missing")
            gates["safety"] = False
        else:
            led = (ctx.agents.get("D.A.R.W.I.N").ledger if ctx.agents.get("D.A.R.W.I.N") else None)
            if sf["hard_flags"] and led is not None and led.is_benched("S.E.N.T.I.N.E.L"):
                reasons.append("S.E.N.T.I.N.E.L is benched on probation: its flag '" + sf["hard_flags"][0] + "' is advisory only")
                gates["safety"] = True
            else:
                gates["safety"] = not sf["hard_flags"]
                if sf["hard_flags"]:
                    hard.append("safety veto: " + sf["hard_flags"][0])
        # ---- model (O.R.A.C.L.E, and S.A.G.E when the learner decides) ----
        vl = parts.get("valuation") or {}
        learner_on = bool(pol["learner"]["enabled"]) and vl.get("action") != "defer" and bool(vl)
        valmult = 1.0
        if sc is None:
            hard.append("model scores missing")
            gates["model"] = False
        else:
            ok = True
            if ent.get("use_pgrad_gate", True):
                thr = ent["min_p_grad"][str(T)]
                ok = sc["p_grad"] >= thr
                if not ok:
                    hard.append(f"p_grad {sc['p_grad']:.3f} below the pre-registered gate {thr:.3f}")
                else:
                    reasons.append(f"p_grad {sc['p_grad']:.3f} >= gate {thr:.3f} (top {100 * (1 - (sc.get('rank_pct') or 0)):.1f}% of validation scores)")
            if pol["learner"]["enabled"] and not vl:
                ok = False
                hard.append("S.A.G.E valuation missing")
            if learner_on:
                if vl["action"] in ("enter", "probe"):
                    valmult = float(vl["size_mult"])
                    reasons.append(f"S.A.G.E: {vl['reasons'][0]}")
                else:
                    ok = False
                    hard.append("S.A.G.E: " + (vl["reasons"][0] if vl.get("reasons") else "no edge after costs"))
            if sc["degraded"] and ent.get("reject_degraded", True):
                ok = False
                hard.append(f"model inputs degraded ({sc['ood_n']} features outside the training range)" if sc["ood_n"] else "model inputs missing")
            gates["model"] = ok
        # ---- tape + narrative (S.P.E.C.T.E.R, H.O.M.E.R) ----
        tape_ok = True
        led = (ctx.agents.get("D.A.R.W.I.N").ledger if ctx.agents.get("D.A.R.W.I.N") else None)
        if an and an["score"] > ent["max_anomaly"]:
            if led is not None and led.is_benched("S.P.E.C.T.E.R"):
                reasons.append(f"S.P.E.C.T.E.R is benched on probation: tape anomaly {an['score']:.2f} is advisory only")
            else:
                tape_ok = False
                hard.append(f"tape anomaly {an['score']:.2f} above {ent['max_anomaly']}")
        if na and na["copycat_sim"] > ent["max_copycat_sim"]:
            tape_ok = False
            hard.append(f"copycat of a recent launch (similarity {na['copycat_sim']:.2f})")
        gates["tape"] = tape_ok
        # ---- desk state ----
        desk_ok = True
        if not ctx.flags["trading_enabled"]:
            desk_ok = False
            hard.append("trading benched by the edge monitor" if ctx.flags["benched"] else "trading disabled")
        if ctx.flags.get("halted"):
            desk_ok = False
            hard.append(f"halted: {ctx.flags.get('halt_reason', '')}")
        mind = ctx.agents.get("D.A.R.W.I.N")
        aff = mind.affect if mind is not None and pol["affect"]["enabled"] else None
        if aff is not None and aff.cooling(ctx.now()):
            desk_ok = False
            hard.append(f"cooling off after a losing run until {int(aff.cooldown_until - ctx.now())}s from now (frustration {aff.frustration:.1f})")

        size, stop = 0.0, pol["exit"]["hard_stop"]
        if not hard:
            eq = ctx.equity()
            # orders that are decided but still inside their latency window are not positions yet, but they ARE committed: count them,
            # otherwise several candidates that arrive within one minute could each see "0 open" and together break every cap
            pend = self._pending_buys()
            size = risk.size_usd(pol, eq, len(ctx.broker.positions) + len(pend)) * valmult
            if aff is not None:
                size *= aff.size_mult()                      # mood can only shrink a position, never grow it past the cap
                if aff.size_mult() < 0.999:
                    reasons.append(f"mood: fear {aff.fear:.2f}, confidence {aff.confidence:.2f} -> size x{aff.size_mult():.2f}")
            opens = []
            for p in ctx.broker.positions.values():
                t = ctx.market.get(p.mint)
                opens.append({"value_usd": ctx.broker.mark(p, t.mark_price(ctx.now()) if t and t.n else p.entry_spot),
                              "creator": (p.meta or {}).get("creator_id"), "category": (p.meta or {}).get("category")})
            opens += pend
            cat = na["category"] if na else "other"
            creator = rec.get("meta", {}).get("creator_id")
            veto = risk.portfolio_check(pol, equity=eq, cash=ctx.broker.cash - sum(o["value_usd"] for o in pend), open_positions=opens,
                                        size=size, creator=creator, category=cat, day_start_equity=self.day_start_equity,
                                        peak_equity=self.peak_equity)
            hard += veto
            if hard and any("daily loss" in h or "drawdown" in h for h in hard):
                ctx.flags["halted"], ctx.flags["halt_reason"] = True, hard[-1]
            gates["risk"] = not hard
        elif not desk_ok:
            gates["risk"] = False
        # sequential funnel counters for the dashboard stepper: a candidate 'reaches' a stage only if it passed every earlier one
        reached, first_fail = True, None
        for st in ("safety", "model", "tape", "risk"):
            if not reached:
                break
            ctx.funnel[f"st_{st}_in"] += 1
            if gates[st]:
                ctx.funnel[f"st_{st}_pass"] += 1
            else:
                reached, first_fail = False, st
        rec["gates"], rec["first_fail"] = gates, first_fail
        approve = not hard
        rec["proposal"] = {"approve": approve, "size_usd": size, "reasons": reasons if approve else hard}
        if sf:
            reasons += [f"soft flag: {x}" for x in sf["soft_flags"][:2]]
        payload = {"case": case, "mint": mint, "approve": approve, "size_usd": float(size), "stop_pct": float(stop),
                   "reasons": (reasons if approve else hard)[:6]}
        if approve:
            self.proposals[case] = payload
            ctx.funnel["proposed"] += 1
            self.say("proposal", payload, corr=case)
        else:
            ctx.funnel["rejected"] += 1
            self.say("proposal", payload, corr=case)
            self.say("decision", {"case": case, "mint": mint, "action": "skip", "size_usd": 0.0, "stop_pct": float(stop),
                                  "reasons": hard[:4]}, corr=case)

    # ---- decision after the red team ----------------------------------------------------------
    def _decide(self, ch: dict) -> None:
        case = ch["case"]
        prop = self.proposals.pop(case, None)
        if prop is None:
            return
        rec = self.ctx.records.get(case, {})
        rec["challenge"] = {k: v for k, v in ch.items() if k not in ("case", "mint")}
        stance, mult = ch["stance"], float(ch["size_mult"])
        mind = self.ctx.agents.get("D.A.R.W.I.N")
        if stance != "accept" and mind is not None and mind.ledger.is_benched("K.A.R.E.N"):
            ch = dict(ch, reasons=["K.A.R.E.N is benched on probation, advisory only: " + "; ".join(ch["reasons"][:1])])
            stance, mult = "accept", 1.0
        self.ctx.funnel["st_redteam_in"] += 1
        if stance == "veto" or mult <= 0:
            self.ctx.funnel["vetoed"] += 1
            rec["first_fail"] = "redteam"
            return self.say("decision", {"case": case, "mint": prop["mint"], "action": "skip", "size_usd": 0.0,
                                         "stop_pct": prop["stop_pct"], "reasons": ["red team veto: " + "; ".join(ch["reasons"][:2])]},
                            corr=case)
        size = prop["size_usd"] * min(mult, 1.0)           # the red team can only shrink a position, never grow it
        pol = self.ctx.policy.policy
        if size < pol["limits"]["min_notional_usd"] and not pol["limits"].get("fixed_size_usd"):
            return self.say("decision", {"case": case, "mint": prop["mint"], "action": "skip", "size_usd": 0.0,
                                         "stop_pct": prop["stop_pct"], "reasons": [f"after red-team downgrade size ${size:.2f} is below the minimum"]},
                            corr=case)
        if size > self.ctx.broker.cash:
            size = self.ctx.broker.cash
        rec["decision"] = {"action": "enter", "size_usd": size}
        self.ctx.funnel["st_redteam_pass"] += 1
        self.ctx.funnel["approved"] += 1
        self.say("decision", {"case": case, "mint": prop["mint"], "action": "enter", "size_usd": float(size),
                              "stop_pct": prop["stop_pct"], "reasons": prop["reasons"][:3] + ch["reasons"][:2]}, corr=case)

    # ---- policy changes: only here ------------------------------------------------------------
    def note_param_proposal(self, payload: dict) -> None:
        self.pending_params[payload["pid"]] = payload

    def _on_validation(self, v: dict) -> None:
        prop = self.pending_params.pop(v["pid"], None)
        if prop is None or not v["accept"]:
            return
        ver = self.ctx.policy.apply([{"path": prop["path"], "new": prop["new"]}], why=f"{prop['pid']}: {prop['rationale']}")
        if prop["path"].startswith("model.recal."):
            T = prop["path"].split(".")[-1]
            orc = self.ctx.agents.get("O.R.A.C.L.E")
            if orc is not None:
                orc.recal[int(T)] = prop["new"]
        self.say("policy_update", {"version": ver, "changes": [{"path": prop["path"], "old": prop["old"], "new": prop["new"]}]})

    def _on_edge(self, e: dict) -> None:
        self.ctx.flags["trading_enabled"] = bool(e["trading_enabled"])
        self.ctx.flags["benched"] = (not e["trading_enabled"]) and e["status"] == "negative"
