#!/usr/bin/env python3
"""
rs2_data.py — Screener data injector for the local RS2 pipeline.

Python port of the screener's `lib/prompt-builder.ts`. Reads the verified,
daily-fetched data the screener already produces and formats it into the
data-discipline + priming + financial-brief blocks that get appended to every
RS2 stage prompt. RS2.txt itself is baked into the `rs2-analyst` Ollama model,
so this module produces only the per-ticker DATA payload.

Buckets assembled here (Bucket A of the plan):
  financials/{T}.json   -> financial brief (market snapshot, TTM metrics, IS)
  reverse_scores.json   -> reverse-engine triage priming
  valuation_models.json -> reverse-DCF expectations priming
  overlay_signals.json  -> GPR + informed-demand priming
  macro_state.json      -> REAL macro block (primary regime evidence)
  MRI current_regime.json -> regime probabilities (only if fresh; else skipped)

Bucket B (enrich/{T}.json) and Bucket C (research/{T}.md) are produced by
enrich_ticker.py / deep_research.py and folded in by build_data_context().

Every missing file/field degrades to "not provided" — never crashes, never
substitutes a guessed value (RS2 data discipline).

CLI:  python rs2_data.py NVDA      # prints the assembled data context
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import paths

HERE = Path(__file__).resolve().parent
CONFIG = paths.load_config()   # STOCKS_ROOT contract: paths.py owns the peer-repo locations

ARCHETYPE_NAMES = {
    "A": "Stable Incumbent",
    "B": "Quality Compounder",
    "C": "Cyclical",
    "D": "Product-Platform Hybrid",
    "E": "Option-Led / High-Beta",
    "F": "Pure Regulatory / Binary",
}

# 5 MRI regimes -> RS2's 4 (tightening folds into Stagflation-adjacent; kept labelled).
MRI_REGIME_LABELS = {
    "goldilocks": "Goldilocks",
    "reflation": "Reflation",
    "stagflation": "Stagflation",
    "recession": "Recession",
    "tightening": "Tightening (high-rate)",
}


# ── safe IO ───────────────────────────────────────────────────────────────
def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:   # utf-8-sig: a BOM'd data file is data, not None
            return json.load(f)
    except Exception:
        return None


def enrich_fetch_error(rec):
    """(http_status, where) when an enrich record is the ERROR record of a failed vendor fetch - enrich_ticker.enrich() returns
    one, with `_status: "error"` and no `estimates` key, when the vendor answers a core request with HTTP 401, 429 or a 5xx -
    else None. A failed fetch is not "no coverage": every reader of an enrich record asks this before it reads `estimates`."""
    if isinstance(rec, dict) and rec.get("_status") == "error":
        err = rec.get("_error") if isinstance(rec.get("_error"), dict) else {}
        return err.get("http_status"), err.get("where")
    return None


_SECTOR_CACHE = None

def sector_lookup(ticker):
    """Sector/Industry from the screener stocks.csv (cached). Used to ground Layer-0
    archetype classification (the reverse-triage archetype is unreliable for cyclicals)."""
    global _SECTOR_CACHE
    t = ticker.upper()
    if _SECTOR_CACHE is None:
        _SECTOR_CACHE = {}
        try:
            import csv
            path = Path(CONFIG["screener_data_dir"]) / "stocks.csv"
            with open(path, "r", encoding="utf-8", newline="") as f:
                r = csv.DictReader(f)
                sc = next((c for c in r.fieldnames if c.lower() == "sector"), None)
                ic = next((c for c in r.fieldnames if c.lower() == "industry"), None)
                syc = next((c for c in r.fieldnames if c.lower() == "symbol"), None)
                for row in r:
                    sym = (row.get(syc) or "").upper()
                    if sym:
                        _SECTOR_CACHE[sym] = (row.get(sc), row.get(ic))
        except Exception:
            _SECTOR_CACHE = {}
    return _SECTOR_CACHE.get(t, (None, None))


_NAME_CACHE = None

def resolve_name(ticker):
    """Company name for web-research queries. A bare ticker is an ambiguous search subject:
    "CART stock" researched the industrial-carts market and "EW ..." Entertainment Weekly, so
    every research spawn must carry the name when one exists.

    Zero-network first: financials/{T}.json Name (legacy schema — measured 2026-08-29: 0 of
    6,885 files on disk still carry it, kept for a schema that restores it), then the screener's
    stocks.csv universe (cached, has every listed symbol's Name). yfinance only as a last resort
    for names outside the screener universe — before the stocks.csv tier existed, the dead
    financials tier sent EVERY call to the network."""
    global _NAME_CACHE
    t = ticker.upper()
    fin = load_json(Path(CONFIG["screener_data_dir"]) / "financials" / f"{t}.json") or {}
    name = str(fin.get("Name") or "").strip()
    if name:
        return name
    if _NAME_CACHE is None:
        _NAME_CACHE = {}
        try:
            import csv
            path = Path(CONFIG["screener_data_dir"]) / "stocks.csv"
            with open(path, "r", encoding="utf-8", newline="") as f:
                r = csv.DictReader(f)
                syc = next((c for c in r.fieldnames if c.lower() == "symbol"), None)
                nc = next((c for c in r.fieldnames if c.lower() == "name"), None)
                for row in r:
                    sym = (row.get(syc) or "").upper()
                    nm = (row.get(nc) or "").strip()
                    if sym and nm:
                        _NAME_CACHE[sym] = nm
        except Exception:
            _NAME_CACHE = {}
    name = _NAME_CACHE.get(t, "")
    if name:
        return name
    try:
        import yfinance as yf
        info = yf.Ticker(t).info or {}
        return info.get("longName") or info.get("shortName") or ""
    except Exception:
        return ""


# Sectors where the reverse-triage archetype tends to mislabel cyclicals as quality/platform.
CYCLICAL_SECTORS = ("energy", "materials", "industrials", "utilities")


def _entry_discipline(rmos):
    """ENTRY DISCIPLINE line for a given realistic MoS, keyed on the CROSS-SECTION.

    The old rule was absolute (MoS < 15%) and fired on 80% of the book -- so the prompt instructed
    "even a superb franchise here is a HOLD / stage-in" for four names in five, and the model
    complied: 76% of verdicts landed at conviction 7-9, 67% shared one action phrase. That is not
    a valuation finding, it is a constant.

    It fired that often because the cut was absolute while the DISTRIBUTION's level is set by the
    sector WACC, which is a judgement (a 2pt lower WACC moves median MoS from -38.9% to -13.5%).
    A percentile cut is invariant to that: "expensive" now means expensive RELATIVE TO THE BOOK,
    which is the only sense in which a ranking engine can mean it.

    Returns None when the calibration is missing or stale -- the honest answer is then to state the
    number and let the analyst judge, NOT to silently fall back to the absolute cut.
    """
    import valuation_backbone as vb
    if rmos is None:
        return None
    cut = vb.mos_cut()
    if cut is None:
        return ("- ENTRY DISCIPLINE: cross-sectional MoS calibration is stale or missing, so no "
                "cheap/expensive ranking is available. Judge the margin of safety on its own terms "
                "and say so explicitly.")
    if rmos < cut:
        return (f"- ENTRY DISCIPLINE: this MoS ({rmos:+.0f}%) is in the EXPENSIVE THIRD of the "
                f"analysed book (cut {cut:+.0f}%). Poor entry edge relative to the alternatives — a "
                f"DO-NOT-CHASE. Even a superb franchise here is a HOLD / stage-in on weakness, not a "
                f"fresh full BUY; conviction's valuation component must reflect that.")
    return (f"- ENTRY EDGE: this MoS ({rmos:+.0f}%) is BETTER than the expensive third of the book "
            f"(cut {cut:+.0f}%). Judge the entry on the business evidence; do NOT reflexively "
            f"discount conviction for valuation alone.")


def quality_solvency(ticker):
    """Deterministic earnings-quality + solvency TRIPWIRES (audit 2026-08, C4/C5).

    Quality reads the screener's fundamentals_battery.json (f_score, accruals_ratio,
    m_score, net_issuance) — computed upstream for years but never loaded here until the
    2026-08 audit. Solvency computes coverage/leverage from fundamentals_history fields that
    were ingested-but-unused. Measured incidence on the 2026-08 book was LOW (1/35 BULLs
    quality-flagged, 0/35 solvency-flagged) — these are cheap insurance against the book's
    composition changing, NOT a ranking input, and they gate nothing: flags surface in the
    prompt and in verdict.json for the analyst layer and the human.

    Thresholds (standard, stated in audit/C_findings.md):
      f_score <= 3 of >=6 checks; accruals_ratio >= +0.10; m_score > -1.78 (Beneish);
      net_issuance_1y >= +5%; interest coverage < 3x; net_debt/OCF > 4x; OCF <= 0 while
      net-debt positive.
    Returns {"quality_flags": [...], "solvency_flags": [...], "facts": {...}}.
    """
    import valuation_backbone as vb   # lazy: vb imports this module at top level
    t = ticker.upper()
    out = {"quality_flags": [], "solvency_flags": [], "facts": {}}

    bat = ((load_json(Path(CONFIG["screener_data_dir"]) / "fundamentals_battery.json")
            or {}).get("tickers") or {}).get(t) or {}
    f, avail = bat.get("f_score"), bat.get("f_score_checks_available") or 0
    acc, m, iss = bat.get("accruals_ratio"), bat.get("m_score"), bat.get("net_issuance_1y")
    out["facts"].update({"f_score": f, "f_score_checks": avail, "accruals_ratio": acc,
                         "m_score": m, "net_issuance_1y": iss})
    if f is not None and avail >= 6 and f <= 3:
        out["quality_flags"].append(f"weak F-score {f}/{avail}")
    if isinstance(acc, (int, float)) and acc >= 0.10:
        out["quality_flags"].append(f"high accruals {acc:+.3f} (earnings ahead of cash)")
    if isinstance(m, (int, float)) and m > -1.78:
        out["quality_flags"].append(f"Beneish M-score {m:.2f} (elevated manipulation zone)")
    if isinstance(iss, (int, float)) and iss >= 0.05:
        out["quality_flags"].append(f"net share issuance {iss:+.1%}/yr (active dilution)")

    h = vb._hist(t)
    if h:
        fy = h[str(max(int(y) for y in h.keys()))]
        oi, ie = vb._num(fy.get("operating_income")), vb._num(fy.get("interest_expense"))
        ltd, cash, ocf = (vb._num(fy.get("lt_debt")), vb._num(fy.get("cash")),
                          vb._num(fy.get("ocf")))
        nd = (ltd - cash) if (ltd is not None and cash is not None) else None
        cov = (oi / ie) if (oi is not None and ie and ie > 0) else None
        out["facts"].update({"interest_coverage": round(cov, 1) if cov is not None else None,
                             "net_debt_b": round(nd / 1e9, 2) if nd is not None else None,
                             "ocf_b": round(ocf / 1e9, 2) if ocf is not None else None})
        if cov is not None and cov < 3:
            out["solvency_flags"].append(f"interest coverage {cov:.1f}x")
        if nd is not None and nd > 0 and ocf is not None:
            if ocf > 0 and nd / ocf > 4:
                out["solvency_flags"].append(f"net debt {nd/ocf:.1f}x OCF")
            elif ocf <= 0:
                out["solvency_flags"].append("negative OCF while carrying net debt")
    return out


def earnings_composition_block(ticker):
    """Operating income vs pretax vs tax — i.e. how much of reported profit is NOT operating.

    Added 2026-08-20. `operating_income`, `pretax_income` and `tax_provision` have been ingested
    all along and printed NOWHERE, while the engine capitalised net income. Measured on the live
    book: 124 of 244 names carry |non-operating| >= 10% of latest-FY pretax and 50 carry >= 25%.
    GOOG's is $29.79B (18.8%) — the very item that made its published fair value $702.49.

    Latest fiscal year only: quarterly operating income is not ingested (a known gap), so this is
    an annual-level tell, not a same-period decomposition of the TTM figure. Stated as such.
    """
    import valuation_backbone as vb   # lazy: vb imports this module
    h = vb._hist(ticker)
    if not h:
        return None
    y = max(int(k) for k in h)
    fy = h[str(y)]
    op, pre, tax = (vb._num(fy.get(k)) for k in ("operating_income", "pretax_income", "tax_provision"))
    ni = vb._num(fy.get("net_income"))
    if op is None or pre is None:
        return None
    nonop = pre - op
    share = nonop / abs(pre) if pre else None
    L = ["## EARNINGS COMPOSITION (FY%d, SEC) — what part of profit is NOT operating" % y,
         f"- Operating income {fmt(op)} | pretax {fmt(pre)} | tax {fmt(tax)} | net income {fmt(ni)}",
         f"- NON-OPERATING (pretax - operating): {fmt(nonop)}"
         + (f" = {share*100:+.1f}% of pretax" if share is not None else "")]
    if share is not None and abs(share) >= 0.10:
        L.append("- [FLAG] A material share of pretax profit did NOT come from operations. Before "
                 "capitalising any earnings figure, establish whether this is recurring. "
                 "Non-operating items (investment marks, one-off gains, asset sales) are not "
                 "earning power and must not be grown into perpetuity.")
    L.append("- NOTE: latest fiscal year only — quarterly operating income is not ingested, so a "
             "recent-quarter distortion may not appear here. Cross-check against the quarterly "
             "net-income trajectory and TTM net income vs operating cash flow.")
    return "\n".join(L)


def quality_block(ticker):
    """Fed-data block for the tripwires. One line when clean; explicit flags when not."""
    qs = quality_solvency(ticker)
    fx = qs["facts"]

    def _f(v, suffix=""):
        return f"{v}{suffix}" if v is not None else "n/a"

    facts = (f"F-score {_f(fx.get('f_score'))}/{_f(fx.get('f_score_checks'))}, "
             f"accruals {_f(fx.get('accruals_ratio'))}, M-score {_f(fx.get('m_score'))}, "
             f"issuance-1y {_f(fx.get('net_issuance_1y'))}, "
             f"coverage {_f(fx.get('interest_coverage'), 'x')}, "
             f"net debt {_f(fx.get('net_debt_b'), 'B')} vs OCF {_f(fx.get('ocf_b'), 'B')}")
    flags = qs["quality_flags"] + qs["solvency_flags"]
    if not flags:
        return ("## QUALITY & SOLVENCY TRIPWIRES\n"
                f"- No flags fired ({facts}).\n"
                "- Deterministic screen; treat as verified. Do not re-derive these ratios.")
    lines = "\n".join(f"- FLAG: {f}" for f in flags)
    return ("## QUALITY & SOLVENCY TRIPWIRES\n"
            f"{lines}\n"
            f"- Underlying facts: {facts}.\n"
            "- These are deterministic tripwires, not a verdict: address each flag explicitly "
            "in business-quality and red-team reasoning (does cash back the earnings? can the "
            "balance sheet carry the thesis?), and reflect unresolved flags in conviction.")


def valuation_block(ticker, bb=None):
    """PRIMARY valuation context (inverted architecture) — the deterministic reverse-DCF
    BACKBONE (expectations investing). Replaces the old forward-DCF priming + analyst-consensus
    anchor. The model does NOT set base_cf / growth / WACC and does NOT compute IV; it judges
    whether the price-IMPLIED growth is ACHIEVABLE. See AUDIT.md C2.

    `bb` is the caller's ALREADY-RESOLVED backbone (apply_basis applied). Pass it on a contested
    name or this recomputes the engine DEFAULT and the prompt disagrees with the header."""
    import valuation_backbone as vb  # lazy: vb imports rs2_data (avoid circular import)
    b = bb if bb is not None else vb.backbone(ticker)
    L = ["## VALUATION — REVERSE-DCF EXPECTATIONS MODEL (deterministic backbone; do NOT recompute)", ""]
    if not b.get("ok"):
        sl = (sector_lookup(ticker)[0] or "").lower()
        ni = _trailing_net_income(ticker)
        if any(k in sl for k in ("financial", "bank", "insurance")):
            # Banks/insurers: cash-flow DCF is structurally invalid (lending/deposit flows
            # dominate; owner-earnings = NI+D&A-capex is meaningless). Value on equity returns.
            L.append(f"- No cash-flow DCF ({b.get('reason')}): this is a FINANCIAL — a DCF on owner "
                     "earnings does not apply. Value it on NORMALIZED EARNINGS × a justified P/E, or "
                     "P/B vs ROE (is ROE above cost of equity?). Engine 2 (multiple) framing, not a DCF, "
                     "not an option bridge.")
        elif b.get("reason") == "reinvestment_negative_fcf":
            # PROFITABLE but capex > D&A: a reinvestment profile, NOT pre-profit. Must never be
            # described as "negative earnings / option-led" — that framing sent capex-heavy names
            # to the Engine-4 option bridge (see valuation_backbone.REGULATED_UTILITY_INDUSTRIES).
            L.append(f"- No DCF model ({b.get('reason')}): the company IS profitable, but capex "
                     "exceeds D&A, so owner earnings (NI+D&A−capex) are negative. This is a "
                     "REINVESTMENT profile (rate-base / capacity build), NOT a pre-profit or "
                     "option-led company. Do NOT value it as an option bridge. Value it on "
                     "NORMALIZED mid-cycle earning power × a justified multiple, or on book "
                     "equity vs ROE, and flag the lower confidence.")
        elif b.get("rnpv_scaffold"):
            # Pre-profit clinical biotech -> Engine 5 / rNPV. Show the deterministic scaffolding so
            # the model supplies ONLY the phase and the value-if-approved (see ENGINE5_SCHEMA).
            sc = b["rnpv_scaffold"]
            L.append(f"- No DCF model ({b.get('reason')}): PRE-PROFIT CLINICAL-STAGE BIOTECH — value "
                     "on **ENGINE 5 / rNPV**, not a DCF and not a free-form option bridge.")
            L.append(f"- rNPV SCAFFOLD (deterministic, FY{sc['fiscal_year']}): net cash "
                     f"${sc['net_cash_ps']}/sh"
                     + (" [SUSPECT — share count looks stale, floor will be ignored]"
                        if sc["net_cash_ps_suspect"] else "")
                     + f"; cash burn ${sc['burn_per_yr']/1e6:.0f}M/yr; runway "
                     + (f"{sc['runway_years']} years." if sc['runway_years'] is not None
                        else "n/a (not burning cash)."))
            L.append("- YOU supply only: the LEAD asset's development phase, and the per-share value "
                     "IF it is approved. The probability of approval (published phase base rates), "
                     "the net-cash floor and the dilution needed to reach approval are computed for "
                     "you — do NOT estimate a probability yourself.")
        elif ni is not None and ni <= 0:
            L.append(f"- No DCF model ({b.get('reason')}): negative earnings — PRE-PROFIT / OPTION-LED "
                     "(Archetype E, Engine 4). Value = proven-core value/share + Σ(success_prob × "
                     "value-if-it-works) − execution drag, per share, base-rate disciplined. No earning "
                     "power to capitalize — do NOT force a DCF.")
        else:
            L.append(f"- No DCF model ({b.get('reason')}): base cash flow is negative/missing this year "
                     "(e.g. a capex super-cycle or one-off). Do NOT force a DCF — value on normalized "
                     "mid-cycle earning power × a justified multiple, and flag the low confidence.")
        L.append("")
        return "\n".join(L)
    if b.get("method") == "financial_pb_roe":
        # FINANCIAL (or RATE-REGULATED UTILITY): ROE vs P/B expectations model; no cash-flow DCF.
        _util = b.get("pb_kind") == "regulated_utility"
        L[0] = ("## VALUATION — REGULATED-UTILITY ROE / RATE-BASE (P-B) EXPECTATIONS MODEL "
                "(deterministic; do NOT recompute)" if _util else
                "## VALUATION — FINANCIAL ROE / P-B EXPECTATIONS MODEL (deterministic; do NOT recompute)")
        if _util:
            L.append("- RATE-REGULATED utility: the regulator sets an allowed ROE on a RATE BASE that is "
                     "essentially book equity, so value is book × the capitalised spread of earned ROE "
                     "over cost of equity — NOT an owner-earnings DCF (capex exceeds D&A permanently "
                     "while the rate base grows, which is normal here, not distress).")
        L.append(f"- Delivered ROE [Actual]: {b['roe']*100:.1f}% (FY{b['fiscal_year']}); cost of equity "
                 f"{b['coe']*100:.0f}%, sustainable growth {b['sustainable_g']*100:.1f}%.")
        L.append(f"- Current price = P/B {b['current_pb']}x (book ${b['book_value_ps']}/sh). To pay that, the "
                 f"market must believe an ROE of ~{b['implied_roe']*100:.1f}% (vs {b['roe']*100:.1f}% delivered).")
        if b.get("fair_value") is not None:
            L.append(f"- Justified P/B at the delivered ROE ≈ {b['justified_pb']}x → fenced fair value "
                     f"~${b['fair_value']}/sh ({b.get('fair_value_method')}).")
        else:
            L.append(f"- Justified P/B at the delivered ROE ≈ {b['justified_pb']}x (no $ fair value — "
                     "no consensus band to fence it).")
        L.append(f"- ROE EXPECTATIONS GAP: {b['expectations_gap_pts']:+.0f} pts (implied minus delivered ROE). {b['verdict']}")
        med = b.get("consensus_median")
        if med is not None:
            price, rmos = b.get("price"), b.get("realistic_mos_pct")
            pos = "AT/ABOVE" if (price and price >= med) else "below"
            line = (f"- ANALYST CONSENSUS fair value [Estimate]: ~${med} (band ${b.get('consensus_low')}-"
                    f"${b.get('consensus_high')}); today's price is {pos} it.")
            if rmos is not None:
                line += f" Fenced fair value => realistic margin of safety {rmos:+.0f}%."
            if b.get("consensus_stale"):
                line += " [targets may be stale — lower confidence]"
            L.append(line)
            _ed = _entry_discipline(rmos)
            if _ed:
                L.append(_ed)
        L.append("- YOUR JOB (Layer 3): judge whether that implied ROE is SUSTAINABLE given the moat, balance-sheet "
                 "risk (credit/rate cycle), capital return and the research brief — NOT to recompute. A big positive "
                 "ROE gap the franchise can't sustain => overvalued; a negative gap with a durable franchise => "
                 "undervalued. State stance + how achievable (low/med/high).")
        L.append("")
        return "\n".join(L)
    dg, fg = b["hist_revenue_cagr_5y"], b["hist_fcf_cagr_5y"]
    _per = (f"TTM through {b['base_through']}" if b.get("base_period") == "ttm"
            else f"FY{b['fiscal_year']}")
    L.append(f"- Base cash flow [Actual]: ${b['base_cf']/1e9:.2f}B "
             f"({str(b['base_cf_kind']).replace('_',' ')}, {_per}); "
             f"sector discount rate {b['wacc_pct']}% (a cost-of-equity proxy: base_cf is net of "
             f"interest, i.e. a LEVERED flow, so the rate discounts EQUITY cash flows"
             + (f"; level market-anchored {b['coe_anchor_offset_pts']:+}pts vs the sector table"
                if b.get("coe_anchor_offset_pts") else "") + ").")
    if str(b.get("base_cf_kind", "")).endswith("_sbc"):
        L.append("- SBC EXPENSED [Actual]: this base cash flow is FCF-derived, and FCF's "
                 "stock-based-comp add-back has been removed (TTM SBC subtracted) — stock comp "
                 "is a real expense, not free money. Owner-earnings bases need no such "
                 "adjustment (GAAP net income already expenses SBC).")
    if b.get("comps_signal"):
        _cl = (f"- RELATIVE CROSS-CHECK [Actual]: EV/EBIT {b['ev_ebit']}x vs sector median "
               f"{b['sector_evebit_median']}x ({b['evebit_rel']}x relative) — {b['comps_signal'].upper()} "
               f"on comps. A cross-check for error detection, not a fair-value input.")
        _g = b.get("expectations_gap_pts")
        if ((b["comps_signal"] == "cheap" and isinstance(_g, (int, float)) and _g >= 15)
                or (b["comps_signal"] == "rich" and isinstance(_g, (int, float)) and _g <= -7)):
            _cl += (" CONFLICT: the comps lens and the expectations gap point in OPPOSITE "
                    "directions — one of them is wrong here (mispriced peer group, or a bad "
                    "DCF base/growth input). Address the conflict explicitly in the stance "
                    "rationale; do not average it away.")
        L.append(_cl)
    # Stale/foreign-filer base caution (measured 2026-08-08: 4 of 258 tracked names — TSM/FMX
    # end FY2024 with no 10-Qs to build TTM from, SAP's USD-unit tags end FY2017, and BWMX's
    # history rows are local-currency). Deterministic conditions, no name lists.
    from datetime import datetime as _dt
    _stale = (b.get("base_period") != "ttm"
              and (b.get("fiscal_year") or _dt.now().year) <= _dt.now().year - 2)
    _yf_last_resort = str(b.get("base_cf_kind", "")).startswith("fcf_ttm_yf")
    if _stale or _yf_last_resort:
        L.append(f"- DATA FRESHNESS CAUTION [Actual]: the SEC annual history for this name ends "
                 f"FY{b.get('fiscal_year')}"
                 + (" and the base cash flow rests on a trailing yfinance FCF figure of last "
                    "resort" if _yf_last_resort else "")
                 + ". Figures may lag the current business materially — weigh the research "
                   "brief's recent facts more heavily than the historical rows.")
    # Currency-consistency check: annual-history magnitudes vs the (USD) market cap. A revenue
    # many times the market cap is not a valuation signal — it is local-currency rows (BWMX:
    # 16.3x, MXN). Threshold 8x clears every USD-consistent name in the book by a wide margin.
    _mc = b.get("market_cap")
    try:
        _ht = (load_json(Path(CONFIG["screener_data_dir"]) / "fundamentals_history.json") or {})
        _yd = (_ht.get("tickers") or _ht).get((b.get("ticker") or "").upper()) or {}
        _ys = sorted(int(y) for y in _yd if str(y).isdigit())
        _rev_l = (_yd.get(str(_ys[-1])) or {}).get("revenue") if _ys else None
    except Exception:
        _rev_l = None
    if _rev_l and _mc and _mc > 0 and _rev_l / _mc > 8:
        L.append(f"- CURRENCY CAUTION [Actual]: the annual history's magnitudes are inconsistent "
                 f"with the USD market cap (latest revenue is {_rev_l/_mc:.0f}x the market cap) — "
                 f"these rows are almost certainly LOCAL-CURRENCY figures. Do NOT use historical "
                 f"margins, growth rates or magnitudes from them; rely on the research brief.")
    # ── VALUATION LATTICE ────────────────────────────────────────────────────────────────
    # Every defensible base priced through the same DCF, plus the empirically-derived growth
    # persistence band. Shown because no single base is right for every company and the choice
    # is a JUDGMENT (is today's capex maintenance or expansion?) that belongs to the analyst
    # layer, in the open, with delivered evidence attached — not to a hardcoded rule.
    _lat = b.get("lattice") or {}
    _cells = _lat.get("cells") or {}
    if _cells:
        L.append("")
        L.append("- VALUATION LATTICE [Actual] — the same price judged on each defensible "
                 "earnings basis:")
        _labels = {"current_earnings": "current earnings (maintenance capex ~ D&A — the basis "
                                       "the market capitalizes)",
                   "owner_earnings": "owner earnings (ALL capex subtracted — growth spend "
                                     "treated as cost)",
                   "midcycle": "mid-cycle average (cycle-normalized, historical)"}
        for _k in ("current_earnings", "owner_earnings", "midcycle"):
            _c = _cells.get(_k)
            if not _c:
                continue
            _bits = [f"MoS {_c.get('mos_pct')}%" if _c.get("mos_pct") is not None else None,
                     (f"MoS {_c.get('mos_persist_pct')}% at the measured persistence growth "
                      f"{(_c.get('growth_persist') or 0)*100:.1f}%/yr")
                     if _c.get("mos_persist_pct") is not None else None]
            L.append(f"   * ${_c['base_cf_b']:.2f}B on {_labels[_k]}: implies "
                     f"{_c['implied_growth']*100:.1f}%/yr; "
                     + "; ".join(x for x in _bits if x))
            _g = [f"vs trailing {_c['gap_trailing']:+.0f}pts" if _c.get("gap_trailing") is not None else None,
                  f"vs forward consensus {_c['gap_forward']:+.0f}pts" if _c.get("gap_forward") is not None else None,
                  f"vs delivered {_c['gap_delivered']:+.0f}pts" if _c.get("gap_delivered") is not None else None]
            _g = [x for x in _g if x]
            if _g:
                L.append(f"     expectations gap {', '.join(_g)}")
        if b.get("delivered_growth") is not None:
            L.append(f"   * DELIVERED [Actual]: median revenue growth of the last 4 reported "
                     f"quarters = {b['delivered_growth']*100:+.1f}%/yr. Measured across 3,115 "
                     f"ticker-years, companies that delivered this go on to compound at the "
                     f"persistence rate shown above (high growth decays hard — >70% growers "
                     f"realize a median 16.5%).")
        # The QUARTERLY SEQUENCE, not just its median: "is this accelerating or fading?" is the
        # regime question, and 35.6 -> 34.1 -> 37.8 -> 50.1 tells the opposite story from the
        # same four numbers reversed. From 10-Q filings, so it cannot go missing the way news
        # research did on AMD's record quarter (2026-08).
        try:
            import valuation_backbone as _vb2
            _qs = ((_vb2._quarterly_record(b.get("ticker")) or {}).get("quarters") or [])[-6:]
        except Exception:
            _qs = []
        if _qs:
            _seq = []
            for _q in _qs:
                _r = _q.get("revenue")
                _y = _q.get("yoy_revenue")
                if _r:
                    _seq.append(f"{_q['end']}: ${_r/1e9:.2f}B"
                                + (f" ({_y:+.0f}% YoY)" if _y is not None else ""))
            if _seq:
                L.append("   * QUARTERLY TRAJECTORY [Actual] (from 10-Q filings — judge "
                         "ACCELERATION vs FADE, not just the level):")
                for _s in _seq:
                    L.append(f"       {_s}")
        if _lat.get("contested"):
            L.append(f"   * CONTESTED [Actual]: the bases span {_lat.get('mos_low')}% to "
                     f"{_lat.get('mos_high')}% margin of safety — the BASIS CHOICE, not the "
                     f"price, decides this verdict. Your Section-3 'Regime judgment:' must name "
                     f"which basis is right for THIS company NOW and why (is current capex "
                     f"building new capacity or replacing it? is the delivered growth a cycle "
                     f"peak or a durable regime?). Cite the quarterly evidence.")
        else:
            L.append("   * The bases AGREE on direction — the verdict does not hinge on the "
                     "basis choice.")
        L.append("")
    _rb = b.get("revenue_break")
    if _rb:
        L.append(f"- CAUTION [Actual]: revenue shows a persistent level shift in FY{_rb['year']} "
                 f"(x{_rb['ratio']} step vs the prior year) — an acquisition/divestiture, a "
                 f"reporting-basis restatement, or a cycle extreme. The margin/averaging history "
                 f"behind the base cash flow spans BOTH sides of that shift, so it may blend two "
                 f"different business perimeters. Judge from the research brief which side "
                 f"represents the CURRENT business, and weigh the base cash flow accordingly.")
    L.append(f"- The CURRENT price IMPLIES ~{b['implied_growth']*100:.1f}%/yr cash-flow growth for 5yr "
             f"(then fading to {b['terminal_growth']*100:.1f}%). This is what you must BELIEVE to pay today's price.")
    _reit = b.get("base_cf_kind") == "ffo_reit"
    if _reit:
        L.append("- REIT: base cash flow is FFO (net income + D&A), because real-estate depreciation "
                 "is an accounting fiction for an appreciating asset. CAVEAT — FFO does NOT deduct "
                 "recurring maintenance capex (AFFO would; the split is not in the filings we hold), "
                 "so the implied growth above is if anything UNDERSTATED. Treat a marginal negative "
                 "gap on a REIT as fair, not cheap.")
    dem = []
    if _reit and b.get("demonstrated_cagr") is not None:
        dem.append(f"FFO/share {b['demonstrated_cagr']*100:+.1f}%/yr")
    if dg is not None: dem.append(f"revenue {dg*100:+.1f}%/yr")
    if fg is not None: dem.append(f"FCF {fg*100:+.1f}%/yr")
    if dem:
        L.append(f"- DEMONSTRATED 5yr growth [Actual]: {', '.join(dem)}."
                 + (" Revenue growth for a REIT is largely equity-funded acquisition roll-up — the "
                    "PER-SHARE FFO figure is what an existing holder actually received, and is what "
                    "the gap is measured against." if _reit else ""))
    if b["expectations_gap_pts"] is not None:
        L.append(f"- EXPECTATIONS GAP: {b['expectations_gap_pts']:+.0f} pts (price-implied minus "
                 f"demonstrated {'FFO/share' if _reit else 'revenue'} growth). {b['verdict']}")
    if b.get("forward_growth") is not None:
        L.append(f"- FORWARD analyst growth [Estimate]: {b['forward_growth']*100:+.1f}%/yr — the FRESH "
                 "consensus expectation (use this, not trailing, to judge achievability).")
    med = b.get("consensus_median")
    if med is not None:
        price = b.get("price")
        rmos = b.get("realistic_mos_pct")
        pos = "AT/ABOVE" if (price and price >= med) else "below"
        line = (f"- ANALYST CONSENSUS fair value [Estimate]: ~${med} (band ${b.get('consensus_low')}-"
                f"${b.get('consensus_high')}); today's price is {pos} it.")
        if rmos is not None:
            line += f" Fenced fair value ${b.get('fair_value')} => realistic margin of safety {rmos:+.0f}%."
        if b.get("consensus_stale"):
            line += " [targets may be stale — lower confidence]"
        L.append(line)
        _ed = _entry_discipline(rmos)
        if _ed:
            L.append(_ed)
    L.append("- YOUR JOB (Layer 3): judge whether that price-implied growth is ACHIEVABLE given the moat, research "
             "brief, end-market TAM, reinvestment runway AND any embedded OPTIONALITY (a scarce asset or secular "
             "tailwind — e.g. AI-power demand, a platform call-option — can justify a gap that trailing growth alone "
             "does not). Calibrate the stance: a SMALL gap (≈ ≤5 pts) on a durable franchise is FAIR, not overvalued "
             "(a modest premium for quality is normal); reserve OVERVALUED for a LARGE gap (~≥12 pts) the evidence "
             "can't support, OR a smaller gap with clear deterioration (declining guidance, eroding moat). A NEGATIVE "
             "gap with an intact moat => the market underrates demonstrated delivery (undervalued). NOT a DCF recompute. "
             "State your stance + how achievable (low/med/high).")
    L.append("")
    return "\n".join(L)


def _trailing_net_income(ticker):
    fin = load_json(Path(CONFIG["screener_data_dir"]) / "financials" / f"{ticker.upper()}.json") or {}
    ann = fin.get("Annual_Income_Statement") or []
    return ann[0].get("NetIncome") if ann else None


def classification_context(ticker):
    sector, industry = sector_lookup(ticker)
    L = ["## CLASSIFICATION CONTEXT (Layer 0)", ""]
    if sector:
        L.append(f"- GICS Sector / Industry: {sector} / {industry or '?'} [Actual].")
    else:
        L.append("- GICS Sector: not provided.")
    L.append("- Classify the archetype FROM FIRST PRINCIPLES. The reverse-engine triage "
             "archetype below is a low-confidence hint, NOT a verdict.")
    sl = (sector or "").lower()

    # Pre-profit / option-led OVERRIDES any sector default: a company with no (or
    # negative) earnings cannot be valued by Engine 1/2/3 — it is Archetype E,
    # Engine 4 (option bridge). Catches OKLO/IONQ-type pre-revenue names that sit
    # in "cyclical" sectors (Utilities/Industrials) and would otherwise mis-route.
    ni = _trailing_net_income(ticker)
    if ni is not None and ni <= 0:
        L.append(f"- NOTE: trailing net income is negative (${ni/1e9:.2f}B) — this is a "
                 "PRE-PROFIT / Option-Led company (Archetype E). Use Engine 4 (option bridge: "
                 "core_value + Σ(prob×value) − drag). Do NOT use Engine 1/2/3 — there are no "
                 "stable earnings to capitalize. Be base-rate disciplined on success probabilities.")
        L.append("")
        return "\n".join(L)

    if sl and any(c in sl for c in CYCLICAL_SECTORS):
        L.append(f"- NOTE: {sector} is a cyclical sector (Archetype C). Value it with "
                 "Engine 1 as a CYCLE-ADJUSTED DCF on NORMALIZED MID-CYCLE owner-earnings — "
                 "set base_cf to mid-cycle cash earning power (the engine bounds it to "
                 "owner-earnings), pick a moderate through-cycle growth rate, and a normal WACC. "
                 "Prefer this over Engine 2 (EPS×multiple): a single through-cycle multiple is "
                 "error-prone. Do NOT capitalize trough earnings, and do not over-weight a "
                 "'platform' narrative on a capex/cycle-driven business.")
    if "financial" in sl or "bank" in sl or "insurance" in sl:
        L.append(f"- NOTE: {sector} is a financial. The valuation METHOD is deterministic and stated "
                 "in the VALUATION block: balance-sheet financials (banks / insurance underwriters / "
                 "mortgage) are valued on equity returns (P/B vs ROE); asset-light financials (payment "
                 "networks, exchanges, asset managers) run the normal reverse-DCF. Do NOT run a "
                 "cash-flow DCF on a bank/insurer yourself — lending/underwriting flows make owner "
                 "earnings meaningless there.")
    if "real estate" in sl or "reit" in sl:
        L.append(f"- NOTE: {sector} is a REIT. Use Engine 1 on FFO/AFFO (not GAAP EPS); "
                 "dividend/yield support matters.")
    L.append("")
    return "\n".join(L)


def market_for(ticker):
    t = ticker.upper()
    if t.endswith(".KS") or t.endswith(".KQ"):
        return "Korea"
    if t.endswith(".TW") or t.endswith(".TWO"):
        return "Taiwan"
    return "US"


def fmt(val, market="US", is_price=False, decimals=2):
    """Mirror prompt-builder.ts fmt(): scale to B/M, currency prefix by market."""
    if val is None:
        return "N/A"
    try:
        n = float(val)
    except (TypeError, ValueError):
        return str(val)
    prefix = {"US": "$", "Korea": "₩", "Taiwan": "NT$"}.get(market, "")
    if market == "None":
        prefix = ""
    if is_price:
        return f"{prefix}{n:,.{decimals}f}"
    if market == "None":
        return f"{n:.{decimals}f}"
    if market == "Korea":
        if abs(n) >= 1e12: return f"{n/1e12:.{decimals}f}조원"
        if abs(n) >= 1e8:  return f"{n/1e8:.{decimals}f}억원"
        if abs(n) >= 1e4:  return f"{n/1e4:.{decimals}f}만원"
        return f"{prefix}{n:,.{decimals}f}"
    if market == "Taiwan":
        if abs(n) >= 1e12: return f"{n/1e12:.{decimals}f}兆元"
        if abs(n) >= 1e8:  return f"{n/1e8:.{decimals}f}億元"
        if abs(n) >= 1e4:  return f"{n/1e4:.{decimals}f}萬元"
        return f"{prefix}{n:,.{decimals}f}"
    # US / default
    if abs(n) >= 1e9: return f"{prefix}{n/1e9:.{decimals}f}B"
    if abs(n) >= 1e6: return f"{prefix}{n/1e6:.{decimals}f}M"
    return f"{prefix}{n:.{decimals}f}"


def _suf(val, market, suffix, decimals=2):
    s = fmt(val, market, False, decimals)
    return "N/A" if s == "N/A" else f"{s}{suffix}"


# ── blocks ────────────────────────────────────────────────────────────────
DATA_DISCIPLINE = (
    "## DATA DISCIPLINE — MANDATORY\n\n"
    "- Use ONLY the figures provided in this prompt. Do NOT recall revenues, margins, "
    "prices, ownership, short interest, or any number from memory or training data.\n"
    "- If a figure you need is not provided, write \"not provided\" and reason "
    "qualitatively — never substitute a remembered or estimated value.\n"
    "- Every web/news claim must cite the source URL given in the RESEARCH BRIEF. "
    "Do not assert news that is not in the brief.\n"
    "- Knowledge of events after the data dates below must not inform the analysis "
    "(look-ahead contamination).\n"
    "- Market-microstructure fields (short interest, float, insider/institutional %, put-call, "
    "DXY/VIX) ARE supplied in the ENRICHMENT block below when available — use those exact "
    "values. If a field is absent there, write \"not provided\"; never recall one from memory.\n"
)
# NOTE (2026-08-12): an earlier version of this line declared those fields NOT PROVIDED. That
# was FACTUALLY WRONG — enrich/{T}.json carries short_pct_float, institutional_pct, insider_pct,
# float_shares, put_call_oi_ratio and dxy_level, and enrichment_block renders them into this
# very context. The mistake came from trusting an auditor rejection ("fabricated 84.81%
# institutional ownership") without checking the datum: 84.81 was our own enrich value. See
# ai_audit for the real bug — the auditor's head+tail evidence window elided the block.


def format_financial_data(d, market="US"):
    L = []
    L.append("━" * 42)
    L.append(f"  FINANCIAL DATA BRIEF — {d.get('Ticker','?')}")
    L.append(f"  Data As Of           : {d.get('Data_Fetched_Date') or 'Unknown'}")
    L.append(f"  Next Earnings Report : {d.get('Next_Earnings_Date') or 'Not Available'}")
    L.append("━" * 42)
    L.append("")
    L.append("── MARKET SNAPSHOT ──────────────────")
    L.append(f"  Stock Price          : {fmt(d.get('Price'), market, True)}")
    L.append(f"  Fully Diluted Shares : {fmt(d.get('Shares_Outstanding'), 'None', False, 0)}")
    L.append(f"  Market Cap           : {fmt(d.get('Market_Cap'), market)}")
    L.append(f"  Enterprise Value     : {fmt(d.get('Enterprise_Value_EV'), market)}")
    L.append(f"  Total Cash           : {fmt(d.get('Total_Cash'), market)}")
    L.append(f"  Total Debt           : {fmt(d.get('Total_Debt'), market)}")
    L.append(f"  Stock-Based Comp     : {fmt(d.get('SBC_Stock_Based_Comp'), market)}")
    L.append(f"  Operating Cash Flow  : {fmt(d.get('Operating_Cash_Flow'), market)}")
    L.append(f"  CapEx                : {fmt(d.get('Capital_Expenditure'), market)}")
    # Free_Cash_Flow_TTM (yfinance) mirrors the FY figure for ~75% of names (measured
    # 2026-08-07) — a model quoting it as "[Actual] TTM FCF" published $1.67B for a name whose
    # real trailing FCF was $26.2B (MU, caught by the post-completion auditor 2026-08-08).
    # Prefer the SEC 10-Q-derived TTM when it exists; label the yfinance figure honestly when
    # it is all we have.
    _sec_ttm = None
    try:
        import valuation_backbone as _vb
        _rec = _vb._ttm_record(d.get("Ticker") or "")
        _sec_ttm = ((_rec or {}).get("fields") or {}).get("fcf")
    except Exception:
        _sec_ttm = None
    if _sec_ttm is not None:
        L.append(f"  Free Cash Flow TTM   : {fmt(_sec_ttm, market)} (SEC 10-Q derived)")
    else:
        L.append(f"  Free Cash Flow TTM   : {fmt(d.get('Free_Cash_Flow_TTM'), market)} "
                 f"(yfinance; often mirrors the FY figure — treat as approximate)")
    L.append("")
    m = d.get("Calculated_Metrics") or {}
    L.append("── CALCULATED METRICS (TTM) ─────────")
    L.append(f"  TTM Revenue          : {fmt(m.get('TTM_Revenue'), market)}")
    L.append(f"  Gross Margin         : {_suf(m.get('TTM_Gross_Margin_%'), 'None', '%', 1)}")
    L.append(f"  YoY Revenue Growth   : {_suf(m.get('YoY_Revenue_Growth_%'), 'None', '%', 1)}")
    L.append(f"  FCF Margin           : {_suf(m.get('FCF_Margin_%'), 'None', '%', 1)}")
    L.append(f"  Rule of 40           : {_suf(m.get('Rule_of_40'), 'None', ' pts', 1)}")
    L.append(f"  EV / Sales           : {_suf(m.get('EV_to_Sales'), 'None', 'x', 2)}")
    L.append(f"  EV / Gross Profit    : {_suf(m.get('EV_to_Gross_Profit'), 'None', 'x', 2)}")
    L.append(f"  EV / EBIT            : {_suf(m.get('EV_to_EBIT'), 'None', 'x', 2)}")
    L.append(f"  Core Anchor Multiple : {_suf(m.get('Core_Anchor_Multiple_0.4Sales_0.4GP'), 'None', 'x', 2)}")
    L.append("")

    def income(rows, title, period_label):
        if not rows:
            return
        L.append(title)
        for r in rows:
            L.append(f"  {period_label}: {r.get('Date')}")
            L.append(f"    Revenue          : {fmt(r.get('TotalRevenue'), market)}")
            L.append(f"    Gross Profit     : {fmt(r.get('GrossProfit'), market)}")
            L.append(f"    Operating Income : {fmt(r.get('OperatingIncome'), market)}")
            L.append(f"    Net Income       : {fmt(r.get('NetIncome'), market)}")
            if r.get("DilutedEPS") is not None or r.get("BasicEPS") is not None:
                L.append(f"    EPS (Dil/Basic)  : {r.get('DilutedEPS','N/A')} / {r.get('BasicEPS','N/A')}")
        L.append("")

    income(d.get("Annual_Income_Statement"), "── ANNUAL INCOME STATEMENT ─────────", "Period")
    income(d.get("Quarterly_Income_Statement"), "── QUARTERLY INCOME STATEMENT ──────", "Quarter")
    L.append("━" * 42)
    return "\n".join(L)


def reverse_priming(rev):
    if not rev or not rev.get("rev_band") or rev.get("rev_band") == "Excluded":
        return ""
    p = ["## Reverse Screening Engine — Pre-Analysis Context", "",
         "This stock was triaged by the reverse screening engine. Findings are a "
         "starting hypothesis to verify and challenge, NOT a verdict:", ""]
    arch = rev.get("rev_archetype")
    if arch:
        name = ARCHETYPE_NAMES.get(arch, arch)
        sec = rev.get("rev_archetype_secondary")
        astr = f"{arch} ({name})" + (f" +{sec} transition" if sec else "")
        p.append(f"- Archetype (triage): {astr}")
    if rev.get("rev_composite") is not None:
        p.append(f"- Reverse composite: {round(rev['rev_composite'])}/100 "
                 f"(band: {rev.get('rev_band')}, rank: #{rev.get('rev_rank','?')})")
    if rev.get("rev_mos") is not None:
        p.append(f"- Margin-of-safety proxy: {round(rev['rev_mos'])}/100")
    p.append(f"- Quality: {rev.get('rev_quality','?')}/100 | "
             f"Survivability: {rev.get('rev_survivability','?')}/100 | "
             f"Impairment prob: {round(rev['rev_impairment_prob']*100) if rev.get('rev_impairment_prob') is not None else '?'}%")
    if rev.get("rev_cagr_proxy") is not None:
        p.append(f"- CAGR proxy: {rev['rev_cagr_proxy']:.1f}% | "
                 f"Drawdown proxy: {rev['rev_drawdown_proxy']*100:.1f}%" if rev.get("rev_drawdown_proxy") is not None
                 else f"- CAGR proxy: {rev['rev_cagr_proxy']:.1f}%")
    if rev.get("rev_data_quality") is not None:
        p.append(f"- Data quality: {rev['rev_data_quality']}/5 | Route confidence: {rev.get('rev_route_confidence','?')}")
    if rev.get("rev_pro"): p.append(f"- Strongest reason flagged: {rev['rev_pro']}")
    if rev.get("rev_con"): p.append(f"- Strongest concern flagged: {rev['rev_con']}")
    if rev.get("rev_flags"):
        flags = ", ".join(f for f in rev["rev_flags"].split(",") if f)
        p.append(f"- Forensic flags: {flags}")
    p.append("")
    return "\n".join(p) + "\n"


def forward_priming(eps_traj, analyst):
    """Consensus forward estimates — the screener fetches these (eps_trajectory.json,
    analyst_coverage.json) but neither the cloud prompt-builder.ts nor the trailing
    financials/{T}.json expose them. Fed as [Estimate] expectations, NOT ground truth."""
    L = []
    if eps_traj:
        parts = []
        if eps_traj.get("next_q_eps") is not None:
            parts.append(f"next Q ${eps_traj['next_q_eps']:.2f}")
        if eps_traj.get("next_q_plus_1_eps") is not None:
            parts.append(f"Q+1 ${eps_traj['next_q_plus_1_eps']:.2f}")
        if eps_traj.get("next_y_eps") is not None:
            parts.append(f"next FY ${eps_traj['next_y_eps']:.2f}")
        if parts:
            slope = eps_traj.get("trajectory_slope")
            L.append(f"- Consensus forward EPS [Estimate]: {', '.join(parts)}"
                     + (f" (trajectory slope {slope})" if slope is not None else "")
                     + f". Source: {eps_traj.get('source','analyst consensus')}.")
    if analyst:
        a = []
        if analyst.get("analyst_count") is not None:
            a.append(f"{analyst['analyst_count']} analysts")
        if analyst.get("buy_consensus_ratio") is not None:
            a.append(f"{analyst['buy_consensus_ratio']*100:.0f}% buy-rated")
        if analyst.get("structured_score") is not None:
            a.append(f"coverage score {analyst['structured_score']}/100")
        if a:
            L.append(f"- Analyst sentiment [Estimate]: {', '.join(a)}.")
    if not L:
        return ""
    # Analyst PRICE TARGETS are deliberately omitted (they were a consensus crutch — AUDIT.md H5).
    # Forward EPS is kept only as a sanity check on the implied-growth believability.
    return ("## FORWARD ESTIMATES (consensus — a sanity check on believability, NOT a target)\n\n"
            + "\n".join(L) + "\n\n"
            "Use consensus forward EPS only to sanity-check whether the price-implied growth in the "
            "VALUATION block is consistent with what analysts expect, and buy-rating as Layer 5.5 "
            "sentiment. Do NOT treat any analyst figure as intrinsic value.\n")


def overlay_priming(ov):
    if not ov:
        return ""
    L = []
    g = ov.get("gpr")
    if g and g.get("gpr_level") is not None:
        ch = f" via {', '.join(g['channels'])}" if g.get("channels") else ""
        L.append(f"- Geopolitical exposure (LLM-tagged): level {g['gpr_level']}/3{ch}. {g.get('note','')}")
    if ov.get("informed_demand") == 1:
        L.append("- Informed demand: POSITIVE (insider net buying without rising short interest) — confirming.")
    if ov.get("informed_demand") == -1:
        L.append("- Informed demand: NEGATIVE (insider selling with elevated/rising short interest) — red flag.")
    # Institutional ownership deliberately NOT rendered here. DATA_DISCIPLINE directs the model
    # to the ENRICHMENT block for microstructure ("use those exact values"), so this screener-
    # snapshot line was a second figure for the same field — a different fetch, hence a small
    # standing disagreement (median 0.28pt, up to 14pt). The verifier charged the model with
    # FABRICATION for quoting the enrichment value it was TOLD to use, on 4 of the 12
    # fabrication charges since the microstructure fix (AMZN 68.12 vs 67.6; BMY 84.87 vs 83.9).
    # The datum is unchanged in overlay_signals.json — only this duplicate rendering is gone.
    if not L:
        return ""
    return "## Risk Overlay Context\n\n" + "\n".join(L) + "\n\n"


def _fresh(date_str, max_age_days):
    if not date_str:
        return False
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(str(date_str)[:19], f)
            age = (datetime.now() - dt).days
            return 0 <= age <= max_age_days   # future-dated synthetic => age<0 => rejected
        except ValueError:
            continue
    return False


# ── MRI capital-market anchors (v0.2) ────────────────────────────────────────────────────────
# The anchors are ADDITIVE MRI artifacts: external, measured levels for the equity cost of
# capital and long-run nominal growth, replacing constants this engine had to assume. They are
# read every time and NEVER cached into config.json, so re-running MRI is enough to pick up a
# new vintage. Consumption is anchor-first with an explicit fallback (see valuation_backbone
# terminal_g() / coe_offset_pts()); a missing, unreadable, stale or degraded anchor changes
# nothing, and the backbone records which path it took.
ANCHOR_FILES = {
    "cost_of_capital": "cost_of_capital_anchor.json",
    "long_run_growth": "long_run_growth_anchor.json",
    "sector_multiple_bands": "sector_multiple_bands.json",
    "repair_package": "rs2_repair_package.json",
}

_ANCHOR_CACHE = None

# Sector vocabulary bridge. RS2 carries Yahoo/GICS-style sector names (stocks.csv "Sector":
# "Technology", "Healthcare", "Financial Services", ...) while MRI publishes snake_case sector
# ids ("information_technology", "health_care", "financials"). Those two sets have NO value in
# common, so a lookup that passes one straight into the other matches nothing and the anchor
# band silently never appears -- a dead feature that looks like a data gap. The bridge is
# explicit and total, and mri_sector_id() normalises the residual cases rather than guessing.
MRI_SECTOR_IDS = {
    "basic materials": "materials",
    "communication services": "communication_services",
    "consumer cyclical": "consumer_discretionary",
    "consumer defensive": "consumer_staples",
    "energy": "energy",
    "financial services": "financials",
    "financials": "financials",
    "healthcare": "health_care",
    "health care": "health_care",
    "industrials": "industrials",
    "materials": "materials",
    "real estate": "real_estate",
    "technology": "information_technology",
    "information technology": "information_technology",
    "utilities": "utilities",
    # Yahoo uses these two for "we do not know"; they must NOT be mapped onto a real sector.
    "": None,
    "unknown": None,
    "none": None,
}


def mri_sector_id(sector):
    """Map a sector label from ANY source RS2 holds to MRI's snake_case anchor id.

    Returns None for an unknown or empty label. None is a real answer here: an unmapped sector
    means "no anchored band for this name", which the caller reports as an absent signal rather
    than attaching another sector's band.
    """
    if not sector:
        return None
    key = " ".join(str(sector).strip().lower().replace("/", " ").replace("-", " ").split())
    if key in MRI_SECTOR_IDS:
        return MRI_SECTOR_IDS[key]
    snake = key.replace(" ", "_")
    return snake or None



def anchors_dir():
    """Where the anchors live. Defaults to mri_outputs_dir (MRI writes them into outputs/)."""
    return Path(CONFIG.get("anchors_dir") or CONFIG["mri_outputs_dir"])


def load_anchors(force=False):
    """{name: payload} for whichever anchor artifacts exist. Missing files are simply absent.

    Reads are cheap and the payloads are small, but the whole set is cached per process because
    backbone() is called once per ticker and would otherwise re-read them hundreds of times.
    """
    global _ANCHOR_CACHE
    if _ANCHOR_CACHE is None or force:
        d = anchors_dir()
        _ANCHOR_CACHE = {name: load_json(d / fname) for name, fname in ANCHOR_FILES.items()}
    return _ANCHOR_CACHE


def anchor_age_days(payload):
    """Age in days of an anchor payload, from its own `asof`. None when undatable.

    Datable by `asof` (the observation date the anchor describes), NOT `built_at`: an anchor
    built today off two-month-old inputs is two months old in substance, and the payload says so.
    """
    if not isinstance(payload, dict):
        return None
    asof = payload.get("asof")
    if not asof:
        return None
    try:
        dt = datetime.strptime(str(asof)[:10], "%Y-%m-%d")
    except ValueError:
        return None
    return (datetime.now() - dt).days


def usable_anchor(name, max_age_days=None):
    """The anchor payload when it is present, undegraded, datable and not stale; else None.

    Returning None is the whole interface: every caller then keeps its existing constant. This is
    the same discipline as mos_cut() returning None -- "we could not measure it" must not silently
    become "we measured the default".
    """
    payload = load_anchors().get(name)
    if not isinstance(payload, dict):
        return None
    # `degraded` means at least one leg of the anchor could not be measured. Consuming a degraded
    # anchor's measured legs would be fine; consuming its nulls as if they were numbers is not, so
    # the caller checks the specific field it needs and this gate only rejects the whole payload
    # when the consumer asked for it to be clean.
    if max_age_days is None:
        max_age_days = CONFIG.get("anchor_max_age_days", 75)
    age = anchor_age_days(payload)
    if age is None or not (0 <= age <= max_age_days):
        return None
    return payload


def anchor_level_cost_of_equity_pct():
    """(level_pct, source) — the cost of EQUITY level in percent, or (None, reason).

    Reads `implied_cost_of_equity`, which MRI solves from whichever equity aggregate it has —
    an index aggregate or a screener universe. The BASIS travels in the source string, because
    a universe-implied rate is weaker evidence than an index-implied one and the caller should
    be able to see which it got.

    Falls back to nothing: the observed 10y is a RISK-FREE rate, and returning it as a "cost of
    equity" would understate the discount rate by the whole equity premium.
    """
    payload = usable_anchor("cost_of_capital")
    if payload is None:
        return None, "no_usable_cost_of_capital_anchor"
    coe = payload.get("implied_cost_of_equity")
    basis = payload.get("erp_basis") or "unknown"
    asof = payload.get("asof")
    if isinstance(coe, (int, float)) and coe > 0:
        return float(coe) * 100.0, f"anchor_implied_coe({basis},{asof})"
    rf = (payload.get("risk_free") or {}).get("nominal_10y")
    if isinstance(rf, (int, float)) and rf > 0:
        return None, f"anchor_has_no_implied_erp_risk_free_only({asof})"
    return None, "anchor_cost_of_capital_legs_unavailable"


def _coc_leg_source(payload, leg):
    """Source string for ONE leg of the cost-of-capital anchor.

    The BASIS and the VINTAGE travel, for the same reason they do on the level accessor: a
    universe-implied rate is weaker evidence than an index-implied one. A payload flagged
    `degraded` also says so here — `degraded` means at least one leg could not be measured, not
    that every leg is unusable, so a present leg is still consumed but never silently.
    """
    parts = [f"cost_of_capital:{leg}", payload.get("erp_basis") or "unknown",
             str(payload.get("asof"))]
    if payload.get("degraded"):
        parts.append("degraded")
    return "(" + ",".join(parts) + ")"


def anchor_risk_free_rate():
    """(rate, source) — the nominal 10-year risk-free rate as a FRACTION, or (None, reason).

    UNIT: a FRACTION (0.0494). `anchor_level_cost_of_equity_pct()` returns PERCENT by name and by
    value; this one does not, and the payload stores fractions, so they pass through unscaled.
    Stated in the first line because a caller reading 0.0494 as a percent is 100x out.

    No fallback of any kind. A substituted constant is the defect this accessor exists to end:
    the depth tier is handed a risk-free rate with no equity risk premium and told to derive the
    rest itself, and one such invented call was worth +30% of the AMD answer against a 25%
    tolerance. Absent here therefore means absent downstream, loudly.
    """
    payload = usable_anchor("cost_of_capital")
    if payload is None:
        return None, "no_usable_cost_of_capital_anchor"
    rf = (payload.get("risk_free") or {}).get("nominal_10y")
    if not isinstance(rf, (int, float)) or rf <= 0:
        return None, "anchor_has_no_risk_free_leg"
    return float(rf), _coc_leg_source(payload, "nominal_10y")


def anchor_real_10y():
    """(rate, source) — the real 10-year risk-free rate as a FRACTION, or (None, reason)."""
    payload = usable_anchor("cost_of_capital")
    if payload is None:
        return None, "no_usable_cost_of_capital_anchor"
    rf = (payload.get("risk_free") or {}).get("real_10y")
    if not isinstance(rf, (int, float)):
        return None, "anchor_has_no_real_10y_leg"
    return float(rf), _coc_leg_source(payload, "real_10y")


def anchor_breakeven_10y():
    """(rate, source) — the 10-year breakeven inflation rate as a FRACTION, or (None, reason)."""
    payload = usable_anchor("cost_of_capital")
    if payload is None:
        return None, "no_usable_cost_of_capital_anchor"
    rf = (payload.get("risk_free") or {}).get("breakeven_10y")
    if not isinstance(rf, (int, float)):
        return None, "anchor_has_no_breakeven_leg"
    return float(rf), _coc_leg_source(payload, "breakeven_10y")


def anchor_mature_erp():
    """(erp, source) — the implied mature-market equity risk premium as a FRACTION, or (None, reason).

    NEVER derived from the level. The level is Rf + ERP, so reading the premium back out of it
    would be circular, and would quietly relabel one measurement as another — which is the class
    of error the whole anchor contract exists to make visible.
    """
    payload = usable_anchor("cost_of_capital")
    if payload is None:
        return None, "no_usable_cost_of_capital_anchor"
    erp = payload.get("implied_erp")
    if not isinstance(erp, (int, float)) or erp <= 0:
        return None, f"anchor_has_no_implied_erp({payload.get('asof')})"
    return float(erp), _coc_leg_source(payload, "implied_erp")


def anchor_terminal_g():
    """(terminal_g, source) — the long-run nominal growth anchor's suggestion, or (None, reason)."""
    payload = usable_anchor("long_run_growth")
    if payload is None:
        return None, "no_usable_long_run_growth_anchor"
    if payload.get("degraded"):
        return None, f"long_run_growth_anchor_degraded({payload.get('asof')})"
    value = payload.get("terminal_g_suggestion")
    if not isinstance(value, (int, float)):
        return None, "long_run_growth_anchor_has_no_suggestion"
    return float(value), f"anchor_long_run_growth({payload.get('asof')})"


