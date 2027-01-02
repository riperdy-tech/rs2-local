"""WO_NC10 Part A: facts.capital_events, the year-to-date capital events of the latest 10-Q effective at T (acquisitions, buybacks, share issues,
disposals, and the cover-page share count). Synthetic companyfacts; the function is called by nothing in the menu path."""
from datetime import datetime, timezone

import pytest

from qwen_c.value import facts
from qwen_c.tests.test_value_ytd import FILINGS, K24, Q1, Q2, Q3, T, fact, subs

FY0 = "2024-12-31"
S, E3 = "2025-01-01", "2025-09-30"


def rev(accn=Q3, end=E3, start=S, val=360.0):
    return fact(start, end, val, accn)


def cf(rows):
    """rows: {(taxonomy, tag): [facts]} plus the revenue rows of the 10-Qs."""
    g = {}
    for (tax, tag), rs in rows.items():
        unit = "shares" if tag == "EntityCommonStockSharesOutstanding" else "USD"
        g.setdefault(tax, {})[tag] = {"units": {unit: rs}}
    return {"facts": g}


def base_rows(extra=None):
    r = {("us-gaap", "Revenues"): [rev(Q1, "2025-03-31", S, 110.0), rev(Q2, "2025-06-30", S, 230.0), rev()]}
    r.update(extra or {})
    return r


def cover(val, accn=Q3):
    f = {"end": "2025-10-24", "val": val, "accn": accn, "form": "10-Q", "filed": FILINGS[accn][1]}
    return f


def test_every_event_and_the_cover_share_count_come_from_the_latest_10q_with_tag_accession_and_period():
    c = cf(base_rows({("us-gaap", "PaymentsToAcquireBusinessesNetOfCashAcquired"): [fact(S, E3, 30.0, Q3), fact(S, "2025-06-30", 10.0, Q2)],
                        ("us-gaap", "PaymentsForRepurchaseOfCommonStock"): [fact(S, E3, 5.0, Q3)],
                        ("us-gaap", "ProceedsFromIssuanceOfCommonStock"): [fact(S, E3, 1.0, Q3)],
                        ("us-gaap", "ProceedsFromDivestitureOfBusinesses"): [fact(S, E3, 2.0, Q3)],
                        ("dei", "EntityCommonStockSharesOutstanding"): [cover(9_900_000.0), cover(10_100_000.0, Q2)]}))
    ce = facts.capital_events(c, T, FY0, subs())
    assert ce["found"] and ce["absent"] is None and (ce["accn"], ce["start"], ce["end"], ce["quarter"]) == (Q3, S, E3, 3)
    assert {k: v["value"] for k, v in ce["events"].items()} == {"acquisitions_paid": 30.0, "buybacks_paid": 5.0, "shares_issued_proceeds": 1.0, "disposals_received": 2.0}
    a = ce["events"]["acquisitions_paid"]
    assert (a["tag"], a["accn"], a["start"], a["end"], a["form"]) == ("us-gaap:PaymentsToAcquireBusinessesNetOfCashAcquired", Q3, S, E3, "10-Q") and a["stamp"] is None
    assert ce["absent_events"] == {} and ce["shares_outstanding"]["value"] == 9_900_000.0 and ce["shares_outstanding"]["accn"] == Q3 and ce["shares_absent"] is None


def test_a_concept_not_filed_is_absent_with_its_reason_not_zero():
    ce = facts.capital_events(cf(base_rows({("us-gaap", "PaymentsForRepurchaseOfCommonStock"): [fact(S, E3, 5.0, Q3)]})), T, FY0, subs())
    assert ce["events"]["buybacks_paid"]["value"] == 5.0 and ce["events"]["acquisitions_paid"] is None
    assert set(ce["absent_events"]) == {"acquisitions_paid", "shares_issued_proceeds", "disposals_received"}
    assert Q3 in ce["absent_events"]["acquisitions_paid"] and ce["shares_outstanding"] is None and "no cover-page share count" in ce["shares_absent"]


