"""decided.v3.9 and decided.fin.v3 (own audit 2026-12-23), inputs v29, facts v22: dividends paid since the base year leave the value; cash pays the debt first
and net cash unlevers the rate; a large sale's proceeds are held to the interim's balance; a tax rate the read calls passing gives way to the current
year's; short-term investments are counted once and under every filed tag; and a stored reply is valued again without a model call. Generic
canned companies only, each number by hand."""
import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import decided_financial as DF  # noqa: E402
import decided_value as D  # noqa: E402
import gemini_ondemand as G  # noqa: E402
import test_audit_v386 as A  # noqa: E402
from qwen_c.tests import test_value_capital_events as CE  # noqa: E402
from qwen_c.tests import test_value_checks as C  # noqa: E402
from qwen_c.tests import test_value_ytd as Y  # noqa: E402
from qwen_c.value import distributions, facts  # noqa: E402

M = 1e6
INP = {"rev_growth": [0.03] * 5, "op_margin": [0.16] * 5, "long_run_op_margin": 0.16, "terminal_growth": 0.025, "fade_years": 5, "return_on_new_investment_long_run": 0.15,
       "capex_to_revenue": 0.06}
R = 0.09


def _b(**over):
    b = dict(A._base(), stub_days=0)
    return dict(b, capital={"market_cap": 180 * M, "price": 18.0, "rf": 0.05, "erp": 0.05, "dividends": None, "balance": None}, **over)


# ---- dividends ----

def _events(**amounts):
    fig = {k: {"amount": float(amounts.get(k, 0.0))} for k in D.EVENT_KEYS}
    return {"figures": fig, "shares_outstanding": None, "stamps": [], "flags": [], "price": 18.0, "market_cap": 180 * M, "interim_end": "2026-09-30", "dilution": None}


def test_rolled_forward_a_value_holds_the_dividends_already_paid():
    """A company that pays out everything: worth D/(r - g) at each year's end after its dividend. The desk's roll-forward gives that plus the year's D."""
    d1, g = 1.0, 0.02
    v0 = d1 / (R - g)
    assert v0 * (1 + R) - d1 == pytest.approx(d1 * (1 + g) / (R - g))


def test_dividends_paid_since_the_base_year_leave_the_cash_once():
    b = _b()
    b["capital"]["dividends"] = {"per_share": 0.5, "payments": [], "from": "a", "to": "b"}
    a, rec = D.adjust_base(b, None, 0.0, None)
    assert a["excess_cash"] == pytest.approx(b["excess_cash"] - 0.5 * 10 * M)                                         # 180 / 18 = 10 million quoted shares
    a, rec = D.adjust_base(b, None, 0.0, _events(special_distributions=3 * M))                                       # a special one already taken off
    assert a["excess_cash"] == pytest.approx(b["excess_cash"] - 5 * M) and rec["capital_position"]["dividends"]["taken_off"] == pytest.approx(2 * M)
    a, rec = D.adjust_base(b, None, 0.0, _events(special_distributions=9 * M))                                       # never given back
    assert a["excess_cash"] == pytest.approx(b["excess_cash"] - 9 * M) and rec["capital_position"]["dividends"]["taken_off"] == 0.0


@pytest.mark.dividends
def test_the_dividend_record_counts_what_went_ex_after_the_base_year_and_by_t(tmp_path):
    T = datetime(2026, 12, 20, tzinfo=timezone.utc)
    rows = [("2025-12-31", 9.0), ("2026-01-02", 0.1), ("2026-09-01", 0.2), ("2026-12-20", 0.4), ("2026-12-21", 9.0)]
    got, why = distributions.paid_since("AAA", "2025-12-31", T, online=True, fetch=lambda s: rows, root=tmp_path)
    assert why is None and got["per_share"] == pytest.approx(0.7) and len(got["payments"]) == 3
    boom = lambda s: (_ for _ in ()).throw(ValueError("no price record"))                                             # noqa: E731
    assert distributions.paid_since("AAA", "2025-12-31", T, online=False, root=tmp_path)[0]["per_share"] == pytest.approx(0.7)       # from the cache
    assert distributions.paid_since("BBB", "2025-12-31", T, online=True, fetch=boom, root=tmp_path) == (None, "dividend_download_failed:ValueError")
    assert distributions.paid_since("CCC", "2025-12-31", T, online=True, fetch=lambda s: [], root=tmp_path)[0]["per_share"] == 0.0  # pays none: a value


