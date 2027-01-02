"""tracked.py - the operating valuation of the decided method with a debt that adds up, a tax rate that goes where such rates go, and other items that stay flat
(operator and outside review 2026-12-24; evidence in stocks-workspace docs/VALUATION_CHECKLIST.md, Designs 2 and 3, scripts/valuation_checks). desk.py is untouched:
the menu method values as before.

What was wrong in the frame of desk.value_operating for this use: interest grew with revenue while the borrowing that pays for growth was counted as if it raised the
return on equity, so the debt implied by the two never met; old cheap coupons were held for ever; the filed tax rate was held for ever.

The equity flow of year t, everything in dollars:
    P_t  operating profit after tax = (margin_t R_t + A_t - other - nci R_t)(1 - tau_t)       A_t amortization, its tax shield added apart; `other` = the
                                       non-operating items besides interest and the minority share, flat in dollars for ever
    I_t  net investment             = capex_t - D&A_t + w (R_t - R_t-1) in years 1 to 5; g_t+1 P_t / RONIC_t in the fade, with the gap between the two at year 5 fading out
    D_t  debt                       = max(0, D_t-1 + delta I_t), also where I_t is negative: a release of capital repays its share of the debt
    Flow_t = P_t - I_t + (D_t - D_t-1) - kd_t (1 - tau_t) (D_t-1 + D_t) / 2 - lease_t + tau_t A_t
    kd_t moves in ten equal steps from the filed rate to rf + spread(coverage, own spread, size), and stays there. Coverage: operating profit of years 3 to 5 over the
         interest the debt of those years costs at that very rate (a fixed point, from the Treasury yield up), so that cheap old coupons cannot make a deep debt look safe
         A company that earns in risky countries is not refinanced at a rate without them: `country_debt` (country.py; 2026-12-25) goes on top: whole where
         `em_borrower`; for the others never above the filed rate, which already holds what their lenders ask
    tau_t moves in five equal steps from the base year's rate to `tau_long` (tax_long)
    terminal: the year after the fade, growing at g_T for ever, less `other` flat for ever
Real estate: capex is upkeep, and depreciation above it is no loss of capital (desk.py): it goes to equity whole and repays no debt; coverage counts it."""
import functools
import math

from qwen_c.value import desk

