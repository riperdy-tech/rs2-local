"""ix_figures.py - figures read from the inline XBRL of the newest annual filing, where companyfacts lacks them (WO_UV3 part B, RR_UV1 P1).

companyfacts holds only the us-gaap, ifrs-full, dei and srt taxonomies, no fact with a dimension, and lags behind filings. The filing's own
main document (read by ixbrl.parse) holds all of them. Four readings, each used ONLY where the valuation would otherwise be refused for that
figure, never in place of a figure companyfacts carries, and each USED only after a second filed figure agrees:

 1. fill_new_year  a fiscal year the newest annual filing reports that companyfacts has not ingested (the filing is later than the facts):
                   every concept of facts.CONCEPTS, under its own listed tag, from the filing's undimensioned facts. Verified per tag by the
                   filing's prior-year column of the SAME tag against companyfacts' value for that year (a tag with no companyfacts value for the
                   prior year cannot be verified and is not read).
 2. fill_capex     capital spending filed under a company's own (extension) tags: the lines of the cash-flow statement's investing section whose
                   tag names a payment to acquire vessels, property, plant or equipment (CAPEX_WORDS). Verified by the investing section's own
                   arithmetic: every line of the section, as printed, adds to the filed subtotal within the rounding of the printed figures;
                   and against companyfacts' capital spending wherever it also has a year the filing shows.
 3. fill_da        depreciation and amortization filed only with a segment dimension (one member): verified by the prior-year column, net of
                   the amortization, against companyfacts' depreciation for that year.
 4. share_candidates  the diluted weighted-average share count by class of stock, with the diluted EPS of the same class. Not a series: inputs
                   proves each candidate with check_shares against the class's own EPS and uses one that reconciles.

One source per pooled series (WO_UV5): where a reading 2 or 3 supplies capex or D&A, every pooled year of that concept comes from the filing's own
columns. The feed's figures for the same years or for older years are a narrower tag against the statement's line (or a total against a segment's), so they
are not pooled with the filing's: they are dropped, and the engine then refuses the name if the filing's columns hold fewer than the pool's minimum
(inputs.MIN_POOL_YEARS) of years. A feed year under the SAME tag as the filing's one line (same member) is the same concept: it is kept, and must
agree with the filing where both show the year.

Tolerance, everywhere: the rounding of the printed figures (decimals attribute): one printed figure is off by at most half a unit, so a sum of n
figures by n/2 units (the rule inputs.senior_debt already uses). No other threshold exists here; where a figure cannot be verified it is not used.
A cell the filer left untagged is blank, never 0 (a tagged "-" is a filed 0). Every value read is stamped
`ix_read:<concept>:<accession>:<tag>` and a share count `shares_from_ix_class_members:...` in inputs.
"""
import math
import re
from dataclasses import dataclass
from itertools import combinations

from qwen_c import packet, sec_store
from qwen_c.value import ixbrl

IX_FIGURES_VERSION = "m3q.ix_figures.v9"   # v8 2027-01-02 a convertible note due this year is owed until the month it falls due. v7 2026-12-31 long-term notes under any name among the debt lines of the balance sheet. v6 2026-12-29 a figure repeated in the text in coarser rounding is one figure (_agreed). v5 2026-12-29 fill_preferred. v4 2026-12-26 convertible_notes; medium-term notes are debt lines. v3 2026-12-25 sheet_debt, the debt lines the balance sheet prints. v2 WO_UV5: a pooled series read from the filing comes from the filing's columns alone
STAMP = "ix_read"
SHARES_STAMP = "shares_from_ix_class_members"
ANNUAL_DAYS = (350, 380)         # facts.py: a fiscal year
CLASS_AXIS = "StatementClassOfStockAxis"

# Capital spending lines of the cash-flow statement, by the words of the tag name: a payment word and an asset word, and nothing else. A tag with
# any other word (Leaseback, DryDock, Securities, Business, Subsidiaries, Proceeds, Sale, ...) is not read: the line is then not capital spending
# for this reading, and the investing arithmetic still holds without it.
PAYMENT_WORDS = {"Payments", "Payment", "Purchase", "Purchases", "Investment", "Investments", "Additions", "Addition", "Acquire", "Acquisition",
                 "Acquisitions", "Expenditure", "Expenditures"}
ASSET_WORDS = {"Vessel", "Vessels", "Property", "Plant", "Equipment", "Aircraft", "Rig", "Rigs", "Fleet", "Ship", "Ships", "Productive", "Assets",
               "Machinery", "Software", "Buildings", "Building", "Systems"}
FILLER_WORDS = {"To", "For", "Of", "In", "And", "Other", "Under", "Construction", "Including", "Attached", "Time", "Charter", "Agreements", "Classified",
                "As", "Investing", "Activities", "Capital", "Newbuilding", "Newbuildings", "Advances", "Water", "Waste", "Using", "Company", "Funds"}
