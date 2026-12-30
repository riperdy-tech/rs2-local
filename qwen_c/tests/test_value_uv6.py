"""Finance-lease liabilities as the debt of a company with no other borrowing (2026-11-19), on synthetic facts only: the accepted readings,
the readings a filed part contradicts (the old refusal stands), and that a company with a debt tag is unchanged."""
from types import SimpleNamespace

import pytest

from qwen_c.tests import test_value_inputs as ti
from qwen_c.tests.test_value_inputs import base, inputs, series
from qwen_c.tests.test_value_uv2 import refusal
from qwen_c.value import ix_figures


def lease_facts(**lease):
    f = ti.facts()
    f.pop("debt_current"), f.pop("debt_noncurrent")
    for k, v in lease.items():
        f[f"finance_lease_{k}"] = series(list(v))
    return f


def test_the_filed_finance_lease_total_is_the_debt_where_no_debt_tag_resolves():
    b = base(lease_facts(total=(20, 20), noncurrent=(18, 19), current=(2, 1)))
    assert b["debt0"] == 20 and b["debt_basis"] == "FinanceLeaseLiability" and b["kd"] == pytest.approx(1 / 20)
    assert "debt_from_finance_lease_liability" in b["stamps"]


def test_without_a_total_the_present_value_of_the_filed_payments_is_the_debt():
    b = base(lease_facts(payments_due=(22, 23), undiscounted_excess=(2, 3), noncurrent=(12, 11)))
    assert b["debt0"] == 20 and b["debt_basis"] == "FinanceLeaseLiabilityPaymentsDue-UndiscountedExcessAmount"
    assert base(lease_facts(noncurrent=(18, 19), current=(2, 1)))["debt_basis"] == "FinanceLeaseLiabilityNoncurrent+Current"


@pytest.mark.parametrize("lease", [dict(total=(20, 20), noncurrent=(10, 10), current=(2, 1)),          # the parts do not sum to the total
                                   dict(payments_due=(22, 23), undiscounted_excess=(2, 3), noncurrent=(30, 30)),   # a part above the whole
                                   dict(noncurrent=(18, 19)),                                           # one part alone is not the debt
                                   dict(payments_due=(22, 23))])                                        # undiscounted payments are not the debt
def test_a_finance_lease_figure_a_filed_part_contradicts_is_not_read(lease):
    assert refusal(base, lease_facts(**lease)).code == "debt_unavailable"


def test_a_company_with_a_debt_tag_is_unchanged_by_finance_lease_facts():
    f = ti.facts()
    f["finance_lease_total"] = series([5, 5])
    assert base(f) == base(ti.facts())


def test_finance_leases_beside_a_debt_tag_are_debt_too_under_the_decided_method():
    def base(f=None, **kw):
        return inputs.base(f or ti.facts(), market_cap=180.0, bill_rate=ti.BILL, **kw)
    f, b0 = ti.facts(), base(decided=True)
    f["finance_lease_total"], f["finance_lease_current"], f["finance_lease_noncurrent"] = series([38, 40]), series([3, 4]), series([35, 36])
    b = base(f, decided=True)
    assert b["debt0"] == b0["debt0"] + 40 and b["debt_basis"] == "components+finance_leases" and "debt_includes_finance_lease_liability" in b["stamps"]
    assert b["kd"] == pytest.approx(b0["kd"] * 20 / 59) and b["w"] == pytest.approx(b0["w"] + 4 / 100)          # one interest over all that bears it; the current part leaves working capital
    for tag in ("LongTermDebtAndCapitalLeaseObligations", "LongTermDebtAndCapitalLeaseObligationsCurrent"):      # a debt line that holds the leases already
        g = dict(f, debt_noncurrent=series([ti.facts()["debt_noncurrent"]["values"][-2]["value"], ti.facts()["debt_noncurrent"]["values"][-1]["value"]], tag=tag))
        assert base(g, decided=True)["debt0"] == b0["debt0"]
    f["finance_lease_total"] = series([40])                                                                       # no opening balance: none was owed then (2026-12-26; left out before)
    del f["finance_lease_current"], f["finance_lease_noncurrent"]
    assert base(f, decided=True)["debt0"] == b0["debt0"] + 40 and base(f, decided=True)["kd"] > b["kd"]


