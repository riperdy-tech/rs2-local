"""WO_NC7: the cloud read decides the valuation inputs, code pins the facts, checks the reply and values it (decided_value.py, the report row in
qwen_ondemand.report, the switch in gemini_ondemand.analyze). Synthetic data only; the model call is stubbed (runner.call) and every run
folder is a temp dir."""
import copy
import hashlib
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decided_value as D  # noqa: E402
import gemini_ondemand as G  # noqa: E402
import qwen_ondemand as Q  # noqa: E402
import qwen_site  # noqa: E402
from qwen_c import runner  # noqa: E402
from qwen_c.tests import test_value_checks as C  # noqa: E402
from qwen_c.tests import test_value_tax_statutory as TS  # noqa: E402
from qwen_c.value import checks, desk, forecast, inputs, menu  # noqa: E402

F1_TEXT = "Revenue grew steadily over the last five years and margins were stable. The company expects demand to stay firm."
QUOTE = "Revenue grew steadily over the last five years"
F2_TEXT = ("Cash held for customers was 2,500 thousand at year end. Restricted cash was $9.0 million. A loss on the sale of an investment of $1.2 million "
           "was recorded outside operating income. A gain on a legal settlement of 0.4 million was recorded outside operating income. "
           "A gain on the sale of a building of $50.0 million was recorded outside operating income.")
Q_CASH, Q_RESTRICTED = ("Cash held for customers was 2,500 thousand", "Restricted cash was $9.0 million")
PK = {"contract": runner.PACKET_CONTRACT, "ticker": "TEST", "cik": "1", "decision_time_utc": "2026-11-18T00:00:00Z",
      "screener": {"commit": "abc"},
      "evidence": [{"fact_id": "F1", "kind": "annual_section", "title": "t", "form": "10-K", "period": "2025", "effective_at": "2026-01-01T00:00:00Z",
                    "source": None, "text": F1_TEXT},
                   {"fact_id": "F2", "kind": "annual_section", "title": "t2", "form": "10-K", "period": "2025", "effective_at": "2026-01-01T00:00:00Z",
                    "source": None, "text": F2_TEXT},
                   {"fact_id": "S0", "kind": "screener_row", "title": "row", "form": None, "period": None, "effective_at": None, "source": None,
                    "text": "sector: Industrials\nprice: 12.5\nmarketCap: 1000000\nprice as-of: 2026-11-17\nrank: 3"}]}
UNSUPPORTED = "An unsupported claim that must not reach the prompt."
AN = {"tasks": {"business_model": {"claims": [{"claim": "A supported claim about the business.", "support": "supported", "mechanism": "It sells things."},
                                              {"claim": UNSUPPORTED, "support": "unsupported"}]}}}
ENDS_ALL = [f"{y}-12-31" for y in range(2014, 2026)]


def f_all():
    """Twelve filed fiscal years of revenue and operating income (the prompt's record shows all of them, the base only five)."""
    rev = [60, 66, 62, 70, 75, 72, 80, 85, 83, 90, 94, 100]
    oi = [0.10 * x for x in rev[:-5]] + [0.15 * x for x in rev[-5:]]
    mk = lambda vals: {"values": [{"end": e, "value": v * 1e6} for e, v in zip(ENDS_ALL, vals)]}  # noqa: E731
    return {"revenue": mk(rev), "operating_income": mk(oi)}


def reply(**over):
    o = {"situation": {"cyclical": "no", "margin_position": "The margin is steady.", "base_year_representative": "yes", "why": "A stable year.",
                       "tax_rate_representative": {"answer": "yes", "why": "The rate is the one filed."}, "debt_level_representative": {"answer": "yes", "why": "Debt is steady."}},
         "inputs": {"rev_growth": [0.05, 0.05, 0.04, 0.04, 0.03], "op_margin": [0.14, 0.14, 0.14, 0.14, 0.14], "long_run_op_margin": 0.13,
                    "terminal_growth": 0.03, "fade_years": 10, "return_on_new_investment_long_run": 0.15, "capex_to_revenue": 0.06},
         "ranges": {"long_run_op_margin": [0.10, 0.16], "rev_growth_y3": [0.02, 0.07], "terminal_growth": [0.02, 0.035]},
         "cash_not_free": None, "non_operating_recurring": None,
         "reasons": {k: {"why": f"Because of {k}.", "quotes": [{"id": "F1", "quote": QUOTE}]} for k in D.INPUT_KEYS},
         "biggest_risks": [{"risk": "Demand softens.", "input_hit": "op_margin", "bear_value": 0.12}], "confidence": "medium"}
    for path, v in over.items():                       # "inputs.fade_years": 30
        node = o
        *head, last = path.split(".")
        for h in head:
            node = node[h]
        node[last] = v
    return o


def cash(value=2500, scale="thousands", quote=Q_CASH, what="cash held for customers"):
    return {"value": value, "scale": scale, "what": what, "quotes": [{"id": "F2", "quote": quote}]}


def stub(monkeypatch, replies):
    """runner.call returns the replies in order (a dict or str is a reply, a tuple is (kind, detail)); the message lists sent are collected."""
    sent, it = [], iter(replies)

    def call(body, url, timeout):
        sent.append(body["messages"])
        r = next(it)
        if isinstance(r, tuple):
            return r[0], None, r[1]
        return "reply", {"message": {"role": "assistant", "content": r if isinstance(r, str) else json.dumps(r)}, "done": True, "eval_count": 7}, None
    monkeypatch.setattr(runner, "call", call)
    return sent


def arrange(tmp_path, monkeypatch, replies=(), facts=None, pk=PK, nonop=None):
    f = facts or dict(C.facts(), eps_diluted=C.series([1.0] * 5))              # WO_UV2: with a filed EPS the share count is proven, so no stamp of an unproven count rides in the flags
    b = dict(inputs.base(f, market_cap=180e6, bill_rate=0.04), stub_days=0, g_anchor=0.03, bill_source="test")
    if nonop is not None:                                                        # G2: a filed non-operating history ending at the base year's k0 - k0_interest
        b["nonop"] = {"history": dict(zip(C.ENDS[-len(nonop):], nonop)), "k_other0": nonop[-1], "lines": {}, "years_left_out": []}
    bar = forecast.record_bar(b["record"]["op_margin"])
    packet = tmp_path / "packet.json"
    packet.write_text(json.dumps(pk), encoding="utf-8")
    prepared = []
    monkeypatch.setattr(D.vrun, "prepare", lambda *a, **k: prepared.append(k) or (f, b, bar, forecast.record_items(f), C.R, dict(C.PROV), C.ENDS))
    monkeypatch.setattr(D.facts, "build", lambda *a, **k: f_all())
    monkeypatch.setattr(D, "code_capital_events", lambda *a, **k: {"found": False, "absent": "test: no filed data"})      # WO_NC10a: hermetic; the tests of the events set their own
    return packet, b, bar, stub(monkeypatch, list(replies)), prepared


def run(tmp_path, packet, seed=1000, family="operating", **k):
    return D.value(packet, "1", "Industrials", 180e6, family=family, analysis=AN, seed=seed, out_root=tmp_path / "runs", online=False, **k)


# ---- the prompt ---------------------------------------------------------------------------------------------------------------------

def test_the_prompt_text_is_pinned():
    """Changing what the model is told is a versioned decision (non-negotiable 7): re-pin this hash and bump DECIDED_VERSION together."""
    assert hashlib.sha256((D.SYSTEM + "\n" + D.BASE_RATES + "\n" + D.TASK).encode()).hexdigest() == "427a19a099639abb91095dafda29318eab9a96ad1a2847b16d0d571f35c18874"
    assert "1 in 4 chance of being undershot" in D.TASK and "1 in 4 chance of being overshot" in D.TASK and "Do not quote the PRIOR READ" in D.TASK
    assert D.METHOD == "decided.v1" and D.DECIDED_VERSION.startswith("decided.v5")        # WO_NC10a: the label stays, the prompt version moves
    assert "cash_not_free" in D.TASK and "non_operating_recurring" in D.TASK and "tax_rate_representative" in D.TASK and "debt_level_representative" in D.TASK
    assert "organic growth only" in D.TASK and "neither bought nor sold businesses: ordinary companies 3.5%" in D.BASE_RATES and "counted up to their last report" in D.BASE_RATES      # v4.0
    assert "since_base_year" in D.TASK and "you neither leave an acquisition out of your inputs nor lower them for its cost" in D.TASK        # WO_NC10a


def test_the_message_carries_the_packet_masked_the_record_of_every_year_the_supported_read_and_the_base_rates(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply()])
    run(tmp_path, packet)
    sysm, user = sent[0]
    assert sysm == {"role": "system", "content": D.SYSTEM} and len(sent[0]) == 2
    u = user["content"]
    assert F1_TEXT in u and "sector: Industrials" in u and "price: 12.5" not in u and "marketCap" not in u and "price as-of" not in u      # prices masked
    assert all(f"{e} | " in u for e in ENDS_ALL)                                                           # every filed year, not the base's five
    assert "2015-12-31 | $66.0 million | 0.1000 | 0.1000" in u and "2014-12-31 | $60.0 million | n/a | 0.1000" in u
    assert f"{menu.neutral_ronic(b, C.R):.4f}" in u and "Non-operating items that the valuation holds in dollars for ever" in u and f"{b['k0'] / 1e6:,.1f} million, of which interest on debt $1.0 million" in u
    assert "A supported claim about the business. Mechanism: It sells things." in u and UNSUPPORTED not in u
    assert "PRIOR READ (another analyst's notes, unverified; not evidence, not to be quoted)" in u and "BASE RATES" in u and u.rstrip().endswith('"confidence": "low|medium|high"}')
    assert f"Return on new investment at which growth adds no value (code, after the company's leverage): {menu.neutral_ronic(b, C.R):.4f}" in u
    assert f"Cost of equity r {C.R:.4f}" in u


def test_a_record_with_no_operating_income_uses_pretax_plus_interest_and_says_so(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply()])
    monkeypatch.setattr(D.facts, "build", lambda *a, **k: {"revenue": f_all()["revenue"], "pretax_income": {"values": [{"end": "2025-12-31", "value": 5e6}]},
                                                             "interest_expense": {"values": [{"end": "2025-12-31", "value": 1e6}]}})
    run(tmp_path, packet)
    u = sent[0][1]["content"]
    assert "(pretax income + interest expense) / revenue, no operating income being filed" in u and "2025-12-31 | $100.0 million | 0.0638 | 0.0600" in u


# ---- the numeric route ----------------------------------------------------------------------------------------------------------------

def test_the_menus_own_numbers_through_the_numeric_route_give_the_menus_value():
    f = C.facts()
    b = dict(inputs.base(f, market_cap=180e6, bill_rate=0.04), stub_days=0, g_anchor=0.03, delta=0.0, k0=0.0, k0_interest=0.0, k0_nci=0.0)      # no debt and nothing held in dollars: the one case in which the two engines are the same arithmetic
    bar = forecast.record_bar(b["record"]["op_margin"])
    m = menu.menus(b, bar, C.R, "operating")
    nb = menu.neutral_base("operating", m)
    sc = menu.scenario(nb, menu.resolve(nb, {}, m), m)
    path, _ = forecast.build_path(sc, bar, b["R0"])
    menu_value = desk.value_operating(forecast.assemble(sc, b, bar, r=C.R))["value_per_share"]
    inp = {"rev_growth": [y["rev_growth"] for y in path], "op_margin": [y["op_margin"] for y in path], "long_run_op_margin": sc["long_run_op_margin"],
           "terminal_growth": sc["terminal_g"], "fade_years": sc["fade_years"], "return_on_new_investment_long_run": sc["terminal_ronic"],
           "capex_to_revenue": b["c_ratio"]}
    assert D.value_inputs(b, C.R, inp)[0] == pytest.approx(menu_value, rel=1e-12)
    assert D.old_defaults(b, bar, C.R)[0] == pytest.approx(checks._neutral_op(b, bar, C.R)[0], rel=1e-12)
    assert D.old_defaults(b, bar, C.R)[0] == pytest.approx(menu_value, rel=1e-9)             # the old defaults' value is this record-neutral reply's


# ---- one run ---------------------------------------------------------------------------------------------------------------------

def test_a_valid_reply_is_valued_at_base_bear_and_bull_and_nothing_the_read_gave_is_changed(tmp_path, monkeypatch):
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [reply()])
    res = run(tmp_path, packet)
    inp, rng = reply()["inputs"], reply()["ranges"]
    assert res["status"] == "ok" and len(sent) == 1 and res["versions"]["method"] == "decided.v1" and res["checks"]["prob"] == checks.PROB
    assert res["cost_of_equity"] == C.R and {k: v for k, v in res["base"].items() if k not in ("capital", "range_key")} == b and res["seed"] == 1000 and res["checked_attempt"] == 1 and res["authority"] == "diagnostic_only"
    assert prepared[0]["family"] == "operating" and prepared[0]["online"] is False
    v = res["values"]
    bear_in = dict(inp, rev_growth=[g + (0.02 - 0.04) for g in inp["rev_growth"]], long_run_op_margin=0.10, terminal_growth=0.02)      # the year-3 growth becomes the bound
    bull_in = dict(inp, rev_growth=[g + (0.07 - 0.04) for g in inp["rev_growth"]], long_run_op_margin=0.16, terminal_growth=0.035)
    assert v["base"] == D.value_inputs(b, C.R, inp)[0]
    dist = res["decided"]["distribution"]                                       # low and high: a quarter of the similar cases below and above, not the read's three ends at once
    assert v["bear"] == pytest.approx(dist["grid"][25], rel=1e-5) and v["bull"] == pytest.approx(dist["grid"][75], rel=1e-5) and len(dist["grid"]) == 101
    assert D.values(res["base"], C.R, inp, rng)[0] == v                         # nothing is drawn at random
    assert v["bear"] < v["base"] < v["bull"]
    d = res["decided"]
    assert d["inputs"] == inp and d["ranges"] == rng and res["inputs"] == reply() and d["scenarios"]["bear"]["rev_growth"] == pytest.approx(bear_in["rev_growth"])
    assert d["scenarios"]["bull"] == {"rev_growth": pytest.approx(bull_in["rev_growth"]), "long_run_op_margin": 0.16, "terminal_growth": 0.035}
    assert d["value_at_old_defaults"] == D.old_defaults(b, bar, C.R)[0] and d["old_defaults_inputs"]
    assert d["reasons"]["fade_years"] == {"why": "Because of fade_years.", "quotes": [{"id": "F1", "quote": QUOTE}], "quotes_given": 1}
    assert "quotes_verified: 7 of 7" in d["flags"] and d["prior_read_claims"] == {"kept": 1, "dropped_unsupported": 1} and "tax_range" not in res
    assert set(d["diagnostics"]) == {"equity_value", "tv_share", "seam_ratio", "da_rule", "wedge_rate_5", "depreciation_kept_rate"}
    (path,) = (tmp_path / "runs").glob("TEST_20261118T000000Z_*_decided_1000/result.json")
    assert json.loads(path.read_text(encoding="utf-8"))["values"] == v and (path.parent / "raw" / "attempt_1.json").exists()


def test_a_read_that_gives_no_width_still_gets_the_width_of_the_similar_cases(tmp_path, monkeypatch):
    packet, *_ = arrange(tmp_path, monkeypatch, [reply(**{"ranges.long_run_op_margin": [0.13, 0.13], "ranges.rev_growth_y3": [0.04, 0.04], "ranges.terminal_growth": [0.03, 0.03]})])
    v = run(tmp_path, packet)["values"]
    wide = run(tmp_path / "b", arrange(tmp_path, monkeypatch, [reply()])[0])["values"]
    assert wide["bear"] < v["bear"] < v["base"] < v["bull"] < wide["bull"]


