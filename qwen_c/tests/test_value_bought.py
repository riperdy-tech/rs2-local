"""bought.py and what goes with it (2026-12-30): the write-offs, the working capital and the tax of businesses bought or sold since the base year. Synthetic numbers only."""
import pytest

from qwen_c.value import bought, inputs, tracked as T
from qwen_c.tests.test_value_inputs import base, facts, series
from qwen_c.tests.test_value_tracked import run

NONE = {"rest": None, "years": [None] * 5, "after": None}


def since(**over):
    """An interim report nine months after the base year in which nothing was bought."""
    return dict({"plant": (100.0, 100.0), "intangibles": (40.0, 34.0), "finite": True, "capex": 7.5, "da": 13.5, "amort": 6.0, "da_year": 18.0, "amort_year": 8.0, "schedule": NONE,
                 "elapsed": 0.75}, **over)


def own(**over):
    """A base year: plant 100 written off at 10 a year (7.5 in nine months), intangibles 40 at 8."""
    return dict({"R0": 200.0, "w": 0.1, "c_ratio": 0.05, "da_holds_amortization": True, "amort_schedule": [8.0] * 5, "amort_thereafter": 0.0,
                 "ppe": {"gross_prior": 200.0, "gross": 200.0, "net": 100.0, "da_org_0": 10.0, "rule": "vintages"}}, **over)


def events(paid=0.0, sold=0.0, stock=0.0, **over):
    return {"assets": since(**over), "market_cap": 500.0, "stock_for_companies": stock, "figures": {"acquisitions_paid": {"amount": paid}, "disposals_received": {"amount": sold}}}


def test_nothing_bought_leaves_the_base_as_it_is():
    a = own()
    assert bought.apply(a, events()) is None and a == own()


def test_bought_intangibles_run_by_the_interims_own_schedule_and_no_further_than_the_balance():
    a = own()                                                                                    # 90 now = 40 - 6 + 56 bought
    r = bought.apply(a, events(paid=60.0, intangibles=(40.0, 90.0), schedule={"rest": 5.0, "years": [20.0, 18.0, 15.0, 12.0, 10.0], "after": 10.0}))
    assert r["intangibles"]["came"] == 56.0 and a["amort_schedule"] == [11.0, 20.0, 18.0, 15.0, 12.0] and a["amort_thereafter"] == pytest.approx(20.0)
    a = own()                                                                                    # no schedule filed: the newest quarter's pace
    bought.apply(a, events(paid=60.0, intangibles=(40.0, 90.0), amort_year=24.0))
    assert a["amort_schedule"] == pytest.approx([12.0, 24.0, 24.0, 24.0, 12.0]) and a["amort_thereafter"] == 0.0
    a = own()                                                                                    # nor a pace: the old one and the usual years for what came
    bought.apply(a, events(paid=60.0, intangibles=(40.0, 90.0), amort_year=None))
    assert a["amort_schedule"][1] == pytest.approx(8.0 + 56.0 / bought.YEARS_LEFT)


def test_a_rise_nobody_paid_for_as_a_business_is_ordinary_spending():
    a = own()
    assert bought.apply(a, events(paid=20.0, intangibles=(40.0, 90.0))) is None and a == own()   # 56 came, at most 27 can have
    assert bought.apply(a, events(plant=(100.0, 150.0))) is None and a == own()


def test_a_sale_and_a_write_down_lower_the_charge_and_a_small_fall_does_not():
    for ev in (events(sold=30.0, intangibles=(40.0, 24.0), amort_year=5.0), events(intangibles=(40.0, 24.0), amort_year=5.0)):
        a = own()
        assert bought.apply(a, ev)["intangibles"]["came"] == -10.0 and a["amort_schedule"][1] == 5.0
    a = own()
    assert bought.apply(a, events(intangibles=(40.0, 28.0))) is None