def test_the_gross_acquisition_tag_is_used_only_where_the_net_one_is_not_filed_and_is_stamped():
    gross = cf(base_rows({("us-gaap", "PaymentsToAcquireBusinessesGross"): [fact(S, E3, 31.0, Q3)]}))
    a = facts.capital_events(gross, T, FY0, subs())["events"]["acquisitions_paid"]
    assert a["value"] == 31.0 and a["tag"].endswith("PaymentsToAcquireBusinessesGross") and a["stamp"] == "acquisitions_paid_gross_of_cash_acquired"
    both = cf(base_rows({("us-gaap", "PaymentsToAcquireBusinessesGross"): [fact(S, E3, 31.0, Q3)],
                           ("us-gaap", "PaymentsToAcquireBusinessesNetOfCashAcquired"): [fact(S, E3, 30.0, Q3)]}))
    assert facts.capital_events(both, T, FY0, subs())["events"]["acquisitions_paid"]["value"] == 30.0


def test_a_filed_zero_is_a_value():
    ce = facts.capital_events(cf(base_rows({("us-gaap", "PaymentsForRepurchaseOfCommonStock"): [fact(S, E3, 0.0, Q3)]})), T, FY0, subs())
    assert ce["events"]["buybacks_paid"] is not None and ce["events"]["buybacks_paid"]["value"] == 0.0 and "buybacks_paid" not in ce["absent_events"]


def test_the_filing_is_the_one_ytd_picks_a_10q_effective_after_T_is_not_used_and_a_period_not_starting_after_the_base_year_is_not_read():
    c = cf(base_rows({("us-gaap", "PaymentsForRepurchaseOfCommonStock"): [fact(S, E3, 5.0, Q3), fact(S, "2025-06-30", 3.0, Q2),
                                                                           fact("2024-01-01", "2024-09-30", 99.0, Q3)]}))
    late = dict(FILINGS, **{Q3: ("10-Q", "2025-11-03", "2025-11-03T21:00:00.000Z")})
    ce = facts.capital_events(c, T, FY0, subs(late))
    assert (ce["accn"], ce["end"]) == (Q2, "2025-06-30") and ce["events"]["buybacks_paid"]["value"] == 3.0
    assert facts.capital_events(c, T, FY0, subs())["events"]["buybacks_paid"]["value"] == 5.0           # the prior-year leg (99) is never taken


def test_no_10q_of_year_1_means_not_found_with_the_reason():
    ce = facts.capital_events(cf({("us-gaap", "Revenues"): [fact("2024-01-01", "2024-12-31", 400.0, K24)]}), T, FY0, subs())
    assert ce["found"] is False and ce["absent"] == "no 10-Q of year 1 effective at T" and ce["events"] == {}
    early = facts.capital_events(cf(base_rows()), datetime(2025, 2, 1, tzinfo=timezone.utc), FY0, subs())
    assert early["found"] is False


def test_two_different_values_under_one_tag_are_ambiguous_and_two_class_counts_are_not_summed():
    c = cf(base_rows({("us-gaap", "PaymentsForRepurchaseOfCommonStock"): [fact(S, E3, 5.0, Q3), fact(S, E3, 6.0, Q3)],
                        ("dei", "EntityCommonStockSharesOutstanding"): [cover(9_000_000.0), cover(1_000_000.0)]}))
    ce = facts.capital_events(c, T, FY0, subs())
    assert ce["events"]["buybacks_paid"] is None and "two different values" in ce["absent_events"]["buybacks_paid"]
    assert ce["shares_outstanding"] is None and "different counts" in ce["shares_absent"]


def test_without_submissions_the_filed_date_decides_what_was_effective():
    c = cf(base_rows({("us-gaap", "PaymentsForRepurchaseOfCommonStock"): [fact(S, E3, 5.0, Q3)]}))
    ce = facts.capital_events(c, T, FY0)
    assert ce["found"] and ce["events"]["buybacks_paid"]["stamp"] == "acceptance_by_filed_date"


