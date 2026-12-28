"""why_losses.py - WO_NC5: the cloud read says WHY a thin profit record is thin, before the name is valued (operator 2026-11-18).

Asked once per name, only when the valuation base carries `tax_fallback` (no tax rate could be measured), and only by the cloud arms
(gemini_ondemand.analyze). The model picks a cause from MENU and quotes the evidence; code maps the cause to an outcome (valued with a
label, or no call) and checks every quote against the cited evidence item. Nothing under qwen_c/ changes: Qwen's prompts are not touched.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from datetime import date  # noqa: E402

from qwen_c import contract, packet as P, runner, sec_store, tasks  # noqa: E402

WHY_LOSSES_VERSION = "why_losses.v2 2026-12-06 loss years"   # v2: the MD&A of each loss year the packet's annual report does not cover; v1 2026-11-18 WO_NC5
UNEXPLAINED = "loss_record_unexplained"
# cause id: (label shown with a valued name, reason of the no call or None when the name is valued)
MENU = {"divested_business": ("the losses came from a business since sold, closed or reported as discontinued", None),
        "one_off_charges": ("the losses came from write-downs, restructuring or other charges that do not recur", None),
        "financing_burden": ("the operations earn a profit before interest; interest or other financing cost made the loss", None),
        "operating_losses": ("the continuing operations themselves lose money", "loss_record_operating"),
        "cannot_tell": ("the filings in the packet do not say", UNEXPLAINED)}

SYSTEM = ("You read one company's filings to find out why its profit record is thin. Answer only from the evidence given in this "
          "conversation. What the evidence does not say is not known.")
QUESTION = """QUESTION. Using only the evidence above, say why the profit record is thin. Choose exactly one cause:
- divested_business: the losses came from a business since sold, closed or reported as discontinued.
- one_off_charges: write-downs, restructuring or other charges that do not recur.
- financing_burden: the operations earn a profit before interest; interest or other financing cost made the loss.
- operating_losses: the continuing operations themselves lose money.
- cannot_tell: the evidence does not say.

Answer only from the evidence given. Quote verbatim: every quote must be copied exactly, character for character, from the item it cites. If the evidence does not say which cause applies, choose cannot_tell; do not guess.

Reply with one JSON object and nothing else: {"cause": "<one id above>", "explanation": "<one or two plain sentences>", "quotes": [{"id": "<evidence item id, for example F2>", "quote": "<exact text copied from that item>"}]}. Give at least one quote."""


# v2 (operator 2026-12-06, "we shouldn't have any technical failure"): the packet holds one annual report, whose MD&A compares its own
# year with the one before. A loss two or more years older was never in front of the reader, so it could only answer cannot_tell (a name
# whose loss came from a 2023 impairment, read from its 2025 report). Each such loss year's own annual report is now read for its MD&A.
LOSS_YEARS_MAX = 2              # the newest uncovered loss years read
LOSS_YEAR_CAP = 20_000          # characters of each one's MD&A
COVERS_DAYS = 400               # an annual report's MD&A covers fiscal years ending this many days before its own period end, or fewer


def get(url):
    return sec_store.get(url, online=True)


def _day(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def loss_year_items(packet, f, fetch=None):
    """(items, notes): evidence items L1, L2, ... (newest first), the MD&A of the annual report of each fiscal year with a pretax loss that the
    packet's own annual report does not cover, LOSS_YEARS_MAX at most; `notes` say what was looked for and not found. An item is in the
    packet's shape, so it renders and its quotes are checked like any other."""
    fetch = fetch or get
    own = [_day(e.get("period")) for e in packet.get("evidence") or [] if e.get("kind") == "annual_section"]
    own = max((d for d in own if d), default=None)
    losses = sorted({e for e, x in ((v["end"], v["value"]) for v in (f.get("pretax_income") or {}).get("values", [])) if x < 0}, reverse=True)
    years = [e for e in losses if _day(e) and not (own and 0 <= (own - _day(e)).days < COVERS_DAYS)][:LOSS_YEARS_MAX]
    if not years:
        return [], []
    try:
        rows = P._filing_rows(json.loads(fetch(f"https://data.sec.gov/submissions/CIK{int(packet['cik']):010d}.json")))
    except Exception as e:  # noqa: BLE001  the list could not be read: the question is asked as before, and says so
        return [], [f"loss_year_reports_not_read: {type(e).__name__}: {str(e)[:120]}"]
    items, notes = [], []
    for end in years:
        row = next((r for r in rows if r["form"] in P.ANNUAL_FORMS and r["report_date"] == end), None)
        if row is None:
            notes.append(f"loss_year_report_not_found: fiscal year ended {end}")
            continue
        sub = []                                                            # the builder's notes on the sections not asked for are not kept
        try:
            got = [e for e in P._sections(packet["cik"], row, fetch, "loss_year_section", sub) if e["name"] == "mdna"]
        except Exception as e:  # noqa: BLE001
            notes.append(f"loss_year_report_not_read: {row['accession']} {type(e).__name__}: {str(e)[:120]}")
            continue
        if not got:
            notes += [n for n in sub if n.startswith("filing_too_large")] or [f"loss_year_mdna_not_found: {row['accession']}"]
        for e in got:
            items.append({**e, "fact_id": f"L{len(items) + 1}", "title": f"{e['title']}, fiscal year ended {end}",
                          "text": P.canonical(P.prefix_text(e["text"], LOSS_YEAR_CAP))})
    return items, notes


