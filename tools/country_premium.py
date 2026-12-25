"""country_premium.py - Damodaran's country premiums for the charge of qwen_c/value/country.py (operator 2026-12-25).

His table is a premium over a market rated Aaa, in dollars: the default spread that goes with the country's Moody's rating, times how much more shares move
than bonds. He publishes it each January and July. In use: the mean of the last two editions (a year, as the market premium), so one change of a rating enters
in two steps. It follows ratings, not the bond market's price of the day.

    python tools/country_premium.py --update          # into cache/country_premium.json; run by tools/closure_monthly.py each month

A download that fails or reads wrong leaves the last file as it is and exits 1. A country whose premium moved more than JUMP between the two editions is told
on Telegram once, with our companies that sell there: a true crisis or a slip in his file, and only a person can tell which."""
import argparse
import io
import json
import sys
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from qwen_c.value import country  # noqa: E402

OUT = HERE / "cache" / "country_premium.json"
BASE = "https://pages.stern.nyu.edu/~adamodar/pc/"
SHEET = "Regional Weighted Averages"
VERSION = "country_premium.v1 2026-12-25"
JUMP = .05
ISO = {"Angola": "AO", "Benin": "BJ", "Botswana": "BW", "Burkina Faso": "BF", "Cameroon": "CM", "Cape Verde": "CV", "Congo (Democratic Republic of)": "CD", "Congo (Republic of)": "CG",
       "Côte d'Ivoire": "CI", "Egypt": "EG", "Ethiopia": "ET", "Gabon": "GA", "Ghana": "GH", "Kenya": "KE", "Mali": "ML", "Mauritius": "MU", "Morocco": "MA", "Mozambique": "MZ", "Namibia": "NA",
       "Niger": "NE", "Nigeria": "NG", "Rwanda": "RW", "Senegal": "SN", "South Africa": "ZA", "Swaziland": "SZ", "Tanzania": "TZ", "Togo": "TG", "Tunisia": "TN", "Uganda": "UG", "Zambia": "ZM",
       "Bangladesh": "BD", "Cambodia": "KH", "China": "CN", "Fiji": "FJ", "Hong Kong": "HK", "India": "IN", "Indonesia": "ID", "Japan": "JP", "Korea": "KR", "Laos": "LA", "Macao": "MO", "Malaysia": "MY",
       "Maldives": "MV", "Mongolia": "MN", "Nepal": "NP", "Pakistan": "PK", "Papua New Guinea": "PG", "Philippines": "PH", "Singapore": "SG", "Solomon Islands": "SB", "Sri Lanka": "LK", "Taiwan": "TW",
       "Thailand": "TH", "Vietnam": "VN", "Australia": "AU", "Cook Islands": "CK", "New Zealand": "NZ", "Aruba": "AW", "Bahamas": "BS", "Barbados": "BB", "Bermuda": "BM", "Cayman Islands": "KY", "Cuba": "CU",
       "Curacao": "CW", "Dominican Republic": "DO", "Jamaica": "JM", "Montserrat": "MS", "St. Maarten": "SX", "St. Vincent & the Grenadines": "VC", "Trinidad and Tobago": "TT",
       "Turks and Caicos Islands": "TC", "Argentina": "AR", "Belize": "BZ", "Bolivia": "BO", "Brazil": "BR", "Chile": "CL", "Colombia": "CO", "Costa Rica": "CR", "Ecuador": "EC", "El Salvador": "SV",
       "Guatemala": "GT", "Honduras": "HN", "Mexico": "MX", "Nicaragua": "NI", "Panama": "PA", "Paraguay": "PY", "Peru": "PE", "Suriname": "SR", "Uruguay": "UY", "Venezuela": "VE", "Albania": "AL",
       "Armenia": "AM", "Azerbaijan": "AZ", "Belarus": "BY", "Bosnia and Herzegovina": "BA", "Bulgaria": "BG", "Croatia": "HR", "Czech Republic": "CZ", "Estonia": "EE", "Georgia": "GE", "Hungary": "HU",
       "Kazakhstan": "KZ", "Kyrgyzstan": "KG", "Latvia": "LV", "Lithuania": "LT", "Macedonia": "MK", "Moldova": "MD", "Montenegro": "ME", "Poland": "PL", "Romania": "RO", "Russia": "RU", "Serbia": "RS",
       "Slovakia": "SK", "Slovenia": "SI", "Tajikistan": "TJ", "Ukraine": "UA", "Uzbekistan": "UZ", "Bahrain": "BH", "Iraq": "IQ", "Israel": "IL", "Jordan": "JO", "Kuwait": "KW", "Lebanon": "LB", "Oman": "OM",
       "Qatar": "QA", "Saudi Arabia": "SA", "United Arab Emirates": "AE", "Canada": "CA", "United States": "US", "Andorra (Principality of)": "AD", "Austria": "AT", "Belgium": "BE", "Cyprus": "CY",
       "Denmark": "DK", "Finland": "FI", "France": "FR", "Germany": "DE", "Greece": "GR", "Guernsey (States of)": "GG", "Iceland": "IS", "Ireland": "IE", "Isle of Man": "IM", "Italy": "IT",
       "Jersey (States of)": "JE", "Liechtenstein": "LI", "Luxembourg": "LU", "Malta": "MT", "Netherlands": "NL", "Norway": "NO", "Portugal": "PT", "Spain": "ES", "Sweden": "SE", "Switzerland": "CH",
       "Turkey": "TR", "United Kingdom": "GB"}
PARTS = ("Abu Dhabi", "Sharjah", "Ras Al Khaimah (Emirate of)")                 # emirates: the country has its own row


