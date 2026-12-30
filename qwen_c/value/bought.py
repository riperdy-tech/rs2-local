"""bought.py - the non-cash charges that come with a business bought, or go with one sold, since the base year (2026-12-30).

The read's margins are after all depreciation and amortization, a bought company's included. The forecast adds back what the base year's assets are written off by, so the
charge on assets that came later was taken for cash, and the charge on assets sold went on being added back. The newest interim report's own balances say what came and went:
    acquired intangibles    balance now - balance then + written off since
    plant                   balance now - balance then - spent since + written off since
What came has to be within what was paid: the rest of a rise is software, licences or subscriber contracts the company bought in the ordinary way, which the read's capital
spending holds."""
from qwen_c.value import inputs

LEAST = 0.01                 # of the market value: a smaller change of either balance is left alone
MATERIAL = 0.05              # of the market value: a purchase at least this large says what the restricted cash of the base year was for
PLANT_LEAST = 0.05           # of the old plant: under this the change may be currency, leases or accruals
GROSS_UP = 1.35              # assets bought can stand above the price by the deferred tax and other debts that came with them
DROP = 0.20                  # of the old intangibles: a fall this large without a sale is a write-down, and the later charge is lower too
SOLD_LEAST = 0.05            # of the revenue: a smaller business sold after the interim report is left alone
YEARS_LEFT = 5.5             # balance / yearly charge where the interim files no pace: the median of the companies that do (4 to 10)
LIFE_LEAST = 3.0             # years: the shortest life bought plant is given
LIFE_SHARE = 0.65            # bought plant is written off over what is left of its life, not a new one's: its share of the company's plant life where the newest quarter does not tell


def _base_rate(a):
    """(the yearly amortization the base carries, whether by a schedule)."""
    return (a["amort_schedule"][0], True) if sum(a["amort_schedule"]) > 0 else ((a.get("ppe") or {}).get("amort_flat", 0.0), False)


def intangibles(a, s, mc, price, sold):
    """The write-off of acquired intangibles from the interim report on, in place on the base `a`; the record, or None where nothing material came or went. `price`: the most that can have come."""
    if not s.get("intangibles"):
        return None
    ppe, (then, now), f = a.get("ppe") or {}, s["intangibles"], min(1.0, s["elapsed"])
    rate, scheduled = _base_rate(a)
    if not scheduled and not a.get("ppe"):                     # the pooled ratio holds it and grows with revenue
        return None
    since = s["amort"] if s["amort"] is not None and s["amort"] >= 0.8 * rate * f else rate * f      # under the base year's pace it is a line that holds only a part
    came, quarter = now - then + since, s["amort_year"]
    if came > 0 and not LEAST * mc <= came <= price or came <= 0 and not (sold >= LEAST * mc and came <= -LEAST * mc or came <= -max(LEAST * mc, DROP * then)):
        return None
    if not rate > 0 and (came < 0 or not (s["finite"] or quarter)):
        return None
    if not rate > 0 and s["amort"] is None:                    # the old ones' charge is inside the depreciation line, its size not told: only what came is added
        now, since, f, quarter = came, 0.0, 0.5, None
        s = dict(s, schedule={"rest": None, "years": [None] * 5, "after": None})
    pace = rate + came / YEARS_LEFT if came > 0 else rate * max(0.0, 1 + came / then)
    if quarter and (quarter >= rate if came > 0 else quarter <= rate):
        pace = quarter
    rest, years = s["schedule"]["rest"], s["schedule"]["years"]
    if rest is None and None not in years[:2] and years[0] <= 1.5 * years[1] * (1 - f):            # the months left of this year under the name of the next twelve
        rest, years = years[0], [*years[1:], None]
    if rest is not None:                                       # some file the whole year's amount as what is left of it: then it is well above the pace of the months left
        first, later = rest - since if rest >= since > 0 and rest > 1.5 * pace * (1 - f) else rest, years[:4]
    elif years[0] is not None:                                 # the next twelve months, and twelve after those: laid over the company's own years
        first = years[0] * (1 - f)
        later = [None if p is None or q is None else p * f + q * (1 - f) for p, q in zip(years, years[1:])]
    else:
        first, later = min(now, pace * (1 - f)), [None] * 4
    path, left = inputs.write_off_path(later, None, pace, max(0.0, now - first))
    rec = {"came": came, "then": then, "now": now, "schedule_before": a["amort_schedule"], "flat_before": 0.0 if scheduled else rate, "pace": pace}
    a["amort_schedule"], a["amort_thereafter"] = [since + first, *path[:4]], left + path[4]
    if "amort_flat" in ppe:
        a["ppe"] = {k: v for k, v in ppe.items() if k not in ("amort_flat", "amort_left")}
    return dict(rec, schedule_after=a["amort_schedule"], thereafter=a["amort_thereafter"])


