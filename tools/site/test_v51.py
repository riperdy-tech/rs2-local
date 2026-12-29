"""decided.v5.1 (outside review 2026-12-29): depreciation ends with the filed assets it is written off from and holds the amortization once; a net interest line gives way
to the interest paid; company size among the similar cases; a bank's preferred stock from the statement of equity; a fault of our own is told. Generic canned companies only."""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import alerts  # noqa: E402
import gemini_ondemand as G  # noqa: E402
from test_audit_v386 import C, E0, M, _base, _s  # noqa: E402
from test_v47 import _fact  # noqa: E402
from qwen_c.value import facts, inputs, ix_figures, ixbrl, ranges, tracked  # noqa: E402

SCHEDULE = {f"amort_next_{k}": _s(v) for k, v in enumerate((6, 6, 5, 4, 3), 1)}


def _co(**over):
    """Sales of 100, amortization of 7 with a filed schedule, 1 of depreciation beside it (million)."""
    return _base(**{**dict(da=_s(8, 8, 8, 8, 8, tag="DepreciationDepletionAndAmortization"), amortization=_s(7, 7, 7, 7, 7), capex=_s(1, 1, 1, 1, 1), ppe_net=_s(4, 4, 4, 4, 4)), **SCHEDULE, **over})


def path(b, capex, growth=0.0):
    R = [b["R0"] * (1 + growth) ** t for t in range(6)]
    return tracked._da_path(R, [capex * M] * 5, b["d_ratio"], b["ppe"], b.get("short_lived"))[0]


# ---- the amortization is taken out once, and whole ----
def test_a_total_a_hair_under_the_amortization_in_one_year_still_holds_it():
    b = _co(da=_s(6.9, 6.95, 8, 8, 8, tag="DepreciationDepletionAndAmortization"), depreciation_line=_s(1, 1, 1, 1, 1))
    assert not any(s.startswith("da_leaves_amortization_out") for s in b["stamps"]) and b["d_ratio"] == pytest.approx((37.85 - 35) / 450)
    assert b["ppe"]["da_org_0"] == pytest.approx(1 * M) and b["amort_schedule"][0] == 6 * M


def test_a_total_under_the_amortization_in_the_last_year_cannot_hold_it():
    b = _co(da=_s(8, 8, 8, 8, 6.9, tag="DepreciationDepletionAndAmortization"), ppe_net=_s(40, 40, 40, 40, 40))
    assert "da_leaves_amortization_out:DepreciationDepletionAndAmortization" in b["stamps"] and b["ppe"]["da_org_0"] == 6.9 * M          # never a depreciation under 0


def test_a_total_that_is_the_depreciation_alone_holds_none():
    far = _co(da=_s(1, 1, 1, 1, 1, tag="DepreciationDepletionAndAmortization"))
    assert "da_leaves_amortization_out:DepreciationDepletionAndAmortization" in far["stamps"] and far["ppe"]["da_org_0"] == 1 * M
    near = _co(da=_s(6.8, 7.2, 7.2, 7.2, 7.2, tag="DepreciationDepletionAndAmortization"), depreciation_line=_s(6.8, 7, 7, 7, 7), ppe_net=_s(40, 40, 40, 40, 40))        # under it by a hair once, but it is the depreciation line
    assert "da_leaves_amortization_out:DepreciationDepletionAndAmortization" in near["stamps"] and near["ppe"]["da_org_0"] == 7.2 * M


def test_the_part_of_the_amortization_outside_its_line_does_not_stay_in_the_depreciation():
    part = lambda *n1, **k: _co(amortization=_s(2, 2, 2, 2, 2), amort_next_1=_s(*n1), **k)                      # noqa: E731
    b = part(6.2, 6)                                                             # 2 on the line, 6.2 told a year earlier for this very year: 6 left would write a plant of 4 off in months
    assert "amortization_line_holds_a_part:2000000_of_6200000" in b["stamps"] and b["d_ratio"] == pytest.approx(0.018) and b["ppe"]["da_org_0"] == pytest.approx(1.8 * M)
    whole = _co()
    assert b["x0"] == pytest.approx(whole["x0"] - 0.8 * M * (1 - b["tau"]))        # before amortization, all of it: 6.2 against 7
    assert "amortization_line_holds_a_part:2000000_of_7000000" in part(6.2, 7)["stamps"]                          # purchases have lifted it since
    assert "amortization_line_holds_a_part:2000000_of_6000000" in part(9, 6)["stamps"]                            # never more than the whole total
    for bought in (part(1.9, 6), _co(amortization=_s(2, 2, 2, 2, 2))):              # a purchase in the year lifts the new schedule alone; no earlier schedule, no proof
        assert not any(s.startswith("amortization_line_holds_a_part") for s in bought["stamps"]) and bought["ppe"] is None or bought["ppe"]["da_org_0"] == 6 * M


