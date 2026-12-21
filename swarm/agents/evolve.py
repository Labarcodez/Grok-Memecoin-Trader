from __future__ import annotations

import heapq
import zlib
from collections import deque

import numpy as np

from swarm.agents.base import Agent
from swarm.learn import stats as S
from swarm.rules import simulate_path

SAMPLE_EVERY = 20           # a deterministic 1-in-20 sample of ALL eligible candidates is simulated as the 'no model' baseline
SHADOW_MIN_P = 0.03          # every candidate this likely (calibrated) is simulated too, so exit-rule proposals have enough data
MAX_LABELS = 4000            # rolling window per decision time: bounds memory and keeps every proposal round O(window), not O(history)
EXIT_GRID = {"exit.trail_pullback": [0.10, 0.20, 0.25], "exit.curve_exit_pct": [80.0, 85.0, 95.0]}


class Evolve(Agent):
    name = "E.V.O.L.V.E"
    role = "Learner: labels every candidate once its outcome is known, recalibrates the scorer, proposes parameter changes, detects drift"
    kind = "ml"
    subscribes = ("scan.candidate", "model.scores")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.due: list = []                                   # heap of (due_ts, case)
        self.labels: dict[int, list[dict]] = {120: [], 300: []}  # rolling window of labelled candidates per decision time
        self.n_labelled: dict[int, int] = {120: 0, 300: 0}       # all-time count
        self._since_recal: dict[int, int] = {120: 0, 300: 0}
        self.recent_ood: deque = deque(maxlen=300)
        self.recent_p: dict[int, deque] = {120: deque(maxlen=1500), 300: deque(maxlen=1500)}
        self.psi: dict[int, float | None] = {120: None, 300: None}
        self._pid = 0
        self.proposals: list[dict] = []

    # ---- intake ---------------------------------------------------------------------------------
    def handle(self, m) -> None:
        p = m.payload
        if m.kind == "scores":
            return self._on_scores(p)
        rec = self.ctx.records.get(p["case"])
        if rec is None:
            return
        heapq.heappush(self.due, (rec["created_ts"] + self.ctx.policy.get("learning.relabel_after_s"), p["case"]))

    def _on_scores(self, sc: dict) -> None:
        self.recent_ood.append(1 if sc["ood_n"] >= 6 else 0)
        self.recent_p[sc["T"]].append(sc["p_grad"])
        if len(self.recent_ood) >= 200:
            frac = sum(self.recent_ood) / len(self.recent_ood)
            was = self.ctx.flags.get("regime_shift", False)
            if frac > 0.25 and not was:
                self.ctx.flags["regime_shift"] = True
                self.say("note", {"text": f"drift alarm: {frac:.0%} of the last {len(self.recent_ood)} candidates have inputs outside the training range"})
            elif frac < 0.10 and was:
                self.ctx.flags["regime_shift"] = False
                self.say("note", {"text": "drift alarm cleared"})

    # ---- labelling ------------------------------------------------------------------------------
    def on_tick(self, now: float) -> None:
        n = 0
        while self.due and self.due[0][0] <= now and n < 2000:
            _, case = heapq.heappop(self.due)
            self.guard(self._label, case)
            n += 1

    def _label(self, case: str) -> None:
        ctx = self.ctx
        rec = ctx.records.get(case)
        if rec is None or rec.get("labelled"):
            return
        tr = ctx.truth(rec["mint"])
        if tr is None:
            if ctx.mode == "live" and ctx.now() < rec["created_ts"] + ctx.policy.get("learning.relabel_after_s") + 5400:
                heapq.heappush(self.due, (ctx.now() + 120.0, case))      # the live lookup is not ready yet: try again in two minutes
            return
        grad, s2g = bool(tr[0]), (float(tr[1]) if tr[1] is not None and tr[1] == tr[1] else None)
        sc = rec.get("scores") or {}
        T = rec["T"]
        pol = ctx.policy.policy
        thr = pol["entry"]["launch"]["min_p_grad"][str(T)]
        passes = bool(sc) and sc["p_grad"] >= thr and not sc.get("degraded") and not (rec.get("safety") or {}).get("hard_flags")
        sampled = zlib.crc32(rec["mint"].encode()) % SAMPLE_EVERY == 0
        shadow_ret, path = None, None
        tok = ctx.market.get(rec["mint"])
        if tok is not None and tok.n and (passes or sampled or (sc and sc.get("p_grad", 0) >= SHADOW_MIN_P)) and not rec["meta"].get("is_mayhem"):
            b = tok.bars()
            post = None
            if tok.post and grad and len(tok.post.get("sg", [])):
                post = (np.asarray(tok.post["sg"], float), np.asarray(tok.post["price_usd"], float))
            path = (b["off"].astype(float), b["price_close"].astype(float), b["curve"].astype(float), b["v_sol"].astype(float))
            shadow_ret, _, _ = simulate_path(pol["exit"], *path, T, s2g=s2g if s2g is not None else float("inf"), grad=grad, post=post,
                                             latency_s=int(pol["exit"]["latency_s"]))
            if shadow_ret != shadow_ret:
                shadow_ret = None
        real = (rec.get("closed") or {}).get("ret_net")
        rec["labelled"] = True
        rec["y"] = grad
        row = {"case": case, "t": ctx.now(), "p_raw": sc.get("p_grad_raw"), "p": sc.get("p_grad"), "y": int(grad), "T": T,
               "passes": passes, "shadow_ret": shadow_ret, "path": path if (passes or sampled) else None, "s2g": s2g, "grad": grad,
               "post": post if path is not None else None, "creator": str(rec["meta"].get("creator_id"))}
        if sc.get("p_grad_raw") is not None:
            self.labels[T].append(row)
            self.n_labelled[T] += 1
            self._since_recal[T] += 1
            if len(self.labels[T]) > MAX_LABELS * 1.25:
                self.labels[T] = self.labels[T][-MAX_LABELS:]
        self.say("outcome", {"case": case, "mint": rec["mint"], "traded": bool(rec.get("traded")), "y": grad, "T": T, "p_grad": sc.get("p_grad"),
                             "passes_gate": passes, "sampled": sampled, "shadow_ret": shadow_ret, "real_ret": real, "t": ctx.now(),
                             "creator_id": rec["meta"].get("creator_id")}, corr=case)
        self._maybe_propose(T)

    # ---- learning -------------------------------------------------------------------------------
    def _maybe_propose(self, T: int) -> None:
        lp = self.ctx.policy.get("learning")
        if self._since_recal[T] < lp["recalibrate_every_labels"] or len(self.labels[T]) < lp["min_labels_for_update"]:
            return
        self._since_recal[T] = 0
        self._propose_recal(T)
        self._propose_exit(T)
        self._update_psi(T)

    def _pid_next(self) -> str:
        self._pid += 1
        return f"P{self._pid:04d}"

    def _propose_recal(self, T: int) -> None:
        rows = [r for r in self.labels[T] if r["p_raw"] is not None]
        k = int(len(rows) * 0.70)
        fit, hold = rows[:k], rows[k:]
        if len(fit) < 400 or sum(r["y"] for r in fit) < 15:
            return
        pr, y = np.array([r["p_raw"] for r in fit]), np.array([r["y"] for r in fit])
        a, b = S.platt_fit(pr, y)
        cur = self.ctx.policy.get(f"model.recal.{T}")
        orc = self.ctx.agents["O.R.A.C.L.E"]
        base = orc.bundle(f"launch_T{T}_live_grad").meta["calibrator"]
        old = cur or {"a": base["a"], "b": base["b"]}
        ph, yh = np.array([r["p_raw"] for r in hold]), np.array([r["y"] for r in hold])
        gain = float(S.logloss(S.platt_apply(ph, old["a"], old["b"]), yh).mean() - S.logloss(S.platt_apply(ph, a, b), yh).mean())
        if gain <= 0:
            return
        self._emit(f"model.recal.{T}", cur, {"a": a, "b": b},
                   f"Platt recalibration of the T={T}s graduation score on {len(fit)} recent labels: holdout log-loss improves by {gain:.5f}",
                   {"kind": "recal", "T": T, "n_fit": len(fit), "holdout_gain": gain})

    def _propose_exit(self, T: int) -> None:
        cand = [r for r in self.labels[T] if r["path"] is not None and r["shadow_ret"] is not None]
        if len(cand) < 150:
            return
        exitp = self.ctx.policy.get("exit")
        lat = int(exitp["latency_s"])
        k = int(len(cand) * 0.70)
        fitrows = cand[:k]
        base = np.array([r["shadow_ret"] for r in fitrows])
        best = None
        for path_, vals in EXIT_GRID.items():
            key = path_.split(".")[1]
            for v in vals:
                rule = dict(exitp)
                rule[key] = v
                rets = np.array([simulate_path(rule, *r["path"], T, s2g=r["s2g"] if r["s2g"] is not None else float("inf"), grad=r["grad"],
                                               post=r["post"], latency_s=lat)[0] for r in fitrows])
                d = float(np.nanmean(rets - base))
                if best is None or d > best[0]:
                    best = (d, path_, v)
        if best and best[0] > 0.002:
            d, path_, v = best
            self._emit(path_, exitp[path_.split(".")[1]], v,
                       f"best of {sum(len(x) for x in EXIT_GRID.values())} alternatives on the first {len(fitrows)} labelled candidates: "
                       f"mean net return {d:+.2%} vs the current rule (in-sample; A.T.L.A.S will test it out of sample)",
                       {"kind": "exit", "T": T, "n_fit": len(fitrows), "n_alternatives": sum(len(x) for x in EXIT_GRID.values()), "in_sample_gain": d})

    def _emit(self, path: str, old, new, rationale: str, evidence: dict) -> None:
        pid = self._pid_next()
        prop = {"pid": pid, "path": path, "old": old, "new": new, "rationale": rationale, "evidence": evidence}
        self.proposals.append(prop)
        self.say("param_proposal", prop)

    def _update_psi(self, T: int) -> None:
        orc = self.ctx.agents.get("O.R.A.C.L.E")
        vq = (orc.ref.get("val_quantiles", {}).get(str(T))) if orc else None
        if vq and len(self.recent_p[T]) >= 300:
            self.psi[T] = S.psi(vq, list(self.recent_p[T]))