# ---- cash and debt ----

@pytest.mark.net_cash
def test_cash_pays_the_debt_and_takes_its_interest_with_it():
    b = _b()                                                                                                          # cash 7, debt 20, interest 1 million
    n, r = D.net_cash(b, R)
    assert n["excess_cash"] == 0.0 and r == R                                                                         # nothing left over: the stock's own rate
    assert b["k0_interest"] - n["k0_interest"] == pytest.approx(1 * M * 7 / 20) == b["k0"] - n["k0"]


@pytest.mark.net_cash
def test_net_cash_is_at_face_and_the_operating_equity_carries_the_stocks_beta_unlevered_for_it():
    b = _b(excess_cash=65 * M)                                                                                        # 45 million of 180 left after the debt
    n, r = D.net_cash(b, R)
    assert n["excess_cash"] == 45 * M and n["k0_interest"] == pytest.approx(0.0)
    assert r == pytest.approx(0.05 + (0.8 / 0.75) * 0.05)                                                             # beta 0.8; the cash is a quarter of the equity
    abroad = dict(b, capital=dict(b["capital"], country=0.03))
    assert D.net_cash(abroad, R + 0.03)[1] == pytest.approx(r + 0.03)                                                 # the points for its countries are no beta: added once, not unlevered
    assert D.net_cash(_b(excess_cash=170 * M), R)[1] == pytest.approx(0.05 + 2.0 * 0.05)                              # never above the clamp
    assert D.net_cash(_b(excess_cash=900 * M), R)[1] == pytest.approx(0.05 + 2.0 * 0.05)                              # more cash than market value
    assert D.net_cash(_b(excess_cash=65 * M), 0.17)[1] == pytest.approx(0.17)                                         # a beta above the clamp is never lowered


@pytest.mark.net_cash
def test_net_cash_changes_nothing_without_cash_or_without_the_runs_capital():
    b = _b(excess_cash=-5 * M)
    assert D.net_cash(b, R) == (b, R) or D.net_cash(b, R)[0]["excess_cash"] == -5 * M and D.net_cash(b, R)[1] == R
    plain = {k: v for k, v in _b().items() if k != "capital"}
    assert D.net_cash(plain, R) == (plain, R)


@pytest.mark.net_cash
def test_the_value_of_an_indebted_company_no_longer_counts_the_cash_whole():
    b = _b()
    plain = {k: v for k, v in b.items() if k != "capital"}
    v, v0 = D.value_inputs(b, R, INP)[0], D.value_inputs(plain, R, INP)[0]
    assert v0 - 7 * M / b["shares"] < v < v0                                                                          # the cash is worth the interest it saves, less than its face


@pytest.mark.net_cash
def test_cash_is_never_worth_more_than_its_face():
    dear = _b(k0=_b()["k0"] + 5 * M, k0_interest=6 * M, kd=0.30)                                                      # 6 million of interest on 20 of debt
    plain = {k: v for k, v in dear.items() if k != "capital"}
    assert D.desk_value(D.net_cash(dear, R)[0], R, INP)[0] > D.value_inputs(plain, R, INP)[0]                         # the interest saved would be worth more
    assert D.value_inputs(dear, R, INP)[0] == pytest.approx(D.value_inputs(plain, R, INP)[0])                         # so the cash stays at face


# ---- a large sale ----