# ---- depreciation ends with the assets ----
def _spent(**over):
    """A company that writes 7 of software and bought intangibles off a year, spends 1, and has 9 of them left; no schedule filed."""
    return _base(**{**dict(da=_s(5, 6, 7, 7, 7, tag="DepreciationDepletionAndAmortization"), amortization=_s(2, 2, 2, 2, 2), capex=_s(1, 1, 1, 1, 1), ppe_net=_s(9, 8, 7, 6, 3),
                           intangibles_finite=_s(10, 9, 8, 7, 6), amort_next_1=None), **over})


def test_what_is_written_off_beyond_new_spending_ends_with_the_balance():
    b = _spent()
    assert b["da_rule"] == "assets_run_off" and b["ppe"]["net"] == 9 * M and b["ppe"]["da_org_0"] == 7 * M and "short_lived" not in b
    da = path(b, 0.0)
    assert sum(da) == pytest.approx(9 * M) and da[0] == pytest.approx(7 * M) and da[3:] == [0.0, 0.0]
    kept = path(b, 1.0)
    assert kept[4] == pytest.approx(1 * M) and sum(kept) - 5 * M <= 9 * M                                                                             # then what is spent is what is written off


def test_a_balance_that_cannot_carry_the_past_year_is_not_all_there_is():
    fleet = _spent(ppe_net=_s(1, 1, 1, 1, 1), intangibles_finite=None, amortization=None)                                                             # leased vehicles under a name of their own
    assert fleet["da_rule"] == "pooled" and "da_fallback:net_plant_life_out_of_range(life -0.7)" in fleet["stamps"]
    old = _spent(ppe_net=_s(400, 400, 400, 400, 400))
    assert old["da_rule"] == "pooled"                                                                                                                  # a life beyond any plant's: under construction


def test_software_beside_the_plant_counts_and_software_inside_it_counts_once():
    soft = dict(intangibles_finite=None, amortization=None, software_written_off=_s(5, 5, 5, 5, 5), software_developed=_s(5, 5, 5, 5, 5), da=_s(6, 6, 6, 6, 6, tag="DepreciationAndAmortization"))
    beside = _spent(ppe_net=_s(8, 8, 8, 8, 8), software_net=_s(7, 7, 7, 7, 7), **soft)                                                                 # plant: +1 - 1; as one line it would be +6 - 6 too, so larger counts
    assert beside["ppe"]["net"] in (8 * M, 15 * M)
    inside = _spent(ppe_net=_s(8, 8, 8, 8, 4), software_net=_s(7, 7, 7, 7, 3), **dict(soft, software_developed=_s(5, 5, 5, 5, 1)))                     # the line fell by 4: 1 + 1 - 6
    assert inside["ppe"] is None or inside["ppe"]["net"] == 4 * M
    apart = _spent(ppe_net=_s(6, 6, 6, 6, 6), software_net=_s(20, 20, 20, 20, 20), **soft)                                                             # more than the plant: never inside it
    assert apart["ppe"]["net"] == 26 * M and apart["da_rule"] == "assets_rollforward"


def test_amortization_without_a_schedule_ends_with_its_balance():
    b = _base(da=_s(5, 5, 5, 5, 5, tag="DepreciationDepletionAndAmortization"), amortization=_s(2, 2, 2, 2, 2), capex=_s(3, 3, 3, 3, 3), ppe_net=_s(15, 15, 15, 15, 15), intangibles_finite=_s(5, 5, 5, 5, 5),
              amort_next_1=None)
    assert b["da_rule"] == "net_rollforward" and b["ppe"]["amort_flat"] == 2 * M and b["ppe"]["amort_left"] == 5 * M
    with_, without = path(b, 3.0), path(dict(b, ppe=dict(b["ppe"], amort_flat=0.0)), 3.0)
    assert [x - y for x, y in zip(with_, without)] == pytest.approx([2 * M, 2 * M, 1 * M, 0.0, 0.0])
    open_ = dict(b, ppe={k: v for k, v in b["ppe"].items() if k != "amort_left"})
    assert [x - y for x, y in zip(path(open_, 3.0), without)] == pytest.approx([2 * M] * 5)                                                            # no balance filed: no end known