def test_the_quote_of_the_record_and_of_an_item_are_checked_word_for_word(tmp_path, monkeypatch):
    rec = {k: {"why": "x", "quotes": [{"id": "REC", "quote": f"Cost of equity r {C.R:.4f}"}]} for k in D.INPUT_KEYS}
    packet, *_ = arrange(tmp_path, monkeypatch, [reply(reasons=rec)])
    assert run(tmp_path, packet)["status"] == "ok"


PROBLEMS = [
    ("rev_growth is four numbers", {"inputs.rev_growth": [0.05] * 4}, "inputs.rev_growth must be a list of 5 numbers"),
    ("margin 1.2", {"inputs.op_margin": [0.14, 1.2, 0.14, 0.14, 0.14]}, "op_margin 1.2 is outside (-1, 1)"),
    ("long-run margin range end at 1", {"ranges.long_run_op_margin": [0.10, 1.0]}, "long_run_op_margin 1.0 is outside (-1, 1)"),
    ("terminal growth not below r", {"inputs.terminal_growth": 0.09, "ranges.terminal_growth": [0.02, 0.095]}, "is not below the cost of equity"),
    ("terminal growth range end not below r", {"ranges.terminal_growth": [0.02, 0.09]}, "terminal_growth 0.09 is not below the cost of equity"),
    ("return equal to growth", {"inputs.return_on_new_investment_long_run": 0.03}, "is not above terminal_growth 0.03"),
    ("return not above the growth range's high", {"inputs.return_on_new_investment_long_run": 0.033}, "is not above terminal_growth 0.035"),
    ("return not positive", {"inputs.return_on_new_investment_long_run": 0.0}, "is not above 0"),
    ("low above the input", {"ranges.long_run_op_margin": [0.14, 0.16]}, "must contain the input 0.13"),
    ("input above the high", {"ranges.rev_growth_y3": [0.0, 0.03]}, "must contain the input 0.04"),
    ("unverified quote", {"reasons.op_margin.quotes": [{"id": "F1", "quote": "invented words"}]}, "reasons.op_margin has no quote found word for word"),
    ("quote of an item that does not exist", {"reasons.op_margin.quotes": [{"id": "F9", "quote": QUOTE}]}, "reasons.op_margin has no quote found"),
    ("quote of the prior read", {"reasons.op_margin.quotes": [{"id": "business_model", "quote": "A supported claim about the business."}]}, "reasons.op_margin has no quote"),
    ("no quote for a long-run growth", {"reasons.terminal_growth.quotes": []}, "reasons.terminal_growth has no quote"),
    ("a reason missing", {"reasons.capex_to_revenue": None}, "reasons.capex_to_revenue must be"),
    ("fade years 30", {"inputs.fade_years": 30}, "inputs.fade_years must be a whole number from 1 to 25"),
    ("fade years 7.5", {"inputs.fade_years": 7.5}, "whole number"),
    ("cyclical maybe", {"situation.cyclical": "maybe"}, "situation.cyclical must be one of yes, no, unclear"),
    ("confidence sure", {"confidence": "sure"}, "confidence must be one of low, medium, high"),
    ("growth below -1", {"inputs.rev_growth": [-1.2, 0.05, 0.04, 0.04, 0.03]}, "is not above -1"),
    ("a low bound that takes a year's growth below -1", {"ranges.rev_growth_y3": [-1.5, 0.07]}, "rev_growth of the low case, year 1"),
    ("a boolean for a number", {"inputs.capex_to_revenue": True}, "inputs.capex_to_revenue must be a number"),
    ("risks without a risk", {"biggest_risks": [{"input_hit": "op_margin"}]}, "biggest_risks must be"),
    ("not JSON", "not json at all", "not valid JSON"),
    ("a list", [1, 2], "the reply is not a JSON object"),
    # WO_NC9a
    ("tax flag not an object", {"situation.tax_rate_representative": "yes"}, "situation.tax_rate_representative must be"),
    ("debt flag with a bad answer", {"situation.debt_level_representative": {"answer": "maybe", "why": "x"}}, "situation.debt_level_representative must be"),
    ("cash without a quote that exists", {"cash_not_free": cash(quote="Cash was invented")}, "cash_not_free has no quote found word for word"),
    ("cash digits not in the quote", {"cash_not_free": cash(value=3000)}, "cash_not_free: the number 3000 does not appear in any quote"),
    ("cash above the cash counted as excess", {"cash_not_free": cash(value=9.0, scale="millions", quote=Q_RESTRICTED)}, "cash_not_free 9,000,000 is not above 0 and at most the cash and short-term investments counted as excess (7,000,000)"),
    ("cash scale unknown", {"cash_not_free": cash(scale="lakhs")}, "cash_not_free.scale must be one of"),
    ("cash value zero", {"cash_not_free": cash(value=0)}, "cash_not_free.value must be a number above 0"),
    ("cash with no what", {"cash_not_free": dict(cash(), what="")}, "cash_not_free.what is missing"),
    # G2 (v3.8): the form of non_operating_recurring (its rules on a filed history: test_nonop_g2.py)
    ("non-operating mode unknown", {"non_operating_recurring": {"mode": "sideways", "rationale": "x"}}, "non_operating_recurring.mode must be one of zero, itemized, historical_anchor"),
    ("non-operating anchor missing", {"non_operating_recurring": {"mode": "historical_anchor", "rationale": "x"}}, "non_operating_recurring.anchor must be one of"),
    ("non-operating items empty", {"non_operating_recurring": {"mode": "itemized", "items": [], "rationale": "x"}}, "non_operating_recurring.items must be a list"),
    ("non-operating without a rationale", {"non_operating_recurring": {"mode": "zero"}}, "non_operating_recurring.rationale is missing"),
    ("non-operating not an object", {"non_operating_recurring": [1]}, "non_operating_recurring must be null or an object"),
]


@pytest.mark.parametrize("label,over,expect", PROBLEMS, ids=[p[0] for p in PROBLEMS])
def test_a_failed_check_gets_one_repair_turn_naming_the_problem_and_a_valid_second_reply_is_valued(tmp_path, monkeypatch, label, over, expect):
    bad = over if isinstance(over, (str, list)) else reply(**over)
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [bad, reply()])
    res = run(tmp_path, packet)
    assert res["status"] == "ok" and res["checked_attempt"] == 2 and len(sent) == 2 and sent[1][:2] == sent[0]
    assert [m["role"] for m in sent[1]] == ["system", "user", "assistant", "user"]
    assert expect in sent[1][3]["content"] and sent[1][2]["content"] == (bad if isinstance(bad, str) else json.dumps(bad))
    assert res["attempts"][0]["outcome"] == "invalid" and expect in "; ".join(res["attempts"][0]["problems"]) and res["attempts"][1]["outcome"] == "ok"


def test_a_second_failure_is_decision_invalid_with_no_value(tmp_path, monkeypatch):
    bad = reply(**{"inputs.op_margin": [0.14, 1.2, 0.14, 0.14, 0.14]})
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [bad, reply(**{"reasons.op_margin.quotes": []})])
    res = run(tmp_path, packet)
    assert res["status"] == "no_call" and res["reason"] == "decision_invalid" and len(sent) == 2 and "values" not in res and "decided" not in res
    assert "reasons.op_margin has no quote" in res["detail"] and "outside (-1, 1)" not in res["detail"]       # the detail is the last attempt's
    assert qwen_site.NO_VALUE["decision_invalid"] and len(res["attempts"]) == 2


def test_a_desk_refusal_goes_back_to_the_model_like_any_other_problem(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(), reply()])
    real, n = D.value_inputs, {"n": 0}

    def flaky(bb, r, inp):
        n["n"] += 1
        if n["n"] == 1:
            raise desk.DeskRefusal("ronic_not_above_growth", "the long-run equity return does not exceed g_T")
        return real(bb, r, inp)
    monkeypatch.setattr(D, "value_inputs", flaky)
    res = run(tmp_path, packet)
    assert res["status"] == "ok" and len(sent) == 2 and "the desk could not value the base inputs: ronic_not_above_growth" in sent[1][3]["content"]


def test_an_engine_defect_is_recorded_not_raised_and_not_retried(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(), reply()])
    monkeypatch.setattr(D.tracked, "recompute", lambda *a, **k: (_ for _ in ()).throw(AssertionError("V1: broken")))
    res = run(tmp_path, packet)
    assert res["status"] == "engine_defect" and res["reason"] == "engine_defect" and "V1: broken" in res["detail"] and len(sent) == 1 and "values" not in res


def test_a_call_that_gets_no_reply_raises_and_writes_no_result(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [("infra_fatal", "down")])
    with pytest.raises(RuntimeError, match="infra_fatal: down"):
        run(tmp_path, packet)
    assert not list((tmp_path / "runs").glob("**/result.json"))
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(**{"inputs.fade_years": 30}), ("timeout", "slow")])
    with pytest.raises(RuntimeError, match="timeout: slow"):                       # the repair turn's call too
        run(tmp_path, packet)


# ---- refusals before any call: as the menu method ----------------------------------------------------------------------------------

def test_a_prepare_refusal_is_the_menu_methods_refusal_and_no_call_is_made(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply()])

    def refuse(*a, **k):
        raise desk.DeskRefusal("tax_unavailable", "no usable tax rate")
    monkeypatch.setattr(D.vrun, "prepare", refuse)
    res = run(tmp_path, packet)
    assert (res["status"], res["reason"]) == ("no_call", "tax_unavailable") and sent == [] and res["versions"]["method"] == "decided.v1"


def test_a_packet_with_news_and_a_family_that_is_not_routed_are_refused_without_a_call(tmp_path, monkeypatch):
    news = copy.deepcopy(PK)
    news["evidence"].append({"fact_id": "N1", "kind": "news", "title": "t", "form": None, "period": None, "effective_at": None, "source": None, "text": "x"})
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [reply()], pk=news)
    assert run(tmp_path, packet)["reason"] == "news_items_not_valued"
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [reply()])
    res = run(tmp_path, packet, family="financial")
    assert res["reason"] == "family_not_routed" and sent == [] and prepared == []
    assert D.FAMILIES == ("operating", "commodity")


def test_the_commodity_family_is_valued(tmp_path, monkeypatch):
    packet, *_ = arrange(tmp_path, monkeypatch, [reply()])
    assert run(tmp_path, packet, family="commodity")["status"] == "ok"


# ---- the flags -------------------------------------------------------------------------------------------------------------------------

def test_flags_are_stamps_not_clamps(tmp_path, monkeypatch):
    over = {"inputs.op_margin": [0.30, 0.14, 0.14, 0.14, 0.14], "inputs.long_run_op_margin": 0.02, "ranges.long_run_op_margin": [0.01, 0.16],
            "inputs.rev_growth": [0.50, 0.05, 0.04, 0.04, 0.03], "situation.base_year_representative": "no", "confidence": "low",
            "reasons.op_margin.quotes": [{"id": "F1", "quote": QUOTE}, {"id": "F1", "quote": "not in the item"}]}
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(**over, **{"inputs.return_on_new_investment_long_run": 0.99})])
    res = run(tmp_path, packet)
    fl = res["decided"]["flags"]
    assert res["status"] == "ok" and len(sent) == 1
    assert "margin_outside_filed_record: op_margin.y1 0.3000 (filed 0.1000 to 0.1500)" in fl and not any(x.startswith("margin_outside_filed_record: op_margin.y2") for x in fl)
    assert "margin_outside_filed_record: long_run_op_margin 0.0200 (filed 0.1000 to 0.1500)" in fl and any(x.startswith("growth_outside_filed_record: rev_growth.y1 0.5000") for x in fl)
    assert f"return_above_base_year: long-run 0.9900 against the base year's {b['ronic0']:.4f}" in fl
    assert "base_year_not_representative" in fl and "confidence_low" in fl and "quotes_verified: 7 of 8" in fl
    assert res["decided"]["inputs"]["op_margin"][0] == 0.30 and res["decided"]["reasons"]["op_margin"]["quotes"] == [{"id": "F1", "quote": QUOTE}]


def test_a_flag_free_reply_has_only_the_quote_count(tmp_path, monkeypatch):
    packet, *_ = arrange(tmp_path, monkeypatch, [reply()])
    assert run(tmp_path, packet)["decided"]["flags"] == ["quotes_verified: 7 of 7"]


def test_a_base_stamp_of_a_reading_made_without_a_filed_figure_reaches_the_flags(tmp_path, monkeypatch):
    """WO_UV2: no filed EPS to prove the share count, and the readings of the stage-1 recovery, are stamps of the base that the run's flags repeat."""
    packet, b, *_ = arrange(tmp_path, monkeypatch, [reply()], facts=C.facts())                  # no filed EPS
    assert "shares_unreconciled_no_eps" in b["stamps"]
    fl = run(tmp_path, packet)["decided"]["flags"]
    assert fl == ["shares_unreconciled_no_eps", "quotes_verified: 7 of 7"]
    assert D.surfaced_stamps({"stamps": ["a", "working_capital_unclassified_balance_sheet", "preferred_balance_not_filed_taken_as_0:2025-12-31", "x:y"]}) == [
        "working_capital_unclassified_balance_sheet", "preferred_balance_not_filed_taken_as_0:2025-12-31"]


def test_the_stamps_of_figures_read_from_the_filings_inline_xbrl_reach_the_flags():
    """WO_UV3: which document and which tag or member a figure came from, and (WO_UV5) the IFRS interest expense used for an out-of-band finance-cost bundle, are shown on the site."""
    stamps = ["a", "ix_read:capex:0001-26-000010:x:PaymentsForVesselsUnderConstruction",
              "interest_ifrs_expense_for_finance_costs:refused=ifrs-full:FinanceCosts:used=ifrs-full:InterestExpense",
              "shares_from_ix_class_members:0001-26-000010:CommonStockMember", "shares_reconciled_with_class_eps", "shares_weighted_average_diluted"]
    assert D.surfaced_stamps({"stamps": stamps}) == stamps[1:5]


def test_a_value_order_that_is_not_monotone_is_annotated(tmp_path, monkeypatch):
    """A return on new investment under the cost of equity makes growth destroy value: the low growth case is worth more."""
    packet, *_ = arrange(tmp_path, monkeypatch, [reply(**{"inputs.return_on_new_investment_long_run": 0.05})])
    res = run(tmp_path, packet)
    v = res["values"]
    assert res["status"] == "ok" and (v["bear"] <= v["base"] <= v["bull"]) == (not any(f.startswith("scenario_order_not_monotone") for f in res["decided"]["flags"]))


# ---- the statutory tax fallback ----------------------------------------------------------------------------------------------------

def test_a_tax_fallback_carries_the_value_at_the_second_rate_per_run(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply()], facts=TS.fb_facts())
    res = run(tmp_path, packet)
    tr = res["tax_range"]
    assert b["tax_fallback"] and tr["rate"] == b["tax_fallback"]["rate"] and tr["rate_alt"] == b["tax_fallback"]["rate_alt"] and tr["status_alt"] == "ok"
    assert tr["values"] == res["values"] and set(tr["values_alt"]) == {"bear", "base", "bull"} and tr["values_alt"]["base"] < tr["values"]["base"]
    alt_b = D.vrun.alt_tax_base(TS.fb_facts(), b, 180e6)
    assert tr["values_alt"]["base"] == D.value_inputs(alt_b, C.R, reply()["inputs"])[0]