CAPEX_WORDS = PAYMENT_WORDS | ASSET_WORDS | FILLER_WORDS
_WORD = re.compile(r"[A-Z][a-z0-9]*|[A-Z]+(?![a-z])")
OPERATING_TOTAL = re.compile(r"(NetCash.*Operating|CashFlowsFromUsedIn.*Operating)")
INVESTING_TOTAL = re.compile(r"(NetCash.*Investing|CashFlowsFromUsedIn.*Investing)")


@dataclass
class Source:
    """The newest annual filing's parsed main document and what identifies it."""
    doc: object
    accession: str
    form: str
    filed: str
    report_date: str
    url: str


def filing_row(subs, T):
    """The newest annual filing effective by T that names a period and a primary document (facts.latest_annual_period's choice), or None."""
    from qwen_c.value.facts import ANNUAL_FORMS
    rows = [r for r in packet._filing_rows(subs) if r["form"] in ANNUAL_FORMS and r["effective"] and r["effective"] <= T and r.get("report_date")]
    rows = [r for r in rows if r["report_date"] == max(x["report_date"] for x in rows)]
    return max(rows, key=lambda r: (r["accepted"], r["accession"]), default=None) if rows else None


def document_url(cik, row):
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{row['accession'].replace('-', '')}/{row['primary_document']}"


def load(cik, subs, T, *, online, root=None):
    """The Source of the newest annual filing, read through sec_store, or None when there is no such filing or its document is not in the store
    (and, offline, cannot be fetched): the readings below are then not made, and the old refusals stand."""
    row = filing_row(subs, T)
    if row is None or not row.get("primary_document"):
        return None
    url = document_url(cik, row)
    try:
        html = sec_store.get(url, online=online, root=root).decode("utf-8", "ignore")
    except (sec_store.StoreError, ValueError):
        return None
    return Source(ixbrl.parse(html), row["accession"], row["form"], row["filed"], row["report_date"], url)


# ---------------------------------------------------------------------------------------------------------------- floor plans (A5, 2026-12-25)
FLOOR_NOTES = re.compile(r"floorplan\w*(payable|notes)|(payable|notes)\w*floorplan", re.I)
FLOOR_NOT_NOTES = re.compile(r"increase|decrease|deposit|assistance|interest|rate|proceeds|repay|policy|text|maximum|capacity", re.I)
FLOOR_INTEREST = re.compile(r"(interestexpense\w*floorplan|floorplan\w*interestexpense)\w*", re.I)


def balance_lines(cik, subs, T, assets, *, online, root=None):
    """What the newest annual filing's own document says of the debt, {} where it has none: floor_plan_series (what a dealer owes the lenders of its inventory,
    and the interest on it; dealers file both under names of their own, which companyfacts leaves out), sheet_debt and "_convertibles" (convertible_notes at the
    newest of the year ends, as of T). `assets`: {end: filed total assets}.
    A network error is the caller's: without the reading the interest would be taken for the debt's."""
    row = filing_row(subs, T)
    if row is None or not row.get("primary_document"):
        return {}
    try:
        html = sec_store.get(document_url(cik, row), online=online, root=root).decode("utf-8", "ignore")
    except (sec_store.StoreError, ValueError):
        if online:
            raise
        return {}
    doc = ixbrl.parse(html)
    notes = convertible_notes(doc, max(assets), T, html) if assets else []
    return {**(floor_plan_series(doc, row["form"]) if "floorplan" in html.lower() else {}), **sheet_debt(doc, assets, row["form"]), **({"_convertibles": notes} if notes else {})}


def floor_plan_series(doc, form):
    """The figures without dimensions: every balance by year end (trade and non-trade notes added up; a total filed beside its parts is taken alone) and
    the annual interest."""
    notes, paid = {}, {}
    for f in doc.facts:
        name = f.name.split(":")[-1]
        if f.dims or f.value is None or f.unit != "USD":
            continue
        if f.start is None and FLOOR_NOTES.search(name) and not FLOOR_NOT_NOTES.search(name):
            notes.setdefault(f.end, {})[name] = abs(f.value)
        elif _is_flow(f) and FLOOR_INTEREST.fullmatch(name):
            paid.setdefault(f.end, {})[name] = abs(f.value)
    def total(parts):
        big, whole = max(parts.values()), sum(parts.values())
        return big if len(parts) > 1 and abs(whole - 2 * big) <= 0.001 * big else whole
    series = lambda d, pick: {"values": [{"end": e, "value": pick(p), "tag": "+".join(sorted(p)), "form": form} for e, p in sorted(d.items())]}      # noqa: E731
    return {k: series(d, pick) for k, d, pick in (("floor_plan_notes", notes, total), ("floor_plan_interest", paid, lambda p: max(p.values()))) if d}


# ---------------------------------------------------------------------------------- debt as the balance sheet prints it (A5, 2026-12-25)
SHEET_DEBT = re.compile(r"debt|notespayable|termnotes|seniornotes|notesdue|notesandloans|convertible|loan|borrowing|commercialpaper|lines?ofcredit|creditfacilit|bond|debenture|mortgage|"
                        r"financelease|capitallease|financingobligation|subordinated", re.I)
