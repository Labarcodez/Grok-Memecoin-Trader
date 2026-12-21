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
