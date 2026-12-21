"""In-process message bus with typed envelopes, deterministic delivery and an append-only JSONL log.

Agents never call each other. They publish typed messages (``swarm.schemas.KINDS``) and react to messages they subscribe
to. Delivery is synchronous and ordered: ``drain()`` keeps delivering until no agent has anything left to say, so one
market event can produce a whole conversation (candidate -> scores -> safety -> proposal -> challenge -> decision -> order
-> fill) before the next event is processed. That keeps replay deterministic and makes every decision auditable.

The log is the system of record for the dashboard's agent-chatter feed; ``Bus.stats`` also counts who talks to whom so the
agent-network graph is drawn from real traffic, not decoration.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from swarm import schemas


@dataclass
class Msg:
    id: int
    ts: float
    topic: str
    sender: str
    kind: str
    payload: dict
    to: str | None = None          # direct address; None = broadcast to subscribers of the topic
    reply_to: int | None = None
    corr: str | None = None        # correlation id (case id) grouping one deliberation

    def to_json(self) -> dict:
        return {"id": self.id, "ts": self.ts, "topic": self.topic, "from": self.sender, "to": self.to, "kind": self.kind,
                "corr": self.corr, "reply_to": self.reply_to, "payload": self.payload}


class BusOverflow(RuntimeError):
    pass


class Bus:
    def __init__(self, clock, log_path: Path | str | None = None, keep: int = 4000, strict: bool = True,
                 max_drain: int = 500_000):
        self.clock = clock
        self.strict = strict
        self.max_drain = max_drain
        self._subs: dict[str, list[tuple[str, Callable[[Msg], None]]]] = defaultdict(list)  # topic -> [(agent, handler)]
        self._queue: deque[Msg] = deque()
        self._next = 1
        self.ring: deque[Msg] = deque(maxlen=keep)
        self.counts: Counter = Counter()           # (sender, kind) -> n
        self.edges: Counter = Counter()            # (sender, receiver) -> n  (who talks to whom)
        self.by_corr: dict[str, list[int]] = {}
        self.log_path = Path(log_path) if log_path else None
        self.persist_filter: Callable[[Msg], bool] | None = None
        self._pending_log: list[str] = []
        self.dropped = 0

    # ---- wiring -------------------------------------------------------------------------------
    def subscribe(self, agent: str, topics: Iterable[str], handler: Callable[[Msg], None]) -> None:
        for t in topics:
            self._subs[t].append((agent, handler))

    def _targets(self, m: Msg) -> list[tuple[str, Callable[[Msg], None]]]:
        out = list(self._subs.get(m.topic, ()))
        out += self._subs.get(m.topic.split(".")[0] + ".*", ())  # prefix subscription, e.g. "scan.*"
        out += self._subs.get("*", ())
        if m.to is not None:
            out = [(a, h) for a, h in out if a == m.to]
        seen, uniq = set(), []
        for a, h in out:
            if (a, id(h)) not in seen and a != m.sender:
                seen.add((a, id(h)))
                uniq.append((a, h))
        return uniq

    # ---- publishing ---------------------------------------------------------------------------
    def publish(self, sender: str, kind: str, payload: dict, *, to: str | None = None, reply_to: int | None = None,
                corr: str | None = None) -> Msg | None:
        try:
            schemas.validate(kind, payload)
        except schemas.SchemaError:
            if self.strict:
                raise
            self.dropped += 1
            return None
        m = Msg(self._next, self.clock.now(), schemas.TOPICS[kind], sender, kind, payload, to, reply_to,
                corr or payload.get("case"))
        self._next += 1
        self._queue.append(m)
        return m

    # ---- delivery -----------------------------------------------------------------------------
    def drain(self) -> int:
        """Deliver queued messages (and everything they trigger) until the bus is quiet. Returns messages delivered."""
        n = 0
        while self._queue:
            m = self._queue.popleft()
            n += 1
            if n > self.max_drain:
                raise BusOverflow("message storm: agents are answering each other without end")
            self._record(m)
            for agent, handler in self._targets(m):
                self.edges[(m.sender, agent)] += 1
                handler(m)
        self.flush()
        return n

    def _record(self, m: Msg) -> None:
        self.ring.append(m)
        self.counts[(m.sender, m.kind)] += 1
        if m.corr:
            ids = self.by_corr.setdefault(m.corr, [])
            ids.append(m.id)
            if len(self.by_corr) > 20000:  # bound memory in long replays
                for k in list(self.by_corr)[:5000]:
                    del self.by_corr[k]
        if self.log_path is not None and (self.persist_filter is None or self.persist_filter(m)):
            self._pending_log.append(json.dumps(m.to_json(), default=float, separators=(",", ":")))

    def flush(self) -> None:
        if self.log_path is not None and self._pending_log:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a") as f:
                f.write("\n".join(self._pending_log) + "\n")
            self._pending_log.clear()

    # ---- inspection ---------------------------------------------------------------------------
    def tail(self, n: int = 100, kinds: Iterable[str] | None = None) -> list[Msg]:
        ks = set(kinds) if kinds else None
        out = [m for m in reversed(self.ring) if ks is None or m.kind in ks]
        return list(reversed(out[:n]))

    def case(self, corr: str) -> list[Msg]:
        ids = set(self.by_corr.get(corr, ()))
        return [m for m in self.ring if m.id in ids]

    def traffic(self) -> dict:
        return {"edges": [{"from": a, "to": b, "n": n} for (a, b), n in self.edges.most_common()],
                "kinds": [{"agent": a, "kind": k, "n": n} for (a, k), n in self.counts.most_common()]}
