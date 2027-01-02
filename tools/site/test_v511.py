"""decided.v5.11 (2027-01-02): the newest share count by class of stock; stakes outside owners can sell back; bought drug royalties are no bank; spending and
depreciation under a company's own label; quarters of 16 weeks. Generic canned companies only."""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1]), str(HERE.parents[1] / "tools" / "paper_books")]
import decided_value as D  # noqa: E402
import value_family as VF  # noqa: E402
from test_audit_v386 import M, _base  # noqa: E402
from qwen_c.value import facts, ix_figures, ixbrl  # noqa: E402

Q_END, Q_START = "2026-09-30", "2026-07-01"
CLASS = "us-gaap:StatementClassOfStockAxis"


def _count(value, member=None, name="dei:EntityCommonStockSharesOutstanding", start=None, end="2026-10-26", axis=CLASS):
    return ixbrl.Fact(name, start, end, ((axis, f"x:{member}"),) if member else (), "shares", 0, value, 0, 0, False)


def _average(value, member=None):
    return _count(value, member, "us-gaap:WeightedAverageNumberOfSharesOutstandingBasic", Q_START, Q_END)


def _cover(*facts_):
    return ix_figures.cover_shares(ixbrl.Doc(list(facts_)), Q_END)


# ---- the share count ----
def test_the_classes_on_the_cover_are_added_up_and_proven_by_the_quarters_own_average():
    got = _cover(_count(60 * M, "CommonClassAMember"), _count(40 * M, "CommonClassBMember"), _average(101 * M))
    assert got == {"value": 100 * M, "classes": 2, "average": 101 * M}
    by_class = _cover(_count(60 * M, "CommonClassAMember"), _count(40 * M, "CommonClassBMember"), _average(61 * M, "CommonClassAMember"), _average(40 * M, "CommonClassBMember"))
    assert by_class["value"] == 100 * M and by_class["average"] == 101 * M


def test_a_total_printed_beside_its_classes_is_not_a_class():
    got = _cover(_count(60 * M, "CommonClassAMember"), _count(40 * M, "CommonClassBMember"), _count(100 * M, "CommonStockMember"), _average(99 * M))
    assert (got["value"], got["classes"]) == (100 * M, 2)
    assert _cover(_count(50 * M, "CommonClassAMember"), _count(50 * M, "CommonClassBMember"), _average(100 * M))["value"] == 100 * M      # two equal classes are two


def test_votes_or_units_without_a_share_in_the_profits_and_other_registrants_are_not_counted():
    assert _cover(_count(60 * M, "CommonClassAMember"), _count(40 * M, "CommonClassBMember"), _average(60 * M)) is None                   # the profit is split over class A alone
    assert _cover(_count(60 * M, "CommonClassAMember"), _count(40 * M, "CommonClassBMember")) is None                                     # nothing to prove it by
    other = _count(5 * M, "SubsidiaryMember", axis="dei:LegalEntityAxis")
    assert _cover(_count(60 * M, "CommonClassAMember"), _count(40 * M, "CommonClassBMember"), other, _average(100 * M))["value"] == 100 * M
    assert _cover(_count(60 * M, "CommonClassAMember"), _count(61 * M, "CommonClassAMember"), _average(60 * M)) is None                   # one class, two counts


def test_a_cover_with_one_plain_count_is_read_as_it_is():
    assert _cover(_count(80 * M), _average(82 * M)) == {"value": 80 * M, "classes": 1, "average": 82 * M}


def test_the_events_take_the_covers_sum_only_where_the_feed_has_no_count(monkeypatch):
    ev = {"found": True, "accn": "a", "end": Q_END, "form": "10-Q", "filed": "2026-10-28", "shares_outstanding": None, "shares_absent": "no cover-page share count in a"}
    monkeypatch.setattr(D.facts, "fetch", lambda *a, **k: ({}, {}, None))
    for k in ("disputed_tax", "pension_owed", "outside_owners", "insurers_hold"):
        monkeypatch.setattr(D.facts, k, lambda *a, **kw: None)
    monkeypatch.setattr(D.facts, "capital_events", lambda *a, **k: dict(ev))
    asked = []
    monkeypatch.setattr(D.ix_figures, "interim_cover", lambda cik, subs, accn, end, online, root: asked.append((accn, end, online)) or {"value": 9 * M, "classes": 2, "average": 9 * M})
    got = D.code_capital_events("1", None, "2025-12-31", online=True)
    assert got["shares_outstanding"]["value"] == 9 * M and got["shares_absent"] is None and asked == [("a", Q_END, True)]
    ev["shares_outstanding"] = {"value": 8 * M}
    assert D.code_capital_events("1", None, "2025-12-31")["shares_outstanding"] == {"value": 8 * M} and len(asked) == 1
    ev["shares_outstanding"] = None
    monkeypatch.setattr(D.ix_figures, "interim_cover", lambda *a, **k: None)
    assert D.code_capital_events("1", None, "2025-12-31")["shares_absent"] == "no cover-page share count in a"                        # not proven: as before


