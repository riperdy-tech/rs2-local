"""run.py - one valuation of one company (SPEC_m3q §2; WO_Q5b): filed facts -> the measured base -> the cost of equity -> the filed
record -> the valuation_inputs prompt (v8: menus and sentence IDs) -> the model -> checks v12 -> one repair turn on reply errors ->
result.json and memo.md (F_SPEC_valuation_menu §5).

The model call, the reply parsing and the overflow checks are qwen_c.runner's own (call, parse_reply, reply_problem), so a valuation
fails the way an analysis task fails. Everything the model was told and returned is kept under cache/m3q/runs/<run>/ (raw/), result.json
carries both attempts, the resolved and neutral options, the departures, reverts, stamps, values and every version, and memo.md is
code's text of the last checked attempt. A financial company (a bank, an insurer) takes the financial route (WO_Q6, O3):
inputs.base_financial, the ROE-path task, forecast_fin and checks(route="financial").

    python -m qwen_c.value.run <packet.json> --cik <cik> --sector <MRI sector> --market-cap <USD> [--seed 1000] [--family operating]
"""
import argparse
import json
import time
from datetime import date, timedelta

import rs2_data
from qwen_c import runner
from qwen_c.value import checks, coe, desk, facts, forecast, forecast_fin, inputs, memo, menu, sentences, task

RUNS = runner.ROOT / "cache" / "m3q" / "runs"
REPAIR_SEED_OFFSET = 50000


MAX_STUB_DAYS = 800
THINK = "high"         # 2026-11-11 (operator): the valuation call thinks at the template's maximum (Ollama "high" = xhigh). The
#                        reading tasks keep runner.THINK. Records: commit d9270d4 (2026-08-23, medium stopped reading the pack),
#                        ab_reports/consensus/LEVER2_AB_GEV_SUMMARY.md (2026-09-17, medium did not converge); every valuation
#                        from 2026-10 to this date ran at "medium". Each result records its options.
NUM_PREDICT = 49152    # 2026-11-11 with THINK "high": at "medium" the output was at most 12,808 tokens (median 5,820, 188 calls)
#                        and the prompt at most 43,676; 43.7k + 49.2k stays inside NUM_CTX 98,304. Before: 24,576 (12,288 and
#                        16,384 ran out in thinking at "medium").
WINDOW_MARGIN = 2048   # 2026-11-11, the rule of 230c00d F2 (2026-09-27) brought to this call: every request's num_predict is
MIN_PREDICT = 1024     # min(configured, num_ctx - the estimated prompt - 2,048); under 1,024 the call is not sent. A thinking loop
#                        then ends as a length stop inside the window and gets the one retry, where a turn at the window edge got
#                        an HTTP 500 (two samples of 2026-09-27: PHASE_4_AMENDMENTS). The estimate is runner.CHARS_PER_TOKEN
#                        (ruling 4.2).
ROUTED = ("operating", "commodity")      # ruling 17: every other family not routed below is a named no_call
FINANCIAL = ("financial",)   # WO_Q6: the financial route (O3). mortgage_reit is not routed until a name is covered (CROSS_CHECK_Q3 7)


