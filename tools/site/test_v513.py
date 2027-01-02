"""decided.v5.13 (2027-01-02): charges booked before the base year's end and still owed come off the value; debt that came with a purchase counts where a tag or a dividend hid it; figures
the filings themselves show to be filed wrongly are mended. Generic canned companies only."""
from datetime import datetime, timezone

import pytest

import decided_value as D
from qwen_c.value import facts
from test_decided_value import arrange, cash, reply, run

T = datetime(2026, 11, 1, tzinfo=timezone.utc)


# --- operating income filed before overhead -----------------------------------------------------------------------------------------------------------------------------------------------
def _cf(filed, gross=500.0, over=170.0, research=30.0, pretax=240.0, interest=50.0, quarter=True, **more):
    def line(v, q=None):
        rows = [{"start": f"{y}-01-01", "end": f"{y}-12-31", "val": v[y - 2021] if isinstance(v, list) else v, "form": "10-K", "fp": "FY", "accn": f"A-{y}", "filed": f"{y + 1}-02-20"} for y in range(2021, 2026)]
        return {"units": {"USD": rows + ([{"start": "2026-01-01", "end": "2026-09-30", "val": q, "form": "10-Q", "fp": "Q3", "accn": "Q-3", "filed": "2026-10-30"}] if q is not None and quarter else [])}}
    g = {"OperatingIncomeLoss": line(filed), "GrossProfit": line(gross, 400.0), "SellingGeneralAndAdministrativeExpense": line(over, 120.0), "ResearchAndDevelopmentExpense": line(research, 20.0),
         "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": line(pretax), "InterestExpense": line(interest), **{k: line(v) for k, v in more.items()}}
    return {"facts": {"us-gaap": {k: v for k, v in g.items() if v}}}


def _oi(cf):
    return {(f["start"], f["end"]): f["val"] for f in cf["facts"]["us-gaap"]["OperatingIncomeLoss"]["units"]["USD"]}


def test_a_total_of_the_divisions_filed_as_operating_income_gives_way_to_gross_profit_less_overhead():
    cf = _cf(430.0)
    got = facts.mend(cf, T)["operating_income"]
    assert got["research_taken_off"] and got["filed"]["2025-12-31"] == 430.0 and got["used"]["2025-12-31"] == 300.0
    assert _oi(cf)[("2025-01-01", "2025-12-31")] == 300.0 and _oi(cf)[("2026-01-01", "2026-09-30")] == 260.0       # the quarterly report's too, which files no total
    line = D.mended_line(got)
    assert "gross profit less selling, general and administrative costs and research costs" in line and "Write-offs and restructuring are not in" in line


def test_years_with_a_large_write_off_do_not_hide_it_and_research_inside_overhead_is_not_taken_twice():
    assert "operating_income" in facts.mend(_cf(430.0, pretax=[240.0, 240.0, 240.0, -60.0, 40.0], GoodwillImpairmentLoss=[0.0, 0.0, 0.0, 300.0, 200.0]), T)
    cf = _cf(430.0, over=200.0, pretax=250.0)                                        # overhead of 200 holds the research of 30: 300 fits pretax and interest, 270 does not
    assert facts.mend(cf, T)["operating_income"]["research_taken_off"] is False and _oi(cf)[("2025-01-01", "2025-12-31")] == 300.0


def test_an_operating_income_that_fits_the_other_lines_stays_as_filed():
    for cf in (_cf(300.0), _cf(430.0, pretax=380.0), _cf([300.0, 300.0, 300.0, 430.0, 430.0]),        # as filed; other income between; only two years
               _cf(430.0, gross=900.0, over=720.0, research=0.0)):                                       # the computed figure fits no better
        before = _oi(cf)
        assert "operating_income" not in facts.mend(cf, T) and _oi(cf) == before


def test_spending_filed_with_a_minus_sign_is_turned_and_cash_that_came_with_a_business_is_not():
    cf = _cf(300.0, PaymentsToAcquirePropertyPlantAndEquipment=[-10.0, -12.0, 14.0, -9.0, -8.0], PaymentsToAcquireBusinessesNetOfCashAcquired=-50.0)
    assert set(facts.mend(cf, T)["capex_sign"]) == {"2021-12-31", "2022-12-31", "2024-12-31", "2025-12-31"}
    g = cf["facts"]["us-gaap"]
    assert [f["val"] for f in g["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"]] == [10.0, 12.0, 14.0, 9.0, 8.0]
    assert {f["val"] for f in g["PaymentsToAcquireBusinessesNetOfCashAcquired"]["units"]["USD"]} == {-50.0}


