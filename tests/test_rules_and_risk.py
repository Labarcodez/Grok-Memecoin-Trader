import numpy as np

from swarm import risk
from swarm.policy import DEFAULT_POLICY, PolicyStore, apply_profile
from swarm.rules import exit_reason, simulate_path


RULE = DEFAULT_POLICY["exit"]


def test_exit_rule_order():
    kw = dict(price=1.0, peak=1.0, entry_price=1.0, curve=10.0, end_s=100.0, entry_s=0.0)
    assert exit_reason(RULE, **kw) is None
    assert exit_reason(RULE, **{**kw, "curve": 95.0}) == "curve_exit"
    assert exit_reason(RULE, **{**kw, "peak": 1.3}) == "trail_stop"
    assert exit_reason(RULE, **{**kw, "price": 0.6, "peak": 0.6}) == "hard_stop"
    assert exit_reason(RULE, **{**kw, "end_s": 31 * 60}) == "time_stop"
    assert exit_reason(RULE, **{**kw, "curve": 95.0, "peak": 2.0}) == "curve_exit"       # curve exit outranks trail


def test_simulate_path_trail_stop():
    offs = np.arange(0, 600, 60.0)
    closes = np.array([1, 1, 1, 1.5, 2.0, 1.6, 1.5, 1.4, 1.4, 1.4]) * 1e-7
    r, why, hold = simulate_path(RULE, offs, closes, np.full(10, 20.0), np.full(10, 40.0), 120)
    assert why == "trail_stop" and np.isfinite(r)


def test_sizing_respects_caps():
    pol = PolicyStore().policy
    s = risk.size_usd(pol, 200.0, 0)
    assert 5.0 <= s <= 0.08 * 200.0 + 1e-9                       # smaller of the 8% notional cap and the 2% risk cap / 30% stop
    assert s == min(0.08 * 200.0, 0.02 * 200.0 / 0.30)
    assert risk.size_usd(pol, 200.0, 8) == 0.0                   # sizes ramp to zero at the position cap
    why = risk.portfolio_check(pol, equity=200.0, cash=200.0, open_positions=[{"value_usd": 90.0, "creator": 1, "category": "dog"}] * 1,
                               size=16.0, creator=1, category="dog", day_start_equity=200.0, peak_equity=200.0)
    assert any("creator" in w for w in why)
    pol = apply_profile(pol, "guarded")                          # v0.5 settings: only this profile has loss halts
    halt = risk.portfolio_check(pol, equity=170.0, cash=170.0, open_positions=[], size=10.0, creator=None, category="other",
                                day_start_equity=200.0, peak_equity=200.0)
    assert any("daily loss halt" in w for w in halt)


def test_policy_changes_bump_version_and_log(tmp_path):
    st = PolicyStore(tmp_path / "p.json", tmp_path / "h.jsonl")
    v = st.apply([{"path": "exit.trail_pullback", "new": 0.2}], why="test")
    base = PolicyStore().policy["version"]
    major_minor, patch = base.rsplit(".", 1)
    assert v == f"{major_minor}.{int(patch) + 1}" and st.get("exit.trail_pullback") == 0.2
    assert (tmp_path / "h.jsonl").read_text().count("\n") == 1
    assert PolicyStore(tmp_path / "p.json").get("exit.trail_pullback") == 0.2
