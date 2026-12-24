"""The Helius on-chain feed on synthetic websocket messages: no network, no key worth anything. Covers the binary decoders, candle
cutting on the exact launch second, the credit budget, key scrubbing, the fallback routing and a full desk decision on chain bars."""
import base64
import json
import struct
import time
from types import SimpleNamespace

import pytest

from swarm import secrets
from swarm.providers import helius as H

KEY = "0123456789abcdef-test-key-not-real"
MINT = bytes(range(1, 33))
BC = bytes(range(101, 133))
USER = bytes(range(201, 233))


def create_event(mint=MINT, bc=BC, name="Test Coin", symbol="TST", ts=1_800_000_000, vt=H.STD_VT, vs=H.STD_VS, mayhem=False):
    b = H.CREATE_DISC
    for s in (name, symbol, "https://example.invalid/x.json"):
        e = s.encode()
        b += struct.pack("<I", len(e)) + e
    b += mint + bc + USER + USER + struct.pack("<qQQQQ", ts, vt, vs, 793_100_000_000_000, 1_000_000_000_000_000)
    return b + USER + bytes([mayhem, 0]) + b"\0" * 20          # token program, Mayhem flag, cashback flag, padding


def trade_event(mint=MINT, sol=1_000_000_000, tok=10_000_000_000, buy=True, ts=1_800_000_000, vs=31_000_000_000, vt=1_040_000_000_000_000, rs=1_000_000_000):
    b = bytearray(H.TRADE_DISC + mint)
    b += struct.pack("<QQB", sol, tok, 1 if buy else 0) + USER + struct.pack("<qQQQQ", ts, vs, vt, rs, 760_000_000_000_000)
    return bytes(b) + b"\0" * 30


def curve(vt, vs, rt=700_000_000_000_000, rs=0, complete=False):
    return b"\0" * 8 + struct.pack("<QQQQQ", vt, vs, rt, rs, 1_000_000_000_000_000) + bytes([1 if complete else 0])


def logs_msg(events, err=None, extra=()):
    lines = ["Program 6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P invoke [1]"]
    lines += ["Program data: " + base64.b64encode(e).decode() for e in events] + list(extra)
    return json.dumps({"jsonrpc": "2.0", "method": "logsNotification", "params": {"subscription": 1, "result": {"context": {"slot": 1}, "value": {
        "signature": "x", "err": err, "logs": lines}}}})


def acct_msg(sid, data):
    return json.dumps({"jsonrpc": "2.0", "method": "accountNotification", "params": {"subscription": sid, "result": {
        "context": {"slot": 2}, "value": {"lamports": 1, "owner": "x", "data": [base64.b64encode(data).decode(), "base64"], "space": 49}}}})


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def feed(tmp_path):
    clk = Clock(1_800_000_001.0)
    f = H.HeliusFeed(KEY, usage_path=tmp_path / "u.json", daily_credits=1000, now_fn=clk)
    f.clk = clk
    f.sent = []
    f._send = lambda obj: f.sent.append(obj)          # capture instead of sending
    f.connected, f.sol_usd, f._last_sol = True, 60.0, time.time()
    f._stop.set()                                      # never start the real websocket thread in a test
    return f


def acked_token(f, **kw):
    f.handle(logs_msg([create_event(**kw), trade_event(ts=kw.get("ts", 1_800_000_000))]))
    sub = [m for m in f.sent if m["method"] == "accountSubscribe"][-1]
    f.handle(json.dumps({"jsonrpc": "2.0", "id": sub["id"], "result": 77}))
    return sub