def test_a_second_rate_that_cannot_be_made_leaves_the_first_values(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply()], facts=TS.fb_facts())
    monkeypatch.setattr(D.vrun, "alt_tax_base", lambda *a: (_ for _ in ()).throw(desk.DeskRefusal("e0_not_positive", "no earnings base")))
    res = run(tmp_path, packet)
    assert res["status"] == "ok" and res["tax_range"]["values_alt"] is None and "e0_not_positive" in res["tax_range"]["status_alt"] and res["values"]["base"]


# ---- the two runs and the report ------------------------------------------------------------------------------------------------

def two_runs(tmp_path, monkeypatch, second=None, facts=None, root=None):
    """The two seeds' results (the second reply differs a little, as two samples do), valued on one packet."""
    out = (root or tmp_path) / "runs"
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(), second or reply(**{"inputs.long_run_op_margin": 0.12, "inputs.terminal_growth": 0.025})], facts=facts)
    return packet, b, {str(s): D.value(packet, "1", "Industrials", 180e6, family="operating", analysis=AN, seed=s, out_root=out, online=False) for s in (1000, 3000)}


def N(packet):
    return {"packet": str(packet), "cik": "1", "sector": "Industrials", "market_cap": 180e6, "family": "operating"}


def test_the_report_row_is_the_mean_of_the_two_runs_each_runs_base_is_kept_and_the_gap_is_a_number(tmp_path, monkeypatch):
    packet, b, rs = two_runs(tmp_path, monkeypatch)
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    a, c = rs["1000"]["values"], rs["3000"]["values"]
    assert rep["valued"] and rep["valuation"] is None and rep["no_value_reason"] is None and rep["family"] == "operating"
    assert rep["value_per_filed_share"] == {k: (a[k] + c[k]) / 2 for k in ("bear", "base", "bull")}
    assert rep["seed_base"] == {"1000": a["base"], "3000": c["base"]} and rep["filed_shares"] == b["shares"]
    assert rep["equity_value"] == rep["value_per_filed_share"]["base"] * b["shares"] and rep["seeds_agree"] is True and "tax_range" not in rep
    d = rep["decided"]
    assert d["run_gap"] == pytest.approx(abs(a["base"] - c["base"]) / ((abs(a["base"]) + abs(c["base"])) / 2)) and 0 < d["run_gap"] < 1
    assert set(d) == {"version", "method", "runs", "run_gap", "situation_unclear", "flags", "value_at_old_defaults", "old_defaults_inputs",
                      "rate", "rate_band", "distributions"}                                   # B1 (2026-12-08): the rate's legs and the value at +-1 point
    assert set(d["runs"]) == {"1000", "3000"} and d["runs"]["1000"]["values"] == a and d["runs"]["3000"]["inputs"]["long_run_op_margin"] == 0.12
    assert set(d["runs"]["1000"]) >= {"situation", "inputs", "ranges", "reasons", "risks", "confidence", "flags", "scenarios", "values"}
    assert d["situation_unclear"] is False and d["method"] == "decided.v1" and d["flags"][0].startswith("run 1000: ")
    assert d["value_at_old_defaults"] == rs["1000"]["decided"]["value_at_old_defaults"]
    assert len(d["distributions"]) == 2 and "distribution" not in d["runs"]["1000"]
    json.dumps(rep)                                                                      # the report is plain JSON


def test_the_two_runs_disagreeing_on_cyclical_is_stamped_situation_unclear(tmp_path, monkeypatch):
    packet, b, rs = two_runs(tmp_path, monkeypatch, second=reply(**{"situation.cyclical": "yes"}))
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    assert rep["decided"]["situation_unclear"] is True and rep["decided"]["flags"][0] == "situation_unclear" and rep["seeds_agree"] is False
    packet, b, rs = two_runs(tmp_path, monkeypatch, second=reply(**{"situation.cyclical": "unclear"}))
    assert D.combine_runs(rs)[1]["decided"]["situation_unclear"] is True                  # unclear against no is a disagreement


def test_base_values_over_the_gap_bar_are_stamped_seeds_disagree_and_the_values_are_unchanged(tmp_path, monkeypatch):
    assert D.gap_annotations(100.0, 120.0) == [] and D.gap_annotations(100.0, 100.0) == [] and D.gap_annotations(0.0, 0.0) == []   # 18%: under
    assert D.gap_annotations(420.31, 667.1) == ["seeds_disagree: base values 45% apart (420.31 and 667.10; over 20%)"]           # a 12-16 test run
    packet, b, rs = two_runs(tmp_path, monkeypatch)
    rs["3000"]["values"] = dict(rs["3000"]["values"], base=rs["1000"]["values"]["base"] * 1.5)                                  # 40% apart
    ok, v = D.combine_runs(rs)
    assert ok and v["annotations"][-1].startswith("seeds_disagree: base values 40% apart") and v["decided"]["situation_unclear"] is False
    assert v["values"]["base"] == (rs["1000"]["values"]["base"] + rs["3000"]["values"]["base"]) / 2                              # a warning, not a gate
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    assert rep["valued"] and rep["seeds_agree"] is False


def test_a_cash_event_read_as_0_is_none_and_a_0_share_count_stays_invalid():
    q = [{"id": "e1", "quote": "x"}]
    obj = {"since_base_year": {"interim_date": "2026-09-30", "buybacks_paid": {"value": 0, "scale": "millions", "quotes": q},
                               "special_distributions": {"value": "0", "scale": None, "quotes": []},
                               "acquisitions_paid": {"value": 12, "scale": "millions", "quotes": q},
                               "shares_outstanding": {"value": 0, "scale": "units", "quotes": q}}}
    assert D.zero_events_as_none(obj) == ["buybacks_paid", "special_distributions"]
    sby = obj["since_base_year"]
    assert sby["buybacks_paid"] is None and sby["special_distributions"] is None and sby["acquisitions_paid"]["value"] == 12
    assert any(m.startswith("since_base_year.shares_outstanding.value") for m in D._since_shape(obj))
    assert D.zero_events_as_none({"since_base_year": None}) == [] and D.zero_events_as_none(None) == []


def test_a_since_figure_given_with_a_null_value_is_none():
    q = [{"id": "e1", "quote": "x"}]
    obj = {"since_base_year": {"interim_date": "2026-09-30", "buybacks_paid": {"value": 75, "scale": "millions", "quotes": q},
                               "shares_issued_proceeds": {"value": None, "scale": "millions", "quotes": []},
                               "special_distributions": {"scale": "millions", "quotes": []},
                               "shares_outstanding": {"value": None, "scale": "millions", "quotes": []}}}
    assert D.zero_events_as_none(obj) == ["shares_issued_proceeds", "special_distributions", "shares_outstanding"]
    sby = obj["since_base_year"]
    assert sby["shares_issued_proceeds"] is None and sby["shares_outstanding"] is None and sby["buybacks_paid"]["value"] == 75
    assert D._since_shape(obj) == []
    bad = {"since_base_year": {"interim_date": "2026-09-30", "buybacks_paid": {"value": "n/a", "scale": "millions", "quotes": q}}}
    assert D.zero_events_as_none(bad) == [] and any("buybacks_paid.value" in m for m in D._since_shape(bad))


def test_a_report_refused_for_a_null_since_figure_is_due_once(tmp_path, monkeypatch):
    od, root = tmp_path / "ondemand", tmp_path / "root"
    od.mkdir()
    monkeypatch.setattr(G, "ONDEMAND", od)
    monkeypatch.setattr(G, "ROOT", root)
    monkeypatch.setattr(G, "VALUE_METHOD", "decided")
    invalid = qwen_site.NO_VALUE["decision_invalid"] + ", so no value is given"
    empty = "since_base_year.special_distributions.value must be a number above 0, as printed in the filing"
    runs = {"EMPTY": [empty], "OTHER": ["reasons.fade_years has no quote found word for word in the item it cites"], "LATER": [empty]}
    for t, last in runs.items():
        date = "2026-12-19T00:00:00Z" if t == "LATER" else "2026-12-18T04:00:00Z"
        (od / f"{t}.json").write_text(json.dumps({"ticker": t, "date": date, "valued": False, "family": "operating", "no_value_reason": invalid}), encoding="utf-8")
        d = root / "cache" / "m3q_glm" / "runs" / f"{t}_{G.runner.t_compact(date)}_abc_decided_3000"
        d.mkdir(parents=True)
        (d / "result.json").write_text(json.dumps({"status": "no_call", "attempts": [{"problems": ["x"]}, {"problems": last}]}), encoding="utf-8")
    monkeypatch.setitem(G.FIXED_REFUSALS, qwen_site.NO_VALUE["decision_invalid"], "2026-11-26T14:20:00Z")
    assert G.method_stale() == {"EMPTY"}


def test_there_is_no_value_from_one_run_alone_and_no_fallback_to_a_default(tmp_path, monkeypatch):
    bad = reply(**{"inputs.fade_years": 30})
    packet, b, rs = two_runs(tmp_path, monkeypatch, second=None)
    # the second seed's two attempts both invalid
    packet2, b2, bar2, sent, _ = arrange(tmp_path, monkeypatch, [reply(), bad, bad])
    r1 = D.value(packet2, "1", "Industrials", 180e6, family="operating", analysis=AN, seed=1000, out_root=tmp_path / "r2", online=False)
    r2 = D.value(packet2, "1", "Industrials", 180e6, family="operating", analysis=AN, seed=3000, out_root=tmp_path / "r2", online=False)
    assert r1["status"] == "ok" and r2["reason"] == "decision_invalid" and D.combine_runs({"1000": r1, "3000": r2}) == (False, {})
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet2), {"1000": r1, "3000": r2}, "c")
    assert rep["valued"] is False and rep["no_value_reason"] == qwen_site.NO_VALUE["decision_invalid"] and "decided" not in rep and "value_per_filed_share" not in rep
    assert D.combine_runs({"1000": r1}) == (False, {})


def test_a_refused_name_reports_the_menu_reason(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [])
    monkeypatch.setattr(D.vrun, "prepare", lambda *a, **k: (_ for _ in ()).throw(desk.DeskRefusal("tax_unavailable", "x")))
    rs = {str(s): run(tmp_path, packet, seed=s) for s in (1000, 3000)}
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    assert rep["valued"] is False and rep["no_value_reason"] == qwen_site.NO_VALUE["tax_unavailable"] and sent == []


def test_a_name_with_no_route_reports_this_companys_own_reason(tmp_path, monkeypatch):      # 2026-11-25: the fixed "(real estate, pre-profit biotech)" line named kinds the company was not
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [])
    rs = {str(s): run(tmp_path, packet, seed=s, family="family_not_built") for s in (1000, 3000)}
    assert {r["reason"] for r in rs.values()} == {"family_not_routed"}
    why = "pre_profit: operating income <= 0 in 4 of the last 4 fiscal years"
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, {**N(packet), "family": "family_not_built", "family_reason": why}, rs, "c")
    assert rep["valued"] is False and rep["no_value_reason"] == "no valuation route yet for a company with no operating profit in 4 of its last 4 fiscal years"
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, {**N(packet), "family": "family_not_built"}, rs, "c")
    assert rep["no_value_reason"] == qwen_site.NO_VALUE["family_not_routed"]              # no reason on the name: the general line


def test_the_no_route_wording_covers_every_kind_the_classification_does_not_build():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "paper_books"))
    import value_family
    for _, kind in value_family._NOT_BUILT:
        assert qwen_site.not_routed(f"SIC 1: {kind}; family not built") == "no valuation route yet for " + qwen_site.NOT_BUILT_KIND[kind]
    reit = "SIC 7011: filed evidence of a real estate investment trust (real-estate schedule and balance-sheet property); family not built"
    assert qwen_site.not_routed(reit) == "no valuation route yet for a real estate company or trust"
    assert qwen_site.not_routed(None) == qwen_site.not_routed("something new") == qwen_site.NO_VALUE["family_not_routed"]


def test_a_tax_fallback_report_carries_the_mean_second_rate_values_and_the_label(tmp_path, monkeypatch):
    packet, b, rs = two_runs(tmp_path, monkeypatch, facts=TS.fb_facts())
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    tr = rep["tax_range"]
    a1, a3 = rs["1000"]["tax_range"]["values_alt"], rs["3000"]["tax_range"]["values_alt"]
    assert tr["label"] == Q.TAX_RANGE_LABEL and tr["rate"] == b["tax_fallback"]["rate"] and tr["rate_alt"] == b["tax_fallback"]["rate_alt"] and tr["status_alt"] == "ok"
    assert tr["value_per_filed_share_alt"] == {k: (a1[k] + a3[k]) / 2 for k in ("bear", "base", "bull")}
    assert tr["seed_base_alt"] == {"1000": a1["base"], "3000": a3["base"]} and tr["equity_value_alt"] == tr["value_per_filed_share_alt"]["base"] * b["shares"]


def test_quote_units_puts_the_reference_value_in_the_unit_that_trades_and_the_verdict_reads_the_report(tmp_path, monkeypatch):
    packet, b, rs = two_runs(tmp_path, monkeypatch)
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    row = {k: v for k, v in rep.items() if k not in ("tasks", "valuation", "ticker", "authority")}
    old = rep["decided"]["value_at_old_defaults"]
    shares = rep["filed_shares"]
    qwen_site.quote_units({"TEST": (row, rep)}, {"TEST": {"price": 10.0, "marketCap": 10.0 * 2 * shares}})       # two quoted shares per filed share: k = 1/2
    assert row["value_base"] == pytest.approx(rep["value_per_filed_share"]["base"] * 0.5) and row["decided"]["value_at_old_defaults_quoted"] == pytest.approx(old * 0.5)
    assert rep["decided"] == row["decided"] and row["decided"]["value_at_old_defaults"] == old
    ke, prob = C.R, checks.PROB
    v, why, a = G.verdict(row, ke, prob)                                                  # the unchanged rule reads value_*, seed_base and value_per_filed_share
    assert v in ("BUY", "WATCH", "AVOID") and a is not None
    plain = {k: v for k, v in rep.items() if k != "decided"}
    qwen_site.quote_units({"TEST": (dict(plain), dict(plain))}, {"TEST": {"price": 10.0, "marketCap": 10.0 * shares}})      # a menu row has no decided: untouched