SHEET_NOT_DEBT = re.compile(r"receivable|securities|heldforsale|prepaid|preferred|commonstock|asset|investment|tax|interestpayable|accruedinterest|otherthan|fairvalue|operating|"
                            r"deferred|floorplan|warehouse|futureroyalt|futurerevenue|assessment|communitydevelopment|performance", re.I)
SHEET_TOTAL = re.compile(r"total|^(DebtAndCapitalLeaseObligations|LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities|DebtLongtermAndShorttermCombinedAmount|LongTermDebt|Borrowings)$", re.I)
SHEET_CURRENT = re.compile(r"(?<!non)current|shortterm|commercialpaper", re.I)


def sheet_debt(doc, assets, form):
    """{"debt_on_balance_sheet": series, "debt_on_balance_sheet_current": series}: for each year end of `assets` ({end: filed total assets}) the debt lines
    printed between total assets and total liabilities and equity, a company's own tags included, added up; 0.0 where the balance sheet is read and
    prints none. companyfacts leaves out a line under a company's own tag, and one listed debt tag says nothing of a second line beside it (a
    convertible note next to the loans). Not debt here: floor plans (floor_plan above), the credit lines a mortgage arm funds the loans it is about to
    sell with (those loans are not counted as cash either), and royalties sold (their interest is held as a recurring cost)."""
    out = {"debt_on_balance_sheet": [], "debt_on_balance_sheet_current": []}
    for end, total in sorted(assets.items()):
        at = [(f.name.split(":")[-1], f) for f in doc.facts if f.start is None and f.end == end and f.value is not None]
        last = next((i for i, (n, f) in enumerate(at) if not f.dims and n in ("LiabilitiesAndStockholdersEquity", "EquityAndLiabilities") and f.value == total), None)
        first = [i for i, (n, f) in enumerate(at[:last or 0]) if not f.dims and n == "Assets" and f.value == total and f.unit == at[last][1].unit]
        if not first:
            continue
        part = [(n, f) for n, f in at[first[-1] + 1:last] if f.unit == at[last][1].unit and f.value and SHEET_DEBT.search(n) and not SHEET_NOT_DEBT.search(n)]
        whole = {n for n, f in part if not f.dims}                          # a detail of a line printed beside it is inside that line
        lines = list({(n, f.dims): (n, f) for n, f in part if not f.dims or n not in whole}.values())
        for x in [x for x in lines if SHEET_TOTAL.search(x[0])]:              # a total printed under its parts
            rest = [f for n, f in lines if f is not x[1] and 0 < f.value < x[1].value][:12]
            if any(abs(sum(f.value for f in c) - x[1].value) <= sum(_half_unit(f.decimals) for f in (x[1], *c)) for k in range(2, len(rest) + 1) for c in combinations(rest, k)):
                lines = [y for y in lines if y is not x]
        for k, xs in (("debt_on_balance_sheet", lines), ("debt_on_balance_sheet_current", [x for x in lines if SHEET_CURRENT.search(x[0])])):
            out[k].append({"end": end, "value": float(sum(f.value for _, f in xs)), "tag": "+".join(sorted({n for n, _ in xs})), "form": form})
    return {k: {"values": v} for k, v in out.items() if v}


# ------------------------------------------------------------------------------------------- notes that can be turned into shares (2026-12-26)
CONVERTIBLE = re.compile(r"convert|exchangeable", re.I)
CONVERSION_PRICE = "DebtInstrumentConvertibleConversionPrice1"
CONVERSION_CAP = re.compile(r"^(?=.*(price|strike))(?=.*capped?call)|^derivativecapprice$|effectiveconversionprice$", re.I)
NOTE_OWED = re.compile(r"^(LongTermDebt|LongTermDebtGross|DebtInstrumentCarryingAmount|ConvertibleDebt|ConvertibleLongTermNotesPayable|ConvertibleNotesPayable|NotesPayable|SeniorNotes)$")
NOTE_OWED_WHOLE = re.compile(r"^Convertible(Debt|NotesPayable|LongTermNotesPayable|SubordinatedDebt)(Net)?(Noncurrent|Current)?$")
NOTE_FACE = "DebtInstrumentFaceAmount"


MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def month_due(name, year, html):
    """The month a note due in `year` falls due: from its name, else from the filing's text where the one month of that year it names a little after the word convertible; or None."""
    near = [i for i, m in enumerate(MONTHS, 1) if re.search(m + r"(\d{1,2})?,?" + str(year), name)]
    if not near and html:
        text = re.sub(r"(&#160;|&nbsp;|\s)+", " ", re.sub(r"<[^>]+>", " ", html))
        said = re.finditer(rf"\b(?:due|matur\w+)\b[^.]{{0,60}}?\b({'|'.join(MONTHS)}) (?:\d{{1,2}} ?, ?)?{year}\b", text)
        near = [MONTHS.index(m.group(1)) + 1 for m in said if "onvertible" in text[max(0, m.start() - 1500):m.start()]]
    return near[0] if len(set(near)) == 1 else None


