from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

import swarm
from swarm.agents.base import Agent
from mememl.data.launch import LIVE_FEATURES
from mememl.models.gbdt import Bundle, apply_calibrator

OOD_FLAG_N = 6  # this many of 17 features outside the train 1-99% range marks the input out-of-distribution


class Oracle(Agent):
    name = "O.R.A.C.L.E"
    role = "Model ensemble: graduation probability, expected net return, reliability interval, out-of-distribution check"
    kind = "ml"
    subscribes = ("scan.candidate",)

    def __init__(self, ctx, models_dir: Path | None = None):
        super().__init__(ctx)
        self.dir = Path(models_dir) if models_dir else swarm.ML / "models"
        self._b: dict[str, Bundle] = {}
        ref = self.dir / "ref_stats.json"
        self.ref = json.loads(ref.read_text()) if ref.exists() else {"features": {}, "val_quantiles": {}, "reliability": {}}
        self.recal: dict[int, dict | None] = {}      # per-T Platt re-calibration pushed by E.V.O.L.V.E. (champion/challenger)

    # ---- models -------------------------------------------------------------------------------
    def bundle(self, name: str) -> Bundle:
        if name not in self._b:
            self._b[name] = Bundle(self.dir / name)
        return self._b[name]

    def available(self) -> list[str]:
        return sorted(p.name for p in self.dir.iterdir() if (p / "bundle.json").exists())

    # ---- scoring ------------------------------------------------------------------------------
    def handle(self, m) -> None:
        p = m.payload
        if p["phase"] != "curve":
            return  # post-graduation scoring is requested by M.E.R.C.U.R.Y through score_dex
        out = self.score_launch(p["features"], int(p["T"]))
        out.update({"case": p["case"], "mint": p["mint"]})
        self.say("scores", out, corr=p["case"], reply_to=m.id)

    def score_launch(self, feats: dict, T: int) -> dict:
        g, ev = self.bundle(f"launch_T{T}_live_grad"), self.bundle(f"launch_T{T}_live_ev")
        missing = [f for f in LIVE_FEATURES if f not in feats or feats[f] is None or not np.isfinite(float(feats[f]))]
        xg, xe = self._vec(g, feats), self._vec(ev, feats)
        p_raw = 1.0 / (1.0 + math.exp(-self._raw(g, xg)))
        cal = g.meta.get("calibrator")
        p = float(apply_calibrator(p_raw, cal)) if cal else p_raw
        rc = self.recal.get(T)
        if rc:  # online recalibration promoted by E.V.O.L.V.E after it beat the shipped calibrator on held-out recent labels
            q = min(max(p_raw, 1e-6), 1 - 1e-6)
            p = 1 / (1 + math.exp(-(rc["a"] * math.log(q / (1 - q)) + rc["b"])))
        ev_pred = float(ev.booster.predict(xe, num_threads=1)[0]) + (float(ev.residual.predict(xe, num_threads=1)[0]) if ev.residual is not None else 0.0)
        rel = self._reliability(T, p)
        ood_n, ood_feats = self._ood(T, feats)
        vq = self.ref["val_quantiles"].get(str(T))
        rank = float(np.searchsorted(vq, p) / (len(vq) - 1)) if vq else None
        explain = self._explain(g, xg) if p >= 0.05 else []
        degraded = bool(missing) or ood_n >= OOD_FLAG_N
        return {"T": T, "p_grad": p, "p_grad_raw": p_raw, "ev_pred": ev_pred, "p_lo": rel[0], "p_hi": rel[1], "rank_pct": rank,
                "ood_n": ood_n, "ood_features": ood_feats, "missing": missing, "degraded": degraded, "explain": explain,
                "model_versions": {g.meta["name"]: g.meta.get("version", "?"), ev.meta["name"]: ev.meta.get("version", "?")}}

    def _reliability(self, T: int, p: float) -> tuple[float | None, float | None]:
        for r in self.ref.get("reliability", {}).get(str(T), []):
            if r["lo"] <= p <= r["hi"]:
                return r["wilson_lo"], r["wilson_hi"]
        return None, None

    def _ood(self, T: int, feats: dict) -> tuple[int, list[str]]:
        ref = self.ref.get("features", {}).get(str(T), {})
        out = []
        for f, (p1, p5, p50, p95, p99) in ref.items():
            v = feats.get(f)
            if v is None or not np.isfinite(float(v)):
                continue
            if v < p1 - 1e-12 or v > p99 + 1e-12:
                out.append(f)
        return len(out), out

    @staticmethod
    def _vec(b: Bundle, feats: dict) -> np.ndarray:
        out = np.full((1, len(b.features)), np.nan)
        for i, f in enumerate(b.features):
            v = feats.get(f)
            if v is not None:
                try:
                    out[0, i] = float(v)
                except (TypeError, ValueError):
                    pass
        return out

    @staticmethod
    def _raw(b: Bundle, x: np.ndarray) -> float:
        z = float(b.booster.predict(x, raw_score=True, num_threads=1)[0])
        if b.residual is not None:
            z += float(b.residual.predict(x, raw_score=True, num_threads=1)[0])
        return z

    @staticmethod
    def _explain(b: Bundle, x: np.ndarray, k: int = 3) -> list[dict]:
        c = b.booster.predict(x, pred_contrib=True, num_threads=1)[0][:-1]
        idx = np.argsort(-np.abs(c))[:k]
        return [{"feature": b.features[i], "value": float(x[0, i]), "contrib": float(c[i])} for i in idx]