def test_value_meta_finds_the_decided_runs_result(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ROOT", tmp_path)
    packet, b, rs = two_runs(tmp_path, monkeypatch, root=tmp_path / "cache" / "m3q")
    out = tmp_path / "cache" / "m3q" / "runs"
    assert list(out.glob("TEST_20261118T000000Z_*_decided_1000/result.json"))
    assert G.value_meta({"ticker": "TEST", "date": "2026-11-18T00:00:00Z"}) == (C.R, checks.PROB)


def test_value_meta_prefers_the_runs_of_the_reports_own_method(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ROOT", tmp_path)
    two_runs(tmp_path, monkeypatch, root=tmp_path / "cache" / "m3q_sonnet")
    menu = tmp_path / "cache" / "m3q" / "runs" / "TEST_20261118T000000Z_abc_1000"
    menu.mkdir(parents=True)
    (menu / "result.json").write_text(json.dumps({"status": "ok", "cost_of_equity": 0.5, "checks": {"prob": {"bear": 0.2, "base": 0.6, "bull": 0.2}}}), encoding="utf-8")
    rep = {"ticker": "TEST", "date": "2026-11-18T00:00:00Z"}
    assert G.value_meta(rep)[0] == 0.5                                                     # a menu report reads the menu run
    assert G.value_meta(dict(rep, decided={"method": "decided.v1"})) == (C.R, checks.PROB)  # a decided report reads its own runs


def test_pending_offer_reads_the_supported_pending_acquisition_of_the_company(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ROOT", tmp_path)
    d = tmp_path / "cache" / "m3m_x" / "runs" / "TEST_20261118T000000Z_abc_1"
    d.mkdir(parents=True)
    rep = {"ticker": "TEST", "date": "2026-11-18T00:00:00Z"}
    ev = {"claim": "The company agreed to be acquired for $10.00 per share", "event_type": "acquisition_of_the_company", "status": "announced_pending", "occurred_on": "d", "support": "supported"}
    for claims, want in (([ev], {"claim": "The company agreed to be acquired for $10.00 per share", "date": "d"}), ([dict(ev, status="occurred")], None), ([dict(ev, support="quote_not_found")], None),
                         ([dict(ev, event_type="other_material_event")], None), ([], None)):
        (d / "analysis.json").write_text(json.dumps({"tasks": {"material_events": {"claims": claims}}}), encoding="utf-8")
        assert G.pending_offer(rep) == want
    assert G.pending_offer(dict(rep, ticker="NONE")) is None


def test_a_name_goes_to_the_fallback_arm_only_when_the_home_allowance_is_low_and_the_fallbacks_is_not(monkeypatch):
    left = {"gemini": 0.5, "sonnet": 0.5, "helium": 0.5, "glm": 0.0}
    monkeypatch.setattr(G, "meter", lambda: {k: (left[G.ARM], None) for k in G.FLOORS})
    monkeypatch.setattr(G, "log", lambda msg: None)
    try:
        assert G.choose_arm("gemini") == "gemini" and G.ARM == "gemini"
        left["gemini"] = 0.0
        assert G.choose_arm("gemini") == "sonnet" and G.ARM == "sonnet" and G.GEM_MODEL == G.ARMS["sonnet"]["model"]
        left["sonnet"] = 0.0
        assert G.choose_arm("gemini") == "gemini" and G.ARM == "gemini" and G.LOCK.name == "worker.lock"      # both low: wait at home
        left["gemini"] = 0.5
        assert G.choose_arm("gemini") == "gemini"
        assert G.choose_arm("sonnet") == "sonnet" and G.ARM == "sonnet"                 # Claude spent: its names wait, Gemini is kept for the reviewer (2026-12-29)
        left["sonnet"] = 0.5
        assert G.choose_arm("sonnet") == "sonnet"
        assert G.choose_arm("glm") == "glm"                       # an arm with no fallback stays itself
    finally:
        G.set_arm("gemini")


# ---- the switch in gemini_ondemand.analyze ---------------------------------------------------------------------------------------

def switch(tmp_path, monkeypatch, method, family="operating"):
    import test_why_losses as TW
    seeds, reports, sent = TW.arrange(tmp_path, monkeypatch, False)
    monkeypatch.setitem(sys.modules, "formation_value", types.SimpleNamespace(stocks_rows=lambda c: {"TEST": {"sector": "Technology", "marketCap": 1e8}},
                                                                              name_family=lambda cik, T: {"family": family}))
    decided_calls = []
    monkeypatch.setattr(G.decided_value, "value", lambda *a, **k: decided_calls.append((a, k)) or {"status": "ok", "seed": k["seed"]})
    monkeypatch.setattr(G, "VALUE_METHOD", method)
    return seeds, reports, decided_calls


def test_the_default_is_the_menu_and_the_decided_step_is_never_reached(tmp_path, monkeypatch):
    seeds, reports, calls = switch(tmp_path, monkeypatch, "menu")
    assert G.analyze("TEST", "list") == "ok"
    assert seeds == [1000, 3000] and calls == [] and list(reports[0]) == ["1000", "3000"]


def test_decided_values_an_operating_name_with_the_decided_step_in_place_of_the_menu_for_both_seeds(tmp_path, monkeypatch):
    seeds, reports, calls = switch(tmp_path, monkeypatch, "decided")
    assert G.analyze("TEST", "list") == "ok"
    assert seeds == [] and [k["seed"] for _, k in calls] == [1000, 3000] and list(reports[0]) == ["1000", "3000"]
    a, k = calls[0]
    assert a[1:4] == ("1", "Technology", 1e8) and k["family"] == "operating" and k["analysis"] == {} and k["out_root"] == G.vrun.RUNS


def test_decided_keeps_the_menu_for_a_family_not_routed(tmp_path, monkeypatch):      # WO_NC9b: the financial family is routed to decided_financial (test_decided_financial.py)
    for family in ("reit",):
        (tmp_path / family).mkdir()
        seeds, reports, calls = switch(tmp_path / family, monkeypatch, "decided", family)
        G.analyze("TEST", "list")
        assert seeds == [1000, 3000] and calls == []


def test_an_unknown_method_is_refused_before_a_name_is_claimed(monkeypatch):
    monkeypatch.setattr(G, "VALUE_METHOD", "free")
    with pytest.raises(ValueError, match="not one of"):
        G.decided()
    monkeypatch.setattr(G, "take_lock", lambda: (_ for _ in ()).throw(AssertionError("claimed a name")))
    with pytest.raises(ValueError):
        G.work(1, False)
    monkeypatch.setattr(G, "VALUE_METHOD", "decided")
    assert G.decided() is True


# ---- WO_NC9a: cash that is not free, one-offs of the base year, two flags --------------------------------------------------------------------

def adj_run(tmp_path, monkeypatch, over, **k):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(**over)], **k)
    return run(tmp_path, packet), b, bar, sent


def hand_base(b, **upd):
    """The base with the adjusted fields written out by hand (fixture: tau 0.2, bill rate 0.04, base cash 7.0 million, x0 10.176 million, k0 3.28 million)."""
    return dict(b, **upd)


def test_a_small_cash_note_that_fails_its_check_twice_is_left_out_and_a_large_one_still_refuses(tmp_path, monkeypatch):
    bad = reply(cash_not_free=cash(value=3000))                                                     # 3.0 million, in no quote; the cash counted is 7.0 million
    obj, texts = json.loads(json.dumps(bad)), {"F2": Q_CASH}
    b = dict(C_BASE(tmp_path, monkeypatch), capital={"market_cap": 141e6})
    assert D.read_adjustments(obj, b, texts, attempt=1)[0]
    p, a, adj, held, _ = D.read_adjustments(obj, b, texts, attempt=2)
    assert p == [] and held is None and "the number 3000 does not appear" in adj["cash_not_free_left_out"] and a["excess_cash"] == b["excess_cash"]
    assert D.read_adjustments(obj, dict(b, capital={"market_cap": 139e6}), texts, attempt=2)[0]             # the 7.0 million counted are over 5% of it, whatever amount was named
    assert D.read_adjustments(obj, dict(b, capital=None), texts, attempt=2)[0]


def C_BASE(tmp_path, monkeypatch):
    return arrange(tmp_path, monkeypatch, [])[1]


def test_cash_not_free_reduces_excess_cash_and_returns_its_interest_to_the_earnings_base_and_both_stay_consistent(tmp_path, monkeypatch):
    res, b, bar, sent = adj_run(tmp_path, monkeypatch, {"cash_not_free": cash()})
    assert res["status"] == "ok" and len(sent) == 1
    a = res["decided"]["adjustments"]
    # N = 2,500 thousand = 2.5e6; interest on it at the bill rate 0.04 = 1.0e5 (pretax); tau 0.2
    assert (b["excess_cash"], b["k0"], b["x0"], b["tau"], b["bill_rate"]) == (7.0e6, 3.28e6, 10.176e6, 0.2, 0.04)
    assert a["excess_cash_before"] == 7.0e6 and a["excess_cash_after"] == pytest.approx(4.5e6)
    assert a["k0_before"] == 3.28e6 and a["k0_after"] == pytest.approx(3.18e6) and a["k0_interest"] == b["k0_interest"] == 1.0e6
    assert a["x0_before"] == 10.176e6 and a["x0_after"] == pytest.approx(10.256e6) and a["cash_interest_returned"] == pytest.approx(1.0e5)
    assert a["cash_not_free"]["amount"] == 2.5e6 and a["cash_not_free"]["quotes"] == [{"id": "F2", "quote": Q_CASH}] and a["nonop_taken_out"] == 0.0
    assert a["stamps"] == ["cash_not_free_taken_out_of_excess_cash", "interest_on_cash_not_free_returned_to_the_earnings_base",
                           "cash_not_free_counted_in_working_capital", "ronic0_not_readjusted"]
    # the cash that is not free is an operating asset: it enters the working capital the base left all cash out of (2026-11-27)
    assert a["w_before"] == b["w"] and a["w_after"] == pytest.approx(b["w"] + 2.5e6 / b["R0"]) and a["w_after"] > a["w_before"]
    # the value is the desk's on the hand-adjusted copy; bear and bull the same copy
    hb = hand_base(b, excess_cash=4.5e6, k0=3.18e6, x0=10.256e6, w=b["w"] + 2.5e6 / b["R0"])
    inp, rng = reply()["inputs"], reply()["ranges"]
    assert res["values"]["base"] == pytest.approx(D.value_inputs(hb, C.R, inp)[0], rel=1e-12)
    assert res["values"] == pytest.approx(D.values(dict(hb, range_key=res["base"]["range_key"]), C.R, inp, rng)[0], rel=1e-12)
    assert res["values"]["base"] != D.value_inputs(b, C.R, inp)[0]
    # the pinned base is stored unchanged, the reference value is on the unadjusted base
    assert {k: v for k, v in res["base"].items() if k not in ("capital", "range_key")} == b and res["decided"]["value_at_old_defaults"] == D.old_defaults(b, bar, C.R)[0]
    # the bridge stays exact: the base-year operating margin bridges to the adjusted x0
    ab, adj = D.adjust_base(b, a["cash_not_free"], 0.0)
    assert inputs.bridge_x_margin(ab, [b["op_margin0"]], [b["R0"]])[0] * b["R0"] == pytest.approx(ab["x0"], rel=1e-12) and ab["m0"] == pytest.approx(ab["x0"] / b["R0"])
    assert ab["cash_interest_pretax"] == pytest.approx(b["cash_interest_pretax"] - 1.0e5) and adj == {k: v for k, v in a.items() if k not in ("non_operating", "capital_position")}


def test_the_desk_value_moves_by_the_cash_taken_out_at_face_plus_the_earnings_change(tmp_path, monkeypatch):
    """Value per share = (equity + excess cash) / shares: removing N of cash lowers it by N / shares at face; the return of the interest to the earnings raises the equity."""
    res, b, bar, sent = adj_run(tmp_path, monkeypatch, {"cash_not_free": cash()})
    inp = reply()["inputs"]
    only_cash = D.value_inputs(hand_base(b, excess_cash=4.5e6), C.R, inp)[0]
    assert only_cash == pytest.approx(D.value_inputs(b, C.R, inp)[0] - 2.5e6 / b["shares"], rel=1e-12)
    assert res["values"]["base"] > only_cash                      # the interest on that cash is now earned in the operating base, not dropped


# G2 (v3.8): the fixture's base year holds k0 - k0_interest = 2.28 million of other non-operating items; HIGH_LIKE: that year 0.8 million above the
# earlier years (median of the five years 1.48 million), LOW_LIKE: 0.32 million below them (median 2.60 million)
HIGH_LIKE = [1.40e6, 1.45e6, 1.48e6, 1.50e6, 2.28e6]
LOW_LIKE = [2.50e6, 2.60e6, 2.68e6, 2.70e6, 2.28e6]
DROP_LIKE = [4.80e6, 4.90e6, 5.00e6, 5.10e6, 2.28e6]     # v3.8.1: the base year far below the earlier years (a spike down, flagged; median 4.90 million)
MEDIAN = {"mode": "historical_anchor", "anchor": "median_5y", "items": [], "base_year_explanation_quote": None, "rationale": "The earlier years are the lasting level."}


def test_the_held_non_operating_amount_is_taken_out_of_the_held_constant_and_not_its_interest_part(tmp_path, monkeypatch):
    res, b, bar, sent = adj_run(tmp_path, monkeypatch, {"non_operating_recurring": MEDIAN}, nonop=HIGH_LIKE)
    a = res["decided"]["adjustments"]
    # 2.28e6 held in the base year less 1.48e6 read as lasting = 0.8e6 of pretax earnings put back: k0 3.28e6 - 0.8e6; x0 10.176e6 + 0.8e6 x 0.8
    assert res["status"] == "ok" and a["k0_before"] == 3.28e6 and a["k0_after"] == pytest.approx(2.48e6) and a["k0_interest"] == 1.0e6
    assert a["x0_after"] == pytest.approx(10.816e6) and a["excess_cash_after"] == a["excess_cash_before"] == 7.0e6 and a["cash_interest_returned"] == 0.0
    assert a["nonop_taken_out"] == pytest.approx(0.8e6) and a["cash_not_free"] is None and a["w_after"] == a["w_before"] == b["w"]
    assert a["non_operating"]["mode"] == "historical_anchor" and a["non_operating"]["k_recur"] == pytest.approx(1.48e6)
    assert a["stamps"] == ["non_operating_held_from_read", "ronic0_not_readjusted"]
    hb = hand_base(b, k0=2.48e6, x0=10.816e6)
    assert res["values"]["base"] == pytest.approx(D.value_inputs(hb, C.R, reply()["inputs"])[0], rel=1e-12)
    ab, _ = D.adjust_base(b, None, a["nonop_taken_out"])
    assert inputs.bridge_x_margin(ab, [b["op_margin0"]], [b["R0"]])[0] * b["R0"] == pytest.approx(ab["x0"], rel=1e-12)


def still_running(monkeypatch):
    """v5.9: the current year shows the base year's side items, so no check asks about them."""
    monkeypatch.setattr(D, "side_this_year", lambda b, f, ev: {"run": b["nonop"]["k_other0"], "ttm": b["nonop"]["k_other0"], "days": 273, "end": "2026-09-30"})


def test_holding_less_than_the_base_year_raises_the_value_and_holding_more_lowers_it(tmp_path, monkeypatch):
    base = D.value_inputs(arrange(tmp_path, monkeypatch)[1], C.R, reply()["inputs"])[0]
    up = adj_run(tmp_path, monkeypatch, {"non_operating_recurring": MEDIAN}, nonop=HIGH_LIKE)[0]
    down = adj_run(tmp_path, monkeypatch, {"non_operating_recurring": MEDIAN}, nonop=DROP_LIKE)[0]
    assert down["decided"]["adjustments"]["nonop_taken_out"] == pytest.approx(-2.62e6)                # a negative change: k0 rises, x0 falls
    assert up["values"]["base"] > base > down["values"]["base"]
    still_running(monkeypatch)
    held = adj_run(tmp_path, monkeypatch, {"non_operating_recurring": MEDIAN}, nonop=LOW_LIKE)[0]     # v3.8.1: no check trips, the answer is unused
    n = held["decided"]["adjustments"]["non_operating"]
    assert held["values"]["base"] == pytest.approx(base, rel=1e-12) and n["mode"] == "base_year_default" and n["unused_answer"] == "historical_anchor"


def test_both_adjustments_together_add_up_on_the_one_copy(tmp_path, monkeypatch):
    res, b, bar, sent = adj_run(tmp_path, monkeypatch, {"cash_not_free": cash(), "non_operating_recurring": MEDIAN}, nonop=HIGH_LIKE)
    a = res["decided"]["adjustments"]
    assert a["k0_after"] == pytest.approx(3.28e6 - 1.0e5 - 0.8e6) and a["x0_after"] == pytest.approx(10.176e6 + 0.9e6 * 0.8) and a["excess_cash_after"] == pytest.approx(4.5e6)
    assert a["stamps"] == ["cash_not_free_taken_out_of_excess_cash", "interest_on_cash_not_free_returned_to_the_earnings_base",
                           "cash_not_free_counted_in_working_capital", "non_operating_held_from_read", "ronic0_not_readjusted"]
    hb = hand_base(b, excess_cash=4.5e6, k0=2.38e6, x0=10.896e6, w=b["w"] + 2.5e6 / b["R0"])
    assert res["values"]["base"] == pytest.approx(D.value_inputs(hb, C.R, reply()["inputs"])[0], rel=1e-12)


def test_the_run_measures_the_side_items_against_the_price_of_a_filed_share(tmp_path, monkeypatch):
    seen, real = [], D.nonop_profile
    monkeypatch.setattr(D, "filed_price", lambda t, price, mc, shares, online: seen.append((price, mc, shares)) or 2.0)
    monkeypatch.setattr(D, "nonop_profile", lambda b, bar, r, price, now=None: seen.append(price) or real(b, bar, r, price, now))
    res, b, _, _ = adj_run(tmp_path, monkeypatch, {"non_operating_recurring": MEDIAN}, nonop=HIGH_LIKE)
    assert seen[0][1:] == (180e6, b["shares"]) and seen[1] == 2.0 and res["decided"]["adjustments"]["non_operating"]["profile"]["price"] == 2.0


def test_null_adjustments_leave_the_base_and_the_values_exactly_as_they_were(tmp_path, monkeypatch):
    res, b, bar, sent = adj_run(tmp_path, monkeypatch, {})
    a = res["decided"]["adjustments"]
    assert a["cash_not_free"] is None and a["nonop_taken_out"] == 0.0 and a["stamps"] == [] and a["k0_after"] == a["k0_before"] and a["excess_cash_after"] == a["excess_cash_before"]
    assert res["values"]["base"] == D.value_inputs(b, C.R, reply()["inputs"])[0]
    still_running(monkeypatch)
    held = adj_run(tmp_path, monkeypatch, {}, nonop=LOW_LIKE)[0]                       # a history no check trips: null holds the base year
    assert held["status"] == "ok" and held["values"] == res["values"] and held["decided"]["adjustments"]["non_operating"]["mode"] == "base_year_default"


def test_a_reply_of_the_v1_shape_without_the_new_keys_is_invalid_then_repaired(tmp_path, monkeypatch):
    v1 = reply()
    for k in ("cash_not_free", "non_operating_recurring"):
        del v1[k]
    del v1["situation"]["tax_rate_representative"], v1["situation"]["debt_level_representative"]
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [v1, reply()])
    res = run(tmp_path, packet)
    msg = sent[1][3]["content"]
    assert res["status"] == "ok" and res["checked_attempt"] == 2
    assert all(x in msg for x in ("cash_not_free is missing", "non_operating_recurring is missing", "situation.tax_rate_representative must be", "situation.debt_level_representative must be"))
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [v1, v1])
    assert run(tmp_path, packet)["reason"] == "decision_invalid"