def test_the_plant_beside_a_leased_out_fleet_and_the_vessels_are_plant():
    tags = [t for _, t, _ in facts.CONCEPTS["ppe_net"][1]]
    assert tags[0] == "PropertyPlantAndEquipmentNet" and tags[-2:] == ["PropertyPlantAndEquipmentExcludingLessorAssetUnderOperatingLeaseAfterAccumulatedDepreciation", "Ships"]          # last: only where no plant line is filed
    assert facts.CONCEPTS["ppe_gross"][1][-1][1] == "PropertyPlantAndEquipmentExcludingLessorAssetUnderOperatingLeaseBeforeAccumulatedDepreciation"


# ---- interest ----
def _net(**over):
    """5 of interest paid, 2 of it on the line tagged as interest, since 3 were earned on 75 of cash; nothing else between operating and pretax income."""
    return _base(**{**dict(interest_expense=_s(2, 2, 2, 2, 2), interest_paid=_s(5, 5, 5, 5, 5, tag="InterestPaidNet"), cash=_s(75, 75, 75, 75, 75), pretax_income=_s(9.9, 10.9, 11.9, 12.9, 13.9),
                           assets_current=_s(100, 100, 100, 100, 100), debt_noncurrent=_s(99, 99, 99, 99, 99)), **over})


def test_a_net_interest_line_beside_other_items_is_made_gross_too():
    b = _net()
    assert b["k0_interest"] == 5 * M and "interest_net_line_made_gross" in b["stamps"] and b["k0_interest"] / b["kd"] == pytest.approx(b["debt0"])        # the debt the forecast starts from is the filed one
    assert b["nonop"]["cash_apart"] == 0.0 and set(b["nonop"]["history"]) == set(C.ENDS)
    assert b["nonop"]["k_other0"] == pytest.approx(16 * M - 13.9 * M + 75 * M * 0.04 - 5 * M) == pytest.approx(b["nonop"]["history"][E0])
    assert max(b["nonop"]["history"].values()) - min(b["nonop"]["history"].values()) < 0.01 * M
    assert b["k0"] == pytest.approx(b["k0_interest"] + b["nonop"]["k_other0"] + b["k0_nci"])
    late = _net(interest_paid=_s(6, 6, 6, 6, 6, tag="InterestPaidNet"))
    assert late["k0_interest"] == pytest.approx(5 * M)                                                                                                     # what the interest on cash does not explain is the day of the payment
    part = _net(interest_expense=_s(0.5, 0.5, 0.5, 0.5, 0.5), interest_paid=_s(9, 9, 9, 9, 9, tag="InterestPaidNet"))
    assert part["k0_interest"] == 9 * M and "interest_as_charged:InterestPaidNet" in part["stamps"]                                                        # a line that is a small part of what is paid
    f = {"interest_paid": _s(5, 5, 5, 5, 5, tag="InterestPaidNet")}
    assert inputs.interest_basis(f, E0, 2 * M, 2 * M, 0.0, tagged=True, derived=True) == (2 * M, None, True, None, False)                                 # an interest given from outside, or a dealer's floor plan: base() passes no interest on cash


def test_a_net_line_under_zero_leaves_no_debt_under_zero():
    b = _net(interest_expense=_s(-1, -1, -1, -1, -1), pretax_income=_s(12.9, 13.9, 14.9, 15.9, 16.9))
    assert b["k0_interest"] == 5 * M and b["k0"] == pytest.approx(b["k0_interest"] + b["nonop"]["k_other0"] + b["k0_nci"])
    assert inputs.interest_basis({}, E0, -1.0, -2.0, 0.0, tagged=True, derived=False) == (0.0, None, False, None, False)
    told = _net(interest_expense=_s(-1, -1, -1, -1, -1), pretax_income=_s(12.9, 13.9, 14.9, 15.9, 16.9), interest_income=_s(6, 6, 6, 6, 6))
    assert told["k0_interest"] == 5 * M                                                                                                                    # also where the interest earned is filed


