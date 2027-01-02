"""tracked.py: the debt that adds up, its refinancing, the tax path and the flat other items (operator and outside review 2026-12-24). Synthetic numbers only."""
import math

import pytest

from qwen_c.value import desk, tracked as T

R0, G = 100.0, 0.05


def d(**over):
    rev = [R0 * (1 + G) ** t for t in range(6)]
    x = {"revenue": rev, "op_margin": [0.15] * 5, "op_margin_long": 0.14, "capex": [0.06 * v for v in rev[1:]], "d_ratio": 0.04, "ppe": None, "w": 0.10, "p_ratio": 0.0, "rou_ratio": 0.0,
         "amort_schedule": [2.0, 1.0], "amort_thereafter": 0.0, "other": 0.0, "nci": 0.0, "interest0": 2.0, "kd": 0.04, "delta": 0.3, "tau": 0.25, "tau_long": 0.21, "rf": 0.045,
         "r": 0.09, "g_T": 0.03, "F": 8, "ronic0": 0.20, "ronic_T": 0.13, "shares": 10.0, "excess_cash": 5.0, "stub_days": 100, "real_estate": False, "mid_year": True}
    return dict(x, **over)


def run(**over):
    x = d(**over)
    v = T.value(x)
    T.recompute(x, v)
    return v


def test_interest_is_paid_on_what_is_owed_and_debt_grows_by_its_share_of_the_investment():
    v = run()
    x = d()
    assert v["debt"][0] == pytest.approx(2.0 / 0.04)
    net = [x["capex"][t] - v["da_path"][t] + 0.10 * (x["revenue"][t + 1] - x["revenue"][t]) for t in range(5)]
    for t in range(5):
        assert v["debt"][t + 1] - v["debt"][t] == pytest.approx(0.3 * net[t])
    t, kd, tau = 1, v["kd_from"] + (v["kd_to"] - v["kd_from"]) / 10, 0.25 - 0.04 / 5
    want = (0.15 * x["revenue"][1] + 2.0) * (1 - tau) - net[0] + v["debt"][1] - v["debt"][0] - kd * (1 - tau) * (v["debt"][0] + v["debt"][1]) / 2 + tau * 2.0
    assert v["flows_all"][0] == pytest.approx(want)


def test_a_release_of_capital_repays_debt_and_debt_never_goes_under_zero():
    v = run(capex=[1.0] * 5)
    assert v["debt"][5] < v["debt"][1] < v["debt"][0]
    assert min(run(capex=[0.0] * 5, delta=0.95, d_ratio=0.2)["debt"]) == 0.0


def test_the_new_rate_comes_from_the_coverage_at_that_rate_so_a_cheap_old_coupon_cannot_make_a_deep_debt_look_safe():
    safe, deep = run(), run(interest0=9.0, kd=0.02)                     # 450 of debt on about 17 of operating profit
    assert safe["kd_to"] == pytest.approx(0.045 + T.spread(safe["coverage"], -0.005, R0)) and safe["coverage"] > 5
    # own spread .02 - .045 = -.025; sales of 100 are held at 2.5e8: .0176 - .260*.025 + .372*.0509 - .0025*ln(1/8) - .0036 of level = .0316334
    assert deep["kd_to"] == pytest.approx(0.045 + 0.0316334, abs=1e-7) and deep["coverage"] < 1


def test_a_debt_dear_for_its_countries_is_not_refinanced_without_them_and_a_cheap_one_is_not_made_dearer():
    dear = dict(kd=0.16, interest0=8.0)
    plain, abroad, capped = run(**dear), run(country_debt=0.03, **dear), run(country_debt=0.30, **dear)
    assert abroad["kd_to"] == pytest.approx(0.045 + T.spread(abroad["coverage"], 0.16 - 0.045, R0) + 0.03) and abroad["value_per_share"] < plain["value_per_share"]
    assert capped["kd_to"] == pytest.approx(0.16)                        # never above the filed rate
    assert run(country_debt=0.03) == run() == run(country_debt=0.0)      # filed at 4%: its lenders ask nothing for the countries
    em = run(country_debt=0.03, em_borrower=True)                        # a company of such countries with old cheap bonds: refinanced at what they cost now
    assert em["kd_to"] == pytest.approx(0.045 + T.spread(em["coverage"], 0.04 - 0.045 - 0.03, R0) + 0.03) and em["value_per_share"] < run()["value_per_share"]


