"""Live prices for Bonk (letsbonk.fun), StonkFun and Bags coins, from two public APIs. No key, no wallet, read-only.

* GeckoTerminal says which coins exist on each launchpad and how far along the bonding curve they are.
* Jupiter's token API prices up to 100 of them in one request (price, liquidity, buys/sells, graduation).

Both are polled slowly from a background thread, so the desk's own loop never waits on them. These launchpads are polled, not streamed:
a new coin can be noticed tens of seconds after launch, and prices are a few seconds old.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
import urllib.request
from collections import Counter, deque

from swarm import secrets

GT = "https://api.geckoterminal.com/api/v2/networks/solana"
JUP = "https://api.jup.ag/tokens/v2/search?query="
UA = {"User-Agent": "nightsniper-paper-desk", "Accept": "application/json"}
DEXES = {"letsbonk-fun": "bonk", "stonkfun": "stonkfun", "bags-fm": "bags"}          # GeckoTerminal dex id -> launchpad
JUP_PADS = {"letsbonk.fun": "bonk", "stonkfun": "stonkfun", "bags.fun": "bags"}      # Jupiter launchpad name -> launchpad
PAD_FEE = 0.01           # assumed launchpad / pool fee per side on top of the paper broker's own fee
UNKNOWN_TAX = 0.03       # a Token-2022 coin whose transfer fee could not be read: assume the highest StonkFun uses
GT_EVERY_S, JUP_EVERY_S = 12.0, 4.0
KEEP = 400


def _ts(iso) -> float | None:
    try:
        return dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _get(url: str):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


class LaunchpadFeed:
    def __init__(self, tax_fn=None, get_json=_get):
        self.tax_fn = tax_fn                  # mint -> transfer fee as a fraction, or None if it could not be read
        self._get = get_json
        self.coins: dict[str, dict] = {}
        self.stats: Counter = Counter()
        self.last_error: str | None = None
        self._lock = threading.RLock()
        self._hold: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._gt_turn = 0

    # ---- lifecycle ------------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="launchpads", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        gt_at = jup_at = 0.0
        while not self._stop.wait(0.5):
            now = time.time()
            if now >= gt_at:
                gt_at = now + GT_EVERY_S
                if not self.poll_gecko(now):
                    gt_at = now + 4 * GT_EVERY_S          # rate limited or down: back off
            if now >= jup_at:
                jup_at = now + JUP_EVERY_S
                if not self.poll_jupiter(now):
                    jup_at = now + 8 * JUP_EVERY_S

    def _try(self, url: str):
        try:
            return self._get(url)
        except Exception as e:  # noqa: BLE001 - a public API failing must never stop the desk
            self.stats["errors"] += 1
            self.last_error = secrets.scrub(f"{type(e).__name__}: {e}")[:120]
            return None

    # ---- GeckoTerminal: which coins exist, and how full the curve is -----------------------------
    def poll_gecko(self, now: float) -> bool:
        turn = self._gt_turn % 8
        self._gt_turn += 1
        if turn == 7:
            return self._poll_progress(now)
        dex = (None, "letsbonk-fun", None, "stonkfun", None, "bags-fm", None)[turn]
        d = self._try(f"{GT}/dexes/{dex}/pools" if dex else f"{GT}/new_pools?page=1")
        if d is None:
            return False
        for p in d.get("data") or ():
            try:
                a, rel = p["attributes"], p["relationships"]
                mint = rel["base_token"]["data"]["id"].split("_", 1)[1]
                pad = DEXES.get(rel["dex"]["data"]["id"])
                if pad is None:
                    continue
                m5 = (a.get("transactions") or {}).get("m5") or {}
                h1 = (a.get("transactions") or {}).get("h1") or {}
                vol = a.get("volume_usd") or {}
                born = _ts(a.get("pool_created_at"))
                with self._lock:
                    c = self.coins.get(mint)
                    if c is None:
                        sym = str(a.get("name") or "?").split(" / ")[0][:32]
                        c = self.coins[mint] = {"mint": mint, "pad": pad, "symbol": sym, "name": sym, "created_ts": born or now,
                                                "seen": now, "hist": deque(maxlen=64), "tax": None}
                        self.stats[f"found_{pad}"] += 1
                    elif born:
                        c["created_ts"] = min(c["created_ts"], born)       # a coin that moved pools keeps its first launch time
                    if not c.get("jup"):                                    # Jupiter's figures are fresher once it knows the coin
                        self._price(c, now, _f(a.get("base_token_price_usd")))
                        c.update(liquidity_usd=_f(a.get("reserve_in_usd")), buys=int(m5.get("buys") or 0), sells=int(m5.get("sells") or 0),
                                 vol5_usd=_f(vol.get("m5")), vol1h_usd=_f(vol.get("h1")),
                                 trades_1h=int(h1.get("buys") or 0) + int(h1.get("sells") or 0))
            except (KeyError, TypeError, ValueError, IndexError):
                continue
        self._trim(now)
        return True

    def _poll_progress(self, now: float) -> bool:
        with self._lock:
            open_ = [c for c in self.coins.values() if not c.get("complete")]
            open_.sort(key=lambda c: c.get("progress_t", 0.0))
            mints = [c["mint"] for c in open_[:30]]
        if not mints:
            return True
        d = self._try(f"{GT}/tokens/multi/" + ",".join(mints))
        if d is None:
            return False
        with self._lock:
            for m in mints:
                self.coins.get(m, {})["progress_t"] = now
            for t in d.get("data") or ():
                try:
                    a = t["attributes"]
                    c, lp = self.coins.get(a["address"]), a.get("launchpad_details")
                    if c is None:
                        continue
                    if a.get("name"):
                        c["name"] = str(a["name"])[:64]
                    if lp:
                        c["progress"] = min(max(_f(lp.get("graduation_percentage")) / 100.0, 0.0), 1.0)
                        if lp.get("completed"):
                            c["complete"] = True
                            c.setdefault("graduated_ts", _ts(lp.get("completed_at")) or now)
                except (KeyError, TypeError):
                    continue
        return True

    # ---- Jupiter: prices for up to 100 coins in one request --------------------------------------
    def _rank(self, c: dict, now: float) -> tuple:
        live = (c.get("buys", 0) + c.get("sells", 0)) > 0
        young = now - c["created_ts"] < 3600.0
        fresh_grad = c.get("graduated_ts") is not None and now - c["graduated_ts"] < 3600.0
        return (c["mint"] in self._hold, young or fresh_grad, live, c.get("progress", 0.0) if not c.get("complete") else 0.0, -c["seen"])

    def poll_jupiter(self, now: float) -> bool:
        with self._lock:
            coins = sorted(self.coins.values(), key=lambda c: self._rank(c, now), reverse=True)[:100]
            mints = [c["mint"] for c in coins]
            mints += [m for m in self._hold if m not in self.coins][: 100 - len(mints)]
        if not mints:
            return True
        d = self._try(JUP + ",".join(mints))
        if d is None:
            return False
        taxed = []
        with self._lock:
            for t in d:
                try:
                    mint, pad = t["id"], JUP_PADS.get(t.get("launchpad"))
                    c = self.coins.get(mint)
                    if c is None:
                        if pad is None:
                            continue
                        born = _ts((t.get("firstPool") or {}).get("createdAt")) or now        # held from before a restart
                        c = self.coins[mint] = {"mint": mint, "pad": pad, "created_ts": born, "seen": now, "hist": deque(maxlen=64), "tax": None}
                    s5, s1h = t.get("stats5m") or {}, t.get("stats1h") or {}
                    c.update(jup=True, symbol=str(t.get("symbol") or c.get("symbol") or "?")[:32], name=str(t.get("name") or c.get("name") or "")[:64],
                             creator=t.get("dev"), supply=_f(t.get("totalSupply")) or None, liquidity_usd=_f(t.get("liquidity")),
                             buys=int(s5.get("numBuys") or 0), sells=int(s5.get("numSells") or 0),
                             vol5_usd=_f(s5.get("buyVolume")) + _f(s5.get("sellVolume")),
                             vol1h_usd=_f(s1h.get("buyVolume")) + _f(s1h.get("sellVolume")),
                             trades_1h=int(s1h.get("numBuys") or 0) + int(s1h.get("numSells") or 0))
                    self._price(c, now, _f(t.get("usdPrice")))
                    if t.get("graduatedPool"):
                        c["complete"] = True
                        c["graduated_ts"] = _ts(t.get("graduatedAt")) or c.get("graduated_ts") or now
                    if c["tax"] is None:
                        if str(t.get("tokenProgram") or "").startswith("Tokenz"):     # Token-2022 may carry a transfer fee
                            taxed.append(mint)
                        else:
                            c["tax"] = 0.0
                except (KeyError, TypeError, ValueError):
                    continue
        for mint in taxed[:3]:                                  # a few per pass: each is one RPC read
            fee = self.tax_fn(mint) if self.tax_fn else None
            with self._lock:
                if mint in self.coins:
                    self.coins[mint]["tax"] = UNKNOWN_TAX if fee is None else min(max(float(fee), 0.0), 0.25)
        self.stats["priced"] += 1
        return True

    # ---- shared ----------------------------------------------------------------------------------
    @staticmethod
    def _price(c: dict, now: float, px: float) -> None:
        if px > 0:
            c["price_usd"], c["price_t"] = px, now
            c.setdefault("p0_usd", px)
            c["peak_usd"] = max(c.get("peak_usd", px), px)
            c["hist"].append((now, px))

    def _trim(self, now: float) -> None:
        with self._lock:
            if len(self.coins) <= KEEP:
                return
            keep = sorted(self.coins.values(), key=lambda c: self._rank(c, now), reverse=True)[:KEEP]
            self.coins = {c["mint"]: c for c in keep}

    def hold(self, mints) -> None:
        """Coins with an open paper position: keep pricing them whatever happens."""
        with self._lock:
            self._hold = set(mints)

    def states(self, now: float, sol_usd: float) -> list[dict]:
        out = []
        if not sol_usd:
            return out
        with self._lock:
            for c in self.coins.values():
                px = c.get("price_usd")
                if not px or now - c.get("price_t", 0.0) > 90.0 or c.get("tax") is None and c.get("jup"):
                    continue
                old = [p for t, p in c["hist"] if now - t >= 55.0]
                n5 = c.get("buys", 0) + c.get("sells", 0)
                out.append({
                    "mint": c["mint"], "symbol": c.get("symbol") or c["mint"][:6], "name": c.get("name") or "", "pad": c["pad"],
                    "creator": c.get("creator"), "dev_sol": None, "is_mayhem": 0, "created_ts": c["created_ts"],
                    "age_s": max(now - c["created_ts"], 0.0), "price": px / sol_usd, "p0": c.get("p0_usd", px) / sol_usd,
                    "price_1m": old[-1] / sol_usd if old else None, "peak": c.get("peak_usd", px) / sol_usd, "v_sol": None,
                    "progress": 1.0 if c.get("complete") else c.get("progress", 0.0), "complete": bool(c.get("complete")),
                    "graduated_ts": c.get("graduated_ts"), "vol_sol": c.get("vol1h_usd", 0.0) / sol_usd,
                    "vol_1m": c.get("vol5_usd", 0.0) / 5.0 / sol_usd, "trades": c.get("trades_1h", 0), "trades_1m": n5 / 5.0,
                    "buys": c.get("buys", 0), "sells": c.get("sells", 0), "liquidity_usd": c.get("liquidity_usd") or 0.0,
                    "supply": c.get("supply"), "tax": PAD_FEE + (c.get("tax") or 0.0)})
        return out

    def status(self) -> dict:
        with self._lock:
            n = Counter(c["pad"] for c in self.coins.values())
        return {"coins": dict(n), "errors": self.stats["errors"], "priced": self.stats["priced"], "last_error": self.last_error}