def test_the_months_left_under_the_name_of_the_next_twelve_and_the_whole_year_under_that_of_the_rest():
    a = own()
    bought.apply(a, events(paid=60.0, intangibles=(40.0, 90.0), schedule={"rest": None, "years": [5.0, 20.0, 18.0, 15.0, 12.0], "after": None}))
    assert a["amort_schedule"] == [11.0, 20.0, 18.0, 15.0, 12.0]
    a = own()
    bought.apply(a, events(paid=60.0, intangibles=(40.0, 90.0), schedule={"rest": 11.0, "years": [20.0, 18.0, 15.0, 12.0, None], "after": None}))
    assert a["amort_schedule"] == [11.0, 20.0, 18.0, 15.0, 12.0]


def test_an_amortization_held_flat_becomes_a_schedule():
    a = own(amort_schedule=[0.0] * 5)
    a["ppe"].update(amort_flat=8.0, amort_left=40.0)
    bought.apply(a, events(paid=60.0, intangibles=(40.0, 90.0), amort_year=24.0))
    assert a["amort_schedule"][1] == 24.0 and "amort_flat" not in a["ppe"] and "amort_left" not in a["ppe"]


def test_bought_plant_gets_the_life_its_own_charge_tells():
    a = own()                                                                                    # 180 now = 100 + 7.5 spent - 11.5 written off + 84 bought; 24 a year now, 10 before, 0.375 for the spending
    r = bought.apply(a, events(paid=90.0, plant=(100.0, 180.0), da=17.5, da_year=32.0))["plant"]
    assert r["came"] == 84.0 and r["life_from"] == "newest_quarter" and r["life"] == pytest.approx(84.0 / (24.0 - 10.0 - 7.5 / 20.0))
    assert a["ppe"]["bought"]["first"] == pytest.approx(11.5 - 7.5 + 0.25 * 84.0 / r["life"]) and a["ppe"]["da_org_0"] == 10.0
    a = own()                                                                                    # the quarter tells nothing: a share of the company's plant life
    assert bought.apply(a, events(paid=90.0, plant=(100.0, 180.0), da=17.5, da_year=None))["plant"]["life"] == bought.LIFE_SHARE * 20.0
    a = own()                                                                                    # more than the price can have bought is not counted, far more says the figures do not fit
    assert bought.apply(a, events(paid=50.0, plant=(100.0, 180.0), da=17.5))["plant"]["counted"] == pytest.approx(67.5)
    assert bought.apply(own(), events(paid=25.0, plant=(100.0, 180.0), da=17.5)) is None


def test_debt_that_came_with_the_business_is_part_of_its_price():
    assert bought.apply(own(), events(paid=6.0, stock=4.0, plant=(100.0, 180.0), da=17.5)) is None
    assert bought.apply(own(), events(paid=6.0, stock=4.0, plant=(100.0, 180.0), da=17.5), debt=60.0)["plant"]["counted"] == 84.0


def test_plant_sold_takes_its_share_of_the_old_charge_with_it():
    a = own()
    r = bought.apply(a, events(sold=60.0, plant=(100.0, 80.0)))["plant"]
    assert r["came"] == -20.0 and r["kept"] == 0.8 and a["ppe"]["da_org_0"] == 8.0 and a["ppe"]["net"] == 80.0


def test_a_charge_that_holds_an_untold_amortization_tells_nothing_about_plant():
    assert bought.apply(own(), events(paid=60.0, amort=None, amort_year=None, da=60.0)) is None
    assert bought.apply(own(), events(paid=60.0, plant=(60.0, 112.0))) is None                    # the plant line is not all the charge is taken from


def test_money_set_aside_for_the_purchase_is_no_working_capital():
    a = own(w=0.3, cash_detail={"restricted_outside": 40.0})
    assert bought.apply(a, events(paid=50.0))["set_aside"] == 40.0 and a["w"] == pytest.approx(0.1)
    a = own(w=0.3, cash_detail={"restricted_outside": 40.0})
    assert bought.apply(a, events(paid=20.0)) is None and a["w"] == 0.3
    assert bought.apply(own(real_estate=True), events(paid=60.0, intangibles=(40.0, 90.0))) is None


