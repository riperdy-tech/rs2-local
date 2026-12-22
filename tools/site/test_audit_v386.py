"""decided.v3.8.6 (outside audit 2026-12-22), inputs v27, value_family v3: a substituted interest stays interest and out of the non-operating items in
every year; an interim's basic share count carries its dilution; depreciation is never negative; a broker funded by its customers' balances is
financial; and only the reports one of these rules touches are valued again. Generic canned companies only."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import decided_value as D  # noqa: E402
import gemini_ondemand as G  # noqa: E402
import value_family as VF  # noqa: E402
from qwen_c.tests import test_value_capital_events as CE  # noqa: E402
from qwen_c.tests import test_value_checks as C  # noqa: E402
from qwen_c.tests import test_value_ytd as Y  # noqa: E402
from qwen_c.value import facts, inputs  # noqa: E402

M, E0 = 1e6, C.ENDS[-1]
BILLS = {e: 0.04 for e in C.ENDS}


def _s(*v, tag="T"):
    return C.series([None if x is None else x * M for x in v], tag) if None not in v else \
        {"values": [r for r in C.series([0.0 if x is None else x * M for x in v], tag)["values"] if v[C.ENDS.index(r["end"])] is not None]}


def _base(decided=True, **over):
    f = {**C.facts(), "eps_diluted": C.series([1.0] * 5), **over}
    return inputs.base({k: v for k, v in f.items() if v is not None}, market_cap=180 * M, bill_rate=0.04, decided=decided, bill_history=BILLS)


# ---- interest ----

def test_a_substituted_interest_is_in_no_year_of_the_non_operating_items():
    tagged, sub = _base(), _base(interest_expense=None, interest_paid=_s(1, 1, 1, 1, 1, tag="InterestPaidNet"))
    assert sub["k0_interest"] == 1 * M == tagged["k0_interest"]
    assert sub["nonop"]["k_other0"] == pytest.approx(tagged["nonop"]["k_other0"])           # before: 1 million more, the interest itself
    assert sub["nonop"]["history"] == pytest.approx(tagged["nonop"]["history"])
    assert sub["k0"] == pytest.approx(sub["k0_interest"] + sub["nonop"]["k_other0"] + sub["k0_nci"])          # the bridge is exact: zeroing the items leaves the interest


def test_an_earlier_year_without_interest_paid_is_left_out_not_taken_as_0():
    b = _base(interest_expense=None, interest_paid=_s(1, None, 1, 1, 1, tag="InterestPaidNet"))
    assert C.ENDS[1] not in b["nonop"]["history"] and b["nonop"]["years_left_out"] == [C.ENDS[1]]


def test_an_untagged_base_year_beside_tagged_earlier_years_takes_the_cash_interest():
    b = _base(interest_expense=_s(1, 1, 1, 1, None), interest_paid=_s(1, 1, 1, 1, 1, tag="InterestPaidNet"))
    assert b["k0_interest"] == 1 * M and b["nonop"]["history"] == pytest.approx(_base()["nonop"]["history"])


def test_a_company_that_files_no_interest_at_all_keeps_0_in_every_year():
    b = _base(interest_expense=None, debt_current=None, debt_noncurrent=None)
    assert b["k0_interest"] == 0.0 and len(b["nonop"]["history"]) == 5
    assert b["nonop"]["k_other0"] == pytest.approx(16 * M - 13 * M + 0.28 * M)


def test_interest_added_back_to_derive_operating_income_is_interest_also_where_cash_covers_the_debt():
    b = _base(operating_income=None, interest_expense=None, interest_paid=_s(2, 2, 2, 2, 2, tag="InterestPaidNet"), cash=_s(50, 50, 50, 50, 50))
    assert "kd_unused_delta_zero" in b["stamps"] and b["k0_interest"] == pytest.approx(2 * M)
    assert b["nonop"]["k_other0"] == pytest.approx(50 * M * 0.04)                             # only the interest code imputes on cash


# ---- depreciation ----

def test_a_depreciation_line_smaller_than_the_amortization_keeps_it_whole():
    sched = {f"amort_next_{k}": _s(1, 1, 1, 1, 1) for k in range(1, 6)}
    b = _base(amortization=_s(6, 6, 6, 6, 6), **sched)
    assert b["d_ratio"] == pytest.approx((4 + 4.2 + 4.5 + 4.7 + 5) / 450) and "da_leaves_amortization_out:T" in b["stamps"]
    ok = _base(amortization=_s(1, 1, 1, 1, 1), **sched)
    assert ok["d_ratio"] == pytest.approx((22.4 - 5) / 450) and not any(s.startswith("da_leaves") for s in ok["stamps"])
    assert _base(decided=False, amortization=_s(6, 6, 6, 6, 6), **sched)["d_ratio"] < 0           # the menu method is as before


# ---- shares ----

def _q(basic=100.0, diluted=120.0, ni=5.0):
    return {"basic": basic, "diluted": diluted, "start": "a", "end": "b", "net_income": ni}


@pytest.mark.parametrize("q, base_year, want", [
    (_q(), 7.0, (20.0, "from_interim_quarter")),
    (_q(ni=None), 7.0, (20.0, "from_interim_quarter")),
    (_q(diluted=100.0, ni=-5.0), 7.0, (7.0, "from_base_year")),          # a loss quarter leaves the dilution out
    (_q(basic=0.1, diluted=0.12), 7.0, (7.0, "from_base_year")),         # another scale (thousands) or class
    (None, 7.0, (7.0, "from_base_year")),
    (None, 0.0, (0.0, "from_base_year")),                                 # no dilution filed for the year is a value
    (None, None, (0.0, "not_filed_taken_as_0")),
])
def test_where_an_interims_dilution_comes_from(q, base_year, want):
    assert D.interim_dilution(100.0, q, base_year) == want


def test_an_interim_count_replaces_the_base_count_with_its_dilution_and_not_for_the_dilution_alone():
    def after(outstanding, q):
        b = {"shares": 120.0, "excess_cash": 0.0, "dilution0": 20.0}
        fig = {k: {"amount": 0.0} for k in D.EVENT_KEYS}
        ev = {"figures": fig, "shares_outstanding": {"amount": outstanding, "source": "xbrl"}, "stamps": [], "flags": [], "price": None, "market_cap": None,
              "interim_end": "2026-09-30", "dilution": q}
        a = dict(b)
        return a, D.apply_events(b, a, ev)["shares"]
    a, rec = after(100.0, _q())
    assert a["shares"] == 120.0 and not rec["replaced"]                   # 100 basic + 20 is the base's own 120: nothing changed
    a, rec = after(90.0, _q(basic=92.0, diluted=112.0))
    assert a["shares"] == 110.0 and rec["after"] == 110.0 and rec["replaced"] and rec["dilution"] == 20.0        # a buyback of 10, the dilution kept


def test_the_interims_own_counts_are_read_for_its_quarter():
    rows = CE.base_rows()
    c = CE.cf(rows)
    q0 = "2025-07-01"
    for tag, unit, quarter, ytd in (("WeightedAverageNumberOfSharesOutstandingBasic", "shares", 90.0, 95.0),
                                    ("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", 110.0, 112.0), ("NetIncomeLoss", "USD", 4.0, 9.0)):
        c["facts"]["us-gaap"][tag] = {"units": {unit: [Y.fact(q0, CE.E3, quarter, CE.Q3), Y.fact(CE.S, CE.E3, ytd, CE.Q3)]}}
    d = facts.capital_events(c, Y.T, CE.FY0, Y.subs())["dilution"]
    assert (d["basic"], d["diluted"], d["net_income"], d["start"]) == (90.0, 110.0, 4.0, q0)
    del c["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]
    assert facts.capital_events(c, Y.T, CE.FY0, Y.subs())["dilution"] is None


# ---- routing ----

@pytest.mark.parametrize("sic, liab, debt, want", [
    ("6200", 960.0, 10.0, "financial"),           # a broker: customers' balances fund it
    ("6200", 450.0, 160.0, "operating"),          # an exchange
    ("6321", 970.0, 490.0, "operating"),          # levered, but by borrowings
    ("6282", 960.0, 10.0, "operating"),           # a fee business
    ("7389", 960.0, 10.0, "operating"),           # not a financial SIC
])
def test_a_financial_sic_funded_by_its_customers_is_financial(sic, liab, debt, want):
    rows = lambda v: {"units": {"USD": [{"end": E0, "val": v, "accn": "A1", "form": "10-K", "filed": "2026-02-01"}]}}   # noqa: E731
    vals = lambda v: {"values": [{"end": E0, "value": v, "tag": "LongTermDebt", "form": "10-K", "accn": "A1"}]}         # noqa: E731
    subs = {"sic": sic, "filings": {"recent": {"form": ["10-K"], "accessionNumber": ["A1"], "filingDate": ["2026-02-01"],
                                               "acceptanceDateTime": ["2026-02-01T16:00:00.000Z"], "reportDate": [E0]}}}
    f = {"operating_income": vals(10.0), "revenue": vals(100.0), "debt_noncurrent": vals(debt), "debt_current": vals(0.0)}
    r = VF.family({"facts": {"us-gaap": {"Assets": rows(1000.0), "Liabilities": rows(liab)}}}, subs, f, datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert r["family"] == want


# ---- which reports are valued again ----

def _report(tmp_path, monkeypatch, base, shares=None):
    monkeypatch.setattr(G, "ROOT", tmp_path)
    monkeypatch.setattr(G, "_AUDIT_TOUCH", {})
    monkeypatch.setattr(G.vfacts, "fetch", lambda *a, **k: ({}, {"sic": "3500"}))
    monkeypatch.setattr(G.vfacts, "build", lambda *a, **k: {**C.facts(), "basic_shares": _s(9, 9, 9, 9, 9)})
    monkeypatch.setattr(G.vfacts, "capital_events", lambda *a: {"dilution": None})
    monkeypatch.setattr(VF, "family", lambda *a: {"route_evidence": "SIC 3500: default"})
    d = tmp_path / "cache" / "m3q_x" / "runs" / "AAA_20261220T000000Z_abc_decided_1000"
    d.mkdir(parents=True)
    res = {"T": "2026-12-20T00:00:00Z", "facts_provenance": {"companyfacts": {"url": "https://x/CIK0000000001.json"}},
           "base": {"fy0": E0, "k0": 1.0, "shares_weighted": 10 * M, **base}, "decided": {"adjustments": {"capital_events": {"shares": shares} if shares else None}}}
    (d / "result.json").write_text(json.dumps(res), encoding="utf-8")
    return {"ticker": "AAA", "date": "2026-12-20T00:00:00Z"}


@pytest.mark.parametrize("base, shares, want", [
    ({}, None, False),
    ({"substitutes": ["substitute:interest_expense:us-gaap:InterestPaidNet"]}, None, True),
    ({"substitutes": ["substitute:equity:us-gaap:StockholdersEquity"]}, None, False),
    ({"interest_from_filing": {"tagged_value": None}}, None, True),
    ({"interest_from_filing": {"tagged_value": 3.0}}, None, False),
    ({}, {"interim": 8 * M, "source": "xbrl", "replaced": True, "after": 8 * M}, True),           # one million dilutive shares were dropped
    ({}, {"interim": 9 * M, "source": "xbrl", "replaced": False, "after": 10 * M}, False),        # 9 basic + 1 is the count used
])
def test_only_a_report_the_audit_rules_change_is_due_again(tmp_path, monkeypatch, base, shares, want):
    assert G.audit_touches(_report(tmp_path, monkeypatch, base, shares)) is want


def test_a_name_that_now_takes_the_financial_route_is_due_again(tmp_path, monkeypatch):
    rep = _report(tmp_path, monkeypatch, {})
    monkeypatch.setattr(G.vfacts, "fetch", lambda *a, **k: ({}, {"sic": "6200"}))
    monkeypatch.setattr(VF, "family", lambda *a: {"route_evidence": "SIC 6200, funded by customers' balances: liabilities 96% of assets"})
    assert G.audit_touches(rep)


def test_a_report_whose_runs_cannot_be_read_is_due_again(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ROOT", tmp_path)
    monkeypatch.setattr(G, "_AUDIT_TOUCH", {})
    assert G.audit_touches({"ticker": "AAA", "date": "2026-12-20T00:00:00Z"})