def test_a_cash_amount_equal_to_the_cash_counted_as_excess_is_allowed(tmp_path, monkeypatch):
    res, b, *_ = adj_run(tmp_path, monkeypatch, {"cash_not_free": cash(value=7.0, scale="millions", quote="Cash held for customers was 7.0 million")},
                         pk=dict(PK, evidence=[PK["evidence"][0], dict(PK["evidence"][1], text=F2_TEXT + " Cash held for customers was 7.0 million."), PK["evidence"][2]]))
    assert res["status"] == "ok" and res["decided"]["adjustments"]["excess_cash_after"] == 0.0


def test_the_tax_and_debt_flags_are_flags_and_move_no_number(tmp_path, monkeypatch):
    plain = adj_run(tmp_path, monkeypatch, {})[0]
    res = adj_run(tmp_path, monkeypatch, {"situation.tax_rate_representative": {"answer": "no", "why": "A one-time benefit lowered the rate."},
                                          "situation.debt_level_representative": {"answer": "unclear", "why": "Not stated."}})[0]
    fl = res["decided"]["flags"]
    assert "tax_rate_representative_no: A one-time benefit lowered the rate." in fl and not any(x.startswith("debt_level_representative") for x in fl)
    assert res["values"] == plain["values"] and res["decided"]["adjustments"] == plain["decided"]["adjustments"]
    res = adj_run(tmp_path, monkeypatch, {"situation.debt_level_representative": {"answer": "no", "why": "Debt was repaid after year end."}})[0]
    assert "debt_level_representative_no: Debt was repaid after year end." in res["decided"]["flags"] and res["values"] == plain["values"]
    assert plain["decided"]["flags"] == ["quotes_verified: 7 of 7"]


def test_the_second_tax_rate_uses_the_same_adjustments_on_its_own_base(tmp_path, monkeypatch):
    res, b, bar, sent = adj_run(tmp_path, monkeypatch, {"cash_not_free": cash(), "non_operating_recurring": MEDIAN}, facts=TS.fb_facts(), nonop=HIGH_LIKE)
    tr, a = res["tax_range"], res["decided"]["adjustments"]
    alt_b = D.vrun.alt_tax_base(TS.fb_facts(), b, 180e6)
    alt_adj, _ = D.adjust_base(alt_b, a["cash_not_free"], a["nonop_taken_out"])
    assert tr["status_alt"] == "ok" and tr["values"] == res["values"] and tr["values_alt"]["base"] == D.value_inputs(alt_adj, C.R, reply()["inputs"])[0]
    assert alt_adj["tau"] == b["tax_fallback"]["rate_alt"] and alt_adj["k0"] == pytest.approx(alt_b["k0"] - 1.0e5 - a["nonop_taken_out"])
    assert tr["values_alt"]["base"] != D.value_inputs(alt_b, C.R, reply()["inputs"])[0]


def test_the_report_carries_the_adjustments_of_each_run(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(cash_not_free=cash()), reply()])
    rs = {str(s): D.value(packet, "1", "Industrials", 180e6, family="operating", analysis=AN, seed=s, out_root=tmp_path / "runs", online=False) for s in (1000, 3000)}
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    runs = rep["decided"]["runs"]
    assert runs["1000"]["adjustments"]["excess_cash_after"] == pytest.approx(4.5e6) and runs["3000"]["adjustments"]["cash_not_free"] is None
    json.dumps(rep)


def test_the_overlay_row_keeps_only_the_marker_of_the_decided_method():
    import gemini_ondemand as G
    row = {"valued": True, "value_base": 0.0, "decided": {"method": "decided", "version": "decided.v1", "runs": {"1000": {"inputs": {}}}, "flags": []}}
    out = G.overlay_row(row)
    assert out["decided"] == {"method": "decided", "version": "decided.v1"} and out["value_base"] == 0.0
    assert "runs" in row["decided"]                                  # the report's own object is not touched
    plain = {"valued": True, "decided": None}
    assert G.overlay_row(plain) is plain


# ---- WO_NC10a: the capital events since the base year ------------------------------------------------------------------------------------

F3_TEXT = ("Cash paid for acquisitions, net of cash acquired, was $3.0 million. Repurchases of common stock were $500 thousand. Proceeds from the issuance of common stock "
           "were $0.1 million. A special dividend of $0.4 million was paid. Proceeds from the sale of a business were $0.2 million. There were 10,500,000 shares outstanding "
           "at June 30. Cash paid for acquisitions was $3.1 million in the release.")
QE = {"acquisitions_paid": "Cash paid for acquisitions, net of cash acquired, was $3.0 million", "buybacks_paid": "Repurchases of common stock were $500 thousand",
      "shares_issued_proceeds": "Proceeds from the issuance of common stock were $0.1 million", "special_distributions": "A special dividend of $0.4 million was paid",
      "disposals_received": "Proceeds from the sale of a business were $0.2 million", "shares_outstanding": "There were 10,500,000 shares outstanding"}
PKQ = dict(PK, evidence=PK["evidence"] + [{"fact_id": "F3", "kind": "quarterly_section", "title": "t3", "form": "10-Q", "period": "2026-06-30",
                                          "effective_at": "2026-08-01T00:00:00Z", "source": None, "text": F3_TEXT}])
Q3END = "2026-06-30"


def fig(key, value, scale="millions", quote=None):
    return {"value": value, "scale": scale, "quotes": [{"id": "F3", "quote": quote or QE[key]}]}


def since(**figs):
    """A since_base_year object: the keys given as (value, scale) or a ready object; the rest null."""
    o = {"interim_date": Q3END, **{k: None for k in D.SINCE_KEYS}}
    o.update({k: (fig(k, *v) if isinstance(v, tuple) else v) for k, v in figs.items()})
    return o


FULL = dict(acquisitions_paid=(3.0, "millions"), buybacks_paid=(500, "thousands"), shares_issued_proceeds=(0.1, "millions"), special_distributions=(0.4, "millions"),
            disposals_received=(0.2, "millions"), shares_outstanding=(10_500_000, "units"))


def xb(events=None, shares=10_500_000.0):
    """What facts.capital_events returns for a 10-Q of the year after the base year (events: {event: value}; an event not given is absent)."""
    ev = {k: None for k in ("acquisitions_paid", "buybacks_paid", "shares_issued_proceeds", "disposals_received")}
    ev.update({k: {"value": v, "tag": f"us-gaap:{k}", "accn": "0001-26-000002", "start": "2026-01-01", "end": Q3END, "form": "10-Q", "filed": "2026-08-05", "stamp": None}
               for k, v in (events or {}).items()})
    out = {"fy0": "2025-12-31", "found": True, "absent": None, "accn": "0001-26-000002", "form": "10-Q", "filed": "2026-08-05", "start": "2026-01-01", "end": Q3END,
           "quarter": 2, "events": ev, "absent_events": {k: "no year-to-date value" for k, v in ev.items() if v is None}, "shares_outstanding": None, "shares_absent": None}
    if shares is not None:
        out["shares_outstanding"] = {"value": shares, "tag": "dei:EntityCommonStockSharesOutstanding", "accn": "0001-26-000002", "end": "2026-07-24", "form": "10-Q", "filed": "2026-08-05"}
    return out


XB_ALL = {"acquisitions_paid": 3.0e6, "buybacks_paid": 0.5e6, "shares_issued_proceeds": 0.1e6, "disposals_received": 0.2e6}


def ev_run(tmp_path, monkeypatch, replies, code=None, pk=PKQ, **k):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, replies, pk=pk, **k)
    if code is not None:
        monkeypatch.setattr(D, "code_capital_events", lambda *a, **kw: code)
    return run(tmp_path, packet), b, bar, sent


def ce_of(res):
    return res["decided"]["adjustments"]["capital_events"]


def test_each_event_from_the_xbrl_is_taken_off_the_excess_cash_and_the_arithmetic_matches_a_hand_calculation(tmp_path, monkeypatch):
    res, b, bar, sent = ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(special_distributions=(0.4, "millions")))], code=xb(XB_ALL, shares=10.0e6))
    assert res["status"] == "ok" and len(sent) == 1
    ce = ce_of(res)
    # 7.0 million of excess cash - 3.0 acquired - 0.5 bought back - 0.4 special + 0.1 issued + 0.2 sold = 3.4 million; shares 10.0 million: unchanged
    assert b["excess_cash"] == 7.0e6 and b["shares"] == 10.0e6
    assert ce["excess_cash_before"] == 7.0e6 and ce["excess_cash_after"] == pytest.approx(3.4e6) and ce["net_effect_on_excess_cash"] == pytest.approx(-3.6e6)
    assert res["decided"]["adjustments"]["excess_cash_after"] == pytest.approx(3.4e6) and res["decided"]["adjustments"]["excess_cash_before"] == 7.0e6
    f = ce["figures"]
    assert {k: v["source"] for k, v in f.items()} == {"acquisitions_paid": "xbrl", "buybacks_paid": "xbrl", "shares_issued_proceeds": "xbrl", "special_distributions": "read",
                                                     "disposals_received": "xbrl"}
    assert (f["acquisitions_paid"]["tag"], f["acquisitions_paid"]["accn"], f["acquisitions_paid"]["start"], f["acquisitions_paid"]["end"]) == \
        ("us-gaap:acquisitions_paid", "0001-26-000002", "2026-01-01", Q3END)
    assert f["special_distributions"]["amount"] == pytest.approx(0.4e6) and f["special_distributions"]["quotes"] == [{"id": "F3", "quote": QE["special_distributions"]}]
    assert ce["shares"] == {"before": 10.0e6, "interim": 10.0e6, "source": "xbrl", "replaced": False, "after": 10.0e6, "dilution": 0.0, "dilution_source": "not_filed_taken_as_0", "stock_for_companies": None}
    hb = hand_base(b, excess_cash=3.4e6)
    inp, rng = reply()["inputs"], reply()["ranges"]
    assert res["values"]["base"] == pytest.approx(D.value_inputs(hb, C.R, inp)[0], rel=1e-12)
    assert res["values"] == pytest.approx(D.values(dict(hb, range_key=res["base"]["range_key"]), C.R, inp, rng)[0], rel=1e-12)
    assert res["values"]["base"] == pytest.approx(D.value_inputs(b, C.R, inp)[0] - 3.6e6 / b["shares"], rel=1e-12)       # value / share = (equity x factor + excess cash) / shares
    assert {k: v for k, v in res["base"].items() if k not in ("capital", "range_key")} == b and res["decided"]["value_at_old_defaults"] == D.old_defaults(b, bar, C.R)[0]                 # pinned base stored; the reference stays unadjusted
    ad = res["decided"]["adjustments"]
    assert ad["k0_after"] == b["k0"] and ad["x0_after"] == b["x0"]                                                       # no flow moved


def test_each_event_from_the_read_when_code_found_no_filing(tmp_path, monkeypatch):
    res, b, *_ = ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(**FULL))])
    ce = ce_of(res)
    assert res["status"] == "ok" and all(v["source"] == "read" for v in ce["figures"].values()) and ce["interim_end"] == Q3END
    assert {k: v["amount"] for k, v in ce["figures"].items()} == pytest.approx({"acquisitions_paid": 3.0e6, "buybacks_paid": 0.5e6, "shares_issued_proceeds": 0.1e6,
                                                                                "special_distributions": 0.4e6, "disposals_received": 0.2e6})
    # v3.1: the read's 10.5 million shares (+5%) after net buybacks is more than the events explain: the read-only count is not used
    assert ce["excess_cash_after"] == pytest.approx(3.4e6) and ce["shares"]["source"] == "read" and ce["shares"]["replaced"] is False and ce["shares"]["after"] == b["shares"]
    assert res["values"]["base"] == pytest.approx(D.value_inputs(hand_base(b, excess_cash=3.4e6), C.R, reply()["inputs"])[0], rel=1e-12)
    assert "share_count_from_read_unexplained_base_count_kept" in ce["stamps"] and "shares_from_latest_interim" not in ce["stamps"]


