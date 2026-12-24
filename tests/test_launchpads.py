"""Bonk / StonkFun / Bags coins, and the rule that Mayhem coins never get in."""
from __future__ import annotations

import datetime as dt

from swarm.providers import helius as H
from swarm.providers.launchpads import PAD_FEE, UNKNOWN_TAX, LaunchpadFeed

from test_trenches import desk, run

NOW = 1_700_000_000.0
ISO = dt.datetime.fromtimestamp(NOW - 100, dt.timezone.utc).isoformat()


def pool(mint, dex, price="0.00001", name="ABC / SOL"):
    return {"attributes": {"name": name, "pool_created_at": ISO, "base_token_price_usd": price, "reserve_in_usd": "9000",
                           "transactions": {"m5": {"buys": 4, "sells": 1}, "h1": {"buys": 9, "sells": 2}}, "volume_usd": {"m5": "300", "h1": "900"}},
            "relationships": {"base_token": {"data": {"id": "solana_" + mint}}, "dex": {"data": {"id": dex}}}}


def jup(mint, pad, **kw):
    return {"id": mint, "launchpad": pad, "symbol": "ABC", "name": "Abc", "usdPrice": 2e-5, "liquidity": 12000, "dev": "d1",
            "tokenProgram": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "totalSupply": 1e9, "stats5m": {"numBuys": 3, "numSells": 1}, **kw}


def feed(replies, tax_fn=None):
    def get(url):
        for part, out in replies.items():
            if part in url:
                return out
        raise OSError("no reply")
    return LaunchpadFeed(tax_fn=tax_fn, get_json=get)


def test_finds_only_the_three_launchpads_and_prices_them():
    f = feed({"new_pools": {"data": [pool("A", "letsbonk-fun"), pool("B", "pump-fun"), pool("C", "bags-fm")]},
              "search": [jup("A", "letsbonk.fun"), jup("C", "bags.fun", graduatedPool="P", graduatedAt=ISO), jup("Z", "pump.fun")]})
    assert f.poll_gecko(NOW) and set(f.coins) == {"A", "C"}
    assert f.poll_jupiter(NOW)
    s = {x["mint"]: x for x in f.states(NOW, 100.0)}
    assert s["A"]["pad"] == "bonk" and abs(s["A"]["price"] - 2e-7) < 1e-12 and s["A"]["tax"] == PAD_FEE and s["A"]["liquidity_usd"] == 12000
    assert s["C"]["complete"] and s["C"]["progress"] == 1.0 and "Z" not in s
    assert f.states(NOW + 500, 100.0) == []                                   # stale prices are not offered


def test_progress_and_transfer_fee():
    f = feed({"new_pools": {"data": [pool("A", "stonkfun")]},
              "tokens/multi": {"data": [{"attributes": {"address": "A", "launchpad_details": {"graduation_percentage": 61.5, "completed": False}}}]},
              "search": [jup("A", "stonkfun", tokenProgram="TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")]}, tax_fn=lambda m: 0.01)
    f.poll_gecko(NOW)
    assert f._poll_progress(NOW) and f.poll_jupiter(NOW)
    (s,) = f.states(NOW, 100.0)
    assert abs(s["progress"] - 0.615) < 1e-9 and abs(s["tax"] - PAD_FEE - 0.01) < 1e-12
    g = feed({"new_pools": {"data": [pool("A", "stonkfun")]},
              "search": [jup("A", "stonkfun", tokenProgram="TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")]})
    g.poll_gecko(NOW), g.poll_jupiter(NOW)
    assert g.states(NOW, 100.0)[0]["tax"] == PAD_FEE + UNKNOWN_TAX


def test_a_failing_api_is_noted_not_raised():
    f = feed({})
    assert f.poll_gecko(NOW) is False and f.status()["errors"] == 1


