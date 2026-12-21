"""Functional affect and an incentive ledger for the agents.

What this is, and is not. The variables below are control signals computed from outcomes (valence, confidence, fear, frustration,
curiosity). They change what the desk does: how big it bets, how sure it must be before entering, how often it explores, whether it
cools off after a losing run. They are logged, shown on the dashboard, and tested with A/B replays. They are not feelings: nothing
here experiences anything, and a threat of shutdown is only meaningful as a *selection rule* that removes an advisor from the
decision (see ``Ledger.bench``), never as a message the models are expected to fear.

Safety property (tested): affect can only make the desk smaller or more selective than the policy limits allow. It cannot raise a
size cap, a position count or an exposure limit.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


class Affect:
    """Desk-level mood, updated after every closed paper trade and every valuation."""

    def __init__(self, cfg: dict, equity0: float):
        self.cfg = cfg
        self.valence = 0.0          # [-1, 1]  smoothed recent reward
        self.confidence = 0.5       # [0, 1]   how well the learner's predictions have matched reality
        self.fear = 0.0             # [0, 1]   distance below a slowly decaying equity peak, and the current losing streak
        self.frustration = 0.0      # [0, 1]   consecutive losing trades
        self.curiosity = 0.5        # [0, 1]   how uncertain the learner still is
        self.streak = 0
        self.err_ema = 0.25         # EMA of |realized - predicted| net return
        self.sig_ema: float | None = None
        self.sig_ref: float | None = None
        self.peak = float(equity0)
        self.peak_t: float | None = None
        self.cooldown_until = -1.0
        self.n_closed = 0
        self.history: deque = deque(maxlen=500)

    # ---- updates -------------------------------------------------------------------------------
    def on_close(self, t: float, ret: float, pred_mu: float | None, equity: float) -> None:
        c = self.cfg
        self.n_closed += 1
        self.valence = clamp(0.85 * self.valence + 0.15 * clamp(ret / 0.20, -1.0, 1.0), -1.0, 1.0)
        self.streak = self.streak + 1 if ret < 0 else 0
        self.frustration = clamp(self.streak / max(c["cooldown_streak"], 1), 0.0, 1.0)
        if pred_mu is not None:
            self.err_ema = 0.9 * self.err_ema + 0.1 * abs(ret - pred_mu)
            self.confidence = clamp(1.0 - self.err_ema / 0.40, 0.0, 1.0)
        self._peak(t, equity)
        dd = max(0.0, 1.0 - equity / self.peak) if self.peak > 0 else 0.0
        target = max(clamp(dd / c["fear_drawdown_scale"], 0.0, 1.0), 0.6 * self.frustration)
        self.fear = clamp(0.6 * self.fear + 0.4 * target, 0.0, 1.0)
        if self.streak >= c["cooldown_streak"]:
            self.cooldown_until = t + c["cooldown_s"]
            self.streak = 0                                    # the cooling-off consumes the streak
        self._log(t)

    def on_valuation(self, sigma: float) -> None:
        self.sig_ema = sigma if self.sig_ema is None else 0.98 * self.sig_ema + 0.02 * sigma
        if self.sig_ref is None or self.sig_ema > self.sig_ref:
            self.sig_ref = self.sig_ema                      # the first (most uncertain) level is the reference
        self.curiosity = clamp(self.sig_ema / max(self.sig_ref, 1e-9), 0.0, 1.0)

    def on_equity(self, t: float, equity: float) -> None:
        self._peak(t, equity)

    def _peak(self, t: float, equity: float) -> None:
        """Equity peak with a slow decay toward the present, so a desk that stays down for days adapts instead of being afraid forever."""
        if self.peak_t is not None and equity < self.peak:
            hl = self.cfg["peak_halflife_h"] * 3600.0
            k = 1.0 - math.exp(-math.log(2.0) * max(t - self.peak_t, 0.0) / hl)
            self.peak = self.peak - (self.peak - equity) * k
        self.peak = max(self.peak, equity)
        self.peak_t = t

    def _log(self, t: float) -> None:
        self.history.append((round(t, 1), round(self.valence, 3), round(self.confidence, 3), round(self.fear, 3),
                             round(self.frustration, 3), round(self.curiosity, 3)))

    # ---- what the mood changes (every effect only tightens) --------------------------------------
    def size_mult(self) -> float:
        if not self.cfg.get("enabled", True):
            return 1.0
        m = 1.0 - 0.60 * self.fear - 0.30 * self.frustration + 0.25 * (self.confidence - 0.5)
        return clamp(m, self.cfg["size_floor"], 1.0)           # never above 1: mood cannot raise a size cap

    def kappa_mult(self) -> float:
        return 1.0 + 0.5 * self.fear if self.cfg.get("enabled", True) else 1.0

    def probe_eps(self, lo: float, hi: float) -> float:
        if not self.cfg.get("enabled", True):
            return 0.5 * (lo + hi)
        return lo + (hi - lo) * self.curiosity * (1.0 - self.fear)

    def cooling(self, now: float) -> bool:
        return self.cfg.get("enabled", True) and now < self.cooldown_until

    def reset_for_new_life(self) -> None:
        """A new life keeps what was learned (confidence, curiosity) and starts without fear, frustration or a streak."""
        self.fear = self.frustration = 0.0
        self.streak = 0
        self.valence = 0.0
        self.peak_t = None
        self.cooldown_until = -1.0

    def snapshot(self, now: float) -> dict:
        return {"valence": round(self.valence, 3), "confidence": round(self.confidence, 3), "fear": round(self.fear, 3),
                "frustration": round(self.frustration, 3), "curiosity": round(self.curiosity, 3), "size_mult": round(self.size_mult(), 3),
                "kappa_mult": round(self.kappa_mult(), 3), "streak": self.streak, "cooling": bool(self.cooling(now)),
                "cooldown_left_s": max(0.0, self.cooldown_until - now) if self.cooling(now) else 0.0, "enabled": bool(self.cfg.get("enabled", True))}


@dataclass
class Standing:
    name: str
    trust: float = 0.5
    score: float = 0.0                 # EMA of rewards in [-1, 1]
    valence: float = 0.0               # faster EMA: how the agent's last few calls went
    n: int = 0
    recent: deque = field(default_factory=lambda: deque(maxlen=80))
    benched: bool = False
    bench_count: int = 0
    probation: deque = field(default_factory=lambda: deque(maxlen=120))
    last_why: str = ""
    best: float = -9.0
    worst: float = 9.0


class Ledger:
    """Reward and punishment per agent. A reward is computed against what *not trading* would have earned, so an advisor that
    blocks a loser is rewarded and one that lets a loser through is punished. Advisors on the ``benchable`` list whose recent average
    reward stays below the threshold are benched (their binding vote is suspended) and must earn their way back on probation."""

    def __init__(self, cfg: dict, names: list[str]):
        self.cfg = cfg
        self.agents: dict[str, Standing] = {n: Standing(n, recent=deque(maxlen=cfg["bench_window"]), probation=deque(maxlen=cfg["probation_cases"])) for n in names}
        self.events: deque = deque(maxlen=200)
        self.n_rewards = 0

    def reward(self, name: str, r: float, why: str = "", t: float = 0.0) -> str | None:
        """Record a reward in [-1, 1]. Returns 'benched' / 'reinstated' when the agent's status changes."""
        s = self.agents.get(name)
        if s is None:
            return None
        r = clamp(float(r), -1.0, 1.0)
        self.n_rewards += 1
        s.n += 1
        s.score = 0.98 * s.score + 0.02 * r
        s.valence = clamp(0.9 * s.valence + 0.1 * r, -1.0, 1.0)
        s.trust = clamp(0.5 + 0.5 * math.tanh(3.0 * s.score), 0.02, 0.98)
        s.recent.append(r)
        s.last_why = why or s.last_why
        s.best, s.worst = max(s.best, r), min(s.worst, r)
        if name not in self.cfg["benchable"]:
            return None
        if s.benched:
            s.probation.append(r)
            if len(s.probation) >= self.cfg["probation_cases"] and sum(s.probation) / len(s.probation) > 0.0:
                s.benched = False
                s.probation.clear()
                self.events.append({"t": t, "agent": name, "event": "reinstated", "why": "probation average reward is positive"})
                return "reinstated"
            return None
        if len(s.recent) >= self.cfg["bench_window"] and sum(s.recent) / len(s.recent) < self.cfg["bench_mean_below"]:
            s.benched = True
            s.bench_count += 1
            s.probation.clear()
            self.events.append({"t": t, "agent": name, "event": "benched", "why": f"average reward {sum(s.recent) / len(s.recent):+.2f} over the last {len(s.recent)} calls"})
            return "benched"
        return None

    def is_benched(self, name: str) -> bool:
        s = self.agents.get(name)
        return bool(s and s.benched and self.cfg.get("enabled", True))

    def table(self) -> list[dict]:
        out = []
        for s in self.agents.values():
            out.append({"agent": s.name, "trust": round(s.trust, 3), "score": round(s.score, 3), "valence": round(s.valence, 3), "n": s.n,
                        "recent": round(sum(s.recent) / len(s.recent), 3) if s.recent else None, "benched": s.benched, "bench_count": s.bench_count,
                        "probation": f"{len(s.probation)}/{self.cfg['probation_cases']}" if s.benched else "", "why": s.last_why})
        return out
