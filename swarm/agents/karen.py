from __future__ import annotations

from swarm.agents.base import Agent


class Karen(Agent):
    name = "K.A.R.E.N"
    role = "Red team: argues against every proposed entry. Can shrink or veto a position, can never enlarge one"
    kind = "hybrid"
    subscribes = ("risk.proposal",)

    def handle(self, m) -> None:
        p = m.payload
        if not p["approve"]:
            return
        case = p["case"]
        if not self.ctx.policy.get("redteam.enabled"):
            return self.say("challenge", {"case": case, "mint": p["mint"], "stance": "accept", "size_mult": 1.0, "reasons": [],
                                          "source": "disabled"}, corr=case, reply_to=m.id)
        rec = self.ctx.records.get(case, {})
        sc, sf, an, na = (rec.get(k, {}) for k in ("scores", "safety", "anomaly", "narrative"))
        pol = self.ctx.policy.policy
        thr = pol["entry"]["launch"]["min_p_grad"][str(rec.get("T", 120))]
        mult, why, veto = 1.0, [], False
        # marginal edge: barely over the gate
        if pol["entry"]["launch"].get("use_pgrad_gate", True) and sc.get("p_grad") is not None and sc["p_grad"] < 1.25 * thr:
            mult *= 0.6
            why.append(f"p_grad {sc['p_grad']:.3f} is within 25% of the gate: little margin")
        # wide reliability interval relative to the score
        if sc.get("p_lo") is not None and sc.get("p_grad") and sc["p_lo"] < 0.5 * sc["p_grad"]:
            mult *= 0.8
            why.append(f"validation hit-rate for this score bin is only {sc['p_lo']:.0%} at the low end of its interval")
        if sf.get("soft_flags"):
            mult *= 0.7 if len(sf["soft_flags"]) == 1 else 0.5
            why.append(f"{len(sf['soft_flags'])} soft safety flag(s): {sf['soft_flags'][0]}")
        if an.get("score", 0) > 0.5:
            mult *= 0.6
            why.append(f"tape anomaly {an['score']:.2f}")
        if na.get("copycat_sim", 0) > 0.7:
            mult *= 0.6
            why.append(f"name is {na['copycat_sim']:.0%} similar to a recent launch")
        if na.get("category_vs_base", 1.0) < 0.6:
            mult *= 0.8
            why.append(f"category '{na.get('category')}' graduates at {na.get('category_vs_base', 1):.1f}x the base rate")
        if self.ctx.flags.get("regime_shift"):
            veto = True
            why.append("distribution shift flagged by the learner: model inputs no longer look like the training window")
        # concentration: many correlated open positions
        n_open = len(self.ctx.broker.positions)
        if n_open >= 5:
            mult *= 0.7
            why.append(f"{n_open} positions already open")
        src = "rules"
        llm = getattr(self.ctx, "llm", None)
        if llm is not None and getattr(llm, "enabled", False):
            r = self.guard(llm.review, self._dossier(rec, "veto" if veto else mult, why))
            if r:
                src = "rules+llm"
                rec["ai_review"] = r
                llm.recent.appendleft({"t": self.ctx.now(), "symbol": rec.get("symbol"), "case": case, "stance": r["stance"],
                                       "summary": r["summary"], "reasons": r["reasons"], "advice_only": False})
                veto = veto or r["stance"] == "veto"       # the LLM may only make the desk more cautious than the rules
                mult = min(mult, r["size_mult"])
                why.append(f"AI says {r['stance']}: {r['summary']}")
                why += [f"AI: {x}" for x in r["reasons"][:2]]
        stance = "veto" if veto else ("downgrade" if mult < 0.999 else "accept")
        self.say("challenge", {"case": case, "mint": p["mint"], "stance": stance, "size_mult": 0.0 if veto else float(max(mult, 0.0)),
                               "reasons": why, "source": src}, corr=case, reply_to=m.id)

    def _dossier(self, rec: dict, rules_mult, rules_why: list) -> dict:
        """Everything the other agents found about this launch, plus how the desk has been doing: what the LLM review reads."""
        ctx = self.ctx
        tok = ctx.market.get(rec.get("mint", ""))
        path = []
        if tok is not None and tok.n:
            b = tok.bars()
            first = float(b["price_open"][0]) or 1.0
            path = [{"minute": int(b["off"][i] // 60), "price_vs_launch": float(b["price_close"][i]) / first - 1.0,
                     "volume_sol": float(b["buy_volume_sol"][i] + b["sell_volume_sol"][i]), "curve_pct": float(b["curve"][i])}
                    for i in range(max(0, tok.n - 8), tok.n)]
        sc = rec.get("scores") or {}
        closed = ctx.broker.closed
        return {
            "name": rec.get("name"), "symbol": rec.get("symbol"), "seconds_since_launch": rec.get("T"), "price_path": path,
            "model": {**{k: sc.get(k) for k in ("p_grad", "p_lo", "p_rug", "p_dump60", "ev_pred", "degraded")},
                      "main_drivers": [{"feature": e["feature"], "contribution": e["contrib"]} for e in (sc.get("explain") or [])[:4]]},
            "safety": {k: (rec.get("safety") or {}).get(k) for k in ("hard_flags", "soft_flags")},
            "pattern": {k: (rec.get("anomaly") or {}).get(k) for k in ("score", "flags")},
            "name_analysis": {k: (rec.get("narrative") or {}).get(k) for k in ("category", "copycat_sim", "heat", "category_vs_base")},
            "learner": {k: (rec.get("valuation") or {}).get(k) for k in ("action", "mu", "sigma", "lcb")},
            "desk": {"open_positions": len(ctx.broker.positions), "closed_trades": len(closed),
                     "last_results": [{"return": float(c["ret_net"]), "exit": c["reason"]} for c in closed[-8:]]},
            "rule_red_team": {"size_mult": rules_mult, "reasons": rules_why},
        }