# ---- outside owners ----
MC = 1000 * M


def _owners(put=None, rest=None, nci=0.0, f=None):
    b = dict(_base(), k0_nci=nci)
    got = {"redeemable": put and {"value": put, "end": "2026-09-30"}, "ordinary": rest and {"value": rest, "end": "2026-09-30"}}
    return b, D.outside_owners_charge(f or {}, b, got, 0.085, MC)


def test_a_stake_that_can_be_sold_back_costs_at_least_its_filed_balance():
    b, q = _owners(put=100 * M)
    assert q["charge"] == 100 * M and not q["dominant"]
    b, q = _owners(put=100 * M, nci=5 * M)
    worth = 5 * M * (1 - b["tau"]) / 0.06
    assert q["worth"] == pytest.approx(worth) and q["charge"] == pytest.approx(100 * M - worth)
    assert _owners(put=20 * M, nci=5 * M)[1]["charge"] == 0.0                       # the profit taken off is worth more
    assert _owners(put=9 * M)[1]["charge"] == 0.0                                   # under 1% of the market value
    assert _owners()[1] is None and D.outside_owners_charge({}, _base(), None, 0.085, MC) is None


def test_an_ordinary_stake_is_not_taken_off_but_a_dominant_one_leaves_no_value():
    assert _owners(rest=200 * M)[1]["charge"] == 0.0 and not _owners(rest=200 * M)[1]["dominant"]
    assert _owners(rest=250 * M)[1]["dominant"] and _owners(rest=200 * M, put=50 * M)[1]["dominant"]
    b, q = _owners(rest=300 * M, nci=10 * M)
    assert not q["dominant"]                                                        # its share of the profit accounts for it
    series = {"nci_equity": {"values": [{"end": _base()["fy0"], "value": 400 * M}]}}
    assert _owners(f=series)[1]["dominant"]                                         # a foreign filer: the annual report's own balance


def test_the_charge_leaves_the_cash_and_is_recorded():
    b, q = _owners(put=100 * M)
    b = dict(b, capital={"market_cap": MC, "price": None, "outside_owners": q})
    a, rec = D.adjust_base(b, None, 0.0, None)
    assert a["excess_cash"] == pytest.approx(b["excess_cash"] - 100 * M) and rec["outside_owners"]["charge"] == 100 * M


def test_the_balances_of_outside_owners_are_the_newest_filed():
    at = lambda end, v: {"end": end, "val": v, "filed": "2026-10-28", "form": "10-Q", "accn": "a"}            # noqa: E731
    cf = {"facts": {"us-gaap": {"RedeemableNoncontrollingInterestEquityCarryingAmount": {"units": {"USD": [at("2025-12-31", 5.0), at(Q_END, 7.0)]}},
                                "MinorityInterest": {"units": {"USD": [at(Q_END, 3.0)]}}}}}
    T = datetime(2027, 1, 2, tzinfo=timezone.utc)
    assert facts.outside_owners(cf, T) == {"redeemable": {"value": 7.0, "end": Q_END}, "ordinary": {"value": 3.0, "end": Q_END}}
    assert facts.outside_owners({"facts": {"us-gaap": {}}}, T) is None


# ---- the route ----
def test_bought_royalties_filed_as_loans_make_no_bank():
    lends = lambda sic: VF._route(sic, 0.0, 0.0, 0.87, 0.9, None, None, "operating")                       # noqa: E731
    assert lends("2834")[0] == "financial" and lends("2834")[1].startswith("lending book")                   # what family() turns away for DRUG_SIC
    assert "2834" in VF.DRUG_SIC and not {"7389", "6141", "3523"} & VF.DRUG_SIC


# ---- own labels ----
def test_the_wider_words_name_spending_on_plant_and_nothing_else():
    yes = ("PaymentsToAcquireMachineryAndEquipment", "PaymentsToAcquirePropertyPlantAndEquipmentIncludingSoftware", "PaymentsForSoftware", "PaymentsToAcquireBuildings",
           "PaymentsToAcquireWaterSystemsUsingCompanyFunds", "ProceedsPaymentsFromCapitalExpenditures", "PaymentsForCapitalExpenditures")
    no = ("PaymentsToAcquireBusinessesNetOfCashAcquired", "PaymentsToAcquireInvestments", "ProceedsFromSaleOfPropertyPlantAndEquipment", "PaymentsToAcquireNotesReceivable",
          "PaymentsForProceedsFromOtherInvestingActivities", "ProceedsFromSaleOfMachineryAndEquipment", "CapitalExpendituresIncurredButNotYetPaid")
    assert all(ix_figures.is_capex_tag(f"x:{n}") for n in yes) and not any(ix_figures.is_capex_tag(f"x:{n}") for n in no)


