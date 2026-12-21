"""Historical replay source: serves the labelled launch corpus to the swarm one token at a time.

The corpus is the 4-day-per-block pump.fun launch dataset the models were trained on (see ml/docs). ``CorpusSource`` hands the
engine each token's full bar arrays, but the engine only ever *exposes* bars whose close time is not after the simulated clock
(``TokenState.n``), so agents cannot see the future. Ground truth (did it graduate?) is available only through ``truth()``, which
refuses to answer before the token is 75 minutes old.
"""
from __future__ import annotations

from dataclasses import dataclass

import duckdb
import numpy as np
import pandas as pd

from swarm.market import BAR_COLS, TokenState

META_FIELDS = ["creator_id", "creator_past_tokens", "creator_past_rugs", "initial_buy_sol", "dev_buy_pct", "initial_holder_count",
               "top1_pct", "top5_pct", "top10_pct", "initial_gini", "is_mayhem", "is_cashback", "launch_snipe_delta_sol"]
# fields measured AFTER launch that would leak the future into a decision at T (excluded from agent-visible meta)
LEAKY = {"top1_pct", "top5_pct", "top10_pct", "initial_gini", "initial_holder_count"}


@dataclass
class CorpusToken:
    state: TokenState
    grad: bool
    s2g: float | None
    split: str


class CorpusSource:
    def __init__(self, work: str = "/home/claude/data/work", hf: str = "/home/claude/data/hf", split: str = "test",
                 start: float | None = None, end: float | None = None, limit: int | None = None, seed: int = 0,
                 sample: float | None = None):
        self.work, self.hf, self.split = work, hf, split
        con = duckdb.connect(f"{work}/work.duckdb", read_only=True)
        tok = con.execute(f"SELECT * FROM tok WHERE split = '{split}' ORDER BY detected_at").fetchdf()
        # seconds since the epoch. NOT ``astype("int64") / 1e9``: pandas 3 stores datetimes with microsecond resolution, so that
        # expression is 1000x too small and squeezes the whole corpus into a few hours (found by a replay that "ended" after 85 minutes)
        tok["ts"] = (pd.to_datetime(tok["detected_at"], utc=True) - pd.Timestamp(0, tz="UTC")).dt.total_seconds()
        if start is not None:
            tok = tok[tok.ts >= start]
        if end is not None:
            tok = tok[tok.ts < end]
        if sample is not None and sample < 1.0:
            tok = tok.sample(frac=sample, random_state=seed).sort_values("ts")
        if limit is not None:
            tok = tok.head(limit)
        self.tok = tok.reset_index(drop=True)
        mints = self.tok["mint"].tolist()
        con.register("sel", pd.DataFrame({"mint": mints}))
        cols = ", ".join(c for c in BAR_COLS)
        bars = con.execute(f"SELECT b.mint, {cols} FROM bars b JOIN sel USING (mint) ORDER BY b.mint, off").fetchdf()
        self._bars = {m: g for m, g in bars.groupby("mint", sort=False)}
        grads = self.tok.loc[self.tok["grad"].fillna(False).astype(bool), "mint"].tolist()
        self._post = self._load_post(con, grads)
        self._idx = {m: i for i, m in enumerate(mints)}
        con.close()

    def _load_post(self, con, mints: list) -> dict:
        if not mints:
            return {}
        con.register("gm", pd.DataFrame({"mint": mints}))
        rows = con.execute(f"""SELECT p.mint, list(p.seconds_since_graduation ORDER BY p.seconds_since_graduation) AS sg,
                                      list(p.price_usd ORDER BY p.seconds_since_graduation) AS px,
                                      list(p.liquidity_usd ORDER BY p.seconds_since_graduation) AS liq
                               FROM '{self.hf}/postgard_snapshots.parquet' p JOIN gm USING (mint)
                               WHERE p.seconds_since_graduation <= 2700 AND p.price_usd > 0 GROUP BY p.mint""").fetchall()
        return {m: {"sg": np.asarray(a, float), "price_usd": np.asarray(b, float),
                    "liquidity_usd": np.asarray([np.nan if x is None else x for x in c], float)} for m, a, b, c in rows}

    # ---- iteration ------------------------------------------------------------------------------
    def __len__(self) -> int:
        return len(self.tok)

    @property
    def t0(self) -> float:
        return float(self.tok.ts.iloc[0]) if len(self.tok) else 0.0

    @property
    def t1(self) -> float:
        return float(self.tok.ts.iloc[-1]) if len(self.tok) else 0.0

    def tokens(self):
        """Yield ``CorpusToken`` in launch order."""
        for r in self.tok.itertuples(index=False):
            g = self._bars.get(r.mint)
            cols = {c: g[c].to_numpy(dtype=float) for c in BAR_COLS} if g is not None else {c: np.empty(0) for c in BAR_COLS}
            meta = {}
            for f in META_FIELDS:
                if f in LEAKY:
                    continue
                v = getattr(r, f, None)
                meta[f] = None if v is None or (isinstance(v, float) and v != v) else (int(v) if f in ("creator_id", "is_mayhem", "is_cashback") else float(v))
            grad = bool(r.grad) if r.grad == r.grad and r.grad is not None else False
            s2g = float(r.s2g) if r.s2g == r.s2g and r.s2g is not None else None
            t = TokenState(r.mint, r.symbol or "", r.name or "", float(r.ts), meta, cols, 0, None, self._post.get(r.mint))
            yield CorpusToken(t, grad, s2g, self.split)

    def truth_row(self, mint: str):
        i = self._idx.get(mint)
        if i is None:
            return None
        r = self.tok.iloc[i]
        grad = bool(r.grad) if r.grad == r.grad and r.grad is not None else False
        s2g = float(r.s2g) if r.s2g == r.s2g and r.s2g is not None else None
        return grad, s2g, float(r.ts)