def plant(a, s, mc, price, sold):
    """The plant that came with a business bought or went with one sold, in place on `a`; the record, or None. `price`: the most that can have come."""
    ppe = a.get("ppe")
    if not ppe or not s.get("plant") or abs(ppe["net"] / s["plant"][0] - 1 if s["plant"][0] else 1) > 0.1:      # written off from more than the plant line: that line alone does not tell
        return None
    (then, now), f, holds = s["plant"], min(1.0, s["elapsed"]), a.get("da_holds_amortization")
    old, longest = ppe["da_org_0"], ppe.get("life") or ppe["gross_prior"] / ppe["da_org_0"]
    told = s["da"] is not None and (s["amort"] is not None or not holds or not _base_rate(a)[0] > 0)     # else the line's own part for plant is not known
    dep = s["da"] - ((s["amort"] or 0.0) if holds else 0.0) if told else old * f
    spent = s["capex"] if s["capex"] is not None else a["c_ratio"] * a["R0"] * f
    came = now - then - spent + dep
    if abs(came) < max(PLANT_LEAST * then, LEAST * mc) or (came < 0 and sold < LEAST * mc) or came > 2 * price:
        return None
    rec = {"came": came, "then": then, "now": now, "spent": spent, "written_off": dep}
    if came < 0:
        k = max(0.0, 1 + came / ppe["net"])
        a["ppe"] = dict(ppe, **{n: ppe[n] * k for n in ("gross_prior", "gross", "net", "da_org_0")})
        return dict(rec, kept=k)
    came = min(came, price)
    life, how = max(LIFE_LEAST, LIFE_SHARE * longest), "company"
    if told and s["da_year"] is not None and (s["amort_year"] is not None or not holds or not _base_rate(a)[0] > 0):
        more = s["da_year"] - ((s["amort_year"] or 0.0) if holds else 0.0) - old - spent / longest     # the newest quarter's own rate, less what the year's own spending adds
        if more > 0 and came / more <= longest:                # a business bought inside that quarter gives too long a life
            life, how = max(LIFE_LEAST, came / more), "newest_quarter"
    first = min(came, max(0.0, dep - old * f) + (1 - f) * came / life if told else (1 - f / 2) * came / life)
    a["ppe"] = dict(ppe, bought={"amount": came, "life": life, "first": first})
    return dict(rec, counted=came, life=life, life_from=how, first=first)


def sold_after(a, events, mc):
    """A business sold after the newest interim report: that report's balances still hold its plant and its intangibles, so what left is taken as its share of the revenue (the
    read's growth_from_deals), in place on `a`; the record or None. Known by proceeds told beside the statement's own row, or by half of the revenue gone where no row holds the proceeds."""
    g, sale = events.get("growth_from_deals") or (0.0, 0.0), events["figures"]["disposals_received"]
    gone, parts = min(1.0, -(g[0] + g[1] * (1 + g[0]))), sale.get("parts") or []
    later = sum(p["amount"] for p in parts if not p["row"]) if any(p["row"] for p in parts) else 0.0
    in_statement = sale.get("source") == "xbrl" or any(p["row"] for p in parts) or any("|" in q["quote"] for q in sale.get("quotes") or [])
    if sale["amount"] < LEAST * mc or gone < SOLD_LEAST or not (later > sale["amount"] / 2 or gone >= 0.5 and not in_statement):
        return None
    left, ppe = 1 - gone, a.get("ppe")
    if ppe:
        a["ppe"] = dict(ppe, **{n: ppe[n] * left for n in ("gross_prior", "gross", "net", "da_org_0", "amort_flat", "amort_left") if ppe.get(n) is not None})
    a["amort_schedule"], a["amort_thereafter"] = [x * left for x in a["amort_schedule"]], a["amort_thereafter"] * left
    return {"kept": left, "later": later}


def apply(a, events, debt=0.0):
    """All of it, in place on the adjusted base `a`; the record {"intangibles", "plant", "set_aside", "sold_after"} or None. `debt`: what the bought business owed
    (debt_taken_over). Real estate keeps its pooled ratio, which grows with the revenue bought."""
    s, mc = events.get("assets"), events.get("market_cap")
    if not mc or a.get("real_estate"):
        return None
    rec = (_from_the_interim(a, events, s, mc, debt) if s else None) or {}
    if not any((rec.get(k) or {}).get("came", 0.0) < 0 for k in ("intangibles", "plant")):                # a fall in the balances: they tell what left
        gone = sold_after(a, events, mc)
        rec = dict(rec, sold_after=gone) if gone else rec
    return rec if any(rec.values()) else None


def _from_the_interim(a, events, s, mc, debt):
    amount = {k: v["amount"] for k, v in events["figures"].items()}
    paid, sold = amount["acquisitions_paid"] + (events.get("stock_for_companies") or 0.0), amount["disposals_received"]
    price = GROSS_UP * (paid + debt) if paid >= LEAST * mc else 0.0
    rec = {"intangibles": intangibles(a, s, mc, price, sold)}
    came = (rec["intangibles"] or {}).get("came", 0.0)
    if came > 0 and (events.get("stock_for_companies") or 0.0) > paid / 2:             # a company bought by its shares, for shares: its old tax basis goes on
        old = max(0.0, rec["intangibles"]["now"] - came)
        a["amort_no_saving"] = (a.get("amort_no_saving", 0.0) * old + came) / (old + came)
    rec["plant"] = plant(a, s, mc, price - max(0.0, came), sold)
    held = (a.get("cash_detail") or {}).get("restricted_outside") or 0.0
    if paid >= MATERIAL * mc and held >= LEAST * mc and a["w"] * a["R0"] > held:       # money set aside for the purchase is no working capital of the business
        a["w"] -= held / a["R0"]
        rec["set_aside"] = held
    return rec