# ---- disputed taxes (facts.disputed_tax) ----

def inst(end, val):
    return {"end": end, "val": val, "filed": "2025-11-01"}


def span(start, end, val):
    return {"start": start, "end": end, "val": val, "filed": "2025-11-01"}


def disputed(**tags):
    return facts.disputed_tax({"facts": {"us-gaap": {t: {"units": {"USD": rows}} for t, rows in tags.items()}}}, T)


NONCURRENT, CURRENT = "LiabilityForUncertainTaxPositionsNoncurrent", "LiabilityForUncertainTaxPositionsCurrent"


def test_both_parts_of_the_disputed_tax_liability_are_added_at_the_newest_date():
    got = disputed(**{NONCURRENT: [inst("2024-12-31", 50.0), inst(E3, 70.0)], CURRENT: [inst(E3, 5.0)]})
    assert got["liability"] == {"value": 75.0, "end": E3} and got["gross"] is None
    got = disputed(**{NONCURRENT: [inst(E3, 70.0)], CURRENT: [inst("2024-12-31", 5.0)]})                        # an older part is not added
    assert got["liability"] == {"value": 70.0, "end": E3}


def test_the_combined_liability_tag_is_preferred_to_the_parts():
    got = disputed(**{"LiabilityForUncertainTaxPositionsCurrentAndNoncurrent": [inst(E3, 80.0)], NONCURRENT: [inst(E3, 70.0)], "UnrecognizedTaxBenefits": [inst(E3, 200.0)]})
    assert got["liability"]["value"] == 80.0 and got["gross"]["value"] == 200.0


def test_a_disputed_tax_balance_older_than_460_days_is_ignored():
    assert disputed(**{NONCURRENT: [inst("2023-12-31", 70.0)]}) is None
    got = disputed(**{NONCURRENT: [inst("2023-12-31", 70.0)], "UnrecognizedTaxBenefits": [inst(E3, 200.0)]})
    assert got["liability"] is None and got["gross"]["value"] == 200.0


def test_the_disputed_tax_interest_is_the_newest_period_as_a_yearly_rate_beside_three_years_booked_and_paid():
    years = [span(f"{y}-01-01", f"{y}-12-31", float(y - 2000)) for y in (2021, 2022, 2023, 2024)]
    got = disputed(**{"UnrecognizedTaxBenefits": [inst(E3, 200.0)], "CurrentIncomeTaxExpenseBenefit": years, "IncomeTaxesPaidNet": years[-2:],
                      "UnrecognizedTaxBenefitsInterestOnIncomeTaxesExpense": [span("2024-01-01", "2024-12-31", 40.0), span("2025-07-01", E3, 9.1)]})
    assert got["booked"] == {"2022-12-31": 22.0, "2023-12-31": 23.0, "2024-12-31": 24.0} and got["paid"] == {"2023-12-31": 23.0, "2024-12-31": 24.0}
    assert got["interest"] == pytest.approx(9.1 * 365 / 91)


def test_no_disputed_tax_filed_is_none():
    assert disputed() is None and disputed(**{"CurrentIncomeTaxExpenseBenefit": [span("2024-01-01", "2024-12-31", 9.0)]}) is None


