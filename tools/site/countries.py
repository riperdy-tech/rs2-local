"""countries.py - where a company's sales are made, for the charge of qwen_c/value/country.py (B4, operator 2026-12-25).

Asked once per annual report and kept in <main checkout>/cache/countries/<TICKER>.json; a valuation only reads it. Code picks the passages of the whole report
that speak of places; the reader copies the table that splits the year's sales by place, says what its places stand for, and quotes both; code checks the
quotes, the digits and that the rows add up to the total, and decides which rows count:

    natural_resources    where the mines, wells, land or plants are (the risk sits there, not where a world-priced good is bought)
    work_done_elsewhere  where the customers are. A table by place of work is not used for that (the clients pay in dollars from elsewhere); where the filing does
                         not say where the customers are, that table counts at WORK_WEIGHT
    all others           the table of sales; without one, the places the filing says in words, what is elsewhere by a printed percentage (or MOST)

The legal seat of the company is never a place. A filing that gives no split and no statement gets no charge, and the page says so."""
import json
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from interest_from_filing import _printed, digits_in_quote  # noqa: E402
from qwen_c import contract, packet as P, runner, sec_store  # noqa: E402
from qwen_c.value import coe, country  # noqa: E402

COUNTRIES_VERSION = "countries.v1 2026-12-25"
WORK_WEIGHT = .5                        # the upper end of the outside review's 25 to 50% for the place of work alone (2026-12-25)
STANDS_FOR = ("customers", "selling_unit", "work_done", "assets", "not_stated")
EARNS_BY = ("sells_to_customers", "work_done_elsewhere", "natural_resources")
ADDS_UP = .03
MOST = .25                              # "most of our clients are in A, the others in B", with no figure: B's part, half-way between none and half
UNITS = {"units": 1.0, "thousands": 1e3, "millions": 1e6, "billions": 1e9}
CAP, BUSINESS_CAP = 40_000, 6_000

SYSTEM = ("You read one company's annual report to find where in the world it earns its sales. Answer only from the evidence given in this conversation. "
          "What the evidence does not say is not known.")