def test_an_event_the_filings_do_not_state_is_taken_as_0_and_stamped_and_a_filed_zero_is_a_value(tmp_path, monkeypatch):
    res, b, *_ = ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(acquisitions_paid=(3.0, "millions")))], code=xb({"buybacks_paid": 0.0}, shares=None))
    ce = ce_of(res)
    assert ce["figures"]["buybacks_paid"]["amount"] == 0.0 and ce["figures"]["buybacks_paid"]["source"] == "xbrl"
    assert [ce["figures"][k]["source"] for k in ("acquisitions_paid", "shares_issued_proceeds", "special_distributions", "disposals_received")] == ["read", "none", "none", "none"]
    assert set(ce["stamps"]) == {"shares_issued_proceeds_not_filed_taken_as_0", "special_distributions_not_filed_taken_as_0", "disposals_received_not_filed_taken_as_0",
                                 "shares_outstanding_at_interim_not_found_base_count_kept"}
    assert ce["excess_cash_after"] == pytest.approx(4.0e6) and ce["shares"]["replaced"] is False and set(ce["stamps"]) <= set(res["decided"]["flags"])


def test_a_read_that_omits_since_base_year_with_an_interim_in_the_packet_gets_one_repair_turn(tmp_path, monkeypatch):
    res, b, bar, sent = ev_run(tmp_path, monkeypatch, [reply(), reply(since_base_year=since(**FULL))])
    assert res["status"] == "ok" and res["checked_attempt"] == 2 and len(sent) == 2
    assert "since_base_year is null, but the evidence holds an interim report for the period ended 2026-06-30" in sent[1][3]["content"]
    assert ce_of(res)["excess_cash_after"] == pytest.approx(3.4e6)
    res2 = ev_run(tmp_path, monkeypatch, [reply(), reply(since_base_year=None)])[0]
    assert res2["status"] == "no_call" and res2["reason"] == "decision_invalid" and "since_base_year is null" in res2["detail"]


def test_a_six_k_interim_item_counts_as_an_interim_and_a_filing_before_the_base_year_end_does_not(tmp_path, monkeypatch):
    six = [dict(PKQ["evidence"][3], fact_id="F3", kind="six_k_interim", form="6-K")]
    assert D.interim_in_packet(dict(PK, evidence=PK["evidence"][:3] + six), "2025-12-31") == "2026-06-30"
    assert D.interim_in_packet(dict(PK, evidence=PK["evidence"][:3] + [dict(six[0], period="2025-09-30", form="10-Q", kind="quarterly_section")]), "2025-12-31") is None
    assert D.interim_in_packet(PK, "2025-12-31") is None
    res = ev_run(tmp_path, monkeypatch, [reply(), reply(since_base_year=since())], pk=dict(PK, evidence=PK["evidence"][:3] + six))[0]
    assert res["status"] == "ok" and res["checked_attempt"] == 2


def test_null_since_base_year_is_allowed_where_the_packet_holds_no_interim_and_the_value_is_v2s(tmp_path, monkeypatch):
    plain, b, bar, sent = ev_run(tmp_path, monkeypatch, [reply()], pk=PK)
    assert plain["status"] == "ok" and plain["checked_attempt"] == 1 and len(sent) == 1
    a = plain["decided"]["adjustments"]
    assert a["capital_events"] is None and a["stamps"] == [] and a["excess_cash_after"] == a["excess_cash_before"]
    assert plain["values"]["base"] == D.value_inputs(b, C.R, reply()["inputs"])[0] and plain["decided"]["flags"] == ["quotes_verified: 7 of 7"]
    explicit = ev_run(tmp_path, monkeypatch, [reply(since_base_year=None)], pk=PK)[0]
    assert explicit["values"] == plain["values"] and explicit["decided"]["adjustments"] == a
    # a name with a filed 10-Q but no interim item in the packet takes the events from the XBRL alone
    res = ev_run(tmp_path, monkeypatch, [reply()], code=xb(XB_ALL, shares=10.0e6), pk=PK)[0]
    assert res["status"] == "ok" and ce_of(res)["excess_cash_after"] == pytest.approx(7.0e6 - 3.0e6 - 0.5e6 + 0.1e6 + 0.2e6)


def test_code_wins_and_a_disagreement_over_2_percent_is_flagged(tmp_path, monkeypatch):
    sby = since(acquisitions_paid=(3.1, "millions", "Cash paid for acquisitions was $3.1 million"), buybacks_paid=(500, "thousands"), shares_outstanding=(10_500_000, "units"))
    res, b, *_ = ev_run(tmp_path, monkeypatch, [reply(since_base_year=sby)], code=xb({"acquisitions_paid": 3.2e6, "buybacks_paid": 0.5e6}, shares=10_500_000.0))
    ce = ce_of(res)
    # 3.1 against 3.2 is 3.1% of the xbrl figure and smaller: flagged, and the figure used is the xbrl one; 500 thousand against 500 thousand: no flag
    assert ce["figures"]["acquisitions_paid"]["amount"] == 3.2e6 and ce["figures"]["acquisitions_paid"]["read_amount"] == pytest.approx(3.1e6)
    assert ce["flags"][0] == "capital_event_read_differs_from_xbrl: acquisitions_paid xbrl 3,200,000, read 3,100,000" and not any("buybacks_paid" in x for x in ce["flags"])
    assert not any("shares_outstanding" in x for x in ce["flags"]) and ce["flags"][0] in res["decided"]["flags"]
    tol = ce_of(ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(acquisitions_paid=(3.0, "millions"), shares_outstanding=(10_500_000, "units")))],
                       code=xb({"acquisitions_paid": 2.95e6}))[0])
    assert not any(x.startswith("capital_event_read_differs") for x in tol["flags"])                         # 1.7%: inside the 2%
    sh = ce_of(ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(shares_outstanding=(10_500_000, "units")))], code=xb({}, shares=10_000_000.0))[0])
    assert any(x.startswith("capital_event_read_differs_from_xbrl: shares_outstanding") for x in sh["flags"]) and sh["shares"]["after"] == 10_000_000.0


def test_a_checked_read_figure_above_the_xbrl_one_is_used(tmp_path, monkeypatch):
    # v3.1: the business-combination tag filed at 0 while the cash-flow statement prints a payment for asset acquisitions; and a read above a nonzero tag
    zero = ce_of(ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(acquisitions_paid=(3.1, "millions", "Cash paid for acquisitions was $3.1 million")))],
                        code=xb({"acquisitions_paid": 0.0}))[0])
    f = zero["figures"]["acquisitions_paid"]
    assert f["source"] == "read" and f["amount"] == pytest.approx(3.1e6) and f["xbrl_amount"] == 0.0 and f["read_above_xbrl"] is True
    assert zero["flags"][0] == "capital_event_read_differs_from_xbrl: acquisitions_paid xbrl 0, read 3,100,000"
    above = ce_of(ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(acquisitions_paid=(3.1, "millions", "Cash paid for acquisitions was $3.1 million")))],
                         code=xb({"acquisitions_paid": 3.0e6}))[0])
    assert above["figures"]["acquisitions_paid"]["source"] == "read" and above["figures"]["acquisitions_paid"]["amount"] == pytest.approx(3.1e6)
    assert above["excess_cash_after"] == pytest.approx(above["excess_cash_before"] - 3.1e6)


def test_with_the_xbrl_there_a_read_figure_that_fails_its_check_is_dropped_not_repaired(tmp_path, monkeypatch):
    # v3.1: a quote whose digits are not in the filing; with the 10-Q's XBRL the run is ok in one turn, XBRL used, the drop stamped
    bad = since(acquisitions_paid=(9.9, "millions", "Cash paid for acquisitions was $3.1 million"))
    res, *_rest, sent = ev_run(tmp_path, monkeypatch, [reply(since_base_year=bad)], code=xb({"acquisitions_paid": 3.0e6}))
    ce = ce_of(res)
    assert res["status"] == "ok" and len(sent) == 1 and ce["figures"]["acquisitions_paid"] == dict(ce["figures"]["acquisitions_paid"], source="xbrl", amount=3.0e6)
    assert "acquisitions_paid_read_figure_failed_its_check_dropped" in ce["stamps"]
    # with no XBRL the same figure is a problem: a repair turn, and with no good reply, no value
    res2 = ev_run(tmp_path, monkeypatch, [reply(since_base_year=bad)] * 2, code={"found": False, "absent": "no 10-Q of year 1 effective at T"})[0]
    assert res2["status"] == "no_call" and "since_base_year.acquisitions_paid" in res2["detail"]


def test_a_cover_page_with_a_count_per_class_keeps_the_base_share_count(tmp_path, monkeypatch):
    code = dict(xb({}), shares_outstanding=None, shares_absent="the cover page of 0001-26-000002 gives 2 different counts (classes of stock): [1.0, 2.0]")
    ce = ce_of(ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(shares_outstanding=(10_500_000, "units")))], code=code)[0])
    assert ce["shares"]["replaced"] is False and ce["shares"]["after"] == ce["shares"]["before"] and "shares_multi_class_base_count_kept" in ce["stamps"]


def test_the_interim_share_count_replaces_the_base_count_only_above_1_percent_and_is_stamped(tmp_path, monkeypatch):
    small = ce_of(ev_run(tmp_path, monkeypatch, [reply()], code=xb({}, shares=10.09e6), pk=PK)[0])
    assert small["shares"]["replaced"] is False and small["shares"]["after"] == 10.0e6 and "shares_from_latest_interim" not in small["stamps"]
    big, b, *_ = ev_run(tmp_path, monkeypatch, [reply()], code=xb({}, shares=10.2e6), pk=PK)
    ce = ce_of(big)
    assert ce["shares"]["replaced"] is True and ce["shares"]["after"] == 10.2e6 and "shares_from_latest_interim" in ce["stamps"]
    assert big["values"]["base"] == pytest.approx(D.value_inputs(hand_base(b, shares=10.2e6), C.R, reply()["inputs"])[0], rel=1e-12) and {k: v for k, v in big["base"].items() if k not in ("capital", "range_key")} == b


def test_a_share_count_change_the_events_do_not_explain_is_flagged_and_one_they_explain_is_not(tmp_path, monkeypatch):
    # price 12.5: 500 thousand bought back less 0.1 million issued is 0.4 million / (12.5 x 0.5 to 12.5 x 2) = 16,000 to 64,000 fewer shares; slack 1% of 10 million
    unexplained = ce_of(ev_run(tmp_path, monkeypatch, [reply()], code=xb(XB_ALL, shares=10.5e6), pk=PK)[0])
    assert any(x.startswith("share_count_change_unexplained: shares 10,000,000 to 10,500,000 (+500,000)") for x in unexplained["flags"])
    assert unexplained["shares"]["price_used"] == 12.5 and unexplained["shares"]["explained_range"] == pytest.approx([-64000.0, -16000.0])
    explained = ce_of(ev_run(tmp_path, monkeypatch, [reply()], code=xb({"buybacks_paid": 5.0e6, "shares_issued_proceeds": 0.1e6}, shares=9.6e6), pk=PK)[0])
    assert explained["shares"]["replaced"] is True and not any(x.startswith("share_count_change_unexplained") for x in explained["flags"])
    no_price = dict(PK, evidence=[PK["evidence"][0], PK["evidence"][1], dict(PK["evidence"][2], text="sector: Industrials\nrank: 3")])
    np_ = ce_of(ev_run(tmp_path, monkeypatch, [reply()], code=xb({}, shares=10.5e6), pk=no_price)[0])
    assert "share_change_not_assessed_no_price" in np_["stamps"] and not any(x.startswith("share_count_change") for x in np_["flags"])


def test_events_summing_to_5_percent_of_the_market_cap_are_flagged(tmp_path, monkeypatch):
    small = ce_of(ev_run(tmp_path, monkeypatch, [reply()], code=xb(XB_ALL, shares=10.0e6), pk=PK)[0])
    assert small["gross_events"] == pytest.approx(3.8e6) and not any(x.startswith("capital_events_over_5pct") for x in small["flags"])      # 2.1% of 180 million
    big = ev_run(tmp_path, monkeypatch, [reply()], code=xb({"acquisitions_paid": 9.0e6}, shares=10.0e6), pk=PK)[0]               # 5.0% exactly
    fl = ce_of(big)["flags"]
    assert fl == ["capital_events_over_5pct_of_market_cap: events sum to 9,000,000, 5.0% of the market cap 180,000,000"] and fl[0] in big["decided"]["flags"]
    assert big["decided"]["adjustments"]["excess_cash_after"] == pytest.approx(-2.0e6) and big["status"] == "ok"     # a purchase above the cash is a debt claim, not a refusal


@pytest.mark.parametrize("label,sby,expect", [
    ("digits not in the quote", since(acquisitions_paid=(3.5, "millions")), "the number 3.5 does not appear in any quote"),
    ("quote not in the item", since(acquisitions_paid=(3.0, "millions", "Cash paid for acquisitions was three million")), "no quote found word for word"),
    ("zero shares", since(shares_outstanding=(0, "units")), "value must be a number above 0"),     # a cash event read as 0 is none (zero_events_as_none)
    ("bad scale", since(acquisitions_paid=(3.0, "lakhs")), "scale must be one of"),
    ("bad date", dict(since(), interim_date="June"), "interim_date must be a date"),
    ("date before the base year", dict(since(), interim_date="2025-06-30"), "is not after the base year"),
    ("not an object", "none", "since_base_year must be null or an object"),
    ("shares not in the quote", since(shares_outstanding=(10_400_000, "units")), "since_base_year.shares_outstanding: the number 10400000"),
])
def test_a_figure_that_fails_its_check_goes_to_the_repair_turn(tmp_path, monkeypatch, label, sby, expect):
    res, b, bar, sent = ev_run(tmp_path, monkeypatch, [reply(since_base_year=sby), reply(since_base_year=since(**FULL))])
    assert res["status"] == "ok" and res["checked_attempt"] == 2, label
    assert expect in sent[1][3]["content"], label


def test_a_cash_event_read_as_0_passes_on_the_first_attempt_as_none(tmp_path, monkeypatch):
    res, b, bar, sent = ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(acquisitions_paid=(0, "millions")))])
    assert res["status"] == "ok" and res["checked_attempt"] == 1 and res["attempts"][0]["zero_events_as_none"] == ["acquisitions_paid"]


def test_a_disposal_is_the_other_sign_and_a_negative_filed_figure_is_stamped_not_clamped(tmp_path, monkeypatch):
    up = ce_of(ev_run(tmp_path, monkeypatch, [reply()], code=xb({"disposals_received": 2.0e6}, shares=10.0e6), pk=PK)[0])
    assert up["excess_cash_after"] == pytest.approx(9.0e6) and up["net_effect_on_excess_cash"] == pytest.approx(2.0e6)
    code = xb({"buybacks_paid": -1.0e6}, shares=10.0e6)
    code["events"]["buybacks_paid"]["stamp"] = "buybacks_paid_negative_as_filed"
    neg = ce_of(ev_run(tmp_path, monkeypatch, [reply()], code=code, pk=PK)[0])
    assert neg["figures"]["buybacks_paid"]["amount"] == -1.0e6 and "buybacks_paid: buybacks_paid_negative_as_filed" in neg["stamps"] and neg["excess_cash_after"] == pytest.approx(8.0e6)


