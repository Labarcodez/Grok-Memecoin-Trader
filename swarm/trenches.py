"""The trench desk: paper buys across three stages of pump.fun, Bonk, StonkFun and Bags coins, with no hand-written entry rules.

Stages (the columns a memecoin trader watches):
  new       a fresh launch still low on the bonding curve (looked at 30 s and 120 s after creation)
  almost    the curve is at least 60% full, then 85% full ("almost migrated")
  migrated  the token has left the curve for PumpSwap (looked at on arrival, then 10 and 30 minutes later)

Bonk, StonkFun and Bags coins (swarm/providers/launchpads.py) go through the same three stages; they are polled rather than streamed,
and each paper trade pays an assumed 1% per side on top, plus the coin's own transfer fee where it has one.

Every such moment is a *candidate*. For each candidate the desk simulates, on the live prices that follow, what a buy would have
earned after fees, price impact and tips under three ways of selling (scalp, swing, runner) - whether or not it bought. Those
outcomes train one small Bayesian model per stage and selling style, so the desk learns what to buy and how to sell from
everything it sees, not just from its own trades. It does not start from nothing: swarm/trench_models/ holds what the same
measurements were worth on thousands of past launches (swarm/tools/train_trenches.py), and the live model learns how far to
trust that and where to correct it. Every finished candidate is also appended to data/trench_data.jsonl for later retraining. It buys the candidates its models currently like best (Thompson sampling: the
less a model knows, the more it experiments).

What is deliberately NOT here: safety vetoes, minimum scores, copycat or volume filters. Those facts are inputs to the models.
What remains is what a paper trade needs to mean something:
  * paper money only - there is no wallet, key or order anywhere;
  * Mayhem-mode coins are never looked at (their trades did not follow the curve's price: measured up to ~45% off);
  * a token needs a live price, one position per token, and enough paper cash.

Paper fills here use a 5 second delay. Real sniping also suffers failed transactions and faster bots, so treat results as an
upper bound.
"""
from __future__ import annotations

import json
import math
import queue
import threading
from collections import Counter, deque
from pathlib import Path

import numpy as np

from swarm import secrets
from swarm.broker import PaperBroker
from swarm.fsutil import replace_retry
from swarm.learn.bayes import BayesLin
from swarm.market import BAR_COLS, SUPPLY, TokenState

SPEAKER = "T.R.E.N.C.H"
STAGES = ("new", "almost", "migrated")
# take profit, stop loss, trailing stop, gain that arms the trail, longest hold, longest time with no price change (all seconds / fractions)
EXITS = {
    "scalp": {"tp": 0.30, "stop": 0.20, "trail": None, "arm": 0.0, "max_s": 180.0, "quiet_s": 120.0},
    "swing": {"tp": 1.00, "stop": 0.30, "trail": 0.25, "arm": 0.30, "max_s": 900.0, "quiet_s": 300.0},
    "runner": {"tp": None, "stop": 0.45, "trail": 0.40, "arm": 0.50, "max_s": 3600.0, "quiet_s": 600.0},
}
CHECKS = {"new": (30.0, 120.0), "almost": (0.60, 0.85), "migrated": (0.0, 600.0, 1800.0)}
FEATURES = ("intercept", "age", "curve", "mcap", "move_total", "move_1m", "off_high", "volume", "volume_1m", "volume_accel", "trades",
            "trades_1m", "buy_share", "dev_buy", "dev_launches", "ticker_repeats", "model_odds", "model_scored", "liquidity",
            "is_bonk", "is_stonkfun", "is_bags")
PADS = ("bonk", "stonkfun", "bags")
PAD_NAME = {"bonk": "Bonk", "stonkfun": "StonkFun", "bags": "Bags", None: "pump.fun"}
D = len(FEATURES)
TAUGHT_DIR = Path(__file__).resolve().parent / "trench_models"
LOG_LIMIT = 50_000_000                   # bytes of data/trench_data.jsonl before it is rotated
LATENCY_S = 5.0
MAX_PENDING = 2500
MIN_DEX_RESERVE_USD = 100.0


def exit_reason(style: str, entry: float, price: float, peak: float, held_s: float, quiet_s: float) -> str | None:
    x = EXITS[style]
    if price <= entry * (1.0 - x["stop"]):
        return "stop_loss"
    if x["tp"] is not None and price >= entry * (1.0 + x["tp"]):
        return "take_profit"
    if x["trail"] is not None and peak >= entry * (1.0 + x["arm"]) and price <= peak * (1.0 - x["trail"]):
        return "trailing_stop"
    if held_s >= x["max_s"]:
        return "time_stop"
    if quiet_s >= x["quiet_s"]:
        return "dead"
    return None


def net_return(usd: float, entry: float, exit_: float, v_in: float, v_out: float, venue_in: str, venue_out: str, sol_usd: float) -> float:
    """What a paper buy of ``usd`` at ``entry`` sold at ``exit_`` returns after the broker's fees, price impact and tips."""
    b = PaperBroker(start_usd=usd * 10, sol_usd=sol_usd)
    b.buy("x", "x", "x", usd, entry, v_in, 0.0, stop_pct=0.3, venue=venue_in)
    b.sell("x", 1.0, exit_, v_out, 1.0, venue=venue_out)
    return float(b.closed[-1]["ret_net"])