def anchor_nominal_gdp_trend():
    """(nominal_gdp_trend, source) - the long-run growth anchor's nominal GDP trend as a FRACTION, or (None, reason) (revision 19, brief D4).
    Read under the freshness and degraded rules of `anchor_terminal_g`, with no fallback of any kind: without it the desk's terminal_g bound is
    "not available", never another number. It is not `anchor_terminal_g`'s field (terminal_g_suggestion): the trend is the ceiling of the search,
    the suggestion the default."""
    payload = usable_anchor("long_run_growth")
    if payload is None:
        return None, "no_usable_long_run_growth_anchor"
    if payload.get("degraded"):
        return None, f"long_run_growth_anchor_degraded({payload.get('asof')})"
    value = payload.get("nominal_gdp_trend")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None, "long_run_growth_anchor_has_no_nominal_gdp_trend"
    return float(value), f"anchor_long_run_growth({payload.get('asof')})"


def anchor_multiple_bands(sector=None):
    """Sector bands from the anchor, or {} when the market-observed leg is unavailable.

    A payload with `panel_source: unavailable` carries null quantiles and only the arithmetic
    Gordon leg. Those are different objects, so the caller gets them labelled rather than merged.

    `sector` may be given in RS2's own vocabulary: it is bridged through mri_sector_id() so the
    lookup cannot silently miss every name (see MRI_SECTOR_IDS).
    """
    payload = usable_anchor("sector_multiple_bands")
    if payload is None:
        return {}
    wanted = mri_sector_id(sector) if sector is not None else None
    bands = {}
    for band in payload.get("bands") or []:
        if not isinstance(band, dict):
            continue
        sid = band.get("sector_id")
        if sid and (sector is None or sid == wanted):
            bands[sid] = band
    if sector is None:
        return {"panel_source": payload.get("panel_source"), "bands": bands}
    entry = bands.get(wanted)
    if entry is None:
        return {}
    return {
        "anchor_panel_source": payload.get("panel_source"),
        "anchor_regime_state": entry.get("regime_state"),
        "anchor_ntm_pe": entry.get("ntm_pe") or {},
        "anchor_ntm_pe_n": entry.get("n_obs"),
        "anchor_conditioning_level": entry.get("conditioning_level") or [],
        "anchor_arithmetic_check": entry.get("arithmetic_check") or {},
        "anchor_asof": payload.get("asof"),
    }