QUESTION = """QUESTION. For the fiscal year ended {period}, where are the company's sales made?

What the region names mean here: Western Europe also holds Turkey, Cyprus and Greece; Eastern Europe also holds Russia, Ukraine, the Caucasus and Central Asia; Middle East holds Israel and the Gulf; Asia holds China, India, Japan and South-East Asia; North America is ONLY the United States and Canada; Mexico belongs to Central and South America.

1. rows: copy the one table that splits the company's TOTAL sales (revenue) of that year by place, the most detailed one there is, one row for each place, that year's figures only, leaving out subtotals and totals. Segments that are countries or regions count as such a table. rows is [] where the evidence holds no such table. "place" is the name as printed. "places" says what the name means, as a list of two-letter ISO country codes and of these region names, exactly as written: {regions}. Use a country's code wherever one country is meant, also where the filing says that the great majority of the row's sales are in that one country; list the codes where the filing says which countries a name covers; use region names where it only names a region (EMEA is Western Europe, Eastern Europe, Middle East and Africa; Asia Pacific is Asia and Australia & New Zealand; the Americas are North America and Central and South America; Latin America is Central and South America and Caribbean); [] where the name says nothing about the place (other, international, rest of world) and the filing does not explain it. "amount" is the number as printed; for a table in percent it is the percentage.
   "of_which": where the row covers several countries and the filing prints, anywhere, the sales of one of them for that year (for example the United States inside the Americas, in the table, a note or a sentence), one entry for each such country in the same form, with "scale": null where the number is in the same units as the table, else "units", "thousands", "millions" or "billions" as printed, or "percent" where it is a percentage of the company's total sales. [] otherwise.
2. total: the company's total sales of that year as printed in the same table or statement; 100 for a table in percent. scale: the units of the table: "units", "thousands", "millions", "billions" or "percent".
3. stands_for: what the places in that table are. customers: where the customers are or the goods are sent. selling_unit: where the sale is booked or the selling company sits. work_done: where the service is provided or the goods are made. assets: where the mines, wells, plants or properties are. not_stated: the filing does not say, or there is no table. stands_for_quote: the sentence or heading that says it, or null.
4. customers_in_words: only where there is no table, or its places are not the customers': what the filing says in words about where the sales or the customers of the company AS A WHOLE are (never a sentence about one segment, product or customer), else null. "main": the place or places it says most of them are in, as ISO codes or region names; a company that runs its shops, offices or clinics in one country has its sales there. "elsewhere": the other places it names, or []. "elsewhere_percent": the percentage of the company's total sales it prints for all places outside main, or null where it prints none. "quote": the sentence for main; "elsewhere_quote": the one that holds the percentage, or null.
5. earns_by, one of: natural_resources (most sales are the output of its own mines, wells, forests or farmland, sold at world prices); work_done_elsewhere (people in one country do the work for customers who are mostly in other countries, such as outsourcing, call centres or contract software work); sells_to_customers (everything else: makers of goods, steel, food or chemicals, shops, banks, insurers, telecoms, airports, shipping, software).
6. asset_rows: only for natural_resources: where its producing mines, wells or land are, with the best measure the filing gives (sales, production, reserves or long-lived assets; the same measure for every row), in the same form as rows; [] otherwise. Rows of "rows" that already are the places of the mines or wells need not be repeated.

Never use the country where the company is incorporated or listed as a place of sales. Do not estimate a share that is not printed. Quote verbatim: every quote must be copied exactly, character for character, from the item it cites, and the quote of a row must contain that row's number.

Reply with one JSON object and nothing else: {{"rows": [{{"place": "...", "places": ["..."], "amount": "...", "quote": {{"id": "...", "quote": "..."}}, "of_which": [{{"place": "...", "places": ["..."], "amount": "...", "scale": null, "quote": {{"id": "...", "quote": "..."}}}}]}}], "total": {{"amount": "...", "quote": {{"id": "...", "quote": "..."}}}} or null, "scale": "..." or null, "stands_for": "...", "stands_for_quote": {{"id": "...", "quote": "..."}} or null, "customers_in_words": {{"main": ["..."], "elsewhere": ["..."], "elsewhere_percent": "..." or null, "quote": {{"id": "...", "quote": "..."}}, "elsewhere_quote": {{"id": "...", "quote": "..."}} or null}} or null, "earns_by": "...", "why": "<one plain sentence>", "asset_rows": []}}"""

_SPEAKS = re.compile(r"geographic|by (country|region|location|market|destination)|country of|location of|(sales|revenues?|customers|clients|operations) (from|in|to|outside|within|by) "
                     r"(the )?(united states|u\.s\.|foreign|international|countr|other countr|region)|outside (of )?the (united states|u\.s\.)|domicile|foreign (sales|revenue|countries)|"
                     r"international (sales|revenue|operations)|substantially all of (our|the company.s) (revenue|sales|operations|customers|assets)", re.I)


_NOTE = re.compile(r"^.{0,80}(geographic|by (country|region|geography|destination)|disaggregat).{0,60}$|(based on|according to|by) the (country|location|customer.s location|geographic)|where the (customer|sale|service|product)", re.I)


_COVERS = re.compile(r"(regions?|segments?|areas?|markets?|division|EMEA|APAC|LATAM|Americas?|Europe|Asia|International)\W{0,3}\(?[^.;]{0,60}?\b(encompass|compris|includ|consist|cover|represent|means?\b|refers?\b|is made up)", re.I)        # what a region's name takes in


def _place_re():
    names = [n.split(" (")[0] for n in _names()] + ["U.S.", "USA", "United Kingdom", "Europe", "EMEA", "Asia Pacific", "Asia-Pacific", "Asia", "APAC", "Americas", "Latin America", "South America", "North America",
             "Middle East", "Africa", "International", "Domestic", "Foreign", "Rest of World", "Rest of the World", "Other countries", "Puerto Rico", "South Korea", "Côte d’Ivoire", "Ivory Coast", "Türkiye"]
    return re.compile(r"(?<![A-Za-z])(" + "|".join(re.escape(n) for n in sorted(set(names), key=len, reverse=True)) + r")(?![A-Za-z])")


def _names():
    sys.path.insert(0, str(ROOT / "tools"))
    import country_premium
    return country_premium.ISO


_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+|\d+\.\d+|\d{2,}")


