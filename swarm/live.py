"""Live paper-trading loop. Same agents, same policy, same bus as the historical replay; only the clock and the data source differ.

One ``step()`` is one pass (about every 20-30 s on the polled GeckoTerminal feed, about every 4 s on the Helius on-chain feed, whose data is in memory):

  1. discover   new pump.fun pools (GeckoTerminal, or Helius creation events) -> a TokenState per launch, announced to every agent
  2. prepare    for each (token, decision age T) that has come due: one batched snapshot call screens trade counts for ALL due
                tokens; launches with >= min_trades get minute candles, but only up to a per-step API budget, chosen UNIFORMLY AT
                RANDOM among the eligible (never by activity rank, so the live sample stays representative for calibration)
                -> F.R.I.D.A.Y wakes and the conversation starts (scores, safety, tape, narrative, risk, red team, order)
  3. manage     open positions: refresh candles + latest pool price, feed new closed bars to M.E.R.C.U.R.Y, detect migration
  4. settle     A.P.O.L.L.O fills orders that reached their latency time at the latest pool price
  5. learn      launches 75 min old are labelled (DexScreener: did a PumpSwap pair appear?) and E.V.O.L.V.E / A.T.L.A.S run
  6. publish    J.A.R.V.I.S writes data/state.json for the dashboard; a checkpoint lets the loop resume after a restart

Everything is PAPER. There is no wallet, key or order endpoint anywhere in this file.
"""
from __future__ import annotations

import heapq
import itertools
import time
import traceback
import zlib
from collections import Counter

import numpy as np

import swarm  # noqa: F401
from mememl.live import features as LF
from swarm import secrets
from swarm.agents.evolve import SAMPLE_EVERY, SHADOW_MIN_P
from swarm.market import BAR_COLS, TokenState

DECISION_TOLERANCE_S = 90.0          # same tolerance F.R.I.D.A.Y applies: a wake-up later than T + 90 s is skipped, not scored
MAX_DISCOVERY_AGE_S = 240.0          # a pool first seen older than this is no longer a fresh launch for the T=120/300 models
BAR_HORIZON_S = 1800.0               # the corpus (and the exit simulator) only have the first 30 minutes of bars