def test_a_net_line_with_nothing_beside_it_is_made_gross_where_the_cash_paid_says_so():
    """40 paid less 35 earned filed as 5: held as 5 and 35 apart, the 35 was charged a second time once the debt costs today's rate."""
    line = lambda **k: _base(cash=_s(75, 75, 75, 75, 75), assets_current=_s(100, 100, 100, 100, 100), pretax_income=_s(10, 11, 12, 13, 14), debt_noncurrent=_s(99, 99, 99, 99, 99), **k)      # noqa: E731   the gap is 2, the bill interest on cash 3
    tagged = line(interest_expense=_s(2, 2, 2, 2, 2), interest_paid=_s(5, 5, 5, 5, 5, tag="InterestPaidNet"))
    named = line(interest_expense=None, interest_net=_s(-2, -2, -2, -2, -2, tag="InterestIncomeExpenseNet"), interest_paid=_s(5, 5, 5, 5, 5, tag="InterestPaidNet"))
    old = line(interest_expense=_s(2, 2, 2, 2, 2), interest_paid=_s(2, 2, 2, 2, 2, tag="InterestPaidNet"))
    for b in (tagged, named):
        assert b["k0_interest"] == pytest.approx(5 * M) and b["kd"] == pytest.approx(0.05)
        assert "interest_net_line_made_gross" in b["stamps"] and "interest_on_cash_held_apart" not in b["stamps"] and b["k0"] == pytest.approx(old["k0"])                # whose it is, not how much
        assert max(map(abs, b["nonop"]["history"].values())) < 0.01 * M and b["nonop"]["cash_apart"] == 0.0 and set(b["nonop"]["history"]) == set(C.ENDS)
    assert old["k0_interest"] == 2 * M and old["nonop"]["cash_apart"] == pytest.approx(3 * M) and "interest_on_cash_held_apart" in old["stamps"]                          # as much paid as the line: the interest earned sits inside operating income
    derived = line(operating_income=None, interest_expense=_s(2, 2, 2, 2, 2), interest_paid=_s(5, 5, 5, 5, 5, tag="InterestPaidNet"))
    assert "oi_from_pretax_plus_interest" in derived["stamps"] and derived["k0_interest"] == pytest.approx(5 * M) and derived["k0"] == pytest.approx(old["k0"])             # an operating income made from pretax income and that line
    timing = line(interest_expense=_s(2, 2, 2, 2, 2), interest_paid=_s(9, 9, 9, 9, 9, tag="InterestPaidNet"))
    assert timing["k0_interest"] == pytest.approx(5 * M)                         # never above the line and the interest on cash: more is the day of the payment


# ---- the similar cases ----
def test_large_companies_are_held_against_large_ones():
    assert len(ranges.table()["groups"]["ordinary"]["windows"][0]) == 7 and all(len(g["windows"][0]) == 6 for k, g in ranges.table()["groups"].items() if k != "ordinary")
    width = lambda size: sum(ranges.half([c[j] for c in ranges.cases("ordinary", 0.10, 0.03, size)]) for j in (0, 1, 2))      # noqa: E731
    assert width(200.0) > width(None) > width(50_000.0)
    assert ranges.cases("commodity", 0.10, 0.03, 200.0) == ranges.cases("commodity", 0.10, 0.03)
    assert ranges.key_of("operating", [0.1] * 5, 3, 5e9)["size"] == 5000.0 and "size" not in ranges.key_of("financial", [0.1] * 5, 3)


# ---- a bank's preferred stock ----
def _eq(value, end=E0, member="PreferredStockMember", **more):
    dims = (("us-gaap:StatementEquityComponentsAxis", f"us-gaap:{member}"),) + tuple(more.items())
    return ixbrl.Fact("us-gaap:StockholdersEquity", None, end, dims, "USD", 0, value, 0, 0, False)


def test_the_preferred_balance_is_read_from_the_statement_of_equity():
    src = lambda *f: ix_figures.Source(ixbrl.Doc(list(f)), "a-1", "10-K", "2026-02-20", E0, "u")      # noqa: E731
    out, absent = {}, {"preferred_equity": "none"}
    assert ix_figures.fill_preferred(out, absent, src(_eq(3 * M), _eq(2 * M, C.ENDS[-2]), _eq(9 * M, member="RetainedEarningsMember"), _eq(1 * M, **{"x:SeriesAxis": "x:A"}), _fact("StockholdersEquity", 50 * M)), 8) == [C.ENDS[-2], E0]
    assert {v["end"]: v["value"] for v in out["preferred_equity"]["values"]} == {C.ENDS[-2]: 2 * M, E0: 3 * M} and absent == {}
    out = {}
    assert ix_figures.fill_preferred(out, {}, src(_eq(3 * M), _eq(4 * M)), 8) == [] and out == {}                                # two figures for one day: neither
    assert "preferred_equity" in facts.CONCEPTS