def convertible_notes(doc, end, T, html=""):
    """[{"name", "conversion_price", "principal", "cap"}] of the convertible notes the annual filing shows owed at `end` (its fiscal-year end), dearest
    conversion last. A note is the member of the debt axis its conversion price is filed under; its principal is the amount owed under the same
    member at `end` (or, for the only such note, the balance sheet's own convertible line), at the face amount where the two are within 10%. `cap`:
    the price up to which bought calls hand the new shares back, where one is filed. Left out: a note whose name says it fell due in a year before T's, or in
    T's own in a month before T's (month_due; no month known: still owed, as the filing shows it); a price filed
    for a redemption period or an end of a range (some file the price the notes are called at, 101.7% of par, under the conversion price's tag); and a note
    not named convertible where the filing gives no conversion ratio either."""
    member = lambda f: next((m.split(":")[-1] for ax in ("DebtInstrumentAxis", "LongtermDebtTypeAxis") for a, m in f.dims if a.split(":")[-1] == ax), None)     # noqa: E731
    prices = {}
    for f in doc.facts:
        if (f.name.split(":")[-1] == CONVERSION_PRICE and f.unit == "USD/shares" and f.value and f.value > 0 and member(f)
                and not any(a.split(":")[-1] in ("DebtInstrumentRedemptionPeriodAxis", "RangeAxis") for a, _ in f.dims)):
            prices.setdefault(member(f), []).append(f)
    dollars = [f for f in doc.facts if f.unit == "USD" and f.start is None and f.value and f.value >= 1e6 and not any("FairValue" in a or "FairValue" in m for a, m in f.dims)]
    owed = {m: [f for f in dollars if member(f) == m and f.end == end] for m in prices}
    kinds = {m: max([f.value for f in fs if NOTE_OWED.match(f.name.split(":")[-1])], default=None) or
             max([f.value for f in fs if f.name.split(":")[-1] == NOTE_FACE], default=None) for m, fs in owed.items()}
    due = lambda m: next((int(y) for y in re.findall(r"20[2-5]\d", m)), None)                       # noqa: E731
    ratio = any(f.name.split(":")[-1] == "DebtInstrumentConvertibleConversionRatio1" and f.value for f in doc.facts)
    gone = lambda m: due(m) is not None and (due(m) < T.year or (due(m) == T.year and (month_due(m, T.year, html) or T.month) < T.month))                                 # noqa: E731
    live = [m for m in prices if (CONVERTIBLE.search(m) or (kinds[m] and ratio)) and not gone(m)]
    if len(live) == 1 and not kinds[live[0]]:
        whole = {f.name: f.value for f in dollars if not f.dims and f.end == end and NOTE_OWED_WHOLE.match(f.name.split(":")[-1])}
        kinds[live[0]] = sum(whole.values()) or None
    caps = [f for f in doc.facts if CONVERSION_CAP.search(f.name.split(":")[-1]) and f.unit in ("USD/shares", "USD") and f.value]        # some file it in plain dollars
    out = []
    for m in live:
        if not kinds[m]:
            continue
        newest = max(f.end for f in prices[m])
        price = min(f.value for f in prices[m] if f.end == newest)
        face = [f.value for f in dollars if member(f) == m and f.name.split(":")[-1] == NOTE_FACE and abs(f.value / kinds[m] - 1) <= 0.10]
        cap = [f.value for f in caps if price < f.value <= 3 * price and (member(f) == m or (len(live) == 1 and member(f) is None))]
        out.append({"name": m, "conversion_price": price, "principal": max([kinds[m], *face]), "cap": min(cap) if cap else None})
    return sorted(out, key=lambda x: x["conversion_price"])


# ---------------------------------------------------------------------------------------------------------------- helpers
def _is_flow(f):
    d = ixbrl.duration_days(f)
    return f.start is not None and d is not None and ANNUAL_DAYS[0] <= d <= ANNUAL_DAYS[1]


def _in_kind(f, kind):
    return _is_flow(f) if kind == "flow" else f.start is None


def _unit_ok(f, unit):
    return f.unit == unit


def _half_unit(dec):
    """Half the unit a figure printed with `decimals` is rounded to (0 when it is exact or the precision is not stated)."""
    return 0.5 * 10.0 ** (-dec) if dec is not None else 0.0


def _coarsest(facts):
    """The decimals of the coarsest-printed of the facts (None when any is exact or states no precision: no rounding is allowed)."""
    ds = [f.decimals for f in facts]
    return None if any(d is None for d in ds) else min(ds)


def _unique(facts):
    """The one value the facts agree on, or None when they differ (a figure stated twice with the same value is one figure)."""
    return _agreed(facts)[0]


def _agreed(facts):
    """(value, decimals) of a figure printed once or more, or (None, None) where the printings differ. 2026-12-29: a statement in thousands beside a text in millions
    is one figure: the finest printing is taken where every coarser one is that value rounded to its own unit."""
    if not facts:
        return None, None
    if len({f.value for f in facts}) == 1:
        return facts[0].value, _coarsest(facts)
    fine = max((math.inf if f.decimals is None else f.decimals) for f in facts)
    best = {f.value for f in facts if (math.inf if f.decimals is None else f.decimals) == fine}
    if len(best) != 1:
        return None, None
    v = best.pop()
    return (v, None if fine == math.inf else fine) if all(abs(f.value - v) <= _half_unit(f.decimals) for f in facts) else (None, None)


