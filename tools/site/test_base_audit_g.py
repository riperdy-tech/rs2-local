"""The base audit of 2026-12-19 (decided.v3.7, inputs v23), on the canned company of test_value_checks: G1 restricted cash outside the counted
line, G3 preferred dividends, G4 the minority share, G5 the year-end share count. Each fix applies to the decided method only."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import decided_value as D  # noqa: E402
from qwen_c.tests import test_value_checks as C  # noqa: E402
from qwen_c.value import inputs  # noqa: E402

M = 1e6
E0 = C.ENDS[-1]


def _f(**over):
    return {**C.facts(), "eps_diluted": C.series([1.0] * 5), **over}


def _base(f, decided=True):
    return inputs.base(f, market_cap=180 * M, bill_rate=0.04, decided=decided)


def _one(v, tag="T"):
    return {"values": [{"end": E0, "value": v, "tag": tag, "form": "10-K", "accn": "0001-25-000010"}]}


# ---- G3: preferred dividends (PREFERRED_LIKE) ----

def test_preferred_dividends_are_a_fixed_charge_ahead_of_the_common_holders():
    plain = _base(_f())
    f = _f(preferred_dividends=_one(1 * M), eps_diluted=C.series([0.9] * 5))       # (NI - dividends) / shares = the filed diluted EPS
    b = _base(f)
    tau = b["tau"]
    assert b["x0"] == pytest.approx(plain["x0"] - 1 * M)                          # the after-tax dividend leaves the holders' earnings
    assert b["k0"] == pytest.approx(plain["k0"] + 1 * M / (1 - tau))              # held flat in dollars inside K_0
    assert b["preferred"]["charge_pretax"] == pytest.approx(1 * M / (1 - tau))
    assert "preferred_dividends_held_as_fixed_charge" in b["stamps"]
    assert inputs.bridge_x_margin(b, [b["oi0"] / b["R0"]], [b["R0"]])[0] * b["R0"] == pytest.approx(b["x0"])   # the bridge still returns X_0


def test_preferred_counted_as_converted_in_diluted_eps_is_not_charged_twice():
    plain = _base(_f())
    b = _base(_f(preferred_dividends=_one(1 * M)))                                 # NI / shares = the filed diluted EPS (1.0): if-converted
    assert b["x0"] == pytest.approx(plain["x0"]) and b["preferred"]["if_converted"]
    assert "preferred_counted_as_converted_in_diluted_eps_not_charged" in b["stamps"]


def test_a_preferred_balance_without_dividends_is_stamped_not_guessed():
    plain = _base(_f())
    b = _base(_f(preferred_equity=_one(50 * M)))
    assert b["x0"] == plain["x0"] and b["preferred"] is None
    assert "preferred_balance_filed_without_dividends_not_charged" in b["stamps"]


def test_preferred_converted_or_redeemed_during_the_year_is_not_charged():
    plain = _base(_f())
    two = {"values": [{"end": e, "value": v, "tag": "T", "form": "10-K", "accn": "a"} for e, v in ((C.ENDS[-2], 25 * M), (E0, 0.0))]}
    b = _base(_f(preferred_dividends=_one(1 * M), eps_diluted=C.series([0.9] * 5), preferred_temporary=two))
    assert b["x0"] == pytest.approx(plain["x0"]) and b["preferred"]["gone"] and "preferred_gone_at_year_end_not_charged" in b["stamps"]


def test_preferred_is_not_charged_outside_the_decided_method():
    f = _f(preferred_dividends=_one(0.4 * M), eps_diluted=C.series([0.96] * 5))     # inside the strict 5% share check of the other methods
    assert _base(f, decided=False)["x0"] == _base(_f(), decided=False)["x0"]


# ---- G4: the minority share grows with the business (NCI_LIKE) ----

def test_the_minority_share_scales_with_revenue_and_the_base_year_is_unchanged():
    f = _f(nci_income=C.series([0.5 * M] * 5))
    b = _base(f)
    tau = b["tau"]
    assert b["k0_nci"] == pytest.approx(0.5 * M / (1 - tau))
    flat = {k: v for k, v in b.items() if k != "k0_nci"}                            # the v3.6 bridge: the share held flat in dollars
    m0 = b["oi0"] / b["R0"]
    assert inputs.bridge_x_margin(b, [m0], [b["R0"]]) == pytest.approx(inputs.bridge_x_margin(flat, [m0], [b["R0"]]))
    r2 = 2 * b["R0"]
    new, old = inputs.bridge_x_margin(b, [m0], [r2])[0] * r2, inputs.bridge_x_margin(flat, [m0], [r2])[0] * r2
    assert old - new == pytest.approx(b["k0_nci"] * (1 - tau))                     # doubling revenue doubles the minority share
    assert "k0_nci" not in _base(f, decided=False)


def test_a_minority_that_absorbs_losses_is_zero_in_the_base_year_and_the_bridge():
    plain = _base(_f())
    b = _base(_f(nci_income=C.series([-0.5 * M] * 5)))
    assert b["k0_nci"] == 0.0 and "nci_negative_zeroed" in b["stamps"]
    assert b["x0"] == pytest.approx(plain["x0"]) and b["k0"] == pytest.approx(plain["k0"])        # no credit in X_0, none in K_0 or any X_t


# ---- G5: the year-end share count (BUYBACK_LIKE) ----

def test_a_buyback_during_the_year_uses_the_year_end_count():
    f = _f(shares_period_end=_one(9 * M), basic_shares=_one(10 * M))
    b = _base(f)
    assert b["shares"] == pytest.approx(9 * M) and b["shares_weighted"] == pytest.approx(10 * M)
    assert "shares_year_end_outstanding_used:-10.0%" in b["stamps"]


def test_the_year_end_count_carries_the_dilution_of_the_year():
    f = _f(shares_period_end=_one(9 * M), basic_shares=_one(9.5 * M))           # diluted 10 against basic 9.5
    assert _base(f)["shares"] == pytest.approx(9 * M + 0.5 * M)                    # v24: the dilution is added, not multiplied


def test_a_small_change_another_class_or_a_missing_part_keeps_the_weighted_count():
    assert _base(_f(shares_period_end=_one(9.95 * M), basic_shares=_one(10 * M)))["shares"] == pytest.approx(10 * M)
    other = _base(_f(shares_period_end=_one(3 * M), basic_shares=_one(10 * M)))
    assert other["shares"] == pytest.approx(10 * M) and "share_count_yearend_outside_band:0.30" in other["stamps"]
    none = _base(_f(shares_period_end=_one(9 * M)))
    assert none["shares"] == pytest.approx(10 * M) and "shares_year_end_not_checked" in none["stamps"]
    assert _base(_f(shares_period_end=_one(9 * M), basic_shares=_one(10 * M)), decided=False)["shares"] == pytest.approx(10 * M)


# ---- G1: restricted cash outside the counted line (RESTRICTED_LIKE) ----

def _cash_f(cash_tag="CashAndCashEquivalentsAtCarryingValue", total=9 * M, **over):
    f = _f(cash=C.series([5 * M, 5 * M, 5 * M, 6 * M, 7 * M], tag=cash_tag), **over)
    if total is not None:
        f["cash_incl_restricted"] = _one(total)
    return f


def test_the_record_names_the_counted_line_and_the_restricted_cash_outside_it():
    cd = _base(_cash_f(restricted_cash_current=_one(2 * M)))["cash_detail"]
    assert cd["restricted_outside"] == pytest.approx(2 * M) and not cd["includes_restricted"]
    assert cd["restricted_filed"] == {"restricted_cash_current": 2 * M}
    assert "leaves out the restricted cash the company reports outside it: $2.0 million" in D.cash_line_text(cd)
    inc = _base(_cash_f(cash_tag="CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", total=None))["cash_detail"]
    assert inc["includes_restricted"] and inc["restricted_outside"] == 0.0 and "INCLUDES restricted cash" in D.cash_line_text(inc)
    ifrs = _base(_cash_f(cash_tag="CashAndCashEquivalents", total=None))["cash_detail"]
    assert ifrs["ifrs"] and ifrs["restricted_outside"] is None and "cash note" in D.cash_line_text(ifrs)


def test_a_named_amount_equal_to_the_restricted_cash_outside_the_line_is_refused():
    b = _base(_cash_f(restricted_cash_current=_one(2 * M)))
    assert D.restricted_outside_match(2.01 * M, b["cash_detail"])[1] == pytest.approx(2 * M)
    assert D.restricted_outside_match(1.5 * M, b["cash_detail"]) is None          # cash inside the line stays nameable
    obj = {"cash_not_free": {"value": "2,000", "scale": "thousands", "what": "restricted cash",
                             "quotes": [{"id": "F1", "quote": "restricted cash of $2,000"}]}, "non_operating_recurring": None}
    problems = D.read_adjustments(obj, b, {"F1": "The company held restricted cash of $2,000 thousand at year end."})[0]
    assert len(problems) == 1 and "already leaves it out" in problems[0]
    obj["cash_not_free"].update(value="1,500", what="minimum cash", quotes=[{"id": "F1", "quote": "a minimum cash balance of $1,500"}])
    assert D.read_adjustments(obj, b, {"F1": "Loan covenants require a minimum cash balance of $1,500 thousand."})[0] == []


def test_no_restricted_cash_known_outside_means_no_refusal():
    for cd in (_base(_cash_f(cash_tag="CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", total=None))["cash_detail"],
               _base(_cash_f(total=None))["cash_detail"], None):
        assert D.restricted_outside_match(2 * M, cd) is None


def test_part_of_the_restricted_cash_named_again_gets_one_repair_then_a_flag():
    b = _base(_cash_f(restricted_cash_current=_one(2 * M)))
    obj = {"cash_not_free": {"value": "1,500", "scale": "thousands", "what": "restricted cash",
                             "quotes": [{"id": "F1", "quote": "restricted cash of $1,500"}]}, "non_operating_recurring": None}
    texts = {"F1": "Of it, restricted cash of $1,500 thousand secures letters of credit."}
    first = D.read_adjustments(obj, b, texts)[0]
    assert len(first) == 1 and "INSIDE the counted cash" in first[0]
    second = D.read_adjustments(obj, b, texts, attempt=2)
    assert second[0] == [] and second[3]["near_restricted"]


def test_the_preferred_charge_follows_the_year_end_balance_and_a_par_balance_is_not_the_claim():
    two = lambda a, c: {"values": [{"end": e, "value": v, "tag": "T", "form": "10-K", "accn": "a"} for e, v in ((C.ENDS[-2], a), (E0, c))]}   # noqa: E731
    half = _base(_f(preferred_dividends=_one(1 * M), eps_diluted=C.series([0.9] * 5), preferred_equity=two(20 * M, 10 * M)))
    assert half["preferred"]["charge_pretax"] == pytest.approx(1 * M * 10 / 15 / (1 - half["tau"])) and "pdiv_scaled_to_yearend_balance" in half["stamps"]
    par = _base(_f(preferred_dividends=_one(1 * M), eps_diluted=C.series([0.9] * 5), preferred_equity=two(0.01 * M, 0.01 * M)))
    assert par["preferred"]["charge_pretax"] == pytest.approx(1 * M / (1 - par["tau"])) and "pdiv_par_value_only" in par["stamps"]


def test_a_loss_year_with_no_dilution_is_stamped():
    f = _f(shares_period_end=_one(9 * M), basic_shares=_one(10 * M), diluted_shares=_one(10 * M))
    stamps = []
    assert inputs.year_end_shares(f, E0, 10 * M, stamps, ni0=-1 * M) == pytest.approx(9 * M)
    assert "dilution_masked_by_loss" in stamps
    stamps = []
    inputs.year_end_shares(f, E0, 10 * M, stamps, ni0=1 * M)
    assert "dilution_masked_by_loss" not in stamps