def test_a_banks_record_starts_with_the_first_filed_balance_of_a_preferred_that_was_there_before():
    from qwen_c.tests.test_value_fin import ENDS, bank_facts
    f = bank_facts()
    f["preferred_equity"] = {"values": [{"end": e, "value": 10 * M, "tag": "T", "form": "10-K"} for e in ENDS[-4:]]}
    paid = lambda ends: dict(f, preferred_dividends={"values": [{"end": e, "value": 0.5 * M, "tag": "T", "form": "10-K"} for e in ends]})      # noqa: E731
    before = inputs.base_financial(paid(ENDS), decided=True)
    assert len(before["book_hist"]) == 4 and f"history_from_first_filed_preferred:{ENDS[-4]}" in before["stamps"]
    issued = inputs.base_financial(paid(ENDS[-4:]), decided=True)                                                                # nothing paid before: an issue in the record
    assert len(issued["book_hist"]) == len(inputs.base_financial(bank_facts(), decided=True)["book_hist"]) and before["R1"] == issued["R1"]


# ---- the share count of a company whose filed profit per share is after its preferred dividends ----
def test_a_share_count_is_proven_after_the_filed_preferred_dividends():
    sh = C.facts()["diluted_shares"]["values"][-1]["value"] / M
    co = lambda eps, pdiv, **k: _base(eps_diluted=_s(*[eps / M] * 5), preferred_dividends=_s(*[pdiv * sh] * 5), **k)          # noqa: E731   net income per share is 1.00
    b = co(0.5, 0.5)
    assert b["shares_weighted"] == sh * M and "shares_proven_after_preferred_dividends" in b["stamps"]
    assert b["preferred"]["charge_pretax"] > 0.5 * sh * M                                                               # the same dividends are charged, once
    assert "shares_proven_after_preferred_dividends" not in co(0.98, 0.02)["stamps"]                                    # proven on net income: nothing more is asked
    for eps, pdiv in ((0.5, 0.2), (0.5, None), (0.01, 0.99), (1.7, 0.7)):                                               # it does not meet; none filed; an EPS too small to prove a count; the wrong way
        with pytest.raises(inputs.DeskRefusal) as e:
            co(eps, pdiv) if pdiv else _base(eps_diluted=_s(*[eps / M] * 5), ni_common=_s(*[0.5 * sh] * 5))
        assert e.value.code == "shares_scale_unverified"
    with pytest.raises(inputs.DeskRefusal):
        co(0.5, 0.5, decided=False)


# ---- a figure printed twice ----
def test_a_figure_repeated_in_coarser_rounding_is_one_figure():
    F = lambda v, dec: ixbrl.Fact("us-gaap:CashAndCashEquivalentsAtCarryingValue", None, E0, (), "USD", dec, v, 0, 0, False)          # noqa: E731
    table, text = F(19_655_000.0, -3), F(19_700_000.0, -5)
    assert ix_figures._agreed([text, table]) == (19_655_000.0, -3) and ix_figures._unique([table, text]) == 19_655_000.0
    assert ix_figures._agreed([table, F(19_655_000.0, -5)]) == (19_655_000.0, -5)                                       # the same value in both: as before
    assert ix_figures._unique([table, F(19_800_000.0, -5)]) is None                                                     # not that value rounded: two figures
    assert ix_figures._unique([table, F(19_656_000.0, -3)]) is None and ix_figures._unique([]) is None
    assert ix_figures._agreed([table, F(19_655_100.0, None)])[0] == 19_655_100.0                                        # the exact one


# ---- a fault of our own ----
def test_a_fault_of_our_own_is_told_and_its_end_too(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(alerts, "STATE", tmp_path / "alerts.json")
    monkeypatch.setattr(alerts, "notify_telegram", lambda text: sent.append(text) or True)
    say = lambda **d: ((tmp_path / "AAA.json").write_text(json.dumps(d), encoding="utf-8"), G.tell_defect("AAA"))      # noqa: E731
    say(valued=False, no_value_reason=G.qwen_site.NO_VALUE["input_missing"])
    assert sent == []
    say(valued=False, no_value_reason=G.qwen_site.NO_VALUE["engine_defect"])
    say(valued=False, no_value_reason=G.qwen_site.NO_VALUE["engine_defect"])
    assert len(sent) == 1 and "AAA has no value because of a fault in our own calculation" in sent[0]
    say(valued=True, no_value_reason=None)
    assert len(sent) == 2 and sent[1].startswith("✅")
    G.tell_defect("NOT_READ")
    assert len(sent) == 2