def _prior_end(target, ends):
    """The end among `ends` that closes the fiscal year before `target` (350 to 380 days earlier), or None."""
    from datetime import date
    t = date.fromisoformat(target)
    c = [e for e in ends if ANNUAL_DAYS[0] <= (t - date.fromisoformat(e)).days <= ANNUAL_DAYS[1]]
    return max(c) if c else None


def _value(src, concept, end, start, value, tag, stamp_tag):
    return {"end": end, "start": start, "value": value, "tag": tag, "accn": src.accession, "form": src.form, "filed": src.filed,
            "stamp": f"{STAMP}:{concept}:{src.accession}:{stamp_tag}"}


def _add(out, absent, concept, vals, years):
    d = out.setdefault(concept, {"tags": [], "values": []})
    d["values"] = sorted(d["values"] + vals, key=lambda v: v["end"])[-years:]
    d["tags"] = sorted({v["tag"] for v in d["values"]})
    absent.pop(concept, None)


def _replace(out, absent, concept, vals, keep, years):
    """WO_UV5: the series of `concept` becomes `vals` (read from the filing) plus the feed's own values `keep` (the same concept), the latest `years`."""
    out[concept] = {"tags": [], "values": []}
    _add(out, absent, concept, list(vals) + list(keep), years)


def fill_preferred(out, absent, src, years):
    """The balance of the preferred stock from the statement of changes in equity (StockholdersEquity of the member PreferredStockMember, no other dimension),
    for a company that files it only by series, which companyfacts leaves out (2026-12-29: its whole equity was then taken for the common holders'). Every year
    end the statement shows; an amount shown twice must be the same."""
    got = {}
    for f in src.doc.facts:
        if (f.name == "us-gaap:StockholdersEquity" and f.start is None and f.unit == "USD" and f.value is not None and len(f.dims) == 1
                and [x.split(":")[-1] for x in f.dims[0]] == ["StatementEquityComponentsAxis", "PreferredStockMember"]):
            got.setdefault(f.end, []).append(f)
    vals = [_value(src, "preferred_equity", e, None, v, "StockholdersEquity", "StockholdersEquity[PreferredStockMember]") for e, fs in sorted(got.items()) for v in [_unique(fs)] if v is not None]
    if vals:
        _add(out, absent, "preferred_equity", vals, years)
    return [v["end"] for v in vals]


def _same_tag_as(concept, tag, names):
    """Whether the feed's `tag` (a local name, as the facts store it) is the one filed line `names` holds: a single tag, undimensioned, the same name."""
    from qwen_c.value.facts import CONCEPTS, ITEM_SUBSTITUTES
    if len(names) != 1:
        return False
    full = {f"{tax}:{t}" for tax, t, _ in CONCEPTS[concept][1] if t == tag}
    full |= {f"{tax}:{t}" for tax, t, _, _ in ITEM_SUBSTITUTES.get(concept, []) if t == tag}
    return next(iter(names)) in full


# ---------------------------------------------------------------------------------------------------------------- 1. a year not ingested
def fill_new_year(out, absent, src, cf_value, concepts, max_concepts, years):
    """Reading 1. The fiscal year `src.report_date` is the newest annual report and `out` ends earlier. For each concept, the first listed tag
    (the facts' priority; for max_concepts the largest verified value) whose undimensioned fact for that year is read, once the same tag's
    prior-year column agrees with companyfacts' value (cf_value(taxonomy, tag, unit, kind, end)) within the rounding of the printed figure.
    Returns the concepts read."""
    target, done = src.report_date, []
    byname = {}
    for f in src.doc.facts:
        if not f.dims:
            byname.setdefault(f.name, []).append(f)
    for concept, (kind, tags) in concepts.items():
        if target in {v["end"] for v in (out.get(concept) or {}).get("values", [])}:
            continue
        verified = []
        for pri, (tax, tag, unit) in enumerate(tags):
            fs = [f for f in byname.get(f"{tax}:{tag}", []) if _in_kind(f, kind) and _unit_ok(f, unit)]
            cur = [f for f in fs if f.end == target]
            prior = _prior_end(target, {f.end for f in fs})
            if not cur or prior is None:
                continue
            v, (p, dec) = _unique(cur), _agreed([f for f in fs if f.end == prior])
            ref = cf_value(tax, tag, unit, kind, prior)
            if v is None or p is None or ref is None or abs(p - ref) > _half_unit(dec):
                continue
            verified.append((pri, v, cur[0], tax, tag))
        if verified:
            pri, v, f, tax, tag = (max(verified, key=lambda x: (x[1], -x[0])) if concept in max_concepts else min(verified, key=lambda x: x[0]))
            _add(out, absent, concept, [_value(src, concept, target, f.start, v, tag, f"{tax}:{tag}")], years)
            done.append(concept)
    return done


