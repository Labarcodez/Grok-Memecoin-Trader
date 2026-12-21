from __future__ import annotations

import traceback
from collections import Counter

from swarm.bus import Msg


class Agent:
    """Base class. Subclasses set ``name``/``role``/``subscribes`` and implement ``handle`` (messages) and/or ``on_bar`` /
    ``on_post`` / ``on_tick`` (market events). An exception inside an agent is contained: it is counted, logged on the bus as
    a note, and never takes the desk down."""

    name = "AGENT"
    role = ""
    kind = "rules"          # "ml" | "llm" | "rules" | "hybrid" : shown on the dashboard
    subscribes: tuple = ()

    def __init__(self, ctx):
        self.ctx = ctx
        self.stats: Counter = Counter()
        self.last_error: str | None = None
        self.last_active: float = 0.0
        ctx.agents[self.name] = self
        if self.subscribes:
            ctx.bus.subscribe(self.name, self.subscribes, self._wrapped)

    # ---- plumbing -----------------------------------------------------------------------------
    def say(self, kind: str, payload: dict, **kw):
        self.stats[f"sent_{kind}"] += 1
        self.last_active = self.ctx.now()
        return self.ctx.bus.publish(self.name, kind, payload, **kw)

    def _wrapped(self, m: Msg) -> None:
        self.stats["received"] += 1
        try:
            self.handle(m)
        except Exception as e:  # noqa: BLE001 - contain agent faults
            self.stats["errors"] += 1
            self.last_error = f"{type(e).__name__}: {e}"
            if self.ctx.mode == "replay" and getattr(self.ctx, "raise_errors", False):
                raise
            tb = traceback.format_exc().splitlines()[-1]
            self.ctx.bus.publish(self.name, "note", {"text": f"{self.name} error handling {m.kind}: {tb}"}, corr=m.corr)

    def guard(self, fn, *a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:  # noqa: BLE001
            self.stats["errors"] += 1
            self.last_error = f"{type(e).__name__}: {e}"
            if getattr(self.ctx, "raise_errors", False):
                raise
            return None

    # ---- hooks (override) ---------------------------------------------------------------------
    def handle(self, m: Msg) -> None: ...
    def on_bar(self, tok, k: int) -> None: ...            # a new 60s bar of ``tok`` has closed
    def on_post(self, tok) -> None: ...                    # a new post-graduation snapshot of ``tok`` is visible
    def on_tick(self, now: float) -> None: ...             # periodic housekeeping

    def status(self) -> dict:
        return {"name": self.name, "role": self.role, "kind": self.kind, "received": self.stats["received"],
                "sent": sum(v for k, v in self.stats.items() if k.startswith("sent_")), "errors": self.stats["errors"],
                "last_error": self.last_error, "last_active": self.last_active}