def test_write_offs_are_not_added_back_to_a_margin_that_holds_none():
    b = {"ytd": {"start": "a", "end": "b", "revenue": 100.0, "operating_income": 20.0, "op_margin": 0.2, "before_write_offs": True}}
    line = D.year1_charges_line(b, {"write_offs": {"GoodwillImpairmentLoss": 9.0}})
    assert "0.2000, already without them" in line and "without the largest" not in line


# --- debt that came with a purchase ------------------------------------------------------------------------------------------------------------------------------------------------------
def test_dividends_count_against_the_interim_only_where_paid_by_then():
    div = {"payments": [["2026-03-01", 1.0], ["2026-06-01", 1.0], ["2026-12-01", 1.0]], "per_share": 3.0}
    assert D.dividends_by({"end": "2026-09-30", "dividends": 55.0}, div, 1000.0, 10.0, 0.0) == 55.0
    assert D.dividends_by({"end": "2026-09-30", "dividends": 55.0}, div, 1000.0, 10.0, 60.0) == 0.0
    assert D.dividends_by({"end": "2026-09-30"}, div, 1000.0, 10.0, 0.0) == 200.0 and D.dividends_by(None, div, 1000.0, 10.0, 0.0) == 0.0 == D.dividends_by({"end": "2026-09-30"}, None, 1000.0, 10.0, 0.0)


def _taken(bal=None, mc=1000.0, bought=40.0, ytd=None):
    fig = {k: {"amount": 0.0} for k in ("acquisitions_paid", "buybacks_paid", "shares_issued_proceeds", "special_distributions", "disposals_received")}
    fig["acquisitions_paid"]["amount"] = bought
    balance = {"cash": 10.0, "st": 0.0, "debt": 300.0, "end": "2026-09-30", "debt_then": 200.0, "financing": 0.0, "earned": 100.0, "free_cash": 40.0, **(bal or {})}
    return D.debt_taken_over({"c_ratio": 0.1, "ytd": ytd or {}}, {"excess_cash": 30.0 - bought}, {"figures": fig}, balance, mc, 0.0, 0.0)


def test_a_purchase_is_measured_with_the_debt_it_brought_and_spending_not_filed_is_taken_from_the_base_year():
    assert _taken()["amount"] == 100.0                                                # 40 paid is under a twentieth of 1000, 40 and the 100 of debt are not
    assert _taken(bought=20.0) is None and _taken(bought=0.0) is None                 # without a purchase a currency's move is no debt taken over
    assert _taken({"free_cash": None}) is None
    got = _taken({"free_cash": None}, ytd={"revenue": 600.0, "end": "2026-09-30"})
    assert got["amount"] == 100.0 and got["capital_spending_from_base_year"] is True
    assert _taken({"free_cash": None}, ytd={"revenue": 600.0, "end": "2026-06-30"}) is None


# --- charged before, still owed ----------------------------------------------------------------------------------------------------------------------------------------------------------
def test_the_balances_of_the_base_years_end_are_read_and_a_total_wins_over_its_parts():
    at = lambda v, end="2025-12-31": {"units": {"USD": [{"end": end, "val": v, "form": "10-K", "accn": "A", "filed": "2026-02-20"}]}}      # noqa: E731
    g = {"LitigationReserveCurrent": at(30.0), "LitigationReserveNoncurrent": at(70.0), "RestructuringReserve": at(20.0), "RestructuringReserveCurrent": at(15.0), "AccrualForEnvironmentalLossContingencies": at(9.0)}
    assert facts.still_owed({"facts": {"us-gaap": g}}, T, "2025-12-31") == {"lawsuits and settlements": 100.0, "restructuring": 20.0}
    assert facts.still_owed({"facts": {"us-gaap": dict(g, LitigationReserve=at(95.0))}}, T, "2025-12-31")["lawsuits and settlements"] == 95.0
    assert facts.still_owed({"facts": {"us-gaap": g}}, T, "2024-12-31") is None
    assert D.owed_shown({"a": 12.0, "b": 9.0}, 1000.0) and D.owed_shown({"a": 19.0}, 1000.0) is None and D.owed_shown(None, 1000.0) is None


def _owed(**over):
    return dict(cash(), what="a settlement", covered_by_others=None, last_payment_year=None, tax_deductible="yes", **over)


