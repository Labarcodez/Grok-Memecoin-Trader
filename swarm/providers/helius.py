"""On-chain live feed through a Helius websocket: new pump.fun launches the moment they are confirmed, and every token's price,
trade count and volume straight from its bonding-curve account. No polling of rate-limited REST APIs for market data.

How it works (all read-only, nothing here can move funds):
  1. ``logsSubscribe`` on pump.fun's mint-authority account sees only token-creation transactions (~0.5 per second). Each carries an
     Anchor ``CreateEvent`` (name, symbol, mint, bonding curve, creator, initial reserves) and usually the creator's own buy.
  2. For every new standard-curve token the feed opens an ``accountSubscribe`` on its bonding-curve account (a 49-byte data slice:
     virtual / real reserves and the ``complete`` flag). Each confirmed trade changes that account, so every notification is one
     price point; |change in real SOL reserves| is that trade's SOL volume.
  3. Minute candles are cut from those points, ANCHORED ON THE EXACT LAUNCH SECOND like the training bars (the old GeckoTerminal path
     could only use wall-clock minutes, which made the live window ~30 s shorter than in training on average).
  4. Graduation (DexScreener), RugCheck and the SOL price keep their keyless public sources.

What it measures, honestly:
  * Price is exact (the curve is the price). Volume and trade counts are LOWER BOUNDS: a Solana RPC node emits one account
    notification per slot, so trades that land in the same ~0.4 s slot net out. Against GeckoTerminal on the same pools this was within
    ~6% for ordinary tokens and up to ~2x low for the very hottest ones. Training used gross volume, so volume-based features run a little
    low on hot tokens. This is a data-source difference, not a model improvement, and it does not create an edge.
  * Tape fields (unique wallets, largest buy, creator history) are still unavailable, exactly as before.
  * A token is watched for ``track_s`` seconds (420 by default, enough for the T=300 decision plus its tolerance); tokens that are
    still holding at least ``extend_min_sol`` SOL of real reserves are watched to 30 minutes (the exit simulator's horizon). Held
    positions are re-subscribed on demand. After a token's watch ends the candles are flat-filled, which is right for a token nobody
    trades and wrong for one that comes back to life.

Cost control (Helius meters websocket data, 2 credits per 0.1 MB; Free plan = 1,000,000 credits a month):
  * Streaming every pump.fun trade would cost ~27,000 credits an hour. This feed costs about 1,000 an hour (~24,000 a day).
  * A hard daily budget (HELIUS_DAILY_CREDITS, default 30,000) is enforced; the usage is persisted across restarts. When it is spent
    the feed stops and the desk falls back to the GeckoTerminal feed until the next UTC day.

The API key is read from the environment or a local git-ignored file (see swarm.secrets) and never appears in a message, state file,
log line or exception text: everything the feed records goes through ``secrets.scrub``.
"""
from __future__ import annotations

import base64
import json
import os
import re
import struct
import threading
import time
import urllib.request
from collections import Counter
from pathlib import Path

from mememl.live.geckoterminal import SOL_MINT
from swarm import secrets
from swarm.providers.live import UA, LiveFeed, _get_json, _Limiter

PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
MINT_AUTHORITY = "TSLvdd1pWpHVjahSpsvCXUbgwsL3JAcvokwaKt1eokM"          # signs only pump.fun token creations
CREATE_DISC = bytes.fromhex("1b72a94ddeeb6376")                           # Anchor event discriminators (8 bytes)
TRADE_DISC = bytes.fromhex("bddb7fd34ee661ee")
POOL_DISC = bytes.fromhex("b1310cd2a076a774")                              # PumpSwap CreatePoolEvent: a coin has migrated
MIGRATION_ACCOUNT = "39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg"           # signs pump.fun's migrations (~1 a minute)
CURVE_TOKENS = 793_100_000_000_000                                          # raw tokens the curve sells before it is full
STD_VT, STD_VS = 1_073_000_000_000_000, 30_000_000_000                    # standard initial virtual reserves (raw token units, lamports)
LAUNCH_GAP_S = 1.0          # trades in the launch second (the creator's own buy and bundled snipes) precede the training data's first bar
CREDITS_PER_MB = 20.0                                                     # 2 credits per 0.1 MB, uncompressed
WS_HOST = "mainnet.helius-rpc.com"
SLICE = {"offset": 0, "length": 49}                                       # discriminator + 5 u64 + complete flag
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BAD_TEXT = re.compile("[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\u200b-\u200f]")