def passages(lines, cap=CAP):
    """The parts of an annual report that speak of places: windows round a sentence on geography or a run of table rows that begin with a place and hold numbers,
    the ones richest in such rows first, back in the filing's order. [(first line, text)]."""
    place = _place_re()
    row = [bool((m := place.search(l[:60])) and m.start() < 25 and len(l) < 400 and len(_NUMBER.findall(l)) >= 1) or bool(len(l) < 400 and "|" in l and len(set(place.findall(l))) >= 2) for l in lines]        # the second: places as the columns
    lead = [m.group(1) if (m := place.match(l[:60].lstrip())) and len(l) < 300 and "|" in l and len(_NUMBER.findall(l)) >= 2 else None for l in lines]
    table = [bool(p and any(o and o != p for o in lead[max(0, i - 6):i + 7])) for i, p in enumerate(lead)]        # a row of a table with one place a row
    covers = [bool("|" not in l and _COVERS.search(l) and len(set(place.findall(l))) >= 3) for l in lines]
    says = [bool(c or _SPEAKS.search(l)) for c, l in zip(covers, lines)]
    spans = []                              # [from, to, score]
    for i in range(len(lines)):
        if not (row[i] or says[i]):
            continue
        lo, hi = max(0, i - 4), min(len(lines), i + 7)
        near = any(row[i + 1:i + 25])
        score = 3 * row[i] + 2 * says[i] + 6 * (says[i] and near) + 25 * (near and bool(_NOTE.search(lines[i]))) + 12 * covers[i] + 8 * table[i]
        if spans and lo <= spans[-1][1]:
            spans[-1][1], spans[-1][2] = hi, spans[-1][2] + score
        else:
            spans.append([lo, hi, score])
    text = lambda s: "\n".join(x[:1500] for x in lines[s[0]:s[1]])  # noqa: E731
    kept, used = [], 0
    for s in sorted(spans, key=lambda s: -s[2] / (1 + len(text(s)) / 4000)):
        n = len(text(s))
        if used + n <= cap:
            kept.append(s)
            used += n
    return [(s[0], text(s)) for s in sorted(kept)]


def folder():
    return coe.closure_path().parent


def stored(url):
    """The document as the packet's builder just stored it, else fetched."""
    try:
        return sec_store.get(url, online=False)
    except sec_store.NotInStore:
        return sec_store.get(url, online=True)


def annual_report(pkj, get=stored):
    """(filing row, url) of the company's newest annual report at the packet's decision time; (None, None) where there is none. A 40-F is a cover: its report is
    in its exhibits, so its url is the whole submission."""
    subs = json.loads(get(f"https://data.sec.gov/submissions/CIK{pkj['cik']}.json"))
    T = runner._parse_t(pkj["decision_time_utc"])
    pick = P._pick(P._filing_rows(subs), lambda r: r["form"] in P.ANNUAL_FORMS, "annual", T, [], [])
    if not pick:
        return None, None
    row = pick[0]
    return row, f"{P._base(pkj['cik'], row['accession'])}/{row['accession'] + '.txt' if row['form'].startswith('40-F') else row['primary_document']}"


def report_lines(row, raw):
    """The lines of the report: of its one document, or of a 40-F's text exhibits long enough to be a part of it."""
    if not row["form"].startswith("40-F"):
        return P.doc_lines(raw)
    return [x for kind, _, text, _ in P._split_documents(raw, with_description=True) if kind.upper().startswith("EX-99") and len(text) >= P.EXHIBIT_MIN_CHARS for x in P.doc_lines(text)]


def evidence(pkj, lines):
    """{id: text} the reader sees: what the company says it does, then the passages."""
    out = {}
    b = next((e.get("text") or "" for e in pkj.get("evidence") or [] if e.get("kind") == "annual_section"), "")
    if b:
        out["B1"] = b[:BUSINESS_CAP]
    for n, (at, text) in enumerate(passages(lines), 1):
        out[f"G{n}"] = text
    return out