def test_the_names_of_depreciation_and_amortization():
    yes = ("DepreciationAndIntangibleAssetAmortization", "DepreciationAndAmortization", "DepreciationAndAmortizationExcludingDebtFinancingCostsAndDiscounts",
           "DepreciationDepletionAndAmortizationIncludingDiscontinuedOperations")
    no = ("DepreciationAmortizationAndImpairment", "Depreciation", "AmortizationOfFinancingCosts", "AmortizationOfIntangibleAssets", "DepreciationAndAmortizationIncludingDebtCosts")
    assert all(ix_figures.is_da_tag(f"x:{n}") for n in yes) and not any(ix_figures.is_da_tag(f"x:{n}") for n in no)


def _flow(name, value, row, year=2025, neg=False, table=1):
    return ixbrl.Fact(name, f"{year}-01-01", f"{year}-12-31", (), "USD", -6, value * M, row, table, neg)


def _operating(*more, total=100, year=2025):
    return [_flow("us-gaap:NetIncomeLoss", 60, 1, year), _flow("x:DepreciationAndIntangibleAssetAmortization", 50, 2, year), _flow("us-gaap:IncreaseDecreaseInInventories", 10, 3, year, True), *more,
            _flow("us-gaap:NetCashProvidedByUsedInOperatingActivities", total, 9, year)]


def _read(doc, have=()):
    out = {"da": {"tags": [], "values": [{"end": e, "value": 1.0, "tag": "Old"} for e in have]}}
    src = ix_figures.Source(ixbrl.Doc(doc), "acc", "10-K", "2026-02-20", "2025-12-31", "u")
    return ix_figures.fill_da_line(out, {}, src, 5), out["da"]["values"]


def test_the_one_line_of_the_cash_flow_statement_is_read_where_the_section_adds_up():
    done, vals = _read(_operating() + _operating(year=2024), have=("2014-12-31",))
    assert done == ["2024-12-31", "2025-12-31"] and [v["value"] for v in vals] == [50 * M, 50 * M]           # the filing's years only
    assert _read(_operating(total=130))[0] == []                                                             # the lines do not add up
    assert _read(_operating(_flow("x:DepreciationAndAmortization", 0, 4)))[0] == []                          # two such lines
    assert _read(_operating(), have=("2025-12-31",))[0] == []                                                # nothing new
    assert _read(_operating(_flow("us-gaap:AdjustmentsToReconcileNetIncome", 40, 5)))[0] == ["2025-12-31"]   # a subtotal printed inside the section


# ---- the calendar ----
def test_quarters_of_sixteen_weeks_and_a_moved_year_are_quarters():
    q = facts._quarter
    assert (q("2026-03-01", "2026-06-20"), q("2026-03-01", "2026-09-12"), q("2026-02-01", "2026-11-07")) == (1, 2, 3)
    assert q("2026-06-01", "2026-09-30") == 1 and q("2026-01-01", "2026-05-31") is None and q("2026-01-01", "2026-12-31") is None


# ---- utilities under rate regulation ----
def test_a_regulated_utility_is_told_by_its_code_its_margin_and_what_only_regulated_prices_leave():
    marks = {"balances": .10, "plant": 0.0}
    r = lambda sic, m, family="operating", s=marks: D.regulated_utility({"_sic": sic, "_regulated": s}, {"op_margin0": m}, family)      # noqa: E731
    assert r("4911", .25) and r(4924, .10) and not r("4911", .06) and not r("4911", None) and not r("3674", .25) and not r("4911", .25, "real_estate")
    assert r("4911", .25, s={"balances": 0.0, "plant": .45}) and not r("4924", .45, s={"balances": .015, "plant": .36}) and not r("4924", .45, s=None)     # a gas exporter, a power producer