def anchor_sector_loading(sector):
    """(loading, source) — the sector cost-of-equity loading for this sector, or (None, reason)."""
    payload = usable_anchor("cost_of_capital")
    if payload is None:
        return None, "no_usable_cost_of_capital_anchor"
    sec_id = mri_sector_id(sector)
    if not sec_id:
        return None, f"unmapped_sector({sector})"
    loadings = payload.get("sector_loadings") or {}
    val = loadings.get(sec_id)
    if not isinstance(val, (int, float)):
        return None, f"no_loading_for_sector({sec_id})"
    return float(val), _coc_leg_source(payload, f"sector_loading:{sec_id}")


def coe_loading(sector):
    """(adj_loading, raw_loading, source) — Blume-adjusted loading (0.67 * raw + 0.33),
    raw sector loading, and source label. Returns (None, None, reason) when unavailable.
    """
    raw, src = anchor_sector_loading(sector)
    if raw is None:
        return None, None, src
    adj = 0.67 * raw + 0.33
    return adj, raw, src




# ── Point-in-time (as-of) MRI accessors — Phase 4 E4.3, time-travel trial ─────────────────────
# Everything above this line reads MRI's LATEST snapshot artifacts (current_regime.json, the
# *_anchor.json files) — correct for a live pack, wrong for a point-in-time one. A point-in-time
# pack must see only what the MRI store held AS OF A PAST DATE, never today's vintage of any of
# it. These accessors are read-only queries against MRI's own duckdb store (macro_engine.duckdb)
# — never a JSON snapshot, which carries no history — and every one degrades to a stated reason
# exactly like the accessors above: an as-of value this store cannot reconstruct is reported
# absent, never approximated from today's number.