def test_decoders():
    assert H.b58encode(bytes(32)) == "1" * 32
    c = H.parse_create(create_event())
    assert (c["name"], c["symbol"], c["ts"], c["vt"], c["vs"]) == ("Test Coin", "TST", 1_800_000_000, H.STD_VT, H.STD_VS)
    assert c["mint"] == H.b58encode(MINT) and c["bc"] == H.b58encode(BC)
    t = H.parse_trade(trade_event())
    assert (t["sol"], t["buy"], t["vs"], t["rs"]) == (1_000_000_000, True, 31_000_000_000, 1_000_000_000) and t["mint"] == c["mint"]
    assert H.parse_curve(curve(1_000, 2_000, rs=5, complete=True)) == (1_000, 2_000, 700_000_000_000_000, 5, True)
    assert H.parse_create(b"junk") is None and H.parse_trade(b"") is None and H.parse_curve(b"\0" * 10) is None
    assert H.price_sol(H.STD_VS, H.STD_VT) == pytest.approx(2.796e-8, rel=1e-3)      # the launch price of every standard pump.fun token


def test_mayhem_flag_is_read_from_the_launch_event(feed):
    """Mayhem launches start on the standard reserves, so only the flag tells them apart; the feed drops them on it."""
    assert H.parse_create(create_event())["is_mayhem"] == 0 and H.parse_create(create_event(mayhem=True))["is_mayhem"] == 1
    assert H.parse_create(create_event(mayhem=True)[:-30])["is_mayhem"] is None           # truncated payload: unknown, not "no"
    feed.handle(logs_msg([create_event(mayhem=True)]))     # Mayhem: not tracked, not subscribed, never offered
    assert feed.new_pump_pools() == [] and not [m for m in feed.sent if m["method"] == "accountSubscribe"]


def test_launch_is_discovered_and_curve_subscribed(feed):
    sub = acked_token(feed)
    assert sub["params"][0] == H.b58encode(BC) and sub["params"][1]["dataSlice"] == H.SLICE and sub["params"][1]["commitment"] == "confirmed"
    rows = feed.new_pump_pools()
    assert len(rows) == 1 and rows[0]["token"] == H.b58encode(MINT) and rows[0]["pool"] == H.b58encode(BC)
    assert rows[0]["symbol"] == "TST" and rows[0]["exact_bars"] and rows[0]["created_ts"] == 1_800_000_000.0 and rows[0]["dex"] == "pump-fun"
    assert feed.new_pump_pools() == []                                   # each launch is handed over once
    assert feed.knows(rows[0]["pool"]) and feed.exact_anchor(rows[0]["pool"]) and not feed.knows("elsewhere")


def test_ignores_failed_nonstandard_and_truncated(feed):
    feed.handle(logs_msg([create_event()], err={"InstructionError": [0, "Custom"]}))
    assert feed.new_pump_pools() == []
    odd = bytes(range(50, 82))
    feed.handle(logs_msg([create_event(mint=odd, vt=H.STD_VT * 2)], extra=["Program data: AAA"]))
    assert feed.new_pump_pools() == [] and feed.stats["nonstandard_curve"] == 1 and feed.stats["truncated_logs"] == 1


def test_candles_are_cut_on_the_launch_second_with_gross_volume(feed):
    acked_token(feed)
    pool = H.b58encode(BC)
    assert [row[5] for row in feed.candles(pool)] == [0.0]                               # only the creator's buy so far: flat, no volume
    # (seconds after launch, virtual SOL, virtual tokens, real SOL lamports)
    for dt, vs, vt, rs in [(10, 31_500_000_000, 1_020_000_000_000_000, 1_500_000_000), (40, 31_200_000_000, 1_030_000_000_000_000, 1_200_000_000),
                           (70, 33_000_000_000, 975_000_000_000_000, 3_000_000_000)]:
        feed.clk.t = 1_800_000_000 + dt
        feed.handle(acct_msg(77, curve(vt, vs, rs=rs)))
    c = feed.candles(pool)
    assert [row[0] for row in c] == [1_800_000_000.0, 1_800_000_060.0]                   # ts = launch + 60 k, not a wall-clock minute
    sol = 60.0
    # bar 0 starts after the launch second, as in training: the creator's buy (to 1.0 SOL) is the starting point, then +0.5 and -0.3
    first = H.price_sol(31_500_000_000, 1_020_000_000_000_000)
    assert c[0][5] == pytest.approx(0.8 * sol) and c[0][1] == pytest.approx(first * sol)
    assert c[0][2] >= c[0][4] and c[0][3] <= c[0][1] and c[0][2] == pytest.approx(H.price_sol(31_500_000_000, 1_020_000_000_000_000) * sol)
    assert c[1][1] == pytest.approx(c[0][4]) and c[1][5] == pytest.approx(1.8 * sol)     # open = previous close; |3.0 - 1.2| SOL
    snap = feed.snapshots([pool])[pool]
    assert snap["tx_m5"] == 4 and snap["tx_h1"] == 4 and snap["dex"] == "pump-fun"      # dev buy + 3 notifications
    assert snap["price_usd"] == pytest.approx(H.price_sol(33_000_000_000, 975_000_000_000_000) * sol)
    feed.clk.t += 1
    feed.handle(acct_msg(77, curve(900_000_000_000_000, 36_000_000_000, rs=6_000_000_000, complete=True)))
    assert feed.snapshots([pool])[pool]["dex"] == "pumpswap"                              # a completed curve has migrated
    assert feed.candles("unknown") == []


