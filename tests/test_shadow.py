"""The 1-minute shadow paper test: picks, settles through the shared exit simulator, and leaves the desk's state alone."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np

from swarm import shadow as SH
from swarm.market import BAR_COLS, TokenState
from swarm.rules import exit_reason

T0, SOL = 1_700_000_000.0, 100.0


def test_take_profit_only_when_the_rule_asks_for_it():
    kw = dict(price=1.2, peak=1.2, entry_price=1.0, curve=10.0, end_s=60.0, entry_s=0.0)
    assert exit_reason(SH.RULE, **kw) == "take_profit"
    assert exit_reason({k: v for k, v in SH.RULE.items() if k != "take_profit"}, **kw) is None


class Feed:
    sol_usd = SOL

    def __init__(self, prices):
        self.prices, self.known, self.watched = prices, True, []

    def exact_anchor(self, pool):
        return self.known

    def snapshots(self, pools):
        return {p: {"dex": "pump-fun", "tx_m5": 20} for p in pools}

    def candles(self, pool):
        out, prev = [], self.prices[0]
        for k, p in enumerate(self.prices):
            px = [x * 1e-9 * SOL for x in (prev, max(prev, p), min(prev, p), p)]      # market cap in SOL -> USD price per token
            out.append([T0 + 60 * k, *px, 500.0])
            prev = p
        return out

    def watch(self, pool, until):
        self.watched.append((pool, until))


def _model(tmp_path, threshold):
    """A stand-in booster: every token scores 0.5 (two constant trees are not needed to test the plumbing)."""
    import lightgbm as lgb

    from swarm.features import LIVE_FEATURES
    X = np.random.default_rng(0).random((50, len(LIVE_FEATURES)))
    y = np.arange(50) % 2
    b = lgb.train({"objective": "binary", "verbosity": -1, "min_data_in_leaf": 100}, lgb.Dataset(X, y), 1)
    d = tmp_path / "model"
    d.mkdir()
    b.save_model(str(d / "model.txt"))
    (d / "bundle.json").write_text(json.dumps({"features": LIVE_FEATURES, "threshold": threshold}))
    return d


def _engine(prices):
    tok = TokenState("MINT", "SYM", "name", T0, {"is_mayhem": 0}, {c: np.empty(0) for c in BAR_COLS})
    market = SimpleNamespace(tokens={"MINT": tok}, sol_usd=SOL, get=lambda m: tok if m == "MINT" else None)
    curve_map = {"log_mcap_sol": [float(np.log(20)), float(np.log(400))], "curve_pct": [0.0, 100.0]}
    return SimpleNamespace(ctx=SimpleNamespace(market=market), anchored={"MINT"}, pool_of={"MINT": "POOL"}, feed=Feed(prices),
                           curve_map=curve_map), tok


def test_pick_is_settled_with_the_shared_simulator_and_desk_bars_are_untouched(tmp_path):
    eng, tok = _engine([40, 40, 60, 60, 60])                          # fill at 40, take profit on the 60 bar, sold at 60
    s = SH.ShadowScalp(eng, _model(tmp_path, 0.0), tmp_path)
    s.step(T0 + 61)
    assert s.counts["picked"] == 1 and "MINT" in s.open and eng.feed.watched
    assert tok.n == 0 and tok.cols["off"].size == 0                   # M.E.R.C.U.R.Y's view is not advanced
    s.step(T0 + SH.SETTLE_AGE_S + 1)
    row = json.loads(s.log.read_text().strip())
    assert not s.open and row["exit"] == "take_profit" and row["ret_net"] > 0.4
    assert SH.ShadowScalp(eng, tmp_path / "model", tmp_path).summary()["trades"] == 1      # survives a restart


def test_below_threshold_late_and_lost_are_not_booked(tmp_path):
    model = _model(tmp_path, 2.0)
    eng, _ = _engine([40, 40])
    s = SH.ShadowScalp(eng, model, tmp_path)
    s.step(T0 + 61)
    assert s.counts["scored"] == 1 and s.counts["picked"] == 0
    s2 = SH.ShadowScalp(_engine([40, 40])[0], model, tmp_path / "model")
    s2.step(T0 + SH.T + SH.MAX_LATE_S + 1)                            # decided too close to the simulated fill
    assert s2.counts["late"] == 1 and s2.counts["picked"] == 0
    s.threshold, s.seen = 0.0, set()
    s.step(T0 + 62)
    eng.feed.known = False                                            # a restart forgot the token's history
    s.step(T0 + SH.GIVE_UP_AGE_S + 1)
    assert s.counts["lost"] == 1 and not s.open and not s.log.exists()


def test_mayhem_or_unknown_curves_are_never_scored(tmp_path):
    model = _model(tmp_path, 0.0)
    for flag in (1, None):
        eng, tok = _engine([40, 40])
        tok.meta["is_mayhem"] = flag
        s = SH.ShadowScalp(eng, model, tmp_path)
        s.step(T0 + 61)
        assert s.counts["mayhem"] == 1 and s.counts["scored"] == 0 and not s.open
