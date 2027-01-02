"""decided.v5.12 (2027-01-02): a write-off that costs no cash stays out of year 1, a cash charge stays in. Generic canned companies only."""
import pytest

import decided_value as D
from qwen_c.value import facts
from test_decided_value import arrange, reply, run

START, END = "2026-01-01", "2026-09-30"


def _fact(val, accn="A-1", start=START, end=END):
    return {"units": {"USD": [{"accn": accn, "start": start, "end": end, "val": val, "form": "10-Q"}]}}


def test_write_offs_and_bought_research_of_the_reported_months_are_read_from_that_filing_alone():
    got = facts.year1_charges({"us-gaap": {
        "GoodwillImpairmentLoss": _fact(80e6), "AssetImpairmentCharges": _fact(95e6), "ImpairmentOfRealEstate": _fact(5e6, accn="A-0"), "ImpairmentOfOilAndGasProperties": _fact(9e6, start="2026-07-01"),
        "ImpairmentOfLongLivedAssetsHeldForUse": _fact(0.0), "RestructuringCostsAndAssetImpairmentCharges": _fact(120e6), "InventoryWriteDown": _fact(7e6),
        "OtherThanTemporaryImpairmentLossesInvestmentsAvailableforsaleSecurities": _fact(6e6), "ResearchAndDevelopmentExpense": _fact(50e6),
        "ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff": _fact(300e6)}}, "A-1", START, END)
    assert got == {"write_offs": {"GoodwillImpairmentLoss": 80e6, "AssetImpairmentCharges": 95e6},
                   "research_bought": {"ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff": 300e6}}


def _b(write_offs=None, research=None, **y):
    return {"fy0": "2025-12-31", "R0": 1000e6, "ytd": {"fy0": "2025-12-31", "start": START, "end": END, "revenue": 800e6, "operating_income": -20e6,
                                                     "charges": {"write_offs": write_offs or {}, "research_bought": research or {}}, **y}}


def test_only_charges_of_a_hundredth_of_a_years_sales_are_shown_and_the_record_says_they_are_no_target():
    assert D.year1_charges(_b({"GoodwillImpairmentLoss": 9e6})) is None and D.year1_charges(_b()) is None and D.year1_charges({"fy0": "x", "R0": 1.0}) is None
    assert D.year1_charges(_b({"GoodwillImpairmentLoss": 90e6}, fy0="2024-12-31")) is None                  # measured against another base year
    b = _b({"GoodwillImpairmentLoss": 100e6, "OtherAssetImpairmentCharges": 2e6}, {"ResearchBought": 50e6})
    line = D.year1_charges_line(b, D.year1_charges(b))
    assert "-0.0250 as filed, about 0.1000 without the largest" in line and "ResearchBought" in line and "no target for year 1" in line and "OtherAsset" not in line
    assert "operating margin" not in D.year1_charges_line(_b({"GoodwillImpairmentLoss": 100e6}, operating_income=None), D.year1_charges(b))


def test_the_question_is_asked_where_a_filed_write_off_is_not_named():
    c = {"write_offs": {"GoodwillImpairmentLoss": 80e6, "AssetImpairmentCharges": 100e6}}
    assert "AssetImpairmentCharges" in D.year1_question(c, None) and D.year1_question(c, {"amount": 40e6})
    assert D.year1_question(c, {"amount": 80e6}) is None                                                     # one line may hold another
    assert D.year1_question(None, None) is None and D.year1_question({"write_offs": {}, "research_bought": {"R": 1e9}}, None) is None


C = {"write_offs": {"GoodwillImpairmentLoss": 2.5e6}, "research_bought": {}}


def _named():
    from test_decided_value import cash
    return dict(cash(), what="goodwill written off")


def test_an_answer_that_names_it_needs_no_question_and_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "year1_charges", lambda b: C)
    monkeypatch.setattr(D, "year1_charges_line", lambda b, c: "a line")
    packet, _b_, _bar, sent, _ = arrange(tmp_path, monkeypatch, [dict(reply(), year_1_write_offs_left_out=_named())])
    r = run(tmp_path, packet)
    assert r["status"] == "ok" and len(sent) == 1 and r["decided"]["adjustments"]["year_1_write_offs_left_out"]["amount"] == 2.5e6
    assert not any("year_1_write_off_not_left_out" in f for f in r["decided"]["flags"])


def test_an_answer_that_does_not_is_asked_once_then_accepted_and_flagged(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "year1_charges", lambda b: C)
    monkeypatch.setattr(D, "year1_charges_line", lambda b, c: "a line")
    zero = dict(_named(), value=0)
    packet, _b_, _bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(), dict(reply(), year_1_write_offs_left_out=zero)])
    r = run(tmp_path, packet)
    assert r["status"] == "ok" and r["checked_attempt"] == 2 and len(sent) == 2 and r["attempts"][0]["problems"] == [D.year1_question(C, None)]
    assert any(f.startswith("year_1_write_off_not_left_out: 2,500,000 (GoodwillImpairmentLoss)") for f in r["decided"]["flags"])


def test_a_company_without_such_a_charge_is_read_as_before(tmp_path, monkeypatch):
    packet, b, _bar, sent, _ = arrange(tmp_path, monkeypatch, [reply()])
    r = run(tmp_path, packet)
    assert r["status"] == "ok" and len(sent) == 1 and "year1_charges" not in D.seen_by_read(b)


def test_a_read_is_asked_again_where_the_record_now_shows_a_charge():
    b = {**_b({"GoodwillImpairmentLoss": 100e6}), "k0": 0.0}
    plain = {**_b(), "k0": 0.0}
    assert D.seen_by_read(b)["year1_charges"]["write_offs"] == {"GoodwillImpairmentLoss": 100e6}
    assert not D.same_to_the_read(D.seen_by_read(plain), D.seen_by_read(b)) and D.same_to_the_read(D.seen_by_read(b), D.seen_by_read(b))


def test_the_instruction_tells_cash_from_no_cash():
    assert all(w in D.TASK for w in ("leave out a write-off of long-lived assets that costs no cash", "every charge settled in cash, whether already paid or still owed", "year_1_write_offs_left_out",
                                     "write-downs of inventory and receivables", "keep any other portion in"))
