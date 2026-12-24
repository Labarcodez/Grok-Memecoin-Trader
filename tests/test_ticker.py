"""The once-a-second price list the dashboard reads: every coin's price and the open positions marked on it."""
from __future__ import annotations

import json
from collections import Counter
from types import SimpleNamespace

from swarm.broker import PaperBroker
from swarm.bus import Bus
from swarm.clock import SimClock
from swarm.market import MarketState
from swarm.ticker import COLS, PriceTicker
from tests.test_trenches import Feed, state


def setup(tmp_path):
    clock = SimClock(1000.0)
    ctx = SimpleNamespace(bus=Bus(clock), market=MarketState(), broker=PaperBroker(200.0, 60.0), funnel=Counter(), now=clock.now)
    feed = Feed()
    return PriceTicker(ctx, feed, None, tmp_path / "prices.json", clock=clock.now), ctx, feed, clock


def rows(doc):
    return {r[0]: dict(zip(doc["cols"], r)) for r in doc["rows"]}


def test_lists_every_coin_and_marks_the_position_at_the_latest_price(tmp_path):
    t, ctx, feed, clock = setup(tmp_path)
    feed.rows = [state("Held", price=3e-8), state("Other", price=5e-8, progress=0.7), state("May", mayhem=1), state("Old", watched=False)]
    ctx.broker.buy("c1", "Held", "ABC", 5.0, 3e-8, 32.0, 1000.0, stop_pct=0.3)
    first = t.snapshot()
    assert set(rows(first)) == {"Held", "Other"} and tuple(first["cols"]) == COLS          # Mayhem coins are never listed
    assert rows(first)["Held"]["case"] == "c1" and rows(first)["Other"]["case"] is None and rows(first)["Other"]["stage"] == "almost"
    before = first["positions"]["c1"]
    clock.t = 1002.0
    feed.rows = [state("Held", price=6e-8), feed.rows[1]]
    after = t.snapshot()
    assert after["positions"]["c1"]["pnl_usd"] > before["pnl_usd"] and after["positions"]["c1"]["pnl_pct"] > 0.5
    assert rows(after)["Held"]["changed_t"] == 1002.0 and rows(after)["Other"]["changed_t"] == 1000.0      # only a price that moved
    assert after["balance"]["equity_usd"] == round(ctx.broker.cash + after["positions"]["c1"]["value_usd"], 2)


def test_change_over_a_minute_and_a_position_no_feed_holds(tmp_path):
    t, ctx, feed, clock = setup(tmp_path)
    feed.rows = [state("A", price=1e-8)]
    assert rows(t.snapshot())["A"]["chg_1m"] is None
    clock.t = 1070.0
    feed.rows = [state("A", price=1.5e-8)]
    assert rows(t.snapshot())["A"]["chg_1m"] == 0.5
    ctx.broker.buy("c2", "Gone", "XYZ", 5.0, 3e-8, 32.0, 1070.0, stop_pct=0.3)       # still shown, at the price paid
    doc = t.snapshot()
    assert rows(doc)["Gone"]["case"] == "c2" and doc["positions"]["c2"]["pnl_usd"] < 0


def test_writes_a_readable_file(tmp_path):
    t, _ctx, feed, _clock = setup(tmp_path)
    feed.rows = [state("A", symbol='<img src=x onerror=1>')]
    t.write()
    doc = json.loads((tmp_path / "prices.json").read_text())
    assert doc["rows"][0][1].startswith("<img") and doc["balance"]["n_open"] == 0       # text stays text: the page never parses it