# ---- the desk -------------------------------------------------------------------------------------------------------------------------
def test_bought_plant_is_written_off_once_and_then_ends():
    ppe = {"gross_prior": 60.0, "gross": 60.0, "net": 30.0, "da_org_0": 4.0, "rule": "net_rollforward"}
    assert T.bought_path(dict(ppe, bought={"amount": 20.0, "life": 4.0, "first": 3.0})) == [3.0, 5.0, 5.0, 5.0, 2.0] and T.bought_path(ppe) == T.bought_path(None) == []
    old, new = run(ppe=ppe), run(ppe=dict(ppe, bought={"amount": 70.0, "life": 7.0, "first": 7.0}))
    assert [y - x for x, y in zip(old["da_path"], new["da_path"])] == pytest.approx([7.0, 10.0, 10.0, 10.0, 10.0])
    free = [run(ppe=p, delta=0.0, interest0=0.0)["flows_all"] for p in (ppe, dict(ppe, bought={"amount": 70.0, "life": 7.0, "first": 7.0}))]
    assert [y - x for x, y in zip(*free)] == pytest.approx([7.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 3.0] + [0.0] * 5)
    assert new["value_per_share"] > old["value_per_share"]


def test_the_revenue_of_a_business_bought_takes_no_working_capital():
    a, b = run(delta=0.0, interest0=0.0)["flows_all"], run(delta=0.0, interest0=0.0, bought_revenue=[4.0, 1.0, 0.0, 0.0, 0.0])["flows_all"]
    assert [y - x for x, y in zip(a, b)][:5] == pytest.approx([0.4, 0.1, 0.0, 0.0, 0.0])


def test_amortization_without_a_tax_saving():
    a, b = run(delta=0.0, interest0=0.0), run(delta=0.0, interest0=0.0, amort_no_saving=1.0)
    tau = [0.25 - 0.04 * t / 5 for t in (1, 2)]
    assert [x - y for x, y in zip(a["flows_all"], b["flows_all"])][:3] == pytest.approx([2.0 * tau[0], 1.0 * tau[1], 0.0])
    ppe = {"gross_prior": 60.0, "gross": 60.0, "net": 30.0, "da_org_0": 4.0, "rule": "net_rollforward", "amort_flat": 3.0, "amort_left": 4.0}      # the part held flat inside the depreciation
    a, b = (run(delta=0.0, interest0=0.0, amort_schedule=[0.0] * 5, ppe=ppe, amort_no_saving=s)["flows_all"] for s in (0.0, 0.5))
    assert [x - y for x, y in zip(a, b)][:3] == pytest.approx([1.5 * tau[0], 0.5 * tau[1], 0.0])


# ---- the base year --------------------------------------------------------------------------------------------------------------------
def decided(**over):
    return inputs.base(facts(**over), market_cap=180.0, bill_rate=0.04, decided=True)


def test_an_amortization_the_depreciation_line_leaves_out_is_added_back_without_a_full_schedule():
    alone = {"da": series([4, 4.2, 4.5, 4.7, 5], tag="Depreciation"), "amort_next_4": series([]), "amort_next_5": series([]), "amort_after_5": series([]), "intangibles_finite": series([4.0])}
    b = decided(**alone)                                                                         # 1, 1, 0.8 filed of a balance of 4: 0.8 a year until it is gone
    assert b["amort_schedule"] == pytest.approx([1.0, 1.0, 0.8, 0.8, 0.4]) and b["amort_thereafter"] == pytest.approx(0.0) and not b["da_holds_amortization"]
    assert "amortization_outside_the_depreciation_line:1" in b["stamps"] and b["x0"] == pytest.approx(decided()["x0"])
    b = decided(**dict(alone, intangibles_finite=series([2.8])))                                 # the filed years are the whole balance
    assert b["amort_schedule"] == pytest.approx([1.0, 1.0, 0.8, 0.0, 0.0])
    b = decided(**dict(alone, da=series([4, 4.2, 4.5, 4.7, 5])))                                 # the line holds it: as before
    assert b["amort_schedule"] == [0.0] * 5 and b["da_holds_amortization"]
    assert base(facts(**alone))["amort_schedule"] == [0.0] * 5                                   # the older methods stay as they were