def mri_duckdb_path():
    """Path to MRI's duckdb store, or None when the MRI repo root or the file cannot be found."""
    try:
        import paths as _paths
        mri_dir = _paths.resolve("mri_dir", CONFIG, required=False)
    except Exception:
        return None
    if mri_dir is None:
        return None
    p = Path(mri_dir) / "data" / "macro_engine.duckdb"
    return p if p.exists() else None


class MriStoreLocked(RuntimeError):
    """The MRI store stayed locked by a writer (MRI-Local-Daily 06:30, MRI-Events-Daily 13:00 KST) through every retry.
    Raised, not returned as []: a lock is not "no data", and an empty result would pass for an absent input."""


_MRI_LOCK_RETRIES = 6          # 6 waits of 10 s: rides out the ~20 s events job and most of a daily write
_MRI_LOCK_WAIT_S = 10.0


def _is_lock_error(exc):
    text = str(exc).lower()
    return "being used by another process" in text or "could not set lock" in text or "conflicting lock" in text


def _mri_query(sql, params=None, *, _sleep=None):
    """Run one read-only SQL query against the MRI duckdb store. [] when there is no store, duckdb is not installed,
    or the query fails: an absent input to the pack, not a reason to crash the whole build.

    A LOCKED store is different: DuckDB lets no other process read while MRI writes. The query is retried
    _MRI_LOCK_RETRIES times, _MRI_LOCK_WAIT_S apart, and if the store is still locked MriStoreLocked is raised, so a
    lock never passes as "no data".
    """
    path = mri_duckdb_path()
    if path is None:
        return []
    try:
        import duckdb
    except ImportError:
        return []
    import time as _time
    sleep = _sleep or _time.sleep
    for attempt in range(_MRI_LOCK_RETRIES + 1):
        try:
            con = duckdb.connect(str(path), read_only=True)
            try:
                return con.execute(sql, params or []).fetchall()
            finally:
                con.close()
        except Exception as exc:
            if not _is_lock_error(exc):
                return []
            if attempt == _MRI_LOCK_RETRIES:
                raise MriStoreLocked(f"MRI store {path} still locked after {_MRI_LOCK_RETRIES} retries "
                                     f"({_MRI_LOCK_RETRIES * _MRI_LOCK_WAIT_S:.0f} s): {exc}") from exc
            sleep(_MRI_LOCK_WAIT_S)
    return []  # unreachable: the loop returns or raises


