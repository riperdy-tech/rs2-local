"""The stress value (qwen_c/value/stress.py): what a share is worth at the profit companies with this record and this price went on to earn."""
import pytest

from qwen_c.value import stress

ENDS = ("2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31")
REV = dict(zip(ENDS, (800e6, 850e6, 900e6, 950e6, 1000e6)))
OI = {e: .1 * r for e, r in REV.items()}
MID = stress.table()["market"]["middle"]
INP = {"rev_growth": [.05] * 5, "op_margin": [.10, .11, .12, .13, .14], "long_run_op_margin": .12}


def _traits(**k):
    a = dict(revenue=REV, operating_income=OI, fy0=ENDS[-1], family="operating", sales=1000e6, net_debt=0.0)
    return stress.traits(**{**a, **k})


def test_the_traits_are_the_filed_record():
    t = _traits()
    assert t["average"] == pytest.approx(.1) and t["now"] == pytest.approx(.1) and t["growth"] == pytest.approx(1000 / 950 - 1) and t["commodity"] is False


def test_fiscal_years_of_52_and_53_weeks_are_years():
    ends = ("2022-01-01", "2022-12-31", "2023-12-30", "2024-12-28", "2026-01-03")
    t = _traits(revenue=dict(zip(ends, REV.values())), operating_income=dict(zip(ends, OI.values())), fy0=ends[-1])
    assert "missing" not in t and t["average"] == pytest.approx(.1)


@pytest.mark.parametrize("change, why", [({"family": "bank"}, "kind"), ({"sic": 2836}, "kind"), ({"operating_income": {ENDS[-1]: 1e8}}, "years"),
                                         ({"operating_income": {e: .005 * r for e, r in REV.items()}}, "profit")])
def test_what_cannot_be_tested_says_why(change, why):
    assert _traits(**change) == {"missing": why}
    assert stress.value({"version": stress.VERSION, "missing": why}, 1e9, MID) == (None, why)


def test_a_lower_price_means_a_lower_profit_later_and_never_ends_the_test():
    t = _traits(net_debt=-900e6)
    caps = (8e9, 4e9, 2e9, 1.2e9, 1e9, .8e9, .5e9)
    ps = [stress.profit(t, c, MID) for c in caps]
    assert all(a >= b for a, b in zip(ps, ps[1:])) and ps[0] > ps[2] > 0


def test_a_fall_of_the_whole_market_changes_nothing():
    t = _traits()
    assert stress.profit(t, 2e9, MID) == pytest.approx(stress.profit(t, 1e9, MID + .6931471805599453))


def test_the_margins_are_led_down_in_steps_and_the_long_run_margin_is_not_cut_twice():
    j = stress.led(INP, .5)
    assert j["op_margin"] == pytest.approx([.09, .088, .084, .078, .07]) and j["rev_growth"] == INP["rev_growth"]
    assert j["long_run_op_margin"] == pytest.approx(.07)                                                 # the reader's .12 held to year 5's
    assert stress.led(dict(INP, long_run_op_margin=.05), .5)["long_run_op_margin"] == pytest.approx(.05)  # already lower: left
    assert stress.led(dict(INP, long_run_op_margin=.20), .5)["long_run_op_margin"] == pytest.approx(.10)  # above year 5's: moves with it
    assert stress.led(INP, 1.0) == INP


def test_the_value_lies_between_the_stored_steps_and_never_above_the_readers():
    rec = stress.record(_traits(), 1000e6, INP, lambda i: 100 * i["op_margin"][-1] / .14)
    assert rec["values"][-1] == pytest.approx(100) and rec["values"][0] == 0 and rec["own_profit"] == pytest.approx(1000e6 * 1.05 ** 5 * .14)
    for cap in (3e8, 1e9, 2e9, 1e11):
        v, why = stress.value(rec, cap, MID)
        f = min(1.0, stress.profit(rec["traits"], cap, MID) / rec["own_profit"])
        assert why is None and v == pytest.approx(100 * f)
    assert stress.value(rec, 1e11, MID)[0] == pytest.approx(100)
    assert stress.value(None, 1e9, MID) == (None, "old")


def test_a_margin_the_desk_refuses_leaves_nothing():
    rec = stress.record(_traits(), 1000e6, INP, lambda i: None if i["op_margin"][-1] < .05 else 10.0)
    assert rec["values"][0] == 0 and rec["values"][-1] == 10


def test_the_middle_of_the_market_needs_enough_companies():
    row = (2e9, [(r, o) for r, o in zip(REV.values(), OI.values())], 0.0)
    assert stress.middle([row] * 10) == (MID, 10)
    m, n = stress.middle([row] * stress.LEAST_COMPANIES + [(1e8, row[1], 0.0), (2e9, row[1][:2], 0.0), (None, row[1], 0.0)])
    assert n == stress.LEAST_COMPANIES and m == pytest.approx(-2.995732273553991)                        # 100 of average profit over 2,000


def test_the_table_is_what_the_docstring_says():
    t = stress.table()
    assert t["cases"] == 6403 and len(t["coef"]) == len(t["terms"]) == 8 and t["coef"][6] < 0 and abs(t["coef"][7]) < abs(t["coef"][6])