def test_a_line_under_the_amortization_its_own_schedule_tells_holds_none():
    f = {"amortization": series([]), "da": series([1, 1, 1, 1, 1]), "amort_next_1": series([6.0]), "amort_next_2": series([5.0]), "amort_next_3": series([4.0]), "amort_next_4": series([3.0]),
         "amort_next_5": series([2.0]), "amort_after_5": series([4.0]), "intangibles_finite": series([24.0])}
    b = decided(**f)
    assert b["amort_schedule"] == [6.0, 5.0, 4.0, 3.0, 2.0] and b["amort_thereafter"] == pytest.approx(4.0)
    assert decided(**dict(f, da=series([7, 7, 7, 7, 7])))["amort_schedule"] == [0.0] * 5


def test_a_balance_without_a_filed_end_runs_for_five_years():
    assert inputs.write_off_path([None] * 5, None, 3.0, None) == ([3.0] * 5, 0.0)
    assert inputs.write_off_path([None] * 5, None, 3.0, 7.0) == ([3.0, 3.0, 1.0, 0.0, 0.0], 0.0)
    assert inputs.write_off_path([3.0] * 5, None, 3.0, 20.0) == ([3.0] * 5, 5.0)


def test_the_share_without_a_tax_saving_comes_from_the_filed_deferred_taxes():
    f = lambda **k: facts(intangibles_finite=series([40.0]), **k)      # noqa: E731
    share = lambda **k: inputs.without_tax_saving(f(**k), "2025-12-31")      # noqa: E731
    assert share() == (inputs.NO_SAVING_USUAL, "usual")
    assert share(tax_liability_intangibles=series([10.0])) == (1.0, "filed") and share(tax_liability_intangibles=series([5.0])) == (0.5, "filed")
    assert share(tax_liability_intangibles=series([5.0]), tax_asset_intangibles=series([5.0])) == share(tax_asset_intangibles=series([5.0])) == (0.0, "filed")
    b = decided(intangibles_finite=series([40.0]), tax_liability_intangibles=series([10.0]))
    assert b["amort_no_saving"] == 1.0 and "amortization_without_a_tax_saving:100%_filed" in b["stamps"] and base()["amort_no_saving"] == 0.0


def test_what_was_bought_for_shares_saves_no_tax():
    a = own(amort_no_saving=0.0)                                                                 # 90 now, 56 of it bought
    bought.apply(a, events(paid=6.0, stock=54.0, intangibles=(40.0, 90.0)))
    assert a["amort_no_saving"] == pytest.approx(56.0 / 90.0)
    a = own(amort_no_saving=0.0)
    bought.apply(a, events(paid=60.0, intangibles=(40.0, 90.0)))
    assert a["amort_no_saving"] == 0.0


# ---- a schedule whose rest is not tagged (v40) ----------------------------------------------------------------------------------------
def test_what_the_schedule_leaves_of_the_balance_is_written_off_after_it():
    none = {"amort_after_5": series([])}                                                         # five years filed: 1, 1, 0.8, 0.5, 0.5 = 3.8
    b = decided(**none, intangibles_finite=series([6.0]))
    assert b["amort_schedule"] == [1.0, 1.0, 0.8, 0.5, 0.5] and b["amort_thereafter"] == pytest.approx(2.2) and "amortization_after_year5_not_filed:from_the_balance" in b["stamps"]
    assert decided(**none, intangibles_gross=series([16.0]), intangibles_written_off=series([10.0]))["amort_thereafter"] == pytest.approx(2.2)
    for over in ({}, {"intangibles_finite": series([3.9])}, {"intangibles_finite": series([3.0])}, {"intangibles": series([9.0])}):      # none, a hair, less, names kept for ever among them
        b = decided(**none, **over)
        assert b["amort_thereafter"] == 0.0 and "amortization_after_year5_not_filed" in b["stamps"]
    assert decided(intangibles_finite=series([6.0]))["amort_thereafter"] == 2.0                  # filed: as filed
    assert base(facts(**none, intangibles_finite=series([6.0])))["amort_thereafter"] == 0.0      # the older methods stay as they were


def test_a_schedule_of_under_half_of_the_charge_leaves_the_other_part_to_go_on_beside_it():
    b = decided(amort_after_5=series([]), amortization=series([2.5, 2.5, 2.5, 2.5, 2.5]), da=series([6, 6, 6, 6, 6]), intangibles_finite=series([8.0]))
    assert b["amort_schedule"] == pytest.approx([2.5, 2.5, 2.0, 0.5, 0.5]) and b["amort_thereafter"] == pytest.approx(0.0)      # 1.5 a year beside it, 4.2 in all


