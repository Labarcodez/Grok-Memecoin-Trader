"""Versioned risk / strategy policy (v0.5), persisted as JSON so every change is attributable.

The numbers that carry over from the retired Grok desk's v0.4.5 are the sleeve ($200), the 8-position cap, the per-trade
(8% notional / 2% risk) and combined (50% notional / 12% risk) exposure caps, and the exit trio (curve progress, 15% trailing
pullback, time/dead-tape stops). What v0.5 adds: entry gates calibrated on a held-out block (``swarm.tools.calibrate_policy``),
a daily-loss halt and drawdown halt, creator/category concentration limits, and the "bench when proven negative" discipline.

Changes are only ever applied through ``PolicyStore.apply`` (called by V.E.R.O.N.I.C.A after A.T.L.A.S validated a proposal), which
bumps the patch version and appends to ``data/policy_history.jsonl``.
"""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path

DEFAULT_POLICY: dict = {
    "version": "v0.5.0",
    "sleeve_start_usd": 200.0,
    "limits": {
        "max_positions": 8,
        "per_trade_notional_frac": 0.08,
        "per_trade_risk_frac": 0.02,
        "open_notional_frac": 0.50,
        "open_risk_frac": 0.12,
        "min_notional_usd": 5.0,
        "daily_loss_halt_frac": 0.10,
        "drawdown_halt_frac": 0.30,
        "max_open_per_creator": 1,
        "max_open_per_category": 3,
        "scale_full_until": 6,          # sizes ramp down linearly from 7 open positions to 0 at max_positions
        "fixed_size_usd": None,         # research override (used by the parity check); None = size from equity and risk caps
    },
    "entry": {
        "launch": {
            "enabled": True,
            "decision_seconds": [120, 300],
            # pre-registered from the VALIDATION block (top 3% of calibrated p_grad); see swarm/tools/calibrate_policy.py
            "min_p_grad": {"120": 0.14596, "300": 0.12846},
            "min_trades": 5,             # eligibility shared with training and calibration: >= 5 trades by T, not yet migrated
            "block_mayhem": True,        # Mayhem-mode curves have unverified pricing: never traded (hard veto)
            "reject_degraded": True,     # refuse candidates whose inputs look unlike the training window (>= 6 of 17 features out of range)
            "max_anomaly": 0.85,
            "max_copycat_sim": 0.92,
        },
        "dex": {"enabled": False},       # post-graduation entries stay off until a validated model gate exists
    },
    "redteam": {"enabled": True},
    "exit": {
        "curve_exit_pct": 90.0,
        "trail_pullback": 0.15,
        "hard_stop": 0.30,
        "max_hold_min": 30,
        "dead_tape_min": 4,
        "dump60_exit_p": 0.80,           # post-graduation: exit when P(>=20% dump within 60 min) reaches this
        "latency_s": 60,
    },
    "discipline": {
        "bench_when_negative": True,     # stop opening trades once the strategy is *proven* to lose (see W.A.R.D.E.N)
        "bench_min_trades": 150,
        "bench_ci_upper_below": -0.02,
        "ready_min_trades": 300,         # "live-ready" needs this many closed paper trades with CI lower bound > 0
    },
    "model": {
        "recal": {"120": None, "300": None},   # {a, b} Platt re-calibration promoted by E.V.O.L.V.E after A.T.L.A.S validation
    },
    "learning": {
        "relabel_after_s": 4500,         # a launch is labelled 75 min after creation
        "recalibrate_every_labels": 500,
        "min_labels_for_update": 800,
    },
}


def get_path(d: dict, path: str):
    for k in path.split("."):
        d = d[k]
    return d


def set_path(d: dict, path: str, value) -> None:
    ks = path.split(".")
    for k in ks[:-1]:
        d = d[k]
    d[ks[-1]] = value


class PolicyStore:
    def __init__(self, path: Path | str | None = None, history: Path | str | None = None):
        self.path = Path(path) if path else None
        self.history = Path(history) if history else None
        self.policy = copy.deepcopy(DEFAULT_POLICY)
        if self.path and self.path.exists():
            stored = json.loads(self.path.read_text())
            self.policy = _merge(copy.deepcopy(DEFAULT_POLICY), stored)

    def __getitem__(self, k):
        return self.policy[k]

    def get(self, path: str):
        return get_path(self.policy, path)

    @property
    def version(self) -> str:
        return self.policy["version"]

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.policy, indent=2))

    def apply(self, changes: list[dict], why: str = "") -> str:
        """changes: [{path, new}], bumps the patch version, logs the change. Returns the new version."""
        old = copy.deepcopy(self.policy)
        for c in changes:
            set_path(self.policy, c["path"], c["new"])
        major, minor, patch = self.version.lstrip("v").split(".")
        self.policy["version"] = f"v{major}.{minor}.{int(patch) + 1}"
        if self.history:
            self.history.parent.mkdir(parents=True, exist_ok=True)
            with self.history.open("a") as f:
                f.write(json.dumps({"ts": time.time(), "from": old["version"], "to": self.version, "why": why,
                                    "changes": [{"path": c["path"], "old": get_path(old, c["path"]), "new": c["new"]} for c in changes]}) + "\n")
        self.save()
        return self.version


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base