def test_long_term_loans_under_their_own_names_are_read_where_no_usual_long_term_line_is_filed():
    def base(f):
        return inputs.base(f, market_cap=180.0, bill_rate=ti.BILL, decided=True)
    f = dict(ti.facts(), loans_noncurrent=series([30, 28]), unsecured_debt_noncurrent=series([10, 10]))
    assert base(f)["debt0"] == 20                                                 # the usual line is filed: it is the long-term debt
    del f["debt_noncurrent"]
    b = base(f)
    assert b["debt0"] == 1 + 28 + 10 and b["debt_basis"] == "components+noncurrent_loans" and b["kd"] == pytest.approx(1 / 40)
    assert "debt_noncurrent_part_from_loan_tags" in b["stamps"]


def test_a_total_that_is_only_the_long_term_line_leaves_out_what_is_due_within_a_year():
    def base(f, **kw):
        return inputs.base(f, market_cap=180.0, bill_rate=ti.BILL, **kw)
    f = dict(ti.facts(), debt_total=series([19, 19], tag="LongTermDebt"))                        # beside a long-term line of 19 and a current part of 1
    b = base(f, decided=True)
    assert b["debt0"] == 20 and b["debt_basis"] == "components" and "debt_total_tag_ambiguous" not in b["stamps"]
    assert base(f)["debt0"] == 19                                                                 # the decided method only
    assert base(dict(f, debt_total=series([20, 20], tag="LongTermDebt")), decided=True)["debt_basis"] == "LongTermDebt"        # a total that holds the current part


def test_ifrs_leases_already_inside_the_borrowings_are_not_added_again():
    def base(f, **kw):
        return inputs.base(f, market_cap=180.0, bill_rate=ti.BILL, **kw)
    f = dict(ti.facts(), debt_total=series([20, 20], tag="Borrowings"), lease_interest_ifrs16=series([0.2, 0.2]), lease_liabilities_ifrs16=series([4, 4]))
    assert base(f, decided=True)["debt0"] == 24
    assert base(dict(f, financing_liabilities_ifrs=series([24, 24])), decided=True)["debt0"] == 24                              # IAS 7's total: the borrowings and the leases beside them
    b = base(dict(f, financing_liabilities_ifrs=series([20, 20])), decided=True)                 # ... is the borrowings line: the leases are inside it
    assert b["debt0"] == 20 and b["debt_basis"] == "Borrowings" and "debt_includes_ifrs16_lease_liabilities" not in b["stamps"]


# ---- a dealer's floor plan ---------------------------------------------------------------------------------------------------------------

def test_the_interest_on_floor_plan_notes_is_a_cost_that_grows_with_sales_and_not_the_debts():
    def base(f, **kw):
        return inputs.base(f, market_cap=180.0, bill_rate=ti.BILL, **kw)
    b0 = base(ti.facts(), decided=True)
    f = dict(ti.facts(), floor_plan_notes=series([30, 30]))
    b = base(f, decided=True)                                                      # its interest is not filed apart: one rate over the notes and the debt
    assert b["k0_floor_plan"] == pytest.approx(30 / 50) and b["k0_interest"] == pytest.approx(20 / 50) and b["kd"] == pytest.approx(1 / 50)
    assert {k: b[k] for k in ("debt0", "k0", "w", "x0", "oi0")} == {k: b0[k] for k in ("debt0", "k0", "w", "x0", "oi0")} and b["ronic0"] < b0["ronic0"]
    assert "floor_plan_interest_kept_apart_from_debt:by_balance" in b["stamps"]
    b = base(dict(f, floor_plan_interest=series([0.7])), decided=True)
    assert b["k0_floor_plan"] == 0.7 and b["k0_interest"] == pytest.approx(0.3) and "floor_plan_interest_kept_apart_from_debt" in b["stamps"]
    assert base(dict(f, floor_plan_interest=series([1.4])), decided=True)["k0_floor_plan"] == pytest.approx(30 / 50)      # more than all the interest filed: not this year's figure
    assert base(dict(ti.facts(), floor_plan_notes=series([30])), decided=True) == b0                       # no opening balance: left as it was
    assert base(f) == base(ti.facts())                                                                    # the decided method only
    x = inputs.bridge_x_margin(b, [0.16], [100.0], [b["amort_schedule"][0]]), inputs.bridge_x_margin(b0, [0.16], [100.0], [b0["amort_schedule"][0]])
    assert x[0] == pytest.approx(x[1])                                                                    # the same company in the base year


