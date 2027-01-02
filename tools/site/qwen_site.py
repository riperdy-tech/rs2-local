"""qwen_site.py - Qwen's per-stock analysis for the site (stockpeak.net): build the bundle, publish it through screener-publish.

    python tools/site/qwen_site.py build      # writes cache/site/qwen_overlay.json and cache/site/qwen_reports/<T>.json
    python tools/site/qwen_site.py publish    # build, then commit and push them into the screener-publish clone

Sources (rs2-state paper_books, read only): the newest formation map (m3o/inputs/formation_<T>.json; each name's Q1 run directory
with analysis.json), the engine ledger (m3o/ledger/actions.jsonl: what the code book and Qwen's book did with the name), and, when the
formation was valued, consensus_<T>.json (the value of record, design revision 2 rule (a)) with the per-seed results it was built from.
On-demand runs (qwen_ondemand.py) are read from cache/site/ondemand/<T>.json and win over the formation when newer.
Operator-excluded names are never published.

Publish follows orchestrate_depth.publish_overlay's invariants: the dedicated screener-publish clone only (origin must be
stock-screener), the shared lock cache/screener_publish.lock, reset to origin/main, every file parsed before staging, no conflict
markers, rebase-and-push that never drops a remote commit, loud on every abort.
"""
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "paper_books"))
import book_paths  # noqa: E402
import paths  # noqa: E402

SCHEMA = "qwen_site_v1"
OUT = ROOT / "cache" / "site"
ONDEMAND = OUT / "ondemand"
LOCK = ROOT / "cache" / "screener_publish.lock"
M3O = book_paths.books() / "m3o"
TASKS = ("business_model", "financial_health", "competitive_position", "growth_thesis", "risks", "thesis_change",
         "unresolved_questions", "material_events")
# plain words for the reasons a value is not computed (the desk's refusal codes)
NO_VALUE = {
    "history_short": "too little filed history (fewer than 3 fiscal years, or no revenue in SEC's company facts)",
    "family_not_routed": "no valuation route for this kind of company yet (real estate, pre-profit biotech)",
    "tax_unavailable": "no usable tax rate in the filings",
    "input_missing": "a required figure is not filed (capex or working capital)",
    "shares_unavailable": "diluted share count not filed",
    "shares_scale_unverified": "share count does not reconcile with filed EPS",
    "kd_out_of_band": "implied borrowing cost outside the allowed range",
    "e0_not_positive": "no positive earnings base",
    "preferred_dividends_unavailable": "preferred stock filed without its dividends",
    "facts_stale": "some filed figures are years older than the latest annual report",
    "base_year_not_latest_annual": "the latest annual report's figures are not in SEC's company facts yet",
    "profitloss_basis_unverified": "net income basis does not reconcile with filed EPS",
    "nci_dominant": "minority interests take too large a share of income",
    "outside_owners_dominant": "outside owners hold far more of its businesses than their share of the profit shows",
    "nci_negative_loss_dominant": "pretax income is negative in most years and dominated by negative non-controlling interest allocations (such as tax-equity structures), so a GAAP residual-earnings valuation is not reliable",
    "stopped_trading": "the shares have stopped trading (taken private, delisted or halted), so there is no market price to compare a value with",
    "coe_unavailable": "cost of equity unavailable for the sector",
    "bridge_unavailable": "operating income for the latest year is not filed under a standard tag",
    "base_year_too_old": "the latest annual report is more than two years old",
    "record_neutral_unavailable": "no usable growth anchor for this company",
    "debt_without_interest": "debt is filed but interest expense is not",
    "preferred_series_incomplete": "preferred stock is not filed for every year needed",
    "loss_record_operating": "the filings show the continuing operations themselves losing money, so no value is given",
    "loss_record_unexplained": "the filings in the packet do not explain why the profit record is thin, so no value is given",
    "mortgage_reit_not_routed": "a mortgage REIT is a lender; this method does not value it yet",     # WO_NC9c
    "decision_invalid": "the cloud read's valuation inputs did not pass the code's checks, even after one repair, so no value is given",     # WO_NC7
    "engine_defect": "our own checks refused the calculated value (a fault of the method, not of the company), so no value is given",
    "request_too_long": "the filings are too long for one request to the reader, so no value is given",
}

# the kinds value_family does not build, in plain words (its SIC notes, and its filed-evidence note for a real estate trust)
NOT_BUILT_KIND = {"reit_or_real_estate": "a real estate company or trust", "real estate investment trust": "a real estate company or trust",
                  "blank_check_shell": "a blank-check shell company", "conglomerate_or_holding_company": "a holding company or conglomerate",
                  "loans are royalties it bought": "a company that lives on drug royalties it bought"}


