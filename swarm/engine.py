"""Discrete-event engine. One loop drives both the historical replay and (with a live source) the live desk.

Every event carries a timestamp and a priority; the clock only moves forward, and a token's bars become visible to the agents only
when the clock reaches their close time. After each event the bus is drained, so a single bar can set off a whole conversation
between the agents before the next event is processed.
"""
from __future__ import annotations

import heapq
import itertools
import time as _time
from collections import Counter

from swarm.clock import SimClock

# same-timestamp ordering: arrivals first, then migration, then bars, then timers (decision wake-ups, order fills), then housekeeping
P_NEW, P_GRAD, P_BAR, P_TIMER, P_FEED_END, P_TICK, P_DROP = 0, 1, 2, 3, 4, 5, 6
TICK_S = 60.0
DROP_AFTER_S = 4800.0


class ReplayEngine:
    def __init__(self, ctx, source, order: list[str], on_progress=None, jarvis=None):
        assert isinstance(ctx.clock, SimClock)
        self.ctx, self.src = ctx, source
        self.order = order                               # agent names in per-bar dispatch order
        self.heap: list = []
        self.seq = itertools.count()
        self.on_progress = on_progress
        self.jarvis = jarvis
        self.n_events = 0
        self.settle_at: set = set()
        self._truth = {}
        ctx.schedule = self.schedule
        ctx._truth_fn = self._truth_fn
        self.stats = Counter()

    # ---- scheduling -----------------------------------------------------------------------------
    def push(self, t: float, prio: int, kind: str, *args) -> None:
        heapq.heappush(self.heap, (t, prio, next(self.seq), kind, args))

    def schedule(self, t: float, fn) -> None:
        self.push(max(t, self.ctx.now()), P_TIMER, "timer", fn)

    def _truth_fn(self, mint: str):
        row = self.src.truth_row(mint)
        if row is None:
            return None
        grad, s2g, ts = row
        if self.ctx.now() < ts + self.ctx.policy.get("learning.relabel_after_s") - 1e-9:
            return None                                   # not observable yet
        return grad, s2g

    # ---- main loop ------------------------------------------------------------------------------
    def run(self, max_events: int | None = None, until: float | None = None) -> dict:
        ctx = self.ctx
        agents = [ctx.agents[n] for n in self.order if n in ctx.agents]       # per-bar dispatch order
        everyone = list(ctx.agents.values())                                   # everything else (new pairs, ticks, feed end)
        self.everyone = everyone
        src_iter = self.src.tokens()
        pending_new = next(src_iter, None)
        self.corp: dict[str, object] = {}
        if pending_new is not None:
            ctx.clock.set(pending_new.state.created_ts - 1.0)
        next_tick = (pending_new.state.created_ts if pending_new else 0.0) + TICK_S
        t_wall = _time.time()
        while pending_new is not None or self.heap:
            # next source arrival vs next queued event
            t_new = pending_new.state.created_ts if pending_new is not None else float("inf")
            t_q = self.heap[0][0] if self.heap else float("inf")
            t_next = min(t_new, t_q)
            if until is not None and t_next > until:
                break
            if t_next >= next_tick and (pending_new is not None or self.heap):
                ctx.clock.set(next_tick)
                for a in everyone:
                    a.on_tick(next_tick)
                ctx.bus.drain()
                self._finish_cycle()
                next_tick += TICK_S
                continue
            if t_new <= t_q:
                ct = pending_new
                pending_new = next(src_iter, None)
                self._on_new(ct, everyone)
            else:
                t, prio, _, kind, args = heapq.heappop(self.heap)
                ctx.clock.set(t)
                if kind == "bar":
                    self._on_bar(args[0], args[1], agents)
                elif kind == "grad":
                    self._on_grad(args[0])
                elif kind == "timer":
                    args[0]()
                elif kind == "feed_end":
                    self._on_feed_end(args[0], everyone)
                elif kind == "settle":
                    self.settle_at.discard(args[0])
                    ctx.agents["A.P.O.L.L.O"].settle()
                elif kind == "drop":
                    self._drop(args[0])
            ctx.bus.drain()
            self._finish_cycle()
            self.n_events += 1
            if self.on_progress and self.n_events % 20000 == 0:
                self.on_progress(self, _time.time() - t_wall)
            if max_events and self.n_events >= max_events:
                break
        # let the last labels land and close anything still open at the end of the data
        for a in everyone:
            a.on_tick(ctx.now())
        ctx.bus.drain()
        self.stats["wall_s"] = _time.time() - t_wall
        return {"events": self.n_events, "wall_s": self.stats["wall_s"]}

    # ---- event handlers -------------------------------------------------------------------------
    def _on_new(self, ct, agents) -> None:
        ctx, tok = self.ctx, ct.state
        ctx.clock.set(tok.created_ts)
        ctx.market.add(tok)
        self.corp[tok.mint] = ct
        for a in agents:
            fn = getattr(a, "on_new_token", None)
            if fn:
                fn(tok)
        n = len(tok.cols["off"]) if tok.cols else 0
        if n:
            self.push(tok.created_ts + float(tok.cols["off"][0]) + 60.0, P_BAR, "bar", tok.mint, 0)
        if ct.grad and ct.s2g is not None:
            self.push(tok.created_ts + ct.s2g, P_GRAD, "grad", tok.mint)
        self.push(tok.created_ts + DROP_AFTER_S, P_DROP, "drop", tok.mint)

    def _on_bar(self, mint: str, k: int, agents) -> None:
        tok = self.ctx.market.get(mint)
        if tok is None:
            return
        tok.n = k + 1
        for a in agents:
            a.on_bar(tok, k)
        n = len(tok.cols["off"])
        if k + 1 < n:
            self.push(tok.created_ts + float(tok.cols["off"][k + 1]) + 60.0, P_BAR, "bar", mint, k + 1)
        else:
            self.push(self.ctx.now(), P_FEED_END, "feed_end", mint)

    def _on_grad(self, mint: str) -> None:
        tok = self.ctx.market.get(mint)
        if tok is not None:
            tok.grad_ts = self.ctx.now()
            self.ctx.funnel["migrations_seen"] += 1

    def _on_feed_end(self, mint: str, agents) -> None:
        tok = self.ctx.market.get(mint)
        if tok is None:
            return
        for a in agents:
            fn = getattr(a, "on_feed_end", None)
            if fn:
                fn(tok)

    def _drop(self, mint: str) -> None:
        self.ctx.market.drop(mint)
        self.corp.pop(mint, None)

    def _finish_cycle(self) -> None:
        for f in self.ctx.finalizers:
            f()
        self.ctx.bus.drain()
        apollo = self.ctx.agents.get("A.P.O.L.L.O")
        if apollo is not None:
            due = apollo.next_due()
            if due is not None:
                for o in apollo.pending:
                    if o["oid"] not in self.settle_at:
                        self.settle_at.add(o["oid"])
                        self.push(max(o["due"], self.ctx.now()), P_TIMER, "settle", o["oid"])
