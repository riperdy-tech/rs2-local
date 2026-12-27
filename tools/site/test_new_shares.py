"""v8.4 (2026-12-27): a financial company whose read has the book growing by more than it earns gets that equity from new shares, at the market's price."""
import pytest

import decided_financial as DF

INP = {"roe": [0.17, 0.17, 0.14, 0.14, 0.14], "book_growth": [0.12, 0.40, 0.10, 0.09, 0.08], "long_run_roe": 0.12, "terminal_growth": 0.035, "fade_years": 10}


def base(now=20e6, at_end=20e6, cost=0.0, sold=0.0, **over):
    return {"R0": 300e6, "R1": 330e6, "roe0": 0.2, "shares": now, "excess_cash": -5e6, "stub_days": 360, "mid_year": True,
            "capital": {"shares": {"shares": now, "average": at_end, "at_year_end": at_end, "cost": cost, "sold": sold}}, **over}


def test_growth_within_what_is_earned_changes_nothing():
    b, inp = base(), dict(INP, book_growth=[0.12, 0.17, 0.14, 0.09, 0.08])
    assert DF.with_new_shares(b, 0.08, inp, 20.0) == (b, {})


def test_new_equity_comes_in_new_shares_at_the_price():
    b = base()
    n, rec = DF.with_new_shares(b, 0.08, INP, 20.0)
    need = 330e6 * 1.12 * (0.40 - 0.17)
    pv = need * 1.08 ** (360 / 365 + 0.5 - 2)
    assert rec["new_equity"] == pytest.approx([0, need, 0, 0, 0]) and n["excess_cash"] == pytest.approx(-5e6 + pv) and n["shares"] == pytest.approx(20e6 + pv / 20.0)
    assert b["shares"] == 20e6 and b["excess_cash"] == -5e6                                            # a copy
    old, new = DF.value_inputs(b, 0.08, INP)[0], DF.value_inputs(n, 0.08, INP)[0]
    assert new == pytest.approx((old * 20e6 + pv) / n["shares"]) and 20.0 < new < old                       # worth more than the price: issuing costs today's holders


def test_shares_issued_at_the_reads_own_value_change_nothing():
    b = base()
    own = DF.value_inputs(b, 0.08, INP)[0]
    assert DF.value_inputs(DF.with_new_shares(b, 0.08, INP, own)[0], 0.08, INP)[0] == pytest.approx(own)


def test_the_dividend_of_such_a_year_comes_from_new_shares_too():
    b = base()
    b["capital"]["dividends_year"] = 0.50
    n, rec = DF.with_new_shares(b, 0.08, INP, 20.0)
    need = 330e6 * 1.12 * (0.40 - 0.17) + 0.50 * 20e6                                                       # year 2 only: the other years pay it from what they earn
    assert rec["new_equity"] == pytest.approx([0, need, 0, 0, 0])
    b["capital"]["dividends_year"] = 50.0
    assert DF.with_new_shares(b, 0.08, INP, 20.0)[1]["new_equity"][1] == pytest.approx(330e6 * 1.12 * 0.40)      # at most what it earns


def test_only_shares_given_for_no_cash_are_taken_as_issued():
    inp = dict(INP, book_growth=[0.30, 0.10, 0.10, 0.09, 0.08])
    assert DF.with_new_shares(base(now=19e6, at_end=20e6, cost=50e6), 0.08, inp, 30.0)[1]["in_the_count"] == 0      # bought back at $50, now $30: none was issued
    assert DF.with_new_shares(base(now=23e6, cost=-30e6, sold=30e6), 0.08, inp, 20.0)[1]["in_the_count"] == 0       # sold at $10, now $20
    assert DF.with_new_shares(base(now=21e6, cost=0.5e6, sold=49.5e6), 0.08, inp, 10.0)[1]["in_the_count"] == 0    # 5m bought back for $50m beside 6m sold


def test_shares_already_in_the_count_are_not_issued_again():
    inp = dict(INP, book_growth=[0.30, 0.10, 0.10, 0.09, 0.08])
    need = 330e6 * (0.30 - 0.17)
    n, rec = DF.with_new_shares(base(now=23e6), 0.08, inp, 20.0)                                            # 3m shares, $60m, for a purchase paid in shares: covers the $42.9m
    assert rec["in_the_count"] == pytest.approx(need * 1.08 ** (360 / 365 + 0.5 - 1)) and n["shares"] == pytest.approx(23e6) and n["excess_cash"] > -5e6
    n, rec = DF.with_new_shares(base(now=23e6, cost=-60e6, sold=60e6), 0.08, inp, 20.0)                                # sold for cash, which the base holds already
    assert rec["in_the_count"] == 0 and n["shares"] > 23e6
    n, rec = DF.with_new_shares(base(now=21e6), 0.08, inp, 20.0)                                            # $20m of it
    assert rec["in_the_count"] == pytest.approx(20e6) and rec["new_shares"] == pytest.approx((need * 1.08 ** (360 / 365 + 0.5 - 1) - 20e6) / 20.0)


def test_no_price_changes_nothing():
    b = base()
    assert DF.with_new_shares(b, 0.08, INP, None) == (b, {})