def with_items(packet, items):
    return {**packet, "evidence": list(packet.get("evidence") or []) + items}


def pretax_lines(f):
    """The filed pretax income by fiscal year, in the filing's currency, oldest first."""
    vals = sorted(((v["end"], v["value"]) for v in (f.get("pretax_income") or {}).get("values", [])))
    return "FILED PRETAX INCOME BY FISCAL YEAR (the filing's currency):\n" + "\n".join(f"- fiscal year ended {e}: {x:,.0f}" for e, x in vals)


def messages(packet, f, problem=None):
    user = tasks.render_packet(packet) + "\n\n" + pretax_lines(f) + "\n\n" + QUESTION
    if problem:
        user += f"\n\nYour last reply was not accepted: {problem}. Reply again."
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def check(obj, texts):
    """(answer, None) or (None, what was wrong). answer = {"cause", "explanation", "quotes": only the verified ones}."""
    if not isinstance(obj, dict):
        return None, "the reply is not a JSON object"
    cause, why = obj.get("cause"), obj.get("explanation")
    if cause not in MENU:
        return None, f"cause {cause!r} is not one of {', '.join(MENU)}"
    if not isinstance(why, str) or not why.strip():
        return None, "explanation is missing"
    kept, bad = [], []
    for q in obj.get("quotes") if isinstance(obj.get("quotes"), list) else []:
        i, s = (q.get("id"), q.get("quote")) if isinstance(q, dict) else (None, None)
        if isinstance(i, str) and isinstance(s, str) and i in texts and contract.quote_found(s, [texts[i]]):
            kept.append({"id": i, "quote": s})
        else:
            bad.append(str(s)[:80])
    if not kept:
        return None, "no quote was found word for word in the item it cites" + (f" (not found: {'; '.join(bad)})" if bad else " (no quote given)")
    return {"cause": cause, "explanation": why.strip(), "quotes": kept}, None


def kept(report):
    """The answer the stock's last report holds, as ask() returned it, or None: no report, no valid answer, or an answer to an older question."""
    old = (json.loads(report.read_text(encoding="utf-8")).get("loss_record") if report.exists() else None) or {}
    return (old, MENU[old["cause"]][1]) if old.get("version") == WHY_LOSSES_VERSION and old.get("cause") in MENU else None


def ask(packet, f, raw_dir, fetch=None):
    """(loss_record, no-call reason or None). One call, one retry when the reply is not a valid answer; still not valid is `unexplained`
    with the failure recorded. A call that gets no reply raises: that is not an answer (the worker's failure path takes it). v2: the packet
    is given the MD&A of each loss year it does not cover (loss_year_items); the record says which were read (`loss_years_read`) and what
    was not found (`loss_year_notes`)."""
    items, notes = loss_year_items(packet, f, fetch)
    size = lambda pk: sum(len(m["content"].encode("utf-8")) for m in messages(pk, f, "x" * 400))     # noqa: E731  room for a retry's line
    limit = getattr(runner, "PROMPT_BYTE_LIMIT", None)                                            # set by the cloud worker for its reader's channel
    while items and limit and size(with_items(packet, items)) > limit:                              # the oldest year goes first
        notes.append(f"loss_year_left_out_for_length: {items.pop()['title']}")
    packet = with_items(packet, items)
    read = [{"id": e["fact_id"], "form": e["form"], "accession": e["source"]["accession"], "period": e["period"]} for e in items]
    texts, problem, failure = contract.evidence_texts(packet), None, None
    raw_dir.mkdir(parents=True, exist_ok=True)
    for n in (1, 2):
        msgs = messages(packet, f, problem)
        kind, resp, detail = runner.call({"model": runner.MODEL, "stream": False, "messages": msgs}, runner.llm_provider.OLLAMA_URL, runner.TASK_TIMEOUT_S)
        if kind != "reply":
            raise RuntimeError(f"why_losses call failed: {kind}: {detail}")
        content = ((resp or {}).get("message") or {}).get("content")
        obj, perr = runner.parse_reply(content)
        ans, problem = (None, f"not valid JSON: {perr}") if perr else check(obj, texts)
        (raw_dir / f"attempt_{n}.json").write_text(json.dumps({"messages": msgs, "response": content, "problem": problem}, indent=1), encoding="utf-8")
        if ans:
            label, reason = MENU[ans["cause"]]
            return {**ans, "label": label, "version": WHY_LOSSES_VERSION, "loss_years_read": read, "loss_year_notes": notes}, reason
        failure = problem
    return {"cause": None, "label": None, "explanation": None, "quotes": [], "version": WHY_LOSSES_VERSION, "failure": failure,
            "loss_years_read": read, "loss_year_notes": notes}, UNEXPLAINED