# ---- binary codecs --------------------------------------------------------------------------------------------------
def b58encode(b: bytes) -> str:
    n, s = int.from_bytes(b, "big"), ""
    while n:
        n, r = divmod(n, 58)
        s = _B58[r] + s
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + s


def _rstr(b: bytes, o: int) -> tuple[str, int]:
    n = struct.unpack_from("<I", b, o)[0]
    if n > 400:
        raise ValueError("string too long")
    return b[o + 4:o + 4 + n].decode("utf8", "replace"), o + 4 + n


def _clean(s: str, n: int) -> str:
    return _BAD_TEXT.sub("", s).strip()[:n]


def parse_create(b: bytes) -> dict | None:
    """pump.fun CreateEvent -> dict, or None when the payload is not one / is malformed."""
    try:
        if b[:8] != CREATE_DISC:
            return None
        o = 8
        name, o = _rstr(b, o)
        sym, o = _rstr(b, o)
        _uri, o = _rstr(b, o)
        mint, bc = b58encode(b[o:o + 32]), b58encode(b[o + 32:o + 64])
        ts, vt, vs, rt, sup = struct.unpack_from("<qQQQQ", b, o + 128)
        # after those: token program (32 bytes), then the Mayhem-mode flag. Mayhem curves move their virtual SOL reserve, so their
        # prices are not comparable with a standard curve even though they start on the standard reserves.
        mayhem = int(b[o + 200] != 0) if len(b) > o + 200 else None
        creator = b58encode(b[o + 96:o + 128])
        return {"mint": mint, "bc": bc, "name": _clean(name, 64), "symbol": _clean(sym, 32), "ts": ts, "vt": vt, "vs": vs, "rt": rt, "supply": sup,
                "is_mayhem": mayhem, "creator": creator}
    except (struct.error, ValueError, IndexError):
        return None


def parse_trade(b: bytes) -> dict | None:
    """pump.fun TradeEvent -> dict (mint, sol, tokens, is_buy, ts and the reserves AFTER the trade), or None."""
    try:
        if b[:8] != TRADE_DISC:
            return None
        sol, tok, buy = struct.unpack_from("<QQB", b, 40)
        ts, vs, vt, rs, rt = struct.unpack_from("<qQQQQ", b, 89)
        return {"mint": b58encode(b[8:40]), "sol": sol, "tokens": tok, "buy": bool(buy), "ts": ts, "vs": vs, "vt": vt, "rs": rs, "rt": rt}
    except (struct.error, IndexError):
        return None


def parse_pool_created(b: bytes) -> str | None:
    """PumpSwap CreatePoolEvent -> the mint that was paired with SOL, or None."""
    if b[:8] != POOL_DISC or len(b) < 114 or b58encode(b[82:114]) != SOL_MINT:
        return None
    if len(b) > 333 and b[333]:            # the pool's Mayhem-mode flag: the desk does not look at those coins at all
        return None
    return b58encode(b[50:82])


def parse_curve(b: bytes) -> tuple[int, int, int, int, bool] | None:
    """Bonding-curve account data (first 49 bytes) -> (virtual_token, virtual_sol, real_token, real_sol, complete)."""
    try:
        vt, vs, rt, rs, _sup = struct.unpack_from("<QQQQQ", b, 8)
        return vt, vs, rt, rs, bool(b[48])
    except (struct.error, IndexError):
        return None


def price_sol(vs: int, vt: int) -> float:
    """SOL per whole token: (vs / 1e9 lamports) / (vt / 1e6 raw units)."""
    return vs / vt * 1e-3


# ---- state per token ------------------------------------------------------------------------------------------------
class _Tok:
    __slots__ = ("mint", "bc", "symbol", "name", "created_ts", "p0", "upd", "sid", "watch_until", "subscribed", "t_seen", "extended", "last_rs", "complete", "is_mayhem",
                 "creator", "dev_sol", "vol", "buys", "sells", "peak")

    def __init__(self, c: dict, created_ts: float, t_seen: float, track_s: float):
        self.mint, self.bc, self.symbol, self.name = c["mint"], c["bc"], c["symbol"] or "?", c["name"] or c["symbol"] or "?"
        self.created_ts, self.t_seen = created_ts, t_seen
        self.p0 = price_sol(c["vs"], c["vt"])
        self.is_mayhem = c.get("is_mayhem")
        self.creator = c.get("creator")
        self.dev_sol, self.vol, self.buys, self.sells, self.peak = 0.0, 0.0, 0, 0, self.p0
        self.upd: list[tuple] = []                  # (t, virtual_sol, virtual_token, real_sol, complete), in arrival order
        self.sid: int | None = None
        self.subscribed = False
        self.watch_until = created_ts + track_s
        self.extended = False
        self.last_rs = 0
        self.complete = False