def test_watch_window_unsubscribes_dead_tokens_and_extends_live_ones(feed):
    acked_token(feed)
    pool = H.b58encode(BC)
    feed.clk.t = 1_800_000_000 + feed.track_s + 1
    feed._housekeep(feed.clk.t)
    assert any(m["method"] == "accountUnsubscribe" and m["params"] == [77] for m in feed.sent) and not feed._by_bc[pool].subscribed
    # a token holding >= extend_min_sol of real reserves is watched on to the 30-minute horizon
    other = bytes(range(60, 92))
    feed.clk.t = 1_800_000_000
    feed.handle(logs_msg([create_event(mint=other, bc=bytes(range(150, 182)))]))
    t2 = feed._by_mint[H.b58encode(other)]
    t2.subscribed, t2.last_rs = True, int(6e9)
    feed.clk.t = 1_800_000_000 + feed.track_s + 1
    feed._housekeep(feed.clk.t)
    assert t2.subscribed and t2.extended and t2.watch_until == 1_800_000_000 + 1800


def test_late_snapshot_request_resubscribes_a_held_pool(feed, monkeypatch):
    acked_token(feed)
    pool = H.b58encode(BC)
    feed.clk.t = 1_800_000_000 + feed.track_s + 1
    feed._housekeep(feed.clk.t)
    monkeypatch.setattr(feed, "_rpc_state", lambda bc: (1_000_000_000_000_000, 40_000_000_000, 0, 9_000_000_000, False))
    n = len([m for m in feed.sent if m["method"] == "accountSubscribe"])
    snap = feed.snapshots([pool])[pool]
    assert len([m for m in feed.sent if m["method"] == "accountSubscribe"]) == n + 1
    assert snap["price_usd"] == pytest.approx(H.price_sol(40_000_000_000, 1_000_000_000_000_000) * 60.0)


def test_budget_is_enforced_persisted_and_resets_next_day(feed, tmp_path):
    acked_token(feed)
    feed.daily_budget = 5.0
    big = acct_msg(77, curve(1_000_000_000_000_000, 31_000_000_000, rs=1))
    pad = " " * 300_000                                                  # 0.3 MB -> 6 credits
    feed.handle(big[:-1] + pad + "}")
    assert feed.exhausted and not feed.healthy and feed.stats["budget_stops"] == 1
    saved = json.loads((tmp_path / "u.json").read_text())
    assert saved["credits"] >= 5
    again = H.HeliusFeed(KEY, usage_path=tmp_path / "u.json", daily_credits=5, now_fn=feed.clk)
    again._stop.set()
    assert again.credits_today >= 5 and again._check_budget()            # a restart does not reset the day's spend
    feed.clk.t += 86_400
    feed._roll_day()
    assert not feed.exhausted and feed.credits_today < 1