# ---------------------------------------------------------------------------------------------------------------- 2. capital spending
def _words(local):
    return _WORD.findall(local)


def is_capex_tag(name):
    """Whether the tag (prefix:LocalName) names a payment to acquire vessels, property, plant or equipment, by the words of CAPEX_WORDS only."""
    w = _words(name.split(":")[-1])
    s = set(w)
    return bool(w) and (s <= CAPEX_WORDS and bool(s & PAYMENT_WORDS) and bool(s & ASSET_WORDS) or s in PLAIN_CAPEX)


PLAIN_CAPEX = ({"Capital", "Expenditures"}, {"Proceeds", "Payments", "From", "Capital", "Expenditures"}, {"Payments", "For", "Capital", "Expenditures"})


def investing_section(doc):
    """[(table, first row, subtotal row)] of every cash-flow table with an investing subtotal after an operating subtotal. The section is the
    rows strictly between the two; its facts are the undimensioned annual ones."""
    inv = [f for f in doc.facts if not f.dims and f.row is not None and INVESTING_TOTAL.search(f.name) and _is_flow(f)]
    out = []
    for t in sorted({f.table for f in inv}):
        ir = min(f.row for f in inv if f.table == t)
        ops = [f.row for f in doc.facts if f.table == t and not f.dims and f.row is not None and f.row < ir and OPERATING_TOTAL.search(f.name) and _is_flow(f)]
        if ops:
            out.append((t, max(ops), ir))
    return out


def _shown(f):
    """The figure's contribution to a subtotal as printed: negative in parentheses, else positive (whatever the tag's sign says)."""
    return -abs(f.value) if f.neg else abs(f.value)


def fill_capex(out, absent, src, keep, note=None):
    """Reading 2. Capital spending, from the fiscal years of the newest filing's cash-flow statement. Used only for a statement where, for each year
    read, (a) every investing line adds to the filed subtotal within the rounding of the printed figures, (b) every capital-spending row has a tagged
    cell for the year (an untagged cell is blank: the year is not read), (c) each such line is printed as a payment (or is a tagged 0), and (d) where
    `out` carries capex for a year the filing shows under the SAME tag as the filing's one line, the two agree within the rounding. It is used only
    where it adds a year `out` lacks. WO_UV5: the series then holds the filing's years only (every pooled year of one concept from one source);
    the feed's years under another tag are dropped, those under the same tag stay. Returns the years read. `keep`: how many fiscal years a series
    keeps. `note`, if given, receives {"capex": {"read": [...], "dropped": [...]}} for the refusal's wording."""
    have = {v["end"]: v for v in (out.get("capex") or {}).get("values", [])}
    for table, lo, hi in investing_section(src.doc):
        rows = {}
        for f in src.doc.facts:
            if f.table == table and f.row is not None and lo < f.row < hi and not f.dims and _is_flow(f):
                rows.setdefault(f.row, []).append(f)
        sub = [f for f in src.doc.facts if f.table == table and f.row == hi and not f.dims and _is_flow(f)]
        cap_rows = {r: fs for r, fs in rows.items() if any(is_capex_tag(f.name) for f in fs)}
        if not cap_rows:
            continue
        years, names_all = {}, set()
        for s in sub:
            col = [f for fs in rows.values() for f in fs if (f.start, f.end) == (s.start, s.end)]
            tol = (len(col) + 1) / 2 * max(_half_unit(f.decimals) * 2 for f in col + [s]) if col else 0.0
            if abs(sum(_shown(f) for f in col) - _shown(s)) > tol:
                continue                                                  # the section does not add up for this year: not read
            cells = {r: [f for f in fs if (f.start, f.end) == (s.start, s.end) and is_capex_tag(f.name)] for r, fs in cap_rows.items()}
            if any(len(c) != 1 for c in cells.values()):
                continue                                                  # a blank cell (or two figures) in a capital-spending row
            cells = {r: c[0] for r, c in cells.items()}
            if any(f.value != 0 and not f.neg for f in cells.values()):
                continue                                                  # a capital-spending line printed as a receipt
            total = sum(abs(f.value) for f in cells.values())
            names_all |= {f.name for f in cells.values()}
            years[s.end] = (s.start, total, sorted({f.name for f in cells.values()}), tol)
        if not years:
            continue
        same = {e: v for e, v in have.items() if _same_tag_as("capex", v["tag"], names_all)}          # the feed's years that are the filing's own line
        if any(e in years and abs(v["value"] - years[e][1]) > years[e][3] for e, v in same.items()):
            continue                                                      # a same-tag figure that disagrees with the filing: the whole reading is rejected
        if not [e for e in years if e not in have]:
            continue
        dropped = sorted(e for e in have if e not in same and e not in years)
        _replace(out, absent, "capex", [_value(src, "capex", e, st, tot, "+".join(n.split(":")[-1] for n in names), "+".join(names))
                                        for e, (st, tot, names, _) in sorted(years.items()) if e not in same], list(same.values()), keep)
        if note is not None:
            note["capex"] = {"read": sorted(years), "dropped": dropped}
        return [e for e in sorted(years) if e not in have]
    return []