def _c(v: float, lo: float = -3.0, hi: float = 3.0) -> float:
    return float(min(max(v, lo), hi)) if math.isfinite(v) else 0.0


def features(s: dict, creator_launches: int, ticker_repeats: int, p_grad: float | None, sol_usd: float) -> np.ndarray:
    """One vector for all stages (each stage has its own weights). Missing facts are zero."""
    price = s["price"]
    age = max(s["age_s"], 1.0)
    mcap = price * (s.get("supply") or SUPPLY) * sol_usd
    vol, v1, n, n1 = s.get("vol_sol", 0.0), s.get("vol_1m", 0.0), s.get("trades", 0), s.get("trades_1m", 0)
    p0, p1, peak = s.get("p0") or price, s.get("price_1m") or price, max(s.get("peak") or price, price)
    buys, sells = s.get("buys", 0), s.get("sells", 0)
    x = np.zeros(D)
    x[0] = 1.0
    x[1] = _c(math.log10(age) - 2.0)
    x[2] = _c(s.get("progress", 0.0))
    x[3] = _c(math.log10(max(mcap, 1.0)) - 4.0)
    x[4] = _c(price / p0 - 1.0 if p0 > 0 else 0.0, -1.0, 3.0)
    x[5] = _c(price / p1 - 1.0 if p1 > 0 else 0.0, -1.0, 3.0)
    x[6] = _c(1.0 - price / peak if peak > 0 else 0.0, 0.0, 1.0)
    x[7] = _c(math.log1p(vol) / 4.0)
    x[8] = _c(math.log1p(v1) / 3.0)
    x[9] = _c(v1 / max(vol / max(age / 60.0, 1.0), 1e-9) - 1.0 if vol > 0 else 0.0, -1.0, 3.0)
    x[10] = _c(math.log1p(n) / 5.0)
    x[11] = _c(math.log1p(n1) / 3.0)
    x[12] = _c(buys / (buys + sells) - 0.5 if buys + sells else 0.0)
    x[13] = _c(math.log1p(s.get("dev_sol") or 0.0) / 2.0)
    x[14] = _c(math.log1p(max(creator_launches - 1, 0)) / 2.0)
    x[15] = _c(math.log1p(max(ticker_repeats - 1, 0)) / 2.0)
    if p_grad is not None and p_grad > 0:
        p = min(max(p_grad, 1e-4), 0.999)
        x[16], x[17] = _c((math.log(p / (1 - p)) + 4.0) / 1.5), 1.0
    liq = s.get("liquidity_usd") or 0.0
    x[18] = _c(math.log10(liq) - 4.0) if liq > 0 else 0.0
    if s.get("pad") in PADS:
        x[19 + PADS.index(s["pad"])] = 1.0
    return x


def load_taught(folder: str | Path | None) -> tuple[dict, dict]:
    """(models per stage and style, meta) learned from past launches, or ({}, {}) when there are none or they cannot be read."""
    if folder is None:
        return {}, {}
    try:
        folder = Path(folder)
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        if meta.get("features") != list(FEATURES):
            return {}, {}
        import lightgbm as lgb
        return {s: {e: lgb.Booster(model_file=str(folder / f"{s}_{e}.txt")) for e in EXITS} for s in STAGES}, meta
    except Exception:  # noqa: BLE001 - a missing or unreadable lesson means starting from nothing, not stopping
        return {}, {}