def not_routed(family_reason):
    """family_not_routed in plain words for this company, from value_family's reason; the general line where the reason is not a known form."""
    r = family_reason or ""
    m = re.match(r"pre_profit: operating income <= 0 in (\d+) of the last (\d+) fiscal years", r)
    if m:
        return f"no valuation route yet for a company with no operating profit in {m[1]} of its last {m[2]} fiscal years"
    kind = next((w for k, w in NOT_BUILT_KIND.items() if k in r), None)
    return f"no valuation route yet for {kind}" if kind else NO_VALUE["family_not_routed"]


FQ_ACTION = {"enter": "held", "enter_after_pending": "held (entered after its analysis finished)", "new_entry_restricted":
             "not bought: the AI analyst flagged a material event", "escalation": "held, with a material event flagged for review",
             "analysis_pending": "cash: analysis not finished at the fill", "operator_excluded": "excluded by the operator"}


def _jsonl(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _claims(task):
    return [{"claim": c.get("claim"), "support": c.get("support"), "facts": c.get("fact_ids"), "quotes": c.get("quotes"),
             "basis": c.get("confidence_basis")} for c in (task or {}).get("claims") or []]


def formation_rows(T):
    """{ticker: (overlay row, report)} for one formation."""
    m = json.loads((M3O / "inputs" / f"formation_{T}.json").read_text(encoding="utf-8"))
    excluded = set(book_paths.operator_excluded())
    cons_p = M3O / "value" / f"consensus_{T}.json"
    cons = json.loads(cons_p.read_text(encoding="utf-8"))["names"] if cons_p.exists() else {}
    idx_p = M3O / "value" / f"formation_{T}.json"
    idx = json.loads(idx_p.read_text(encoding="utf-8"))["names"] if idx_p.exists() else {}
    acts = {}
    for a in _jsonl(M3O / "ledger" / "actions.jsonl"):
        if a.get("formation_T") == T and a.get("arm") in ("F", "FQ"):
            acts.setdefault(a["ticker"], {}).setdefault(a["arm"], []).append(a)
    out = {}
    for t, n in sorted(m["names"].items()):
        if t in excluded or n.get("state") == "operator_excluded":
            continue
        an = {}
        if n.get("run_dir") and (Path(n["run_dir"]) / "analysis.json").exists():
            an = json.loads((Path(n["run_dir"]) / "analysis.json").read_text(encoding="utf-8"))
        fq = [a["action"] for a in acts.get(t, {}).get("FQ", [])]
        flags = [c.get("claim") for a in acts.get(t, {}).get("FQ", []) for c in a.get("claims") or [] if c.get("acts") or c.get("escalation")]
        v = cons.get(t) or {}
        valued = str(v.get("status", "")).startswith("ok")
        reason = None
        if not valued:
            codes = sorted({str(s.get("reason")) for s in (idx.get(t) or {}).get("slots", {}).values()}) or ["not_valued"]
            reason = "; ".join(NO_VALUE.get(c, c) for c in codes)
        ss = an.get("support_summary") or {}
        row = {"date": m["decision_time_utc"], "source": f"formation {T}", "model": (an.get("model") or "the AI analyst"), "analysis":
               an.get("status") or "pending", "claims": ss.get("claims"), "claims_supported": ss.get("supported"),
               "in_code_book": bool(acts.get(t, {}).get("F")), "qwen_book": FQ_ACTION.get(fq[-1], fq[-1]) if fq else None,
               "flags": flags[:3], "valued": valued, "no_value_reason": reason, "family": (idx.get(t) or {}).get("family")}
        if valued:
            vals = v["values"]
            seed = next((s for s in (idx.get(t) or {}).get("slots", {}).values() if s.get("result")), None)
            shares = (json.loads(Path(seed["result"]).read_text(encoding="utf-8")).get("base") or {}).get("shares") if seed else None
            row.update(equity_value=vals["base"] * shares if shares else None, filed_shares=shares,
                       value_per_filed_share={k: vals[k] for k in ("bear", "base", "bull")},
                       seeds_agree=not any(a.startswith("seeds_disagree") for a in v.get("annotations", [])),
                       seed_base=v.get("seed_base"))
        rep = dict(row, ticker=t, tasks={k: _claims((an.get("tasks") or {}).get(k)) for k in TASKS},
                   valuation=({k: v.get(k) for k in ("options", "numbers", "neutral", "directions", "departures", "evidence",
                                                     "annotations", "reverts", "of_record", "year", "unknowns")} if valued else None),
                   authority="diagnostic: paper only, not investment advice")
        out[t] = (row, rep)
    return out


UNIT_GAP = 0.10          # quoted and filed shares further apart than this: a split since the filing is looked for (the smallest usual one, 5 for 4, is 25%)


def shares_per_filed(ratio, splits=()):
    """How many quoted shares one filed share is, from `ratio` = quoted / filed shares: 1, a split since the filing or an ADS ratio, whichever lies nearest. What
    remains between the two counts is dilution and buybacks, which stay in the value a share."""
    known = min([1.0, *splits], key=lambda u: abs(math.log(ratio / u)))
    if 2 / 3 <= ratio / known <= 1.5:
        return known
    whole = float(round(ratio)) if ratio > 1 else 1.0 / round(1 / ratio)
    return whole if abs(ratio / whole - 1) <= UNIT_GAP else ratio


def quote_units(rows, stocks, splits=lambda t: ()):
    """Values in the unit that trades: equity value / (market cap / price). A depositary share (ADS) can be a fraction or a multiple of
    the filed ordinary share, and a split may have come since the filing, so a value per filed share is never compared with the quoted price
    directly. `splits`: ticker -> the shares one filed share may have become (distributions.split_units), asked for only where the counts differ."""
    for t, (row, rep) in rows.items():
        q = stocks.get(t) or {}
        price, mcap = q.get("price"), q.get("marketCap")
        if row.get("equity_value") is None or not price or not mcap or not row.get("filed_shares"):
            continue
        quoted = mcap / price
        ratio = quoted / row["filed_shares"]
        k = 1 / shares_per_filed(ratio, splits(t) if abs(ratio - 1) > UNIT_GAP else ())
        vals = {n: x * k for n, x in row["value_per_filed_share"].items()}
        upd = dict(value_base=vals["base"], value_bear=vals["bear"], value_bull=vals["bull"], price_at_publish=price,
                   market_cap_at_publish=mcap, upside=vals["base"] / price - 1,
                   share_unit_note=(f"filed shares {row['filed_shares']:,.0f} against {quoted:,.0f} quoted (x{1 / k:.3g}); values are per "
                                    f"quoted share") if k != 1.0 else None,
                   far_from_price=not 0.5 <= vals["base"] / price <= 2.0)
        tr = row.get("tax_range")                                                # WO_NC3: the second rate's values in the same unit
        if tr and tr.get("value_per_filed_share_alt"):
            upd["tax_range"] = dict(tr, value_alt={n: x * k for n, x in tr["value_per_filed_share_alt"].items()})
        dd = row.get("decided")                                                  # WO_NC7: the reference value at the old defaults in the same unit
        if dd and dd.get("value_at_old_defaults") is not None:
            upd["decided"] = dict(dd, value_at_old_defaults_quoted=dd["value_at_old_defaults"] * k)
        row.update(upd)
        rep.update(upd)


def books(T):
    """m3o_books.json: the code book (engine series F) and Qwen's book (FQ) of formation T as equal-weight targets in percent, for the
    screener's daily ledgers code_book and qwen_book (and the KIS mirror). Every non-excluded book name is one slot of 100/n; Qwen's
    book holds the names whose last FQ action is enter or enter_after_pending, the rest of its slots are cash (as the engine)."""
    excluded = set(book_paths.operator_excluded())
    seq = {}
    for a in _jsonl(M3O / "ledger" / "actions.jsonl"):
        if a.get("formation_T") == T and a.get("arm") in ("F", "FQ") and a["ticker"] not in excluded:
            seq.setdefault(a["arm"], {}).setdefault(a["ticker"], []).append(a["action"])
    slots = sorted(t for t, v in seq.get("F", {}).items() if "enter" in v)
    w = round(100.0 / len(slots), 6) if slots else 0.0
    qwen = sorted(t for t, v in seq.get("FQ", {}).items() if t in slots and v[-1] in ("enter", "enter_after_pending"))
    m = json.loads((M3O / "inputs" / f"formation_{T}.json").read_text(encoding="utf-8"))
    return {"schema": "m3o_books_v1", "formation": T, "decision_time_utc": m["decision_time_utc"], "slots": len(slots),
            "generated_at": m["decision_time_utc"],   # the targets' age for the KIS freshness guard (G4) is the formation's decision time
            "note": "Monthly books: code_book = the screener's code-only A0 book; qwen_book = the same slots after the AI analyst's filing check "
                    "(a name with a material event is held as cash). Equal weight per slot. Paper only.",
            "books": {"code_book": {t: w for t in slots}, "qwen_book": {t: w for t in qwen}}}


def latest_formation():
    maps = sorted(p.stem.split("_", 1)[1] for p in (M3O / "inputs").glob("formation_????-??-??.json"))
    return maps[-1]


WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def site_stem(t):
    """The published report's file name for a ticker. A ticker that is a Windows device name (CON, PRN, AUX, NUL, COMn, LPTn)
    cannot be added by git on Windows, so it is published with a trailing underscore; the site applies the same rule
    (lib/data-service.ts reportStem). Found 2026-11-16: one such name on the list stopped every publish, unnoticed."""
    return f"{t}_" if t.upper() in WINDOWS_RESERVED else t


def build():
    T = latest_formation()
    rows = formation_rows(T)
    for p in sorted(ONDEMAND.glob("*.json")) if ONDEMAND.exists() else []:   # on-demand runs win when newer
        rep = json.loads(p.read_text(encoding="utf-8"))
        t = rep["ticker"]
        if t not in rows or rep["date"] > rows[t][0]["date"]:
            rows[t] = ({k: v for k, v in rep.items() if k not in ("tasks", "valuation", "ticker", "authority")}, rep)
    s = json.loads((paths.resolve("screener_data_dir") / "stocks.json").read_text(encoding="utf-8"))
    s = s if isinstance(s, list) else s.get("stocks", s)
    quote_units(rows, {r["symbol"]: r for r in s if isinstance(r, dict) and r.get("symbol")})
    rep_dir = OUT / "qwen_reports"
    if rep_dir.exists():
        shutil.rmtree(rep_dir)
    rep_dir.mkdir(parents=True)
    for t, (_, rep) in rows.items():
        (rep_dir / f"{site_stem(t)}.json").write_text(json.dumps(rep, indent=1, sort_keys=True), encoding="utf-8")
    ov = {"schema": SCHEMA, "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "formation": T,
          "count": len(rows), "valued_count": sum(r["valued"] for r, _ in rows.values()),
          "note": "Qwen (local model) reading of SEC filings; values per share from code using Qwen's choices, where both seeds agree. "
                  "Paper only.", "tickers": {t: r for t, (r, _) in sorted(rows.items())}}
    (OUT / "qwen_overlay.json").write_text(json.dumps(ov, indent=1, sort_keys=True), encoding="utf-8")
    (OUT / "m3o_books.json").write_text(json.dumps(books(T), indent=1, sort_keys=True), encoding="utf-8")
    print(f"built {len(rows)} names ({ov['valued_count']} valued) from formation {T}", flush=True)
    return ov


def _lock(timeout=200):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} qwen_site".encode())
            os.close(fd)
            return True
        except FileExistsError:
            if time.time() - LOCK.stat().st_mtime > timeout:
                LOCK.unlink(missing_ok=True)
                continue
            time.sleep(2)
    return False


