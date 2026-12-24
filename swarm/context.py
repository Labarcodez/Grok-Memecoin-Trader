"""Shared services handed to every agent. Agents talk through ``ctx.bus``; everything else here is read-mostly environment."""
from __future__ import annotations

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from swarm.bus import Bus
from swarm.broker import PaperBroker
from swarm.market import MarketState
from swarm.policy import PolicyStore


@dataclass
class Ctx:
    clock: object
    bus: Bus
    market: MarketState
    broker: PaperBroker
    policy: PolicyStore
    data_dir: Path
    llm: object = None
    seed: int = 7
    mode: str = "replay"                       # "replay" | "live"
    rng: random.Random = field(default_factory=lambda: random.Random(7))
    # shared, agent-maintained facts ------------------------------------------------------------
    records: dict = field(default_factory=dict)        # case -> candidate record (features, scores, outcome ...)
    funnel: Counter = field(default_factory=Counter)   # pipeline counters for the dashboard stepper
    flags: dict = field(default_factory=lambda: {"trading_enabled": True, "benched": False, "halted": False,
                                                 "halt_reason": "", "regime_shift": False})
    agents: dict = field(default_factory=dict)         # name -> Agent
    finalizers: list = field(default_factory=list)     # callables run after every bus drain
    schedule: object = None                            # schedule(t, fn): run fn when the clock reaches t (set by the engine)

    def now(self) -> float:
        return self.clock.now()

    # ---- shared accounting helpers --------------------------------------------------------------
    def marks(self) -> dict:
        """Spot marks (SOL per token) for every open position, keyed by mint."""
        out = {}
        for p in self.broker.positions.values():
            t = self.market.get(p.mint)
            if t is not None and (t.n or t.live_spot):
                out[p.mint] = t.mark_price(self.now(), interp=bool(self.flags.get("parity")))
        return out

    def equity(self) -> float:
        return self.broker.equity(self.marks())

    def truth(self, mint: str):
        """Ground truth for labelling, provided by the data source: (graduated_within_75min: bool, seconds_to_graduation|None)
        once the token is old enough, else None. Replay reads it from the corpus; live asks the data providers."""
        fn = getattr(self, "_truth_fn", None)
        return fn(mint) if fn else None
