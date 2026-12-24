"""The three-stage paper trader: it buys without entry rules, sells by its exit styles and learns from what it did not buy."""
from __future__ import annotations

import base64
import json
import struct
from collections import Counter
from types import SimpleNamespace

import numpy as np

from swarm.broker import PaperBroker
from swarm.bus import Bus
from swarm.clock import SimClock
from swarm.market import MarketState
from swarm.providers import helius as H
from swarm.trenches import EXITS, FEATURES, STAGES, TrenchDesk, exit_reason, net_return


def state(mint="Mint1", age=40.0, price=3e-8, progress=0.05, mayhem=0, complete=False, **kw):
    return {"mint": mint, "symbol": "ABC", "name": "Abc", "creator": "dev1", "dev_sol": 1.0, "is_mayhem": mayhem, "created_ts": 0.0,
            "age_s": age, "price": price, "p0": 2.8e-8, "price_1m": 2.9e-8, "peak": price, "v_sol": 32.0, "progress": progress,
            "complete": complete, "vol_sol": 3.0, "vol_1m": 1.0, "trades": 9, "trades_1m": 4, "buys": 7, "sells": 2, **kw}


class Feed:
    def __init__(self):
        self.rows, self.gone = [], []

    def states(self):
        return self.rows

    def migrations(self):
        out, self.gone = self.gone, []
        return out


def desk(tmp_path, quotes=None):
    clock = SimClock(1000.0)
    ctx = SimpleNamespace(bus=Bus(clock), market=MarketState(), broker=PaperBroker(200.0, 60.0), records={}, funnel=Counter(),
                          policy=SimpleNamespace(get=lambda _k: 5.0), now=clock.now, equity=lambda: 200.0)
    feed = Feed()
    return TrenchDesk(ctx, feed, tmp_path, gap_s=60.0, taught=None, quote_fn=lambda mints: {m: (quotes or {})[m] for m in mints if m in (quotes or {})}), ctx, feed, clock


def run(t, clock, at):
    clock.t = at
    t.step(at)


def test_exit_styles():
    assert exit_reason("scalp", 1.0, 1.31, 1.31, 5, 0) == "take_profit"
    assert exit_reason("scalp", 1.0, 0.79, 1.0, 5, 0) == "stop_loss"
    assert exit_reason("swing", 1.0, 1.1, 1.6, 5, 0) == "trailing_stop"
    assert exit_reason("runner", 1.0, 1.1, 1.2, 5, 0) is None                 # the trail is not armed yet
    assert exit_reason("runner", 1.0, 1.0, 1.0, 4000, 0) == "time_stop"
    assert all(exit_reason(e, 1.0, 1.0, 1.0, 1, 9999) == "dead" for e in EXITS)


def test_a_flat_round_trip_loses_the_costs():
    r = net_return(5.0, 3e-8, 3e-8, 32.0, 32.0, "curve", "curve", 60.0)
    assert -0.12 < r < -0.02


def test_buys_a_fresh_coin_with_no_rules_sells_it_and_learns(tmp_path):
    t, ctx, feed, clock = desk(tmp_path)
    feed.rows = [state()]
    run(t, clock, 1000.0)
    assert t.counts["seen_new"] == 1 and len(t.orders) == 1 and not ctx.broker.positions      # ordered, waiting out the delay
    run(t, clock, 1006.0)
    (case, pos), = t.positions()
    assert pos.meta["stage"] == "new" and abs(pos.cost_usd - 5.0) < 1e-9
    feed.rows = [state(age=60.0, price=3e-8 * 3)]                                             # triples: every style sells
    run(t, clock, 1012.0)
    run(t, clock, 1018.0)
    assert not ctx.broker.positions and ctx.broker.closed[-1]["ret_net"] > 1.0
    assert t.history[-1]["pnl"] > 0 and all(t.models["new"][e].n >= 0 for e in EXITS)
    run(t, clock, 1018.0 + 4000.0)                                                            # every simulated exit has resolved
    assert t.models["new"]["scalp"].n == 1 and not t.pending


def test_learns_from_coins_it_did_not_buy(tmp_path):
    t, ctx, feed, clock = desk(tmp_path)
    feed.rows = [state("A"), state("B")]
    run(t, clock, 1000.0)
    assert len(t.orders) == 1 and len(t.pending) == 2                                          # one per stage per gap
    run(t, clock, 1006.0)
    feed.rows = [state("A", price=1e-8), state("B", price=1e-8)]
    run(t, clock, 1012.0)
    assert t.models["new"]["swing"].n == 2 and t.shadow_sum["new"]["swing"][1] < 0


def test_stages_mayhem_and_migration(tmp_path):
    quotes = {"Gone": {"price_usd": 3e-5, "liquidity_usd": 40000.0, "symbol": "GONE", "volume_5m_usd": 900.0, "buys_5m": 9, "sells_5m": 3}}
    t, ctx, feed, clock = desk(tmp_path, quotes)
    feed.rows = [state("Full", age=900.0, progress=0.7), state("May", mayhem=1, progress=0.7)]
    feed.gone = ["Gone"]
    run(t, clock, 1000.0)
    assert t.counts["seen_almost"] == 1 and t.counts["seen_migrated"] == 1 and t.counts["seen_new"] == 0
    assert {o["mint"] for o in t.orders} == {"Full", "Gone"}                                   # never the Mayhem coin
    run(t, clock, 1006.0)
    assert {p.venue for _, p in t.positions()} == {"curve", "dex"}
    assert ctx.market.get("Gone").mark_price(1006.0) > 0                                       # the dashboard can price it
    assert all(tok.cols["off"].size == 0 for tok in ctx.market.tokens.values())                # the desk's loop reads this
    s = t.summary()
    assert s["stages"]["migrated"]["buys"] == 1 and s["migrated"][0]["symbol"] == "GONE"