def test_key_never_reaches_errors_status_or_the_state_file(feed, tmp_path):
    feed._err(RuntimeError(f"Handshake failed for wss://mainnet.helius-rpc.com/?api-key={KEY} (401)"))
    assert KEY not in feed.last_error and "api-key=***" in feed.last_error and KEY not in json.dumps(feed.status())
    assert secrets.scrub(f"https://x/?foo=1&api-key={KEY}&bar=2") == "https://x/?foo=1&api-key=***&bar=2"
    assert secrets.scrub(f"leaked {KEY} here") == "leaked *** here"
    from swarm.desk import build_desk
    ctx = build_desk(mode="live", data_dir=tmp_path, sol_usd=60.0)
    ctx.flags["probe"] = f"wss://h/?api-key={KEY}"
    jarvis = ctx.agents["J.A.R.V.I.S"]
    jarvis.feed_status_fn = feed.status
    out = jarvis.write(tmp_path / "state.json")
    text = out.read_text()
    assert KEY not in text and json.loads(text)["meta"]["feed"]["source"] == "helius"


def test_key_loading_from_env_and_local_files(tmp_path, monkeypatch):
    for v in ("HELIUS_API_KEY", "HELIUS_RPC_URL", "HELIUS_WS_URL"):
        monkeypatch.delenv(v, raising=False)
    assert secrets.helius_key() is None
    monkeypatch.setenv("HELIUS_WS_URL", f"wss://mainnet.helius-rpc.com/?api-key={KEY}")
    assert secrets.helius_key() == KEY
    monkeypatch.delenv("HELIUS_WS_URL")
    (tmp_path / "helius.env").write_text(f"# comment\nHELIUS_API_KEY={KEY}\n")
    monkeypatch.chdir(tmp_path)
    assert str((tmp_path / "helius.env").resolve()) in secrets.load_local_env()
    assert secrets.helius_key() == KEY


class FakeGecko:
    """Stands in for the keyless feed: nothing here touches the network."""
    sol_usd = 59.0
    errors = 0
    calls = {"geckoterminal": 0}

    def __init__(self):
        self.asked = []

    def new_pump_pools(self, pages=2):
        return []

    def snapshots(self, pools):
        self.asked += list(pools)
        return {}

    def candles(self, pool):
        return []

    def graduation(self, mints):
        return {m: {"grad": False, "pair_created_ts": None, "price_usd": None, "liquidity_usd": None} for m in mints}

    def rugcheck(self, mint):
        return None


def test_fallback_routing_and_grace(feed):
    acked_token(feed)
    gk = FakeGecko()
    fb = H.FallbackFeed(feed, gk)
    pool = H.b58encode(BC)
    feed.clk.t = 1_800_000_001
    feed.last_msg_t = feed.clk.t
    fb.begin_step()
    assert fb.candle_budget(5) == 200 and fb.discover_interval(25.0) == 2.0
    assert [r["pool"] for r in fb.new_pump_pools()] == [pool]
    fb.snapshots([pool, "someone-elses-pool"])
    assert gk.asked == ["someone-elses-pool"] and fb.exact_anchor(pool) and not fb.exact_anchor("x")
    feed.clk.t += 25                                                     # a 25 s silence is still "healthy" (launches arrive ~every 2 s, but be patient)
    assert feed.healthy and not fb._use_gecko()
    feed.clk.t += 60                                                     # 85 s of silence: down for longer than the grace period
    assert not feed.healthy
    assert fb._use_gecko() and fb.discover_interval(25.0) == 25.0 and fb.candle_budget(5) == 5 and "GeckoTerminal" in fb.mode_label
    feed.exhausted = True
    assert fb.status()["mode"] == "gecko-fallback" and fb.status()["budget_stopped"]