def test_the_events_apply_on_the_same_copy_after_the_cash_not_free_step_and_with_the_one_offs(tmp_path, monkeypatch):
    res, b, *_ = ev_run(tmp_path, monkeypatch, [reply(cash_not_free=cash(), non_operating_recurring=dict(MEDIAN), since_base_year=since(**FULL))], nonop=[1.0e6, 1.05e6, 1.08e6, 1.10e6, 2.28e6],
                        pk=dict(PKQ, evidence=[PKQ["evidence"][0], PKQ["evidence"][1], PKQ["evidence"][2], PKQ["evidence"][3]]))
    a = res["decided"]["adjustments"]
    # 7.0 - 2.5 (cash not free) - 3.0 - 0.5 - 0.4 + 0.1 + 0.2 = 0.9 million; k0 and x0 as in v2 for the cash and the charge; the read's 10.5 million
    # shares after net buybacks is more than the events explain, so the base count stays (v3.1)
    assert res["status"] == "ok" and a["excess_cash_after"] == pytest.approx(0.9e6) and a["capital_events"]["excess_cash_before"] == pytest.approx(4.5e6)
    assert a["k0_after"] == pytest.approx(3.28e6 - 1.0e5 - 1.2e6) and a["x0_after"] == pytest.approx(10.176e6 + 1.3e6 * 0.8)
    hb = hand_base(b, excess_cash=0.9e6, k0=3.28e6 - 1.3e6, x0=10.176e6 + 1.04e6, w=b["w"] + 2.5e6 / b["R0"])
    assert res["values"]["base"] == pytest.approx(D.value_inputs(hb, C.R, reply()["inputs"])[0], rel=1e-12)
    assert "share_count_from_read_unexplained_base_count_kept" in a["stamps"] and "cash_not_free_taken_out_of_excess_cash" in a["stamps"]


def test_the_second_tax_rate_carries_the_events(tmp_path, monkeypatch):
    res, b, *_ = ev_run(tmp_path, monkeypatch, [reply(since_base_year=since(**FULL))], facts=TS.fb_facts())
    tr = res["tax_range"]
    ev = D.resolve_events({"found": False}, D.read_events(res["inputs"], b, {"F3": F3_TEXT}, Q3END)[1], 180e6, 12.5)
    alt_b = D.vrun.alt_tax_base(TS.fb_facts(), b, 180e6)
    alt, _ = D.adjust_base(alt_b, None, 0.0, ev)
    assert tr["status_alt"] == "ok" and tr["values_alt"]["base"] == D.value_inputs(alt, C.R, reply()["inputs"])[0]
    assert alt["excess_cash"] == pytest.approx(alt_b["excess_cash"] - 3.6e6) and alt["shares"] == alt_b["shares"]       # v3.1: the read-only count is unexplained
    assert tr["values_alt"]["base"] != D.value_inputs(alt_b, C.R, reply()["inputs"])[0]


def test_the_report_carries_the_capital_events_of_each_run(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(since_base_year=since(**FULL)), reply(since_base_year=since(**FULL))], pk=PKQ)
    rs = {str(s): D.value(packet, "1", "Industrials", 180e6, family="operating", analysis=AN, seed=s, out_root=tmp_path / "runs", online=False) for s in (1000, 3000)}
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    ce = rep["decided"]["runs"]["1000"]["adjustments"]["capital_events"]
    assert ce["excess_cash_after"] == pytest.approx(3.4e6) and ce["interim_end"] == Q3END
    json.dumps(rep)


def test_the_report_quotes_the_share_count_its_values_are_per(tmp_path, monkeypatch):
    # v3.1: the 10-Q's cover count (9.0 million against the base's 10.0) replaces the base count in the value; the report's filed_shares and equity
    # value are on that count, so the site's conversion to the quoted unit (equity value / quoted shares) is not made on a stale count
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(), reply()], pk=PK)
    monkeypatch.setattr(D, "code_capital_events", lambda *a, **kw: xb({"buybacks_paid": 12.0e6}, shares=9.0e6))
    rs = {str(s): D.value(packet, "1", "Industrials", 180e6, family="operating", analysis=AN, seed=s, out_root=tmp_path / "runs", online=False) for s in (1000, 3000)}
    assert all(D.valued_shares(x) == 9.0e6 and x["base"]["shares"] == b["shares"] != 9.0e6 for x in rs.values())
    rep = Q.report("TEST", "list", "2026-11-18T00:00:00Z", {}, N(packet), rs, "c")
    assert rep["filed_shares"] == 9.0e6 and rep["equity_value"] == pytest.approx(rep["value_per_filed_share"]["base"] * 9.0e6, rel=1e-12)


def test_code_capital_events_reads_the_stored_facts_and_a_store_miss_is_not_found(monkeypatch):
    from datetime import datetime, timezone
    T = datetime(2026, 11, 18, tzinfo=timezone.utc)
    got = {}
    monkeypatch.setattr(D.facts, "fetch", lambda cik, t, online, root=None: got.update(cik=cik, online=online) or ({"facts": {}}, {"filings": {"recent": {}}}, {}))
    out = D.code_capital_events("1", T, "2025-12-31")
    assert got == {"cik": "1", "online": False} and out["found"] is False and out["absent"] == "no 10-Q of year 1 effective at T"

    def miss(*a, **k):
        raise D.sec_store.NotInStore("x")
    monkeypatch.setattr(D.facts, "fetch", miss)
    assert D.code_capital_events("1", T, "2025-12-31") == {"fy0": "2025-12-31", "found": False, "absent": "companyfacts_not_stored: NotInStore"}


def test_packet_price_reads_the_screener_row():
    assert D.packet_price(PK) == 12.5 and D.packet_price({"evidence": []}) is None


def test_interim_cash_flow_in_packet():
    """A figure absent because the interim's cash-flow statement is absent is flagged, not taken silently as a zero."""
    ev = lambda kind, period, text, form=None: {"kind": kind, "period": period, "text": text, "form": form}
    with_cf = {"evidence": [ev("six_k_interim", "2026-09-30", "Cash flows from investing activities | (1,000)")]}
    cut = {"evidence": [ev("six_k_interim", "2026-09-30", "Revenue rose; outlook updated")]}
    old = {"evidence": [ev("six_k_interim", "2025-09-30", "Cash flows from investing activities")]}
    assert D.interim_cash_flow_in_packet(with_cf, "2025-12-31")
    assert not D.interim_cash_flow_in_packet(cut, "2025-12-31")
    assert not D.interim_cash_flow_in_packet(old, "2025-12-31")


def test_a_wait_with_both_arms_low_ends_on_the_fallback_arm_once_its_allowance_is_back(monkeypatch):
    left = {"gemini": 0.0, "sonnet": 0.0}
    monkeypatch.setattr(G, "meter", lambda: {k: (left[G.ARM], None) for k in G.FLOORS})
    monkeypatch.setattr(G, "log", lambda msg: None)
    naps = []
    monkeypatch.setattr(G.time, "sleep", lambda s: (naps.append(s), left.update(sonnet=0.5)))      # the fallback's allowance resets during the wait
    try:
        m = G.wait_for_quota("gemini")
        assert G.ARM == "sonnet" and sum(naps) == 1800 and all(v[0] == 0.5 for v in m.values())
    finally:
        G.set_arm("gemini")


def test_a_worker_waiting_for_its_allowance_stands_aside_when_asked(monkeypatch):
    """2026-12-31: a worker at the week's floor would have waited three days, and with it every change of the engine that needs the workers out."""
    hold, naps = [False], []
    monkeypatch.setattr(G, "meter", lambda: {k: (0.0, None) for k in G.FLOORS})
    monkeypatch.setattr(G, "log", lambda msg: None)
    monkeypatch.setattr(G, "formation_hold", lambda: hold[0])
    monkeypatch.setattr(G.time, "sleep", lambda s: (naps.append(s), hold.__setitem__(0, len(naps) == 3)))
    try:
        assert G.wait_for_quota("gemini") == {} and naps == [60, 60, 60]
        left = iter([0.0, 0.5])                                                                             # within a name it waits on: the name is finished first
        monkeypatch.setattr(G, "meter", lambda: dict.fromkeys(G.FLOORS, (next(left), None)))
        monkeypatch.setattr(G, "formation_hold", lambda: True)
        assert G.wait_for_quota() and sum(naps[3:]) == 1800
    finally:
        G.set_arm("gemini")


# ---- the request fits the reader's channel (2026-11-26) -------------------------------------------------------------------------------

def _build(p):
    return [{"role": "system", "content": "S" * 10}, {"role": "user", "content": "E" * 100 + "\nPRIOR\n" + p + "\nTASK"}]


def test_a_request_under_the_limit_or_with_no_limit_is_sent_whole(monkeypatch):
    prior = "- [t1] one\n- [t2] two"
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", None, raising=False)
    assert D.fitted(_build, prior) == (_build(prior), 0, True)
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", 10_000, raising=False)
    assert D.fitted(_build, prior) == (_build(prior), 0, True)


def test_a_request_over_the_limit_loses_the_last_notes_of_the_prior_read_and_keeps_its_task(monkeypatch):
    notes = [f"- [t{i}] note {i} " + "x" * 50 + "\nits second line" for i in range(10)]
    prior = "\n".join(notes)
    whole = sum(len(m["content"]) for m in _build(prior))
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", whole - 100, raising=False)
    msgs, cut, fits = D.fitted(_build, prior)
    user = msgs[1]["content"]
    assert fits and 1 <= cut < 10 and sum(len(m["content"]) for m in msgs) <= whole - 100 and user.endswith("\nTASK")
    assert all(n in user for n in notes[:10 - cut]) and not any(n in user for n in notes[10 - cut:]) and D.LEFT_OUT.format(n=cut) in user     # whole notes go, the last ones first


def test_a_request_too_long_even_with_no_note_is_a_no_call_and_is_not_sent(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply()])
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", 500, raising=False)
    res = run(tmp_path, packet)
    assert res["status"] == "no_call" and res["reason"] == "request_too_long" and sent == [] and qwen_site.NO_VALUE["request_too_long"]


def _build_retry(p, rt):
    return _build(p) + ([{"role": "assistant", "content": rt[0]}, {"role": "user", "content": "fix: " + "; ".join(rt[1])}] if rt else [])


def test_a_repair_turn_over_the_limit_loses_the_start_of_the_previous_reply_and_keeps_its_end(monkeypatch):
    prior = "- [t1] one\n- [t2] two"
    prev = "thinking " * 200 + "```json\n{\"inputs\": 1}\n```"
    whole = sum(len(m["content"].encode("utf-8")) for m in _build_retry(prior, (prev, ["bad"])))
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", None, raising=False)
    assert D.fitted_retry(_build_retry, prior, (prev, ["bad"]))[0] == _build_retry(prior, (prev, ["bad"]))
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", whole - 500, raising=False)
    msgs, cut, fits = D.fitted_retry(_build_retry, prior, (prev, ["bad"]))
    kept = msgs[2]["content"]
    assert fits and sum(len(m["content"].encode("utf-8")) for m in msgs) <= whole - 500
    assert kept.startswith(D.PREV_CUT) and kept.endswith("```json\n{\"inputs\": 1}\n```") and len(kept) < len(prev)
    assert msgs[3]["content"] == "fix: bad" and msgs[1]["content"].endswith("\nTASK")
    first = sum(len(m["content"].encode("utf-8")) for m in _build(prior))
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", first - 50, raising=False)      # too long with no note and no previous reply
    assert D.fitted_retry(_build_retry, prior, (prev, ["bad"]))[2] is False


def test_a_second_seed_whose_repair_turn_is_long_still_gets_its_value(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, ["no json here " * 2000, reply()])
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", None, raising=False)
    res = run(tmp_path, packet)
    assert res["status"] == "ok" and len(sent) == 2
    size1 = sum(len(m["content"].encode("utf-8")) for m in sent[0])
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, ["no json here " * 2000, reply()])
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", size1 + 1000, raising=False)    # the first request fits; the whole first reply would not
    res = run(tmp_path, packet, seed=3000)
    assert res["status"] == "ok" and sent[1][2]["content"].startswith(D.PREV_CUT)


def test_the_notes_left_out_are_recorded_on_the_attempt(tmp_path, monkeypatch):
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(), reply()])
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", None, raising=False)
    res = run(tmp_path, packet)
    assert res["status"] == "ok" and "prior_notes_left_out" not in res["attempts"][0]
    full = sum(len(m["content"].encode("utf-8")) for m in sent[0])
    monkeypatch.setattr(runner, "PROMPT_BYTE_LIMIT", full - 1, raising=False)
    res = run(tmp_path, packet, seed=3000)
    assert res["status"] == "ok" and res["attempts"][0]["prior_notes_left_out"] == 1 and D.LEFT_OUT.format(n=1) in sent[1][1]["content"]


# ---- a base year with no earnings base is not refused before the read (2026-11-27) ----------------------------------------------------

def test_the_base_refuses_a_year_with_no_earnings_base_unless_deferred_and_then_stamps_it():
    f = dict(C.facts(), eps_diluted=C.series([1.0] * 5))
    pt = [dict(v) for v in f["pretax_income"]["values"]]
    newest = max(pt, key=lambda v: v["end"])
    newest["value"] = -abs(newest["value"])                     # the base year alone lost money: the tax rate is still measured on the others
    f["pretax_income"] = dict(f["pretax_income"], values=pt)
    with pytest.raises(desk.DeskRefusal) as e:
        inputs.base(f, market_cap=180e6, bill_rate=0.04)
    assert e.value.code == "e0_not_positive"
    b = inputs.base(f, market_cap=180e6, bill_rate=0.04, defer_e0=True)
    assert inputs.E0_DEFERRED in b["stamps"] and not b["x0"] > 0 and inputs.E0_PRETAX_POSITIVE not in b["stamps"]
    ok = inputs.base(dict(C.facts(), eps_diluted=C.series([1.0] * 5)), market_cap=180e6, bill_rate=0.04)
    assert inputs.E0_DEFERRED not in inputs.base(dict(C.facts(), eps_diluted=C.series([1.0] * 5)), market_cap=180e6, bill_rate=0.04, defer_e0=True)["stamps"]
    same = inputs.base(dict(C.facts(), eps_diluted=C.series([1.0] * 5)), market_cap=180e6, bill_rate=0.04, defer_e0=True)
    assert same.pop("options") == {"defer_e0": True} and ok == same and "options" not in ok           # a positive base is the same either way, but for the record of the option


def test_the_decided_method_asks_for_the_deferred_base_and_values_it_on_the_reads_long_run_return(tmp_path, monkeypatch):
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [reply(), reply()])
    res = run(tmp_path, packet)
    assert res["status"] == "ok" and prepared[0]["defer_e0"] is True and inputs.E0_DEFERRED not in " ".join(res["decided"]["flags"])
    b["stamps"].append(inputs.E0_DEFERRED)
    b["x0"], b["m0"], b["ronic0"] = -1.0, -0.001, -0.05
    res2 = run(tmp_path, packet, seed=3000)
    assert res2["status"] == "ok" and inputs.E0_DEFERRED in res2["decided"]["flags"]
    long_run = reply()["inputs"]["return_on_new_investment_long_run"]
    assert D.value_inputs(dict(b, stub_days=0), C.R, reply()["inputs"])[1] == D.value_inputs(dict(b, stub_days=0, ronic0=long_run, stamps=[]), C.R, reply()["inputs"])[1]
    with pytest.raises(desk.DeskRefusal):
        D.value_inputs(dict(b, stub_days=0, stamps=[]), C.R, reply()["inputs"])          # without the stamp a return at or below zero is refused, as before
    with pytest.raises(desk.DeskRefusal) as e:                                           # a filed pretax profit: the adjustments must give an earnings base
        D.adjust_base(dict(b, stamps=[inputs.E0_DEFERRED, inputs.E0_PRETAX_POSITIVE]), None, 0.0)
    assert e.value.code == "e0_not_positive" and D.adjust_base(b, None, 0.0)[0]["x0"] == -1.0


