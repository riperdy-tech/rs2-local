"""G2 (decided.v3.8, inputs v24): the non-operating items other than interest. The history's checks (spike, a series swinging around zero, a
trend), the read's non_operating_recurring (null, zero, historical_anchor, itemized) and its refusals and flags, the held amount applied through
adjust_base, the per-year history inputs.nonop_history builds, and the seeds' disagreement on it. Generic names only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import decided_value as D  # noqa: E402
from qwen_c.tests import test_value_checks as C  # noqa: E402
from qwen_c.value import desk, inputs  # noqa: E402

M = 1e6
E0 = "2025-12-31"
YEARS = ["2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31", E0]
SPIKE_LIKE = [208, 123, 205, 472, 486]          # two impairment years at the end
SWING_LIKE = [-30, 118, 1230, -1107, -198]      # gains and losses swinging around zero
TREND_LIKE = [12, 42, 76, 167, 185]             # a stream growing every year
STEADY_LIKE = [100, 104, 98, 101, 103]
SAME_SIGN_LIKE = [114, 1905, 686, 208, 520]     # a cost filed every year, volatile in size
PRICE = 50.0
STILL = lambda b: {"run": b["nonop"]["k_other0"], "ttm": b["nonop"]["k_other0"], "days": 273, "end": "2026-09-30"}      # noqa: E731  the current year still shows the base year's amount


def _neutral(b, bar, r):
    return 100.0 - b["k0"] / M, "linear test value"   # each $1 million held lowers the value by $1 a share


def _b(series, lines=None, k0_interest=5 * M, k0_nci=0.0, monkeypatch=None, neutral=_neutral):
    hist = dict(zip(YEARS[-len(series):], [x * M for x in series]))
    k0 = series[-1] * M
    b = {"fy0": E0, "k0": k0 + k0_interest, "k0_interest": k0_interest, "k0_nci": k0_nci,
         "nonop": {"history": hist, "k_other0": k0, "lines": lines or {}, "years_left_out": []}}
    monkeypatch.setattr(D.checks, "_neutral_op", neutral)
    b["nonop_profile"] = D.nonop_profile(b, {}, 0.09, PRICE, STILL(b))
    return b


def _vf(b):
    k0 = b["nonop_profile"]["k_other0"]
    return lambda k: 100.0 - (k0 if k is None else k) / M


def _nr(mode, **kw):
    return {"mode": mode, "anchor": kw.pop("anchor", None), "items": kw.pop("items", []), "base_year_explanation_quote": kw.pop("eq", None),
            "rationale": "test", **kw}


def _item(value, label="royalty income from a licence", sign="income", category="recurring_fee_or_royalty", quote=None):
    return {"label": label, "category": category, "sign": sign, "value": value, "scale": "millions",
            "quotes": [{"id": "F1", "quote": quote or f"royalties of ${value} million"}]}


TEXTS = {"F1": "The company earned royalties of $40 million and royalties of $150 million and royalties of $470 million and royalties of $5 million "
               "and royalties of $3000 million under licences. An impairment of $290 million was recorded. Interest expense of $5 million was paid. "
               "The supply contract was terminated in the year. The company signed an agreement to sell the unit. "
               "A trust fund gain (loss) of $150 million was recorded. Other expense in the year was mainly a one-time loss."}
EQ = {"id": "F1", "quote": "Other expense in the year was mainly a one-time loss."}
ENDED = {"id": "F1", "quote": "The supply contract was terminated in the year."}
SELL = {"id": "F1", "quote": "The company signed an agreement to sell the unit."}


def run(b, nr, attempt=1):
    return D.read_nonop(nr, b, TEXTS, _vf(b), PRICE, attempt)


# ---- the history's statistics ----

def test_sign_changes_trend_and_spike_rules():
    assert D._sign_changes([x * M for x in SWING_LIKE]) == 2 and D._sign_changes([1, 0, -1, 0, 1]) == 2
    assert D._trend(TREND_LIKE) and not D._trend(SPIKE_LIKE)
    assert not D._trend([10, 12, 14, 16, 80])                                       # the last step far above the earlier ones: not a trend
    assert D._spike_far(SPIKE_LIKE[:-1], SPIKE_LIKE[-1]) and D._spike_far([10, 12, 14, 16], 80)
    assert not D._spike_far(TREND_LIKE[:-1], TREND_LIKE[-1]) and not D._spike_far(STEADY_LIKE[:-1], STEADY_LIKE[-1])
    assert not D._spike_far([5], 500)                                               # one earlier year cannot be tested


def test_the_profile_flags_a_spike_a_swinging_series_and_a_short_history(monkeypatch):
    sp, sw, tr = (_b(s, monkeypatch=monkeypatch)["nonop_profile"] for s in (SPIKE_LIKE, SWING_LIKE, TREND_LIKE))
    assert sp["spike"] and not sp["flips"] and sp["flagged"]
    assert sw["flips"] and sw["flagged"]
    assert not tr["flagged"] and tr["trend"]
    short = _b([50, 400], monkeypatch=monkeypatch)["nonop_profile"]
    assert short["short"] and not short["flagged"]
    three = _b([10, -10, 10], monkeypatch=monkeypatch)["nonop_profile"]
    assert not three["flips"]                                                       # two changes of sign over three years are not enough


def test_an_immaterial_history_is_not_flagged_and_a_missing_value_leaves_the_history_to_decide(monkeypatch):
    tiny = _b([0.2, 0.1, 0.2, 0.4, 2.0], monkeypatch=monkeypatch)["nonop_profile"]     # a spike worth under 5% of value
    assert not tiny["spike"] and tiny["value_basis"] == "record_neutral"
    blind = _b(SPIKE_LIKE, monkeypatch=monkeypatch, neutral=lambda b, bar, r: (None, "unavailable"))["nonop_profile"]
    assert blind["spike"] and blind["value_basis"] == "unavailable"


# ---- the read's answer ----

def test_null_keeps_the_base_year_where_nothing_tripped_and_is_refused_where_it_did(monkeypatch):
    p, d, rec = run(_b(TREND_LIKE, monkeypatch=monkeypatch), None)
    assert p == [] and d == 0.0 and rec["mode"] == "base_year_default"
    p, _, _ = run(_b(SPIKE_LIKE, monkeypatch=monkeypatch), None)
    assert len(p) == 1 and "a one-year spike" in p[0]


def test_zero_needs_an_explanation_when_material_and_a_reason_when_filed_every_year(monkeypatch):
    sw = _b(SWING_LIKE, monkeypatch=monkeypatch)
    assert "give base_year_explanation_quote" in run(sw, _nr("zero"))[0][0]
    p, d, rec = run(sw, _nr("zero", eq=EQ))
    assert p == [] and d == pytest.approx(-198 * M) and rec["k_recur"] == 0.0 and rec["flags"][0].startswith("non_operating_material_zeroed")
    same = _b(SPIKE_LIKE, monkeypatch=monkeypatch)                                   # a flagged series filed with the same sign every year
    assert any("ended or was sold" in x for x in run(same, _nr("zero", eq=EQ))[0])
    assert run(same, _nr("zero", eq=ENDED))[0] == []
    assert run(same, _nr("zero", eq=SELL))[0] == []                                  # v3.8.1: "agreement to sell" says it ended


def test_anchors_refused_on_a_spike_or_a_swinging_series(monkeypatch):
    sp = _b(SPIKE_LIKE, monkeypatch=monkeypatch)
    assert "anchor base_year holds a one-year spike" in run(sp, _nr("historical_anchor", anchor="base_year"))[0][0]
    p, d, rec = run(sp, _nr("historical_anchor", anchor="median_5y"))
    assert p == [] and rec["k_recur"] == pytest.approx(208 * M) and d == pytest.approx((486 - 208) * M)
    sw = _b(SWING_LIKE, monkeypatch=monkeypatch)
    assert any("swings around zero" in x for x in run(sw, _nr("historical_anchor", anchor="median_5y"))[0])


def test_itemized_refuses_one_offs_tagged_transient_lines_and_the_interest_again(monkeypatch):
    sp = _b(SPIKE_LIKE, monkeypatch=monkeypatch, lines={"nonop_investments": {E0: -290 * M}})
    one_off = _item(290, label="impairment of an investment", sign="cost", category="other_recurring", quote="An impairment of $290 million")
    assert any("reads as a one-off" in x for x in run(sp, _nr("itemized", items=[one_off]))[0])
    tagged = _item(290, label="other cost", sign="cost", category="other_recurring", quote="An impairment of $290 million")
    assert any("as tagged, a one-off line" in x for x in run(sp, _nr("itemized", items=[dict(tagged, label="other cost")]))[0])
    again = _item(5, label="interest expense", sign="cost", category="other_recurring", quote="Interest expense of $5 million")
    assert any("interest or the minority share" in x for x in run(sp, _nr("itemized", items=[again]))[0])
    assert any("does not appear" in x for x in run(sp, _nr("itemized", items=[_item(41, quote="royalties of $40 million")]))[0])


def test_itemized_range_spike_and_swing_rules(monkeypatch):
    sp = _b(SPIKE_LIKE, monkeypatch=monkeypatch)
    p, d, rec = run(sp, _nr("itemized", items=[_item(150, sign="cost")]))
    assert p == [] and rec["k_recur"] == pytest.approx(150 * M) and d == pytest.approx((486 - 150) * M)
    near = _nr("itemized", items=[_item(470, sign="cost")])
    assert any("near a one-year spike" in x for x in run(sp, near)[0])                # first attempt: a repair
    p, _, rec = run(sp, near, attempt=2)
    assert p == [] and any(f.startswith("non_operating_above_history_trend") for f in rec["flags"])
    big = _nr("itemized", items=[_item(3000, sign="cost")])
    assert any("outside the filed years' range" in x for x in run(sp, big)[0])
    p, _, rec = run(sp, dict(big, base_year_explanation_quote=EQ), attempt=2)
    assert p == [] and any(f.startswith("non_operating_outside_history") for f in rec["flags"])
    sw = _b([-30, 118, 1230, -1107, 5], monkeypatch=monkeypatch)
    assert any("reproduces the swinging base year" in x for x in run(sw, _nr("itemized", items=[_item(5, sign="cost")]))[0])
    sw_tag = _b([-30, 118, 1230, -1107, 5], monkeypatch=monkeypatch, lines={"nonop_equity_method": {E0: -5 * M}})
    p, _, rec = run(sw_tag, _nr("itemized", items=[_item(5, label="share of an affiliate's results", sign="cost", category="equity_method")]))
    assert p == [] and rec["items"][0]["tag"] == "nonop_equity_method"


def test_the_shape_of_the_answer():
    assert D._nonop_shape(_nr("sideways"))[0].startswith("non_operating_recurring.mode must be one of")
    assert any("anchor must be one of" in x for x in D._nonop_shape(_nr("historical_anchor")))
    assert any("items must be a list" in x for x in D._nonop_shape(_nr("itemized")))
    assert any("category must be one of" in x for x in D._nonop_shape(_nr("itemized", items=[dict(_item(5), category="fees")])))
    assert D._nonop_shape(_nr("zero")) == [] and D._adjustment_shape({"cash_not_free": None})[0].startswith("non_operating_recurring is missing")
    assert "non_operating_recurring" in D.TASK and "base_year_one_offs" not in D.TASK


# ---- applying it, and the history ----

def _canned():
    return inputs.base({**C.facts(), "eps_diluted": C.series([1.0] * 5)}, market_cap=180 * M, bill_rate=0.04, decided=True,
                       bill_history={e: 0.03 for e in C.ENDS})


def test_a_negative_change_raises_k0_and_lowers_x0_and_no_earnings_base_is_refused():
    b = _canned()
    a, adj = D.adjust_base(b, None, -1 * M)
    assert a["k0"] == pytest.approx(b["k0"] + 1 * M) and a["x0"] == pytest.approx(b["x0"] - 1 * M * (1 - b["tau"]))
    assert adj["nonop_taken_out"] == -1 * M and "non_operating_held_from_read" in adj["stamps"]
    with pytest.raises(desk.DeskRefusal):
        D.adjust_base(b, None, -b["x0"] / (1 - b["tau"]) - 1 * M)


def test_the_history_matches_the_base_year_and_prices_each_year_at_its_own_rate():
    b = _canned()
    h = b["nonop"]
    assert h["k_other0"] == pytest.approx(b["k0"] - b["k0_interest"] - b["k0_nci"] - ((b.get("preferred") or {}).get("charge_pretax") or 0.0))
    assert list(h["history"])[-1] == C.ENDS[-1] and h["history"][C.ENDS[-1]] == h["k_other0"]
    assert len(h["history"]) >= 3 and h["years_left_out"] == []
    gone = inputs.base({**C.facts(), "eps_diluted": C.series([1.0] * 5)}, market_cap=180 * M, bill_rate=0.04, decided=True, bill_history={})
    assert len(gone["nonop"]["history"]) == 1 and any(s.startswith("nonop_history_years_left_out:") for s in gone["stamps"])
    assert "nonop" not in inputs.base({**C.facts(), "eps_diluted": C.series([1.0] * 5)}, market_cap=180 * M, bill_rate=0.04) or \
        inputs.base({**C.facts(), "eps_diluted": C.series([1.0] * 5)}, market_cap=180 * M, bill_rate=0.04).get("nonop") is None


def test_the_record_shows_the_history_and_says_when_an_answer_is_required(monkeypatch):
    b = _b(SPIKE_LIKE, monkeypatch=monkeypatch, lines={"nonop_equity_method": {E0: 3 * M}})
    b["preferred"] = None
    txt = "\n".join(D.nonop_lines(b))
    assert "equity-method income as tagged (positive = income)" in txt and "non_operating_recurring is required" in txt
    assert "interest on debt $5.0 million" in txt
    quiet = _b(TREND_LIKE, monkeypatch=monkeypatch)
    assert "none tripped; code holds the base year's amount (answer null)" in "\n".join(D.nonop_lines(quiet))


def test_the_seeds_disagreeing_on_the_held_amount_is_annotated():
    def res(seed, k, slope=-1e-6):
        return {"seed": seed, "decided": {"adjustments": {"non_operating": {"mode": "itemized", "k_recur": k, "value_slope": slope,
                                                                            "profile": {"price": PRICE}}}}}
    a, c = res(1000, 100 * M), res(3000, 110 * M)
    assert D.nonop_gap(a, c, 100.0) == pytest.approx(0.10)
    assert D.nonop_gap_annotations(a, c, 100.0)[0].startswith("non_operating_seed_disagreement: 10.0%")
    assert D.nonop_gap_annotations(a, res(3000, 102 * M), 100.0) == []
    assert D.nonop_gap({"seed": 1, "decided": {"adjustments": {}}}, c, 100.0) is None


# ---- v3.8.1 (the reader trial 2026-12-20) ----

def test_an_unflagged_history_holds_the_base_year_whatever_the_answer(monkeypatch):
    for series in (TREND_LIKE, STEADY_LIKE, SAME_SIGN_LIKE):
        b = _b(series, monkeypatch=monkeypatch)
        assert not b["nonop_profile"]["flagged"]
        for nr in (_nr("zero"), _nr("historical_anchor", anchor="median_5y"), _nr("itemized", items=[_item(40, sign="cost")])):
            p, d, rec = run(b, nr)
            assert p == [] and d == 0.0 and rec["mode"] == "base_year_default" and rec["k_recur"] == series[-1] * M
            assert rec["unused_answer"] == nr["mode"]
        assert run(b, None)[2]["unused_answer"] is None


def test_a_flagged_answer_refused_twice_falls_back_to_codes_figure(monkeypatch):
    sp = _b(SPIKE_LIKE, monkeypatch=monkeypatch)
    assert run(sp, None)[0]                                                             # first attempt: the repair turn
    p, d, rec = run(sp, None, attempt=2)                                                # second: the earlier years' median, flagged
    assert p == [] and rec["mode"] == "fallback" and rec["k_recur"] == pytest.approx(206.5 * M) and d == pytest.approx((486 - 206.5) * M)
    assert rec["flags"][-1].startswith("non_operating_fallback_after_refusal") and rec["refused"]
    p, d, rec = run(sp, _nr("zero", eq=EQ), attempt=2)                                  # a same-sign zero with no ended reason
    assert p == [] and rec["mode"] == "fallback" and rec["k_recur"] == pytest.approx(206.5 * M)
    sw = _b(SWING_LIKE, monkeypatch=monkeypatch)
    p, d, rec = run(sw, _nr("historical_anchor", anchor="median_5y"), attempt=2)        # a swinging series: 0
    assert p == [] and rec["mode"] == "fallback" and rec["k_recur"] == 0.0 and d == pytest.approx(-198 * M)


def test_a_line_named_for_a_gain_or_a_loss_is_a_one_off(monkeypatch):
    sp = _b(SPIKE_LIKE, monkeypatch=monkeypatch)
    swing = _item(150, label="trust fund gain (loss), net", category="other_recurring", quote="A trust fund gain (loss) of $150 million")
    assert any("reads as a one-off ('gain (loss)')" in x for x in run(sp, _nr("itemized", items=[swing]))[0])


def test_a_history_too_short_to_test_keeps_the_reads_checked_answer(monkeypatch):
    short = _b([40, 470], monkeypatch=monkeypatch)
    assert short["nonop_profile"]["short"] and not short["nonop_profile"]["flagged"]
    assert run(short, None)[2]["mode"] == "base_year_default"                           # null keeps the base year
    p, d, rec = run(short, _nr("itemized", items=[_item(40, sign="cost", quote="royalties of $40 million")]))
    assert p == [] and rec["mode"] == "itemized" and d == pytest.approx(430 * M) and "short_non_operating_history" in rec["flags"]
    assert run(short, _nr("zero"))[0]                                                   # a material zero still needs its quote
    p, d, rec = run(short, _nr("zero"), attempt=2)                                      # refused twice: the base year, flagged
    assert p == [] and rec["mode"] == "fallback" and rec["k_recur"] == 470 * M and d == 0.0
    assert "fewer than three years are filed" in "\n".join(D.nonop_lines(short))


# ---- v3.8.2 (operator 2026-12-20): split reads valued at code's own amount ----

def test_codes_own_figure_follows_the_check_that_tripped():
    assert D.nonop_code_figure({"flips": True, "spike": True, "median_prior": 5.0, "k_other0": 9.0})[0] == 0.0
    assert D.nonop_code_figure({"flips": False, "spike": True, "median_prior": 5.0, "k_other0": 9.0})[0] == 5.0
    assert D.nonop_code_figure({"flips": False, "spike": False, "median_prior": 5.0, "k_other0": 9.0})[0] == 9.0


def _run(seed, k, base, code_base=40.0, alt=True):
    vals = {"bear": base - 10, "base": base, "bull": base + 10}
    cvals = {"bear": code_base - 10, "base": code_base, "bull": code_base + 10}
    dist = lambda v: {"grid": [v] * 101, "zero": 0.0}  # noqa: E731
    band = lambda v, x: {"ke_low": 0.08, "ke_high": 0.12, "half_width": 0.02, "values_low": v, "values_high": v, "distribution_low": dist(x), "distribution_high": dist(x)}  # noqa: E731
    nr = {"mode": "itemized", "k_recur": k, "value_slope": -1e-6, "profile": {"price": PRICE},
          "at_code_figure": {"k_recur": 0.0, "rule": "zero: the series swings around zero", "values": cvals,
                             "distribution": dist(code_base), "rate_band": band(cvals, code_base), "values_alt": cvals, "distribution_alt": dist(code_base)} if alt else None}
    return {"status": "ok", "seed": seed, "values": vals, "tax_range": {"values": vals, "values_alt": vals, "distribution_alt": dist(base), "status_alt": "ok"},
            "decided": {"situation": {"cyclical": "no"}, "flags": [], "adjustments": {"non_operating": nr, "capital_events": None},
                        "value_at_old_defaults": 1.0, "old_defaults_inputs": {}, "rate": {},
                        "distribution": dist(base), "rate_band": band(vals, base)},
            "base": {"shares": 10.0}}


def test_runs_split_on_the_held_amount_are_valued_at_codes_figure():
    res = {1000: _run(1000, 100 * M, 60.0), 3000: _run(3000, 110 * M, 50.0)}        # 10 a share apart through the held amount, over a mean value of 55
    out = D.nonop_tiebreak(res)
    assert res[1000]["values"]["base"] == 60.0                                          # the input is not changed
    for s in (1000, 3000):
        x, nr = out[s], out[s]["decided"]["adjustments"]["non_operating"]
        assert x["values"]["base"] == 40.0 and x["tax_range"]["values_alt"]["base"] == 40.0 and x["decided"]["rate_band"]["values_low"]["base"] == 40.0
        assert nr["mode"] == "tiebreak_code_figure" and nr["k_recur"] == 0.0 and nr["read_k_recur"] == res[s]["decided"]["adjustments"]["non_operating"]["k_recur"]
        assert x["decided"]["flags"][-1].startswith("non_operating_tiebreak_code_figure: the runs' non-operating amounts moved the value 18.2% apart")
    valued, v = D.combine_runs(out)
    assert valued and v["values"]["base"] == 40.0
    assert [d["grid"][0] for d in v["decided"]["distributions"] + v["decided"]["rate_band"]["distributions_low"]] == [40.0] * 4 and D.tax_range_alt(out)[3][0]["grid"][0] == 40.0      # the chance follows the values
    assert "distribution" not in json.dumps(v["decided"]["runs"])
    assert [a for a in v["annotations"] if a.startswith("non_operating_seed_disagreement: resolved to code's figure 0")]


def test_runs_close_on_the_held_amount_or_without_codes_figure_are_unchanged():
    close = {1000: _run(1000, 100 * M, 60.0), 3000: _run(3000, 102 * M, 50.0)}         # 2%: under the level
    assert D.nonop_tiebreak(close) is close
    no_alt = {1000: _run(1000, 100 * M, 60.0), 3000: _run(3000, 110 * M, 50.0, alt=False)}
    assert D.nonop_tiebreak(no_alt) is no_alt
    one = {1000: _run(1000, 100 * M, 60.0), 3000: {"status": "no_call"}}
    assert D.nonop_tiebreak(one) is one


# ---- v3.8.3 (operator 2026-12-20): the operating-income check ----

def _facts(oi, gp, sga, rev, years=YEARS):
    s = lambda xs: {"values": [{"end": e, "value": x * M} for e, x in zip(years[-len(xs):], xs) if x is not None]}     # noqa: E731
    return {"operating_income": s(oi), "op_gross_profit": s(gp), "op_sga": s(sga), "revenue": s(rev)}


LEAK_OI = [300, 290, 350, 330, 419]            # filed operating income above gross profit less SG&A every year
LEAK_GP, LEAK_SGA, LEAK_REV = [380, 380, 380, 380, 462], [170, 170, 170, 170, 171], [1400] * 5


def test_the_check_tests_a_filed_operating_income_against_gross_profit_less_sga():
    oc = inputs.op_check(_facts(LEAK_OI, LEAK_GP, LEAK_SGA, LEAK_REV), E0)
    assert oc[E0]["excess"] == pytest.approx((419 - (462 - 171)) * M) and all(y["material"] for y in oc.values())
    no_sga = _facts(LEAK_OI, LEAK_GP, [None] * 5, LEAK_REV)
    assert inputs.op_check(no_sga, E0) == {}                                                       # the base year cannot be tested
    parts = dict(no_sga, op_ga={"values": [{"end": E0, "value": 100 * M}]}, op_selling={"values": [{"end": E0, "value": 71 * M}]})
    assert inputs.op_check(parts, E0)[E0]["sga"] == 171 * M                                           # G&A plus selling expense
    from_cost = {"operating_income": _facts(LEAK_OI, LEAK_GP, LEAK_SGA, LEAK_REV)["operating_income"], "revenue": _facts([], [], [], LEAK_REV)["revenue"],
                 "op_cost_of_revenue": {"values": [{"end": E0, "value": 938 * M}]}, "op_sga": {"values": [{"end": E0, "value": 171 * M}]}}
    assert inputs.op_check(from_cost, E0)[E0]["gp"] == 462 * M                                        # revenue less cost of revenue
    small = inputs.op_check(_facts([292] * 5, [462] * 5, [171] * 5, [1400] * 5), E0)                 # 1 above: under 1% of revenue
    assert not small[E0]["material"]


def _op_b(series, oi, gp, sga, rev, monkeypatch):
    b = _b(series, monkeypatch=monkeypatch)
    b["nonop"]["op_check"] = inputs.op_check(_facts(oi, gp, sga, rev), E0)
    b["nonop_profile"] = D.nonop_profile(b, {}, 0.09, PRICE, STILL(b))
    return b


def test_the_profile_tells_a_leak_a_base_year_gain_and_the_guarded_cases_apart(monkeypatch):
    leak = _op_b(SPIKE_LIKE, LEAK_OI, LEAK_GP, LEAK_SGA, LEAK_REV, monkeypatch)["nonop_profile"]["op"]
    assert leak["tripped"] and leak["leak"] and not leak["base_only"]
    one = _op_b(STEADY_LIKE, [210, 210, 210, 210, 553], [380] * 5, [170] * 5, [1500] * 5, monkeypatch)["nonop_profile"]["op"]
    assert one["tripped"] and one["base_only"] and not one["leak"]
    gain_k = _op_b([-25, -5, -4, 1, -186], [263, 220, 210, 296, 390], [380] * 5, [170] * 5, [1500] * 5, monkeypatch)["nonop_profile"]["op"]
    assert gain_k["tripped"] and not gain_k["leak"] and not gain_k["k_cost"]                        # items a net gain: no leak
    tag = _op_b(SPIKE_LIKE, [65] * 5, [352] * 5, [926] * 5, [1100] * 5, monkeypatch)["nonop_profile"]["op"]
    assert not tag["tripped"] and not tag["gp_above_sga"]                                          # gross profit under SG&A: another meaning
    assert D.op_lines(tag) == [] and D.op_lines(None) == []


def test_the_record_states_the_check_only_where_it_trips(monkeypatch):
    leak = _op_b(SPIKE_LIKE, LEAK_OI, LEAK_GP, LEAK_SGA, LEAK_REV, monkeypatch)
    txt = "\n".join(D.nonop_lines(leak))
    assert "the operating-income tag likely leaves out recurring operating costs" in txt and "mode zero is refused here" in txt
    one = _op_b(STEADY_LIKE, [210, 210, 210, 210, 553], [380] * 5, [170] * 5, [1500] * 5, monkeypatch)
    assert "likely one-off gain inside operating income: do not anchor the forecast operating margins to this spike" in "\n".join(D.nonop_lines(one))
    quiet = _op_b(STEADY_LIKE, [200] * 5, [380] * 5, [170] * 5, [1500] * 5, monkeypatch)
    assert "Operating income check" not in "\n".join(D.nonop_lines(quiet))
    assert "Operating income check" not in "\n".join(D.nonop_lines(_b(SPIKE_LIKE, monkeypatch=monkeypatch)))     # no check run: as before


def test_zero_is_refused_on_a_leak_and_codes_figure_is_never_zero_there(monkeypatch):
    leak = _op_b(SPIKE_LIKE, LEAK_OI, LEAK_GP, LEAK_SGA, LEAK_REV, monkeypatch)
    p, _, _ = run(leak, _nr("zero", eq=SELL))                                                       # even with a quote that something was sold
    assert any("zero is refused: the filed operating income exceeds gross profit less SG&A" in x for x in p)
    p, d, rec = run(leak, _nr("zero", eq=SELL), attempt=2)                                          # refused at the last attempt: the median
    assert p == [] and rec["mode"] == "fallback" and rec["k_recur"] == pytest.approx(206.5 * M)
    assert any(f.startswith("operating_income_above_gross_less_sga:") and "likely recurring costs below operating income" in f for f in rec["flags"])
    pf = dict(leak["nonop_profile"], flips=True, spike=False)
    assert D.nonop_code_figure(pf)[0] == pytest.approx(206.5 * M)                                    # a swinging leak: the median, not 0
    one = _op_b(STEADY_LIKE, [210, 210, 210, 210, 553], [380] * 5, [170] * 5, [1500] * 5, monkeypatch)
    p, _, rec = run(one, None)                                                                       # base-year gain, items unflagged: held, stamped
    assert p == [] and rec["mode"] == "base_year_default" and any("base year only" in f for f in rec["flags"])


def test_a_short_history_counts_as_a_leak_where_the_base_year_cost_offsets_a_persistent_excess(monkeypatch):
    oi, gp, sga, rev = [257, 334, 417, 492, 649], [355, 368, 527, 668, 573], [180, 185, 202, 236, 214], [1516, 1977, 2983, 3079, 2157]
    short = _op_b([282], oi, gp, sga, rev, monkeypatch)["nonop_profile"]["op"]
    assert short["tripped"] and short["k_offsets"] and short["leak"] and not short["k_cost"]          # one year of history: the offset stands in
    small = _op_b([60], oi, gp, sga, rev, monkeypatch)["nonop_profile"]["op"]
    assert not small["leak"]                                                                          # a cost well under the excess: no offset
    gain = _op_b([-282], oi, gp, sga, rev, monkeypatch)["nonop_profile"]["op"]
    assert not gain["leak"]                                                                           # a net gain offsets nothing
    assert D.short_leak(1, 282 * M, 291 * M) and not D.short_leak(3, 282 * M, 291 * M)                # a testable history keeps the k_cost rule


# ---- the current year (v5.9, 2026-12-31): the base year's amount is held only while it still comes in ----

ONE_OFF_LIKE = [-100, -75, -28, -42, -89]       # an income every year, the last one a gain on a stake that is sold: no spike


def _now(series, run_, ttm, days=273, monkeypatch=None):
    b = _b(series, monkeypatch=monkeypatch)
    b["nonop_profile"] = D.nonop_profile(b, {}, 0.09, PRICE, {"run": run_ * M, "ttm": None if ttm is None else ttm * M, "days": days, "end": "2026-09-30"})
    return b


def test_an_amount_the_current_year_no_longer_shows_is_asked_about(monkeypatch):
    before = _b(ONE_OFF_LIKE, monkeypatch=monkeypatch)["nonop_profile"]
    assert not before["spike"] and not before["flips"] and not before["stopped"]
    pf = _now(ONE_OFF_LIKE, -17, -13, monkeypatch=monkeypatch)["nonop_profile"]
    assert pf["stopped"] and pf["flagged"] and pf["left"] == -17 * M
    assert not _now(ONE_OFF_LIKE, -88, -90, monkeypatch=monkeypatch)["nonop_profile"]["flagged"]
    assert not _now(ONE_OFF_LIKE, -400, -300, monkeypatch=monkeypatch)["nonop_profile"]["flagged"]            # a one-off of the CURRENT year says nothing against the base year
    other = _now(STEADY_LIKE, -60, -20, monkeypatch=monkeypatch)["nonop_profile"]
    assert other["stopped"] and other["left"] == 0.0                                                          # a cost that turned into a gain: nothing of it is left, and the gain is not held


def test_one_quarter_alone_does_not_say_an_item_has_stopped(monkeypatch):
    assert not _now(ONE_OFF_LIKE, 0, -88, days=91, monkeypatch=monkeypatch)["nonop_profile"]["stopped"]
    assert _now(ONE_OFF_LIKE, 0, -60, days=91, monkeypatch=monkeypatch)["nonop_profile"]["stopped"]
    late = _now(ONE_OFF_LIKE, 0, -88, monkeypatch=monkeypatch)["nonop_profile"]                               # three quarters without it, the gain in the base year's last one
    assert late["stopped"] and late["left"] == -88 * M                                                        # asked; without a good answer code holds what the twelve months still show


def test_without_a_neutral_value_the_rough_size_must_be_twice_as_large(monkeypatch):
    b = dict(_b(ONE_OFF_LIKE, monkeypatch=monkeypatch, neutral=lambda b, bar, r: (None, "unavailable")), tau=0.0, shares=89 * M / 0.09 / PRICE)      # the whole amount for ever is worth the price
    gone = lambda share: D.nonop_profile(b, {}, 0.09, PRICE, {"run": -89 * M * (1 - share), "ttm": None, "days": 273, "end": "2026-09-30"})      # noqa: E731
    assert gone(0.5)["value_basis"] == "unavailable" and not gone(0.08)["stopped"] and gone(0.12)["stopped"]


def test_the_answer_on_a_stopped_amount(monkeypatch):
    b = _now(ONE_OFF_LIKE, -17, -13, monkeypatch=monkeypatch)
    assert "an amount the current year no longer shows" in run(b, None)[0][0]
    for anchor in ("base_year", "median_5y"):
        assert any("far more than the current year shows" in x for x in run(b, _nr("historical_anchor", anchor=anchor))[0])
    small = _nr("itemized", items=[_item(5)])
    p, d, rec = run(b, small)
    assert p == [] and rec["k_recur"] == -5 * M and d == -84 * M
    big = _nr("itemized", items=[_item(40)])
    assert any("far more than the current year shows" in x for x in run(b, big)[0])
    assert any(x.startswith("non_operating_above_the_current_year") for x in run(b, big, attempt=2)[2]["flags"])
    p, d, rec = run(b, None, attempt=2)
    assert p == [] and rec["mode"] == "fallback" and rec["k_recur"] == -17 * M and "still shows" in rec["flags"][0]


def test_a_heavy_amount_without_a_figure_of_the_current_year_is_asked_and_may_be_kept(monkeypatch):
    def blind(series):
        b = _b(series, monkeypatch=monkeypatch)
        return dict(b, nonop_profile=D.nonop_profile(b, {}, 0.09, PRICE))
    b = blind(STEADY_LIKE)
    assert b["nonop_profile"]["asked"] and b["nonop_profile"]["flagged"]
    assert run(b, _nr("historical_anchor", anchor="base_year"))[:2] == ([], 0.0)
    assert run(b, None)[0] and run(b, None, attempt=2)[2]["k_recur"] == 103 * M                               # no answer: the base year, as before
    assert not blind([1, 1.1, 1, 1.2, 1.1])["nonop_profile"]["asked"] and not blind([90, 100])["nonop_profile"]["asked"]      # light; too short to test, as before


def test_the_current_years_amount_is_on_the_base_years_definition():
    f = {"interest_expense": {"values": [{"end": E0, "value": 20 * M, "tag": "InterestExpense"}]}}
    b = {"fy0": E0, "k0_interest": 20 * M, "cash_interest_pretax": 3 * M, "nonop": {"k_other0": -40 * M}}
    side = {"days": 365, "end": "2026-09-30", "oi": (100 * M, 90 * M), "pretax": (95 * M, 105 * M), "interest": (12 * M, 10 * M), "interest_tag": "InterestExpense"}
    assert D.side_this_year(b, f, {"side": side}) == {"run": -4 * M, "ttm": -22 * M, "days": 365, "end": "2026-09-30"}      # 100-95-12+3; -40 + (-7) - (90-105-10)
    other = D.side_this_year(b, f, {"side": dict(side, interest_tag="InterestPaidNet")})
    assert other["run"] == -12 * M                                                                            # another line than the base year's: the base year's interest by days
    assert D.side_this_year(b, f, {"side": None}) is None and D.side_this_year(b, f, None) is None
    assert D.side_this_year(dict(b, nonop={"k_other0": -40 * M, "cash_apart": 3 * M}), f, {"side": side})["run"] == -7 * M
