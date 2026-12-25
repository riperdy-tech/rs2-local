"""country.py - the charge for the countries a company earns in (B4; operator 2026-12-25, record stocks-workspace STATE.md section 7).

    points a year = sum over the places of its sales: share x (the place's country premium - that of the United States)

added straight to the required return, never multiplied by the beta: a beta measured against the American market does not show this risk, and a high beta
would blow it up. The same shares of the countries' default spreads go on the rate at which the company's debt is refinanced (tracked.py): whole for a
company charged EM_BORROWER or more, whose old coupons are no guide; for the others only up to its filed rate, which already holds what its lenders ask (large American groups
with sales everywhere borrowed in 2025 at the Treasury rate plus 0.7 to 1.1 points, their rating's own spread and nothing for the countries). Over the United States, because our market premium is measured on the S&P 500; no country counts as safer than it. No cap and no fading.

Two inputs, both files beside the closure artifact (coe.closure_path), each with one owner:
    country_premium.json     tools/country_premium.py: Damodaran's premium of each country, the mean of his last two half-yearly editions
    countries/<TICKER>.json  tools/site/countries.py: where the company's sales are made, read from its newest annual report with quotes

The legal seat of a company is never a place here. A place given as several countries or a region takes their average weighted by GDP, less the countries the
other rows name; a place the filing does not name ("other", "international") takes that of the rest of the world (less those countries and the regions other rows
name, unless little is then left) times UNNAMED."""
import json
from datetime import date

COUNTRY_VERSION = "m3q.country.v1.1"    # v1.1 (outside review 2026-12-25): UNNAMED; the whole default spread for an EM_BORROWER
UNNAMED = .8                            # sales abroad lean to richer countries than GDP does: 51 of our companies that name their places pay 1.26 points on them, against 1.57 by GDP (2026-12-25)
EM_BORROWER = .03                       # points over all its sales: about Brazil's, or more
US = "US"
REGIONS = ("Western Europe", "Eastern Europe", "Middle East", "Africa", "Asia", "Australia & New Zealand", "Central and South America", "Caribbean", "North America")
TABLE_MAX_AGE = 400                     # days since the newer edition's month: he publishes in January and July
PART_OF_US = {"PR": US, "VI": US, "GU": US}


class TableUnusable(ValueError):
    pass


def usable(doc, today=None):
    """The table, or TableUnusable with the reason."""
    try:
        c, asof = doc["countries"], date.fromisoformat(doc["asof"])
        bad = [k for k, x in c.items() if not (0 <= float(x["default"]) <= float(x["premium"]) < .5 and float(x["gdp"]) > 0 and x["region"] in REGIONS)]
        us = float(c[US]["premium"])
    except (KeyError, TypeError, ValueError) as e:
        raise TableUnusable(f"country_premium.json reads wrong ({type(e).__name__}: {e})") from None
    if bad or len(c) < 120 or us > .03:
        raise TableUnusable(f"country_premium.json: {len(c)} countries, unusable {bad[:5]}, United States {us}")
    if ((today or date.today()) - asof).days > TABLE_MAX_AGE:
        raise TableUnusable(f"country_premium.json is of {asof}")
    return doc


def table(path):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise TableUnusable(f"no usable {path.name} ({type(e).__name__})") from None
    return usable(doc)


def codes(places, countries, named=()):
    """The table's countries behind a row's places (ISO codes and region names; none: the world), less `named` (countries, and for the world regions too)."""
    places = [PART_OF_US.get(p, p) for p in places]
    if not places:
        size = lambda ks: sum(float(countries[k]["gdp"]) for k in ks)  # noqa: E731
        left = {k for k, x in countries.items() if k not in named and x["region"] not in named}
        return left if size(left) > .1 * size(countries) else {k for k in countries if k not in named}
    return {p for p in places if p in countries} | {k for k, x in countries.items() if x["region"] in places and k not in named}


def premium(places, countries, named=(), what="premium"):
    """The premium (or `what`="default": the default spread) over the United States of one row: a single country's own (never below 0), or the average of several
    weighted by GDP."""
    ks = codes(places, countries, named) or codes(places, countries)
    us, gdp = float(countries[US][what]), sum(float(countries[k]["gdp"]) for k in ks)
    return (1.0 if places else UNNAMED) * sum(float(countries[k]["gdp"]) * max(float(countries[k][what]) - us, 0.0) for k in ks) / gdp


def points(rows, doc):
    """(points a year, [{place, share, premium, points, debt_points}]) of the rows [{place, places, share}]; debt_points: for the company's lenders."""
    c = doc["countries"]
    named = {PART_OF_US.get(p, p) for r in rows for p in r["places"]}
    out = []
    for r in rows:
        p = premium(r["places"], c, named)
        out.append({"place": r["place"], "share": r["share"], "premium": p, "points": r["share"] * p, "debt_points": r["share"] * premium(r["places"], c, named, "default")})
    return sum(x["points"] for x in out), out


def of(ticker, folder):
    """(points, record) of the company; folder: where the two files are. A company whose places were not read, or whose filing does not give them, gets no charge
    and its record says why. A table that cannot be used raises TableUnusable: no company is then valued without the charge."""
    doc = table(folder / "country_premium.json")
    rec = {"version": COUNTRY_VERSION, "table": {k: doc.get(k) for k in ("version", "asof", "editions")}, "points": 0.0, "debt_points": 0.0, "em_borrower": False, "rows": [], "why": None}
    p = folder / "countries" / f"{ticker}.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0.0, dict(rec, why="not_read")
    rec.update({k: d.get(k) for k in ("basis", "earns_by", "period", "accession")})
    if not d.get("rows"):
        return 0.0, dict(rec, why=d.get("status") or "not_read")
    pts, rows = points(d["rows"], doc)
    return pts, dict(rec, points=pts, debt_points=sum(x["debt_points"] for x in rows), em_borrower=pts >= EM_BORROWER, rows=rows)
