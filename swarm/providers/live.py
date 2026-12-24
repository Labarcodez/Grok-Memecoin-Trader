"""Live market-data feed: three public, keyless APIs behind one small, polite, rate-limited client.

* GeckoTerminal  - discovery of new pump.fun pools, batched pool snapshots (trade counts, price, reserve), minute candles.
* DexScreener    - "did this token graduate?" (a PumpSwap pair exists) and the post-graduation price / liquidity.
* RugCheck       - contract risk summary used by S.E.N.T.I.N.E.L.

What these APIs can and cannot tell the desk (read this before trusting live numbers):
  - They are polled, not streamed. A token is seen some seconds to a minute after it was created, and candles are minute
    resolution. The desk therefore decides at "about T seconds of age", not at exactly T like the training data.
  - There is no creator history, dev-buy size, Mayhem flag or holder list here (the pump.fun trade stream has them; these APIs
    do not). Those fields are None in live mode and the models that need them are not used.
  - Free-tier limits (GeckoTerminal ~30 calls/min) are far below the ~36 launches/min the chain produces, so the loop screens
    every launch with one batched call and fetches candles only for launches with real trading activity (see LiveEngine).
Nothing here sends orders or needs a key.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

import pandas as pd

import swarm  # noqa: F401  (puts ml/ on sys.path)
from mememl.live.geckoterminal import SOL_MINT, GeckoTerminal

UA = {"Accept": "application/json", "User-Agent": "swarm-paper-desk/1.0 (research; paper trading only)"}
DEX_GRAD = {"pumpswap", "raydium", "raydium-cp", "meteora", "meteoradamm", "orca"}   # DexScreener dexId values for a migrated token


class _Limiter:
    def __init__(self, min_interval: float):
        self.min_interval, self.last = min_interval, 0.0

    def wait(self) -> None:
        w = self.min_interval - (time.time() - self.last)
        if w > 0:
            time.sleep(w)
        self.last = time.time()


def _get_json(url: str, lim: _Limiter, timeout: float = 20.0, retries: int = 3):
    for a in range(retries):
        lim.wait()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(min(30, 3 * (a + 1) ** 1.5))
                continue
            return None
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError):
            time.sleep(2 * (a + 1))
    return None


class LiveFeed:
    def __init__(self, gt_interval: float = 2.2):
        self.gt = GeckoTerminal(min_interval=gt_interval)
        self._dex, self._rug = _Limiter(0.35), _Limiter(0.6)
        self.errors = 0
        self.sol_usd: float | None = None

    @property
    def calls(self) -> dict:
        return {"geckoterminal": self.gt.calls}

    # ---- discovery ------------------------------------------------------------------------------
    def new_pump_pools(self, pages: int = 2) -> list[dict]:
        """Newest pools on the pump.fun bonding curve, with token name/symbol. One GeckoTerminal call per page (20 pools)."""
        out, sols = [], []
        for page in range(1, pages + 1):
            d = self.gt._get(f"/networks/solana/new_pools?page={page}&include=base_token")
            if not d:
                self.errors += 1
                continue
            names = {i["id"]: i["attributes"] for i in d.get("included", []) if i.get("type") == "token"}
            for p in d.get("data", []):
                try:
                    row = GeckoTerminal.parse_pool(p)
                except (KeyError, TypeError):
                    continue
                if row["sol_usd"]:
                    sols.append(row["sol_usd"])
                if row["dex"] != "pump-fun" or row["quote"] != SOL_MINT or not row["created_at"]:
                    continue
                tk = names.get("solana_" + row["token"], {})
                row["symbol"] = (tk.get("symbol") or (row["name"] or "").split(" / ")[0] or "?")[:32]
                row["token_name"] = (tk.get("name") or row["symbol"])[:64]
                row["created_ts"] = pd.Timestamp(row["created_at"]).timestamp()
                out.append(row)
        if sols:
            sols.sort()
            self.sol_usd = sols[len(sols) // 2]
        return out

    # ---- snapshots / candles --------------------------------------------------------------------
    def snapshots(self, pools: list[str]) -> dict[str, dict]:
        """pool -> {tx_m5, tx_h1, price_usd, reserve_usd, vol_h1_usd, dex}. One call per 30 pools."""
        out = {}
        for p in self.gt.pools_multi(pools):
            out[p["pool"]] = p
        return out

    def candles(self, pool: str) -> list[list[float]]:
        return self.gt.ohlcv_minute(pool)

    # ---- DexScreener: graduation and post-graduation price --------------------------------------
    def graduation(self, mints: list[str]) -> dict[str, dict]:
        """mint -> {grad: bool, pair_created_ts, price_usd, liquidity_usd}. 30 mints per call."""
        out = {}
        for i in range(0, len(mints), 30):
            chunk = mints[i:i + 30]
            d = _get_json("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(chunk), self._dex)
            if d is None:
                self.errors += 1
                continue
            for m in chunk:
                out[m] = {"grad": False, "pair_created_ts": None, "price_usd": None, "liquidity_usd": None}
            for pr in d:
                m = (pr.get("baseToken") or {}).get("address")
                if m not in out or str(pr.get("dexId", "")).lower() not in DEX_GRAD:
                    continue
                ts = (pr.get("pairCreatedAt") or 0) / 1000.0 or None
                cur = out[m]
                if not cur["grad"] or (ts and cur["pair_created_ts"] and ts < cur["pair_created_ts"]):
                    liq = (pr.get("liquidity") or {}).get("usd")
                    px = pr.get("priceUsd")
                    out[m] = {"grad": True, "pair_created_ts": ts, "price_usd": float(px) if px else None,
                              "liquidity_usd": float(liq) if liq else None}
        return out

    def dex_quotes(self, mints: list[str]) -> dict[str, dict]:
        """mint -> price, liquidity, 5-minute volume / buys / sells / price change of its deepest DEX pool. 30 mints per call."""
        out: dict[str, dict] = {}
        for i in range(0, len(mints), 30):
            chunk = set(mints[i:i + 30])
            d = _get_json("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(sorted(chunk)), self._dex, timeout=8, retries=1)
            for pr in d or ():
                try:
                    base = pr.get("baseToken") or {}
                    m, px = base.get("address"), float(pr.get("priceUsd") or 0.0)
                    liq = float((pr.get("liquidity") or {}).get("usd") or 0.0)
                    if m not in chunk or px <= 0 or str(pr.get("dexId", "")).lower() not in DEX_GRAD or (m in out and out[m]["liquidity_usd"] >= liq):
                        continue
                    tx = (pr.get("txns") or {}).get("m5") or {}
                    out[m] = {"price_usd": px, "liquidity_usd": liq, "symbol": str(base.get("symbol") or "")[:32], "name": str(base.get("name") or "")[:64],
                              "volume_5m_usd": float((pr.get("volume") or {}).get("m5") or 0.0), "buys_5m": int(tx.get("buys") or 0),
                              "sells_5m": int(tx.get("sells") or 0), "change_5m": float((pr.get("priceChange") or {}).get("m5") or 0.0)}
                except (TypeError, ValueError, AttributeError):
                    continue
        return out

    # ---- RugCheck ------------------------------------------------------------------------------
    def rugcheck(self, mint: str) -> dict | None:
        d = _get_json(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary", self._rug, timeout=15, retries=2)
        if d is None:
            return None
        return {"score": d.get("score_normalised", d.get("score")), "lp_locked_pct": d.get("lpLockedPct"),
                "risks": [{"name": r.get("name"), "level": r.get("level"), "description": (r.get("description") or "")[:120]}
                          for r in (d.get("risks") or [])][:12]}