def bill_rate_mean(start, end, series="DTB3"):
    """(rate, source) - the mean 3-month Treasury bill rate (FRED DTB3; `series` DGS10: the 10-year Treasury yield) over the observations dated after `start` and on or
    before `end`, as a FRACTION (0.0397), or (None, reason). `start` and `end` are ISO dates or dates; the reference's cash
    term (revision 18, brief 1.3) passes the 12 months to the base fiscal year's end.

    Read-only, from MRI's own raw store, `data/raw/fred/raw_observations.parquet` under `paths.resolve("mri_dir")`. The
    reason is stated and the caller stamps it; no rate is ever substituted."""
    mri_dir = paths.resolve("mri_dir", CONFIG, required=False)
    if mri_dir is None:
        return None, "mri_dir_not_found"
    p = Path(mri_dir) / "data" / "raw" / "fred" / "raw_observations.parquet"
    if not p.exists():
        return None, f"no_raw_observations_parquet({p})"
    try:
        import duckdb
    except ImportError:
        return None, "duckdb_not_installed"
    lo, hi = str(start)[:10], str(end)[:10]
    con = duckdb.connect()
    try:
        n, total = con.execute(
            "SELECT count(*), sum(value) FROM read_parquet(?) WHERE series_id = ? AND value IS NOT NULL "
            "AND CAST(date AS DATE) > CAST(? AS DATE) AND CAST(date AS DATE) <= CAST(? AS DATE)",
            [str(p), series, lo, hi]).fetchone()
    finally:
        con.close()
    if not n:
        return None, f"no_{series}_observations({lo},{hi}]"
    return float(total) / n / 100.0, f"{series}_mean({n} observations in ({lo},{hi}])"