class LiveEngine:
    def __init__(self, ctx, feed, order: list[str], max_ohlcv_per_step: int = 5, max_label_fetch_per_step: int = 6,
                 discover_pages: int = 2, discover_every_s: float = 25.0):
        assert ctx.mode == "live"
        self.ctx, self.feed, self.order = ctx, feed, order
        self.base_ohlcv, self.base_label_fetch = max_ohlcv_per_step, max_label_fetch_per_step
        self.max_ohlcv, self.max_label_fetch = max_ohlcv_per_step, max_label_fetch_per_step
        self.pages, self.discover_every = discover_pages, discover_every_s
        self.curve_map = LF.load_curve_map()
        self.heap: list = []
        self.shadow = None                          # optional forward paper test (swarm/shadow.py); never touches the desk
        self.trenches = None                        # optional three-stage paper trader (swarm/trenches.py)
        self.seq = itertools.count()
        self.pool_of: dict[str, str] = {}           # mint -> pool address
        self.exact_ts: dict[str, float] = {}        # mint -> exact creation time (bars are anchored on the minute before it)
        self.anchored: set[str] = set()             # mints whose bars are anchored on the exact launch second (on-chain feed)
        self.prepped: set[tuple[str, int]] = set()
        self.deferred: set[tuple[str, int]] = set()
        self.grad_cache: dict[str, tuple] = {}      # mint -> (grad, s2g)
        self.grad_checked: dict[str, float] = {}    # mint -> last DexScreener check (held positions)
        self._last_discover = 0.0
        self.stats = Counter()
        self.error_log, self._logged = None, None        # where tracebacks go (set by the caller), the last one written
        ctx.schedule = self.schedule
        ctx._truth_fn = self._truth_fn

    # ---- scheduling (used by agents for their own timers) --------------------------------------------
    def schedule(self, t: float, fn) -> None:
        heapq.heappush(self.heap, (max(t, self.ctx.now()), next(self.seq), fn))

    def _run_timers(self, now: float) -> None:
        while self.heap and self.heap[0][0] <= now:
            _, _, fn = heapq.heappop(self.heap)
            fn()
            self.ctx.bus.drain()

    @property
    def everyone(self):
        return list(self.ctx.agents.values())

    def _ordered(self):
        return [self.ctx.agents[n] for n in self.order if n in self.ctx.agents]

    # ---- one polling pass ------------------------------------------------------------------------
    def step(self) -> dict:
        ctx = self.ctx
        now = ctx.now()
        t0 = time.time()
        self.stats["steps"] += 1
        feed = self.feed
        if hasattr(feed, "begin_step"):
            feed.begin_step()
        if hasattr(feed, "candle_budget"):                 # an on-chain feed serves candles from memory: no API budget to ration
            self.max_ohlcv = feed.candle_budget(self.base_ohlcv)
            self.max_label_fetch = feed.candle_budget(self.base_label_fetch) if self.max_ohlcv > self.base_ohlcv else self.base_label_fetch
        every = feed.discover_interval(self.discover_every) if hasattr(feed, "discover_interval") else self.discover_every
        if now - self._last_discover >= every and self._part("discover", self._discover, now):
            self._last_discover = now
        self._part("prepare", self._prepare, now)
        self._shadow_step(now)
        self._part("timers", self._run_timers, now)
        self._part("positions", self._manage, now)
        self._trench_step(now)
        self._part("labels", self._label_support, now)
        self._part("agents", self._tick_agents, now)
        self._part("orders", self._finish_cycle)
        self._part("cleanup", self._drop_old, now)
        self.stats["last_step_s"] = round(time.time() - t0, 1)
        return dict(self.stats)

    def _part(self, name: str, fn, *a) -> bool:
        """One part of a pass. A bad payload must never kill the loop, nor stop the parts after it (selling included): the failure is
        counted, logged with its traceback and shown on the dashboard."""
        try:
            fn(*a)
            return True
        except Exception as e:  # noqa: BLE001
            self._failed("step_errors", name, e)
            if getattr(self.ctx, "raise_errors", False):
                raise
            return False

    def _failed(self, counter: str, name: str, e: Exception) -> None:
        self.stats[counter] += 1
        self.stats["last_error"] = secrets.scrub(f"{name}: {type(e).__name__}: {e}")
        self.stats["last_error_t"] = self.ctx.now()
        if self.error_log is None or self.stats["last_error"] == self._logged:     # the same failure every pass is logged once
            return
        self._logged = self.stats["last_error"]
        try:
            with open(self.error_log, "a", encoding="utf-8") as f:
                f.write(secrets.scrub(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {name}\n{''.join(traceback.format_exception(e))}\n"))
        except OSError:
            pass

    def _tick_agents(self, now: float) -> None:
        for a in self.everyone:
            a.on_tick(now)
        self.ctx.bus.drain()

    def _shadow_step(self, now: float) -> None:
        if self.shadow is None:
            return
        try:
            self.shadow.step(now)
        except Exception as e:  # noqa: BLE001 - a side experiment must never stop the desk
            self._failed("shadow_errors", "shadow", e)

    def _trench_step(self, now: float) -> None:
        if self.trenches is None:
            return
        try:
            self.trenches.step(now)
        except Exception as e:  # noqa: BLE001 - counted and shown; the rest of the desk carries on
            self._failed("trench_errors", "trenches", e)
            if getattr(self.ctx, "raise_errors", False):
                raise

    # ---- 1. discovery --------------------------------------------------------------------------------
    def _discover(self, now: float) -> None:
        ctx = self.ctx
        pools = self.feed.new_pump_pools(self.pages)
        if self.feed.sol_usd:
            ctx.market.sol_usd = ctx.broker.sol_usd = float(self.feed.sol_usd)
        for p in sorted(pools, key=lambda x: x["created_ts"]):
            mint = p["token"]
            if mint in self.pool_of:
                continue
            age = now - p["created_ts"]
            if age > MAX_DISCOVERY_AGE_S or age < -30:
                self.pool_of[mint] = p["pool"]            # remember it so it is not re-examined, but it is not a fresh launch
                ctx.funnel["stale_discovery"] += 1
                continue
            exact = bool(p.get("exact_bars"))
            # GeckoTerminal candles sit on wall-clock minutes (anchor = the minute before launch, see mememl.live.features); the on-chain
            # feed cuts its candles on the launch second itself, like the training bars
            anchor = float(p["created_ts"]) if exact else float(int(p["created_ts"] // 60 * 60))
            meta = {"is_mayhem": p.get("is_mayhem"),       # on-chain feed only
                    "creator_id": None, "creator_past_tokens": None, "creator_past_rugs": None,
                    "initial_buy_sol": None, "dev_buy_pct": None, "pool": p["pool"], "created_exact_ts": p["created_ts"],
                    "discovered_lag_s": round(age, 1)}
            cols = {c: np.empty(0) for c in BAR_COLS}
            tok = TokenState(mint, p["symbol"], p["token_name"], anchor, meta, cols, 0, None, None)
            self.pool_of[mint], self.exact_ts[mint] = p["pool"], p["created_ts"]
            if exact:
                self.anchored.add(mint)
            ctx.market.add(tok)
            self.stats["discovered"] += 1
            for a in self.everyone:
                fn = getattr(a, "on_new_token", None)
                if fn:
                    a.guard(fn, tok)
        ctx.bus.drain()

    # ---- 2. decision-time data ----------------------------------------------------------------------
    def _prepare(self, now: float) -> None:
        ctx = self.ctx
        pol = ctx.policy.get("entry.launch")
        if not pol["enabled"]:
            return
        due = []
        for mint, tok in list(ctx.market.tokens.items()):
            if mint not in self.exact_ts:
                continue
            for T in pol["decision_seconds"]:
                if (mint, T) in self.prepped or tok.created_ts + T > now:
                    continue
                if now - (tok.created_ts + T) > DECISION_TOLERANCE_S:
                    self.prepped.add((mint, T))
                    ctx.funnel["missed_window"] += 1
                    continue
                due.append((tok, T))
        if not due:
            return
        snaps = self.feed.snapshots(sorted({self.pool_of[t.mint] for t, _ in due}))
        eligible = []
        for tok, T in due:
            sn = snaps.get(self.pool_of[tok.mint])
            if sn is None:
                self.stats["snapshot_miss"] += 1
                continue                                   # retry next step while still inside the tolerance window
            tx = (sn["tx_m5"] if T <= 300 else sn["tx_h1"]) or 0
            tok.meta["trades_by_T"] = int(tx)
            if sn.get("dex") not in (None, "pump-fun"):
                self.prepped.add((tok.mint, T))
                ctx.funnel["checked"] += 1                 # looked at, so the scan stage counts it in and then out
                ctx.funnel["rejected_already_graduated"] += 1
                continue
            if tx < pol["min_trades"]:
                self.prepped.add((tok.mint, T))
                ctx.funnel["checked"] += 1
                ctx.funnel["rejected_inactive"] += 1
                continue
            eligible.append((tok, T))
        # uniform-random (hash-ordered, reproducible) choice among the eligible when the API budget is short
        eligible.sort(key=lambda x: zlib.crc32(f"{x[0].mint}:{x[1]}".encode()))
        for tok, T in eligible[: self.max_ohlcv]:
            self.prepped.add((tok.mint, T))
            if not self._load_bars(tok, horizon=T):
                ctx.funnel["no_bars"] += 1
                continue
            if "rugcheck" not in tok.meta:
                tok.meta["rugcheck"] = self.feed.rugcheck(tok.mint)
            self.stats["decisions_prepared"] += 1
            ctx.agents["F.R.I.D.A.Y"].wake(tok, T)
            ctx.bus.drain()
        for tok, T in eligible[self.max_ohlcv:]:           # retried on the next step until the tolerance window closes
            if (tok.mint, T) not in self.deferred:
                self.deferred.add((tok.mint, T))
                ctx.funnel["api_budget_deferred"] += 1     # counted once per decision, not once per retry

    def _load_bars(self, tok, horizon: float | None = None, trim: bool = True) -> bool:
        pool = self.pool_of[tok.mint]
        c = self.feed.candles(pool)
        if not c:
            return False
        sol = float(self.feed.sol_usd or self.ctx.market.sol_usd)
        exact = tok.mint in self.anchored and bool(getattr(self.feed, "exact_anchor", lambda _p: False)(pool))
        if exact:
            df = LF.candles_to_bars(pool, c, tok.created_ts, sol, self.curve_map, horizon_s=horizon, anchor=tok.created_ts)
        else:                                           # wall-clock-minute candles: anchor on the minute that contains the launch
            df = LF.candles_to_bars(pool, c, float(int(tok.created_ts // 60 * 60)) + 1.0, sol, self.curve_map, horizon_s=horizon)
        if df is None or not len(df):
            return False
        if trim:
            df = df[df["off"] < BAR_HORIZON_S]
        for col in BAR_COLS:
            tok.cols[col] = df[col].to_numpy(dtype=float)
        # a bar is visible only once its minute is over
        closed = int(((tok.created_ts + df["off"].to_numpy() + 60.0) <= self.ctx.now() + 1e-9).sum())
        tok.n = closed
        return closed > 0

    # ---- 3. open positions ----------------------------------------------------------------------------
    def _manage(self, now: float) -> None:
        ctx = self.ctx
        held = {p.mint for p in ctx.broker.positions.values()}
        wanted = held | {o["mint"] for o in ctx.agents["A.P.O.L.L.O"].pending if o["side"] == "buy"}
        if not wanted:
            return
        pools = sorted({self.pool_of[m] for m in wanted if m in self.pool_of})
        snaps = self.feed.snapshots(pools)
        sol = float(self.feed.sol_usd or ctx.market.sol_usd)
        for mint in sorted(wanted):
            tok = ctx.market.get(mint)
            if tok is None:
                continue
            sn = snaps.get(self.pool_of.get(mint, ""))
            if sn and sn.get("price_usd") and sol:
                tok.live_spot = float(sn["price_usd"]) / sol
            if mint not in held:
                continue
            if now - self.grad_checked.get(mint, 0.0) >= 90.0:        # migration check, DexScreener
                self.grad_checked[mint] = now
                g = self.feed.graduation([mint]).get(mint)
                if g and g["grad"] and tok.grad_ts is None:
                    tok.grad_ts = float(g["pair_created_ts"] or now)
                    ctx.funnel["migrations_seen"] += 1
                    if g["price_usd"] and sol:
                        tok.live_spot = g["price_usd"] / sol
                    for case, pos in ctx.broker.positions.items():
                        if pos.mint == mint:
                            ctx.agents["M.E.R.C.U.R.Y"]._signal(case, mint, "migrated")
            if tok.grad_ts is None and tok.cols["off"].size and tok.age(now) < BAR_HORIZON_S + 600:
                before = tok.n
                if self._load_bars(tok, trim=False):
                    for k in range(before, tok.n):
                        for a in self._ordered():
                            a.guard(a.on_bar, tok, k)
                        ctx.bus.drain()
        ctx.bus.drain()

    # ---- 5. labelling ground truth ----------------------------------------------------------------------
    def _label_support(self, now: float) -> None:
        """For launches that reached the labelling age: ask DexScreener whether a PumpSwap pair appeared and, for the ones the
        learner will simulate, load the full 30-minute bar history (the live bars are otherwise only fetched around decision time)."""
        ctx = self.ctx
        ev = ctx.agents["E.V.O.L.V.E"]
        recs: dict[str, dict] = {}
        for due_ts, case in ev.due:
            if due_ts <= now + 1.0:
                rec = ctx.records.get(case)
                if rec and rec["mint"] not in self.grad_cache and not rec.get("labelled"):
                    recs.setdefault(rec["mint"], rec)
        need = sorted(recs)[:90]
        if not need:
            return
        res = self.feed.graduation(need)
        fetched = 0
        for m, g in res.items():
            rec, tok, created = recs[m], ctx.market.get(m), self.exact_ts.get(m)
            if created is None:
                continue
            s2g = (g["pair_created_ts"] - created) if g["grad"] and g["pair_created_ts"] else None
            grad = bool(g["grad"] and s2g is not None and s2g <= ctx.policy.get("learning.relabel_after_s"))
            sc = rec.get("scores") or {}
            wants_shadow = (sc.get("p_grad", 0.0) >= SHADOW_MIN_P or zlib.crc32(m.encode()) % SAMPLE_EVERY == 0)
            incomplete = tok is not None and (tok.cols["off"].size == 0 or tok.cols["off"].max() < BAR_HORIZON_S - 120)
            if wants_shadow and incomplete:
                if fetched >= self.max_label_fetch:
                    continue                                    # try again next step
                fetched += 1
                if self._load_bars(tok, horizon=BAR_HORIZON_S):
                    tok.n = len(tok.cols["off"])
            self.grad_cache[m] = (grad, s2g if grad else None, now)

    def _truth_fn(self, mint: str):
        row = self.grad_cache.get(mint)
        return None if row is None else (row[0], row[1])

    # ---- housekeeping -----------------------------------------------------------------------------------
    def _finish_cycle(self) -> None:
        ctx = self.ctx
        ctx.agents["A.P.O.L.L.O"].settle()
        for f in ctx.finalizers:
            f()
        ctx.bus.drain()

    def _drop_old(self, now: float) -> None:
        ctx = self.ctx
        held = {p.mint for p in ctx.broker.positions.values()}
        for mint, tok in list(ctx.market.tokens.items()):
            if mint in held or now - self.exact_ts.get(mint, now) < 4800.0:
                continue
            ctx.market.drop(mint)
            for d in (self.pool_of, self.exact_ts, self.grad_cache, self.grad_checked):
                d.pop(mint, None)
            self.anchored.discard(mint)
        if len(self.pool_of) > 30000:
            self.pool_of = {m: p for m, p in self.pool_of.items() if m in ctx.market.tokens}
        if len(self.prepped) > 20000:
            self.prepped = {k for k in self.prepped if k[0] in ctx.market.tokens}
            self.deferred = {k for k in self.deferred if k[0] in ctx.market.tokens}
