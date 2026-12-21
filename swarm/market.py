"""Market state: what the agents are allowed to know *right now*.

``TokenState`` holds per-token 60-second bars. In a historical replay the full arrays are preloaded but only the first
``n`` bars (those that have closed by the simulated clock) are ever exposed, so look-ahead is impossible by construction:
there is no API that returns a bar that has not closed yet. Live mode appends bars as the data providers deliver them.

Units: prices are SOL per token (pump.fun supply is 1e9, so market cap in SOL = price * 1e9).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

SUPPLY = 1e9
BAR_COLS = ("off", "trade_count", "buy_volume_sol", "sell_volume_sol", "price_open", "price_high", "price_low", "price_close",
            "curve", "mcap", "v_sol", "largest_buy_sol", "unique_wallets")


@dataclass
class TokenState:
    mint: str
    symbol: str
    name: str
    created_ts: float
    meta: dict = field(default_factory=dict)          # launch-time facts (creator history, dev buy, mayhem flag ...)
    cols: dict = field(default_factory=dict)          # column -> np.ndarray (full arrays in replay, grown in live)
    n: int = 0                                        # number of bars visible (closed) right now
    grad_ts: float | None = None                      # when migration was observed
    post: dict | None = None                          # post-graduation DEX snapshots (arrays; visibility is gated by the clock)
    dead: bool = False
    live_spot: float | None = None                    # live mode: latest pool price in SOL per token (fresher than the last closed bar)

    # ---- visible bars -------------------------------------------------------------------------
    def view(self, col: str) -> np.ndarray:
        a = self.cols.get(col)
        return a[: self.n] if a is not None else np.empty(0)

    def bars(self) -> dict[str, np.ndarray]:
        return {c: self.view(c) for c in self.cols}

    @property
    def last_close(self) -> float:
        return float(self.cols["price_close"][self.n - 1]) if self.n else float("nan")

    @property
    def last_end_ts(self) -> float:
        return self.created_ts + float(self.cols["off"][self.n - 1]) + 60.0 if self.n else self.created_ts

    @property
    def phase(self) -> str:
        return "dex" if self.grad_ts is not None else "curve"

    def age(self, now: float) -> float:
        return now - self.created_ts

    # ---- post-graduation snapshot access ------------------------------------------------------
    # ``post`` = {"sg": seconds since graduation (sorted), "price_usd": ..., "liquidity_usd": ...} (optional columns).
    # Snapshots are visible only up to ``now - grad_ts``; the default lookup is a step function (the latest snapshot at or before
    # now) so nothing after the clock can leak. ``interp=True`` reproduces the offline simulator's linear interpolation.
    def post_ratio(self, now: float, interp: bool = False) -> float:
        if self.grad_ts is None or not self.post:
            return 1.0
        sg, px = self.post["sg"], self.post["price_usd"]
        if len(sg) == 0 or px[0] <= 0:
            return 1.0
        dt = now - self.grad_ts
        if dt < sg[0]:
            return 1.0
        if interp:
            return float(np.interp(dt, sg, px) / px[0])
        i = int(np.searchsorted(sg, dt, side="right")) - 1
        return float(px[i] / px[0]) if np.isfinite(px[i]) else 1.0

    def mark_price(self, now: float | None = None, interp: bool = False) -> float:
        """Latest SOL-per-token price: the last curve close, scaled by the post-graduation price path once migrated (the DEX
        snapshots carry USD prices, so the move since the first post-graduation snapshot is applied to the last curve price;
        the same convention the offline simulator uses)."""
        if self.live_spot is not None and self.live_spot > 0:
            return self.live_spot
        p = self.last_close
        # the post-graduation move applies only once the curve bars have stopped (now is past the last closed bar)
        if self.grad_ts is not None and self.post and now is not None and now > self.last_end_ts + 1e-9:
            p = p * self.post_ratio(now, interp)
        return p

    def v_reserve(self, now: float | None = None) -> float:
        """Reserve depth (in SOL) that governs price impact: virtual SOL on the curve; after migration half the pool liquidity
        in USD (the broker converts with its SOL price) when snapshots carry it, else the last curve reserve."""
        v = self.view("v_sol")
        last = float(v[-1]) if len(v) and np.isfinite(v[-1]) and v[-1] > 1 else 30.0
        if self.grad_ts is not None and self.post and now is not None and "liquidity_usd" in self.post:
            sg, liq = self.post["sg"], self.post["liquidity_usd"]
            i = int(np.searchsorted(sg, now - self.grad_ts, side="right")) - 1
            if i >= 0 and np.isfinite(liq[i]) and liq[i] > 0:
                return float(liq[i] / 2.0)
        return last


class MarketState:
    def __init__(self):
        self.tokens: dict[str, TokenState] = {}
        self.sol_usd: float = 60.0

    def add(self, t: TokenState) -> None:
        self.tokens[t.mint] = t

    def get(self, mint: str) -> TokenState | None:
        return self.tokens.get(mint)

    def drop(self, mint: str) -> None:
        self.tokens.pop(mint, None)
