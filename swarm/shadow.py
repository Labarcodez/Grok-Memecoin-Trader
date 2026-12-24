"""Forward paper test of the 1-minute "quick sell" candidate (ml/scripts/train_scalp.py), run beside the desk.

It never touches the desk's bankroll, positions or agents. For every launch on the on-chain feed it scores the token 60 s after
launch; a pick is settled about 14 minutes later by replaying the closed bars through the same ``simulate_path`` the model was
trained with (fill one minute after the decision, fees, tips and price impact included), and appended to
``data/shadow_scalp.jsonl``. Paper only: nothing here can place an order.

Only exact launch-second bars are used (the training bars are cut that way), so it pauses on the GeckoTerminal fallback.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from mememl.live import features as LF
from swarm.features import launch_features
from swarm.fsutil import replace_retry
from swarm.learn import stats as S
from swarm.market import BAR_COLS
from swarm.rules import simulate_path

T = 60
RULE = {"trail_pullback": 0.15, "hard_stop": 0.10, "curve_exit_pct": 80.0, "max_hold_min": 10, "dead_tape_min": 4}
TAKE_PROFIT = 1.10
RULE["take_profit"] = TAKE_PROFIT
MAX_LATE_S = 45.0              # a decision later than this would be too close to the simulated fill at T + 60 s
SETTLE_AGE_S = T + 60 + RULE["max_hold_min"] * 60 + 120
GIVE_UP_AGE_S = 2700.0
MIN_TRADES = 5


class ShadowScalp:
    def __init__(self, engine, model_dir: str | Path, data_dir: str | Path):
        import lightgbm as lgb

        self.eng = engine
        meta = json.loads((Path(model_dir) / "bundle.json").read_text())
        self.model = lgb.Booster(model_file=str(Path(model_dir) / "model.txt"))
        self.features, self.threshold, self.offline = meta["features"], float(meta["threshold"]), meta.get("offline", {})
        self.log = Path(data_dir) / "shadow_scalp.jsonl"
        self.state_file = Path(data_dir) / "shadow_scalp_state.json"
        st = json.loads(self.state_file.read_text()) if self.state_file.exists() else {}
        self.open: dict[str, dict] = st.get("open", {})
        self.counts = {"scored": 0, "picked": 0, "lost": 0, "late": 0, "mayhem": 0, **st.get("counts", {})}
        self.seen: set[str] = set(st.get("seen", []))
        self.returns, self.recent = [], []
        if self.log.exists():
            for line in self.log.read_text().splitlines():
                r = json.loads(line)
                self.returns.append(float(r["ret_net"]))
                self.recent = (self.recent + [r])[-8:]

    # ---- one pass, called by the live loop ---------------------------------------------------------
    def step(self, now: float) -> None:
        changed = self._decide(now)
        changed = self._settle(now) or changed
        if changed:
            self._save()

    def _bars(self, pool: str, created_ts: float, now: float, horizon: float) -> dict | None:
        """This test's own copy of a token's closed bars. The desk's ``TokenState`` is left alone on purpose: advancing it here would
        make M.E.R.C.U.R.Y skip bars of an open position."""
        eng = self.eng
        sol = float(eng.feed.sol_usd or eng.ctx.market.sol_usd)
        if not eng.feed.exact_anchor(pool):
            return None
        df = LF.candles_to_bars(pool, eng.feed.candles(pool), created_ts, sol, eng.curve_map, horizon_s=horizon, anchor=created_ts)
        if df is None or not len(df):
            return None
        off = df["off"].to_numpy(dtype=float)
        keep = (off + 60 <= horizon) & (created_ts + off + 60 <= now + 1e-9)
        return {c: df[c].to_numpy(dtype=float)[keep] for c in BAR_COLS} if keep.any() else None

    def _decide(self, now: float) -> bool:
        eng, due = self.eng, []
        for mint in eng.anchored:
            tok = eng.ctx.market.get(mint)
            if tok is None or mint in self.seen or not T <= now - tok.created_ts <= 600:
                continue
            self.seen.add(mint)
            if tok.meta.get("is_mayhem") != 0:          # trained and evaluated on standard-curve launches only
                self.counts["mayhem"] += 1
                continue
            if now - (tok.created_ts + T) > MAX_LATE_S:
                self.counts["late"] += 1
                continue
            due.append(tok)
        if not due:
            return False
        snaps = eng.feed.snapshots([eng.pool_of[t.mint] for t in due])
        for tok in due:
            pool = eng.pool_of[tok.mint]
            sn = snaps.get(pool)
            if sn is None or sn.get("dex") != "pump-fun" or (sn.get("tx_m5") or 0) < MIN_TRADES:
                continue
            bars = self._bars(pool, tok.created_ts, now, T)
            feats = launch_features(bars, T) if bars else None
            if feats is None:
                continue
            self.counts["scored"] += 1
            score = float(self.model.predict(np.array([[feats[f] for f in self.features]], float))[0])
            if score >= self.threshold:
                self.counts["picked"] += 1
                self.open[tok.mint] = {"pool": pool, "symbol": tok.symbol, "created_ts": tok.created_ts, "score": score, "decided_t": now}
                watch = getattr(eng.feed, "watch", None)
                if watch:
                    watch(pool, tok.created_ts + SETTLE_AGE_S + 120)
        return True

    def _settle(self, now: float) -> bool:
        changed = False
        for mint, p in list(self.open.items()):
            age = now - p["created_ts"]
            if age < SETTLE_AGE_S:
                continue
            b = self._bars(p["pool"], p["created_ts"], now, SETTLE_AGE_S)
            res = simulate_path(RULE, b["off"], b["price_close"], b["curve"], b["v_sol"], T) if b else None
            if res is None or not np.isfinite(res[0]):
                if age < GIVE_UP_AGE_S:
                    continue
                self.counts["lost"] += 1             # e.g. a restart dropped the token's history: counted, never silently ignored
            else:
                ret, why, hold = res
                self.returns.append(float(ret))
                row = {"t": now, "mint": mint, "symbol": p["symbol"], "score": p["score"], "ret_net": float(ret), "exit": why,
                       "hold_min": round(float(hold), 2)}
                self.recent = (self.recent + [row])[-8:]
                with self.log.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(row) + "\n")
            del self.open[mint]
            changed = True
        return changed

    def _save(self) -> None:
        keep = self.seen & set(self.eng.ctx.market.tokens)
        self.seen = keep
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"open": self.open, "counts": self.counts, "seen": sorted(keep)}))
        replace_retry(tmp, self.state_file)

    # ---- reporting ---------------------------------------------------------------------------------
    def summary(self) -> dict:
        r = np.asarray(self.returns, float)
        out = {"name": "1-minute quick sell", "trades": int(len(r)), "open": len(self.open), **self.counts,
               "offline_test": self.offline.get("test"), "mean_net": None,
               "open_picks": [{"mint": m, "symbol": p["symbol"], "decided_t": p["decided_t"]} for m, p in self.open.items()],
               "recent": self.recent[::-1], "ci95": None, "mean_without_best_3": None, "win_rate": None,
               "verdict": "collecting: at least 300 closed paper trades are needed before this means anything"}
        if len(r):
            out["mean_net"], out["win_rate"] = float(r.mean()), float((r > 0).mean())
        if len(r) > 3:
            out["mean_without_best_3"] = float(np.sort(r)[:-3].mean())
        if len(r) >= 30:
            ci = S.paired_bootstrap_diff(r, np.zeros_like(r))
            out["ci95"] = [ci["lo"], ci["hi"]]
            if len(r) >= 300:
                out["verdict"] = ("profitable on paper so far" if ci["lo"] > 0 else "losing" if ci["hi"] < 0 else "no proven edge")
        return out