def publish():
    build()
    repo = paths.resolve("screener_publish_repo")
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, timeout=120)  # noqa: E731
    if "stock-screener" not in g("remote", "get-url", "origin").stdout:
        sys.exit("ABORT: the publish clone's origin is not stock-screener")
    if not _lock():
        sys.exit("ABORT: screener_publish.lock held")
    try:
        if g("fetch", "origin", "main").returncode:
            sys.exit("ABORT: fetch failed")
        if g("status", "--porcelain", "--", ":!public/data/qwen_overlay.json", ":!public/data/m3o_books.json", ":!public/data/qwen_reports").stdout.strip():
            sys.exit("ABORT: the publish clone has unexpected local changes")
        if g("checkout", "-B", "main", "origin/main").returncode:
            sys.exit("ABORT: could not reset the publish clone to origin/main")
        data = repo / "public" / "data"
        shutil.copyfile(OUT / "qwen_overlay.json", data / "qwen_overlay.json")
        shutil.copyfile(OUT / "m3o_books.json", data / "m3o_books.json")
        if (data / "qwen_reports").exists():
            shutil.rmtree(data / "qwen_reports")
        shutil.copytree(OUT / "qwen_reports", data / "qwen_reports")
        for f in [data / "qwen_overlay.json", data / "m3o_books.json", *sorted((data / "qwen_reports").glob("*.json"))]:
            json.loads(f.read_text(encoding="utf-8"))
        a = g("add", "-A", "public/data/qwen_overlay.json", "public/data/m3o_books.json", "public/data/qwen_reports")
        if a.returncode:                                   # a failed add stages nothing and would read as "unchanged"
            sys.exit(f"ABORT: git add failed: {(a.stderr or a.stdout).strip()[:300]}")
        if g("diff", "--cached", "--check").returncode:
            sys.exit("ABORT: conflict markers in staged content")
        if g("diff", "--cached", "--quiet").returncode == 0:
            print("qwen site files unchanged: nothing to push", flush=True)
            return
        if g("-c", "commit.gpgsign=false", "commit", "-m", "qwen analysis: site update").returncode:
            sys.exit("ABORT: commit failed")
        for attempt in range(5):
            g("fetch", "origin", "main")
            if g("rebase", "origin/main").returncode:
                g("rebase", "--abort")
                sys.exit("ABORT: rebase conflict against origin/main")
            if g("push", "origin", "main").returncode == 0:
                print("pushed qwen site files", g("rev-parse", "--short", "HEAD").stdout.strip(), flush=True)
                return
            time.sleep(4)
        sys.exit("ABORT: push failed after 5 attempts")
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    {"build": build, "publish": publish}[sys.argv[1]]()
