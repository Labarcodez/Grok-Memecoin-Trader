from __future__ import annotations

import json
import math
import time
from collections import Counter, OrderedDict, deque
from pathlib import Path

import numpy as np

from swarm import secrets
from swarm.agents.base import Agent
from swarm.fsutil import replace_retry
from swarm.schemas import describe

SUPPLY = 1e9
HIGHLIGHT_KINDS = {"fill", "exit_signal", "edge", "policy_update", "param_proposal", "validation", "digest", "note", "outcome", "order", "mood", "reward", "life"}
STAGES = [("NEW PAIR", "F.R.I.D.A.Y", "scan"), ("SAFETY", "S.E.N.T.I.N.E.L", "safety"), ("MODEL", "O.R.A.C.L.E", "model"),
          ("TAPE + NARRATIVE", "S.P.E.C.T.E.R / H.O.M.E.R", "tape"), ("RISK", "V.E.R.O.N.I.C.A", "risk"), ("RED TEAM", "K.A.R.E.N", "redteam"),
          ("BUY", "A.P.O.L.L.O", "buy"), ("SELL", "M.E.R.C.U.R.Y", "sell")]


def _i(x):
    """int or None: live candles have no trade counts, so a NaN must show as 'unknown', never crash the writer."""
    try:
        x = float(x)
        return int(x) if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _trim(o, depth: int = 0):
    """Display copy of a bus payload: the same fields, with long lists/strings shortened so the log stays readable and small."""
    if isinstance(o, dict):
        return {k: _trim(v, depth + 1) for k, v in list(o.items())[:40]}
    if isinstance(o, (list, tuple)):
        v = [_trim(x, depth + 1) for x in o[:12]]
        return v + [f"... +{len(o) - 12} more"] if len(o) > 12 else v
    if isinstance(o, float):
        return round(o, 6) if math.isfinite(o) and abs(o) >= 1e-3 else (o if math.isfinite(o) else None)
    if isinstance(o, str):
        return o if len(o) <= 300 else o[:300] + "..."
    return o


def _f(x, nd=6):
    try:
        x = float(x)
        return round(x, nd) if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