# ---- the decided method's base: a missing operating-income series is derived, the share scale is proven at a wider band (2026-11-27) ----

def _f(**over):
    return {**C.facts(), "eps_diluted": C.series([1.0] * 5), **over}


def test_decided_changes_nothing_for_a_company_that_files_everything():
    plain = inputs.base(_f(), market_cap=180e6, bill_rate=0.04)
    dec = inputs.base(_f(), market_cap=180e6, bill_rate=0.04, decided=True)
    # DA1 (2026-12-08): the decided method chooses its plant rule by inputs.plant_rule, so its depreciation fields and da_ stamps may
    # differ; everything else is unchanged. v3.7 (G1, G3-G5): the decided base also carries the minority share, the preferred record, the weighted
    # count and the cash detail, and stamps whether the year-end count was checked; v3.8 (G2): the non-operating history and its stamps; v3.8.6: the base year's dilution
    def strip(x):
        x = {k: v for k, v in x.items() if k not in ("k0_nci", "preferred", "shares_weighted", "cash_detail", "nonop", "dilution0", "short_lived")}
        return dict(x, ppe=None, da_rule=None, stamps=[s for s in x["stamps"] if not s.startswith(("da_", "shares_year_end_", "nonop_history_", "spending_beyond_plant"))])
    assert dec.pop("options") == {"decided": True} and dec.pop("amort_no_saving") == inputs.NO_SAVING_USUAL and plain.pop("amort_no_saving") == 0.0      # v39
    assert dec.pop("debt_end_to_average") == 1.0 and strip(dec) == strip(plain)                 # v41


def test_a_stale_operating_income_tag_is_refused_unless_decided_which_derives_it_for_every_year():
    f = _f()
    f["operating_income"] = dict(f["operating_income"], values=f["operating_income"]["values"][:-1])       # the tag stops a year before the base year
    f["_stale"] = {"operating_income": f["operating_income"]["values"][-1]["end"]}
    with pytest.raises(desk.DeskRefusal) as e:
        inputs.base(f, market_cap=180e6, bill_rate=0.04)
    assert e.value.code == "facts_stale"
    b = inputs.base(f, market_cap=180e6, bill_rate=0.04, decided=True)
    assert {"oi_from_pretax_plus_interest", "operating_income_tag_stale_not_used"} <= set(b["stamps"]) and b["oi0"] == 13000000.0 + 1000000.0
    assert len(b["record"]["op_margin"]) == 5                                              # every pooled year, on the one derived basis


def test_with_no_operating_income_tag_and_no_interest_line_cash_interest_stands_in_for_every_year_only_when_decided():
    paid = C.series([900000.0] * 5)
    f = _f(interest_paid=dict(paid, values=[dict(v, tag="InterestPaidNet") for v in paid["values"]]))
    del f["operating_income"]
    f["interest_expense"] = dict(f["interest_expense"], values=[])                           # no gross interest line in any year
    before = inputs.base(f, market_cap=180e6, bill_rate=0.04)                              # as before: the base year alone gets the stand-in
    assert len(before["record"]["op_margin"]) == 1
    with pytest.raises(desk.DeskRefusal) as e:                                             # and one margin is too few for the record (vrun.prepare)
        forecast.record_bar(before["record"]["op_margin"])
    assert e.value.code == "history_short"
    b = inputs.base(f, market_cap=180e6, bill_rate=0.04, decided=True)
    assert "oi_interest_from_cash_interest_paid" in b["stamps"] and "oi_record_years_from_cash_interest_paid:4" in b["stamps"]
    assert len(b["record"]["op_margin"]) == 5 and b["oi0"] == 13000000.0 + 900000.0


@pytest.mark.parametrize("eps,ok", [(1.0, None), (0.85, "+18%"), (1.25, "-20%"), (0.6, False), (1.7, False)])
def test_the_share_scale_is_proven_within_a_factor_of_one_and_a_half_only_when_decided(eps, ok):
    f = _f(eps_diluted=C.series([eps] * 5))                                                # net income per share is 1.00
    if eps != 1.0:
        with pytest.raises(desk.DeskRefusal) as e:
            inputs.base(f, market_cap=180e6, bill_rate=0.04)
        assert e.value.code == "shares_scale_unverified"
    if ok is False:
        with pytest.raises(desk.DeskRefusal):
            inputs.base(f, market_cap=180e6, bill_rate=0.04, decided=True)
        return
    b = inputs.base(f, market_cap=180e6, bill_rate=0.04, decided=True)
    gaps = [x for x in b["stamps"] if x.startswith(inputs.SCALE_GAP_PREFIX)]
    assert b["shares"] == 10000000.0 and gaps == ([] if ok is None else [inputs.SCALE_GAP_PREFIX + ok])


def test_the_decided_method_prepares_with_both_options_and_the_second_tax_base_keeps_them(tmp_path, monkeypatch):
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [reply()])
    run(tmp_path, packet)
    assert prepared[0]["defer_e0"] is True and prepared[0]["decided"] is True
    seen = {}
    monkeypatch.setattr(D.vrun.inputs, "base", lambda f, **k: seen.update(k) or dict(b))
    D.vrun.alt_tax_base({}, dict(b, tax_fallback={"rate_alt": 0.25}, options={"defer_e0": True, "decided": True}), 180e6)
    assert seen["defer_e0"] is True and seen["decided"] is True and seen["tau_override"] == 0.25


# ---- a news re-read: the valuation is shown the press reports and why the stock is read again (operator 2026-11-28) ----

N_TEXT = "Alpha Corp said its chief executive and founder will step down at once. The board has no successor."
CAUSE = ["2026-11-17: The founder and chief executive resigned with no successor named. (press report: Alpha founder quits)"]


def news_packet(tmp_path, **over):
    pk = copy.deepcopy(PK)
    pk["evidence"].append({"fact_id": "N1", "kind": "news", "title": "Alpha founder quits", "form": None, "period": None,
                           "effective_at": "2026-11-17T12:00:00Z", "source": {"label": "secondary", "publisher": "wire", "url": "https://news.example/a"},
                           "text": N_TEXT})
    pk.update(over)
    f = tmp_path / "packet_news.json"
    f.write_text(json.dumps(pk), encoding="utf-8")
    return {"packet": str(f), "cause": CAUSE}


def test_without_news_the_request_and_the_record_are_as_before(tmp_path, monkeypatch):
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [reply()])
    res = run(tmp_path, packet)
    assert "WHY THIS RE-READ" not in sent[0][1]["content"] and "news" not in res["decided"] and D.messages(PK, "REC", "p") == D.messages(PK, "REC", "p", note=None)


def test_a_news_re_read_is_shown_the_press_reports_and_the_cause_and_may_quote_a_report(tmp_path, monkeypatch):
    news = news_packet(tmp_path)
    r = reply()
    r["reasons"]["rev_growth"] = {"why": "A press report says the founder left with no successor, so growth is set lower.",
                                  "quotes": [{"id": "N1", "quote": "chief executive and founder will step down at once"}]}
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [r])
    res = run(tmp_path, packet, news=news)
    u = sent[0][1]["content"]
    assert res["status"] == "ok" and N_TEXT in u and "WHY THIS RE-READ (written by code)" in u and CAUSE[0] in u
    assert u.index("PRIOR READ") < u.index("WHY THIS RE-READ") < u.index("BASE RATES")
    assert "are press reports, not company filings" in u and "A fall or a rise in the share price is not by itself a reason to change an input." in u
    n = res["decided"]["news"]
    assert n == {"version": D.NEWS_VERSION, "items": ["N1"], "cited": ["N1"], "inputs": ["rev_growth"], "cause": CAUSE, "left_out_for_length": []}
    assert "press_reports_cited: N1 for rev_growth" in res["decided"]["flags"]
    assert res["decided"]["reasons"]["rev_growth"]["quotes"] == [{"id": "N1", "quote": "chief executive and founder will step down at once"}]
    assert {k: v for k, v in res["base"].items() if k not in ("capital", "range_key")} == b and len(prepared) == 1                                  # every figure of the base is the SEC packet's


def test_a_quote_that_is_not_in_the_press_report_fails_as_any_other_and_an_uncited_report_is_recorded_as_such(tmp_path, monkeypatch):
    news = news_packet(tmp_path)
    bad = reply()
    bad["reasons"]["rev_growth"] = {"why": "w", "quotes": [{"id": "N1", "quote": "words the report does not hold"}]}
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [bad, reply()])
    res = run(tmp_path, packet, news=news)
    assert res["attempts"][0]["problems"] == ["reasons.rev_growth has no quote found word for word in the item it cites"] and res["status"] == "ok"
    assert res["decided"]["news"]["cited"] == [] and res["decided"]["news"]["inputs"] == [] and res["decided"]["news"]["items"] == ["N1"]
    assert not [f for f in res["decided"]["flags"] if f.startswith("press_reports_cited")]


def test_a_news_packet_of_another_stock_or_time_is_refused_without_a_call(tmp_path, monkeypatch):
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [reply()])
    for over in ({"ticker": "OTHER"}, {"decision_time_utc": "2026-11-19T00:00:00Z"}):
        res = run(tmp_path, packet, news=news_packet(tmp_path, **over))
        assert (res["status"], res["reason"]) == ("no_call", "news_packet_mismatch") and sent == []


def test_the_news_note_is_pinned():
    """What a news re-read's valuation is told is versioned with NEWS_VERSION: re-pin this hash and move the version together."""
    assert D.NEWS_VERSION == "decided.news.v1 2026-11-28"
    assert hashlib.sha256(D.news_note(["x"]).encode()).hexdigest() == "3e3515eb868f3a9018f1ab676f5d4ef7675e6a1f6a092f6ec87f7075a5b42c30"


def test_the_news_re_reads_have_room_at_half_sonnets_weekly_allowance_or_with_a_reader_paid_by_the_token(monkeypatch):
    left = {"gemini-weekly": 0.30, "gemini-5h": 0.90, "claude-weekly": 0.10, "claude-5h": 0.60}
    asked = []
    monkeypatch.setattr(G, "meter", lambda: asked.append(G.ARM) or {k: (left[k], None) for k in left})
    monkeypatch.setattr(G, "daily_arm", lambda today=None: "sonnet")
    try:
        G.set_arm("sonnet")
        assert not G.news_arm_has_room() and asked == ["sonnet"]                        # what Gemini has left is no room: it is the reviewer's (2026-12-29)
        G.set_arm("gemini")
        left["claude-weekly"] = 0.50
        asked.clear()
        assert G.news_arm_has_room() and asked == ["sonnet"] and G.ARM == "gemini" and G.LOCK.name == "worker.lock"      # the arm is left as it was
        left["claude-weekly"] = 0.49
        assert not G.news_arm_has_room()
        left.update({"claude-weekly": 0.80, "claude-5h": 0.05})
        assert not G.news_arm_has_room()

        def broken():
            raise OSError("meter not read")
        monkeypatch.setattr(G, "meter", broken)
        assert not G.news_arm_has_room() and G.ARM == "gemini"               # a meter that cannot be read is never room
        monkeypatch.setattr(G, "daily_arm", lambda today=None: "glm")
        assert G.news_arm_has_room() and G.ARM == "gemini"                   # paid by the token: no allowance to pace on
        assert (G.NEWS_ARM, G.NEWS_ARM_WEEKLY_FLOOR) == ("sonnet", 0.50)
    finally:
        G.set_arm("gemini")


def test_a_news_re_read_too_long_for_the_channel_loses_its_last_press_reports_and_keeps_its_value(tmp_path, monkeypatch):
    news = news_packet(tmp_path)
    pk = json.loads(open(news["packet"], encoding="utf-8").read())
    pk["evidence"].append(dict(pk["evidence"][-1], fact_id="N2", title="A second report", text="Second report. " + "x" * 4000))
    open(news["packet"], "w", encoding="utf-8").write(json.dumps(pk))
    packet, b, bar, sent, prepared = arrange(tmp_path, monkeypatch, [reply(), reply(), reply()])
    whole = run(tmp_path, packet, news=news)
    size = sum(len(m["content"].encode("utf-8")) for m in sent[0])
    assert whole["decided"]["news"]["items"] == ["N1", "N2"] and whole["decided"]["news"]["left_out_for_length"] == []
    del sent[:]
    monkeypatch.setattr(D.runner, "PROMPT_BYTE_LIMIT", size - 2000, raising=False)       # N2 does not fit; N1 does
    res = run(tmp_path, packet, news=news)
    u = sent[0][1]["content"]
    size_one = sum(len(m["content"].encode("utf-8")) for m in sent[0])
    assert res["status"] == "ok" and N_TEXT in u and "Second report." not in u and CAUSE[0] in u
    assert res["decided"]["news"]["items"] == ["N1"] and res["decided"]["news"]["left_out_for_length"] == ["N2"]
    assert "press_reports_left_out_for_length: N2" in res["decided"]["flags"]
    del sent[:]
    monkeypatch.setattr(D.runner, "PROMPT_BYTE_LIMIT", size_one - 50, raising=False)       # neither fits: as without news, the cause kept
    res = run(tmp_path, packet, news=news)
    assert res["status"] == "ok" and N_TEXT not in sent[0][1]["content"] and CAUSE[0] in sent[0][1]["content"]
    assert res["decided"]["news"]["items"] == [] and res["decided"]["news"]["left_out_for_length"] == ["N1", "N2"]


def test_a_stored_reply_is_checked_and_valued_again_without_a_call_and_asked_anew_where_it_no_longer_holds(tmp_path, monkeypatch):
    # 2026-12-23: a change of the arithmetic after the read does not ask for the judgement again
    good = reply()
    packet, b, bar, sent, _ = arrange(tmp_path, monkeypatch, [good, good])
    first = run(tmp_path, packet)
    kept = {"reply": json.dumps(first["inputs"]), "shown": D.seen_by_read(first["base"])}
    assert len(sent) == 1
    again = run(tmp_path / "2", packet, stored=kept)
    assert len(sent) == 1 and again["values"] == first["values"] and again["checked_attempt"] == 0 and again["attempts"][0]["done_reason"] == "stored"
    line = json.loads(json.dumps(first["inputs"]))                                                       # a reason that quotes the record's rate of another day
    line["reasons"]["terminal_growth"]["quotes"] = [{"id": "REC", "quote": "Cost of equity r 0.0123 of another day"}]
    day = run(tmp_path / "4", packet, stored=dict(kept, reply=json.dumps(line), quotes=["Cost of equity r 0.0123 of another day"]))
    assert len(sent) == 1 and day["checked_attempt"] == 0 and day["values"] == first["values"]
    line["reasons"]["terminal_growth"]["quotes"] = [{"id": "P99", "quote": "the plant was sold in August"}]               # a filing that has left the packet since
    left = run(tmp_path / "5", packet, stored=dict(kept, reply=json.dumps(line), gone={"P99": "It was announced that the plant was sold in August."}))
    assert len(sent) == 1 and left["checked_attempt"] == 0 and left["values"] == first["values"]
    other = run(tmp_path / "3", packet, stored=dict(kept, shown=dict(kept["shown"], R0=1.0)))           # the read would be shown other figures
    assert len(sent) == 2 and other["checked_attempt"] == 1
