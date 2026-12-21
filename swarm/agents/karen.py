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
            r = self.guard(llm.critique, {"p_grad": sc.get("p_grad"), "explain": sc.get("explain"), "soft_flags": sf.get("soft_flags"),
                                          "category": na.get("category"), "copycat_sim": na.get("copycat_sim"),
                                          "name": rec.get("name"), "symbol": rec.get("symbol")})
            if r:  # the LLM may only make the desk more cautious than the rules
                src = "rules+llm"
                if r.get("stance") == "veto":
                    veto = True
                mult = min(mult, float(r.get("size_mult", 1.0)))
                why += [f"LLM: {x}" for x in (r.get("reasons") or [])[:2]]
        stance = "veto" if veto else ("downgrade" if mult < 0.999 else "accept")
        self.say("challenge", {"case": case, "mint": p["mint"], "stance": stance, "size_mult": 0.0 if veto else float(max(mult, 0.0)),
                               "reasons": why, "source": src}, corr=case, reply_to=m.id)