def messages(pkj, period, texts, problem=None):
    user = f"COMPANY: {pkj['ticker']}. Passages of its annual report for the fiscal year ended {period}:\n\n" + "\n\n".join(f"[{k}]\n{v}" for k, v in texts.items())
    user += "\n\n" + QUESTION.format(period=period, regions=", ".join(country.REGIONS))
    if problem:
        user += f"\n\nYour last reply was not accepted: {problem}. Reply again with the whole object."
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def _quote(q, texts):
    """The verified quote {id, quote}, or None. A dollar sign is not compared: the readers put one before a number of a table row that has none."""
    i, s = (q.get("id"), q.get("quote")) if isinstance(q, dict) else (None, None)
    return {"id": i, "quote": s} if isinstance(i, str) and isinstance(s, str) and i in texts and contract.quote_found(s.replace("$", ""), [texts[i].replace("$", "")]) else None


def _amount(x):
    """The number of a cell as printed: with a currency or percent sign, and brackets as a minus."""
    if not isinstance(x, str):
        return _printed(x)
    s = x.strip().strip("$%€£ ")
    v = _printed(s)
    return -v if v is not None and s.startswith("(") else v


def _unknown(places, known):
    """What is wrong with a list of places, or None."""
    if not isinstance(places, list) or any(not isinstance(p, str) for p in places):
        return f"places {places!r} is not a list of ISO codes and region names"
    bad = [p for p in places if p not in known]
    return f"places {bad} are not ISO codes of the table or region names; give the region where a code is not known" if bad else None


def _rows(rows, texts, known, name):
    """([{place, places, amount, quote, of_which}], problems)."""
    out, bad = [], []
    for r in rows if isinstance(rows, list) else []:
        r = r if isinstance(r, dict) else {}
        place, v, places = str(r.get("place") or "").strip(), _amount(r.get("amount")), r.get("places")
        q = _quote(r.get("quote"), texts)
        if not place or v is None:
            bad.append(f"{name} row {place or r!r} has no number")
        elif wrong := _unknown(places, known):
            bad.append(f"{name} row {place!r}: {wrong}")
        elif not q:
            bad.append(f"{name} row {place!r}: its quote was not found word for word in the item it cites")
        elif not digits_in_quote(abs(v), [q["quote"]]):
            bad.append(f"{name} row {place!r}: the number {r.get('amount')!r} is not in its quote")
        elif v > 0:                                     # a unit without sales, or eliminations
            inside, more = _rows(r.get("of_which"), texts, known, f"of_which of {place!r}:") if r.get("of_which") else ([], [])
            for x, given in zip(inside, [y for y in r.get("of_which") or [] if isinstance(y, dict) and (_amount(y.get("amount")) or 0) > 0]):
                x["scale"] = given.get("scale")
                if x["scale"] is not None and x["scale"] not in UNITS and x["scale"] != "percent":
                    more.append(f"of_which {x['place']!r}: scale {x['scale']!r} is not one of {', '.join(UNITS)}, percent, null")
            bad += more
            out.append({"place": place, "places": places, "amount": float(v), "quote": q, "of_which": [] if more else inside})
    return out, bad


def _words(w, texts, known):
    """(the checked answer 4, or None; what was wrong, or None)."""
    if w is None:
        return None, None
    w = w if isinstance(w, dict) else {}
    main, other, q = w.get("main"), w.get("elsewhere") or [], _quote(w.get("quote"), texts)
    if not main or (wrong := _unknown(main, known) or _unknown(other, known)) or not q:
        return None, "customers_in_words needs main (ISO codes or region names) and a quote found word for word" + (f" ({wrong})" if main and wrong else "")
    out = {"main": main, "elsewhere": [p for p in other if p not in main], "elsewhere_percent": None, "quote": q, "elsewhere_quote": None}
    if w.get("elsewhere_percent") is not None:
        v, eq = _amount(w["elsewhere_percent"]), _quote(w.get("elsewhere_quote"), texts) or q
        if v is None or not 0 <= v < 100:
            return None, f"elsewhere_percent {w['elsewhere_percent']!r} is not a percentage under 100"
        if not digits_in_quote(v, [eq["quote"]]) and not digits_in_quote(100 - v, [eq["quote"], q["quote"]]):
            return None, f"elsewhere_percent {w['elsewhere_percent']!r} is not in its quote"
        out.update(elsewhere_percent=float(v), elsewhere_quote=eq)
    elif part := [m for m in re.findall(r"(\d+(?:\.\d+)?)\s*%", q["quote"]) if 10 < float(m) < 90]:
        return None, (f"the quote for main prints {part[0]}%: where that is main's part of total sales, elsewhere_percent is the rest (100 less it), and elsewhere is [] unless the "
                      "filing names most of the other places; where it is something else, quote another sentence")
    return out, None