VERSION = "m3q.tracked.v7"     # v7 2027-01-02 regulated utilities refinance at a spread of their own. v6 2026-12-30 plant of a business bought since the base year (bought_path), no working capital on the revenue it brought, no tax saving on amortization that has none. v5 2026-12-29 assets that run off within a short life, and amortization without a schedule, are written off no further than their balance. v4 2026-12-29 a filed rate outside OWN_RATE says nothing about what the market will ask. v3 2026-12-28 the refinanced spread as companies later paid it: part own spread, part coverage, part size. v2 2026-12-26 short_lived: software and contract costs written off over five years. v1 2026-12-24
DeskRefusal = desk.DeskRefusal
REFI_YEARS = 10                # how long until the whole debt has been refinanced
TAX_YEARS = 5
NO_DEBT_RATE = 0.02            # a debt that starts at 0 and grows: the rate above the Treasury until it is refinanced
# Pretax interest coverage -> spread over the Treasury: Damodaran, ratings.xls, January 2026, smaller companies; each line's spread at the middle of the line, straight
# between them. Below the first point it stays (his B-): a weaker rating prices a default, which the low case holds already
SPREAD_AT = ((1.5, .0509), (2.25, .0321), (2.75, .0275), (3.25, .0184), (3.75, .0138), (4.25, .0111), (5.25, .0089), (6.75, .0078), (8.5, .0070), (11, .0055), (15, .0040))
# What companies paid over the Treasury 7 to 10 years later (15,705 pairs of 1,097 companies, 2009 to 2026, failed ones included, companies held out by fifths;
# check59_own_spread_lasts.py, check64_level_and_weak.py): a + b x their own spread at the start + c x the table's at their later coverage + d x ln(sales / $2 billion).
# It misses by 1.40 points, the table alone by 1.80 and the own spread kept by 1.83: the table asks too much of weak companies (5.1 against 4.1 paid) and too little of
# strong ones (0.4 against 1.7). Steps for coverage under 1.5 add nothing: those who lasted paid no more
SPREAD_LATER = (.0176, .260, .372, -.0025)
SPREAD_LATER_RE = (.0091, .449, .293, 0.0)       # real estate (609 pairs, 55 companies), coverage before depreciation as here: its own spread lasts longer
# Utilities under rate regulation (1,439 pairs, 83 companies; check98_utility_debt.py): their coverage says nothing about what they pay later (.09, error .10), their customers carry the
# interest. The general rule asked .7 points too much on average and 1.0 to 1.7 at a coverage under 3; theirs misses by 0.99 points against 1.33
# (that held for a wide spread of their own too). Under an operating margin of 10% it is a seller of fuel under a utility's code, and the general rule is right (2.9 paid, 2.9 against 2.3)
SPREAD_LATER_REGULATED, REGULATED_SIC, REGULATED_MARGIN = (.0223, .187, 0.0, -.0028), (4911, 4923, 4924, 4931, 4932, 4941), .10
# The level moves with the market's own spread (Moody's Baa less the 10-year Treasury): 2.16 points on average over the years of those pairs, which count it 0.72 to 1. LEVEL_GAP: what
# interest over debt holds beyond the yield lenders ask (old dear coupons of years in which yields fell, fees), against our own names' debt at market (check63_level_today.py)
BAA_THEN, LEVEL_GAP = .0216, -.0036
OWN_SPREAD, SALES_FITTED, SPREAD_MIN = (-.03, .10), (2.5e8, 1e11), .0040
OWN_RATE = (.01, .20)          # a filed rate outside it is a convertible's coupon or fees on a small debt: the own spread is then the one the other terms give
# How much of a tax rate lasts (3,230 pairs of 1,089 companies from 2018 on, 3 and 5 years later, companies held out by fifths; check12_tax_fit.py): the weight on today's
# rate is exp(-spread / TAX_DECAY), spread = the highest less the lowest of its last three yearly rates; the rest goes to TAX_LEVEL. The statutory rate the company
# files, tried in the place of the level, missed by as much or more, also for companies whose statutory rate is not 21%
TAX_DECAY, TAX_LEVEL = .15, .209
TAX_WEIGHT_SHORT = {0: .15, 1: .15, 2: .35}      # fewer than three usable years, fitted the same way (0: not measured, as 1)
TAX_MAX_FITTED = .60                             # a rate above every rate of that history is kept
TAX_MIN_MARGIN = .03                             # a year whose pretax profit is under this share of sales gives no usable rate
TONNAGE_SIC = (4400, 4412)                       # shipping: taxed by the ship's tonnage


def spread(coverage, own, sales, real_estate=False, baa=None, regulated=False):
    """The spread over the Treasury a debt is refinanced at. own: the rate paid now less the mean 10-year Treasury of the five years the debt was sold in; None: it says nothing, and the
    one the other terms lead to stands in, before the level is moved to today's. baa: the market's
    Baa spread of the last three months (None: as in the years of the fit)."""
    table, above = SPREAD_AT[0][1], [i for i, (c, _) in enumerate(SPREAD_AT) if coverage > c]
    if above:
        (c0, s0), (c1, s1) = SPREAD_AT[above[-1]], SPREAD_AT[min(above[-1] + 1, len(SPREAD_AT) - 1)]
        table = s0 + (s1 - s0) * (coverage - c0) / (c1 - c0) if c1 > c0 else s0
    a, b, c, d = SPREAD_LATER_RE if real_estate else SPREAD_LATER_REGULATED if regulated else SPREAD_LATER
    held = lambda x, lo, hi: min(max(x, lo), hi)                                                        # noqa: E731
    rest = a + c * table + d * math.log(held(sales, *SALES_FITTED) / 2e9)
    return max(SPREAD_MIN, LEVEL_GAP + ((baa - BAA_THEN) if baa is not None else 0.0) + (rest / (1 - b) if own is None else rest + b * held(own, *OWN_SPREAD)))


