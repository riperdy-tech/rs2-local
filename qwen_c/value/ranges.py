"""ranges.py - the low and the high value of the decided method, and the chance that the value is above the price, from what happened to companies like this one
(operator and outside review 2026-12-24; evidence in stocks-workspace docs/VALUATION_CHECKLIST.md, Items E1 to E7, scripts/valuation_checks).

Until 2026-12-24 the low value took the reader's three low ends all at once, and the high value the three high ends. The readers' ranges held 0.4 to 0.8 of what margins
really did, and three bad ends at once is rarer than the 1 in 4 it was weighted with. Now the company is valued once for every similar case in range_table.json: what a
company with a margin and past swings like its own did, against what was to be expected of it, over the ten years that followed (companies that failed or were bought
included; the growth that came from acquisitions taken out). Low and high are the values with 1 case in 4 below and above; nothing is drawn at random, so the same
inputs give the same values.

    shock of a case     growth of years 1 to 5, margin of years 4 to 6, long-run margin, later growth: all four of the same company, so what comes together stays together
    the reader's width  scales the shocks: the square root of (its half range over the similar cases' own), against the middle reader of the family, within SCALE. Measured on
                        133 ordinary companies: the two runs agree on that ratio (0.90), and it follows the swings of the share price beyond what the cases say, at about half
                        the strength; real estate has too few names to tell, and is not scaled
    the company's swing where its own margins swung more than twice as far as the cases' did, the cases move apart from their middle by the square root of the excess (apart).
                        A swing of 30 points or more is rare, so the nearest cases are far calmer companies: 80 in 100 outcomes fell where 90 should (check36, all four groups)
    year 1              moves only by the part of the year not filed yet
    a value under zero  counts as zero: shareholders cannot lose more than the price
    banks, insurers     the table starts in 2010; `widen` is a full credit cycle's width over that of 2010 to 2016, from every US bank since 1994"""
import functools
import json
import math
from pathlib import Path

VERSION = "m3q.ranges.v3"      # v3 2026-12-29 ordinary companies: the cases are also near in size (sales), SIZE_WEIGHT. v2 2026-12-25 the rank of the own swing counts the windows of unknown swing too (a third of them; left out, the most volatile company stood at rank 0.65 and got calm cases); the cases of a company whose own margins swung more than twice as far as theirs are moved apart (apart); reader_over_cases measured again on the right cases (check37). v1 2026-12-24
TABLE = Path(__file__).with_name("range_table.json")
CASES = {"ordinary": 400, "commodity": 150, "financial": 300, "real_estate": 120}
PATH = (.6, .8, .9, 1.0, 1.0)  # the margin's surprise in years 1 to 5 as a share of that of years 4 to 6
SCALE = (.7, 1.4)
LATER = 1.5                    # the later growth of a case moves at most this many times the reader's own half range
GROWTH_CAP, GROWTH_ROOM = .045, .02
GROUP = {"operating": "ordinary", "commodity": "commodity", "financial": "financial", "real_estate": "real_estate"}
APART_FROM, APART_FLOOR = 2.0, .025     # the ratio of swings the cases bear as they are; the least swing they are taken to have
SIZE_WEIGHT = 2.0              # of the distance in the rank of sales, against 1 for margin and swing: large companies are surprised less than small ones. On 5,006 past windows the ranges
                               # of the largest third get 9% narrower and those of the smallest third 11% wider; of the smallest fifth 46 outcomes in 100 fall inside the quarter
                               # points, not 42 (check71). Ordinary companies only: at banks it is the other way round, the other groups are too few
GRID = 100                     # the values are stored as this many equal steps of their distribution


@functools.lru_cache(maxsize=1)
def table():
    return json.loads(TABLE.read_text(encoding="utf-8"))


def quantile(xs, q):
    """The q-quantile of the sorted list xs, linear between neighbours."""
    k = q * (len(xs) - 1)
    i = int(k)
    return xs[i] if i + 1 >= len(xs) else xs[i] + (k - i) * (xs[i + 1] - xs[i])


def half(xs):
    xs = sorted(xs)
    return (quantile(xs, .75) - quantile(xs, .25)) / 2


def apart(swing, near):
    """The factor on the cases' shocks (growth and margins) of a company whose own swing is `swing`, theirs being `near`. Of 3,411 past
    windows of ordinary companies it touches 224: with it 49 of 100 outcomes lie inside their quarter points and 90 inside 5 to 95 (without it 41 and 80, expected 50
    and 90). Commodity 38 (33 without) and 90 (79), financial 55 (41) and 90 (83), real estate 41 (32) and 81 (72) on 64, 153 and 26 windows."""
    if swing is None:
        return 1.0
    return math.sqrt(max(1.0, swing / max(APART_FLOOR, quantile(sorted(near), .5)) / APART_FROM))


