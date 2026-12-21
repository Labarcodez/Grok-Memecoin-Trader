from __future__ import annotations

import json
import math
from pathlib import Path

import swarm
from swarm.agents.base import Agent


class Specter(Agent):
    name = "S.P.E.C.T.E.R"
    role = "Tape microstructure: flags a candle history that looks unlike anything in the training window"
    kind = "ml"
    subscribes = ("scan.candidate",)

    def __init__(self, ctx, models_dir: Path | None = None):
        super().__init__(ctx)
        d = Path(models_dir) if models_dir else swarm.ML / "models"
        f = d / "ref_stats.json"
        self.ref = json.loads(f.read_text()).get("features", {}) if f.exists() else {}

    def handle(self, m) -> None:
        p = m.payload
        ref = self.ref.get(str(p.get("T", 0)), {})
        exc: list[tuple[float, str]] = []
        for f, (p1, p5, p50, p95, p99) in ref.items():
            v = p["features"].get(f)
            if v is None or v != v:
                continue
            hi_w, lo_w = max(p99 - p50, 1e-9), max(p50 - p1, 1e-9)
            e = (v - p99) / hi_w if v > p99 else (p1 - v) / lo_w if v < p1 else 0.0
            if e > 0:
                exc.append((e, f"{f}={v:.3g} beyond the training 1-99% range"))
        tape = p.get("tape") or {}
        if tape.get("largest_buy_share") is not None and tape["largest_buy_share"] > 0.6:
            exc.append((1.0, f"one buy is {tape['largest_buy_share']:.0%} of all volume"))
        if tape.get("wallets_per_trade") is not None and tape["wallets_per_trade"] < 0.15:
            exc.append((1.0, f"few distinct wallets per trade ({tape['wallets_per_trade']:.2f}): wash-trading pattern"))
        exc.sort(reverse=True)
        score = 1 - math.exp(-sum(min(e, 3.0) for e, _ in exc) / 3.0) if exc else 0.0
        self.say("anomaly", {"case": p["case"], "mint": p["mint"], "score": float(score), "flags": [t for _, t in exc[:4]]},
                 corr=p["case"], reply_to=m.id)