def tax_long(tau, revenue, pretax, tax, fy0, *, own_law=False):
    """(the tax rate reached after TAX_YEARS years, the record of it). revenue, pretax, tax: {fiscal year end: filed value}; own_law: real estate or shipping."""
    ends = [e for e in sorted(set(revenue) & set(pretax) & set(tax)) if e <= fy0 and fy0[:4].isdigit() and int(fy0[:4]) - int(e[:4]) <= 2][-3:]
    rates = [min(.8, max(-.2, tax[e] / pretax[e])) for e in ends if pretax[e] > TAX_MIN_MARGIN * revenue[e] > 0]
    gap = max(rates) - min(rates) if len(rates) == 3 else None
    if own_law or tau > TAX_MAX_FITTED:
        w, why = 1.0, "own_law" if own_law else "outside_history"
    elif gap is not None:
        w, why = math.exp(-gap / TAX_DECAY), "three_years"
    else:
        w, why = TAX_WEIGHT_SHORT[len(rates)], "short_history"
    return w * tau + (1 - w) * TAX_LEVEL, {"from": tau, "to": w * tau + (1 - w) * TAX_LEVEL, "weight": w, "basis": why, "yearly_rates": rates, "spread": gap}


@functools.lru_cache(maxsize=4096)
def _fit(da0, gross, net, prior):
    return desk.vintages_fit({"da_org_0": da0, "gross": gross, "net": net, "gross_prior": prior})


RUN_OFF_YEARS = 3            # inputs.PLANT_LIFE[0]: new spending where the assets there are live less than that
SHORT_YEARS = 5              # operator's reviewer 2026-12-26: software and contract costs are written off over five years


def _da_path(rev, capex, d_ratio, ppe, short=None):
    """desk.da_org_path for years 1 to 5, the fit of the vintages kept between calls (one company is valued some hundred times).
    `short` (inputs.short_lived): of each year's spending above `from` x revenue, up to `cap` x revenue (None: all of it), the part written off over
    SHORT_YEARS from the year after, like the rest over the plant's life. `ppe` with a "life" (inputs.whole_rule, "assets_run_off"): the assets there are, written
    off within that life as if bought evenly over it, never more than their balance, and new spending over the least plant life."""
    if short:
        new = [max(0.0, c - short["from"] * R) for c, R in zip(capex, rev[1:])]
        new = new if short["cap"] is None else [min(x, short["cap"] * R) for x, R in zip(new, rev[1:])]
        path, rule = _da_path(rev, [c - x for c, x in zip(capex, new)], d_ratio, ppe)
        return [p + sum(new[j - 1] for j in range(1, t) if t - j <= SHORT_YEARS) / SHORT_YEARS for t, p in enumerate(path, 1)], rule
    if not ppe or not (ppe["da_org_0"] > 0 and ppe["gross"] > 0 and ppe["gross_prior"] > 0):
        return desk.da_org_path(5, rev, capex, d_ratio, ppe)
    if ppe.get("life"):
        left, out = ppe["net"], []
        for t in range(1, 6):
            old = min(left, ppe["da_org_0"] * max(0.0, ppe["life"] - t + 1) / ppe["life"])
            left -= old
            out.append(old + sum(capex[j - 1] for j in range(1, t) if t - j <= RUN_OFF_YEARS) / RUN_OFF_YEARS)
        return out, ppe["rule"]
    life, _, vint = _fit(ppe["da_org_0"], ppe["gross"], ppe["net"], ppe["gross_prior"])
    flat = _flat_path(ppe)                                     # ends with the balance it is written off from
    return [sum(c / life for a, c in enumerate(vint) if a + t <= life) + sum(capex[j - 1] / life for j in range(1, t) if 0 < t - j <= life) + flat[t - 1]
            for t in range(1, 6)], ppe.get("rule") or "vintages"


def _flat_path(ppe):
    """The amortization inside the depreciation line that _da_path holds flat (no schedule filed), years 1 to 5."""
    flat, left = (ppe or {}).get("amort_flat", 0.0), (ppe or {}).get("amort_left")
    return [flat if left is None else min(flat, max(0.0, left - flat * (t - 1))) for t in range(1, 6)]