# ---------------------------------------------------------------------------------------------------------------- 3. depreciation and amortization with one segment
def fill_da(out, absent, src, excludes, keep, note=None):
    """Reading 3. us-gaap:DepreciationAndAmortization filed only with one dimension member (a company with one reportable segment files its total
    that way). Read when for every earlier year the filing shows that `out` also carries (at least one) the figure, net of the filed amortization,
    equals `out`'s depreciation net of the same amortization (`excludes`: the D&A tags that already exclude amortization) within the rounding of the
    printed figures, and it adds a year `out` lacks. One member only, the same in every year. WO_UV5: the series then holds the filing's years only
    (the feed's years are a different quantity from a segment's total, whatever the arithmetic of the years that were checked). Returns the years read;
    `note` as for fill_capex."""
    name = "us-gaap:DepreciationAndAmortization"
    by_end = {}
    for f in src.doc.facts:
        if f.name == name and f.unit == "USD" and _is_flow(f) and len(f.dims) == 1:
            by_end.setdefault(f.end, []).append(f)
    members = {f.dims for fs in by_end.values() for f in fs}
    if len(members) != 1 or any(_unique(fs) is None for fs in by_end.values()):
        return []
    da = {v["end"]: v for v in (out.get("da") or {}).get("values", [])}
    am = {v["end"]: v["value"] for v in (out.get("amortization") or {}).get("values", [])}
    seen = 0
    for e, fs in by_end.items():
        if e in da and e in am:
            cf_org = da[e]["value"] - (0.0 if da[e]["tag"] in excludes else am[e])
            if abs((_unique(fs) - am[e]) - cf_org) > _half_unit(_coarsest(fs)) * 2:
                return []
            seen += 1
    new = [e for e in by_end if e not in da]
    if not seen or not new:
        return []
    dim = "+".join(f"{a}={m}" for a, m in next(iter(members)))
    _replace(out, absent, "da", [_value(src, "da", e, fs[0].start, _unique(fs), "DepreciationAndAmortization", f"{name}[{dim}]") for e, fs in sorted(by_end.items())], [], keep)
    if note is not None:
        note["da"] = {"read": sorted(by_end), "dropped": sorted(e for e in da if e not in by_end)}
    return sorted(new)


DA_WORDS = {"Depreciation", "Amortization", "Depletion", "And", "Of", "Intangible", "Intangibles", "Asset", "Assets", "Property", "Plant", "Equipment", "Expense", "Total", "Leasehold", "Improvements"}


def is_da_tag(name):
    """Whether the tag names depreciation and amortization together and nothing else (an impairment in it, or the cost of borrowing, is another word)."""
    local = re.sub(r"(Excluding\w*(Financ|Debt)\w*|IncludingDiscontinuedOperations)$", "", name.split(":")[-1])         # what it leaves out is the cost of borrowing: nothing else in it
    s = set(_words(local))
    return s <= DA_WORDS and {"Depreciation", "Amortization"} <= s


def fill_da_line(out, absent, src, keep, note=None):
    """Reading 3b (2027-01-02). Depreciation and amortization from the one line of the cash-flow statement that adds both back under a name companyfacts does not hold or our
    list does not know: read for each year whose operating lines add to the filed subtotal, where it adds a year `out` lacks. A section with two such lines is not read. The series
    then holds the filing's years only. Returns the years read."""
    have = {v["end"] for v in (out.get("da") or {}).get("values", [])}
    for table, hi in sorted({(f.table, f.row) for f in src.doc.facts if not f.dims and f.row is not None and OPERATING_TOTAL.search(f.name) and _is_flow(f)}):
        cells = [f for f in src.doc.facts if f.table == table and f.row is not None and f.row < hi and not f.dims and _is_flow(f)]
        rows = {f.row for f in cells if is_da_tag(f.name)}
        if len(rows) != 1:
            continue
        years = {}
        for s in [f for f in src.doc.facts if f.table == table and f.row == hi and not f.dims and _is_flow(f)]:
            col = [f for f in cells if (f.start, f.end) == (s.start, s.end)]
            line = [f for f in col if f.row in rows]
            tol = (len(col) + 1) / 2 * max(_half_unit(f.decimals) * 2 for f in col + [s])
            if len(line) == 1 and line[0].value > 0 and not line[0].neg and _adds_up(col, s, tol):
                years[s.end] = line[0]
        if not [e for e in years if e not in have]:
            continue
        _replace(out, absent, "da", [_value(src, "da", e, f.start, f.value, f.name.split(":")[-1], f.name) for e, f in sorted(years.items())], [], keep)
        if note is not None:
            note["da"] = {"read": sorted(years), "dropped": sorted(e for e in have if e not in years)}
        return sorted(e for e in years if e not in have)
    return []


def _adds_up(col, total, tol):
    """Whether the lines of a section add to its subtotal as printed, subtotals inside it left out: the profit it starts from may be split into parts, and "total adjustments" may be printed."""
    lines = sorted(col, key=lambda f: f.row)
    if abs(sum(_shown(f) for f in lines) - _shown(total)) <= tol:
        return True
    return any(abs(sum(_shown(f) for f in lines if f is not x) - _shown(total)) <= tol for x in lines)


