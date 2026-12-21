"""End-to-end: a synthetic launch goes through the real agents on a simulated clock. No network, no corpus."""
import numpy as np

from swarm.desk import BAR_ORDER, build_desk
from swarm.engine import ReplayEngine
from swarm.market import BAR_COLS, TokenState

SOL = 60.0


def make_token(mint, t0, drift=0.02, n=31, trades=8):
    off = np.arange(n) * 60.0
    price = 3e-8 * np.cumprod(np.full(n, 1 + drift))
    mcap = price * 1e9
    curve = np.clip(100 * (np.sqrt(32.19 * mcap) / 85.0), 0, 110)
    cols = {"off": off, "trade_count": np.full(n, float(trades)), "buy_volume_sol": np.full(n, 1.0), "sell_volume_sol": np.full(n, 0.4),
            "price_open": price / (1 + drift), "price_high": price * 1.01, "price_low": price / (1 + drift) * 0.99, "price_close": price,
            "curve": curve, "mcap": mcap, "v_sol": np.sqrt(32.19 * mcap), "largest_buy_sol": np.full(n, 0.3), "unique_wallets": np.full(n, 5.0)}
    assert set(cols) == set(BAR_COLS)
    return TokenState(mint, "TST", "Test Token", t0, {"creator_id": 1, "is_mayhem": 0, "creator_past_tokens": 0.0, "creator_past_rugs": 0.0,
                                                          "initial_buy_sol": 1.0, "dev_buy_pct": 3.0}, cols, 0, None, None)


class FakeCT:
    def __init__(self, state, grad=False, s2g=None):
        self.state, self.grad, self.s2g, self.split = state, grad, s2g, "test"


class FakeSource:
    def __init__(self, toks):
        self.toks = toks

    def tokens(self):
        yield from self.toks

    def truth_row(self, mint):
        for t in self.toks:
            if t.state.mint == mint:
                return t.grad, t.s2g, t.state.created_ts
        return None


def run(tmp_path, toks, parity=True):
    src = FakeSource(toks)
    ctx = build_desk(mode="replay", data_dir=tmp_path, sol_usd=SOL, parity=parity, log_bus=True, t0=toks[0].state.created_ts - 5)
    ctx.raise_errors = True                                 # an agent bug must fail the test, not be swallowed
    ReplayEngine(ctx, src, BAR_ORDER).run()
    return ctx


def test_parity_desk_buys_and_closes_with_costs(tmp_path):
    ctx = run(tmp_path, [FakeCT(make_token("MINT111111", 1_800_000_000.0))])
    # parity mode treats each (token, decision time) as its own sample, exactly like the offline evaluation: T=120 and T=300
    assert sorted(c["case"].split(":")[1] for c in ctx.broker.closed) == ["120", "300"] and not ctx.broker.positions
    c = ctx.broker.closed[0]
    assert c["reason"] in ("no_more_bars", "trail_stop", "curve_exit", "time_stop")
    assert c["cost_usd"] > 0 and c["hold_s"] > 0
    kinds = {k for (_, k) in ctx.bus.counts}
    assert {"candidate", "scores", "decision", "fill"} <= kinds           # the conversation really happened on the bus


def test_gated_desk_refuses_a_flat_token(tmp_path):
    # production policy: a token that does nothing has a calibrated graduation probability far below the gate
    ctx = run(tmp_path, [FakeCT(make_token("MINT222222", 1_800_000_000.0, drift=0.0))], parity=False)
    assert not ctx.broker.closed and not ctx.broker.positions
    assert ctx.funnel["candidates"] >= 1 and ctx.funnel["entries"] == 0


def test_inactive_launch_is_rejected_before_scoring(tmp_path):
    ctx = run(tmp_path, [FakeCT(make_token("MINT333333", 1_800_000_000.0, trades=0))], parity=False)
    assert ctx.funnel["rejected_inactive"] >= 1 and ctx.funnel["candidates"] == 0