def test_a_convertibles_coupon_says_nothing_about_what_the_market_will_ask():
    known, coupon, fees = run(kd=0.012, interest0=0.6), run(kd=0.005, interest0=0.25), run(kd=0.30, interest0=15.0)      # 50 of debt each
    assert known["kd_to"] == pytest.approx(0.045 + T.spread(known["coverage"], 0.012 - 0.045, R0))
    assert coupon["kd_to"] == pytest.approx(0.045 + T.spread(coupon["coverage"], None, R0)) and coupon["kd_to"] > known["kd_to"]
    assert fees["kd_to"] == pytest.approx(coupon["kd_to"], abs=1e-6)
    em = run(kd=0.005, interest0=0.25, country_debt=0.03, em_borrower=True)                                              # its countries' part is put on top once
    assert em["kd_to"] == pytest.approx(0.045 + T.spread(em["coverage"], None, R0) + 0.03)


def test_a_spread_without_an_own_one_leads_to_itself_and_the_level_is_moved_once():
    level = 0.0116 - T.BAA_THEN + T.LEVEL_GAP
    s = T.spread(4.25, None, 2e9, baa=0.0116) - level                                                                    # (.0176 + .372 x .0111) / (1 - .260)
    assert s == pytest.approx((.0176 + .372 * .0111) / .740) and T.spread(4.25, s, 2e9, baa=0.0116) - level == pytest.approx(s)
    assert T.spread(0.5, None, 1.0) < T.OWN_SPREAD[1] and T.spread(0.5, None, 1.0, real_estate=True) < T.OWN_SPREAD[1]   # never past what was fitted


def test_the_spread_by_hand():
    assert T.spread(1.0, 0.02, 2e9) == pytest.approx(0.0381348)                     # -.0036 + .0176 + .260*.02 + .372*.0509
    assert T.spread(6.0, 0.01, 2e10) == pytest.approx(0.0139497, abs=1e-7)          # -.0036 + .0176 + .260*.01 + .372*.00835 - .0025*ln 10
    assert T.spread(3.0, 0.02, 2e9, True) == pytest.approx(0.02120435)             # real estate: -.0036 + .0091 + .449*.02 + .293*.02295


def test_a_utility_under_rate_regulation_refinances_at_a_spread_its_coverage_does_not_move():
    s = lambda c, **k: T.spread(c, 0.02, 2e9, regulated=True, **k)                                                      # noqa: E731
    assert s(1.0) == s(3.0) == s(12.0) == pytest.approx(0.02244)                                                       # -.0036 + .0223 + .187*.02
    assert s(2.1) < T.spread(2.1, 0.02, 2e9) and s(2.1, baa=0.0152) == pytest.approx(0.02244 - 0.0064)
    weak = {"interest0": 7.0, "kd": 0.05}
    general, own_rule = run(**weak), run(**weak, regulated=True)
    assert general["coverage"] < 3 and own_rule["kd_to"] < general["kd_to"] and own_rule["value_per_share"] > general["value_per_share"]


def test_the_level_moves_one_for_one_with_the_markets_own_spread():
    assert T.spread(1.0, 0.02, 2e9, baa=0.0152) == pytest.approx(0.0381348 - 0.0064) and T.spread(3.0, 0.02, 2e9, True, baa=0.0316) == pytest.approx(0.02120435 + 0.0100)
    assert T.spread(1.0, 0.02, 2e9, baa=0.0216) == pytest.approx(T.spread(1.0, 0.02, 2e9))
    assert run(baa=0.0316, kd=0.09, interest0=100.0)["kd_to"] - run(kd=0.09, interest0=100.0)["kd_to"] == pytest.approx(0.01)