def prepare(packet, cik, sector, market_cap, *, online, family, root=None, allow_after_T=False, interest_override=None, real_estate=False, defer_e0=False, decided=False):
    """Everything code owns, before any model call: (facts, base, bar, record items, r, coe provenance, fiscal-year ends).
    `family` is required (the census's), never defaulted. Raises DeskRefusal. `interest_override` (WO_NC8): inputs.base's, the operating route only.
    `real_estate` (WO_NC9c, the decided method's real-estate family): family "real_estate" is prepared on the operating route with inputs.base(real_estate=True);
    without the flag that family is refused as every unrouted family is, and the flag with any other family is refused.
    `defer_e0` (the decided method, the operating route): inputs.base's; a base year with no earnings base is stamped, not refused.
    `decided` (the decided method, both routes): inputs.base's and inputs.base_financial's."""
    if real_estate != (family == "real_estate") or (family not in ROUTED + FINANCIAL and not real_estate):
        raise desk.DeskRefusal("family_not_routed", f"family {family!r}: only {ROUTED + FINANCIAL} are valued by this runner")
    T = runner._parse_t(packet["decision_time_utc"])
    f = facts.build(cik, T, online=online, root=root, substitute_revenue=family not in FINANCIAL,
                    substitute_items=family not in FINANCIAL,     # WO_NC1, WO_NC2: the operating route only
                    **({"balance_lines": True} if decided and family not in FINANCIAL else {}))
    if family in FINANCIAL:
        return _prepare_financial(f, T, sector, allow_after_T, decided, ticker=packet.get("ticker"), online=online)
    fy0 = max(v["end"] for v in (f.get("revenue") or {}).get("values", [])) if f.get("revenue") else None
    if fy0 is None:
        raise desk.DeskRefusal("history_short", "no filed revenue")
    bill, bill_src = rs2_data.bill_rate_mean(str(date.fromisoformat(fy0) - timedelta(days=365)), fy0)
    bills = ({e: rs2_data.bill_rate_mean(str(date.fromisoformat(e) - timedelta(days=365)), e)[0]           # G2: each earlier year's cash term at its own rate
              for e in sorted({v["end"] for c in ("revenue", "pretax_income") for v in (f.get(c) or {}).get("values", []) if v["end"] <= fy0})[-2 * inputs.POOL_YEARS:]}
             if decided else None)
    b = inputs.base(f, market_cap=market_cap, bill_rate=bill, interest_override=interest_override, **({"real_estate": True} if real_estate else {}),
                    **({"defer_e0": True} if defer_e0 else {}), **({"decided": True, "bill_history": bills} if decided else {}))
    b["bill_source"] = bill_src
    b["stub_days"] = (T.date() - date.fromisoformat(b["fy0"])).days      # ruling 7: rolled forward from the fiscal-year end to T
    if b["stub_days"] > MAX_STUB_DAYS:                                    # CROSS_CHECK_Q2 N12: refused before any model call
        raise desk.DeskRefusal("base_year_too_old", f"the base fiscal year ended {b['stub_days']} days before T")
    if b.get("oi0") is None:                                              # ruling 24: a data no-call before any model call
        raise desk.DeskRefusal("bridge_unavailable", "operating income for the base year is not filed")
    bar = forecast.record_bar(b["record"]["op_margin"])
    record = forecast.record_items(f)
    r, prov = coe.cost_of_equity(sector, T, allow_after_T=allow_after_T,
                                 **({"ticker": packet["ticker"], "online": online, "sic": f.get("_sic")} if decided and packet.get("ticker") else {}))    # B1: the decided method's own beta
    b["g_anchor"] = prov["g_anchor"]                                      # N7: the long-run growth anchor the checks annotate against
    if decided:
        b["mid_year"] = True                                              # operator 2026-12-23: desk.roll_years
    fy_ends = [v["end"] for v in f["revenue"]["values"]]
    return f, b, bar, record, r, prov, fy_ends


def alt_tax_base(f, b, market_cap):
    """WO_NC3: the base of a statutory tax fallback taken at its second rate (b["tax_fallback"]["rate_alt"]): the same facts, market value and
    bill rate, tau replaced, and the fields prepare() adds to b carried over."""
    return base_at_tax(f, b, market_cap, b["tax_fallback"]["rate_alt"])


def base_at_tax(f, b, market_cap, tau):
    """The base `b` at another tax rate: the same facts, market value and bill rate, tau replaced, and the fields prepare() adds to b carried over."""
    a = inputs.base(f, market_cap=market_cap, bill_rate=b["bill_rate"], tau_override=tau,
                    interest_override=(b.get("interest_from_filing") or {}).get("value"),      # WO_NC8: the same interest at the second rate
                    **({"real_estate": True} if b.get("real_estate") else {}), **(b.get("options") or {}))
    a.update({k: b[k] for k in ("bill_source", "stub_days", "g_anchor", "mid_year") if k in b})
    return a


def _tax_range(f, b, market_cap, reply, ids, bar, r, fy_ends, values):
    """WO_NC3: the same checked reply valued at the second rate of a statutory tax fallback. The first result is never touched: a refusal or an
    error here leaves values_alt None with status_alt saying why."""
    tr = {"rate": b["tax_fallback"]["rate"], "rate_alt": b["tax_fallback"]["rate_alt"], "values": values, "values_alt": None, "status_alt": None}
    if reply is None:
        return dict(tr, status_alt="no_checked_attempt")
    try:
        res = checks.check(reply, ids, alt_tax_base(f, b, market_cap), bar, r, fy_ends, route="operating")
    except desk.DeskRefusal as e:
        return dict(tr, status_alt=f"no_call: {e.code}: {e}")
    except AssertionError as e:                                       # N11: an engine defect is recorded, never a crash
        return dict(tr, status_alt=f"engine_defect: {e}")
    detail = f": {res.get('reason')}: {res.get('detail')}" if res["status"] == "no_call" else ""
    return dict(tr, values_alt=res["values"] if str(res["status"]).startswith("ok") else None, status_alt=f"{res['status']}{detail}")


