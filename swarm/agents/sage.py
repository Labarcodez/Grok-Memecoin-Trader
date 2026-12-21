from __future__ import annotations

import json
import math
import os
import random
from collections import Counter, deque
from pathlib import Path

import numpy as np

import swarm
from mememl.data.launch import LIVE_FEATURES
from swarm.agents.base import Agent
from swarm.learn.bayes import BayesLin

FEATS = list(LIVE_FEATURES)
D = 1 + len(FEATS) + 2                       # intercept, the 17 live features, logit(p_grad), ev_pred
EV_IDX, PG_IDX = D - 1, D - 2
N_BINS = 12


def _fin(v) -> bool:
    try:
        return v is not None and math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


class Sage(Agent):
    name = "S.A.G.E"
    role = ("Online value learner: predicts each candidate's net return after costs with an honest uncertainty, learns from every candidate "
            "whose outcome becomes known (traded or not), and decides enter / probe / skip")
    kind = "ml"
    subscribes = ("model.scores", "learn.outcome")

    def __init__(self, ctx, prior: str | Path | None = None):
        super().__init__(ctx)
        cfg = ctx.policy.get("learner")
        ref = swarm.ML / "models" / "ref_stats.json"
        self.ref = json.loads(ref.read_text()).get("features", {}) if ref.exists() else {}
        m0 = np.zeros(D)
        m0[0] = cfg["prior_mean"]
        m0[EV_IDX] = 0.10                    # before any data, trust the shipped expected-value model one-for-one
        self.models = {T: BayesLin(D, m0, cfg["prior_precision"], cfg["noise_sd"], cfg["forget"]) for T in (120, 300)}
        self.cache: dict[str, dict] = {}
        self.mu_win = {120: deque(maxlen=800), 300: deque(maxlen=800)}
        self.rng = random.Random(int(ctx.seed) + 17)
        self.counts: Counter = Counter()                 # decisions by action
        self.calib = {T: [[0, 0.0, 0.0, 0.0] for _ in range(N_BINS)] for T in (120, 300)}   # per bin: n, sum predicted, sum realised, sum realised^2
        self.base = {120: [0.0, 0.0], 300: [0.0, 0.0]}   # running mean of realised (sum, n), the naive predictor to beat
        self.skill = deque(maxlen=800)                   # (naive error^2 - model error^2) per label
        self.trades = {"exploit": [], "probe": []}       # realised returns of the desk's own paper trades by origin
        self.prior_info: dict | None = None
        pth = prior or os.environ.get("SWARM_SAGE_PRIOR")
        if pth and Path(pth).exists():
            self.load_prior(pth)

    # ---- persistence of the learned posterior ---------------------------------------------------
    def to_json(self) -> dict:
        return {"v": 2, "models": {str(T): m.to_json() for T, m in self.models.items()}, "base": {str(T): b for T, b in self.base.items()},
                "calib": {str(T): c for T, c in self.calib.items()}}

    def load_prior(self, path: str | Path) -> None:
        d = json.loads(Path(path).read_text())
        for T, m in self.models.items():
            if str(T) in d["models"]:
                m.load_json(d["models"][str(T)])
        for T in (120, 300):
            self.base[T] = list(d.get("base", {}).get(str(T), self.base[T]))
            rows = d.get("calib", {}).get(str(T))
            if rows and all(len(r) == 4 for r in rows):          # a v1 prior has no sum of squares: keep its posterior, rebuild the evidence
                self.calib[T] = rows
        self.prior_info = {"path": str(path), "n": {str(T): m.n for T, m in self.models.items()}}

    # ---- features -------------------------------------------------------------------------------
    def _x(self, T: int, feats: dict, sc: dict) -> np.ndarray:
        ref = self.ref.get(str(T), {})
        x = np.zeros(D)
        x[0] = 1.0
        for i, f in enumerate(FEATS):
            v, q = feats.get(f), ref.get(f)
            if not _fin(v) or q is None:
                continue
            p1, p5, p50, p95, p99 = q
            z = (min(max(float(v), p1), p99) - p50) / max((p95 - p5) / 3.29, 1e-9)
            x[1 + i] = max(-3.0, min(3.0, z))
        pg = min(max(float(sc.get("p_grad") or 1e-4), 1e-4), 0.999)
        x[PG_IDX] = (math.log(pg / (1 - pg)) + 4.0) / 1.5
        ev = float(sc["ev_pred"]) if _fin(sc.get("ev_pred")) else -0.07
        x[EV_IDX] = max(-4.0, min(4.0, (ev + 0.07) / 0.10))
        return x

    # ---- evidence: what did predictions this optimistic actually earn? -----------------------------------
    @staticmethod
    def _bin(mu: float) -> int:
        return int(min(max((mu + 0.30) / 0.05, 0), N_BINS - 1))

    def evidence(self, T: int, mu: float) -> tuple[int, float, float]:
        """(n, realised mean, standard error) over every labelled candidate whose prediction was at least as optimistic as ``mu``.
        Only outcomes that already happened are in here, so using it never peeks. This is the guard against the winner's curse:
        the model's own top picks are exactly the ones whose predictions are most inflated."""
        rows = self.calib[T][self._bin(mu):]
        n = sum(r[0] for r in rows)
        if n < 2:
            return n, 0.0, 1.0
        sr, srr = sum(r[2] for r in rows), sum(r[3] for r in rows)
        mean = sr / n
        var = max(srr / n - mean * mean, 1e-9)
        return n, mean, math.sqrt(var / n)

    # ---- messages -------------------------------------------------------------------------------
    def handle(self, m) -> None:
        if m.kind == "scores":
            self._value(m.payload)
        elif m.kind == "outcome":
            self._learn(m.payload)

    def _value(self, sc: dict) -> None:
        ctx, case = self.ctx, sc["case"]
        cfg = ctx.policy.get("learner")
        rec = ctx.records.get(case, {})
        T = int(sc.get("T") or rec.get("T") or 120)
        u = self.rng.random()                                 # always drawn: the replay is deterministic whatever the branch
        if not cfg["enabled"] or T not in self.models:
            return self._say(case, sc, "defer", float(sc.get("ev_pred") or 0.0), 0.0, 0.0, 1.0, ["learner off: the fixed gate decides"], 0.0, False)
        mdl = self.models[T]
        x = self._x(T, rec.get("features", {}), sc)
        mu, sd = mdl.predict(x)
        mind = ctx.agents.get("D.A.R.W.I.N")
        aff = mind.affect if mind is not None else None
        led = mind.ledger if mind is not None else None
        kappa = cfg["kappa"] * (aff.kappa_mult() if aff else 1.0)
        lcb = mu - kappa * sd
        win = self.mu_win[T]
        rank = (sum(1 for v in win if v <= mu) / len(win)) if len(win) >= 50 else None
        win.append(mu)
        benched = bool(led and led.is_benched(self.name))
        eps = (aff.probe_eps(cfg["probe_eps_min"], cfg["probe_eps_max"]) if aff else 0.5 * (cfg["probe_eps_min"] + cfg["probe_eps_max"]))
        if benched:
            eps = cfg["probe_eps_min"]
        action, size_mult, why = "skip", 0.0, []
        n_ev, m_ev, se_ev = self.evidence(T, mu)
        kev = cfg["kappa_evidence"] * (aff.kappa_mult() if aff else 1.0)
        proven = n_ev >= cfg["min_evidence"] and m_ev - kev * se_ev > 0
        if mdl.n >= cfg["min_labels"] and lcb > 0 and proven and not benched:
            action, size_mult = "enter", 1.0
            why.append(f"expects {mu:+.1%} net after costs (lower bound {lcb:+.1%}); and the {n_ev} most similar past calls really earned "
                       f"{m_ev:+.1%} +/- {se_ev:.1%}")
        elif rank is not None and rank >= 1.0 - cfg["probe_top_frac"] and u < eps:
            action, size_mult = "probe", cfg["probe_size_frac"]
            why.append(f"exploration: top {cfg['probe_top_frac']:.0%} of recent candidates by expected return, drew the {eps:.1%} chance; "
                       f"small probe at {cfg['probe_size_frac']:.0%} size")
        else:
            if lcb > 0 and mdl.n >= cfg["min_labels"] and not proven:
                tail = (f"the model likes it, but only {n_ev} similar past calls are on record" if n_ev < cfg["min_evidence"]
                        else f"the model likes it, but its {n_ev} most similar past calls earned {m_ev:+.1%} +/- {se_ev:.1%}, not proven above costs")
            elif lcb > 0 and mdl.n < cfg["min_labels"]:
                tail = "not enough labels yet"
            elif benched and lcb > 0:
                tail = "benched on probation"
            else:
                tail = "no edge after costs"
            why.append(f"expects {mu:+.1%} net (lower bound {lcb:+.1%}): {tail}")
        if aff:
            aff.on_valuation(sd)
        self.cache[case] = {"x": x, "T": T, "mu": mu, "sd": sd, "t": ctx.now(), "action": action}
        self.counts[action] += 1
        self._say(case, sc, action, mu, sd, lcb, size_mult, why, rank, benched)

    def _say(self, case, sc, action, mu, sd, lcb, size_mult, why, rank, benched) -> None:
        self.say("valuation", {"case": case, "mint": sc["mint"], "action": action, "mu": float(mu), "sigma": float(sd), "lcb": float(lcb),
                               "size_mult": float(size_mult), "reasons": why, "rank": rank, "benched": benched,
                               "n_labels": int(self.models[int(sc.get("T") or 120)].n) if int(sc.get("T") or 120) in self.models else 0},
                 corr=case)

    def _learn(self, p: dict) -> None:
        c = self.cache.pop(p["case"], None)
        r = p.get("shadow_ret")
        if c is None or r is None or not _fin(r):
            return
        lo, hi = self.ctx.policy.get("learner.ret_clip")
        y = min(max(float(r), lo), hi)
        T = c["T"]
        bs, bn = self.base[T]
        naive = bs / bn if bn > 0 else self.ctx.policy.get("learner.prior_mean")
        err = self.models[T].update(c["x"], y)
        self.skill.append((y - naive) ** 2 - err ** 2)
        self.base[T] = [bs + y, bn + 1]
        row = self.calib[T][self._bin(c["mu"])]
        row[0] += 1
        row[1] += c["mu"]
        row[2] += y
        row[3] += y * y

    def on_tick(self, now: float) -> None:
        if len(self.cache) > 4000:                            # candidates whose label never arrives (e.g. unpriced tokens)
            for k in [k for k, v in self.cache.items() if now - v["t"] > 3 * 3600][:2000]:
                self.cache.pop(k, None)

    # ---- bookkeeping the desk calls when one of its own paper trades closes -----------------------
    def record_trade(self, origin: str, ret: float) -> None:
        self.trades.setdefault(origin, []).append(float(ret))

    # ---- dashboard ----------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        out = {"n_labels": {str(T): m.n for T, m in self.models.items()}, "noise_sd": {str(T): round(math.sqrt(m.s2), 3) for T, m in self.models.items()},
               "decisions": dict(self.counts), "prior": self.prior_info, "features": ["intercept"] + FEATS + ["logit p_grad", "ev_pred"]}
        T = max(self.models, key=lambda t: self.models[t].n)
        w = self.models[T].weights()
        order = np.argsort(-np.abs(w))[:6]
        out["weights"] = [{"feature": out["features"][i], "w": round(float(w[i]), 4)} for i in order]
        out["weights_T"] = T
        cal = []
        for TT in (120, 300):
            for i, (n, sp, sr, _) in enumerate(self.calib[TT]):
                if n >= 20:
                    cal.append({"T": TT, "bin": f"{-0.30 + 0.05 * i:+.2f}", "n": n, "pred": round(sp / n, 4), "real": round(sr / n, 4)})
        out["calibration"] = cal
        sk = list(self.skill)
        out["skill_vs_naive"] = round(float(np.mean(sk)), 5) if len(sk) >= 50 else None
        out["trades"] = {k: {"n": len(v), "mean": round(float(np.mean(v)), 4) if v else None} for k, v in self.trades.items()}
        return out