def _read(it, monkeypatch, amount=100.0, covered=0.0, kd=0.05, rf=0.04):
    monkeypatch.setattr(D, "_checked_item", lambda i, label, texts, sums=False: ([], {"amount": covered if "covered" in label else amount, "what": i["what"]}))
    b = {"fy0": "2025-12-31", "R0": 1000.0, "kd": kd, "tau": 0.2, "tau_long": 0.25, "capital": {"rf": rf}}
    return D.owed_read({D.STILL_OWED: it}, b, {})


def test_what_is_owed_is_taken_off_in_even_payments_after_tax_at_the_cost_of_debt_after_tax(monkeypatch):
    p, got = _read(dict(_owed(), last_payment_year=2027), monkeypatch)
    i = 0.05 * 0.75
    assert p == [] and got["years"] == 2 and got["charge"] == pytest.approx(50 * 0.75 / (1 + i) ** 0.5 + 50 * 0.75 / (1 + i) ** 1.5)
    assert _read(_owed(), monkeypatch)[1]["years"] == 3 and _read(dict(_owed(), last_payment_year=2024), monkeypatch)[1]["years"] == 1
    charge = lambda **k: _read(dict(_owed(), **k), monkeypatch)[1]["charge"]                          # noqa: E731
    assert charge(tax_deductible="no") == pytest.approx(charge() / 0.75) and charge(tax_deductible="partly") == charge(tax_deductible="not_stated") == pytest.approx(charge() * 0.875 / 0.75)
    assert _read(dict(_owed(), covered_by_others=dict(cash(), what="insurers")), monkeypatch, covered=40.0)[1]["charge"] == pytest.approx(0.6 * charge())


def test_a_company_near_default_owes_no_less_and_a_wrong_scale_is_sent_back(monkeypatch):
    far = dict(_owed(), last_payment_year=2040)
    assert _read(far, monkeypatch, kd=0.14)[1]["rate"] == pytest.approx(0.065 * 0.75) and _read(far, monkeypatch, kd=None)[1]["rate"] == pytest.approx(0.06 * 0.75)
    p, got = _read(_owed(), monkeypatch, amount=600.0)
    assert got is None and "check the scale" in p[0] and D.owed_read({}, {}, {}) == ([], None)


def test_a_malformed_answer_is_named_and_an_amount_of_zero_is_none():
    bad = dict(_owed(), tax_deductible="maybe", last_payment_year="2030", covered_by_others={"value": 1})
    p = D._adjustment_shape({"cash_not_free": None, "non_operating_recurring": None, D.STILL_OWED: bad})
    assert any("tax_deductible" in x for x in p) and any("last_payment_year" in x for x in p) and any("covered_by_others" in x for x in p)
    assert D._adjustment_shape({"cash_not_free": None, "non_operating_recurring": None}) == []
    obj = {D.STILL_OWED: dict(_owed(), value=0)}
    D.zero_events_as_none(obj)
    assert obj[D.STILL_OWED] is None


def test_an_answer_that_names_it_lowers_the_value_and_one_that_does_not_is_asked_once(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    monkeypatch.setattr(D, "owed_shown", lambda got, mc: {"lawsuits and settlements": 2.5e6})
    packet, *_ , sent, _x = arrange(tmp_path / "a", monkeypatch, [dict(reply(), **{D.STILL_OWED: _owed()})])
    r = run(tmp_path / "a", packet)
    got = r["decided"]["adjustments"][D.STILL_OWED]
    assert r["status"] == "ok" and len(sent) == 1 and got["amount"] == 2.5e6 and 0 < got["charge"] < 2.5e6
    assert r["base"]["still_owed"] and D.seen_by_read(r["base"])["still_owed"] == {"lawsuits and settlements": 2.5e6}
    packet, *_ , sent, _x = arrange(tmp_path / "b", monkeypatch, [reply(), reply()])
    q = run(tmp_path / "b", packet)
    assert q["status"] == "ok" and len(sent) == 2 and q["attempts"][0]["problems"] == [D.owed_question(q["base"], None)]
    assert any(f.startswith("charged_before_not_named_as_owed") for f in q["decided"]["flags"]) and q["values"]["base"] > r["values"]["base"]
    assert q["decided"]["adjustments"]["excess_cash_after"] - r["decided"]["adjustments"]["excess_cash_after"] == pytest.approx(got["charge"])


def test_the_instruction_says_where_such_payments_go():
    assert all(w in D.TASK for w in ("cash the company still had to pay at the end of the base year", "never put them in op_margin", "It does not hold a charge booked in year 1", '"charged_before_still_owed": null or'))