def bought_path(ppe):
    """The depreciation of the plant that came with a business bought since the base year (bought.plant), year by year until it is written off."""
    new = (ppe or {}).get("bought")
    left, out = new["amount"] if new else 0.0, []
    while left > 1e-9 * (new or {}).get("amount", 1.0):
        out.append(min(left, new["amount"] / new["life"] if out else new["first"]))
        left -= out[-1]
    return out


def value(d):
    """d: revenue R_0..R_5, op_margin 1..5, op_margin_long, capex 1..5, d_ratio, ppe, short_lived (or None), w, p_ratio, rou_ratio, amort_schedule, amort_thereafter, other, nci (share of
    revenue), interest0, kd (or None), delta, tau, tau_long, rf (or None), country_debt (absent: 0), em_borrower (absent: no), treasury_sold (the mean Treasury of the five years to the base year's end; absent or None: rf), baa (the market's Baa spread now, or None), regulated (absent: no), r, g_T, F, ronic0, ronic_T, shares, excess_cash, stub_days, mid_year, real_estate.
    Returns the value per share and the schedule, in desk.value_operating's names where the two share a thing."""
    R, m, cx, F = [float(x) for x in d["revenue"]], [float(x) for x in d["op_margin"]], [float(x) for x in d["capex"]], int(d["F"])
    r, gT, delta, tau, tau_l = (float(d[k]) for k in ("r", "g_T", "delta", "tau", "tau_long"))
    rf = d.get("rf")                                           # None: no Treasury yield on record, the debt keeps its filed rate
    if len(R) != 6 or len(m) != 5 or len(cx) != 5:
        raise DeskRefusal("input_shape", "revenue needs 6 values, op_margin and capex 5")
    if F < 1 or not (0 <= delta < 1 and 0 <= tau < 1 and 0 <= tau_l < 1):
        raise DeskRefusal("input_invalid", "F must be at least 1, delta and the tax rates in [0, 1)")
    if not r > gT:
        raise DeskRefusal("rate_not_above_terminal_growth", f"r = {r} must exceed g_T = {gT}")
    if not (d["ronic0"] > 0 and d["ronic_T"] > 0):
        raise DeskRefusal("ronic_not_positive", "RONIC_0 and RONIC_T must be positive")
    if not d["ronic_T"] > gT:
        raise DeskRefusal("ronic_not_above_growth", f"the long-run return {d['ronic_T']:.6g} does not exceed g_T {gT}")
    if not d["shares"] > 0:
        raise DeskRefusal("shares_unavailable", "a positive share count is required")
    if not 0 <= d["stub_days"] <= 800:
        raise DeskRefusal("input_invalid", "stub_days (fiscal-year end to T) must be in [0, 800]")
    bought, saved = d.get("bought_revenue") or [0.0] * 5, 1.0 - d.get("amort_no_saving", 0.0)
    n, re, other, nci, w = 5 + F, bool(d.get("real_estate")), float(d["other"]), float(d["nci"]), float(d["w"])
    A, left = desk.amortization_path(d["amort_schedule"], d["amort_thereafter"], n)
    own, da_rule = _da_path(R, cx, float(d["d_ratio"]), d.get("ppe"), d.get("short_lived"))
    came = bought_path(d.get("ppe"))
    came += [0.0] * (n - len(came))
    da = [x + y for x, y in zip(own, came)]
    lease = float(d["p_ratio"]) - float(d["rou_ratio"])
    tau_t = lambda t: tau + (tau_l - tau) * min(1.0, t / TAX_YEARS)                                     # noqa: E731
    pre = [m[t - 1] * R[t] + A[t - 1] - other - nci * R[t] for t in range(1, 6)]                        # operating profit before interest and tax, amortization added back
    keep = [max(0.0, da[t] - cx[t]) if re else 0.0 for t in range(5)]                                   # real estate: depreciation above upkeep
    net = [cx[t - 1] - da[t - 1] + w * (R[t] - R[t - 1] - bought[t - 1]) for t in range(1, 6)]         # the price of a business bought holds its working capital
    flat = _flat_path(d.get("ppe"))
    shield = lambda t: tau_t(t) * (saved * A[t - 1] - (1 - saved) * (flat[t - 1] if t < 6 else 0.0))    # noqa: E731    the tax the amortization saves; `pre` is taxed with it added back, the flat part is not
    inv = [x + k for x, k in zip(net, keep)]                                                            # what debt helps to pay for
    # the debt and its price
    kd0 = float(d["kd"]) if d.get("kd") and d["kd"] > 0 else (r if rf is None else rf + NO_DEBT_RATE)
    debt = [float(d["interest0"]) / kd0]
    for x in inv:
        debt.append(max(0.0, debt[-1] + delta * x))
    owed, profit, kd1 = (debt[2] / 2 + debt[3] + debt[4] + debt[5] / 2) / 3, sum(pre[t] + (da[t] if re else 0.0) for t in (2, 3, 4)) / 3, kd0
    if rf is not None and d["interest0"] > 0 and owed > 0:
        sold = d.get("treasury_sold")
        own = kd0 - (rf if sold is None else sold) - (d.get("country_debt", 0.0) if d.get("em_borrower") else 0.0)       # what its countries add is put on top below
        kd1, own = rf, own if OWN_RATE[0] <= kd0 <= OWN_RATE[1] else None
        for _ in range(30):
            kd1 = rf + spread(profit / (kd1 * owed), own, R[0], re, d.get("baa"), bool(d.get("regulated")))
            kd1 += d.get("country_debt", 0.0) if d.get("em_borrower") else min(d.get("country_debt", 0.0), max(0.0, kd0 - kd1))
    kd_t = lambda t: kd0 + (kd1 - kd0) * min(1.0, t / REFI_YEARS)                                       # noqa: E731
    # years 1 to 5
    P = [pre[t - 1] * (1 - tau_t(t)) for t in range(1, 6)]
    flows = [P[t - 1] - net[t - 1] + debt[t] - debt[t - 1] - kd_t(t) * (1 - tau_t(t)) * (debt[t - 1] + debt[t]) / 2 - lease * R[t] + shield(t) for t in range(1, 6)]
    # the fade: growth, margin and return move to their long-run figures; the year-5 gap between the investment above and g P / RONIC fades out
    g5 = R[5] / R[4] - 1
    g = lambda t: gT if t > n else g5 + (gT - g5) * (t - 5) / F                                         # noqa: E731
    gap = (inv[4] + came[4] - g(6) * P[4] / desk.ronic_at(d["ronic0"], d["ronic_T"], 0.0)) / R[5]
    k5, m5, mL = keep[4] / R[5], m[4] + A[4] / R[5], float(d["op_margin_long"])
    rt, dt = R[5], debt[5]
    for t in range(6, n + 1):
        s = (t - 5) / F
        rt *= 1 + g(t)
        p = (rt * (m5 + (mL - m5) * s - nci) - other) * (1 - tau_t(t))
        i = g(t + 1) * p / desk.ronic_at(d["ronic0"], d["ronic_T"], s) + gap * (1 - s) * rt - came[t - 1]              # bought plant: until it is written off, no fade
        new = max(0.0, dt + delta * i)
        flows.append(p - i + k5 * rt + new - dt - kd_t(t) * (1 - tau_t(t)) * (dt + new) / 2 - lease * (1 - s) * rt + shield(t))
        P.append(p)
        dt = new
        debt.append(new)
    # for ever after
    r1 = rt * (1 + gT)
    p1 = r1 * (mL - nci) * (1 - tau_l)
    grows = p1 * (1 - gT / d["ronic_T"]) + k5 * r1 + gT * dt - kd1 * (1 - tau_l) * dt * (1 + gT / 2)                 # the refinanced rate, never the filed one
    tv = grows / (r - gT) - other * (1 - tau_l) / r
    disc = [(1 + r) ** -t for t in range(1, n + 1)]
    pv5, pvf, tv_pv = sum(f * q for f, q in zip(flows[:5], disc)), sum(f * q for f, q in zip(flows[5:], disc[5:])), tv * disc[-1]
    after = saved * desk.shield_after(left, A[-1] if A else 0.0, tau_l, r, n) + sum(x / (1 + r) ** t for t, x in enumerate(came[n:], n + 1))
    equity, factor = pv5 + pvf + tv_pv + after, (1 + r) ** desk.roll_years(d)
    return {"route": "operating", "desk": VERSION, "da_rule": da_rule, "pv_levels": pv5, "pv_flows": pvf, "tv": tv, "tv_pv": tv_pv, "shield_after_n_pv": after, "amort_flat_path": flat, "equity_value": equity,
            "rollforward_factor": factor, "flows_all": flows, "x_all": P, "da_path": da, "amort_path": A, "depreciation_kept": keep, "depreciation_kept_rate": k5, "wedge_rate_5": gap,
            "seam_ratio": flows[5] / flows[4] if flows[4] else None, "n_years": n, "levels_years": 5, "debt": debt, "kd_from": kd0, "kd_to": kd1,
            "coverage": profit / (kd1 * owed) if owed > 0 and kd1 > 0 else None, "tau_from": tau, "tau_to": tau_l,
            "value_per_share": (equity * factor + float(d["excess_cash"])) / float(d["shares"])}