def test_floor_plan_figures_are_read_under_the_names_dealers_give_them():
    def fact(name, value, start=None, end="2025-12-31", dims=(), unit="USD"):
        return SimpleNamespace(name=name, value=value, start=start, end=end, dims=dims, unit=unit)
    year = {"start": "2025-01-01"}
    doc = SimpleNamespace(facts=[fact("x:VehicleFloorPlanPayableTrade", 18.0), fact("x:VehicleFloorPlanPayableNonTrade", 175.0), fact("x:VehicleFloorPlanPayableNonTrade", 177.0, end="2024-12-31"),
                                 fact("x:VehicleFloorPlanPayableNonTrade", 9.0, dims=(("a", "b"),)), fact("x:FloorPlanDepositBalance", 30.0), fact("x:IncreaseDecreaseInFloorPlanPayableNet", 5.0, **year),
                                 fact("x:FloorPlanInterestExpense", -8.5, **year), fact("x:ReductionInInterestExpenseFloorPlan", 1.6, **year), fact("x:WeightedAverageInterestRateFloorPlan", 0.05, **year, unit="pure")])
    s = ix_figures.floor_plan_series(doc, "10-K")
    assert [(v["end"], v["value"]) for v in s["floor_plan_notes"]["values"]] == [("2024-12-31", 177.0), ("2025-12-31", 193.0)]
    assert [(v["end"], v["value"]) for v in s["floor_plan_interest"]["values"]] == [("2025-12-31", 8.5)]
    total = SimpleNamespace(facts=[fact("x:FloorPlanNotesPayable", 193.0), fact("x:FloorPlanNotesPayableTrade", 18.0), fact("x:FloorPlanNotesPayableNonTrade", 175.0)])
    assert ix_figures.floor_plan_series(total, "10-K")["floor_plan_notes"]["values"][0]["value"] == 193.0                       # a total beside its parts
    assert ix_figures.floor_plan_series(SimpleNamespace(facts=[fact("x:NotesPayable", 3.0)]), "10-K") == {}


# ---- available-for-sale debt securities maturing within one year as the short-term investments -------------------------------------------

def afs_facts(within=(4, 6), total=(9, 9), sti=None):
    f = ti.facts()
    f.pop("st_investments", None)
    if sti is not None:
        f["st_investments"] = series(list(sti))
    if within is not None:
        f["afs_debt_within_one_year"] = series(list(within))
    if total is not None:
        f["afs_debt_total"] = series(list(total))
    return f


def test_afs_debt_maturing_within_one_year_is_the_short_term_investment_where_no_tag_is_filed():
    plain, b = base(afs_facts(within=None, total=None)), base(afs_facts())
    assert "st_investments_not_filed_taken_as_0" in plain["stamps"] and "st_investments_not_filed_taken_as_0" not in b["stamps"]
    assert "st_investments_from_afs_debt_maturing_within_one_year" in b["stamps"]
    assert b["excess_cash"] == plain["excess_cash"] + 6


def test_the_within_one_year_figure_is_capped_at_the_filed_total_and_a_total_alone_is_not_read():
    assert base(afs_facts(within=(4, 12)))["excess_cash"] == base(afs_facts(within=None, total=None))["excess_cash"] + 9
    assert base(afs_facts(within=None)) == base(afs_facts(within=None, total=None))