REFERENCE_CLOSURE_FILE = HERE / "cache" / "reference_closure.json"
REFERENCE_CLOSURE_REVISION = 18


def reference_closure(path=None, *, check_age=True):
    """(erp, asof, provenance) - rs2's market-consistent equity risk premium (revision 18, brief section 2), or
    (None, asof or None, the reason). `reference_closure_erp` is the premium at which the reference's own capitalisation-weighted
    value of the market equals the market's capitalisation (tools/reference_closure.py --build writes cache/reference_closure.json
    once a month with MRI's anchor cadence). It is a FRACTION. `provenance` is the artifact itself (members, coverage, flag,
    consensus vintage, input hashes, revision).

    No fallback of any kind: a missing file, a malformed one, a premium outside the solver's bounds, an artifact older than
    config.json's `anchor_max_age_days` (45) or dated in the future gives (None, ..., reason), never MRI's premium. So does an
    artifact the builder would not have published: a bound flag (no interior root), a gap above 1e-6, a revision other than 18,
    or fewer than 300 members or less than 60% of the aggregate's capitalisation, or one that does not record
    `aggregate.constituents_without_marker` as 0 (amendment 2: an artifact solved on a history that lacked brief A's marker for a name of
    the aggregate - or one built before that was recorded - is not one the book may be valued on).
    check_age=False skips only the age rule (every other rule holds); its one caller is the archival cost-of-equity mode of
    qwen_c/value/coe.py, which reads a pinned copy whose sha256 it has checked (J2 v0.2 section 7 item 1)."""
    p = Path(path) if path is not None else REFERENCE_CLOSURE_FILE
    doc = load_json(p)
    if not isinstance(doc, dict):
        return None, None, f"no_reference_closure_artifact({p.name})"
    asof = doc.get("asof")
    erp = doc.get("erp")
    if not (isinstance(erp, (int, float)) and not isinstance(erp, bool) and 0.0005 <= erp <= 0.20):
        return None, asof, "reference_closure_has_no_usable_erp"
    try:
        age = (datetime.now() - datetime.strptime(str(asof)[:10], "%Y-%m-%d")).days
    except ValueError:
        return None, asof, "reference_closure_asof_unreadable"
    max_age = CONFIG["anchor_max_age_days"]
    if check_age and not (0 <= age <= max_age):     # check_age=False: only qwen_c.value.coe's archival mode (a pinned, hashed copy)
        return None, asof, f"reference_closure_stale({asof}, {age} days, limit {max_age})"
    # the artifact must be one the builder would publish: an interior root, the identity closed, this revision, the floors met
    if doc.get("flag") is not None:
        return None, asof, f"reference_closure_has_a_bound_flag({doc.get('flag')})"
    gap = doc.get("gap")
    if not (isinstance(gap, (int, float)) and not isinstance(gap, bool) and 0 <= gap <= 1e-6):
        return None, asof, "reference_closure_gap_above_1e-6_or_missing"
    if doc.get("revision") != REFERENCE_CLOSURE_REVISION or isinstance(doc.get("revision"), bool):
        return None, asof, f"reference_closure_revision_is_{doc.get('revision')}_not_{REFERENCE_CLOSURE_REVISION}"
    members, coverage = doc.get("members"), doc.get("coverage_share")
    if not (isinstance(members, int) and not isinstance(members, bool) and members >= 300
            and isinstance(coverage, (int, float)) and not isinstance(coverage, bool) and coverage >= 0.60):
        return None, asof, "reference_closure_below_the_floor(300 members, 60% of the aggregate's capitalisation)"
    agg = doc.get("aggregate")
    unmarked = agg.get("constituents_without_marker") if isinstance(agg, dict) else None
    if not (isinstance(unmarked, int) and not isinstance(unmarked, bool) and unmarked == 0):
        return None, asof, f"reference_closure_aggregate_has_names_without_a_marker({unmarked})"
    return float(erp), str(asof)[:10], doc


# The exact series MRI's own cost-of-capital anchor reads for these three legs (config/
# anchors.yaml risk_free.{nominal_10y,real_10y,breakeven_10y}), all FRED, all quoted in percent.
_ASOF_RISK_FREE_SERIES = {
    "nominal_10y": "DGS10",
    "real_10y": "DFII10",
    "breakeven_10y": "T10YIE",
}


def asof_risk_free_legs(asof):
    """{'nominal_10y': (fraction, source)|None, 'real_10y': ..., 'breakeven_10y': ...} as they
    stood on `asof` — the latest FRED observation on or before that date, from MRI's permanent
    `raw_observations` table. A single-series latest-on-or-before read needs nothing beyond the
    raw series MRI already stores forever, unlike the implied-ERP/CoE legs below. Each leg is
    independently None with a reason when its series carries no observation at/before `asof`.
    """
    out = {}
    for leg, series_id in _ASOF_RISK_FREE_SERIES.items():
        rows = _mri_query(
            "SELECT date, value FROM raw_observations WHERE series_id = ? AND date <= ? "
            "AND value IS NOT NULL ORDER BY date DESC LIMIT 1",
            [series_id, str(asof)[:10]])
        if not rows:
            out[leg] = None
            continue
        obs_date, value = rows[0]
        out[leg] = (float(value) / 100.0, f"asof_raw_observations({series_id},{obs_date})")
    return out


def asof_secondary_macro_series(asof):
    """{'t10y2y': (value, date)|None, 'baa10y': ..., 'hy_oas': ...} as they stood on `asof` — the
    same three FRED series `macro_state.json` (the live pack's secondary macro source) carries,
    read straight from `raw_observations`. Unlike the risk-free legs above these three are
    already quoted in the percentage-point spread units the live pack prints directly (verified
    2026-09-24: `macro_state.json`'s T10Y2Y/BAA10Y values equal the raw FRED reading with no
    /100 scaling) — so no unit conversion is applied here.
    """
    out = {}
    for leg, series_id in (("t10y2y", "T10Y2Y"), ("baa10y", "BAA10Y"),
                           ("hy_oas", "BAMLH0A0HYM2")):
        rows = _mri_query(
            "SELECT date, value FROM raw_observations WHERE series_id = ? AND date <= ? "
            "AND value IS NOT NULL ORDER BY date DESC LIMIT 1",
            [series_id, str(asof)[:10]])
        out[leg] = (float(rows[0][1]), str(rows[0][0])[:10]) if rows else None
    return out


_ASOF_INFLATION_SERIES = {"cpi_yoy": "CPIAUCSL", "pce_yoy": "PCEPI"}


def asof_inflation_trend(asof):
    """{'cpi_yoy': fraction|None, 'pce_yoy': fraction|None} as they stood on `asof` — the same
    year-over-year index-level computation MRI's own cost-of-capital anchor uses
    (macro_engine/anchors/cost_of_capital.py `yoy_change`): the latest monthly index level at or
    before `asof`, divided by the latest level at or before 12 months earlier, minus one. Both
    keys are None (not omitted) when either leg cannot be measured, matching the live pack's own
    "print the line only when both legs are absent" convention at the call site.
    """
    out = {}
    for leg, series_id in _ASOF_INFLATION_SERIES.items():
        rows = _mri_query(
            "SELECT date, value FROM raw_observations WHERE series_id = ? AND date <= ? "
            "AND value IS NOT NULL ORDER BY date DESC LIMIT 1", [series_id, str(asof)[:10]])
        if not rows:
            out[leg] = None
            continue
        latest_date, latest_val = rows[0]
        prior_cutoff = (latest_date - timedelta(days=365))
        prior_rows = _mri_query(
            "SELECT date, value FROM raw_observations WHERE series_id = ? AND date <= ? "
            "AND value IS NOT NULL ORDER BY date DESC LIMIT 1", [series_id, str(prior_cutoff)[:10]])
        if not prior_rows or not latest_val or not prior_rows[0][1]:
            out[leg] = None
            continue
        prior_val = prior_rows[0][1]
        out[leg] = (float(latest_val) / float(prior_val) - 1.0) if prior_val else None
    return out