def check(obj, texts, known):
    """(answer, None) or (None, what was wrong). `known`: the codes and region names a place may be."""
    if not isinstance(obj, dict):
        return None, "the reply is not a JSON object"
    stands, earns, scale = obj.get("stands_for"), obj.get("earns_by"), obj.get("scale")
    rows, bad = _rows(obj.get("rows"), texts, known, "rows")
    assets, more = _rows(obj.get("asset_rows"), texts, known, "asset_rows")
    bad += more
    for r in assets:
        r["of_which"] = []
    if stands not in STANDS_FOR:
        bad.append(f"stands_for {stands!r} is not one of {', '.join(STANDS_FOR)}")
    if earns not in EARNS_BY:
        bad.append(f"earns_by {earns!r} is not one of {', '.join(EARNS_BY)}")
    said = _quote(obj.get("stands_for_quote"), texts)
    if rows and stands != "not_stated" and not said:
        bad.append("stands_for_quote was not found word for word in the item it cites (answer not_stated where the filing does not say)")
    words, wrong = _words(obj.get("customers_in_words"), texts, known)
    if wrong:
        bad.append(wrong)
    total = None
    if obj.get("total") is None and words and not bad:   # a part of the company's sales (its largest markets), with no total to hold it against: the words count
        rows = []
    if rows:
        t = obj.get("total") if isinstance(obj.get("total"), dict) else {}
        total = _amount(t.get("amount"))
        s = sum(r["amount"] for r in rows)
        if total is None or not total > 0:
            bad.append("total is missing")
        elif total != Decimal(100) and not ((q := _quote(t.get("quote"), texts)) and digits_in_quote(total, [q["quote"]])):
            bad.append(f"the total {t.get('amount')!r} is not in a quote found word for word")
        elif abs(s / float(total) - 1) > ADDS_UP:
            bad.append(f"the rows add up to {s:,.6g}, not to the total {float(total):,.6g}: leave out subtotals, and give every place of that year")
        if scale not in UNITS and scale != "percent":
            bad.append(f"scale {scale!r} is not one of {', '.join(UNITS)}, percent")
    if not bad:
        for r in rows:
            bad += _inside(r, scale, float(total))
    if bad:
        return None, "; ".join(bad[:6])
    return {"rows": rows, "scale": scale, "stands_for": stands, "stands_for_quote": said, "customers_in_words": words, "earns_by": earns, "why": str(obj.get("why") or "").strip(), "asset_rows": assets}, None


def _inside(r, scale, total):
    """Puts the amounts of a row's of_which in the table's units; the problems found. In a table of percentages an amount in money says no share: it is left out."""
    if scale == "percent":
        r["of_which"] = [x for x in r["of_which"] if x.get("scale") in (None, "percent")]
    for x in r["of_which"]:
        k = x.pop("scale", None)
        x["amount"] *= total / 100 if k == "percent" else UNITS[k] / UNITS[scale] if k in UNITS and scale in UNITS else 1.0
    s = sum(x["amount"] for x in r["of_which"])
    if r["amount"] < s <= r["amount"] * 1.1:                     # a rounded percentage, or of nearly the same total: the whole row
        for x in r["of_which"]:
            x["amount"] *= r["amount"] / s
        s = r["amount"]
    return [f"of_which of {r['place']!r} adds up to {s:,.6g}, more than the row's {r['amount']:,.6g} (check its scale)"] if s > r["amount"] * (1 + 1e-9) else []


def _shares(rows, weight=1.0):
    """[{place, places, share}]: a row's countries printed inside it count by themselves and the row for the rest."""
    s, out = sum(r["amount"] for r in rows), []
    for r in rows:
        inside = r.get("of_which") or []
        rest = r["amount"] - sum(x["amount"] for x in inside)
        out += [{"place": x["place"], "places": x["places"], "share": weight * x["amount"] / s} for x in inside]
        if rest > 0:
            out.append({"place": r["place"] + (", the rest" if inside else ""), "places": r["places"], "share": weight * rest / s})
    return out