def test_the_marks_are_read_from_the_newest_balance_sheet():
    one = lambda v, end="2026-09-30", **k: {"units": {"USD": [{"end": end, "val": v, "filed": "2026-11-01", **k}]}}                                     # noqa: E731
    g = {"Assets": one(1000.0), "RegulatoryAssetsNoncurrent": one(60.0), "RegulatoryAssetsCurrent": one(10.0), "RegulatoryLiabilities": one(30.0), "RegulatoryLiabilityNoncurrent": one(25.0),
         "PublicUtilitiesPropertyPlantAndEquipmentNet": one(700.0), "PublicUtilitiesPropertyPlantAndEquipmentPlantInService": one(900.0, end="2019-12-31")}
    base = [{"end": "2025-12-31"}]
    assert facts.regulated_shares({"facts": {"us-gaap": g}}, base) == {"balances": .10, "plant": .70}
    assert facts.regulated_shares({"facts": {"us-gaap": {"Assets": one(1000.0)}}}, base) == {"balances": 0.0, "plant": 0.0}
    assert facts.regulated_shares({"facts": {"us-gaap": {}}}, base) is None and facts.regulated_shares({"facts": {"us-gaap": g}}, []) is None


# ---- a report the shared data lacks ----
def _subs(*rows):
    col = lambda k: [r[k] for r in rows]                                                                                 # noqa: E731
    return {"filings": {"recent": {k: col(k) for k in ("accessionNumber", "form", "filingDate", "reportDate", "acceptanceDateTime", "primaryDocument")}}}


def _row(accn, form, filed, report):
    return {"accessionNumber": accn, "form": form, "filingDate": filed, "reportDate": report, "acceptanceDateTime": f"{filed}T16:30:00.000Z", "primaryDocument": "a.htm"}


def test_a_report_the_shared_data_holds_nothing_of_is_read_from_its_own_document(monkeypatch):
    facts._OWN_DOCUMENTS.clear()
    fact = lambda name, v, start=None, end=Q_END, dims=(), unit="USD", dec=-5: ixbrl.Fact(name, start, end, dims, unit, dec, v, 1, 1, False)      # noqa: E731
    doc = ixbrl.Doc([fact("us-gaap:Revenues", 1_200_000.0, "2026-01-01"), fact("us-gaap:Revenues", 1_234_567.0000000002, "2026-01-01", dec=None), fact("us-gaap:Assets", 9e6), fact("x:Own", 1.0),
                     fact("us-gaap:Assets", 5e6, dims=(("dei:LegalEntityAxis", "x:SubsidiaryMember"),)), fact("dei:EntityCommonStockSharesOutstanding", 7e6, end="2026-10-20", unit="shares")])
    read = []
    monkeypatch.setattr(facts.sec_store, "get", lambda url, **k: read.append(url) or b"<html/>")
    monkeypatch.setattr(facts.ix_figures.ixbrl, "parse", lambda html: doc)
    subs = _subs(_row("0000000001-26-000009", "10-Q", "2026-10-28", Q_END), _row("0000000001-26-000005", "10-Q", "2026-07-28", "2026-06-30"), _row("0000000001-26-000001", "10-K", "2026-02-18", "2025-12-31"))
    old = {"end": "2025-12-31", "val": 8e6, "accn": "0000000001-26-000001", "form": "10-K", "fp": "FY", "filed": "2026-02-18"}
    cf = lambda: {"facts": {"us-gaap": {"Assets": {"units": {"USD": [dict(old)]}}}}}                                     # noqa: E731
    T = datetime(2027, 1, 2, tzinfo=timezone.utc)
    got = cf()
    assert facts._from_own_documents(1, got, subs, T, online=False, root=None) == ["0000000001-26-000009"] and len(read) == 1      # the newest quarter alone: not June, not the annual it has
    gaap = got["facts"]["us-gaap"]
    assert [r["val"] for r in gaap["Revenues"]["units"]["USD"]] == [1_234_567.0] and [r["val"] for r in gaap["Assets"]["units"]["USD"]] == [8e6, 9e6]     # the exact one; not the subsidiary's
    assert got["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"][0]["end"] == "2026-10-20" and "x" not in got["facts"]
    assert gaap["Revenues"]["units"]["USD"][0]["start"] == "2026-01-01" and "start" not in gaap["Assets"]["units"]["USD"][1]
    facts._from_own_documents(1, cf(), subs, T, online=False, root=None)
    assert len(read) == 1                                                                                                 # a document is read once
    assert facts._from_own_documents(1, cf(), subs, datetime(2026, 9, 1, tzinfo=timezone.utc), online=False, root=None) == ["0000000001-26-000005"]     # as of September: June
    facts._OWN_DOCUMENTS.clear()

    def absent(url, **k):
        raise facts.sec_store.StoreError("not stored")
    monkeypatch.setattr(facts.sec_store, "get", absent)
    same = cf()
    assert facts._from_own_documents(1, same, subs, T, online=False, root=None) == [] and same == cf()                    # cannot be had: as before
