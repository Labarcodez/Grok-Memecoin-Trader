from __future__ import annotations

import numpy as np

from swarm.agents.base import Agent
from swarm.learn import stats as S
from swarm.rules import simulate_path


class Atlas(Agent):
    name = "A.T.L.A.S"
    role = "Validator: tests every proposed change out of sample, on candidates the proposer did not fit, with a multiple-testing penalty"
    kind = "rules"
    subscribes = ("learn.proposal",)

    def __init__(self, ctx):
        super().__init__(ctx)
        self.log: list[dict] = []

    def handle(self, m) -> None:
        p = m.payload
        ev = p.get("evidence", {})
        res = self.guard(self._exit if ev.get("kind") == "exit" else self._recal if ev.get("kind") == "recal" else self._unknown, p)
        if res is None:
            res = {"accept": False, "n": 0, "reasons": ["validator error"]}
        res["pid"] = p["pid"]
        self.log.append({**res, "path": p["path"], "new": p["new"], "t": self.ctx.now()})
        self.say("validation", res, reply_to=m.id)

    @staticmethod
    def _unknown(p):
        return {"accept": False, "n": 0, "reasons": ["unknown proposal type: refused by default"]}

    def _holdout(self, T: int, frac: float = 0.25) -> list[dict]:
        labs = self.ctx.agents["E.V.O.L.V.E"].labels[T]
        return labs[int(len(labs) * (1 - frac)):]

    def _recal(self, p: dict) -> dict:
        T = p["evidence"]["T"]
        hold = [r for r in self._holdout(T) if r["p_raw"] is not None]
        if len(hold) < 300 or sum(r["y"] for r in hold) < 8:
            return {"accept": False, "n": len(hold), "reasons": [f"only {len(hold)} fresh labels ({sum(r['y'] for r in hold)} graduates): not enough to judge"]}
        old = p["old"] or self.ctx.agents["O.R.A.C.L.E"].bundle(f"launch_T{T}_live_grad").meta["calibrator"]
        pr, y = np.array([r["p_raw"] for r in hold]), np.array([r["y"] for r in hold])
        d = S.logloss(S.platt_apply(pr, old["a"], old["b"]), y) - S.logloss(S.platt_apply(pr, p["new"]["a"], p["new"]["b"]), y)
        ci = S.paired_bootstrap_diff(d, np.zeros_like(d))
        ok = ci["lo"] is not None and ci["lo"] > 0
        return {"accept": bool(ok), "n": len(hold), "mean_gain": ci["mean"], "ci_lo": ci["lo"], "ci_hi": ci["hi"],
                "reasons": [f"log-loss gain on {len(hold)} untouched recent labels: {ci['mean']:+.5f}, 95% CI [{ci['lo']:+.5f}, {ci['hi']:+.5f}]"
                            + ("" if ok else " (CI includes zero: rejected)")]}

    def _exit(self, p: dict) -> dict:
        T = p["evidence"]["T"]
        hold = [r for r in self._holdout(T) if r["path"] is not None and r["shadow_ret"] is not None]
        k = p["evidence"]["n_alternatives"]
        if len(hold) < 100:
            return {"accept": False, "n": len(hold), "reasons": [f"only {len(hold)} untouched candidate paths: not enough to judge"]}
        exitp = self.ctx.policy.get("exit")
        key = p["path"].split(".")[1]
        cur = dict(exitp)
        new = dict(exitp)
        new[key] = p["new"]
        lat = int(exitp["latency_s"])
        a = np.array([simulate_path(new, *r["path"], T, s2g=r["s2g"] if r["s2g"] is not None else float("inf"), grad=r["grad"], post=r["post"],
                                    latency_s=lat)[0] for r in hold])
        b = np.array([simulate_path(cur, *r["path"], T, s2g=r["s2g"] if r["s2g"] is not None else float("inf"), grad=r["grad"], post=r["post"],
                                    latency_s=lat)[0] for r in hold])
        alpha = 0.05 / max(k, 1)        # Bonferroni over every alternative the proposer tried
        ci = S.paired_bootstrap_diff(a, b, alpha=alpha)
        ok = ci["lo"] is not None and ci["lo"] > 0
        return {"accept": bool(ok), "n": len(hold), "mean_gain": ci["mean"], "ci_lo": ci["lo"], "ci_hi": ci["hi"],
                "reasons": [f"out-of-sample mean return difference {ci['mean']:+.2%} on {len(hold)} paths, {100 * (1 - alpha):.1f}% CI [{ci['lo']:+.2%}, {ci['hi']:+.2%}] "
                            f"(adjusted for {k} alternatives tried)" + ("" if ok else ": rejected")]}