class TrenchDesk:
    def __init__(self, ctx, feed, data_dir: str | Path, gap_s: float = 180.0, quote_fn=None, llm=None, seed: int = 7, load: bool = True, pads=None,
                 taught: str | Path | None = TAUGHT_DIR, precision: float | None = None):
        self.ctx, self.feed = ctx, feed
        self.pads = pads                          # Bonk / StonkFun / Bags prices (swarm/providers/launchpads.py)
        self.pad_of: dict[str, str] = {}          # mint -> launchpad, remembered when the feed stops listing it
        self.first_seen: dict[str, float] = {}    # launchpad coins: when the first "new" look happened
        self.gap_s = float(gap_s)
        self.quote_fn = quote_fn                  # mints -> {mint: DexScreener quote} for coins that left the curve
        self.llm = llm if llm is not None and getattr(llm, "enabled", False) else None
        self.path = Path(data_dir) / "trench_state.json"
        self.rng = np.random.default_rng(seed)
        self.taught, self.lesson_meta = load_taught(taught)
        prior = np.zeros(D + 1)                    # the last input is what past launches say this candidate is worth
        if self.taught:
            prior[D] = 1.0                        # start by believing history; live results correct it
        else:
            prior[0] = -0.10                      # before any data: expect to lose the cost of a round trip
        precision = precision or float(self.lesson_meta.get("precision", 2.0))
        self.models = {s: {e: BayesLin(D + 1, prior, precision, 0.5, 0.999) for e in EXITS} for s in STAGES}
        self.judged: deque = deque(maxlen=900)    # [stage, predicted, realized] of the style it would have used, bought or not
        self.log_path = Path(data_dir) / "trench_data.jsonl"
        self.scores = {s: deque(maxlen=200) for s in STAGES}
        self.counts: Counter = Counter()
        self.shadow_sum = {s: {e: [0, 0.0] for e in EXITS} for s in STAGES}      # n, summed simulated return
        self.history: deque = deque(maxlen=300)   # closed trench trades
        self.playbook: list[str] = []             # lessons the AI wrote from closed trades (empty without an AI)
        self.seen: dict[str, set] = {}            # mint -> checkpoints already used
        self.creators: Counter = Counter()
        self.tickers: Counter = Counter()
        self.pending: list[dict] = []             # candidates whose simulated outcome is not known yet
        self.orders: list[dict] = []              # paper orders waiting out the latency
        self.migrated: dict[str, float] = {}      # mint -> when it left the curve
        self.quotes: dict[str, dict] = {}         # mint -> latest DexScreener quote
        self.states: dict[str, dict] = {}         # mint -> latest curve state from the feed
        self.watch_px: dict[str, tuple] = {}      # mint -> (price, when it last changed)
        self.last_buy = {s: 0.0 for s in STAGES}
        self._last_quote = 0.0
        self._last_save = 0.0
        self._since_lesson = 0
        self._jobs: queue.Queue = queue.Queue(maxsize=20)
        self._done: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None
        if load:
            self.load()

    # ---- persistence ----------------------------------------------------------------------------
    def load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if d.get("features") != list(FEATURES) or d.get("lesson") != self.lesson_meta.get("id"):
                return                              # learned on other inputs: it would not fit
            for s in STAGES:
                for e in EXITS:
                    self.models[s][e].load_json(d["models"][s][e])
                    self.shadow_sum[s][e] = list(d["shadow"][s][e])
            self.counts.update(d.get("counts", {}))
            self.history.extend(d.get("history", []))
            self.judged.extend(d.get("judged", []))
            self.playbook = list(d.get("playbook", []))[:8]
            self.creators.update(d.get("creators", {}))
            self.tickers.update(d.get("tickers", {}))
            self.migrated.update(d.get("migrated", {}))
        except (OSError, ValueError, KeyError, TypeError):
            return

    def save(self) -> None:
        blob = {"features": list(FEATURES), "lesson": self.lesson_meta.get("id"), "judged": list(self.judged), "models": {s: {e: m.to_json() for e, m in d.items()} for s, d in self.models.items()},
                "shadow": self.shadow_sum, "counts": dict(self.counts), "history": list(self.history), "playbook": self.playbook,
                "creators": dict(self.creators.most_common(3000)),
                "tickers": dict(self.tickers.most_common(5000)), "migrated": self.migrated}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(blob), encoding="utf-8")
            replace_retry(tmp, self.path)
        except OSError:
            pass

    # ---- talking to the desk ---------------------------------------------------------------------
    def say(self, text: str, case: str | None = None) -> None:
        self.ctx.bus.publish(SPEAKER, "note", {"text": text}, corr=case)

    @property
    def sol_usd(self) -> float:
        return float(self.ctx.market.sol_usd)

    def positions(self) -> list:
        return [(c, p) for c, p in self.ctx.broker.positions.items() if (p.meta or {}).get("lane") == "trench"]

    # ---- one pass --------------------------------------------------------------------------------
    def step(self, now: float) -> None:
        if hasattr(self.feed, "keep"):                    # a held coin must keep its live price
            self.feed.keep([p.mint for _, p in self.positions()] + [o["mint"] for o in self.orders])
        self.states = {s["mint"]: s for s in self.feed.states()}
        self._pad_states(now)
        self._note_launches()
        self._migrations(now)
        self._poll_quotes(now)
        self._candidates(now)
        self._resolve(now)
        self._fill_orders(now)
        self._manage(now)
        self._collect_ai()
        self.ctx.bus.drain()
        if now - self._last_save > 60.0:
            self._last_save = now
            self._forget(now)
            self.save()

    def _note_launches(self) -> None:
        for mint, s in self.states.items():
            if mint not in self.seen:
                self.seen[mint] = set()
                if s.get("creator"):
                    self.creators[s["creator"]] += 1
                self.tickers[s["symbol"].lower()] += 1

    def _pad_states(self, now: float) -> None:
        if self.pads is None:
            return
        self.pads.hold([p.mint for _, p in self.positions()] + [o["mint"] for o in self.orders] + [c["mint"] for c in self.pending])
        for s in self.pads.states(now, self.sol_usd):
            mint, px = s["mint"], s["price"]
            self.states[mint], self.pad_of[mint] = s, s["pad"]
            if not s["liquidity_usd"] > 0:        # no money in the pool: there is no price a paper trade could mean
                continue
            self.quotes[mint] = {"price_usd": px * self.sol_usd, "liquidity_usd": s["liquidity_usd"], "symbol": s["symbol"],
                                 "name": s["name"], "volume_5m_usd": s["vol_1m"] * 5.0 * self.sol_usd, "buys_5m": s["buys"],
                                 "sells_5m": s["sells"], "change_5m": 100.0 * (px / s["p0"] - 1.0) if s["p0"] else 0.0, "t": now}

    def _migrations(self, now: float) -> None:
        fresh = set(self.feed.migrations()) | {m for m, s in self.states.items() if s["complete"]}
        for mint in fresh:
            if mint in self.migrated or (self.states.get(mint) or {}).get("is_mayhem") == 1:
                continue
            when = (self.states.get(mint) or {}).get("graduated_ts") or now      # an old graduation is not an arrival
            self.migrated[mint] = min(when, now)
            if now - when < 900.0:
                self.counts["migrations"] += 1

    def _poll_quotes(self, now: float) -> None:
        """Price the coins that are no longer on the curve (and any held coin the feed lost, e.g. after a restart)."""
        if self.quote_fn is None or now - self._last_quote < 5.0:
            return
        self._last_quote = now
        held = [p.mint for _, p in self.positions() if p.mint in self.migrated or p.mint not in self.states]
        other = [p["mint"] for p in self.pending if p["venue"] == "dex"] + [o["mint"] for o in self.orders if o["venue"] == "dex"]
        recent = [m for m, t in self.migrated.items() if now - t < 2400.0]
        want = [m for m in dict.fromkeys(held + other + recent) if not (self.states.get(m) or {}).get("pad")][:90]   # pads price their own
        if not want:
            return
        for mint, q in (self.quote_fn(want) or {}).items():
            if q.get("price_usd"):
                self.quotes[mint] = {**q, "t": now}

    def quote(self, mint: str, venue: str) -> tuple[float, float] | None:
        """(price in SOL, reserve for the broker's price impact) or None. Curve: virtual SOL; DEX: half the pool in USD."""
        if venue == "curve":
            s = self.states.get(mint)
            return (s["price"], s["v_sol"]) if s else None
        q = self.quotes.get(mint)
        if not q or not self.sol_usd:
            return None
        return (q["price_usd"] / self.sol_usd, max((q.get("liquidity_usd") or 0.0) / 2.0, MIN_DEX_RESERVE_USD))

    # ---- candidates ------------------------------------------------------------------------------
    def _due(self, mint: str, s: dict) -> list[tuple[str, int]]:
        """Which checkpoints this curve token has just reached (each fires once)."""
        out, used = [], self.seen[mint]
        if s["is_mayhem"] == 1 or s["complete"] or mint in self.migrated:
            return out
        for i, age in enumerate(CHECKS["new"]):
            if ("new", i) not in used and s["age_s"] >= age:
                used.add(("new", i))
                if s["age_s"] < age + 30.0 and s["progress"] < CHECKS["almost"][0]:     # older than that: the moment has passed
                    out.append(("new", i))
        for i, level in enumerate(CHECKS["almost"]):
            if ("almost", i) not in used and s["progress"] >= level:
                used.add(("almost", i))
                out.append(("almost", i))
        return out

    def _due_pad(self, now: float, mint: str, s: dict) -> list[tuple[str, int]]:
        """Launchpad coins are noticed late and trade less often: look on first sight and two minutes later, then at 60% and 85%."""
        out, used = [], self.seen[mint]
        if s["complete"] or mint in self.migrated:
            return out
        if s["progress"] < CHECKS["almost"][0]:
            if ("new", 0) not in used and s["age_s"] < 1800.0:
                used.add(("new", 0))
                self.first_seen[mint] = now
                out.append(("new", 0))
            elif ("new", 1) not in used and mint in self.first_seen and now - self.first_seen[mint] >= 120.0:
                used.add(("new", 1))
                out.append(("new", 1))
        for i, level in enumerate(CHECKS["almost"]):
            if ("almost", i) not in used and s["progress"] >= level and s["buys"] + s["sells"] > 0:     # still being traded
                used.add(("almost", i))
                out.append(("almost", i))
        return out

    def _candidates(self, now: float) -> None:
        for mint, s in self.states.items():
            pad = s.get("pad")
            if pad and mint not in self.quotes:
                continue
            for stage, i in (self._due_pad(now, mint, s) if pad else self._due(mint, s)):
                self._consider(now, mint, stage, s, "dex" if pad else "curve")
        for mint, since in self.migrated.items():
            q = self.quotes.get(mint)
            if q is None or now - q["t"] > 30.0:
                continue
            used = self.seen.setdefault(mint, set())
            for i, after in enumerate(CHECKS["migrated"]):
                if ("migrated", i) not in used and now - since >= after:
                    used.add(("migrated", i))
                    if now - since < after + 120.0:
                        self._consider(now, mint, "migrated", self._dex_state(mint, q, now), "dex")

    def _dex_state(self, mint: str, q: dict, now: float) -> dict:
        s = self.states.get(mint) or {}
        tok = self.ctx.market.get(mint)
        price = q["price_usd"] / self.sol_usd
        extra = {k: s.get(k) for k in ("pad", "tax", "supply")}
        born = s.get("created_ts") or (tok.created_ts if tok else None) or (now - (now - self.migrated.get(mint, now)) - 600.0)
        buys, sells = q.get("buys_5m", 0), q.get("sells_5m", 0)
        vol5 = (q.get("volume_5m_usd") or 0.0) / self.sol_usd
        move5 = (q.get("change_5m") or 0.0) / 100.0
        return {"mint": mint, "symbol": s.get("symbol") or q.get("symbol") or (tok.symbol if tok else mint[:6]),
                "name": s.get("name") or q.get("name") or "", "creator": s.get("creator"), "dev_sol": s.get("dev_sol"),
                "is_mayhem": s.get("is_mayhem"), "age_s": now - born, "progress": 1.0, "price": price,
                "p0": price / (1.0 + move5) if move5 > -0.99 else price, "price_1m": None, "peak": max(price, s.get("peak") or price),
                "vol_sol": vol5, "vol_1m": vol5 / 5.0, "trades": buys + sells, "trades_1m": (buys + sells) / 5.0, "buys": buys,
                "sells": sells, "liquidity_usd": q.get("liquidity_usd"), **extra}

    def _p_grad(self, mint: str) -> float | None:
        for T in (300, 120):
            sc = (self.ctx.records.get(f"{mint}:{T}") or {}).get("scores")
            if sc:
                return sc.get("p_grad")
        return None

    def _consider(self, now: float, mint: str, stage: str, s: dict, venue: str) -> None:
        if not (s["price"] > 0) or len(self.pending) >= MAX_PENDING:
            return
        x = features(s, self.creators.get(s.get("creator") or "", 0), self.tickers.get(str(s["symbol"]).lower(), 0),
                     self._p_grad(mint), self.sol_usd)
        self.counts[f"seen_{stage}"] += 1
        case = f"{mint}:{stage}:{int(now)}"
        taught = self.lessons(stage, x)
        cand = {"case": case, "mint": mint, "stage": stage, "venue": venue, "x": x, "taught": taught, "t": now, "due": now + LATENCY_S,
                "entry": None, "open": set(EXITS), "ret": {}, "tax": float(s.get("tax") or 0.0), "pad": s.get("pad"), "bought": False}
        self.pending.append(cand)
        before = len(self.orders)
        style = self._maybe_buy(now, case, mint, stage, s, venue, x, taught)
        cand["bought"] = len(self.orders) > before
        cand["guess"] = (style, self.predict(stage, x, taught)[style][0])     # said before the outcome is known

    def lessons(self, stage: str, x: np.ndarray) -> dict[str, float]:
        """What the models trained on past launches expect of this candidate, per selling style (zero when there are none)."""
        if not self.taught:
            return dict.fromkeys(EXITS, 0.0)
        row = x.reshape(1, -1)
        return {e: _c(float(self.taught[stage][e].predict(row, num_threads=1)[0]), -1.0, 3.0) for e in EXITS}

    def predict(self, stage: str, x: np.ndarray, taught: dict | None = None) -> dict[str, tuple[float, float]]:
        taught = taught if taught is not None else self.lessons(stage, x)
        return {e: self.models[stage][e].predict(np.append(x, taught[e])) for e in EXITS}

    def pick(self, now: float, stage: str, x: np.ndarray, taught: dict) -> tuple[str, dict, bool, bool]:
        """(selling style, predictions, confident, worth buying now). The live desk and the history test decide with this same code."""
        pred = self.predict(stage, x, taught)
        draws = {e: mu + sd * float(self.rng.standard_normal()) for e, (mu, sd) in pred.items()}
        style = max(draws, key=draws.get)
        score = draws[style]
        past = self.scores[stage]
        bar = float(np.quantile(past, 0.8)) if len(past) >= 10 else -math.inf      # the best fifth of what it has seen lately
        past.append(score)
        mu, sd = pred[style]
        confident = self.models[stage][style].n >= 300 and mu - 1.64 * sd > 0      # learned that this beats costs
        return style, pred, confident, confident or (score >= bar and now - self.last_buy[stage] >= self.gap_s)

    def _maybe_buy(self, now: float, case: str, mint: str, stage: str, s: dict, venue: str, x: np.ndarray, taught: dict) -> str:
        br = self.ctx.broker
        style, pred, confident, take = self.pick(now, stage, x, taught)
        mu = pred[style][0]
        if not take:
            return style
        mine = self.positions()
        buying = [o for o in self.orders if o["side"] == "buy"]
        if any(p.mint == mint for p in br.positions.values()) or any(o["mint"] == mint for o in buying):
            return style
        if len(mine) + len(buying) >= 15 or sum(1 for _, p in mine if p.meta.get("stage") == stage) >= 6:
            return style
        usd = self.ctx.policy.get("limits.min_notional_usd")
        if confident:
            usd = max(usd, 0.05 * self.ctx.equity())
        if usd > br.cash - sum(o["usd"] for o in buying):
            return style
        self.last_buy[stage] = now
        self.orders.append({"side": "buy", "case": case, "mint": mint, "symbol": str(s["symbol"])[:32], "name": str(s.get("name") or "")[:64],
                            "stage": stage, "venue": venue, "style": style, "usd": float(usd), "due": now + LATENCY_S,
                            "born": now - s["age_s"], "mu": mu, "confident": confident, "pad": s.get("pad"),
                            "tax": float(s.get("tax") or 0.0), "supply": s.get("supply") or SUPPLY})
        self.counts[f"orders_{stage}"] += 1
        why = "its models expect a profit" if confident else "it is among the best it has seen lately, so it is worth a try"
        self.say(f"{s['symbol']}: BUY ${usd:.2f} on {PAD_NAME[s.get('pad')]} ({stage.replace('almost', 'almost migrated')}, {style} exit) because {why}; "
                 f"predicted {mu:+.0%}", case)
        self._ask_ai(case, mint, stage, style, s, pred)
        return style

    # ---- learning from what every candidate would have earned ------------------------------------
    def _resolve(self, now: float) -> None:
        still = []
        usd = self.ctx.policy.get("limits.min_notional_usd")
        for c in self.pending:
            venue = c["venue"]
            if venue == "curve" and c["mint"] in self.migrated:          # left the curve while we were watching it
                venue = "dex"
            q = self.quote(c["mint"], venue)
            if c["entry"] is None:
                if now >= c["due"] and q:
                    c.update(entry=q[0], v_in=q[1], entry_t=now, peak=q[0], last=q[0], moved=now, venue_in=c["venue"], v_last=q[1],
                             venue_last=venue)
                    still.append(c)
                elif now - c["t"] < 120.0:
                    still.append(c)
                continue
            if q:
                if q[0] != c["last"]:
                    c["last"], c["moved"] = q[0], now
                c["v_last"], c["venue_last"] = q[1], venue
                c["peak"] = max(c["peak"], q[0])
            for e in list(c["open"]):
                if exit_reason(e, c["entry"], c["last"], c["peak"], now - c["entry_t"], now - c["moved"]):
                    keep = 1.0 - c.get("tax", 0.0)                # transfer and launchpad fees on both sides
                    r = net_return(usd, c["entry"] / keep, c["last"] * keep, c["v_in"], c["v_last"], c["venue_in"], c["venue_last"],
                                   self.sol_usd)
                    c["open"].discard(e)
                    self.models[c["stage"]][e].update(np.append(c["x"], c["taught"][e]), min(max(r, -0.99), 3.0))
                    c["ret"][e] = r
                    agg = self.shadow_sum[c["stage"]][e]
                    agg[0] += 1
                    agg[1] += r
            if c["open"]:
                still.append(c)
            else:
                self._record(c)
        self.pending = still

    def _record(self, c: dict) -> None:
        """A finished candidate: score the guess made before the outcome, and keep the example for retraining."""
        style, guess = c["guess"]
        self.judged.append([c["stage"], round(float(guess), 4), round(float(c["ret"][style]), 4)])
        row = {"t": round(c["t"]), "mint": c["mint"], "stage": c["stage"], "pad": c["pad"], "bought": c["bought"],
               "x": [round(float(v), 4) for v in c["x"]], "ret": {e: round(float(v), 4) for e, v in c["ret"].items()}}
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.log_path.exists() and self.log_path.stat().st_size > LOG_LIMIT:
                replace_retry(self.log_path, self.log_path.with_suffix(".old.jsonl"))
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        except OSError:
            pass                                   # the log is a by-product: trading goes on without it

    def picker(self, stage: str) -> dict | None:
        """Is it getting better at choosing? The fifth it rated highest against everything it looked at, in simulated returns."""
        rows = [r for r in self.judged if r[0] == stage]
        if len(rows) < 50:
            return None
        top = sorted(rows, key=lambda r: -r[1])[:max(len(rows) // 5, 1)]
        return {"n": len(rows), "top": round(float(np.mean([r[2] for r in top])), 4), "all": round(float(np.mean([r[2] for r in rows])), 4)}

    # ---- the paper trades ------------------------------------------------------------------------
    def _fill_orders(self, now: float) -> None:
        br = self.ctx.broker
        keep = []
        for o in self.orders:
            if now < o["due"]:
                keep.append(o)
                continue
            venue = o["venue"]
            if o["side"] == "buy":
                if venue == "curve" and o["mint"] in self.migrated:
                    venue = "dex"
                q = self.quote(o["mint"], venue)
                if q is None:
                    if now - o["due"] < 30.0:
                        keep.append(o)
                    continue
                if o["usd"] > br.cash:
                    continue
                tax = o.get("tax", 0.0)
                br.buy(o["case"], o["mint"], o["symbol"], o["usd"], q[0] / (1.0 - tax), q[1], now, stop_pct=EXITS[o["style"]]["stop"],
                       venue=venue, meta={"lane": "trench", "stage": o["stage"], "style": o["style"], "confident": o["confident"],
                                          "pad": o.get("pad"), "tax": tax, "ref": q[0], "supply": o.get("supply")})
                br.positions[o["case"]].peak_price = q[0]          # exits are judged on the market price, fees are paid in the fills
                tok = self.ctx.market.get(o["mint"])
                if tok is None:                             # never seen at launch (or long gone): the dashboard needs a record to price it
                    tok = TokenState(o["mint"], o["symbol"], o["name"] or o["symbol"], o["born"],
                                     cols={c: np.empty(0) for c in BAR_COLS})      # the desk walks every token's bars: none yet, not missing
                    self.ctx.market.add(tok)
                tok.live_spot = q[0]
                self.watch_px[o["mint"]] = (q[0], now)
                self.counts[f"buys_{o['stage']}"] += 1
                self.say(f"{o['symbol']}: paper buy filled at ${q[0] * (o.get('supply') or SUPPLY) * self.sol_usd:,.0f} market cap", o["case"])
                self.ctx.funnel["trench_buys"] += 1
            elif o["case"] in br.positions:
                pos = br.positions[o["case"]]
                venue = "dex" if pos.mint in self.migrated else pos.venue
                q = self.quote(pos.mint, venue)
                if q is None:
                    if now - o["due"] < 60.0:
                        keep.append(o)
                        continue
                    venue, q = pos.venue, (self.watch_px.get(pos.mint, (pos.entry_spot, 0))[0], 30.0)    # last price seen
                br.sell(o["case"], 1.0, q[0] * (1.0 - pos.meta.get("tax", 0.0)), q[1], now, venue=venue, reason=o["reason"])
                self._closed(br.closed[-1])
        self.orders = keep

    def _manage(self, now: float) -> None:
        selling = {o["case"] for o in self.orders if o["side"] == "sell"}
        for case, pos in self.positions():
            venue = "dex" if pos.mint in self.migrated else pos.venue
            q = self.quote(pos.mint, venue)
            if q is None and pos.mint not in self.states:        # after a restart the feed no longer knows it: ask DexScreener
                q = self.quote(pos.mint, "dex")
            last, moved = self.watch_px.get(pos.mint, (pos.entry_spot, now))
            if q:
                if q[0] != last:
                    last, moved = q[0], now
                tok = self.ctx.market.get(pos.mint)
                if tok is not None:
                    tok.live_spot = q[0]
                pos.peak_price = max(pos.peak_price, q[0])
            self.watch_px[pos.mint] = (last, moved)
            if case in selling:
                continue
            why = exit_reason(pos.meta.get("style", "swing"), pos.meta.get("ref", pos.entry_spot), last, pos.peak_price,
                              now - pos.opened_t, now - moved)
            if why:
                self.orders.append({"side": "sell", "case": case, "mint": pos.mint, "venue": venue, "reason": why, "due": now + LATENCY_S})

    def _closed(self, c: dict) -> None:
        m = c["meta"]
        row = {"symbol": c["symbol"], "stage": m.get("stage"), "style": m.get("style"), "ret": round(float(c["ret_net"]), 4),
               "pnl": round(float(c["pnl_usd"]), 3), "reason": c["reason"], "hold_s": round(c["hold_s"]), "t": c["closed_t"]}
        self.history.append(row)
        self.ctx.funnel["trench_sells"] += 1
        self.say(f"{c['symbol']}: SOLD {c['ret_net']:+.0%} ({c['reason'].replace('_', ' ')}, held {c['hold_s']:.0f}s)", c["case"])
        self._since_lesson += 1
        if self.llm is not None and self._since_lesson >= 20:
            self._since_lesson = 0
            self._submit(("lesson", None, {"current": list(self.playbook), "trades": list(self.history)[-60:]}))

    # ---- the optional AI, in the background so it never delays a trade ----------------------------
    def _ask_ai(self, case: str, mint: str, stage: str, style: str, s: dict, pred: dict) -> None:
        if self.llm is None:
            return
        recent = [h for h in self.history if h["stage"] == stage][-8:]
        price = s["price"]
        dossier = {"name": s.get("name"), "symbol": s.get("symbol"), "stage": stage, "launchpad": PAD_NAME[s.get("pad")], "planned_exit": {style: EXITS[style]},
                   "age_seconds": round(s["age_s"]), "curve_filled": round(s.get("progress", 0.0), 3),
                   "market_cap_usd": round(price * (s.get("supply") or SUPPLY) * self.sol_usd), "fees_each_side": s.get("tax"),
                   "move_since_launch": round(price / s["p0"] - 1, 3) if s.get("p0") else None,
                   "move_last_minute": round(price / s["price_1m"] - 1, 3) if s.get("price_1m") else None,
                   "below_high_by": round(1 - price / s["peak"], 3) if s.get("peak") else None,
                   "volume_sol": round(s.get("vol_sol", 0.0), 1), "volume_sol_last_minute": round(s.get("vol_1m", 0.0), 1),
                   "buys": s.get("buys"), "sells": s.get("sells"), "liquidity_usd": s.get("liquidity_usd"),
                   "dev_buy_sol": s.get("dev_sol"), "coins_by_this_dev_seen": self.creators.get(s.get("creator") or "", 0),
                   "same_ticker_seen": self.tickers.get(str(s.get("symbol")).lower(), 0),
                   "learner_expects": {e: round(mu, 3) for e, (mu, _sd) in pred.items()},
                   "playbook": self.playbook, "recent_trades_this_stage": recent}
        self._submit(("review", case, dossier))

    def _submit(self, job: tuple) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._work, name="trench-ai", daemon=True)
            self._worker.start()
        try:
            self._jobs.put_nowait(job)
        except queue.Full:
            self.counts["ai_skipped"] += 1

    def _work(self) -> None:
        while True:
            kind, case, data = self._jobs.get()
            try:
                out = self.llm.review(data) if kind == "review" else self.llm.playbook(data["current"], data["trades"])
                self._done.put((kind, case, data, out))
            except Exception as e:  # noqa: BLE001 - the AI is optional: a failure is noted and forgotten
                self._done.put(("error", case, data, secrets.scrub(f"{type(e).__name__}: {e}")[:200]))

    def _collect_ai(self) -> None:
        while True:
            try:
                kind, case, data, out = self._done.get_nowait()
            except queue.Empty:
                return
            if kind == "review" and out:
                pos = self.ctx.broker.positions.get(case)
                if pos is not None:
                    pos.meta["ai"] = out["stance"]           # recorded next to the trade so its judgement can be scored
                self.llm.recent.appendleft({"t": self.ctx.now(), "symbol": data.get("symbol"), "case": case, "stance": out["stance"],
                                            "summary": out["summary"], "reasons": out["reasons"], "advice_only": True})
                self.say(f"AI trader on {data.get('symbol')}: {out['stance']} - {out['summary']}", case)
            elif kind == "lesson" and out:
                self.playbook = out
                self.say("AI trader updated its playbook: " + " | ".join(out[:3]))

    # ---- housekeeping and dashboard ---------------------------------------------------------------
    def _forget(self, now: float) -> None:
        keep = set(self.states) | {p.mint for p in self.ctx.broker.positions.values()} | {c["mint"] for c in self.pending}
        self.migrated = {m: t for m, t in self.migrated.items() if m in keep or now - t < 3600.0}
        keep |= set(self.migrated)
        self.seen = {m: v for m, v in self.seen.items() if m in keep}
        self.quotes = {m: q for m, q in self.quotes.items() if m in keep}
        self.first_seen = {m: t for m, t in self.first_seen.items() if m in keep}
        self.pad_of = {m: v for m, v in self.pad_of.items() if m in keep}
        self.watch_px = {m: v for m, v in self.watch_px.items() if m in keep}
        if len(self.tickers) > 20000:
            self.tickers = Counter(dict(self.tickers.most_common(5000)))

    def _row(self, mint: str, s: dict, price: float, extra: dict) -> dict:
        return {"mint": mint, "symbol": str(s.get("symbol") or mint[:6])[:32], "pad": s.get("pad"),
                "mcap_usd": round(price * (s.get("supply") or SUPPLY) * self.sol_usd), **extra}

    def summary(self) -> dict:
        stages = {}
        for st in STAGES:
            h = [t for t in self.history if t["stage"] == st]
            learned = {e: self.shadow_sum[st][e] for e in EXITS}
            # quick exits finish first, so early averages are lopsided: name a best way to sell only once all three have 30 results
            best = max(EXITS, key=lambda e: learned[e][1] / learned[e][0]) if min(v[0] for v in learned.values()) >= 30 else None
            stages[st] = {"seen": self.counts[f"seen_{st}"], "buys": self.counts[f"buys_{st}"],
                          "open": sum(1 for _, p in self.positions() if p.meta.get("stage") == st), "closed": len(h),
                          "wins": sum(1 for t in h if t["pnl"] > 0), "pnl_usd": round(sum(t["pnl"] for t in h), 2),
                          "mean_ret": round(float(np.mean([t["ret"] for t in h])), 4) if h else None,
                          "learned_from": max(v[0] for v in learned.values()), "best_exit": best,
                          "best_exit_mean": round(learned[best][1] / learned[best][0], 4) if best else None, "picker": self.picker(st)}
        now = self.ctx.now()
        curve = [(m, s) for m, s in self.states.items() if not s["complete"] and s["is_mayhem"] != 1 and m not in self.migrated]

        def mixed(rows: list) -> list:      # pump.fun launches far more often: keep room for the other launchpads
            pads = [x for x in rows if x[1].get("pad")][:4]
            return pads + [x for x in rows if not x[1].get("pad")][:10 - len(pads)]

        almost = mixed(sorted((x for x in curve if x[1]["progress"] >= CHECKS["almost"][0]
                               and (not x[1].get("pad") or x[1]["buys"] + x[1]["sells"] > 0)), key=lambda x: -x[1]["progress"]))
        new = mixed(sorted((x for x in curve if x[1]["age_s"] < (1800 if x[1].get("pad") else 600) and x[1]["progress"] < CHECKS["almost"][0]),
                           key=lambda x: x[1]["age_s"]))
        mig = sorted((m for m in self.migrated if m in self.quotes and now - self.migrated[m] < 3600 and now - self.quotes[m]["t"] < 120),
                     key=lambda m: -self.migrated[m])[:8]
        return {"stages": stages, "past_coins": self.lesson_meta.get("coins"), "every_min": round(self.gap_s / 60.0, 1), "watching": len(self.pending), "playbook": self.playbook,
                "pads": self.pads.status() if self.pads is not None else None,
                "new": [self._row(m, s, s["price"], {"age_s": round(s["age_s"]), "curve": round(100 * s["progress"])}) for m, s in new],
                "almost": [self._row(m, s, s["price"], {"age_s": round(s["age_s"]), "curve": round(100 * s["progress"])}) for m, s in almost],
                "migrated": [self._row(m, {"pad": self.pad_of.get(m), **self.states.get(m, {}), **{k: v for k, v in self.quotes[m].items() if k == "symbol" and v}},
                                       self.quotes[m]["price_usd"] / self.sol_usd,
                                       {"ago_s": round(now - self.migrated[m]), "liquidity_usd": round(self.quotes[m].get("liquidity_usd") or 0)})
                             for m in mig]}