def test_trench_desk_buys_a_bags_coin_pays_the_fees_and_sells_it(tmp_path):
    class Pads:
        rows: list = []

        def hold(self, mints):
            self.held = list(mints)

        def states(self, now, sol_usd):
            return self.rows

        def status(self):
            return {"coins": {"bags": 1}}

    t, ctx, _, clock = desk(tmp_path)
    ctx.market.sol_usd = 100.0
    coin = {"mint": "BG", "symbol": "BAG", "name": "Bag", "pad": "bags", "creator": "d", "dev_sol": None, "is_mayhem": 0, "created_ts": 900.0,
            "age_s": 100.0, "price": 1e-7, "p0": 1e-7, "price_1m": None, "peak": 1e-7, "v_sol": None, "progress": 0.1, "complete": False,
            "graduated_ts": None, "vol_sol": 2.0, "vol_1m": 0.5, "trades": 9, "trades_1m": 1, "buys": 3, "sells": 1, "liquidity_usd": 20000.0,
            "supply": 1e9, "tax": 0.02}
    t.pads = Pads()
    t.pads.rows = [coin]
    run(t, clock, 1000.0)
    run(t, clock, 1006.0)
    (case, pos), = t.positions()
    assert pos.venue == "dex" and pos.meta["pad"] == "bags" and pos.entry_spot > 1e-7 and pos.meta["ref"] == 1e-7
    assert t.pads.held and ctx.market.get("BG").live_spot == 1e-7
    run(t, clock, 1012.0)
    assert not [o for o in t.orders if o["side"] == "sell"]                    # fees alone must not trip the stop
    t.pads.rows = [{**coin, "price": 4e-7}]
    run(t, clock, 1018.0)
    run(t, clock, 1024.0)
    assert not ctx.broker.positions and ctx.broker.closed[-1]["ret_net"] > 1.0
    assert t.summary()["pads"]["coins"] == {"bags": 1}


def test_a_launchpad_coin_with_an_empty_pool_is_never_bought(tmp_path):
    class Pads:
        def hold(self, mints):
            pass

        def states(self, now, sol_usd):
            return [{"mint": "E", "symbol": "E", "name": "E", "pad": "bonk", "creator": None, "dev_sol": None, "is_mayhem": 0,
                     "created_ts": 900.0, "age_s": 100.0, "price": 1e-7, "p0": 1e-7, "price_1m": None, "peak": 1e-7, "v_sol": None,
                     "progress": 0.1, "complete": False, "graduated_ts": None, "vol_sol": 0.0, "vol_1m": 0.0, "trades": 0, "trades_1m": 0,
                     "buys": 0, "sells": 0, "liquidity_usd": 0.0, "supply": 1e9, "tax": 0.01}]

        def status(self):
            return {"coins": {"bonk": 1}}

    t, ctx, _, clock = desk(tmp_path)
    ctx.market.sol_usd = 100.0
    t.pads = Pads()
    run(t, clock, 1000.0)
    assert not t.orders and not t.pending


def test_mayhem_launches_are_never_tracked(tmp_path):
    f = H.HeliusFeed("k" * 36, usage_path=tmp_path / "u.json")
    c = {"mint": "M", "bc": "B", "symbol": "X", "name": "X", "ts": NOW, "vt": H.STD_VT, "vs": H.STD_VS, "is_mayhem": 1, "creator": "d"}
    f._new_token(c, [], NOW)
    assert f.knows_mint("M") and not f.knows("B") and f.status()["mayhem_skipped"] == 1 and f.status()["launches_seen"] == 0
    ev = H.POOL_DISC + bytes(8 + 2 + 32) + bytes([1]) * 32 + _sol() + bytes(230)
    assert len(ev) > 333 and H.parse_pool_created(ev) is not None
    assert H.parse_pool_created(ev[:333] + b"\x01" + ev[334:]) is None


def _sol() -> bytes:
    n = 0
    for ch in "So11111111111111111111111111111111111111112":
        n = n * 58 + H._B58.index(ch)
    return n.to_bytes(32, "big")