# ---------------------------------------------------------------------------------------------------------------- 4. class-of-stock share counts
def insurers_capital(cik, subs, T, end, *, online=False, root=None):
    """The largest regulator's capital the newest annual document prints for its insurers at `end`, or None: a company may file it only for a group of them (a dimension), which
    companyfacts leaves out."""
    src = load(cik, subs, T, online=online, root=root)
    return max((f.value for f in src.doc.facts if f.name == "us-gaap:StatutoryAccountingPracticesStatutoryCapitalAndSurplusBalance" and f.end == end and f.start is None
                and f.unit == "USD"), default=None) if src else None


COVER_PROOF = 0.10          # the cover's count against the quarter's own average count (27 filers measured 2027-01-02: 25 within 3%, two that bought back heavily within 7%)


def cover_shares(doc, end):
    """{"value", "classes", "average"}: the shares outstanding on the cover of a quarterly report that gives them by class of stock, added up, or None.
    A member that is the sum of the others is the total and not a class; figures of a subsidiary or co-registrant carry another dimension and are not read.
    Proven against the average basic count behind the earnings a share of the quarter ending `end` in the same filing (by class where it is filed so): units
    or votes without a share in the profits are not in that count, and the sum is then not used."""
    def counts(names, keep):
        plain, classes = [], {}
        for f in doc.facts:
            if f.name in names and f.unit == "shares" and f.value is not None and keep(f):
                if not f.dims:
                    plain.append(f)
                elif len(f.dims) == 1 and f.dims[0][0].split(":")[-1] == CLASS_AXIS:
                    classes.setdefault(f.dims[0][1], []).append(f)
        got = {m: _unique(fs) for m, fs in classes.items()}
        if any(v is None for v in got.values()):
            return None, 0
        total = sum(got.values())
        if len(got) > 2:
            whole = [m for m, v in got.items() if v > 0 and abs(total - 2 * v) <= 1e-6 * v]
            if whole:
                total, got = got[whole[0]], {m: v for m, v in got.items() if m != whole[0]}
        one = _unique(plain) if plain else None
        return (one, 1) if one else (total, len(got)) if total > 0 else (None, 0)
    value, n = counts(("dei:EntityCommonStockSharesOutstanding",), lambda f: f.start is None)
    quarter = lambda f: f.end == end and f.start is not None and 75 <= ixbrl.duration_days(f) <= 120           # noqa: E731
    average, _ = counts(BASIC_COUNTS, quarter)
    if not value or not average or abs(value / average - 1) > COVER_PROOF:
        return None
    return {"value": value, "classes": n, "average": average}


BASIC_COUNTS = ("us-gaap:WeightedAverageNumberOfSharesOutstandingBasic", "us-gaap:WeightedAverageNumberOfShareOutstandingBasicAndDiluted")


def interim_cover(cik, subs, accession, end, *, online=False, root=None):
    """cover_shares of the filing `accession`'s own document, or None (also where the document cannot be had: the base year's count then stands, and says so)."""
    row = next((r for r in packet._filing_rows(subs) if r["accession"] == accession and r.get("primary_document")), None)
    if row is None:
        return None
    try:
        html = sec_store.get(document_url(cik, row), online=online, root=root).decode("utf-8", "ignore")
    except (sec_store.StoreError, ValueError):
        return None
    return cover_shares(ixbrl.parse(html), end)


def share_candidates(doc, end):
    """The ways the diluted weighted-average share count of the fiscal year `end` can be read from the class-of-stock members, each with the EPS
    it is to be proven against: [{"members": [...], "shares": n, "eps": x}]. A single member with both its shares and its diluted EPS; and the sum
    of every member that files shares, where each of them files the same diluted EPS (a sum has one EPS to answer to). A member without an EPS is
    not a candidate (nothing proves it). Only contexts whose one dimension is the class of stock are read."""
    def by_member(name, unit):
        got = {}
        for f in doc.facts:
            if (f.name == name and f.end == end and _is_flow(f) and f.unit == unit and len(f.dims) == 1 and f.dims[0][0].split(":")[-1] == CLASS_AXIS):
                got.setdefault(f.dims[0][1], []).append(f)
        return {m: _unique(fs) for m, fs in got.items()}
    sh = {m: v for m, v in by_member("us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding", "shares").items() if v is not None and v > 0}
    eps = {m: v for m, v in by_member("us-gaap:EarningsPerShareDiluted", "USD/shares").items() if v is not None}
    out = [{"members": [m], "shares": sh[m], "eps": eps[m]} for m in sorted(sh) if m in eps and eps[m] != 0]
    if len(sh) > 1 and all(m in eps for m in sh) and len({eps[m] for m in sh}) == 1 and eps[next(iter(sh))] != 0:
        out.append({"members": sorted(sh), "shares": sum(sh.values()), "eps": eps[next(iter(sh))]})
    return out