def test_desk_decides_on_chain_bars(feed, tmp_path):
    """A launch seen on-chain 130 s ago goes through discovery, the trade-count screen, exact-anchored bars and F.R.I.D.A.Y's wake-up."""
    from swarm.desk import BAR_ORDER, build_desk
    from swarm.live import LiveEngine
    real = time.time()
    created = int(real) - 130
    ctx = build_desk(mode="live", data_dir=tmp_path, sol_usd=60.0, log_bus=True)
    ctx.raise_errors = True
    feed._send = lambda obj: feed.sent.append(obj)
    feed.clk.t = created + 1.0
    feed.handle(logs_msg([create_event(ts=created), trade_event(ts=created, rs=1_000_000_000)]))
    sub = [m for m in feed.sent if m["method"] == "accountSubscribe"][-1]
    feed.handle(json.dumps({"jsonrpc": "2.0", "id": sub["id"], "result": 77}))
    vs, vt, rs = 31_000_000_000, 1_040_000_000_000_000, 1_000_000_000
    for dt in (8, 15, 30, 45, 62, 80, 95, 110):                          # a token with steady two-way trading through the first two bars
        feed.clk.t = created + dt
        vs += 400_000_000 if dt % 2 else -150_000_000
        vt -= 3_000_000_000_000
        rs += 400_000_000 if dt % 2 else -150_000_000
        feed.handle(acct_msg(77, curve(vt, vs, rs=rs)))
    feed.clk.t = real
    feed.last_msg_t = real
    feed.last_healthy_at = real
    fb = H.FallbackFeed(feed, FakeGecko())
    eng = LiveEngine(ctx, fb, BAR_ORDER, max_ohlcv_per_step=5)
    eng.step()
    mint = H.b58encode(MINT)
    tok = ctx.market.get(mint)
    assert tok is not None and mint in eng.anchored and tok.created_ts == created           # anchored on the launch second, not its minute
    assert eng.stats["decisions_prepared"] == 1 and ctx.funnel["new_pairs"] >= 1
    assert list(tok.cols["off"][:2]) == [0.0, 60.0] and tok.n == 2                          # bars 0 and 1 are closed at T=120
    assert tok.meta["trades_by_T"] >= 5 and ctx.funnel["rejected_inactive"] == 0
    assert eng.stats["step_errors"] == 0, eng.stats.get("last_error")


def test_a_held_coin_stays_subscribed(feed):
    """``keep`` is how an open paper position goes on getting live prices past the normal watch window."""
    with feed._lock:
        t = SimpleNamespace(mint="M", subscribed=True, watch_until=0.0)
        feed._by_mint["M"] = t
    feed.keep(["M", "unknown"])
    assert t.watch_until > feed._now()


def test_a_migrated_coin_cannot_stop_the_desk(feed, monkeypatch):
    """A migrated curve reads all zeros. Re-reading a held one stored those zeros as a price, and every later pass then divided by zero."""
    acked_token(feed)
    pool, mint = H.b58encode(BC), H.b58encode(MINT)
    feed.clk.t = 1_800_000_000 + feed.track_s + 1
    feed._housekeep(feed.clk.t)
    monkeypatch.setattr(feed, "_rpc_state", lambda bc: (0, 0, 0, 0, True))
    for _ in range(2):
        feed.keep([mint])                                    # held: re-subscribes and takes the current state once
        assert feed.snapshots([pool])[pool]["price_usd"] > 0 and feed.candles(pool)
        (row,) = feed.states()
        assert row["complete"] and row["price"] > 0          # the last real price, flagged as migrated


def test_one_failing_part_does_not_stop_the_selling(tmp_path, monkeypatch):
    from swarm.desk import BAR_ORDER, build_desk
    from swarm.live import LiveEngine
    ctx = build_desk(mode="live", data_dir=tmp_path, sol_usd=60.0)
    eng = LiveEngine(ctx, FakeGecko(), BAR_ORDER)
    ran = []
    eng.trenches = SimpleNamespace(step=lambda now: ran.append(now))

    def broken(now):
        raise ZeroDivisionError(f"division by zero near ?api-key={KEY}")

    monkeypatch.setattr(eng, "_manage", broken)
    eng.error_log = tmp_path / "errors.log"
    eng.step()
    eng.step()
    assert len(ran) == 2 and eng.stats["step_errors"] == 2 and eng.stats["last_error"].startswith("positions: ZeroDivisionError")
    log = (tmp_path / "errors.log").read_text()
    assert "Traceback" in log and log.count(" positions\n") == 1 and KEY not in log and KEY not in eng.stats["last_error"]