def parse(data):
    """{ISO code: {name, region, gdp, premium of shares, default spread of the country's bonds}} of one edition's file. Raises where it no longer reads as it did."""
    import openpyxl
    rows = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)[SHEET].iter_rows(values_only=True)
    head = [str(c or "").strip() for c in next(rows)]
    i = {k: next(n for n, h in enumerate(head) if h.startswith(k)) for k in ("Country", "GDP", "Adj. Default Spread", "Country Risk Premium", "Region")}
    if head[i["Country"]] != "Country":
        raise ValueError(f"the first column is {head[0]!r}")
    out, unknown, scale = {}, [], None
    for r in rows:
        name, region = str(r[i["Country"]] or "").strip(), str(r[i["Region"]] or "").strip()
        region = "Eastern Europe" if region.startswith("Eastern Europe") else region
        g, p, s = r[i["GDP"]], r[i["Country Risk Premium"]], r[i["Adj. Default Spread"]]
        if region not in country.REGIONS or name in PARTS or not all(isinstance(x, (int, float)) for x in (g, p, s)) or not g > 0:
            continue
        if name not in ISO:
            unknown.append(name)
            continue
        out[ISO[name]] = {"name": name, "region": region, "gdp": float(g), "premium": float(p), "default": float(s)}
    if unknown:
        raise ValueError(f"countries without a code: {unknown}")
    if len(out) < 120:
        raise ValueError(f"only {len(out)} countries")
    return out


def combine(editions):
    """The table in use from {"YYYY-MM": parse(...)}: each country's mean premium and default spread over the editions that hold it; name, region and GDP of the newest."""
    ks = sorted(editions)[-2:]
    new = editions[ks[-1]]
    c = {k: dict(x, **{f: sum(editions[e][k][f] for e in ks if k in editions[e]) / sum(k in editions[e] for e in ks) for f in ("premium", "default")}) for k, x in new.items()}
    # the averages by region weigh by GDP: a file whose GDP column mixes units would weigh them wrong (the United States is 25 to 27% in every edition from 2021)
    if not .15 < c["US"]["gdp"] / sum(x["gdp"] for x in c.values()) < .40:
        raise ValueError("the GDP column of the United States does not fit the others")
    jumps = {k: [editions[e][k]["premium"] for e in ks] for k in c if all(k in editions[e] for e in ks) and abs(editions[ks[1]][k]["premium"] - editions[ks[0]][k]["premium"]) > JUMP}
    return {"version": VERSION, "editions": ks, "asof": f"{ks[-1]}-01", "source": BASE, "built_at": datetime.now().isoformat(timespec="seconds"), "jumps": jumps, "countries": c}


def jump_text(doc, folder):
    """What Telegram is told of the jumps of `doc`; folder: the answers on where our companies sell."""
    out = []
    for k, (a, b) in sorted(doc["jumps"].items()):
        who = sorted(p.stem for p in folder.glob("*.json") if any(r["places"] == [k] and r["share"] >= .01 for r in json.loads(p.read_text(encoding="utf-8")).get("rows") or []))
        out.append(f"{doc['countries'][k]['name']} {100 * a:.1f} to {100 * b:.1f} points ({'sells there: ' + ', '.join(who) if who else 'none of our stocks sells there by name'})")
    return f"⚠ Damodaran's country premiums, {doc['editions'][0]} to {doc['editions'][1]}, moved more than {100 * JUMP:.0f} points: {'; '.join(out)}. A real crisis or a slip in his table: check it. In use: the mean of the two."


def notify(text):
    sys.path.insert(0, str(HERE / "tools" / "site"))
    import alerts
    return alerts.notify_telegram(text)


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
        return r.read()


def editions(today, get=fetch):
    """The two newest editions there are: this year's July file, this year's January file (his address of the newest January one), last year's July file."""
    out = {}
    for name, path in ((f"{today.year}-07", f"datasets/ctrypremJuly{today.year % 100}.xlsx"), (None, "datasets/ctryprem.xlsx"), (f"{today.year - 1}-07", f"datasets/ctrypremJuly{today.year % 100 - 1}.xlsx")):
        try:
            data = get(BASE + path)
        except urllib.error.HTTPError as e:
            if e.code == 404 and name:                      # not out yet
                continue
            raise
        out[name or january(data)] = parse(data)
        if len(out) == 2:
            break
    if len(out) < 2:
        raise ValueError(f"only {sorted(out)} could be read")
    return out


def january(data):
    """The year of the January edition, from the date on its country sheet."""
    import openpyxl
    for r in openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)["ERPs by country"].iter_rows(max_row=6, values_only=True):
        d = next((x for x in r if isinstance(x, (datetime, date))), None)
        if d:
            return f"{d.year}-01"
    raise ValueError("the January edition carries no date")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true", required=True)
    ap.parse_args(argv)
    try:
        doc = country.usable(combine(editions(date.today())))
    except Exception as e:  # noqa: BLE001  the last table stays
        print(f"country premiums not updated ({type(e).__name__}: {str(e)[:200]}); {OUT.name} stays as it is")
        return 1
    before = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    old = before.get("countries") or {}
    moved = {k: (round(100 * old[k]["premium"], 1), round(100 * x["premium"], 1)) for k, x in doc["countries"].items() if k in old and abs(old[k]["premium"] - x["premium"]) >= .01}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(OUT)
    print(f"wrote {OUT}: {len(doc['countries'])} countries, editions {doc['editions']}; moved a point or more: {moved or 'none'}")
    if doc["jumps"] and doc["jumps"] != before.get("jumps"):
        print("jumps told on Telegram:", notify(jump_text(doc, OUT.parent / "countries")), doc["jumps"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