def _prepare_financial(f, T, sector, allow_after_T, decided=False, ticker=None, online=False):
    """prepare() for the financial route: no market value, bill rate or operating bridge is needed."""
    b = inputs.base_financial(f, **({"decided": True} if decided else {}))
    b["stub_days"] = (T.date() - date.fromisoformat(b["fy0"])).days
    if b["stub_days"] > MAX_STUB_DAYS:
        raise desk.DeskRefusal("base_year_too_old", f"the base fiscal year ended {b['stub_days']} days before T")
    bar = forecast_fin.record_bar(b["record"]["roe"])
    record = forecast_fin.record_items(f, b)
    r, prov = coe.cost_of_equity(sector, T, allow_after_T=allow_after_T, **({"ticker": ticker, "online": online, "sic": f.get("_sic")} if decided and ticker else {}))   # B1
    b["g_anchor"] = prov["g_anchor"]
    if decided:
        b["mid_year"] = True
    fy_ends = sorted(b["record"]["common_equity"])                       # Q3c-8: the chained year-ends, not every instant
    return f, b, bar, record, r, prov, fy_ends


def _one_call(msgs, seed, opts, url):
    """(outcome, object or None, detail, response, seconds, the num_predict sent)."""
    prompt = runner.ollama_raw.render_prompt(runner.ollama_raw.template_messages(msgs), None, opts["think"])
    cap = min(opts["num_predict"], int(opts["num_ctx"] - len(prompt) / runner.CHARS_PER_TOKEN - WINDOW_MARGIN))
    if cap < MIN_PREDICT:
        return "context_overflow", None, (f"preflight: {len(prompt)} prompt characters / {runner.CHARS_PER_TOKEN} leave {cap} output "
                                          f"tokens inside num_ctx {opts['num_ctx']} less {WINDOW_MARGIN}: not sent"), None, 0.0, cap
    body = {"model": runner.MODEL, "stream": False, "think": opts["think"], "messages": msgs,
            "options": {"num_ctx": opts["num_ctx"], "num_predict": cap, "seed": seed,
                        **({"temperature": opts["temperature"]} if opts.get("temperature") is not None else {})}}
    t0 = time.monotonic()
    kind, resp, detail = runner.call(body, url, runner.TASK_TIMEOUT_S)
    secs = round(time.monotonic() - t0, 3)
    if kind == "reply":
        kind, detail = runner.reply_problem(resp, opts["num_ctx"]) or (kind, detail)
    if kind != "reply":
        return kind, None, detail, resp, secs, cap
    obj, perr = runner.parse_reply(((resp or {}).get("message") or {}).get("content"))
    if perr is not None and (resp or {}).get("done_reason") == "length":
        perr += f"; done_reason is length: the reply was cut at num_predict {cap}"
    return ("reply" if perr is None else "malformed"), obj, perr, resp, secs, cap


