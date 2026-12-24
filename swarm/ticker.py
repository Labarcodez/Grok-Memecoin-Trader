"""Live prices for the dashboard: ``data/prices.json``, rewritten every second.

The desk's own pass takes seconds (longer right after a start), and ``state.json`` is written once per pass. The price feeds run in
their own threads, so this thread reads what they hold right now - the pump.fun curve stream, the other launchpads and the pool
quotes of migrated coins - and marks the open paper positions on it. It only reads; it never trades and asks no API for anything.
"""
from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from pathlib import Path

from swarm import secrets
from swarm.fsutil import replace_retry
from swarm.market import SUPPLY

COLS = ("mint", "symbol", "pad", "stage", "price_usd", "mcap_usd", "chg_1m", "curve", "changed_t", "born_t", "case")
NEW_S, NEW_PAD_S, ALMOST = 600.0, 1800.0, 0.60      # how the trench panel names the stages
FORGET_S = 3600.0
QUOTE_OLD_S = 120.0     # a pool quote that is no longer being refreshed


class PriceTicker:
    def __init__(self, ctx, feed, trenches, path: Path, every: float = 1.0, clock=time.time):
        self.ctx, self.feed, self.trenches = ctx, feed, trenches
        self.path, self.every, self._now = Path(path), every, clock
        self.hist: dict[str, deque] = {}          # mint -> (time, price) kept each time the price moves
        self.changed: dict[str, float] = {}       # mint -> when its price last moved
        self.listed: dict[str, float] = {}        # mint -> when it was last in the list
        self.errors = 0
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="price-ticker", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            try:
                self.write()
            except Exception as e:  # noqa: BLE001 - a price list must never stop the desk; the next second tries again
                self.errors += 1
                self.last_error = secrets.scrub(f"{type(e).__name__}: {e}")[:120]

    # ---- one snapshot ----------------------------------------------------------------------------
    def _coins(self, now: float, sol: float) -> dict[str, dict]:
        """mint -> what the feeds hold right now (price in SOL)."""
        out: dict[str, dict] = {}
        states = list(self.feed.states()) if hasattr(self.feed, "states") else []
        tr = self.trenches
        if tr is not None and tr.pads is not None:
            states += tr.pads.states(now, sol)
        for s in states:
            if s.get("is_mayhem") == 1 or not s.get("watched", True):     # a price nobody is updating is not a live price
                continue
            pad, progress = s.get("pad"), s.get("progress") or 0.0
            stage = ("migrated" if s.get("complete") else "almost" if progress >= ALMOST
                     else "new" if s["age_s"] < (NEW_PAD_S if pad else NEW_S) else "older")
            out[s["mint"]] = {"symbol": s.get("symbol"), "pad": pad, "stage": stage, "price": s["price"], "supply": s.get("supply"),
                              "curve": 100.0 * progress, "born": s.get("created_ts"), "moved": s.get("t_upd")}
        if tr is not None and sol > 0:
            quotes, migrated = dict(tr.quotes), dict(tr.migrated)
            held = {p.mint for p in list(self.ctx.broker.positions.values())}
            for mint, q in quotes.items():
                if mint not in migrated or not q.get("price_usd") or (now - q.get("t", now) > QUOTE_OLD_S and mint not in held):
                    continue
                c = out.setdefault(mint, {"symbol": q.get("symbol"), "pad": None, "born": None, "moved": None, "supply": None})
                c.update(stage="migrated", price=q["price_usd"] / sol, curve=100.0)
        return out

    def _positions(self, coins: dict, sol: float) -> tuple[dict, float]:
        """case -> the position marked at the price now (the same liquidation-free mark as the rest of the dashboard)."""
        br, out, open_value = self.ctx.broker, {}, 0.0
        for case, p in list(br.positions.items()):
            c = coins.get(p.mint)
            if c is None:                                     # no feed holds it this second: the desk's own last price
                tok = self.ctx.market.get(p.mint)
                price = tok.mark_price(self.ctx.now()) if tok and (tok.n or tok.live_spot) else p.entry_spot
                c = coins[p.mint] = {"symbol": p.symbol, "pad": (p.meta or {}).get("pad"), "stage": "older", "price": price,
                                     "supply": None, "curve": None, "born": None, "moved": None}
            c["case"] = case
            value = br.mark(p, c["price"])
            open_value += value
            pnl = p.realized_usd + value - p.cost_usd
            out[case] = {"mint": p.mint, "price": c["price"], "mcap_usd": round(c["price"] * (c.get("supply") or SUPPLY) * sol),
                         "value_usd": round(value, 2), "pnl_usd": round(pnl, 2), "pnl_pct": round(pnl / p.cost_usd, 4) if p.cost_usd else 0.0}
        return out, open_value

    def _row(self, mint: str, c: dict, now: float, sol: float) -> list | None:
        price = c.get("price")
        if not price or not math.isfinite(price) or price <= 0:
            return None
        h = self.hist.get(mint)
        if h is None:
            h = self.hist[mint] = deque(maxlen=240)
            self.changed[mint] = c.get("moved") or now
            h.append((now, price))
        elif h[-1][1] != price:
            self.changed[mint] = now
            h.append((now, price))
        self.listed[mint] = now
        then = next((p for t, p in reversed(h) if t <= now - 60.0), None)       # the price that stood a minute ago
        return [mint, str(c.get("symbol") or mint[:6])[:32], c.get("pad"), c["stage"], price * sol,
                round(price * (c.get("supply") or SUPPLY) * sol), round(price / then - 1.0, 4) if then else None,
                None if c.get("curve") is None else round(c["curve"]), round(self.changed[mint], 1),
                None if not c.get("born") else round(c["born"]), c.get("case")]

    def snapshot(self) -> dict:
        now, br = self._now(), self.ctx.broker
        sol = float(self.ctx.market.sol_usd or 0.0)
        coins = self._coins(now, sol)
        positions, open_value = self._positions(coins, sol)
        rows = [r for r in (self._row(m, c, now, sol) for m, c in coins.items()) if r is not None]
        for m in [m for m, t in self.listed.items() if now - t > FORGET_S]:
            for d in (self.hist, self.changed, self.listed):
                d.pop(m, None)
        equity = br.cash + open_value
        return {"t": round(now, 2), "sol_usd": sol, "cols": list(COLS), "rows": rows, "positions": positions,
                "balance": {"equity_usd": round(equity, 2), "start_usd": br.start_usd, "pnl_usd": round(equity - br.start_usd, 2),
                            "multiple": round(equity / br.start_usd, 4) if br.start_usd else 0.0, "n_open": len(positions)}}

    def write(self) -> None:
        text = json.dumps(self.snapshot(), separators=(",", ":"), default=float, allow_nan=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(secrets.scrub_json_text(text))
        replace_retry(tmp, self.path, tries=3, delay=0.05)