def test_the_spread_falls_as_coverage_rises_and_never_jumps():
    for re in (False, True):
        s = [T.spread(i / 100, 0.02, 2e9, re) for i in range(-100, 2001)]
        assert all(0 <= a - b < 0.0002 for a, b in zip(s, s[1:])) and s[0] > s[-1]


def test_the_spread_rises_with_the_own_spread_and_falls_with_sales_inside_what_was_fitted():
    assert T.spread(3.0, 0.04, 2e9) > T.spread(3.0, 0.02, 2e9) and T.spread(3.0, 0.02, 2e10) < T.spread(3.0, 0.02, 2e9)
    assert T.spread(1.0, 0.5, 2e9) == T.spread(1.0, 0.10, 2e9) and T.spread(1.0, -0.5, 2e9) == T.spread(1.0, -0.03, 2e9)
    assert T.spread(1.0, 0.02, 1e6) == T.spread(1.0, 0.02, 2.5e8) and T.spread(1.0, 0.02, 1e13) == T.spread(1.0, 0.02, 1e11)


def test_the_spread_is_never_under_its_floor_and_real_estate_has_a_line_of_its_own_without_sales():
    assert T.spread(100.0, -0.03, 1e11) == T.SPREAD_MIN == 0.0040
    assert T.spread(3.0, 0.02, 1e9, True) == T.spread(3.0, 0.02, 9e10, True) != T.spread(3.0, 0.02, 2e9)


def test_an_emerging_borrowers_country_part_is_taken_out_of_its_own_spread_and_added_once():
    v = run(kd=0.09, interest0=100.0, country_debt=0.03, em_borrower=True, treasury_sold=0.035)
    # own .09 - .035 - .03 = .025; coverage under 1.5; .0176 + .260*.025 + .372*.0509 - .0025*ln(1/8) - .0036 = .0446334, then + rf .045 + country .03
    assert v["coverage"] < 1.5 and v["kd_to"] == pytest.approx(0.1196334, abs=1e-7)


def test_without_the_treasury_of_the_years_the_debt_was_sold_in_todays_stands_in():
    deep = dict(kd=0.09, interest0=100.0)
    assert run(treasury_sold=None, **deep) == run(treasury_sold=0.045, **deep) == run(**deep)
    assert run(treasury_sold=0.0, **deep)["kd_to"] - run(**deep)["kd_to"] == pytest.approx(0.260 * 0.045)        # a filed 0.0 is a rate


def test_no_debt_and_no_growth_of_it_is_the_menus_own_arithmetic():
    x = d(interest0=0.0, delta=0.0, tau_long=0.25)
    v = T.value(x)
    T.recompute(x, v)
    one = 1 - 0.25
    m = desk.value_operating({"H": 0, "revenue": x["revenue"], "margin": [(0.15 * x["revenue"][t] + a) * one / x["revenue"][t] for t, a in enumerate((2.0, 1.0, 0.0, 0.0, 0.0), 1)], "m_long": 0.14 * one, "capex": x["capex"], "d_ratio": 0.04, "ppe": None, "w": 0.10, "p_ratio": 0.0,
                              "rou_ratio": 0.0, "amort_schedule": [2.0, 1.0], "amort_thereafter": 0.0, "delta": 0.0, "kd": 0.04, "tau": 0.25, "r": 0.09, "g_T": 0.03, "F": 8, "ronic0": 0.20,
                              "ronic_T": 0.13, "shares": 10.0, "excess_cash": 5.0, "stub_days": 100, "real_estate": False, "mid_year": True})
    assert v["value_per_share"] == pytest.approx(m["value_per_share"], rel=1e-12)