class Jarvis(Agent):
    name = "J.A.R.V.I.S"
    role = "Coordinator: keeps the shared picture (state.json for the dashboard), writes the hourly digest, reads the desk's mood"
    kind = "hybrid"
    subscribes = ("*",)

    def __init__(self, ctx, state_path=None, every_s: float = 300.0, frames_dir=None, frame_every_s: float = 0.0, label: str = ""):
        super().__init__(ctx)
        self.state_path = Path(state_path) if state_path else None
        self.frames_dir = Path(frames_dir) if frames_dir else None
        self.frame_every_s, self.every_s, self.label = frame_every_s, every_s, label
        self.errors: dict | None = None                  # the desk loop's latest failure, for the dashboard
        self._next_write = 0.0
        self._next_frame = 0.0
        self._next_digest = 0.0
        self.chatter: deque = deque(maxlen=600)          # everything except per-token outcome labels (those would flood it)
        self.outcomes: deque = deque(maxlen=80)
        self.highlights: deque = deque(maxlen=300)
        self.newest: deque = deque(maxlen=40)
        self.bars12h: deque = deque()
        self.trade_paths: dict[str, dict] = {}
        self.fills: deque = deque(maxlen=200)
        self.equity_series: list[list] = []
        self.banners: deque = deque(maxlen=12)
        self.shadow = None                                # optional forward paper test (swarm/shadow.py)
        self.mkt_counts = Counter()
        self.t_first: float | None = None
        self.frames: list[dict] = []
        self.digests: deque = deque(maxlen=48)
        self.creators: dict = {}
        # every message about one case (one deliberation) is kept briefly; cases that become interesting (approved, red-teamed, traded, or a
        # near miss that passed the model gate) are promoted so the dashboard can show the whole conversation behind each trade
        self.recent_cases: OrderedDict = OrderedDict()
        self.kept_cases: OrderedDict = OrderedDict()
        self.trade_log_path = (self.state_path.parent / "trade_log.jsonl") if self.state_path else None
        ctx.bus.persist_filter = self._persist

    # ---- bus tap --------------------------------------------------------------------------------
    @staticmethod
    def _persist(m) -> bool:
        if m.kind in HIGHLIGHT_KINDS:
            return True
        if m.kind in ("proposal", "decision", "challenge"):
            return bool(m.payload.get("approve")) or m.payload.get("action") == "enter" or m.kind == "challenge"
        return False

    def handle(self, m) -> None:
        if m.kind == "heartbeat" or m.sender == self.name and m.kind == "digest":
            pass
        p, k = m.payload, m.kind
        line = {"id": m.id, "t": m.ts, "from": m.sender, "to": m.to, "topic": m.topic, "kind": k, "case": m.corr, "reply_to": m.reply_to,
                "text": describe(k, {**p, "symbol": p.get("symbol") or self._sym(p["mint"])} if p.get("mint") else p), "payload": _trim(p)}
        (self.outcomes if k == "outcome" else self.chatter).append(line)
        if m.corr and k not in ("heartbeat", "digest"):
            self._keep(m.corr, line, k, p)
        interesting = k in HIGHLIGHT_KINDS or (k == "proposal" and p.get("approve")) or (k == "decision" and p.get("action") == "enter") \
            or k == "challenge" or (k == "valuation" and p.get("action") in ("enter", "probe"))
        if interesting:
            self.highlights.append(line)
        if k == "fill":
            self.fills.append({**{x: p.get(x) for x in ("order_id", "case", "mint", "side", "price", "qty", "usd", "t", "fee_usd", "tip_usd", "impact_bps", "reason", "venue")},
                               "symbol": self._sym(p["mint"])})
            if p["side"] == "sell" and p["case"] not in self.ctx.broker.positions and self.ctx.broker.closed:
                c = next((x for x in reversed(self.ctx.broker.closed[-12:]) if x["case"] == p["case"]), None)   # two sells can land in one drain
                if c is not None:
                    self._remember_path(c)
                    self._log_trade(c)
                    ret, usd = c["ret_net"], c["pnl_usd"]
                    self.banners.appendleft({"t": m.ts, "symbol": c["symbol"], "kind": "SOLD" if usd >= 0 else "STOPPED", "pnl_usd": usd,
                                             "ret": ret, "reason": c["reason"]})
        if k == "proposal" and not p.get("approve") or k == "scores":
            pass

    def _keep(self, case: str, line: dict, k: str, p: dict) -> None:
        kept = self.kept_cases.get(case)
        if kept is not None:
            kept.append(line)
        else:
            buf = self.recent_cases.get(case)
            if buf is None:
                buf = self.recent_cases[case] = []
                while len(self.recent_cases) > 700:
                    self.recent_cases.popitem(last=False)
            buf.append(line)
        promote = (k in ("challenge", "order", "fill", "exit_signal") or (k == "proposal" and p.get("approve"))
                   or (k == "decision" and p.get("action") == "enter"))
        if not promote and k == "proposal":                                   # near miss: cleared the model gate, stopped later
            promote = bool((self.ctx.records.get(case, {}).get("gates") or {}).get("model"))
        if promote and case not in self.kept_cases:
            self.kept_cases[case] = self.recent_cases.pop(case, [])
            open_cases = set(self.ctx.broker.positions)
            while len(self.kept_cases) > 160:
                victim = next((c for c in self.kept_cases if c not in open_cases), None)
                if victim is None:
                    break
                self.kept_cases.pop(victim)

    def _log_trade(self, closed: dict) -> None:
        """Append-only record of every paper trade together with everything the bots said about it (never rewritten)."""
        if self.trade_log_path is None:
            return
        lines = self.kept_cases.get(closed["case"], [])
        rec = self.ctx.records.get(closed["case"], {})
        row = {"trade": self._trade_row(closed), "scores": _trim(rec.get("scores")), "gates": rec.get("gates"), "dialogue": lines}
        try:
            self.trade_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.trade_log_path.open("a") as fh:
                fh.write(json.dumps(_scrub(row), default=float, separators=(",", ":")) + "\n")
        except OSError:
            pass

    def _sym(self, mint: str) -> str:
        t = self.ctx.market.get(mint)
        return t.symbol if t else mint[:6]

    # ---- market taps (called by the engine) ------------------------------------------------------
    def on_new_token(self, tok) -> None:
        self.t_first = self.t_first or tok.created_ts
        self.newest.append(tok.mint)
        cid = tok.meta.get("creator_id")
        if cid is not None:
            c = self.creators.setdefault(cid, {"launches": 0, "rugs": tok.meta.get("creator_past_rugs"), "past": tok.meta.get("creator_past_tokens"), "last": 0})
            c["launches"] += 1
            c["last"] = tok.created_ts
        self.mkt_counts["launches"] += 1

    def on_bar(self, tok, k: int) -> None:
        c = tok.cols
        end = tok.created_ts + float(c["off"][k]) + 60.0
        vol = float(c["buy_volume_sol"][k] + c["sell_volume_sol"][k])
        tx = float(c["trade_count"][k])                                       # NaN on live candles (the feed has no counts)
        self.bars12h.append((end, tok.mint, vol if math.isfinite(vol) else 0.0, tx if math.isfinite(tx) else 0.0,
                             float(c["price_open"][k]), float(c["price_close"][k])))
        while self.bars12h and self.bars12h[0][0] < self.ctx.now() - 12 * 3600:
            self.bars12h.popleft()

    def on_tick(self, now: float) -> None:
        if self.t_first is None:
            return
        if now >= self._next_write:
            self._next_write = now + self.every_s
            self.equity_series.append([round(now), round(self.ctx.equity(), 4)])
            if len(self.equity_series) > 4000:
                self.equity_series = self.equity_series[::2]
        if now >= self._next_digest:
            if self._next_digest:
                self._digest(now)
            self._next_digest = now + 3600
        if self.frames_dir and self.frame_every_s and now >= self._next_frame:
            self._next_frame = now + self.frame_every_s
            self.frames.append(self.snapshot(light=True))

    def _digest(self, now: float) -> None:
        f, w = self.ctx.funnel, self.ctx.agents["W.A.R.D.E.N"].summary
        text = (f"Hour digest: {f['checked']} decision points checked so far, {f['entries']} entered, {f['exits']} closed; equity ${self.ctx.equity():.2f} "
                f"(start ${self.ctx.broker.start_usd:.0f}); edge monitor: {w.get('status', 'collecting')} on {w.get('n_trades', 0)} closed trades.")
        llm = getattr(self.ctx, "llm", None)
        if llm is not None and getattr(llm, "enabled", False):
            r = self.guard(llm.digest, {"funnel": dict(f), "edge": {k: w.get(k) for k in ("status", "n_trades", "mean_ret", "ci_lo", "ci_hi")}})
            if r:
                text = r
        self.digests.appendleft({"t": now, "text": text})
        self.say("digest", {"text": text, "stats": {"checked": f["checked"], "entries": f["entries"], "exits": f["exits"], "equity": self.ctx.equity()}})

    # ---- helpers ---------------------------------------------------------------------------------
    def _remember_path(self, c: dict) -> None:
        tok = self.ctx.market.get(c["mint"])
        if tok is None or not tok.n:
            return
        b = tok.bars()
        cs = [[round(tok.created_ts + float(b["off"][i])), _f(b["price_open"][i], 12), _f(b["price_high"][i], 12), _f(b["price_low"][i], 12),
               _f(b["price_close"][i], 12), _f(b["buy_volume_sol"][i] + b["sell_volume_sol"][i], 4), _f(b["curve"][i], 2)] for i in range(tok.n)]
        mk = [{"t": f["t"], "side": f["side"], "price": f["price"], "reason": f["reason"]} for f in self.fills if f["case"] == c["case"]]
        self.trade_paths[c["case"]] = {"case": c["case"], "mint": c["mint"], "symbol": tok.symbol, "name": tok.name, "created_ts": tok.created_ts,
                                       "candles": cs, "markers": mk, "entry_price": c["entry_price"], "grad_ts": tok.grad_ts}
        while len(self.trade_paths) > 60:
            self.trade_paths.pop(next(iter(self.trade_paths)))

    @staticmethod
    def _tx(tok, b) -> int | None:
        """Trades seen so far: summed from bars when they carry counts (replay), else the feed's own 5-minute count (live), else unknown."""
        tc = np.asarray(b["trade_count"][: tok.n], float)
        if np.isfinite(tc).any():
            return _i(np.nansum(tc))
        return _i((tok.meta or {}).get("trades_by_T"))

    def _tok_card(self, tok, status: str | None = None, extra: dict | None = None) -> dict | None:
        if tok is None or not tok.n:
            return None
        b = tok.cols
        i = tok.n - 1
        sol = self.ctx.market.sol_usd
        vol = float(np.nansum(b["buy_volume_sol"][: tok.n] + b["sell_volume_sol"][: tok.n]))
        d = {"mint": tok.mint, "symbol": tok.symbol, "name": tok.name, "mcap_usd": _f(b["mcap"][i] * sol, 0), "vol_usd": _f(vol * sol, 0),
             "age_s": _f(self.ctx.now() - tok.created_ts, 0), "tx": self._tx(tok, b),
             "curve": _f(min(float(b["curve"][i]), 100.0), 1), "price": _f(b["price_close"][i], 12), "status": status,
             "grad": tok.grad_ts is not None}
        if extra:
            d.update(extra)
        return d

    def _trending(self, now: float) -> dict:
        out = {}
        sol = self.ctx.market.sol_usd
        for label, w in (("5M", 300), ("1H", 3600), ("4H", 4 * 3600), ("12H", 12 * 3600)):
            agg: dict = {}
            for t, mint, vol, tx, po, pc in self.bars12h:
                if t < now - w:
                    continue
                a = agg.get(mint)
                if a is None:
                    agg[mint] = [vol, tx, po, pc]
                else:
                    a[0] += vol
                    a[1] += tx
                    a[3] = pc
            rows = sorted(agg.items(), key=lambda kv: -kv[1][0])[:10]
            res = []
            for mint, (vol, tx, po, pc) in rows:
                tk = self.ctx.market.get(mint)
                res.append({"mint": mint, "symbol": tk.symbol if tk else mint[:6], "vol_usd": _f(vol * sol, 0), "tx": _i(tx) if tx else None,
                            "chg": _f(pc / po - 1, 4) if po > 0 else None,
                            "mcap_usd": _f(tk.cols["mcap"][tk.n - 1] * sol, 0) if tk and tk.n else None,
                            "curve": _f(min(float(tk.cols["curve"][tk.n - 1]), 100), 1) if tk and tk.n else None})
            out[label] = res
        return out

    def _position_cards(self) -> list[dict]:
        ctx, sol = self.ctx, self.ctx.market.sol_usd
        out = []
        for case, p in ctx.broker.positions.items():
            tok = ctx.market.get(p.mint)
            price = tok.mark_price(ctx.now()) if tok and (tok.n or tok.live_spot) else p.entry_spot
            meta = p.meta or {}
            val = ctx.broker.mark(p, price)
            out.append({"case": case, "mint": p.mint, "symbol": p.symbol, "name": tok.name if tok else p.symbol, "opened_t": p.opened_t,
                        "entry_price": p.entry_price, "entry_mcap_usd": _f(p.entry_spot * SUPPLY * sol, 0), "mcap_usd": _f(price * SUPPLY * sol, 0),
                        "price": price, "value_usd": _f(val, 2), "cost_usd": _f(p.cost_usd, 2), "pnl_usd": _f(val - p.cost_usd, 2),
                        "pnl_pct": _f(val / p.cost_usd - 1, 4), "peak": p.peak_price, "stop_price": p.entry_spot * (1 - p.stop_pct) if meta.get("lane") == "trench" else p.peak_price * (1 - ctx.policy.get("exit.trail_pullback")),
                        "curve": _f(min(float(tok.cols["curve"][tok.n - 1]), 100), 1) if tok and tok.n else None,
                        "hold_s": _f(ctx.now() - p.opened_t, 0), "stage": meta.get("stage"), "style": meta.get("style"), "pad": meta.get("pad")})
        return out

    def _focus(self, positions: list[dict]) -> dict | None:
        ctx = self.ctx
        if positions:
            pos = max(positions, key=lambda x: x["opened_t"])
            tok = ctx.market.get(pos["mint"])
            if tok and tok.n:
                b = tok.bars()
                cs = [[round(tok.created_ts + float(b["off"][i])), _f(b["price_open"][i], 12), _f(b["price_high"][i], 12), _f(b["price_low"][i], 12),
                       _f(b["price_close"][i], 12), _f(b["buy_volume_sol"][i] + b["sell_volume_sol"][i], 4), _f(b["curve"][i], 2)] for i in range(tok.n)]
                mk = [{"t": f["t"], "side": f["side"], "price": f["price"], "reason": f["reason"]} for f in self.fills if f["case"] == pos["case"]]
                return {"holding": True, "case": pos["case"], "mint": pos["mint"], "symbol": tok.symbol, "name": tok.name, "created_ts": tok.created_ts,
                        "candles": cs, "markers": mk, "entry_price": pos["entry_price"], "grad_ts": tok.grad_ts, "position": pos}
        if self.trade_paths:
            last = list(self.trade_paths.values())[-1]
            return {**last, "holding": False}
        return None

    # ---- the snapshot ---------------------------------------------------------------------------
    trenches = None                  # set by the CLI: the three-stage paper trader (swarm/trenches.py)
    feed_status_fn = None            # set by the CLI: a zero-argument callable returning the live feed's status dict
    quote_fn = None                  # set by the CLI: pools -> snapshot dicts that cost nothing to read (the on-chain feed's memory)

    def _new_deploys(self) -> list[dict]:
        """The newest launches. Candles are only built at decision time, so a fresh launch is shown from the feed's live quote."""
        ctx = self.ctx
        toks = [t for t in (ctx.market.get(m) for m in list(self.newest)[-14:][::-1]) if t is not None]
        quotes = {}
        if self.quote_fn is not None:
            try:
                quotes = self.quote_fn([t.meta["pool"] for t in toks if not t.n and t.meta.get("pool")])
            except Exception:  # noqa: BLE001 - a quote read must never break the state write
                quotes = {}
        out = []
        for t in toks:
            may = t.meta.get("is_mayhem") in (1, True)
            if t.n:
                out.append({**self._tok_card(t), "mayhem": may})
                continue
            q = quotes.get(t.meta.get("pool")) or {}
            born = t.meta.get("created_exact_ts") or t.created_ts
            out.append({"mint": t.mint, "symbol": t.symbol, "name": t.name, "mayhem": may, "grad": False, "status": None,
                        "age_s": _f(ctx.now() - born, 0), "tx": _i(q["tx_m5"]) if q else None,
                        "mcap_usd": _f(q["price_usd"] * SUPPLY, 0) if q else None, "vol_usd": _f(q["vol_h1_usd"], 0) if q else None})
        return out

    def _llm_state(self) -> dict:
        llm = getattr(self.ctx, "llm", None)
        if llm is None:
            return {"on": False, "ok": False, "label": "off: no AI model connected, rules only", "reviews": [], "scorecard": None}
        card = {}
        for name, stances in (("objected", ("veto", "downgrade")), ("accepted", ("accept",))):
            rets = [float(c["ret_net"]) for c in self.ctx.broker.closed if (c.get("meta") or {}).get("ai") in stances]
            card[name] = {"trades": len(rets), "mean": float(np.mean(rets)) if rets else None}
        return {**llm.status(), "reviews": list(llm.recent), "scorecard": card}

    def _desk_state(self) -> dict:
        ctx = self.ctx
        mind = ctx.agents.get("D.A.R.W.I.N")
        until = mind.affect.cooldown_until if mind is not None and mind.affect.cooling(ctx.now()) else None
        return {"cooldown_until": until, "trading_enabled": bool(ctx.flags.get("trading_enabled", True)), "halted": bool(ctx.flags.get("halted"))}

    def _feed_status(self):
        fn = self.feed_status_fn
        if fn is None:
            return None
        try:
            return _scrub(fn())
        except Exception:  # noqa: BLE001 - a status read must never break the state write
            return None

    def snapshot(self, light: bool = False) -> dict:
        ctx = self.ctx
        now = ctx.now()
        sol = ctx.market.sol_usd
        br = ctx.broker
        warden = ctx.agents["W.A.R.D.E.N"]
        eq = ctx.equity()
        pos = self._position_cards()
        wins = sum(1 for c in br.closed if c["pnl_usd"] > 0)
        f = ctx.funnel
        stages = []
        for label, who, key in STAGES:
            if key == "scan":
                stages.append({"label": label, "agent": who, "in": f["checked"], "pass": max(0, f["checked"] - f["rejected_inactive"] - f["rejected_already_graduated"])})
            elif key == "buy":
                stages.append({"label": label, "agent": who, "in": f["st_redteam_pass"], "pass": f["entries"]})
            elif key == "sell":
                stages.append({"label": label, "agent": who, "in": f["entries"], "pass": f["exits"]})
            else:
                stages.append({"label": label, "agent": who, "in": f[f"st_{key}_in"], "pass": f[f"st_{key}_pass"]})
        # columns
        new_deploys = self._new_deploys()
        near = [t for t in ctx.market.tokens.values() if t.n and t.grad_ts is None and float(t.cols["curve"][t.n - 1]) >= 55]
        near.sort(key=lambda t: -float(t.cols["curve"][t.n - 1]))
        near_cards = [c for c in (self._tok_card(t) for t in near[:12]) if c]
        recs = sorted((r for r in ctx.records.values() if r.get("decided_t") is not None), key=lambda r: -r["decided_t"])[:14]
        pairs = []
        for r in recs:
            tok = ctx.market.get(r["mint"])
            st = "SNIPED" if r.get("traded") else ("PAPER-ORDER" if (r.get("decision") or {}).get("action") == "enter" else
                                                   ("REJECTED" if r.get("first_fail") else "CHECKING"))
            card = self._tok_card(tok, st, {"case": r["case"], "p_grad": _f((r.get("scores") or {}).get("p_grad"), 4), "T": r["T"], "fail": r.get("first_fail"),
                                            "why": ((r.get("proposal") or {}).get("reasons") or [None])[0]}) or {"symbol": r["symbol"], "mint": r["mint"], "status": st}
            pairs.append(card)
        snap = {
            "meta": {"mode": ctx.mode, "label": self.label, "sim_time": now, "generated_at": time.time(), "policy_version": ctx.policy.version,
                     "paper_only": True, "sol_usd_assumed": sol, "started": self.t_first, "schema": 3, "profile": ctx.policy.policy.get("profile"),
                     "flags": dict(ctx.flags), "feed": self._feed_status(), "errors": self.errors},
            "balance": {"equity_usd": _f(eq, 2), "start_usd": br.start_usd, "cash_usd": _f(br.cash, 2), "open_value_usd": _f(eq - br.cash, 2),
                        "pnl_usd": _f(eq - br.start_usd, 2), "pnl_pct": _f(eq / br.start_usd - 1, 4), "multiple": _f(eq / br.start_usd, 3),
                        "n_trades": len(br.closed), "wins": wins, "losses": len(br.closed) - wins,
                        "realized_usd": _f(sum(c["pnl_usd"] for c in br.closed), 2), "n_open": len(br.positions)},
            "pipeline": {"stages": stages, "checked": f["checked"], "sniped": f["entries"], "rejected": f["rejected"] + f["vetoed"],
                         "new_pairs": f["new_pairs"], "missed_window": f["missed_window"]},
            "columns": {"new_deploys": new_deploys, "near_migration": near_cards, "new_pairs": pairs},
            "positions": pos,
            "desk": self._desk_state(),
            "trenches": self.trenches.summary() if self.trenches is not None else None,
            "llm": self._llm_state(),
            "focus": self._focus(pos),
            "banners": list(self.banners)[:6],
            "chatter": list(self.highlights)[-60:] if light else list(self.highlights)[-200:],
            "edge": {**warden.summary, "equity_curve": self.equity_series[-600:]} if warden.summary else {"status": "collecting", "n_trades": 0},
            "minds": self._minds(light),
        }
        if light:
            snap["trades"] = [self._trade_row(c) for c in br.closed[-30:]][::-1]
            snap["transactions"] = list(self.fills)[-30:][::-1]
            snap["trending"] = self._trending(now)
            snap["launchers"] = self._launchers(now)
            return snap
        snap.update({
            "trades": [self._trade_row(c) for c in br.closed[-300:]][::-1],
            "transactions": list(self.fills)[-100:][::-1],
            "trending": self._trending(now),
            "launchers": self._launchers(now),
            "bus_tail": sorted(list(self.chatter)[-260:] + list(self.outcomes)[-40:], key=lambda x: x["id"]),
            "dialogues": self._dialogues(),
            "paths": list(self.trade_paths.values())[-40:],
            "network": self._network(),
            "model_lab": self._lab(),
            "shadow": self.shadow.summary() if self.shadow is not None else None,
            "digests": list(self.digests)[:12],
            "funnel_raw": dict(f),
            "market": {"tokens_in_memory": len(ctx.market.tokens), "launches_seen": self.mkt_counts["launches"]},
        })
        return snap

    def _minds(self, light: bool) -> dict | None:
        """Mood, reward ledger, lives and the learner's state: the 'inner life' of the desk, as plain numbers."""
        d, sg = self.ctx.agents.get("D.A.R.W.I.N"), self.ctx.agents.get("S.A.G.E")
        if d is None:
            return None
        out = {"darwin": d.snapshot(), "sage": sg.snapshot() if sg is not None else None, "profile": self.ctx.policy.policy.get("profile")}
        if light:
            out["darwin"].pop("history", None)
            if out["sage"]:
                out["sage"].pop("calibration", None)
        return out

    def _dialogues(self) -> dict:
        """Whole conversations behind open positions, the latest closed trades, and the latest near misses."""
        ctx = self.ctx
        want = list(ctx.broker.positions)
        want += [c["case"] for c in ctx.broker.closed[-40:][::-1]]
        want += [c for c in list(self.kept_cases)[::-1] if c not in want][:30]
        out = {}
        for case in want:
            lines = self.kept_cases.get(case)
            if not lines:
                continue
            rec = ctx.records.get(case, {})
            tok = ctx.market.get(rec.get("mint", "")) if rec else None
            out[case] = {"symbol": rec.get("symbol") or (tok.symbol if tok else case[:6]), "mint": rec.get("mint"), "T": rec.get("T"),
                         "traded": bool(rec.get("traded")), "first_fail": rec.get("first_fail"), "gates": rec.get("gates"),
                         "open": case in ctx.broker.positions, "lines": lines[-40:]}
        return out

    @staticmethod
    def _trade_row(c: dict) -> dict:
        return {"case": c["case"], "mint": c["mint"], "symbol": c["symbol"], "opened_t": c["opened_t"], "closed_t": c["closed_t"], "cost_usd": _f(c["cost_usd"], 2),
                "pnl_usd": _f(c["pnl_usd"], 2), "ret": _f(c["ret_net"], 4), "reason": c["reason"], "hold_s": _f(c["hold_s"], 0),
                "stage": (c.get("meta") or {}).get("stage"), "style": (c.get("meta") or {}).get("style"), "pad": (c.get("meta") or {}).get("pad")}

    def _launchers(self, now: float) -> list[dict]:
        rows = [(cid, c) for cid, c in self.creators.items() if now - c["last"] <= 12 * 3600]
        rows.sort(key=lambda kv: -kv[1]["launches"])
        return [{"creator": f"#{str(cid)[-6:]}", "launches_12h": c["launches"], "past_tokens": c["past"], "past_rugs": c["rugs"]} for cid, c in rows[:12]]

    def _network(self) -> dict:
        ctx = self.ctx
        tr = ctx.bus.traffic()
        return {"nodes": [{**a.status(), "role": a.role, "kind": a.kind, "subscribes": list(a.subscribes)} for a in ctx.agents.values()], "edges": tr["edges"][:80], "kinds": tr["kinds"][:60],
                "messages_total": sum(n for _, n in ctx.bus.counts.items())}

    def _lab(self) -> dict:
        ctx = self.ctx
        orc, ev, at = ctx.agents["O.R.A.C.L.E"], ctx.agents["E.V.O.L.V.E"], ctx.agents["A.T.L.A.S"]
        hist = []
        hp = ctx.data_dir / "policy_history.jsonl"
        if hp.exists():
            hist = [json.loads(x) for x in hp.read_text().splitlines()[-20:]]
        return {
            "models": [{"name": n, "available": True} for n in orc.available() if n.startswith(("launch_T", "postgrad"))],
            "reliability": orc.ref.get("reliability", {}), "feature_ranges": {T: list(v.keys()) for T, v in orc.ref.get("features", {}).items()},
            "labels": {str(T): ev.n_labelled[T] for T in ev.labels}, "psi": {str(T): _f(v, 4) for T, v in ev.psi.items()},
            "proposals": ev.proposals[-12:], "validations": at.log[-12:], "policy_history": hist, "recal": ctx.policy.get("model.recal"),
            "gate": ctx.policy.get("entry.launch.min_p_grad"), "exit_rule": ctx.policy.get("exit"), "limits": ctx.policy.get("limits"),
            "regime_shift": bool(ctx.flags.get("regime_shift")),
            "offline_eval": _offline_eval(),
        }

    def write(self, path: Path | None = None, light: bool = False) -> Path | None:
        path = Path(path) if path else self.state_path
        if path is None:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        snap = self.snapshot(light=light)
        tmp = path.with_suffix(".tmp")
        text = json.dumps(snap, default=float, separators=(",", ":"), allow_nan=False) if _nan_safe(snap) else json.dumps(_scrub(snap), default=float, separators=(",", ":"))
        tmp.write_text(secrets.scrub_json_text(text))      # the state file is published: no API key may ever be in it
        try:
            replace_retry(tmp, path)
        except PermissionError:          # a reader kept the file open for the whole retry window: skip this write, the next step writes again
            self.write_skips = getattr(self, "write_skips", 0) + 1
            return path
        if self.frames_dir and self.frames:
            self.frames_dir.mkdir(parents=True, exist_ok=True)
            (self.frames_dir / "frames.json").write_text(json.dumps({"n": len(self.frames), "frames": [_scrub(x) for x in self.frames]}, default=float, separators=(",", ":")))
        return path


def _offline_eval() -> dict | None:
    """Headline numbers of the offline evaluation shipped with the vendored models (ml/reports), shown on the Model Lab."""
    import swarm
    f = swarm.ML / "reports" / "headline.json"
    return json.loads(f.read_text()) if f.exists() else None


def _scrub(o):
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _scrub(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_scrub(v) for v in o]
    return o


def _nan_safe(o) -> bool:
    try:
        json.dumps(o, default=float, allow_nan=False)
        return True
    except ValueError:
        return False
    except TypeError:
        return False
