"""stress.py - what a share is worth if the company's profit comes in as it did at companies with the same filed record and the same price (operator and outside review
2027-01-02; evidence in stocks-workspace scripts/valuation_checks/build_stress_table.py and docs/NEON_stress_design_*).

The reader never sees the share price, so that it cannot copy it. But the price says something: of 6,403 past cases the cheapest earned less five years later than their
record alone promised, and the dearest more, in each of eleven start years. A label given where the value is far above the price picks the companies the reader is most
hopeful about. So the same checked forecast is valued once more, by code, at the profit such companies went on to earn.

    traits(...)       the filed figures the history is matched by
    profit(t, cap)    the operating profit of year 5 such companies earned, at this market value (stress_table.json: a middle regression)
    led(inp, f)       the reader's inputs with its margins led in five equal steps to f times its own. The long-run margin is no higher than that of year 5 then, and is not cut a
                      second time: 8 to 10 years on, the margins that had come in low were about where they stood after 4 to 6
    value(rec, ...)   the stress value: between the stored values at f = 0, 0.1 ... 1; f is never above 1, so it is never above the reader's own value
    middle(rows)      the middle of the market's average profit over enterprise value, made new with every list, so that a fall of the whole market makes no company "cheap"
Not tested (a reason in "missing"): "kind" banks, insurers, real estate, biotech, which the history does not hold; "years" and "profit" a record too short or with hardly
any profit: those are UNPROVEN, and the top label needs the test passed."""
import functools
import json
import math
import statistics
from datetime import date
from pathlib import Path

VERSION = "m3q.stress.v1"
TABLE = Path(__file__).with_name("stress_table.json")
GROUPS = ("operating", "commodity")
STEPS = tuple(k / 10 for k in range(11))
BIOTECH_SIC = (2836, 8731)
UNPROVEN = ("years", "profit")
LEAST_MARKET, LEAST_COMPANIES = 3e8, 800                # the market's middle: companies of the history's size, and how many make one
LEAST_YEARS, LEAST_MARGIN, LEAST_EV = 3, .01, .2        # filed margins in five years; their average; enterprise value over market value: as the history's cases


@functools.lru_cache(maxsize=1)
def table():
    return json.loads(TABLE.read_text(encoding="utf-8"))


def clip(x, lo, hi):
    return min(hi, max(lo, x))


def traits(revenue, operating_income, fy0, family, sales, net_debt, sic=None):
    """What the history is matched by, from {fiscal year end: amount}: {"sales", "average", "now", "growth", "commodity", "net_debt"}, or {"missing": why}.
    sales: the base year's with what was bought or sold since (the market's price knows it); net_debt: debt less cash."""
    if family not in GROUPS or sic in BIOTECH_SIC:
        return {"missing": "kind"}
    ago = lambda e: (date.fromisoformat(fy0) - date.fromisoformat(e)).days  # noqa: E731
    ends = [e for e in sorted(revenue) if 0 <= ago(e) < 1645 and revenue[e] > 0]                  # four and a half years: five year ends, also of 52 and 53 weeks
    margins = {e: clip(operating_income[e] / revenue[e], -1.0, 1.0) for e in ends if e in operating_income}
    before = [e for e in ends if 330 <= ago(e) <= 400]
    if fy0 not in margins or len(margins) < LEAST_YEARS or not before:
        return {"missing": "years"}
    average = sum(margins.values()) / len(margins)
    if average <= LEAST_MARGIN or not sales > 0:
        return {"missing": "profit"}
    return {"sales": sales, "average": average, "now": margins[fy0], "growth": revenue[fy0] / revenue[before[-1]] - 1, "commodity": family == "commodity", "net_debt": net_debt}


def middle(rows):
    """(the middle of log(average profit on the last year's sales / enterprise value), how many companies) of the market, from rows (market cap, [(sales, operating income)
    of the last five fiscal years, oldest first], debt less cash); the table's own where there are too few. The same cut as the history's."""
    out = []
    for cap, years, net_debt in rows:
        ms = [clip(o / s, -1.0, 1.0) for s, o in years if s and s > 0 and o is not None]
        if not cap or cap < LEAST_MARKET or len(ms) < LEAST_YEARS or not (years[-1][0] or 0) > 0:
            continue
        a, ev = sum(ms) / len(ms), cap + net_debt
        if a > LEAST_MARGIN and ev > LEAST_EV * cap:
            out.append(math.log(years[-1][0] * a / ev))
    return (statistics.median(out), len(out)) if len(out) >= LEAST_COMPANIES else (table()["market"]["middle"], len(out))


def cheapness(t, market_cap, mid):
    """z: the average profit on today's sales over the enterprise value, in logs, less the market's middle. Where net cash is nearly the whole price the history holds
    no case: as cheap as its cheapest, so that a falling price never ends the test."""
    ev = max(market_cap + t["net_debt"], LEAST_EV * market_cap)
    return clip(math.log(t["sales"] * t["average"] / ev) - mid, -2.0, 2.0)


def profit(t, market_cap, mid):
    """The operating profit of year 5 (the middle one) of companies with this record at this market value."""
    z = cheapness(t, market_cap, mid)
    a, u, c = t["average"], clip(t["now"] - t["average"], -.3, .3), table()["coef"]
    terms = (a, u, min(u, 0.0), a * clip(t["growth"], -.3, .5), a * clip(math.log(t["sales"] / 1e9), -2.0, 4.0), a * t["commodity"], a * z, a * max(z, 0.0))
    return max(0.0, t["sales"] * sum(x * y for x, y in zip(terms, c)))


def led(inp, f):
    """The inputs with the margins of years 1 to 5 led to f times the reader's in equal steps. A long-run margin the reader has already let fall is only held to
    year 5's; one above year 5's moves with it. Sales and all else as read."""
    ms, long = inp["op_margin"], inp["long_run_op_margin"]
    return dict(inp, op_margin=[m * (1 + (f - 1) * k / len(ms)) for k, m in enumerate(ms, 1)], long_run_op_margin=min(long, f * max(long, ms[-1])))


def record(t, base_sales, inp, value_of):
    """What is stored with a run: the traits, the reader's own operating profit of year 5 and the value at each of STEPS (value_of(inputs): None where the desk
    refuses a margin that low, which counts as nothing left for the shareholders)."""
    if "missing" in t:
        return {"version": VERSION, **t}
    own = base_sales * inp["op_margin"][-1]
    for g in inp["rev_growth"]:
        own *= 1 + g
    if own <= 0 or inp["long_run_op_margin"] <= 0:
        return {"version": VERSION, "missing": "profit"}
    return {"version": VERSION, "table": table()["version"], "traits": t, "own_profit": own, "values": [max(0.0, value_of(led(inp, f)) or 0.0) for f in STEPS]}


def value(rec, market_cap, mid):
    """(the stress value of a run a filed share at this market value and market middle, None) or (None, why it has none)."""
    if not rec:
        return None, "old"                                  # valued before 2027-01-02
    if "missing" in rec:
        return None, rec["missing"]
    f = clip(profit(rec["traits"], market_cap, mid) / rec["own_profit"], 0.0, 1.0) * 10
    k = min(int(f), 9)
    return rec["values"][k] + (f - k) * (rec["values"][k + 1] - rec["values"][k]), None