def asof_cost_of_capital(asof):
    """The cost-of-capital anchor's legs as they were knowable on `asof`, shaped like the live
    `cost_of_capital_anchor.json` fields `capability_test.build_pack` consumes.

    Two different sources, by leg:
      * risk_free (nominal/real/breakeven 10y) — reconstructed directly from FRED observations
        (`asof_risk_free_legs` above): a single-series read, always answerable back to 1962-2003
        depending on the series.
      * implied ERP / implied cost of equity / sector loadings — the OUTPUT of MRI's anchor-
        building pipeline (an equity-side aggregate DCF solve plus a sector-ETF beta regression;
        macro_engine/anchors/cost_of_capital.py), not a single series read. MEASURED 2026-09-24:
        `SELECT min(as_of) FROM anchor_runs` = 2026-05-29 — MRI persisted no snapshot of this
        pipeline's output before that date, so there is nothing to query for an earlier `asof`.
        Re-running the pipeline retroactively is a full anchor build, not a read-only query, and
        is out of scope here. These three legs are therefore None whenever no `anchor_runs` row
        covers `asof` — never silently substituted with today's anchor.
    """
    legs = asof_risk_free_legs(asof)
    out = {
        "asof": str(asof)[:10],
        "risk_free": {k: (v[0] if v else None) for k, v in legs.items()},
        "risk_free_source": {k: (v[1] if v else None) for k, v in legs.items()},
        "implied_erp": None, "implied_cost_of_equity": None, "sector_loadings": {},
        "erp_source": "unavailable", "degraded": True,
        "degradation_reasons": [
            f"{k}_unavailable_at_or_before({str(asof)[:10]})" for k, v in legs.items() if v is None
        ],
        "anchor_run_asof": None,
    }
    rows = _mri_query(
        "SELECT as_of, cost_of_capital_json, degraded FROM anchor_runs "
        "WHERE as_of <= ? ORDER BY as_of DESC LIMIT 1", [str(asof)[:10]])
    if not rows:
        # No hardcoded date here on purpose: MRI's earliest anchor_runs snapshot happens to sit
        # after several trial asof dates this pack is built for, and printing that date into the
        # pack itself would leak a fact dated later than `asof` into a point-in-time briefing —
        # exactly the class of contamination this whole mode exists to prevent. The docstring
        # above states the measured date for a human reader; the pack never does.
        out["degradation_reasons"].append(
            f"no_anchor_run_stored_at_or_before({str(asof)[:10]}) — MRI's anchor_runs table holds "
            "no snapshot at or before this date; implied ERP/CoE/sector-loading were never "
            "persisted this far back")
        return out
    run_asof, coc_json, run_degraded = rows[0]
    import json as _json
    try:
        payload = _json.loads(coc_json) if isinstance(coc_json, str) else (coc_json or {})
    except Exception:
        payload = {}
    erp = payload.get("implied_erp")
    coe = payload.get("implied_cost_of_equity")
    if isinstance(erp, (int, float)):
        out["implied_erp"] = float(erp)
        out["erp_source"] = payload.get("erp_source") or "anchor_run"
    if isinstance(coe, (int, float)):
        # PERCENT, matching anchor_level_cost_of_equity_pct()'s own convention — the stored JSON
        # leg (like the live file) is a fraction.
        out["implied_cost_of_equity"] = float(coe) * 100.0
    out["sector_loadings"] = payload.get("sector_loadings") or {}
    out["anchor_run_asof"] = str(run_asof)
    out["degraded"] = bool(run_degraded)
    if str(run_asof) != str(asof)[:10]:
        out["degradation_reasons"].append(
            f"nearest_anchor_run_is_from({run_asof})_not({str(asof)[:10]})")
    return out


_DAMODARAN_ERP_CACHE = None


def load_damodaran_erp_history(force=False):
    """Load annual Damodaran implied ERP series: {date(YYYY, 12, 31): float(erp)}.

    Reads from MRI's data/anchors/erp_history.csv (or anchors_dir/erp_history.csv),
    falling back to the latest entry in cost_of_capital_anchor.json erp_history block.
    """
    global _DAMODARAN_ERP_CACHE
    if _DAMODARAN_ERP_CACHE is not None and not force:
        return _DAMODARAN_ERP_CACHE

    import csv
    from datetime import date as _date

    history = {}
    csv_candidates = []
    try:
        import paths as _paths
        mri_dir = _paths.resolve("mri_dir", CONFIG, required=False)
        if mri_dir:
            csv_candidates.append(Path(mri_dir) / "data" / "anchors" / "erp_history.csv")
    except Exception:
        pass
    try:
        csv_candidates.append(anchors_dir() / "erp_history.csv")
    except Exception:
        pass

    for path in csv_candidates:
        if path and path.exists():
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    r = csv.DictReader(f)
                    for row in r:
                        d_str = (row.get("date") or "").strip()
                        v_str = (row.get("erp") or "").strip()
                        if d_str and v_str:
                            try:
                                d = _date.fromisoformat(d_str[:10])
                                v = float(v_str)
                                history[d] = v
                            except (ValueError, TypeError):
                                continue
                if history:
                    break
            except Exception:
                pass

    if not history:
        # Fallback to cost_of_capital_anchor.json erp_history block if csv not found
        try:
            payload = usable_anchor("cost_of_capital") or load_anchors().get("cost_of_capital")
            if isinstance(payload, dict):
                eh = payload.get("erp_history") or {}
                end_str = eh.get("end")
                latest_val = eh.get("latest")
                if end_str and isinstance(latest_val, (int, float)):
                    d = _date.fromisoformat(str(end_str)[:10])
                    history[d] = float(latest_val)
        except Exception:
            pass

    _DAMODARAN_ERP_CACHE = history
    return history


def asof_damodaran_erp(asof):
    """The latest Damodaran annual implied ERP whose year-end is <= asof - 30 days.

    Damodaran publishes early January (e.g. for asof 2026-03-31 that is the 2025-12-31 value
    0.0423 from erp_history).
    Returns (erp_fraction, source_label) or (None, reason).
    """
    from datetime import date as _date, timedelta as _td
    if isinstance(asof, datetime):
        asof_d = asof.date()
    elif isinstance(asof, _date):
        asof_d = asof
    else:
        try:
            asof_d = _date.fromisoformat(str(asof)[:10])
        except Exception:
            return None, f"invalid_asof_date({asof})"

    cutoff = asof_d - _td(days=30)
    history = load_damodaran_erp_history()
    eligible = [d for d in history if d <= cutoff]
    if not eligible:
        return None, f"no_damodaran_erp_on_or_before({cutoff.isoformat()})"
    best_date = max(eligible)
    val = history[best_date]
    y = best_date.year
    source_label = f"Damodaran implied ERP, year-end {y} (published ~Jan {y+1})"
    return val, source_label


def asof_coe_anchor(ticker, asof):
    """Reconstruct the as-of Cost of Equity (CoE) anchor for `ticker` on `asof`:
    rf(asof) + sector_loading * ERP(asof).

    Components:
      - rf(asof): nominal 10y on or before asof from MRI raw_observations (asof_cost_of_capital);
      - sector_loading: CURRENT anchor's loading for ticker's sector, Blume-adjusted (coe_loading);
      - ERP(asof): latest Damodaran annual implied ERP <= asof - 30 days (asof_damodaran_erp).

    Returns dict with keys:
      'coe_anchor_asof': float (in percent, e.g. 8.16) | None,
      'rf': float (in percent, e.g. 4.30) | None,
      'sector_loading': float (e.g. 0.912) | None,
      'raw_sector_loading': float (e.g. 0.868) | None,
      'erp': float (in percent, e.g. 4.23) | None,
      'erp_source': str | None,
      'sector': str | None,
      'mri_sector': str | None,
    """
    sector, _ = sector_lookup(ticker)
    mri_sec = mri_sector_id(sector)

    coc = asof_cost_of_capital(asof)
    rf_v = (coc.get("risk_free") or {}).get("nominal_10y")
    rf_pct = float(rf_v) * 100.0 if rf_v is not None else None

    erp_v, erp_src = asof_damodaran_erp(asof)
    erp_pct = float(erp_v) * 100.0 if erp_v is not None else None

    adj_loading, raw_loading, _ = coe_loading(sector)

    coe_anchor = None
    if rf_pct is not None and adj_loading is not None and erp_pct is not None:
        coe_anchor = round(rf_pct + adj_loading * erp_pct, 2)

    return {
        "coe_anchor_asof": coe_anchor,
        "rf": round(rf_pct, 2) if rf_pct is not None else None,
        "sector_loading": round(adj_loading, 3) if adj_loading is not None else None,
        "raw_sector_loading": round(raw_loading, 3) if raw_loading is not None else None,
        "erp": round(erp_pct, 2) if erp_pct is not None else None,
        "erp_source": erp_src,
        "sector": sector,
        "mri_sector": mri_sec,
    }


def asof_terminal_g(asof):
    """(terminal_g, source) — the long-run nominal growth anchor's suggestion at `asof`, or
    (None, reason). Same anchor_runs-availability constraint as the ERP/CoE legs above."""
    rows = _mri_query(
        "SELECT as_of, long_run_growth_json FROM anchor_runs WHERE as_of <= ? "
        "ORDER BY as_of DESC LIMIT 1", [str(asof)[:10]])
    if not rows:
        return None, f"no_anchor_run_stored_at_or_before({str(asof)[:10]})"
    run_asof, lrg_json = rows[0]
    import json as _json
    try:
        payload = _json.loads(lrg_json) if isinstance(lrg_json, str) else (lrg_json or {})
    except Exception:
        payload = {}
    value = payload.get("terminal_g_suggestion")
    if not isinstance(value, (int, float)):
        return None, f"anchor_run({run_asof})_has_no_terminal_g_suggestion"
    return float(value), f"asof_anchor_run({run_asof})"


def asof_regime_vector(asof, max_age_days=None):
    """The MRI 5-way regime probability vector as it stood on `asof`:
    {'date', 'probabilities' (5 keys), 'headline', 'headline_probability', 'margin'}, or None
    when no evaluation covers `asof` within `max_age_days` (default
    `CONFIG['regime_max_age_days']` — the same freshness bar the live pack applies to
    `current_regime.json`).

    Sourced from `historical_regime_timeline` (the evaluation date and its validity) and
    `regime_scores` (the full per-regime probability — the timeline table stores only the top
    two).
    """
    if max_age_days is None:
        max_age_days = CONFIG.get("regime_max_age_days", 45)
    rows = _mri_query(
        "SELECT date, valid FROM historical_regime_timeline WHERE date <= ? "
        "ORDER BY date DESC LIMIT 1", [str(asof)[:10]])
    if not rows:
        return None
    ev_date, valid = rows[0]
    try:
        age = (datetime.strptime(str(asof)[:10], "%Y-%m-%d")
               - datetime.strptime(str(ev_date)[:10], "%Y-%m-%d")).days
    except ValueError:
        return None
    if age < 0 or age > max_age_days or not valid:
        return None
    prob_rows = _mri_query(
        "SELECT regime_id, probability FROM regime_scores WHERE date = ? "
        "AND probability IS NOT NULL", [ev_date])
    probs = {rid: float(p) for rid, p in prob_rows if isinstance(p, (int, float))}
    if not probs:
        return None
    headline = max(probs, key=probs.get)
    sorted_p = sorted(probs.values(), reverse=True)
    margin = (sorted_p[0] - sorted_p[1]) if len(sorted_p) >= 2 else None
    return {"date": str(ev_date)[:10], "probabilities": probs, "headline": headline,
            "headline_probability": probs[headline], "margin": margin}


def asof_shock_register(asof):
    """Shock-register state as it stood on `asof`: {'asof', 'shocks': [...active shocks...],
    'elevated_volatility_ahead': bool}, or None when the register holds no row at/before `asof`.

    `elevated_volatility_ahead` is RECOMPUTED by the documented rule (MRI config/shocks.yaml
    risk_flags: "`active` is computed live from the register — severity >= 1 on
    `source_shock`"=volatility_shock), not read from a stored flag: the duckdb `shock_register`
    table carries the raw per-shock rows the live JSON's `risk_flags` block is itself derived
    from, not a separate flag row.
    """
    rows = _mri_query(
        "SELECT date FROM shock_register WHERE date <= ? ORDER BY date DESC LIMIT 1",
        [str(asof)[:10]])
    if not rows:
        return None
    reg_date = rows[0][0]
    shock_rows = _mri_query(
        "SELECT shock_id, severity, direction, onset_date, active, state FROM shock_register "
        "WHERE date = ?", [reg_date])
    shocks = []
    vol_severity = None
    for shock_id, severity, direction, onset_date, active, state in shock_rows:
        if shock_id == "volatility_shock" and isinstance(severity, (int, float)):
            vol_severity = severity
        if active:
            shocks.append({"shock_id": shock_id, "severity": severity, "direction": direction,
                           "onset_date": str(onset_date)[:10] if onset_date else None,
                           "state": state})
    return {"asof": str(reg_date)[:10], "shocks": shocks,
            "elevated_volatility_ahead": bool(vol_severity is not None and vol_severity >= 1)}