def test_a_company_with_a_short_term_investment_tag_is_unchanged_by_the_afs_figures():
    assert base(afs_facts(sti=(1, 2))) == base(afs_facts(within=None, total=None, sti=(1, 2)))


def test_a_filed_lease_liability_is_the_debt_even_where_cash_covers_any_debt_the_interest_allows():
    f = lease_facts(total=(20, 20))
    f["cash"] = series([110, 110])                                          # interest / 1% is far below cash: "no debt filed" before
    b = base(f)
    assert b["debt0"] == 20 and b["debt_basis"] == "FinanceLeaseLiability" and "no_debt_filed" not in b["stamps"]


# ---- the debt lines the balance sheet prints (A5, 2026-12-25) ---------------------------------------------------------------------------

def sheet(*lines, end="2025-12-31", total=1000.0, unit="USD"):
    def fact(name, value, dims=(), **k):
        return SimpleNamespace(**{**dict(name=name, value=value, start=None, end=end, dims=dims, unit=unit, decimals=0), **k})
    return [fact("us-gaap:Assets", total)] + [fact(*x) if isinstance(x, tuple) else x for x in lines] + [fact("us-gaap:LiabilitiesAndStockholdersEquity", total)]


def read(*facts, assets=None):
    s = ix_figures.sheet_debt(SimpleNamespace(facts=list(facts)), assets or {"2025-12-31": 1000.0}, "10-K")
    return {k.replace("debt_on_balance_sheet", "debt"): [(v["end"], v["value"], v["tag"]) for v in x["values"]] for k, x in s.items()}


def test_every_debt_line_of_the_balance_sheet_is_read_whatever_its_name():
    got = read(*sheet(("us-gaap:LongTermDebtCurrent", 17.0), ("us-gaap:LongTermDebtNoncurrent", 292.0), ("us-gaap:ConvertibleNotesPayableNetNoncurrent", 308.0), ("us-gaap:OperatingLeaseLiabilityNoncurrent", 50.0),
                      ("us-gaap:InterestPayableCurrent", 4.0), ("us-gaap:LiabilitiesOtherThanLongtermDebtNoncurrent", 90.0)))
    assert got["debt"] == [("2025-12-31", 617.0, "ConvertibleNotesPayableNetNoncurrent+LongTermDebtCurrent+LongTermDebtNoncurrent")] and got["debt_current"][0][1] == 17.0
    own = read(*sheet(("x:SeniorNotesDue2028", 398.0), ("x:SeniorNotesDue2030", 298.0), ("us-gaap:WarehouseAgreementBorrowings", 277.0), ("us-gaap:SpecialAssessmentBondNoncurrent", 10.0),
                      ("x:LiabilitySaleOfFutureRoyaltiesNoncurrent", 500.0), ("x:FloorPlanNotesPayable", 60.0)))
    assert own["debt"][0][1] == 696.0 and own["debt_current"][0][1] == 0.0
    assert read(*sheet(("us-gaap:AccountsPayableCurrent", 5.0)))["debt"][0][1] == 0.0                         # read, and no debt printed
    notes = read(*sheet(("us-gaap:LongTermNotesReceivable", 9.0), ("us-gaap:SeniorNotesCurrent", 5.0), ("us-gaap:SeniorLongTermNotes", 30.0), ("us-gaap:MediumtermNotesNoncurrent", 7.0)))
    assert notes["debt"][0][1] == 42.0                                                                        # v34: long-term notes under any name, never those it holds itself