def test_replay_is_deterministic(tmp_path):
    a = run(tmp_path / "a", [FakeCT(make_token("MINT444444", 1_800_000_000.0))])
    b = run(tmp_path / "b", [FakeCT(make_token("MINT444444", 1_800_000_000.0))])
    assert [round(c["ret_net"], 12) for c in a.broker.closed] == [round(c["ret_net"], 12) for c in b.broker.closed]


def test_caps_hold_when_many_candidates_arrive_together(tmp_path):
    """Orders sit in a 60 s latency window before they become positions; the position cap must count them or a burst of candidates
    would each see 'nothing open' and together overshoot every limit."""
    toks = [FakeCT(make_token(f"BURST{i:05d}", 1_800_000_000.0 + i, drift=0.03)) for i in range(14)]
    for t in toks:
        t.state.meta["creator_id"] = 100 + int(t.state.mint[-2:])         # distinct creators: only the position cap can bind
    src = FakeSource(toks)
    ctx = build_desk(mode="replay", data_dir=tmp_path, sol_usd=SOL, log_bus=False, t0=toks[0].state.created_ts - 5)
    for k in ("120", "300"):
        ctx.policy.policy["entry"]["launch"]["min_p_grad"][k] = 0.0           # test the risk caps, not the model gate
    ctx.policy.policy["redteam"]["enabled"] = False
    ctx.policy.policy["learner"]["enabled"] = False                            # S.A.G.E would (rightly) abstain: this test is about the caps
    ctx.policy.policy["entry"]["launch"].update({"max_anomaly": 10.0, "max_copycat_sim": 10.0, "reject_degraded": False})
    ctx.policy.policy["limits"]["max_open_per_category"] = 99
    ctx.raise_errors = True
    ReplayEngine(ctx, src, BAR_ORDER).run()
    fills = sorted(ctx.broker.fills, key=lambda f: (f.t, 0 if f.side == "sell" else 1))
    open_, peak = set(), 0
    for f in fills:
        open_.add(f.case) if f.side == "buy" else open_.discard(f.case)
        peak = max(peak, len(open_))
    assert len(ctx.broker.closed) >= 5                                         # it did trade
    assert peak <= ctx.policy.get("limits.max_positions")


def test_snapshot_survives_live_style_bars_without_trade_counts(tmp_path):
    """Live candles carry no trade counts (NaN): the dashboard writer must show 'unknown', not crash."""
    import numpy as np
    toks = [FakeCT(make_token(f"LIVE{i:06d}", 1_800_000_000.0 + i * 10, drift=0.02)) for i in range(4)]
    for t in toks:
        t.state.cols["trade_count"][:] = np.nan
        t.state.meta["trades_by_T"] = 40
    ctx = build_desk(mode="replay", data_dir=tmp_path, sol_usd=SOL, log_bus=False, t0=toks[0].state.created_ts - 5)
    ctx.raise_errors = True
    ReplayEngine(ctx, FakeSource(toks), BAR_ORDER).run()
    snap = ctx.agents["J.A.R.V.I.S"].snapshot()
    assert "trending" in snap and "columns" in snap


def test_every_trade_has_its_whole_conversation_logged(tmp_path):
    """The dashboard promises 'exactly what the bots said': a trade's dialogue must include the model, risk, red team and executor."""
    import json
    ctx = run(tmp_path, [FakeCT(make_token("TALK000001", 1_800_000_000.0))])
    snap = ctx.agents["J.A.R.V.I.S"].snapshot()
    assert ctx.broker.closed
    case = ctx.broker.closed[0]["case"]
    lines = (snap["dialogues"].get(case) or {}).get("lines") or []
    speakers = {x["from"] for x in lines}
    assert {"O.R.A.C.L.E", "V.E.R.O.N.I.C.A", "A.P.O.L.L.O", "M.E.R.C.U.R.Y"} <= speakers
    assert all("payload" in x and "text" in x for x in lines)
    rows = [json.loads(x) for x in (tmp_path / "trade_log.jsonl").read_text().splitlines()]
    assert len(rows) == len(ctx.broker.closed) and rows[0]["dialogue"]
    assert snap["bus_tail"] and "payload" in snap["bus_tail"][-1]
