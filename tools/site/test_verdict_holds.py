"""Operator 2026-12-22, before the AI book restarts: a value that misleads gets no verdict and stays on the page (an offer for the company, also behind a
reused reading; a large separation since the base year; debt left out of the interest line), and a BUY needs its two runs within 20% of each other.
decided.v3.8.7: cash interest paid is interest also where cash covers the debt. Generic canned companies only."""
import json
import time
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import decided_value as D  # noqa: E402
import gemini_ondemand as G  # noqa: E402
import test_audit_v386 as A  # noqa: E402

M = 1e6
OFFER = {"event_type": "acquisition_of_the_company", "status": "announced_pending", "support": "supported", "occurred_on": "December 1, 2026",
         "claim": "The controlling holder proposed to acquire all shares it does not own at an exchange ratio of 2.0."}
SPIN = {"event_type": "other_material_event", "status": "occurred", "support": "supported", "occurred_on": "October 1, 2026",
        "claim": "The company completed the spin-off of its larger segment."}


SOLD = dict(SPIN, claim="The company completed the sale of its oil and gas businesses in two countries to a larger producer for about 1.3 billion.")


def _site(tmp_path, monkeypatch, claims, growth=(0.05, 0.05), rep_no="yes", debt=100 * M, interest=5 * M, reused=True):
    monkeypatch.setattr(G, "ROOT", tmp_path)
    read = tmp_path / "cache" / "m3m_x" / "runs" / "AAA_20261101T000000Z_r_1"            # read in November, valued again in December
    read.mkdir(parents=True)
    (read / "analysis.json").write_text(json.dumps({"tasks": {"material_events": {"claims": claims}}}), encoding="utf-8")
    run = tmp_path / "cache" / "m3q_x" / "runs" / "AAA_20261220T000000Z_v_decided_1000"
    run.mkdir(parents=True)
    dec = {"inputs": {"rev_growth": [*growth, 0.03, 0.03, 0.03]}, "situation": {"base_year_representative": rep_no}}
    (run / "result.json").write_text(json.dumps({"T": "2026-12-20T00:00:00Z", "base": {"fy0": "2025-12-31", "debt0": debt, "k0_interest": interest}, "decided": dec}), encoding="utf-8")
    return {"ticker": "AAA", "date": "2026-12-20T00:00:00Z", "valued": True, "decided": {"version": "x"},
            **({"reading": {"run_dir": "cache/m3m_x/runs/AAA_20261101T000000Z_r_1", "reused": True}} if reused else {})}


# ---- an offer ----

@pytest.mark.parametrize("claim, want", [
    ("The company completed the sale of its oil and gas businesses to a larger producer for about $1.3 billion.", True),
    ("The sale of the coatings business, for $1.3 billion in cash, was completed on March 2, 2026.", True),
    ("The company closed the divestiture of its packaging segment.", True),
    ("Completed the sale of its U.S. consumer business for $400M.", True),
    ("Sale of a maker, Acme Inc.'s healthcare division, closed in June 2026.", True),
    ("Sold its North American division for $500M.", True),
    ("The company sold 2,000 cars to its business customers.", False),
    ("The company completed a sale-leaseback of 12 stores used by its core businesses.", False),
    ("The company completed the quarter. The sale of new cars fell in all businesses.", False),
    ("The company agreed to the sale of its packaging division.", False)])
def test_the_ways_a_filing_says_a_business_was_sold(claim, want):
    assert bool(G.BUSINESS_SOLD.search(claim)) == want


def test_a_long_run_of_initials_does_not_stall_the_search():
    t = time.perf_counter()
    for dots in ("A.B.C." * 40, "a.b.c." * 40, "Inc." * 40):
        assert not G.BUSINESS_SOLD.search(("Completed the sale of " + dots + " and nothing more ") * 5)
    assert time.perf_counter() - t < 1


def test_an_offer_is_found_behind_a_reused_reading(tmp_path, monkeypatch):
    why, offer = G.held_back(_site(tmp_path, monkeypatch, [OFFER]), 1000 * M)
    assert why == G.OFFER_REASON and offer == {"claim": OFFER["claim"], "date": "December 1, 2026"}


def test_a_purchase_the_company_makes_is_not_an_offer_for_it(tmp_path, monkeypatch):
    buys = dict(OFFER, claim="The company agreed to acquire 80% of a pet supplies maker for up to 400 million. Closing is expected next year.")
    assert G.held_back(_site(tmp_path, monkeypatch, [buys]), 1000 * M) == (None, None)


@pytest.mark.parametrize("claim", ["entered into an agreement to be acquired by a larger group", "signed a Merger Agreement with an affiliate of a fund",
                                   "a tender offer to acquire all remaining ADSs at US$16.25 per ADS", "each share converts into the right to receive cash",
                                   "a consortium will buy the company by a scheme of arrangement"])
def test_the_ways_a_filing_says_the_company_is_the_target(claim):
    assert G.COMPANY_IS_TARGET.search(claim)


@pytest.mark.parametrize("claim, want", [
    ("The company consummated its acquisition by a larger group; each outstanding share was converted into the right to receive $27.00 in cash.", True),
    ("The buyer and the company terminated their merger agreement, so the takeover did not proceed.", False),
    ("The company completed its purchase of a smaller maker for 100 million.", False)])
def test_a_company_that_has_been_acquired_gets_no_verdict(tmp_path, monkeypatch, claim, want):
    why, offer = G.held_back(_site(tmp_path, monkeypatch, [dict(OFFER, status="occurred", claim=claim)]), 1000 * M)
    assert (why is not None and why.startswith(G.ACQUIRED_REASON)) is want and offer is None