def test_a_total_and_a_detail_of_a_line_are_not_added_to_it():
    a, b = (("t", "us-gaap:A"),), (("t", "us-gaap:B"),)
    assert read(*sheet(("us-gaap:SeniorNotes", 400.0), ("us-gaap:LineOfCredit", 101.0, a), ("us-gaap:LineOfCredit", 100.0), ("us-gaap:OtherBorrowings", 9.0), ("us-gaap:DebtAndCapitalLeaseObligations", 509.0)))["debt"][0][1] == 509.0
    assert read(*sheet(("us-gaap:SecuredDebt", 60.0, a), ("us-gaap:SecuredDebt", 40.0, b)))["debt"][0][1] == 100.0      # no line of its own beside them
    twice = sheet(("us-gaap:LongTermDebt", 60.0)); twice.insert(1, SimpleNamespace(**{**vars(twice[1]), "value": 2.0, "unit": "TWD"}))
    assert read(*twice)["debt"][0][1] == 60.0                                                                 # the currency of the total assets only
    assert read(*sheet(("us-gaap:LongTermDebt", 60.0), total=900.0)) == {}                                    # not the balance sheet the facts hold


def priced(f, **kw):
    return inputs.base(f, market_cap=180.0, bill_rate=ti.BILL, **kw)


def test_the_debt_is_never_less_than_the_balance_sheet_prints():
    f = ti.facts()
    b0, e = priced(f, decided=True), [v["end"] for v in f["debt_noncurrent"]["values"]][-2:]
    lines = lambda now, before, cur=0.0: {"debt_on_balance_sheet": {"values": [{"end": e[0], "value": before, "tag": "x"}, {"end": e[1], "value": now, "tag": "LongTermDebtNoncurrent+ConvertibleNotes"}]},      # noqa: E731
                                          "debt_on_balance_sheet_current": {"values": [{"end": e[0], "value": 0.0, "tag": "x"}, {"end": e[1], "value": cur, "tag": "x"}]}}
    b = priced(dict(f, **lines(b0["debt0"] + 30, b0["debt0"] + 30)), decided=True)
    assert b["debt0"] == b0["debt0"] + 30 and b["debt_basis"].endswith("+balance_sheet_lines") and b["kd"] < b0["kd"] and b["k0_interest"] == b0["k0_interest"]
    assert any(s.startswith("debt_raised_to_the_balance_sheet_lines:30:") for s in b["stamps"])
    assert priced(dict(f, **lines(b0["debt0"] - 5, 1.0)), decided=True) == b0 and priced(dict(f, **lines(b0["debt0"] * 1.005, 1.0)), decided=True) == b0
    assert priced(dict(f, **lines(b0["debt0"] + 30, b0["debt0"]))) == priced(f)                                   # the decided method only


def test_a_homebuilders_debt_costs_what_it_paid_into_its_inventory():
    f = {k: v for k, v in ti.facts().items() if k not in ("debt_total", "debt_noncurrent", "debt_current", "debt_short", "interest_expense")}
    ends = [v["end"] for v in f["revenue"]["values"]]
    two = lambda x: {"values": [{"end": e, "value": x, "tag": "SeniorNotesDue2030"} for e in ends[-2:]]}                                                    # noqa: E731
    b0 = priced(f, decided=True)
    assert b0["debt_basis"] == "no_debt_filed"
    f.update(debt_on_balance_sheet=two(40.0), debt_on_balance_sheet_current=two(0.0), interest_in_inventory=two(2.0))
    b = priced(f, decided=True)
    assert b["debt0"] == 40.0 and b["kd"] == pytest.approx(0.05) and b["k0_interest"] == 0.0 == b0["k0_interest"] and "interest_inside_the_cost_of_sales" in b["stamps"] and b["x0"] == b0["x0"]


def test_current_debt_that_only_a_later_quarter_shows_is_debt():
    f = {k: v for k, v in ti.facts().items() if k not in ("debt_total", "debt_current", "debt_short")}
    e, b0 = [v["end"] for v in f["debt_noncurrent"]["values"]][-1], priced(f, decided=True)
    later = {"debt_current_shown_later": {"values": [{"end": e, "value": 7.0, "tag": "DebtCurrent"}]}}
    b = priced(dict(f, **later), decided=True)
    assert b["debt0"] == b0["debt0"] + 7 and "debt_current_from_a_later_quarter" in b["stamps"] and b["w"] > b0["w"]
    assert priced(dict(ti.facts(), **later), decided=True) == priced(ti.facts(), decided=True)                    # the annual report has its own
