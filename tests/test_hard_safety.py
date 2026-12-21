"""Hard safety invariants must not be overridden by advisor reputation."""
import pytest
from swarm.agents.veronica import Veronica

@pytest.mark.parametrize("report, expected_ok, expected_reason", [
    (None, False, "safety report missing"),
    ({}, True, None),
    ({"hard_flags": []}, True, None),
    ({"hard_flags": ["rugcheck: freeze authority"]}, False, "safety veto: rugcheck: freeze authority"),
    ({"hard_flags": ["flag A", "flag B"]}, False, "safety veto: flag A"),
])
def test_hard_safety_gate_is_fail_closed_and_never_reputation_dependent(report, expected_ok, expected_reason):
    ok, reasons = Veronica.safety_gate(report)
    assert ok is expected_ok
    if expected_reason is None:
        assert reasons == []
    else:
        assert expected_reason in reasons

def test_benched_sentinel_cannot_turn_a_hard_flag_into_a_pass():
    # No ledger/reputation argument exists on this gate by design.
    ok, reasons = Veronica.safety_gate({"hard_flags": ["rugcheck: freeze authority"]})
    assert not ok
    assert reasons == ["safety veto: rugcheck: freeze authority"]


def test_redteam_veto_is_not_overridden_by_benched_advisor_reputation():
    from types import SimpleNamespace

    agent = object.__new__(Veronica)
    agent.proposals = {"case-1": {"mint": "mint-1", "stop_pct": 0.3, "size_usd": 10.0}}
    agent.ctx = SimpleNamespace(
        records={"case-1": {}},
        funnel={"st_redteam_in": 0, "vetoed": 0, "st_redteam_pass": 0},
    )
    sent = []
    agent.say = lambda kind, payload, **kwargs: sent.append((kind, payload, kwargs))

    agent._decide({"case": "case-1", "mint": "mint-1", "stance": "veto", "size_mult": 0.0,
                   "reasons": ["unsafe liquidity"], "source": "rules"})

    assert sent[0][1]["action"] == "skip"
    assert agent.ctx.funnel["vetoed"] == 1
    assert agent.ctx.funnel["st_redteam_pass"] == 0
