import pytest

from swarm.bus import Bus
from swarm.clock import SimClock
from swarm.schemas import SchemaError, validate


def test_schema_rejects_bad_payloads():
    with pytest.raises(SchemaError):
        validate("fill", {"order_id": "o1"})
    with pytest.raises(SchemaError):
        validate("nope", {})
    validate("note", {"text": "hi"})


def test_bus_is_ordered_and_synchronous():
    clock = SimClock(100.0)
    bus = Bus(clock, None, strict=True)
    seen = []
    bus.subscribe("B", ("sys.note",), lambda m: (seen.append(("B", m.payload["text"])), bus.publish("B", "note", {"text": m.payload["text"] + "!"})
                                                  if not m.payload["text"].endswith("!") else None))
    bus.subscribe("C", ("sys.*",), lambda m: seen.append(("C", m.payload["text"])))
    bus.publish("A", "note", {"text": "x"})
    bus.drain()
    # delivery is in publish order, and an agent never receives its own message (no echo loops)
    assert seen == [("B", "x"), ("C", "x"), ("C", "x!")]


def test_simclock_cannot_go_backwards():
    c = SimClock(10.0)
    c.set(11.0)
    with pytest.raises(ValueError):
        c.set(5.0)