@functools.lru_cache(maxsize=512)
def cases(group, margin, swing, size=None):
    """The shocks [(growth, margin years 4 to 6, long-run margin, later growth in units of its half range)] of the CASES[group] windows nearest in rank to this
    margin and this swing (the standard deviation of the last five yearly margins; None: by margin alone), each less the middle of those windows.
    `size`: the sales in million dollars, where the group's windows carry theirs."""
    w = table()["groups"][group]["windows"]                    # [margin, swing or null, growth, margin 4-6, long-run margin, later growth(, sales)]
    n = len(w)
    ms = [x[0] for x in w]
    known = sorted(x[1] for x in w if x[1] is not None)
    mid = quantile(known, .5)
    sd = [mid if x[1] is None else x[1] for x in w]

    def ranks(v):
        """the mean rank of ties, over n (pandas' rank(pct=True))"""
        o, out, i = sorted(range(n), key=v.__getitem__), [0.0] * n, 0
        while i < n:
            j = i
            while j + 1 < n and v[o[j + 1]] == v[o[i]]:
                j += 1
            for k in range(i, j + 1):
                out[o[k]] = ((i + j) / 2 + 1) / n
            i = j + 1
        return out
    d = [(a - sum(x < margin for x in ms) / n) ** 2 for a in ranks(ms)]
    if swing is not None:
        at = sum(x < swing for x in sd) / n                   # on the footing of ranks(sd): a window of unknown swing stands at the middle one
        d = [a + (b - at) ** 2 for a, b in zip(d, ranks(sd))]
    if size is not None and len(w[0]) > 6:
        of, at = [x[6] for x in w], sum(x[6] < size for x in w) / n
        d = [a + SIZE_WEIGHT * (b - at) ** 2 for a, b in zip(d, ranks(of))]
    pick = sorted(range(n), key=lambda i: (d[i], i))[:CASES[group]]
    near, k = [w[i] for i in pick], apart(swing, [sd[i] for i in pick])
    cols = [[x[k] for x in near] for k in (2, 3, 4, 5)]
    centre = [quantile(sorted(c), .5) for c in cols]
    unit = half(cols[3]) or 1.0
    return tuple((k * (x[2] - centre[0]), k * (x[3] - centre[1]), k * (x[4] - centre[2]), (x[5] - centre[3]) / unit) for x in near)


def scale(group, reader_half, case_half, key):
    """The factor on the shocks of `key` ("growth" or "margin") from the reader's own width."""
    mid = table()["groups"][group].get("reader_over_cases", {}).get(key)
    if not mid or not case_half > 0:
        return 1.0
    return min(SCALE[1], max(SCALE[0], math.sqrt(reader_half / case_half / mid)))


def key_of(family, margins, filed_quarters, sales=None):
    """What cases() needs of a company, stored on its base: the group, the swing of the last five filed yearly margins, the part of year 1 not filed yet, the
    base year's sales in million dollars."""
    xs = [min(1.0, max(-1.0, x)) for x in margins[-5:]]
    mean = sum(xs) / len(xs) if xs else 0.0
    sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) >= 4 else None
    return {"version": VERSION, "table": table()["version"], "group": GROUP[family], "swing": sd, "unfiled": 1 - (filed_quarters or 0) / 4,
            **({"size": sales / 1e6} if sales is not None else {})}


def shocked(inp, rng, key, names, r):
    """[the inputs of every similar case], the two factors. names: (yearly growth, yearly margin, long-run margin, the range of growth) as the route calls them."""
    gk, mk, lk, gy = names
    cs = cases(key["group"], round(float(inp[mk][0]), 6), key["swing"], key.get("size"))
    grp = table()["groups"][key["group"]]
    w5, wl = grp.get("widen", {}).get("mid", 1.0), grp.get("widen", {}).get("long", 1.0)
    sg = scale(key["group"], (rng[gy][1] - rng[gy][0]) / 2, half([c[0] for c in cs]), "growth")
    sm = scale(key["group"], (rng[lk][1] - rng[lk][0]) / 2, half([c[2] for c in cs]), "margin")
    gt, u, out = inp["terminal_growth"], key["unfiled"], []
    down, up = gt - rng["terminal_growth"][0], rng["terminal_growth"][1] - gt
    for g, m5, ml, gl in cs:
        g, m5, ml = sg * g, sm * w5 * m5, sm * wl * ml
        out.append(dict(inp, **{gk: [max(-.6, x + (u if t == 0 else 1.0) * g) for t, x in enumerate(inp[gk])],
                                mk: [min(max(.95, x), max(min(-.9, x), x + m5 * p * (u if t == 0 else 1.0))) for t, (x, p) in enumerate(zip(inp[mk], PATH))],
                                lk: min(max(.9, inp[lk]), inp[lk] + ml),
                                "terminal_growth": min(gt + min(LATER, max(-LATER, gl)) * (up if gl > 0 else down), GROWTH_CAP, r - GROWTH_ROOM)}))
    return out, {"growth": sg, "margin": sm}


def spread(value, inp, rng, key, names, r):
    """{low, high, zero, cases, refused, scale, grid}: `value(inputs)` over every similar case. value returns a number, or None where the desk refuses."""
    js, sc = shocked(inp, rng, key, names, r)
    vals = [0.0 if j[names[2]] <= .002 else value(j) for j in js]
    ok = sorted(max(0.0, x) for x in vals if x is not None)
    if len(ok) < len(vals) / 2:
        return None
    return {"low": quantile(ok, .25), "high": quantile(ok, .75), "zero": sum(x <= 0 for x in ok) / len(ok), "cases": len(ok), "refused": len(vals) - len(ok), "scale": sc,
            "grid": [float(f"{quantile(ok, k / GRID):.6g}") for k in range(GRID + 1)]}


def chance(dists, price):
    """The share of the cases worth more than `price`, in the unit of the distributions: the mean of the runs'."""
    return sum(_chance(d["grid"], price) for d in dists) / len(dists)


def price_at(dists, share):
    """The highest price that `share` of the cases or more are worth more than; 0.0 where not even a price of nothing is."""
    lo, hi = 0.0, max(d["grid"][-1] for d in dists)
    if chance(dists, lo) < share:
        return 0.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if chance(dists, mid) >= share else (lo, mid)
    return lo


def _chance(g, price):
    if price < g[0]:
        return 1.0
    if price >= g[-1]:
        return 0.0
    i = max(k for k in range(len(g) - 1) if g[k] <= price)
    return 1 - (i + ((price - g[i]) / (g[i + 1] - g[i]) if g[i + 1] > g[i] else 1.0)) / (len(g) - 1)