def test_the_proceeds_of_a_large_sale_are_held_to_the_interims_balance():
    b = _b()
    b["capital"]["balance"] = {"cash": 30 * M, "st": 5 * M, "debt": 10 * M, "end": "2026-09-30", "dividends": 1 * M}  # filed net cash 25
    b["capital"]["dividends"] = {"per_share": 0.1, "payments": [], "from": "a", "to": "b"}                            # 1 million
    a, rec = D.adjust_base(b, None, 0.0, _events(disposals_received=50 * M))                                         # implied: 7 + 50 - 20 = 37
    assert rec["capital_position"]["disposal_held_to_interim"]["taken_off"] == pytest.approx(11 * M)                 # 37 - (25 + 1)
    assert a["excess_cash"] - b["debt0"] == pytest.approx(25 * M)                                                     # the filed net cash, the dividend already out of it
    a, rec = D.adjust_base(b, None, 0.0, _events(disposals_received=8 * M))                                          # under 5% of the market cap: as it was
    assert rec["capital_position"]["disposal_held_to_interim"] is None
    b["capital"]["balance"] = dict(b["capital"]["balance"], cash=90 * M)                                             # the company holds more: nothing is added
    assert D.adjust_base(b, None, 0.0, _events(disposals_received=50 * M))[1]["capital_position"]["disposal_held_to_interim"] is None


def test_the_interims_balance_and_tax_come_from_the_filing():
    c = CE.cf(CE.base_rows())
    g = c["facts"]["us-gaap"]
    inst = lambda v: [{"end": CE.E3, "val": v, "accn": CE.Q3, "form": "10-Q", "filed": CE.FILINGS[CE.Q3][1]}]          # noqa: E731
    for tag, v in (("CashAndCashEquivalentsAtCarryingValue", 30.0), ("LongTermDebtNoncurrent", 8.0), ("LongTermDebtCurrent", 2.0)):
        g[tag] = {"units": {"USD": inst(v)}}
    for tag, v in (("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", 50.0), ("IncomeTaxExpenseBenefit", 12.0)):
        g[tag] = {"units": {"USD": [Y.fact(CE.S, CE.E3, v, CE.Q3)]}}
    ev = facts.capital_events(c, Y.T, CE.FY0, Y.subs())
    assert ev["balance"] == {"cash": 30.0, "st": 0.0, "debt": 10.0, "end": CE.E3, "debt_then": None, "financing": None, "free_cash": None, "earned": None, "dividends": None} and ev["tax"]["rate"] == pytest.approx(0.24)
    del g["LongTermDebtNoncurrent"], g["LongTermDebtCurrent"]
    g["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"]["units"]["USD"][0]["val"] = -5.0
    ev = facts.capital_events(c, Y.T, CE.FY0, Y.subs())
    assert ev["balance"] is None and ev["tax"] is None                                                               # not filed; a loss has no rate


# ---- tax ----

def _taxed(tau, ytd, answer="no", stat=0.21):
    f = {**C.facts(), "eps_diluted": C.series([1.0] * 5), **({"statutory_tax_rate": C.series([stat] * 5, "EffectiveIncomeTaxRateReconciliationAtFederalStatutoryIncomeTaxRate")} if stat is not None else {})}
    b = dict(_b(), tau=tau, bill_source="x", g_anchor=0.03)
    return D.tax_adjusted(f, b, 180 * M, {"situation": {"tax_rate_representative": {"answer": answer}}}, {"tax": ytd and {"rate": ytd}})


@pytest.mark.parametrize("tau, ytd, want", [(0.02, 0.46, 0.265), (0.07, 0.20, 0.20), (0.05, 0.10, 0.10), (0.36, 0.30, 0.30), (0.36, 0.05, 0.21), (0.02, 0.01, 0.02)])
def test_a_passing_tax_rate_gives_way_to_this_years_between_the_filed_and_the_statutory(tau, ytd, want):
    b, rec = _taxed(tau, ytd)
    assert b["tau"] == pytest.approx(want) and (rec is None) is (want == tau)
    assert b["capital"] and b["nonop"]                                                                               # the run's own records are carried


@pytest.mark.parametrize("kw", [{"answer": "yes"}, {"answer": "unclear"}, {"stat": None}])
def test_the_filed_rate_stays_where_the_read_or_the_filings_do_not_say_otherwise(kw):
    b, rec = _taxed(0.02, **{"ytd": 0.3, **kw})
    assert b["tau"] == 0.02 and rec is None


# ---- short-term investments ----

