import pytest

from swarm.broker import InsufficientCash, PaperBroker


def test_round_trip_costs_money_even_at_a_flat_price():
    b = PaperBroker(start_usd=200.0, sol_usd=60.0, impact="cp")
    f = b.buy("c1", "M", "TST", 16.0, 1e-7, 40.0, 0.0, stop_pct=0.3)
    assert b.cash == pytest.approx(184.0)
    s = b.sell("c1", 1.0, 1e-7, 40.0, 60.0)
    assert not b.positions and len(b.closed) == 1
    assert b.closed[0]["ret_net"] < -0.02            # fees + tips + impact: a flat round trip must lose
    assert b.cash < 200.0 and s.net_usd > 0 and f.fee_usd > 0


def test_cannot_spend_more_than_cash():
    b = PaperBroker(start_usd=10.0)
    with pytest.raises(InsufficientCash):
        b.buy("c", "M", "T", 11.0, 1e-7, 40.0, 0.0, stop_pct=0.3)


def test_winning_trade_books_profit():
    b = PaperBroker(start_usd=200.0, sol_usd=60.0)
    b.buy("c", "M", "T", 16.0, 1e-7, 60.0, 0.0, stop_pct=0.3)
    b.sell("c", 1.0, 2e-7, 60.0, 90.0)
    assert b.closed[0]["ret_net"] > 0.5 and b.cash > 200.0


def test_equity_marks_open_positions():
    b = PaperBroker(start_usd=200.0, sol_usd=60.0)
    b.buy("c", "M", "T", 16.0, 1e-7, 60.0, 0.0, stop_pct=0.3)
    assert b.equity({"M": 1e-7}) == pytest.approx(200.0, abs=3.0)
    assert b.equity({"M": 2e-7}) > b.equity({"M": 1e-7}) + 10