def recompute(d, v):
    """V1 of this frame: the value again as (the business without debt) less (what the lenders get, at the shareholders' rate), from the schedule alone."""
    r, n, debt, R0 = d["r"], v["n_years"], v["debt"], d["revenue"]
    tau_t = lambda t: d["tau"] + (d["tau_long"] - d["tau"]) * min(1.0, t / TAX_YEARS)                    # noqa: E731
    kd_t = lambda t: v["kd_from"] + (v["kd_to"] - v["kd_from"]) * min(1.0, t / REFI_YEARS)                # noqa: E731
    lenders = [kd_t(t) * (1 - tau_t(t)) * (debt[t - 1] + debt[t]) / 2 - (debt[t] - debt[t - 1]) for t in range(1, n + 1)]
    after = (v["kd_to"] * (1 - d["tau_long"]) * debt[n] * (1 + d["g_T"] / 2) - d["g_T"] * debt[n]) / (r - d["g_T"]) / (1 + r) ** n
    pv = sum((f + x) / (1 + r) ** t for t, (f, x) in enumerate(zip(v["flows_all"], lenders), 1)) + v["tv_pv"] + after + v["shield_after_n_pv"]
    out = ((pv - sum(x / (1 + r) ** t for t, x in enumerate(lenders, 1)) - after) * v["rollforward_factor"] + d["excess_cash"]) / d["shares"]
    ok = lambda a, c, size=0.0: abs(a - c) <= max(1e-9 * max(1.0, abs(a), abs(c)), 1e-12 * size)         # noqa: E731  size: sales; a flow near 0 is billions less billions
    for t in range(1, 6):                                                                                 # the unlevered flow of each of the first five years from the inputs
        a, da, cx = v["amort_path"][t - 1], v["da_path"][t - 1], d["capex"][t - 1]
        wc = d["w"] * (R0[t] - R0[t - 1] - (d.get("bought_revenue") or [0.0] * 5)[t - 1])
        u = (d["op_margin"][t - 1] * R0[t] - d["other"] - d["nci"] * R0[t]) * (1 - tau_t(t)) + a - d.get("amort_no_saving", 0.0) * tau_t(t) * (a + v["amort_flat_path"][t - 1]) - (cx - da) - wc - (d["p_ratio"] - d["rou_ratio"]) * R0[t]
        if not ok(u, v["flows_all"][t - 1] + lenders[t - 1], R0[t]):
            raise AssertionError(f"V1: the year-{t} flow before debt {v['flows_all'][t - 1] + lenders[t - 1]} != {u} recomputed")
        want = max(0.0, debt[t - 1] + d["delta"] * (cx - da + wc + (max(0.0, da - cx) if d.get("real_estate") else 0.0)))
        if not ok(want, debt[t], R0[t]):
            raise AssertionError(f"V1: the year-{t} debt {debt[t]} != {want} recomputed")
    if min(debt) < 0 or not ok(out, v["value_per_share"]):
        raise AssertionError(f"V1: value per share {v['value_per_share']} != {out} recomputed, or a debt under 0")