def value(packet_path, cik, sector, market_cap, *, family, url=None, seed=runner.SEED_BASE, online=True, root=None, out_root=RUNS,
          allow_after_T=False, opts=None, temperature=None, interest_override=None):
    packet, src = runner.load_packet(packet_path)
    opts = dict(opts or {"num_ctx": runner.NUM_CTX, "num_predict": NUM_PREDICT, "think": THINK})
    if temperature is not None:                                       # the decoding check (2026-11-10): overrides the Modelfile's 0.6
        opts["temperature"] = temperature
    url = url or runner.llm_provider.OLLAMA_URL
    run_dir = out_root / f"{packet['ticker']}_{runner.t_compact(packet['decision_time_utc'])}_{runner.sha256_bytes(src)[:12]}_{seed}"
    if temperature is not None:
        run_dir = run_dir.with_name(f"{run_dir.name}_t{temperature:g}")
    (run_dir / "raw").mkdir(parents=True, exist_ok=True)
    result = {"ticker": packet["ticker"], "T": packet["decision_time_utc"], "packet_sha256": runner.sha256_bytes(src), "seed": seed,
              "versions": {"desk": desk.DESK_VERSION, "facts": facts.FACTS_VERSION, "inputs": inputs.INPUTS_VERSION,
                           "forecast": forecast.FORECAST_VERSION, "checks": checks.CHECKS_VERSION, "coe": coe.COE_VERSION,
                           "prompt": task.VALUATION_PROMPT_FIN_VERSION if family in FINANCIAL else task.VALUATION_PROMPT_VERSION,
                           "forecast_fin": forecast_fin.FORECAST_FIN_VERSION, "sentences": sentences.SENTENCES_VERSION,
                           "menu": menu.MENU_VERSION, "memo": memo.MEMO_VERSION, "contract": runner.contract.CONTRACT,
                           "model": runner.MODEL, "git": runner.git_state()},
              "authority": "diagnostic_only", "temperature": temperature,       # None: the Modelfile's sampling
              "options": {k: opts[k] for k in ("num_ctx", "num_predict", "think")}}
    try:
        if any(e.get("kind") == "news" for e in packet.get("evidence") or []):          # 2026-11-11 (WO_HM2b, SPEC_holdings_monitor_v2 s4): filings only
            raise desk.DeskRefusal("news_items_not_valued", "the packet holds news items; the valuation reads filings only")
        f, b, bar, record, r, prov, fy_ends = prepare(packet, cik, sector, market_cap, online=online, root=root,
                                                      allow_after_T=allow_after_T, family=family, interest_override=interest_override)
    except desk.DeskRefusal as e:
        result.update(status="no_call", reason=e.code, detail=str(e))
        return _write(run_dir, result)
    fact_stamps = {c: sorted({v["stamp"] for v in d["values"] if v.get("stamp")}) for c, d in f.items()
                   if not c.startswith("_") and any(v.get("stamp") for v in d["values"])}
    result.update(family=family, base=b, bar=bar, cost_of_equity=r, coe=prov, facts_provenance=f.get("_provenance"),
                  stamps=b["stamps"] + prov.get("stamps", []), fact_stamps=fact_stamps)            # N16
    ids = task.evidence_ids(packet, record, b, bar, r, prov)             # every sentence, statement, [Y] item and [V0] the reply may cite
    retry, attempts, res = None, [], None
    for n, s in enumerate((seed, seed + REPAIR_SEED_OFFSET), 1):
        msgs = task.messages(packet, record, b, bar, r, prov, retry=retry)
        outcome, obj, detail, resp, secs, cap = _one_call(msgs, s, opts, url)
        runner._write_json(run_dir / "raw" / f"attempt_{n}.json", {"messages": msgs, "response": resp, "outcome": outcome, "detail": detail})
        att = {"attempt": n, "seed": s, "outcome": outcome, "detail": detail, "seconds": secs, "num_predict": cap,
               **{k: (resp or {}).get(k) for k in ("prompt_eval_count", "eval_count", "done_reason")}}
        if outcome == "reply":
            try:
                res = checks.check(obj, ids, b, bar, r, fy_ends, route="financial" if family in FINANCIAL else "operating")
            except AssertionError as e:                                   # N11: an engine defect is recorded, never a crash
                att.update(outcome="engine_defect", detail=str(e))
                attempts.append(att)
                break
            att.update(status=res["status"], inputs=obj, checks={k: v for k, v in res.items() if k != "results"}, values=res["values"])
            attempts.append(att)
            if res["status"] != "reply_invalid" or n == 2:              # only reply errors go back to the model (F_SPEC §4)
                break
            content = ((resp or {}).get("message") or {}).get("content") or ""
            retry = (content, res["errors"])
            continue
        attempts.append(att)
        if outcome == "malformed" and n == 1:
            retry = ((((resp or {}).get("message") or {}).get("content") or ""), [f"not valid JSON: {detail}"])
            continue
        if outcome == "infra_retry" and n == 1:                           # 230c00d F1: a server error gets one retry (the same
            continue                                                      # prompt at the repair seed); a second ends the valuation
        break
    result["attempts"] = attempts                                     # ruling 23: every attempt keeps its inputs, checks and values
    last = attempts[-1]
    result["status"] = last.get("status") or last["outcome"]
    checked = [a for a in attempts if "checks" in a]
    if checked:
        result.update(checks=checked[-1]["checks"], values=checked[-1]["values"], inputs=checked[-1]["inputs"],
                      checked_attempt=checked[-1]["attempt"])
        if result["status"] == "no_call":                                 # the desk refused the Base (a data refusal)
            result.update(reason=result["checks"].get("reason"), detail=result["checks"].get("detail"))
    if b.get("tax_fallback"):                                         # WO_NC3: the value at the second rate rides beside the first, which is unchanged
        result["tax_range"] = _tax_range(f, b, market_cap, checked[-1]["inputs"] if checked else None, ids, bar, r, fy_ends, result.get("values"))
    return _write(run_dir, result)


def _write(run_dir, result):
    """result.json and memo.md (code's text) under the run directory."""
    runner._write_json(run_dir / "result.json", result)
    (run_dir / "memo.md").write_text(memo.render(result), encoding="utf-8")
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("packet")
    ap.add_argument("--cik", required=True)
    ap.add_argument("--sector", required=True)
    ap.add_argument("--market-cap", type=float, required=True)
    ap.add_argument("--seed", type=int, default=runner.SEED_BASE)
    ap.add_argument("--family", required=True, help="the census family; operating, commodity and financial are valued")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--allow-anchor-after-T", action="store_true", help="the E2 regression on consumed dates only")
    ap.add_argument("--temperature", type=float, help="override the Modelfile's sampling temperature (0: greedy; the decoding check)")
    a = ap.parse_args(argv)
    res = value(a.packet, a.cik, a.sector, a.market_cap, seed=a.seed, online=not a.offline, allow_after_T=a.allow_anchor_after_T,
                family=a.family, temperature=a.temperature)
    print(json.dumps({k: res.get(k) for k in ("ticker", "status", "reason", "values")}, default=str))


if __name__ == "__main__":
    main()