# ---- a separation ----

@pytest.mark.parametrize("claims, growth, rep_no, want", [
    ([SPIN], (-0.6, 0.03), "no", True),
    ([SPIN], (-0.1, -0.5), "no", True),                                                     # the fall lands in year 2
    ([SPIN], (-0.02, 0.01), "no", False),                                                   # a small business separated
    ([SPIN], (-0.6, 0.03), "yes", False),
    ([dict(SPIN, occurred_on="March 1, 2025")], (-0.6, 0.03), "no", False),                 # already in the base year
    ([dict(SPIN, status="announced_pending")], (-0.6, 0.03), "no", False),
    ([dict(SPIN, claim="The company began a voluntary separation program for staff.")], (-0.6, 0.03), "no", False),
    ([SOLD], (-0.8, 0.03), "no", True), ([SOLD], (-0.1, 0.03), "no", False),
    ([dict(SOLD, claim="The company sold 12 vessels for net proceeds of 246 million, and closed the year with record income.")], (-0.6, 0.03), "no", False),
    ([dict(SOLD, claim="The company sold its retained interest in a royalty for 240 million in cash.")], (-0.4, 0.03), "no", False),
    ([], (-0.6, 0.03), "no", False),                                                        # a cyclical fall is not a separation
])
def test_a_large_separation_since_the_base_year_holds_the_verdict(tmp_path, monkeypatch, claims, growth, rep_no, want):
    why, _ = G.held_back(_site(tmp_path, monkeypatch, claims, growth, rep_no), 1000 * M)
    assert (why is not None and why.startswith(G.SEPARATION_REASON)) is want


@pytest.mark.parametrize("printed, want", [("October 1, 2026", True), ("2026-01-02", True), ("third quarter of 2026", True), ("December 31, 2025", False),
                                           ("2025", False), ("not stated", False), (None, False)])
def test_a_printed_date_against_the_base_year(printed, want):
    assert G._after(printed, "2025-12-31") is want


# ---- debt the interest line leaves out ----

@pytest.mark.parametrize("debt, interest, cap, want", [
    (3000, 33, 2900, True), (3000, 87, 2900, False), (3000, 33, 20000, False),              # 1.1%; 2.9%; small beside the company
    (3000, 0, 2900, False),                                                                  # no interest found is another fault
    (0, 0, 2900, False), (3000, 33, None, False)])
def test_debt_with_almost_no_interest_beside_it_holds_the_verdict(tmp_path, monkeypatch, debt, interest, cap, want):
    why, _ = G.held_back(_site(tmp_path, monkeypatch, [], debt=debt * M, interest=interest * M), cap and cap * M)
    assert (why is not None and why.startswith(G.UNPRICED_REASON)) is want


def test_from_v39_only_the_debt_the_cash_does_not_cover_is_unpriced():
    base = {"debt0": 3000 * M, "k0_interest": 33 * M, "excess_cash": 3100 * M}
    run = lambda cash, **b: [{"base": dict(base, **b), "decided": {"adjustments": {"excess_cash_after": cash}}}]            # noqa: E731
    assert G.unpriced_debt(run(2900 * M), 2900 * M) == pytest.approx(0.011)                                               # before v3.9: cash at face beside it
    assert G.unpriced_debt(run(2900 * M, capital={}), 2900 * M) == pytest.approx(0.011)                                   # an empty record is none
    assert G.unpriced_debt(run(2900 * M, capital={"market_cap": 1}), 2900 * M) is None                                    # netted: 100 million is left
    assert G.unpriced_debt(run(500 * M, capital={"market_cap": 1}), 2900 * M) == pytest.approx(0.011)


# ---- the two runs ----

def _row(a, b):
    m = (a + b) / 2
    return {"valued": True, "price_at_publish": 10.0, "value_bear": m, "value_base": m, "value_bull": m, "value_per_filed_share": {"base": m}, "seed_base": {"1000": a, "3000": b}}


def test_a_buy_needs_its_two_runs_within_20_percent():
    prob = {"bear": 0.25, "base": 0.5, "bull": 0.25}
    assert G.verdict(_row(30.0, 33.0), 0.1, prob)[0] == "BUY"
    v, why, a = G.verdict(_row(29.0, 55.0), 0.1, prob)
    assert v == "WATCH" and "61.9% apart" in why and a > 0
    assert G.verdict(_row(3.0, 6.0), 0.1, prob)[0] == "AVOID"                               # only a BUY is lowered


# ---- interest where cash covers the debt (inputs v28) ----

def test_interest_paid_on_a_debt_that_cash_covers_is_interest():
    over = dict(interest_expense=None, interest_paid=A._s(1, 1, 1, 1, 1, tag="InterestPaidNet"), cash=A._s(20, 20, 20, 20, 21))
    b = A._base(**over)
    assert b["debt0"] == 20 * M and b["k0_interest"] == 1 * M and b["kd"] == 0.0 and b["delta"] == 0.0
    assert "kd_unused_delta_zero" in b["stamps"] and "interest_paid_held_as_interest_cash_covers_debt" in b["stamps"]
    assert b["nonop"]["history"] == pytest.approx(A._base(cash=over["cash"])["nonop"]["history"])           # as where the expense is tagged
    assert b["k0"] == pytest.approx(b["k0_interest"] + b["nonop"]["k_other0"])