def test_state_survives_a_restart_and_fresh_ignores_it(tmp_path):
    t, ctx, feed, clock = desk(tmp_path)
    feed.rows = [state("A")]
    run(t, clock, 1000.0)
    run(t, clock, 1006.0)
    feed.rows = [state("A", price=1e-8)]
    run(t, clock, 1012.0)
    t.save()
    again = TrenchDesk(ctx, feed, tmp_path, taught=None)
    assert again.models["new"]["swing"].n == 1 and again.counts["seen_new"] == 1
    assert TrenchDesk(ctx, feed, tmp_path, load=False, taught=None).counts["seen_new"] == 0


def test_migration_event_and_creator_are_read_from_the_chain():
    mint, creator = bytes(range(32)), bytes([7]) * 32
    sol = 0
    for c in "So11111111111111111111111111111111111111112":
        sol = sol * 58 + H._B58.index(c)
    ev = H.POOL_DISC + bytes(8 + 2 + 32) + mint + sol.to_bytes(32, "big") + bytes(100)
    assert H.parse_pool_created(ev) == H.b58encode(mint)
    assert H.parse_pool_created(H.POOL_DISC + bytes(120)) is None
    s = b"".join(struct.pack("<I", 1) + b"x" for _ in range(3))
    create = H.CREATE_DISC + s + mint + bytes(64) + creator + struct.pack("<qQQQQ", 5, H.STD_VT, H.STD_VS, 1, 1) + bytes(33)
    assert H.parse_create(create)["creator"] == H.b58encode(creator)
    assert base64.b64encode(ev)                                                                 # well-formed log payload


def test_can_buy_while_a_sell_is_waiting_and_hides_thin_exit_averages(tmp_path):
    t, ctx, feed, clock = desk(tmp_path)
    t.gap_s = 0.0
    feed.rows = [state("A")]
    run(t, clock, 1000.0)
    run(t, clock, 1006.0)
    feed.rows = [state("A", price=9e-8)]
    run(t, clock, 1012.0)                                   # the sell is ordered and waiting
    assert [o["side"] for o in t.orders] == ["sell"]
    feed.rows.append(state("B"))
    t.scores["new"].clear()
    run(t, clock, 1013.0)
    assert sorted(o["side"] for o in t.orders) == ["buy", "sell"]
    assert t.summary()["stages"]["new"]["best_exit"] is None


def lesson(folder, worth):
    """A tiny set of history models that rate every candidate the same, per selling style."""
    import lightgbm as lgb
    rng = np.random.default_rng(0)
    X = rng.random((40, len(FEATURES)))
    for stage in STAGES:
        for style, value in worth.items():
            m = lgb.train({"objective": "regression", "verbosity": -1, "min_data_in_leaf": 5}, lgb.Dataset(X, np.full(40, value)), 1)
            (folder / f"{stage}_{style}.txt").write_bytes(m.model_to_string().encode())
    (folder / "meta.json").write_text(json.dumps({"id": "test", "features": list(FEATURES), "precision": 50.0, "coins": 40}))


def test_starts_from_what_past_coins_taught_and_keeps_a_log(tmp_path):
    past = tmp_path / "past"
    past.mkdir()
    lesson(past, {"scalp": -0.3, "swing": 0.2, "runner": -0.3})
    clock = SimClock(1000.0)
    ctx = SimpleNamespace(bus=Bus(clock), market=MarketState(), broker=PaperBroker(200.0, 60.0), records={}, funnel=Counter(),
                          policy=SimpleNamespace(get=lambda _k: 5.0), now=clock.now, equity=lambda: 200.0)
    feed = Feed()
    t = TrenchDesk(ctx, feed, tmp_path, gap_s=60.0, taught=past)
    mu = {e: m for e, (m, _sd) in t.predict("new", np.eye(len(FEATURES))[0]).items()}
    assert abs(mu["swing"] - 0.2) < 1e-6 and abs(mu["scalp"] + 0.3) < 1e-6          # before any live data: what history said
    assert t.summary()["past_coins"] == 40
    feed.rows = [state()]
    run(t, clock, 1000.0)
    assert t.orders[0]["style"] == "swing"
    run(t, clock, 1006.0)
    run(t, clock, 1006.0 + 4000.0)                                                  # every simulated exit has resolved
    row = json.loads((tmp_path / "trench_data.jsonl").read_text().splitlines()[0])
    assert row["bought"] and set(row["ret"]) == set(EXITS) and len(row["x"]) == len(FEATURES)
    assert t.predict("new", np.asarray(row["x"]))["swing"][0] < 0.2                 # a losing result pulls the belief down
    assert t.judged[0][0] == "new" and abs(t.judged[0][1] - 0.2) < 1e-6             # the guess was made before the outcome
    t.save()
    assert TrenchDesk(ctx, feed, tmp_path, taught=past).models["new"]["swing"].n == 1
    assert TrenchDesk(ctx, feed, tmp_path, taught=None).models["new"]["swing"].n == 0      # other lessons: start the learner again


def test_picking_skill_compares_the_top_rated_fifth_with_every_coin(tmp_path):
    t, *_ = desk(tmp_path)
    assert t.picker("new") is None
    t.judged.extend([["new", i / 100.0, 0.5 if i >= 40 else -0.1] for i in range(50)])
    p = t.picker("new")
    assert p["n"] == 50 and p["top"] == 0.5 and abs(p["all"] - 0.02) < 1e-9
