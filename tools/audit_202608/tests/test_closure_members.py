"""The premium's members: a company whose consensus earnings exceed its consensus revenue is out of the solve, and counted."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import reference_closure as rc


def est(eps, rev, key="0y"):
    return {key: {"eps": {"avg": eps}, "revenue": {"avg": rev}}}


def test_earnings_above_revenue_is_a_broken_share_basis():
    assert rc.earnings_above_revenue(est(100_000.0, 60e6), 500_000)
    assert rc.earnings_above_revenue(est(100_000.0, 60e6, "+1y"), 500_000)


def test_normal_missing_or_loss_figures_pass():
    assert not rc.earnings_above_revenue(est(2.0, 60e6), 5e6)
    assert not rc.earnings_above_revenue(est(-9.0, 60e6), 5e6)
    assert not rc.earnings_above_revenue(est(None, 60e6), 5e6)
    assert not rc.earnings_above_revenue(est(9.0, 0.0), 5e6)
    assert not rc.earnings_above_revenue({}, 5e6) and not rc.earnings_above_revenue(None, 5e6)


def test_such_a_name_is_left_out_and_counted():
    cons = [{"ticker": "AAA", "market_cap": 1e9}, {"ticker": "BBB", "market_cap": 6e4}]
    e = {"AAA": est(2.0, 60e6), "BBB": est(100_000.0, 60e6)}
    members, counts = rc.select_members(cons, e.get, 0.05, lambda t, x, erp: (10.0, 5e6 if t == "AAA" else 5e5))
    assert [m["ticker"] for m in members] == ["AAA"]
    assert counts["consensus_earnings_above_revenue"] == 1