class HeliusFeed:
    exact_bars = True
    mode_label = "Helius on-chain"

    def __init__(self, key: str, usage_path: str | Path | None = None, daily_credits: float | None = None, track_s: float | None = None,
                 extend_min_sol: float | None = None, now_fn=time.time):
        self._key = key
        secrets.register(key)
        self._now = now_fn
        self.daily_budget = float(daily_credits if daily_credits is not None else os.environ.get("HELIUS_DAILY_CREDITS", 30000))
        self.track_s = float(track_s if track_s is not None else os.environ.get("HELIUS_TRACK_SECONDS", 420))
        self.extend_min_sol = float(extend_min_sol if extend_min_sol is not None else os.environ.get("HELIUS_EXTEND_MIN_SOL", 5.0))
        self.usage_path = Path(usage_path) if usage_path else None
        self.sol_usd: float | None = None
        self.errors = 0
        self.last_error = ""
        self.stats = Counter()
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._by_mint: dict[str, _Tok] = {}
        self._by_bc: dict[str, _Tok] = {}
        self._sid: dict[int, str] = {}
        self._req: dict[int, tuple] = {}
        self._rid = 0
        self._ignored: set[str] = set()
        self._mayhem: set[str] = set()
        self._pending: list[dict] = []
        self._migrated: list[str] = []
        self._ws = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.connected = False
        self.exhausted = False
        self.last_msg_t = 0.0
        self.last_healthy_at = now_fn()
        self._last_hk = 0.0
        self._last_save = 0.0
        self._last_sol = 0.0
        self._dex = _Limiter(0.4)
        self._day, self._credits_base = self._utc_day(), 0.0
        self._ws_bytes, self._rpc_calls, self._connects = 0, 0, 0
        self._load_usage()

    # ---- credits ----------------------------------------------------------------------------------------------------
    def _utc_day(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(self._now()))

    def _load_usage(self) -> None:
        if self.usage_path and self.usage_path.exists():
            try:
                u = json.loads(self.usage_path.read_text())
                if u.get("day") == self._day:
                    self._credits_base = float(u.get("credits", 0.0))
            except (OSError, ValueError, TypeError):
                pass

    def _save_usage(self) -> None:
        if not self.usage_path:
            return
        try:
            self.usage_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.usage_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"day": self._day, "credits": round(self.credits_today, 1), "budget": self.daily_budget}))
            os.replace(tmp, self.usage_path)
        except OSError:
            pass
        self._last_save = self._now()

    @property
    def credits_today(self) -> float:
        return self._credits_base + self._ws_bytes / 1e6 * CREDITS_PER_MB + self._rpc_calls + self._connects

    def _roll_day(self) -> None:
        d = self._utc_day()
        if d != self._day:
            self._day, self._credits_base = d, 0.0
            self._ws_bytes = self._rpc_calls = self._connects = 0
            self.exhausted = False
            self._save_usage()

    def _check_budget(self) -> bool:
        if self.credits_today >= self.daily_budget and not self.exhausted:
            self.exhausted = True
            self.stats["budget_stops"] += 1
            self._note(f"daily credit budget of {self.daily_budget:,.0f} reached; the desk is using the GeckoTerminal feed until 00:00 UTC")
            self._save_usage()
            self._close_ws()
        return self.exhausted

    # ---- errors never contain the key --------------------------------------------------------------------------------
    def _note(self, msg) -> None:
        self.last_error = secrets.scrub(msg)[:240]

    def _err(self, e) -> None:
        self.errors += 1
        self._note(f"{type(e).__name__}: {e}")

    # ---- lifecycle ---------------------------------------------------------------------------------------------------
    def tick(self) -> None:
        """Called by the desk once per discovery pass: starts / restarts the stream and tracks how long it has been down."""
        self.ensure_running()
        if self.healthy:
            self.last_healthy_at = self._now()

    def down_s(self) -> float:
        """Seconds since the stream was last healthy (0 while it is)."""
        return 0.0 if self.healthy else self._now() - self.last_healthy_at

    def ensure_running(self) -> None:
        self._roll_day()
        if self.exhausted or self._stop.is_set():
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="helius-ws", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._close_ws()
        self._save_usage()

    def _close_ws(self) -> None:
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass

    @property
    def healthy(self) -> bool:
        return bool(self.connected and not self.exhausted and self._now() - self.last_msg_t < 30.0 and self.sol_usd)

    def _run(self) -> None:
        try:
            import websocket
        except ImportError:
            self._note("the websocket-client package is missing (pip install websocket-client)")
            self._stop.set()
            return
        backoff = 1.0
        while not self._stop.is_set():
            self._roll_day()
            if self._check_budget():
                return
            t0 = time.time()
            self._connects += 1
            app = websocket.WebSocketApp(f"wss://{WS_HOST}/?api-key={self._key}", on_open=self._on_open, on_message=self._on_message,
                                         on_error=lambda _w, e: self._err(e), on_close=self._on_close)
            self._ws = app
            kw = {}
            px = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
            if px:
                from urllib.parse import urlparse
                u = urlparse(px)
                if u.hostname:
                    kw = {"http_proxy_host": u.hostname, "http_proxy_port": u.port, "proxy_type": "http"}
            try:
                app.run_forever(ping_interval=20, ping_timeout=10, **kw)
            except Exception as e:  # noqa: BLE001
                self._err(e)
            self.connected = False
            if self._stop.is_set() or self.exhausted:
                return
            self.stats["reconnects"] += 1
            backoff = 1.0 if time.time() - t0 > 60 else min(30.0, backoff * 2)
            self._stop.wait(backoff)

    def _on_open(self, _ws) -> None:
        self.connected = True
        self.last_msg_t = self._now()
        with self._lock:
            self._sid.clear()
            self._req.clear()
            for t in self._by_mint.values():
                t.sid, t.subscribed = None, False
        self._rpc("logsSubscribe", [{"mentions": [MINT_AUTHORITY]}, {"commitment": "confirmed"}], ("logs", None))
        self._rpc("logsSubscribe", [{"mentions": [MIGRATION_ACCOUNT]}, {"commitment": "confirmed"}], ("logs", None))
        now = self._now()
        with self._lock:
            for t in self._by_mint.values():
                if now < t.watch_until:
                    self._subscribe(t)

    def _on_close(self, _ws, *_a) -> None:
        self.connected = False

    def _on_message(self, _ws, raw) -> None:
        try:
            self.handle(raw)
        except Exception as e:  # noqa: BLE001 - one bad payload must not stop the stream
            self._err(e)

    # ---- sending -----------------------------------------------------------------------------------------------------
    def _send(self, obj: dict) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            with self._send_lock:
                ws.send(json.dumps(obj))
        except Exception as e:  # noqa: BLE001 - a dropped socket is handled by the reconnect loop; here it is only counted
            self._err(e)

    def _rpc(self, method: str, params: list, tag: tuple) -> None:
        with self._lock:
            self._rid += 1
            rid = self._rid
            self._req[rid] = tag
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})

    def _subscribe(self, t: _Tok) -> None:
        t.subscribed = True
        self._rpc("accountSubscribe", [t.bc, {"encoding": "base64", "commitment": "confirmed", "dataSlice": SLICE}], ("acct", t.mint))

    def _unsubscribe(self, t: _Tok) -> None:
        sid, t.subscribed = t.sid, False
        if sid is not None:
            self._sid.pop(sid, None)
            t.sid = None
            self._rpc("accountUnsubscribe", [sid], ("unsub", t.mint))

    # ---- message handling (websocket thread; also called directly by the tests) ----------------------------------------
    def handle(self, raw) -> None:
        now = self._now()
        self._ws_bytes += len(raw)
        self.last_msg_t = now
        self.stats["msgs"] += 1
        if self._check_budget():
            return
        d = json.loads(raw)
        if "id" in d and "method" not in d:
            self._on_response(d)
        else:
            m = d.get("method")
            if m == "logsNotification":
                self._on_logs(d, now)
            elif m == "accountNotification":
                self._on_account(d, now)
        if now - self._last_hk >= 1.0:
            self._last_hk = now
            self._housekeep(now)

    def _on_response(self, d: dict) -> None:
        tag = self._req.pop(d["id"], None)
        if "error" in d:
            self.stats["rpc_errors"] += 1
            self._note(f"rpc error {str(d['error'])[:160]}")
            if tag and tag[0] == "acct":
                t = self._by_mint.get(tag[1])
                if t:
                    t.subscribed = False
            return
        if tag and tag[0] == "acct":
            with self._lock:
                t = self._by_mint.get(tag[1])
                if t:
                    t.sid = d["result"]
                    self._sid[d["result"]] = t.mint

    def _on_logs(self, d: dict, now: float) -> None:
        v = d["params"]["result"]["value"]
        if v.get("err") is not None:
            return
        events = []
        for line in v.get("logs") or ():
            if line.startswith("Program data: "):
                try:
                    events.append(base64.b64decode(line[14:], validate=True))
                except ValueError:
                    self.stats["truncated_logs"] += 1
        for mint in filter(None, (parse_pool_created(e) for e in events)):
            with self._lock:
                self._migrated.append(mint)
            self.stats["migrations_seen"] += 1
        creates = [c for c in (parse_create(e) for e in events) if c]
        if not creates:
            return
        trades = [t for t in (parse_trade(e) for e in events) if t]
        for c in creates:
            self._new_token(c, [t for t in trades if t["mint"] == c["mint"]], now)

    def _new_token(self, c: dict, dev_trades: list[dict], now: float) -> None:
        mint = c["mint"]
        if mint in self._by_mint or mint in self._ignored or mint in self._mayhem:
            return
        if c.get("is_mayhem") == 1:                            # dropped here: no subscription, no scanning, no trading
            if len(self._mayhem) > 50000:
                self._mayhem.clear()
            self._mayhem.add(mint)
            self.stats["mayhem_skipped"] += 1
            return
        self.stats["creates_seen"] += 1
        if (c["vt"], c["vs"]) != (STD_VT, STD_VS) or c["vt"] <= 0 or c["vs"] <= 0:
            self._ignored.add(mint)
            self.stats["nonstandard_curve"] += 1               # not the standard 30 SOL / 1.073B curve: the models were not trained on it
            return
        ts = float(c["ts"])
        if abs(now - ts) > 20.0:                                # a badly wrong local clock would break every age: trust the receipt time
            ts = now
            self.stats["clock_skew_fallback"] += 1
        t = _Tok(c, ts, now, self.track_s)
        for tr in dev_trades:
            if tr["vt"] > 0 and tr["vs"] > 0:
                t.upd.append((ts, tr["vs"], tr["vt"], tr["rs"], False))
                t.last_rs = tr["rs"]
                if tr["buy"]:
                    t.dev_sol += tr["sol"] / 1e9
                t.peak = max(t.peak, price_sol(tr["vs"], tr["vt"]))
        with self._lock:
            self._by_mint[mint], self._by_bc[t.bc] = t, t
            self._pending.append({"mint": mint})
        if self.connected:
            self._subscribe(t)

    def _on_account(self, d: dict, now: float) -> None:
        r = d["params"]["result"]
        sid = d["params"]["subscription"]
        mint = self._sid.get(sid)
        t = self._by_mint.get(mint) if mint else None
        if t is None:
            return
        cur = parse_curve(base64.b64decode(r["value"]["data"][0]))
        if cur is None:
            return
        vt, vs, _rt, rs, complete = cur
        if vt <= 0 or vs <= 0:                                # migrated: the reserves are emptied, there is no price here
            t.complete = t.complete or complete
            return
        with self._lock:
            if t.upd and t.upd[-1][1:4] == (vs, vt, rs):
                return
            t.upd.append((now, vs, vt, rs, complete))
            delta = rs - t.last_rs                                  # real SOL in the curve: up = buys, down = sells
            t.vol += abs(delta) / 1e9
            t.buys += delta > 0
            t.sells += delta < 0
            t.peak = max(t.peak, price_sol(vs, vt))
            t.last_rs, t.complete = rs, complete
        self.stats["acct_updates"] += 1

    def _housekeep(self, now: float) -> None:
        with self._lock:
            drop = []
            for t in self._by_mint.values():
                if t.subscribed and now >= t.watch_until:
                    if not t.extended and now - t.created_ts < 1800.0 and t.last_rs / 1e9 >= self.extend_min_sol and not t.complete:
                        t.extended, t.watch_until = True, t.created_ts + 1800.0     # alive: keep watching to the 30-minute horizon
                    elif now - t.created_ts < 3 * 3600.0 and t.last_rs / 1e9 >= 30.0 and not t.complete:
                        t.watch_until = now + 600.0                                 # close to migrating: worth watching for hours
                    else:
                        self._unsubscribe(t)
                if now - t.created_ts > 5400.0 and not t.subscribed:
                    drop.append(t)
            for t in drop:
                self._by_mint.pop(t.mint, None)
                self._by_bc.pop(t.bc, None)
            if len(self._ignored) > 20000:
                self._ignored.clear()
        if now - self._last_save > 30.0:
            self._save_usage()

    # ---- LiveFeed interface (main thread) ------------------------------------------------------------------------------
    def refresh_sol(self) -> None:
        now = time.time()
        if self.sol_usd and now - self._last_sol < 60.0:
            return
        self._last_sol = now
        d = _get_json("https://api.dexscreener.com/tokens/v1/solana/" + SOL_MINT, self._dex, timeout=10, retries=2)
        best = None
        for p in d or ():
            try:
                liq = float((p.get("liquidity") or {}).get("usd") or 0.0)
                px = float(p.get("priceUsd") or 0.0)
            except (TypeError, ValueError):
                continue
            if px > 0 and (best is None or liq > best[0]):
                best = (liq, px)
        if best:
            self.sol_usd = best[1]
        else:
            self.errors += 1

    def new_pump_pools(self, pages: int = 2) -> list[dict]:
        self.refresh_sol()
        if not self.sol_usd:
            return []
        with self._lock:
            mints, self._pending = [p["mint"] for p in self._pending], []
            toks = [self._by_mint[m] for m in mints if m in self._by_mint]
        return [{"token": t.mint, "pool": t.bc, "symbol": t.symbol, "token_name": t.name, "created_ts": float(t.created_ts),
                 "dex": "pump-fun", "quote": SOL_MINT, "exact_bars": True, "sol_usd": self.sol_usd, "is_mayhem": t.is_mayhem} for t in toks]

    def knows(self, pool: str) -> bool:
        return pool in self._by_bc

    def knows_mint(self, mint: str) -> bool:
        return mint in self._by_mint or mint in self._mayhem

    def exact_anchor(self, pool: str) -> bool:
        return pool in self._by_bc

    def watch(self, pool: str, until: float) -> None:
        """Keep a token's curve subscribed until ``until`` (a paper test needs its bars past the normal watch window)."""
        with self._lock:
            t = self._by_bc.get(pool)
            if t is not None:
                t.watch_until = max(t.watch_until, until)

    def keep(self, mints) -> None:
        """Coins with an open paper position: stay subscribed for as long as they are held, however old they are."""
        wanted, now = set(mints), self._now()
        with self._lock:
            held = [t for t in self._by_mint.values() if t.mint in wanted]
        for t in held:
            t.watch_until = max(t.watch_until, now + 120.0)
            if not t.subscribed and self.connected:
                self._resubscribe(t, now)

    def _want(self, t: _Tok, now: float) -> None:
        """A held / pending position needs live data past the normal watch window: re-subscribe and take the current state once."""
        if now - t.created_ts > 1800.0 + 600.0:
            return
        t.watch_until = max(t.watch_until, now + 900.0)
        if not t.subscribed and self.connected:
            self._resubscribe(t, now)

    def _resubscribe(self, t: _Tok, now: float) -> None:
        st = self._rpc_state(t.bc)
        if st:
            with self._lock:
                if st[0] > 0 and st[1] > 0:
                    t.upd.append((now, st[1], st[0], st[3], st[4]))
                    t.last_rs = st[3]
                t.complete = st[4]                            # a migrated curve reads all zeros: keep the last real price
        self._subscribe(t)

    def mint_transfer_fee(self, mint: str) -> float | None:
        """Token-2022 transfer fee as a fraction (0 if none), or None if it could not be read. One RPC credit."""
        if self.exhausted:
            return None
        self._rpc_calls += 1
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getAccountInfo", "params": [mint, {"encoding": "jsonParsed"}]}).encode()
        req = urllib.request.Request(f"https://{WS_HOST}/?api-key={self._key}", data=body, headers={**UA, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                info = json.load(r)["result"]["value"]["data"]["parsed"]["info"]
            for x in info.get("extensions") or ():
                if x.get("extension") == "transferFeeConfig":
                    return float(x["state"]["newerTransferFee"]["transferFeeBasisPoints"]) / 1e4
            return 0.0
        except Exception as e:  # noqa: BLE001
            self._err(e)
            return None

    def _rpc_state(self, bc: str):
        self._rpc_calls += 1
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
                           "params": [bc, {"encoding": "base64", "commitment": "confirmed", "dataSlice": SLICE}]}).encode()
        req = urllib.request.Request(f"https://{WS_HOST}/?api-key={self._key}", data=body, headers={**UA, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                v = (json.load(r).get("result") or {}).get("value")
            return parse_curve(base64.b64decode(v["data"][0])) if v else None
        except Exception as e:  # noqa: BLE001
            self._err(e)
            return None

    def snapshots(self, pools: list[str]) -> dict[str, dict]:
        """pool -> {tx_m5, tx_h1, price_usd, reserve_usd, vol_h1_usd, dex, pool}. In-memory; costs nothing."""
        sol = self.sol_usd
        now = self._now()
        out = {}
        if not sol:
            return out
        for pool in pools:
            t = self._by_bc.get(pool)
            if t is None:
                continue
            if now - t.created_ts > self.track_s - 20.0:        # a request this late is for a held / pending position
                self._want(t, now)
            with self._lock:
                upd = list(t.upd)
            if not upd:
                px, rs, comp = t.p0, 0, False
            else:
                _, vs, vt, rs, comp = upd[-1]
                px = price_sol(vs, vt)
            tx5 = sum(1 for u in upd if u[0] >= now - 300.0)
            tx1 = sum(1 for u in upd if u[0] >= now - 3600.0)
            vol, prev = 0.0, 0
            for u in upd:
                vol += abs(u[3] - prev) / 1e9
                prev = u[3]
            out[pool] = {"pool": pool, "tx_m5": tx5, "tx_h1": tx1, "price_usd": px * sol, "reserve_usd": rs / 1e9 * sol,
                         "vol_h1_usd": vol * sol, "dex": "pumpswap" if comp else "pump-fun"}
        return out

    def candles(self, pool: str) -> list[list[float]]:
        """Minute candles ANCHORED ON THE LAUNCH SECOND: [ts, o, h, l, c, volume_usd] with ts = created_ts + 60k. The open is the previous
        close; the volume is the sum of |change in real SOL reserves| over the notifications in the bar.

        Like the training bars, bar 0 starts at the first trade after ``LAUNCH_GAP_S``: what happened in the launch second only sets
        the reserves to measure from. Counting it (the launch price as the open, the creator's buy as volume) made live first-minute
        returns, ranges and volume far larger than anything the models were trained on."""
        t, sol = self._by_bc.get(pool), self.sol_usd
        if t is None or not sol:
            return []
        with self._lock:
            upd = list(t.upd)
        bars: dict[int, list[float]] = {}
        prev_p, prev_rs = t.p0, 0
        for ts, vs, vt, rs, _c in upd:
            k = max(0, int((ts - t.created_ts) // 60))
            p = price_sol(vs, vt)
            if ts - t.created_ts < LAUNCH_GAP_S:
                prev_p, prev_rs = p, rs
                continue
            b = bars.get(k)
            if b is None:
                o = prev_p if bars else p
                b = bars[k] = [o, o, o, o, 0.0]
            b[1], b[2], b[3] = max(b[1], p), min(b[2], p), p
            b[4] += abs(rs - prev_rs) / 1e9
            prev_p, prev_rs = p, rs
        if not bars and upd:                          # nothing traded after the launch second: one flat, empty bar
            bars[0] = [prev_p, prev_p, prev_p, prev_p, 0.0]
        return [[float(t.created_ts + 60 * k), o * sol, h * sol, lo * sol, c * sol, v * sol] for k, (o, h, lo, c, v) in sorted(bars.items())]

    def migrations(self) -> list[str]:
        """Mints that have migrated since the last call."""
        with self._lock:
            out, self._migrated = self._migrated, []
        return out

    def states(self) -> list[dict]:
        """Every watched token as it stands now (from memory, costs nothing)."""
        now = self._now()
        out = []
        with self._lock:
            for t in self._by_mint.values():
                if not t.subscribed and now - t.created_ts > 1800.0:
                    continue
                price, v_sol, progress = t.p0, STD_VS / 1e9, 0.0
                if t.upd:
                    _, vs, vt, _rs, _c = t.upd[-1]
                    price, v_sol = price_sol(vs, vt), vs / 1e9
                    progress = min(max((STD_VT - vt) / CURVE_TOKENS, 0.0), 1.0)
                price_1m, vol_1m, n_1m, later = t.p0, 0.0, 0, None
                for u in reversed(t.upd):
                    if later is not None:
                        vol_1m += abs(later[3] - u[3]) / 1e9
                        n_1m += 1
                    if u[0] < now - 60.0:
                        price_1m = price_sol(u[1], u[2])
                        break
                    later = u
                out.append({"mint": t.mint, "symbol": t.symbol, "name": t.name, "creator": t.creator, "dev_sol": t.dev_sol,
                            "is_mayhem": t.is_mayhem, "created_ts": t.created_ts, "age_s": now - t.created_ts, "price": price,
                            "p0": t.p0, "price_1m": price_1m, "peak": t.peak, "v_sol": v_sol, "progress": progress,
                            "complete": t.complete, "t_upd": t.upd[-1][0] if t.upd else None, "watched": t.subscribed, "vol_sol": t.vol, "vol_1m": vol_1m, "trades": len(t.upd), "trades_1m": n_1m,
                            "buys": t.buys, "sells": t.sells})
        return out

    # ---- reporting ---------------------------------------------------------------------------------------------------------
    def status(self) -> dict:
        with self._lock:
            subs = sum(1 for t in self._by_mint.values() if t.subscribed)
            n = len(self._by_mint)
        return {"source": "helius", "connected": self.connected, "healthy": self.healthy, "tracked": n, "subscribed": subs,
                "credits_today": round(self.credits_today), "daily_budget": round(self.daily_budget),
                "launches_seen": self.stats["creates_seen"], "mayhem_skipped": self.stats["mayhem_skipped"], "acct_updates": self.stats["acct_updates"],
                "reconnects": self.stats["reconnects"], "nonstandard_curve": self.stats["nonstandard_curve"],
                "budget_stopped": self.exhausted, "last_error": secrets.scrub(self.last_error) or None}


class FallbackFeed:
    """Helius first, the keyless GeckoTerminal feed whenever Helius is down, out of budget or does not know a pool. Both use the same pool
    ids (a pump.fun pool IS the bonding-curve address), so a token discovered on one feed can still be looked up on the other."""

    def __init__(self, primary: HeliusFeed, fallback: LiveFeed):
        self.primary, self.fallback = primary, fallback
        self.exact_bars = True
        self._fallback_candles = 0

    @property
    def sol_usd(self):
        return self.primary.sol_usd or self.fallback.sol_usd

    @property
    def errors(self) -> int:
        return self.primary.errors + self.fallback.errors

    @property
    def calls(self) -> dict:
        return {**self.fallback.calls, "helius_credits_today": round(self.primary.credits_today)}

    @property
    def mode_label(self) -> str:
        return self.primary.mode_label if self.primary.healthy else "GeckoTerminal (Helius down)"

    def begin_step(self) -> None:
        self._fallback_candles = 0

    GRACE_S = 20.0           # how long Helius may be down (or still starting) before GeckoTerminal discovery takes over

    def _use_gecko(self) -> bool:
        return self.primary.exhausted or self.primary.down_s() > self.GRACE_S

    def discover_interval(self, default: float) -> float:
        return default if self._use_gecko() else 2.0

    def watch(self, pool: str, until: float) -> None:
        self.primary.watch(pool, until)

    def states(self) -> list[dict]:
        return self.primary.states()

    def keep(self, mints) -> None:
        self.primary.keep(mints)

    def migrations(self) -> list[str]:
        return self.primary.migrations()

    def candle_budget(self, default: int) -> int:
        return max(default, 200) if self.primary.healthy else default

    def new_pump_pools(self, pages: int = 2) -> list[dict]:
        self.primary.tick()
        rows = self.primary.new_pump_pools(pages)
        if self._use_gecko():
            rows = rows + [r for r in self.fallback.new_pump_pools(pages) if not self.primary.knows_mint(r["token"])
                           # GeckoTerminal has no Mayhem flag, but those coins have twice the usual supply
                           and not (r.get("fdv_usd") and r.get("price_usd") and r["fdv_usd"] / r["price_usd"] > 1.5e9)]
        return rows

    def exact_anchor(self, pool: str) -> bool:
        return self.primary.exact_anchor(pool)

    def snapshots(self, pools: list[str]) -> dict[str, dict]:
        mine = [p for p in pools if self.primary.knows(p)]
        rest = [p for p in pools if not self.primary.knows(p)]
        out = self.primary.snapshots(mine) if mine else {}
        if rest:
            out.update(self.fallback.snapshots(rest))
        return out

    def candles(self, pool: str) -> list[list[float]]:
        if self.primary.knows(pool):
            return self.primary.candles(pool)
        self._fallback_candles += 1
        if self.primary.healthy and self._fallback_candles > 6:      # a restart left pools only GeckoTerminal knows: do not stall the pass
            return []
        return self.fallback.candles(pool)

    def graduation(self, mints):
        return self.fallback.graduation(mints)

    def rugcheck(self, mint):
        return self.fallback.rugcheck(mint)

    def status(self) -> dict:
        return {**self.primary.status(), "mode": "helius" if self.primary.healthy else "gecko-fallback"}

    def close(self) -> None:
        self.primary.close()