def test_other_items_stay_flat_in_dollars_for_ever():
    a, b = run(interest0=0.0, delta=0.0), run(interest0=0.0, delta=0.0, other=1.0)        # without debt: what is left is the item itself
    n, r = a["n_years"], 0.09
    grown = [1.0 * (1 - (0.25 - 0.04 * min(1.0, t / 5))) for t in range(1, n + 1)]
    flat = sum(x / (1 + r) ** t for t, x in enumerate(grown[:5], 1))
    assert b["pv_levels"] == pytest.approx(a["pv_levels"] - flat)
    assert a["tv"] - b["tv"] == pytest.approx(0.79 / r)                  # not 0.79 / (r - g)


def test_a_negative_debt_or_a_broken_schedule_is_an_engine_defect():
    x, v = d(), T.value(d())
    for bad in (dict(v, value_per_share=v["value_per_share"] * 1.001), dict(v, debt=[v["debt"][0]] + [y * 1.01 for y in v["debt"][1:]]), dict(v, flows_all=[v["flows_all"][0] + 1] + v["flows_all"][1:])):
        with pytest.raises(AssertionError):
            T.recompute(x, bad)


@pytest.mark.parametrize("over,code", [({"g_T": 0.09}, "rate_not_above_terminal_growth"), ({"ronic_T": 0.03}, "ronic_not_above_growth"), ({"shares": 0}, "shares_unavailable"), ({"F": 0}, "input_invalid")])
def test_refusals(over, code):
    with pytest.raises(T.DeskRefusal) as e:
        T.value(d(**over))
    assert e.value.code == code


ENDS = ["2023-12-31", "2024-12-31", "2025-12-31"]


def rates(*xs, pre=10.0):
    return {e: 100.0 for e in ENDS}, {e: pre for e in ENDS}, {e: pre * x for e, x in zip(ENDS, xs) if x is not None}


def test_a_steady_tax_rate_lasts_and_one_that_jumps_goes_to_the_level():
    to, rec = T.tax_long(0.12, *rates(0.12, 0.12, 0.12), "2025-12-31")
    assert to == pytest.approx(0.12) and rec["weight"] == 1.0
    to, rec = T.tax_long(0.05, *rates(0.05, 0.20, 0.35), "2025-12-31")
    w = math.exp(-0.30 / 0.15)
    assert to == pytest.approx(w * 0.05 + (1 - w) * 0.209) and rec["basis"] == "three_years"


def test_a_short_or_thin_tax_record_a_tax_law_of_its_own_and_a_rate_outside_the_history():
    assert T.tax_long(0.10, *rates(None, 0.1, 0.1), "2025-12-31")[1]["weight"] == 0.35
    assert T.tax_long(0.10, *rates(0.1, 0.1, 0.1, pre=1.0), "2025-12-31")[1]["weight"] == 0.15      # a pretax margin of 1%: its rates say nothing
    assert T.tax_long(0.02, *rates(0.0, 0.3, 0.1), "2025-12-31", own_law=True)[0] == 0.02
    assert T.tax_long(0.70, *rates(0.7, 0.3, 0.1), "2025-12-31")[0] == 0.70


def test_a_flow_of_nearly_nothing_in_dollars_is_no_engine_defect():
    """2027-01-02: billions less billions leave a flow of about 0, and the rounding of sales is more than a billionth of that flow."""
    def big(m):
        x = d(interest0=0.0, delta=0.0, op_margin=[m] + [0.15] * 4)
        return dict(x, **{k: [1e9 * y for y in x[k]] for k in ("revenue", "capex", "amort_schedule")}, shares=1e9, excess_cash=5e9)
    first = lambda m: T.value(big(m))["flows_all"][0]                                                                  # noqa: E731
    lo, hi = -0.5, 0.5
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if first(mid) < 0 else (lo, mid)
    assert abs(first(lo)) < 1e-3
    for k in range(40):
        x = big(lo + k * 1e-16)
        T.recompute(x, T.value(x))