def _said(w):
    """The rows of an answer in words: what is elsewhere counts by its printed percentage, or by MOST where the filing names it and says "most"; else not."""
    e = w["elsewhere_percent"] / 100 if w["elsewhere_percent"] is not None else MOST if w["elsewhere"] and re.search(r"(?i)\b(most|majority)\b", w["quote"]["quote"]) else 0.0
    return [{"place": "main market, in words", "places": w["main"], "share": 1 - e}] + ([{"place": "elsewhere, in words", "places": w["elsewhere"], "share": e}] if e else [])


def counted(a):
    """(basis, rows with shares) that the charge uses, from a checked answer; ("not_stated", []) where the filing gives nothing."""
    words = _said(a["customers_in_words"]) if a["customers_in_words"] else []
    if a["earns_by"] == "natural_resources" and a["asset_rows"]:
        return "assets", _shares(a["asset_rows"])
    if a["earns_by"] == "work_done_elsewhere" and a["stands_for"] in ("work_done", "assets", "selling_unit", "not_stated"):
        if words:
            return "customers_in_words", words
        return ("work_done", _shares(a["rows"], WORK_WEIGHT)) if a["rows"] else ("not_stated", [])
    if a["rows"]:
        return a["stands_for"], _shares(a["rows"])
    return ("customers_in_words", words) if words else ("not_stated", [])


def ensure(pkj, raw_dir, get=stored, log=print):
    """Asks where the company earns its sales unless the answer for its newest annual report is on file; returns the record on file. One call and one retry. An
    answer that fails its checks twice is written as unverified, with no rows, unless an earlier report's answer is on file: that one then stays until the next
    report, stamped `newer_unverified`; one with no rows on file is asked again at the next valuation. A call that gets no reply keeps an earlier answer as it is (asked again at the next valuation) and raises without one."""
    path = folder() / "countries" / f"{pkj['ticker']}.json"
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    row, url = annual_report(pkj, get)
    if row is None:
        rec = {"status": "no_annual_report", "accession": None, "rows": []}
    elif old and row["accession"] in (old.get("accession"), old.get("newer_unverified")) and old.get("version") == COUNTRIES_VERSION and old.get("status") != "unverified":
        return old
    else:
        try:
            rec = _ask(pkj, row, url, raw_dir, get)
        except RuntimeError as e:
            if not (old and old.get("rows")):
                raise
            log(f"{pkj['ticker']} countries: the answer of {old.get('period')} stays ({e})")
            return old
        if rec["status"] == "unverified" and old and old.get("rows"):
            rec = dict(old, newer_unverified=row["accession"])
    rec.update(ticker=pkj["ticker"], version=COUNTRIES_VERSION, model=runner.MODEL, asked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{runner.t_compact(pkj['decision_time_utc'])}.tmp")
    tmp.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    log(f"{pkj['ticker']} countries: {rec['status']} {rec.get('basis') or ''}")
    return rec


def _ask(pkj, row, url, raw_dir, get=stored):
    texts = evidence(pkj, report_lines(row, P._decode(get(url))))
    known = set(country.REGIONS) | set(country.table(folder() / "country_premium.json")["countries"]) | set(country.PART_OF_US)
    base = {"accession": row["accession"], "form": row["form"], "period": row["report_date"], "url": url}
    raw_dir.mkdir(parents=True, exist_ok=True)
    problem = None
    for n in (1, 2):
        msgs = messages(pkj, row["report_date"], texts, problem)
        kind, resp, detail = runner.call({"model": runner.MODEL, "stream": False, "messages": msgs}, runner.llm_provider.OLLAMA_URL, runner.TASK_TIMEOUT_S)
        if kind != "reply":
            raise RuntimeError(f"countries call failed: {kind}: {detail}")
        content = ((resp or {}).get("message") or {}).get("content")
        obj, perr = runner.parse_reply(content)
        a, problem = (None, f"not valid JSON: {perr}") if perr else check(obj, texts, known)
        (raw_dir / f"attempt_{n}.json").write_text(json.dumps({"messages": msgs, "response": content, "problem": problem}, indent=1), encoding="utf-8")
        if a:
            basis, rows = counted(a)
            return {**base, "status": "read" if rows else "not_stated", "basis": basis, "earns_by": a["earns_by"], "rows": rows, "answer": a}
    return {**base, "status": "unverified", "failure": problem, "basis": None, "rows": []}
