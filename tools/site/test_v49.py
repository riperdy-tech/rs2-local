"""decided.v4.9 (2026-12-28), the low side: a tax rate the read calls over goes to the statutory one where this year shows none; disputed taxes are taken off;
no value under 0. Generic canned companies only, each number by hand."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import decided_value as D  # noqa: E402
import test_audit_v39 as V  # noqa: E402
from qwen_c.tests import test_value_checks as C  # noqa: E402

M = V.M


# ---- the tax rate ----

def taxed(tau, code_ev, answer="no", stat=0.21):
    f = {**C.facts(), "eps_diluted": C.series([1.0] * 5), "statutory_tax_rate": C.series([stat] * 5, "EffectiveIncomeTaxRateReconciliationAtFederalStatutoryIncomeTaxRate")}
    b = dict(V._b(), tau=tau, bill_source="x", g_anchor=0.03)
    return D.tax_adjusted(f, b, 180 * M, {"situation": {"tax_rate_representative": {"answer": answer}}}, code_ev)


@pytest.mark.parametrize("ytd", [None, {"rate": 0.61}])
def test_a_year_to_date_without_a_usable_rate_gives_the_statutory_rate_and_the_state_tax(ytd):
    b, rec = taxed(0.02, {"tax": ytd})
    assert b["tau"] == pytest.approx(0.21 + 0.055) and rec["basis"] == "statutory" and rec["current_year_rate"] == (ytd and ytd["rate"])


def test_a_year_to_date_rate_of_60_percent_is_still_used():
    b, rec = taxed(0.02, {"tax": {"rate": 0.60}})
    assert b["tau"] == pytest.approx(0.265) and rec["basis"] == "current_year" and rec["current_year_rate"] == 0.60
    b, rec = taxed(0.07, {"tax": {"rate": 0.20}})
    assert b["tau"] == pytest.approx(0.20) and rec["basis"] == "current_year"


def test_a_filer_under_another_statutory_rate_gets_no_state_tax_on_top():
    b, rec = taxed(0.02, {"tax": None}, stat=0.25)
    assert b["tau"] == pytest.approx(0.25) and rec["statutory"] == 0.25


def test_the_tax_rate_stays_where_the_read_says_it_lasts_or_nothing_was_read_from_the_filings():
    for code_ev, answer in (({"tax": None}, "yes"), (None, "no")):
        b, rec = taxed(0.02, code_ev, answer)
        assert b["tau"] == 0.02 and rec is None


# ---- disputed taxes ----

def got(liability=None, gross=None, unpaid=(), interest=0.0, booked=100.0):
    """unpaid: per year, the part of `booked` that was not paid."""
    on = lambda v: None if v is None else {"value": v, "end": "2025-12-31"}                                          # noqa: E731
    years = [f"{2025 - i}-12-31" for i in range(len(unpaid))]
    return {"liability": on(liability), "gross": on(gross), "booked": {e: booked for e in years}, "paid": {e: booked - u for e, u in zip(years, unpaid)}, "interest": interest}


def test_a_disputed_tax_on_the_balance_sheet_is_charged_at_what_is_usually_paid():
    q = D.disputed_tax_charge(got(liability=100.0, gross=400.0))
    assert (q["amount"], q["share"], q["basis"]) == (100.0, 0.35, "liability") and q["charge"] == pytest.approx(35.0)


def test_a_disputed_tax_booked_not_paid_and_running_interest_is_owed_whole():
    q = D.disputed_tax_charge(got(liability=100.0, unpaid=(30.0, 20.0), interest=3.0, booked=40.0))
    assert q["share"] == 1.0 and q["charge"] == 100.0 and q["booked_not_paid"] == 50.0
    for short in (got(liability=100.0, unpaid=(29.0, 20.0), interest=3.0, booked=40.0), got(liability=100.0, unpaid=(30.0, 20.0), interest=2.9, booked=40.0), got(liability=100.0, unpaid=(80.0,), interest=3.0)):
        assert D.disputed_tax_charge(short)["share"] == 0.35                  # under half of the amount, under 3% of interest, one year only


def test_one_deduction_of_one_year_is_a_dispute_like_any_other():
    q = D.disputed_tax_charge(got(liability=100.0, unpaid=(0.0, 0.0, 130.0), interest=7.0))      # the other years' tax was paid in full
    assert q["share"] == 0.35 and q["booked_not_paid"] == 130.0
    assert D.disputed_tax_charge(got(liability=100.0, unpaid=(60.0, 40.0), interest=7.0, booked=100.0))["share"] == 0.35      # 60% paid in one of the two


def test_gross_unrecognized_benefits_are_charged_only_where_owed_whole():
    q = D.disputed_tax_charge(got(gross=100.0, unpaid=(30.0, 20.0), interest=3.0, booked=40.0))
    assert q["charge"] == 100.0 and q["basis"] == "unrecognized_benefits"
    assert D.disputed_tax_charge(got(gross=100.0)) is None
    assert D.disputed_tax_charge(None) is None and D.disputed_tax_charge(got(liability=0.0)) is None


def test_the_disputed_tax_charge_leaves_the_cash_once_and_is_in_the_record():
    plain = V._b()
    q = {"amount": 4 * M, "share": 0.35, "charge": 1.4 * M, "basis": "liability", "end": "2025-12-31"}
    b = dict(plain, capital=dict(plain["capital"], disputed_tax=q))
    a0, rec0 = D.adjust_base(plain, None, 0.0, None)
    a, rec = D.adjust_base(b, None, 0.0, None)
    assert a["excess_cash"] == pytest.approx(a0["excess_cash"] - 1.4 * M) and rec["excess_cash_after"] == a["excess_cash"]
    assert rec["disputed_tax"] == q and "disputed_tax" not in rec0


# ---- no value under 0 ----

@pytest.mark.parametrize("value, want", [(-3.0, 0.0), (0.0, 0.0), (2.0, 2.0)])
def test_no_share_is_valued_under_0(monkeypatch, value, want):
    monkeypatch.setattr(D.ranges, "spread", lambda *a: {"low": 0.0, "high": 5.0})
    vals, why, v = D.range_values(lambda b, r, inp: (value, {}), (), {"range_key": None}, V.R, {}, {})
    assert vals == {"base": want, "bear": 0.0, "bull": 5.0} and why == []
    assert v.get("value_before_floor") == (value if value < 0 else None)