def test_short_term_investments_inside_the_cash_line_are_counted_once():
    b = A._base(cash=A._s(20, 20, 20, 20, 20), st_investments=A._s(5, 5, 5, 5, 5), cash_and_st_total=A._s(20, 20, 20, 20, 20))
    assert b["excess_cash"] == 20 * M and "st_investments_already_in_the_cash_line" in b["stamps"]
    b = A._base(cash=A._s(20, 20, 20, 20, 20), st_investments=A._s(5, 5, 5, 5, 5), cash_and_st_total=A._s(25, 25, 25, 25, 25))
    assert b["excess_cash"] == 25 * M and "st_investments_already_in_the_cash_line" not in b["stamps"]
    tags = [t for _, t, _ in facts.CONCEPTS["st_investments"][1]]
    assert tags[:2] == ["ShortTermInvestments", "MarketableSecuritiesCurrent"] and {"CurrentInvestments", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"} <= set(tags)


# ---- a stored reply ----

def test_what_the_read_was_shown_is_the_filed_figures_and_not_the_rate_or_the_cash_step():
    b = _b()
    assert D.seen_by_read(b) == D.seen_by_read({k: v for k, v in b.items() if k != "capital"}) == D.seen_by_read(json.loads(json.dumps(b)))
    assert D.seen_by_read(b) != D.seen_by_read(dict(b, k0_interest=2 * M)) and D.seen_by_read(b) != D.seen_by_read(dict(b, tau=0.3))
    h = copy.deepcopy(b)
    h["nonop"]["history"][C.ENDS[0]] += 5e5
    assert D.seen_by_read(b) != D.seen_by_read(h)


def test_the_worker_finds_the_reply_behind_a_report(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ROOT", tmp_path)
    monkeypatch.setattr(G, "ONDEMAND", tmp_path / "od")
    (tmp_path / "od").mkdir()
    (tmp_path / "od" / "AAA.json").write_text(json.dumps({"ticker": "AAA", "date": "2026-12-20T00:00:00Z"}), encoding="utf-8")
    for seed, status, judge in ((1000, "ok", "good-1"), (3000, "no_call", None), (5000, "ok", "claude-haiku-9")):
        d = tmp_path / "cache" / "m3q_x" / "runs" / f"AAA_20261220T000000Z_a_decided_{seed}"
        d.mkdir(parents=True)
        (d / "result.json").write_text(json.dumps({"seed": seed, "ticker": "AAA", "status": status, "base": {"R0": 1.0}, "inputs": {"a": 1}, "judged_by": judge, "judged_attempt": 2,
                                                   "decided": {"reasons": {"x": {"quotes": [{"id": "REC", "quote": "r 0.09"}, {"id": "f1", "quote": "z"}]}}}}), encoding="utf-8")
    assert G.stored_reply("AAA", 1000) == {"reply": '{"a": 1}', "shown": D.seen_by_read({"R0": 1.0}), "quotes": ["r 0.09"], "judge": "good-1", "attempt": 2}
    assert G.stored_reply("AAA", 5000) is None                            # a retired model's forecast is asked again
    assert G.stored_reply("AAA", 3000) is None and G.stored_reply("NONE", 1000) is None


def test_a_report_names_the_model_that_judged_not_the_one_that_ran_the_arithmetic(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ROOT", tmp_path)
    run = lambda n, model, a=1, **k: {"ticker": "AAA", "seed": 1000, "status": "ok", "checked_attempt": n, "inputs": {"a": a}, "versions": {"model": model + " via x"}, **k}    # noqa: E731
    for day, r in (("20261201", run(2, "first")), ("20261202", run(0, "second")), ("20261203", run(1, "other", a=2))):
        d = tmp_path / "cache" / "m3q_x" / "runs" / f"AAA_{day}T000000Z_a_decided_1000"
        d.mkdir(parents=True)
        (d / "result.json").write_text(json.dumps(r), encoding="utf-8")
    kept, asked = run(0, "third"), run(1, "third")
    assert (G.origin(kept), G.origin(asked), G.origin(run(0, "x", judged_by="said", judged_attempt=1))) == (("first", 2), ("third", 1), ("said", 1))
    assert G.origin(run(0, "third", a=9)) == (None, None)
    assert G.judged_by({"1000": kept, "3000": kept}, {}) == "first" and G.judged_by({"1000": kept, "3000": asked}, {}) == "first and third"
    assert G.judged_by({"1000": run(0, "third", a=9)}, {"model": "earlier"}) == "earlier"
    assert G.judged_by({"loss_record": {"status": "no_call"}}, {"model": "earlier"}) == G.GEM_MODEL


# ---- a financial company's share count ----

def _fin(sh=None, q=None, events=None, price=20.0, pe=10.0, basic=11.0, diluted=12.0):
    f = {"shares_period_end": C.series([pe * M] * 5), "basic_shares": C.series([basic * M] * 5), "diluted_shares": C.series([diluted * M] * 5)}
    ev = {"shares_outstanding": sh and {"value": sh * M}, "dilution": q and {"basic": q[0] * M, "diluted": q[1] * M, "net_income": 1.0},
          "events": {k: {"value": v * M} for k, v in (events or {}).items()}}
    return DF.current_shares(f, {"shares": diluted * M, "fy0": C.ENDS[-1]}, ev, price)


def test_a_financial_value_is_per_share_of_today_and_what_the_buybacks_cost_leaves_it():
    r = _fin()                                                                                                        # year end 10 + dilution 1
    assert (r["shares"], r["cost"], r["from"]) == (11 * M, 0.0, "at_year_end")
    r = _fin(sh=9, q=(9.5, 10.5), events={"buybacks_paid": 30, "shares_issued_proceeds": 2})                         # 9 outstanding + 1 dilution
    assert (r["shares"], r["cost"], r["from"]) == (10 * M, 28 * M, "at_the_interim")
    assert _fin(sh=9, q=(9.5, 10.5))["cost"] == pytest.approx(1 * M * 20.0)                                          # no buyback filed: a million shares at the price
    assert _fin(sh=9, q=(9.5, 10.5), price=None)["from"] == "at_year_end"                                            # nor a price: the count is not used
    assert _fin(sh=4, q=(9.5, 10.5), events={"buybacks_paid": 30})["cost"] == 0.0                                    # one class of several: neither the count nor the cost
    assert _fin(sh=12, q=(11.9, 12.9), events={"shares_issued_proceeds": 40})["cost"] == -40 * M                     # shares issued bring their proceeds in


# ---- v3.10 / fin.v6 (operator 2026-12-23): cash through the year ----

def test_a_years_cash_counts_from_the_middle_of_the_year_and_the_cash_held_does_not():
    b = _b(excess_cash=0.0)
    late, mid = D.desk_value(b, R, INP)[0], D.desk_value(dict(b, mid_year=True), R, INP)[0]
    assert mid == pytest.approx(late * 1.09 ** 0.5)
    held = 10 * M / b["shares"]
    assert D.desk_value(dict(b, mid_year=True, excess_cash=10 * M), R, INP)[0] == pytest.approx(mid + held)          # face, not half a year of return


# ---- the opening debt (v5.6) ----

@pytest.mark.net_cash
def test_the_forecast_starts_from_the_debt_at_the_end_of_the_year():
    b = _b()
    v, late = (D.value_inputs(dict(b, debt_end_to_average=x), R, INP)[1] for x in (1.0, 1.5))
    assert D.value_inputs(b, R, INP)[1]["debt"] == v["debt"] and late["debt"][0] == pytest.approx(1.5 * v["debt"][0]) and late["kd_from"] == v["kd_from"]
    assert late["x_all"] == pytest.approx(v["x_all"])                                              # the business and its other items are the same: only the lenders' part moves
    assert D.value_inputs(dict(b, debt_end_to_average=0.0), R, INP)[1]["debt"][0] == 0.0           # all of it repaid within the year
    assert D.value_inputs(dict(b, debt_end_to_average=1.5), R, INP)[0] < D.value_inputs(b, R, INP)[0] < D.value_inputs(dict(b, debt_end_to_average=0.5), R, INP)[0]