def test_the_interims_balances_and_what_moved_them_since_the_base_year():
    at = lambda end, val, accn=Q3: {**fact(None, end, val, accn), "start": None}      # noqa: E731
    P = "FiniteLivedIntangibleAssetsAmortizationExpense"
    c = cf(base_rows({("us-gaap", "PropertyPlantAndEquipmentNet"): [at(FY0, 100.0), at(E3, 180.0)], ("us-gaap", "FiniteLivedIntangibleAssetsNet"): [at(FY0, 40.0), at(E3, 90.0)],
                      ("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment"): [fact(S, E3, 7.0, Q3)],
                      ("us-gaap", "DepreciationDepletionAndAmortization"): [fact(S, E3, 17.0, Q3), fact(S, "2025-06-30", 9.0, Q2)],
                      ("us-gaap", "AmortizationOfIntangibleAssets"): [fact(S, E3, 6.0, Q3), fact("2025-07-01", E3, 3.0, Q3)],
                      ("us-gaap", P + "RemainderOfFiscalYear"): [at(E3, 5.0)], ("us-gaap", P + "NextTwelveMonths"): [at(E3, 20.0)], ("us-gaap", P + "YearTwo"): [at(E3, 18.0)],
                      ("us-gaap", "CashAndCashEquivalentsAtCarryingValue"): [at(FY0, 9.0), at(E3, 4.0)], ("us-gaap", "SeniorNotes"): [at(FY0, 20.0), at(E3, 70.0)],
                      ("us-gaap", "SeniorLongTermNotes"): [at(FY0, 20.0), at(E3, 70.0)], ("us-gaap", "NetCashProvidedByUsedInFinancingActivities"): [fact(S, E3, -15.0, Q3)],
                      ("us-gaap", "NetCashProvidedByUsedInOperatingActivities"): [fact(S, E3, 12.0, Q3)]}))
    ce = facts.capital_events(c, T, FY0, subs())
    a = ce["assets"]
    assert a["plant"] == (100.0, 180.0) and a["intangibles"] == (40.0, 90.0) and a["finite"] and (a["capex"], a["da"], a["amort"]) == (7.0, 17.0, 6.0)
    assert a["da_year"] == pytest.approx(8.0 * 365 / 92) and a["amort_year"] == pytest.approx(3.0 * 365 / 91) and a["elapsed"] == pytest.approx(273 / 365)
    assert a["schedule"] == {"rest": 5.0, "years": [20.0, 18.0, None, None, None], "after": None}
    assert ce["balance"] == {"cash": 4.0, "st": 0.0, "debt": 70.0, "end": E3, "debt_then": 20.0, "financing": -15.0, "free_cash": 5.0, "earned": 12.0, "dividends": None}


def test_a_figure_the_interim_does_not_give_is_none():
    a = facts.capital_events(cf(base_rows()), T, FY0, subs())["assets"]
    assert a["plant"] is a["intangibles"] is a["capex"] is a["da"] is a["da_year"] is a["amort_year"] is None and not a["finite"] and a["schedule"]["years"] == [None] * 5