# ---- a business sold after the newest interim report (2026-12-30) -------------------------------------------------------------------------
def told(row, later, g, **over):
    """The proceeds `row` in the statement and `later` in a sentence, with the revenue `g` that went."""
    e = events(sold=row + later, **over)
    e["figures"]["disposals_received"]["parts"] = [{"amount": row, "id": "a", "row": True}, {"amount": later, "id": "b", "row": False}]
    return dict(e, growth_from_deals=g)


def test_what_was_sold_after_the_interim_report_leaves_with_its_share_of_the_revenue():
    a, b = own(), own()
    rec = bought.apply(a, told(5.0, 60.0, [-0.8, 0.0]), 0.0)
    assert rec["sold_after"] == {"kept": pytest.approx(0.2), "later": 60.0}
    assert all(a["ppe"][n] == pytest.approx(0.2 * b["ppe"][n]) for n in ("gross_prior", "gross", "net", "da_org_0"))
    assert a["amort_schedule"] == pytest.approx([0.2 * x for x in b["amort_schedule"]]) and a["amort_thereafter"] == pytest.approx(0.2 * b["amort_thereafter"])
    a = own()                                                                                    # half in year 1, a quarter of what is left in year 2
    assert bought.apply(a, told(5.0, 60.0, [-0.5, -0.25]), 0.0)["sold_after"]["kept"] == pytest.approx(0.375)


def test_a_sale_the_balances_show_or_do_not_need_to_show_changes_nothing_more():
    a = own()                                                                                    # its proceeds are in the statement: no fall of the plant means none went
    assert bought.apply(a, told(60.0, 5.0, [-0.3, 0.0]), 0.0) is None and a == own()
    for e in (told(5.0, 60.0, [0.4, 0.0]), told(5.0, 60.0, [-0.02, 0.0]), dict(told(5.0, 60.0, [-0.8, 0.0]), growth_from_deals=None), told(0.1, 0.2, [-0.8, 0.0])):      # bought more than sold, a small one, not told, no proceeds
        a = own()
        assert bought.apply(a, e, 0.0) is None and a == own()
    a = own()                                                                                    # the balance fell: it tells what left, once
    rec = bought.apply(a, told(5.0, 60.0, [-0.8, 0.0], plant=(100.0, 40.0)), 0.0)
    assert rec["plant"]["came"] < 0 and "sold_after" not in rec


def test_most_of_the_revenue_gone_from_unchanged_balances_is_a_sale_after_them():
    a = own()
    e = dict(events(sold=60.0), growth_from_deals=[-0.8, 0.0])                                   # one amount, from a sentence or a row: not known which
    assert bought.apply(a, e, 0.0)["sold_after"]["kept"] == pytest.approx(0.2)
    assert bought.apply(own(), dict(e, growth_from_deals=[-0.3, 0.0]), 0.0) is None
    for known in ({"source": "xbrl"}, {"source": "read", "quotes": [{"id": "a", "quote": "Proceeds from the sale | 60 | 0"}]}):                # the statement holds it: so do its balances
        assert bought.apply(own(), dict(e, figures=dict(e["figures"], disposals_received={"amount": 60.0, **known})), 0.0) is None


# ---- the debt the forecast starts from (v41) -----------------------------------------------------------------------------------------------
def test_the_year_end_debt_over_the_average_the_interest_was_paid_on():
    owed = lambda *x: decided(debt_noncurrent=series(list(x)))["debt_end_to_average"]      # noqa: E731       1 more is due within the year
    assert decided()["debt_end_to_average"] == 1.0 and owed(19, 19, 19, 19, 39) == pytest.approx(40 / 30) and owed(19, 19, 19, 39, 19) == pytest.approx(20 / 30)
    assert "opening_debt_is_the_year_end_debt:1.33_of_the_average" in decided(debt_noncurrent=series([19, 19, 19, 19, 39]))["stamps"]
    assert not [s for s in decided(debt_noncurrent=series([19, 19, 19, 19, 20]))["stamps"] if s.startswith("opening_debt")]
    assert "debt_end_to_average" not in base()                                                   # the older methods stay as they were