def macro_block(macro_state, regime):
    """Real macro from macro_state.json (primary). Regime probs only if MRI file is fresh."""
    L = ["## MACRO CONTEXT (verified — use for Layer 1, do NOT recall macro from memory)", ""]
    if macro_state and macro_state.get("series"):
        L.append(f"Macro snapshot as of {macro_state.get('fetched_at','?')} (source: {macro_state.get('source','FRED')}):")
        for sid, s in macro_state["series"].items():
            L.append(f"  - {s.get('label', sid)}: {s.get('value')} (as of {s.get('as_of','?')}) — {s.get('interpretation','')}")
        flags = macro_state.get("triggered_flags")
        if flags:
            L.append(f"  - Triggered macro flags: {', '.join(flags) if isinstance(flags, list) else flags}")
    else:
        L.append("Macro snapshot: not provided.")
    L.append("")
    if regime and regime.get("_fresh"):
        L.append(f"Regime model (Macro Regime Indicator, as of {regime.get('date')}): "
                 f"dominant = {MRI_REGIME_LABELS.get(regime.get('dominant_regime'), regime.get('dominant_regime'))}, "
                 f"confidence {regime.get('confidence')}.")
        rp = regime.get("regime_probabilities", {})
        if rp:
            L.append("  Regime probabilities: " +
                     ", ".join(f"{MRI_REGIME_LABELS.get(k,k)} {v*100:.0f}%" for k, v in rp.items()))
        L.append("")
    else:
        L.append("Regime model: not available/stale — derive the 4-regime probability "
                 "distribution (Goldilocks / Reflation / Stagflation / Recession) yourself "
                 "from the verified macro snapshot above (must total 100%).")
        L.append("")
    return "\n".join(L)


# ── optional Bucket B / C ─────────────────────────────────────────────────
# The consensus band belongs to exactly ONE block: VALUATION prices it as the fenced
# "ANALYST CONSENSUS fair value". Dumping the raw yfinance targets here put a SECOND dollar
# fair-value in the same prompt, and the model wrote it into the ENGINE's fair-value field in
# 10 of 70 ENGINE-FIELD CONTRADICTION charges (measured 2026-08-13, 9 tickers: ACTG $6.00 vs
# engine $5.62, ANET $248 vs $78.52, BMY $68 vs $49.68, ...). Suppressed here is the RENDERING
# only — valuation_backbone._consensus_band still reads these keys from enrich/{T}.json, so the
# fence, realistic_mos_pct and ENTRY DISCIPLINE are untouched.
_CONSENSUS_RENDER_SKIP = ("analyst_target_mean", "analyst_target_low",
                          "analyst_target_high", "analyst_target_median")


def enrichment_block(ticker):
    path = Path(CONFIG["out_enrich_dir"]) / f"{ticker.upper()}.json"
    e = load_json(path)
    if not e:
        return ("## BEHAVIORAL / POSITIONING DATA\n\n"
                "Not provided (run enrich_ticker.py). Tag related Layer 5.5 items "
                "[Unconfirmed].\n")
    L = ["## BEHAVIORAL / POSITIONING DATA (verified, yfinance — Layer 5.5 / Layer 1 DXY)", ""]
    for k, v in e.items():
        if k.startswith("_") or k in _CONSENSUS_RENDER_SKIP:
            continue
        L.append(f"  - {k}: {v}")
    L.append("")
    return "\n".join(L)


def openbb_block(ticker):
    """Analyst-grade data via OpenBB (consensus targets, insider, 13F, metrics, transcript).
    Imported lazily — openbb load is heavy and only needed during a full run."""
    try:
        import openbb_data
        return openbb_data.format_block(ticker)
    except Exception as e:
        return f"## ANALYST-GRADE DATA (OpenBB)\n\nNot available ({str(e)[:120]}).\n"


def news_block(ticker, days=14, max_items=10, char_cap=1500):
    """Supplemental RECENT HEADLINES via the defeatbeta HF dataset (free, remote-DuckDB
    per-ticker query — no bulk download, no Yahoo throttling). The deep-research brief
    stays the primary news source; this covers the gap on research-cache-hit days when
    the brief may be up to research_cache_days old. Empty string on any failure or for
    names the dataset lacks (e.g. intl tickers) — never blocks the run."""
    try:
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # package banner is emoji
        except Exception:
            pass
        from datetime import timedelta
        from defeatbeta_api.data.ticker import Ticker as _DbTicker
        nl = _DbTicker(ticker.upper()).news().get_news_list()
        if nl is None or len(nl) == 0:
            return ""
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        nl = nl[nl["report_date"].astype(str) >= cutoff].sort_values("report_date", ascending=False)
        if len(nl) == 0:
            return ""
        # ON-ENTITY filter: Yahoo tags loosely (NVDA's feed carries ARM/Costco pieces), so keep only
        # headlines whose TITLE mentions the ticker (3+ chars — 'V'/'MA' would match noise) or the
        # company's lead name token ('NVIDIA Corporation' -> NVIDIA, 'Visa Inc.' -> Visa). Word-bounded.
        import re as _re
        fin = load_json(Path(CONFIG["screener_data_dir"]) / "financials" / f"{ticker.upper()}.json") or {}
        stop = {"the", "corporation", "corp", "inc", "incorporated", "ltd", "limited", "plc",
                "co", "company", "group", "holdings", "holding", "sa", "nv", "ag", "se"}
        toks = [w for w in _re.sub(r"[^A-Za-z0-9 ]", " ", str(fin.get("Name") or "")).split()
                if w.lower() not in stop][:1]
        pats = ([ticker.upper()] if len(ticker) >= 3 else []) + toks
        scope = "on-entity"
        if pats:
            rx = r"\b(?:" + "|".join(_re.escape(p) for p in pats) + r")\b"
            nl = nl[nl["title"].astype(str).str.contains(rx, case=False, regex=True, na=False)]
            if len(nl) == 0:
                return ""
        else:
            # short ticker + no Name in financials -> can't filter; be honest about the scope
            scope = "loosely tagged, may include sector/peer stories"
        L = [f"## RECENT HEADLINES (Yahoo via defeatbeta, last {days}d, {scope} — recency signals "
             "ONLY; for any claim cite the RESEARCH BRIEF or the headline's own link)", ""]
        for r in nl.head(max_items).itertuples(index=False):
            L.append(f"- [{r.report_date}] {r.title} — {r.publisher} ({r.link})")
        L.append("")
        out = "\n".join(L)
        if len(out) > char_cap:
            out = out[:char_cap].rsplit("\n", 1)[0] + "\n"   # cut at a whole headline, not mid-URL
        return out
    except Exception:
        return ""


def research_block(ticker):
    path = Path(CONFIG["out_research_dir"]) / f"{ticker.upper()}.md"
    try:
        md = path.read_text(encoding="utf-8").strip()
    except Exception:
        md = ""
    if not md:
        return ("## DEEP RESEARCH BRIEF (news / catalysts / competitive / bear-case)\n\n"
                "Not provided (run deep_research.py). Tag news-dependent items [Unconfirmed]; "
                "do NOT invent news.\n")
    # Cap what's fed to each stage (full brief stays on disk for audit). Keeps total
    # context within the 24576 budget once prior-stage results accumulate.
    cap = int(CONFIG.get("research_feed_char_cap", 25000))
    if len(md) > cap:
        md = md[:cap] + "\n\n…[brief truncated for context; full version in research/" + ticker.upper() + ".md]"
    return ("## DEEP RESEARCH BRIEF (cite only sources listed here)\n\n" + md + "\n")


# ── main assembly ─────────────────────────────────────────────────────────
def _track_record(t):
    """Calibration feed: what this engine's past calls in THIS deterministic situation
    actually returned (outcome_feedback). Never fatal — a missing/stale grading serves
    nothing rather than a stale number."""
    try:
        import valuation_backbone as _vb
        gap = (_vb.backbone(t) or {}).get("expectations_gap_pts")
        # mirrors run_rs2.STANCE_OVERVALUED_GAP / STANCE_UNDERVALUED_GAP (+15 / -7, calibrated
        # 2026-08-06 against 241 live verdicts). Duplicated deliberately: run_rs2 imports THIS
        # module, so importing it back would be circular.
        stance = None
        if isinstance(gap, (int, float)):
            stance = "overvalued" if gap >= 15.0 else ("undervalued" if gap <= -7.0 else "fair")
        # The calibration feed came from the retired v2.0 grading module (Group A). Dropping it
        # removes the last live import of that module. This function is now INERT, and like
        # build_data_context - its only caller, reachable only from the retired run_rs2 - it
        # belongs with the retired generation rather than in a live file.
        return ""
    except Exception:
        return ""


def build_data_context(ticker, bb=None):
    """`bb`: the caller's resolved backbone, threaded to valuation_block so a contested name's
    prompt carries the SAME figures as the FINAL header. None recomputes the engine default."""
    t = ticker.upper()
    market = market_for(t)
    sd = Path(CONFIG["screener_data_dir"])

    fin = load_json(sd / "financials" / f"{t}.json")
    rev = (load_json(sd / "reverse_scores.json") or {}).get(t)
    ov = ((load_json(sd / "overlay_signals.json") or {}).get("tickers") or {}).get(t)
    eps_traj = ((load_json(sd / "eps_trajectory.json") or {}).get("tickers") or load_json(sd / "eps_trajectory.json") or {}).get(t)
    analyst = ((load_json(sd / "analyst_coverage.json") or {}).get("tickers") or load_json(sd / "analyst_coverage.json") or {}).get(t)
    macro = load_json(sd / "macro_state.json")

    regime = load_json(Path(CONFIG["mri_outputs_dir"]) / "current_regime.json")
    if regime:
        # C13 (Phase 1 approval review): no silent default — a missing config key must raise,
        # never quietly substitute a hidden constant that duplicates config.json's own value.
        regime["_fresh"] = _fresh(regime.get("date"), CONFIG["regime_max_age_days"])

    if fin:
        fin_brief = format_financial_data(fin, market)
    else:
        fin_brief = (f"## FINANCIAL DATA BRIEF — {t}\n\nNot provided "
                     f"(no financials/{t}.json). All fundamental figures are [Unconfirmed]; "
                     f"do NOT recall them from memory.")

    parts = [
        f"### Company Ticker: {t}   (market: {market})",
        "",
        DATA_DISCIPLINE,
        classification_context(t),
        reverse_priming(rev),
        valuation_block(t, bb),      # inverted: deterministic reverse-DCF backbone (replaces
                                     # forward-DCF priming + the analyst-consensus anchor crutch)
        forward_priming(eps_traj, analyst),
        overlay_priming(ov),
        macro_block(macro, regime),
        enrichment_block(t),
        openbb_block(t),
        earnings_composition_block(t),   # how much of profit is NOT operating (GOOG's $702 tell)
        quality_block(t),            # deterministic earnings-quality + solvency tripwires
        research_block(t),
        news_block(t),
        fin_brief,
    ]
    return "\n".join(p for p in parts if p is not None)


def market_anchor(ticker):
    """Tiny verified-fact header for the FINAL assembly (avoids re-sending the
    bulky research/priming blocks while keeping the model's numbers anchored)."""
    t = ticker.upper()
    market = market_for(t)
    fin = load_json(Path(CONFIG["screener_data_dir"]) / "financials" / f"{t}.json")
    if not fin:
        return f"VERIFIED ANCHOR — {t}: financials not provided; keep prior-stage numbers."
    m = fin.get("Calculated_Metrics") or {}
    # Same SEC-TTM preference as format_financial_data: the anchor says "use these exact
    # figures", so the mislabeled yfinance FCF-TTM must not be one of them when the real
    # 10-Q-derived figure exists.
    _fcf_ttm = fin.get("Free_Cash_Flow_TTM")
    try:
        import valuation_backbone as _vb
        _sec = ((_vb._ttm_record(t) or {}).get("fields") or {}).get("fcf")
        if _sec is not None:
            _fcf_ttm = _sec
    except Exception:
        pass
    return (
        f"VERIFIED ANCHOR (use these exact figures; do not alter) — {t}:\n"
        f"  T0 Price {fmt(fin.get('Price'), market, True)} (as of {fin.get('Data_Fetched_Date')}) | "
        f"Mkt Cap {fmt(fin.get('Market_Cap'), market)} | EV {fmt(fin.get('Enterprise_Value_EV'), market)} | "
        f"Shares {fmt(fin.get('Shares_Outstanding'), 'None', False, 0)}\n"
        f"  TTM Rev {fmt(m.get('TTM_Revenue'), market)} | FCF TTM {fmt(_fcf_ttm, market)} | "
        f"Gross Margin {_suf(m.get('TTM_Gross_Margin_%'),'None','%',1)} | "
        f"EV/Sales {_suf(m.get('EV_to_Sales'),'None','x',2)} | "
        f"Core Anchor {_suf(m.get('Core_Anchor_Multiple_0.4Sales_0.4GP'),'None','x',2)}"
    )


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if len(sys.argv) < 2:
        print("usage: python rs2_data.py <TICKER>", file=sys.stderr)
        sys.exit(1)
    print(build_data_context(sys.argv[1]))
