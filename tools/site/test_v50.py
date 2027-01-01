"""decided.v5.9.2 (2027-01-02): the minority holders' profit where its plain tag is not filed. Generic canned companies only."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1]), str(HERE.parents[1] / "qwen_c" / "tests")]
from qwen_c.value import facts  # noqa: E402
from test_value_uv2 import T, doc, rows, subs  # noqa: E402

FIXED, PUTTABLE = "NetIncomeLossAttributableToNonredeemableNoncontrollingInterest", "NetIncomeLossAttributableToRedeemableNoncontrollingInterest"


def _nci(whole=(100, 110, 120), own=(70, 78, 84), eps=(0.70, 0.78, 0.84), **more):
    t = dict(Revenues=("USD", rows([1000, 1100, 1200])), ProfitLoss=("USD", rows(list(whole))), EarningsPerShareDiluted=("USD/shares", rows(list(eps))),
             WeightedAverageNumberOfDilutedSharesOutstanding=("shares", rows([100, 100, 100])))
    if own: t["NetIncomeLoss"] = ("USD", rows(list(own)))
    t.update({k: ("USD", rows(v)) for k, v in more.items()})
    out = facts.annual_facts(doc(**t), subs(), T)
    return [(v["value"], v["stamp"].split(";")[-1]) for v in out.get("nci_income", {}).get("values", []) if v.get("stamp")], out


def test_the_parts_are_the_minority_profit_where_the_plain_tag_is_not_filed():
    got, out = _nci(**{FIXED: [28, 30, 33], PUTTABLE: [2, 2, 3]})
    assert got == [(30, "nci_from_its_parts"), (32, "nci_from_its_parts"), (36, "nci_from_its_parts")]
    assert [v["value"] for v in out["net_income"]["values"]] == [70, 78, 84]


def test_the_plain_tag_goes_first_and_a_misused_part_is_not_read():
    plain = facts.annual_facts(doc(Revenues=("USD", rows([1000, 1100, 1200])), ProfitLoss=("USD", rows([100, 110, 120])), NetIncomeLoss=("USD", rows([97, 107, 117])),
                                   NetIncomeLossAttributableToNoncontrollingInterest=("USD", rows([3, 3, 3])), **{FIXED: ("USD", rows([97, 107, 117]))}), subs(), T)
    assert [v["value"] for v in plain["nci_income"]["values"]] == [3, 3, 3]
    assert _nci(own=(97, 107, 117), **{FIXED: [97, 107, 117]})[0] == []                            # the company's own profit under the minority's tag


def test_the_difference_needs_a_minority_balance_and_no_preferred_dividend():
    assert _nci()[0] == []                                                                         # no balance filed: nothing says whose it is
    base = dict(Revenues=("USD", rows([1000, 1100, 1200])), ProfitLoss=("USD", rows([100, 110, 120])), NetIncomeLoss=("USD", rows([85, 94, 102])))
    held = ("USD", [{k: v for k, v in r.items() if k != "start"} for r in rows([150, 160, 170])])
    out = facts.annual_facts(doc(**base, MinorityInterest=held), subs(), T)
    assert [(v["value"], v["stamp"]) for v in out["nci_income"]["values"]] == [(x, "nci_from_consolidated_less_own_profit") for x in (15, 16, 18)]
    paid = facts.annual_facts(doc(**base, MinorityInterest=held, PreferredStockDividendsIncomeStatementImpact=("USD", rows([15, 16, 18]))), subs(), T)
    assert "nci_income" not in paid


def test_consolidated_profit_alone_takes_the_parts_only_where_the_earnings_per_share_say_so():
    parts = {FIXED: [5, 5, 6], PUTTABLE: [25, 27, 30], "PreferredStockDividendsIncomeStatementImpact": [10, 10, 10]}
    got, _ = _nci(own=None, eps=(0.60, 0.68, 0.74), **parts)
    assert got == [(30, "nci_from_its_parts"), (32, "nci_from_its_parts"), (36, "nci_from_its_parts")]
    assert not any("parts" in s for _, s in _nci(own=None, eps=(0.90, 1.00, 1.10), **parts)[0])    # the filed earnings per share hold no minority share