def test_the_items_below_operating_income_of_the_year_to_date_and_of_the_year_before():
    was, then = "2024-01-01", "2024-09-30"
    rows = {("us-gaap", "OperatingIncomeLoss"): [fact(S, E3, 90.0, Q3), fact(was, then, 80.0, Q3), fact(S, "2025-06-30", 50.0, Q2)],
            ("us-gaap", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"): [fact(S, E3, 85.0, Q3), fact(was, then, 130.0, Q3)],
            ("us-gaap", "InterestExpense"): [fact(S, E3, 12.0, Q3)]}
    got = facts.capital_events(cf(base_rows(rows)), T, FY0, subs())["side"]
    assert got == {"days": 273, "end": E3, "oi": (90.0, 80.0), "pretax": (85.0, 130.0), "interest": (12.0, None), "interest_tag": "InterestExpense"}
    assert facts.capital_events(cf(base_rows({k: v for k, v in rows.items() if k[1] != "OperatingIncomeLoss"})), T, FY0, subs())["side"] is None
    del rows[("us-gaap", "InterestExpense")]
    assert facts.capital_events(cf(base_rows(rows)), T, FY0, subs())["side"]["interest"] is None


# ---- what pension and retiree plans owe (2026-12-30) ----------------------------------------------------------------------------------------
def _pension(**tags):
    names = {"total": "PensionAndOtherPostretirementDefinedBenefitPlansLiabilitiesNoncurrent", "pension": "DefinedBenefitPensionPlanLiabilitiesNoncurrent",
             "retiree": "OtherPostretirementDefinedBenefitPlanLiabilitiesNoncurrent", "insurance": "CashSurrenderValueOfLifeInsurance", "securities": "MarketableSecuritiesNoncurrent",
             "post": "PostemploymentBenefitsLiabilityNoncurrent"}
    row = lambda end, v: {"val": v, "end": end, "filed": end, "accn": end, "form": "10-Q"}      # noqa: E731
    return facts.pension_owed({"facts": {"us-gaap": {names[k]: {"units": {"USD": [row(e, v) for e, v in r.items()]}} for k, r in tags.items()}}}, datetime(2026, 12, 30, tzinfo=timezone.utc))


def test_the_plans_deficit_is_the_newest_balance_total_or_parts():
    assert _pension(pension={"2025-12-31": 75, "2026-09-30": 484}, retiree={"2025-12-31": 300, "2026-09-30": 310}) == {"value": 794.0, "set_aside": 0, "end": "2026-09-30"}
    assert _pension(total={"2026-09-30": 554}, pension={"2026-09-30": 129}, retiree={"2026-09-30": 10})["value"] == 554.0          # the total holds the parts
    assert _pension(total={"2026-09-30": 545}, insurance={"2026-09-30": 306}, securities={"2026-09-30": 235})["set_aside"] == 541.0
    assert _pension(total={"2024-12-31": 545}) is None and _pension(total={"2026-09-30": 0}) is None and _pension(insurance={"2026-09-30": 306}) is None      # old, nothing owed, no plan
    assert _pension(post={"2026-09-30": 8100})["value"] == 8100.0 and _pension(post={"2026-09-30": 90}, pension={"2026-09-30": 484})["value"] == 484.0          # v34: some file all of it as postemployment


# ---- what the insurers inside a company must hold (v33) ----
def _insurers(printed=None, **tags):
    names = {"claims": "LiabilityForClaimsAndClaimsAdjustmentExpense", "net": "LiabilityForUnpaidClaimsAndClaimsAdjustmentExpenseNet", "funds": "OtherPolicyholderFunds", "premiums": "UnearnedPremiums", "due": "PremiumsReceivableAtCarryingValue", "future": "LiabilityForFuturePolicyBenefits",
             "capital": "StatutoryAccountingPracticesStatutoryCapitalAndSurplusBalance", "required": "StatutoryAccountingPracticesStatutoryCapitalAndSurplusRequired",
             "invested": "LongTermInvestments", "bonds": "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent", "other": "OtherLongTermInvestments"}
    row = lambda end, v: {"val": v, "end": end, "filed": "2026-02-10", "accn": end, "form": "10-K"}      # noqa: E731
    gaap = {names[k]: {"units": {"USD": [row("2025-12-31", v), row("2024-12-31", 1)]}} for k, v in tags.items()}
    return facts.insurers_hold({"facts": {"us-gaap": gaap}}, datetime(2026, 12, 30, tzinfo=timezone.utc), "2025-12-31", None, lambda: printed)


def test_what_its_insurers_hold_is_read_at_the_base_years_end():
    got = _insurers(claims=170, net=168, funds=36, premiums=15, required=91, bonds=11, other=108, printed=226, due=101, future=2)
    assert got == {"claims": 170.0, "policies": 51.0, "reserves": 2.0, "capital": 226, "required": 91.0, "receivable": 101.0, "invested": 119.0, "end": "2025-12-31"}      # the claims once, the capital as the document prints it
    assert _insurers(net=153, required=117, invested=327)["capital"] is None and _insurers(net=153, capital=235, printed=900)["capital"] == 235.0      # the filed figure comes first
    assert _insurers(net=153, printed=900)["capital"] is None and _insurers(capital=235) is None                  # claims without a regulated insurer; capital without claims
