"""inputs.py - the code-owned valuation inputs of 3Q (SPEC_m3q_valuation.md §2, §4 V8; CROSS_CHECK_Q_RULINGS batch C).

Code owns every measured quantity; the model owns the forecast (growth, margins, F, the long-run margin, RONIC_T, terminal g). Nothing
here is a default of either: an input that cannot be measured is a named refusal (desk.DeskRefusal) or, where the economics allow a
consistent zero, a stated zero with a stamp.

THE EARNINGS BASE (rulings 6, 9). From filed pretax income, so neither a one-year tax anomaly nor the interest earned on cash is
capitalised:
    pt_ex = PT_0 - C x bill - NCI_0 / (1 - tau)          C = cash + short-term investments, bill = the 3-month bill rate over FY0
    X_0   = (pt_ex + A_0)(1 - tau)                        A_0 only when the amortization basis holds in every pooled year (ruling 19)
    K_0   = OI_0 - pt_ex                                  the non-operating items only, held flat in dollars by the bridge
The operating-margin bridge X_t = (op_t R_t + A_t - K_0)(1 - tau), A_t the filed amortization schedule (0 once run off; the long-run
margin is bridged with A = 0), returns X_0 at the base year, and cash is added once, at face. K_0 carrying A_0 made the base year's
amortization permanent (found by the v1.3 production-path test, D_acquirer +12%). With no
bill rate the cash is NOT added and the interest stays in the base (stamped): never both.
"""
import itertools
import re
import statistics
from datetime import date, timedelta

from qwen_c.value import desk
from qwen_c.value.desk import DeskRefusal
from qwen_c.value.facts import (DA_EXCLUDES_AMORTIZATION, ITEM_SUBSTITUTES, PRETAX_DERIVED, PRETAX_FROM_NI, SUBSTITUTE_PREFIX, SUBSTITUTE_SCOPE_PREFIX,
                                  has_stamp, taxonomy_of)
from qwen_c.value.ix_figures import SHARES_STAMP, STAMP as IX_STAMP

INPUTS_VERSION = "m3q.inputs.v42"   # v42 2026-12-31 (decided method only): interest on cash filed as operating income, with next to nothing below it, is held apart. v41 2026-12-30 (decided method only): the year-end debt over the year's average, which the filed interest belongs to (debt_end_to_average). v40 2026-12-30 (decided method only): what the filed amortization schedule leaves of the filed balance is written off after it (rest_of_the_schedule). v39 2026-12-30 (decided method only): the amortization of acquired intangibles that the depreciation line does not hold is added back also where no full schedule is filed (amortization_left_out); base["da_holds_amortization"]; the share of it that lowers no tax bill, from the filed deferred taxes (without_tax_saving, base["amort_no_saving"]). v38 2026-12-29 (decided method only): a count refused on net income is proven after the filed preferred dividends (_verified_shares); no valued name moves. v37 2026-12-29 (decided method only): amortization is taken out of depreciation once and whole (holds_amortization, scheduled_amortization), depreciation ends with the filed assets it is written off from (written_off_assets), a net interest line is made gross by the cash interest paid (made_gross); a preferred without a balance in its first years starts the record later. v36 2026-12-29 (decided method only): a cost of debt outside the band is kept where it cannot matter or is what convertible notes pay (rate_kept). v35 2026-12-28 (decided method, the financial route): own_holders_shares. v34 2026-12-26 (decided method only): the interest as the income statement charges it (interest_basis); finance leases of a first year count in full; short_lived. v33 2026-12-25 (decided method only): the debt is at least the sum of the debt lines the balance sheet prints, a company's own tags included. v32 2026-12-25 (decided method only): a LongTermDebt equal to the long-term line leaves out the part due within a year, which is added; IFRS 16 leases already inside the borrowings are not added again. v31 2026-12-25 (decided method only): a dealer's floor-plan interest is kept apart from the debt's (k0_floor_plan). v30 2026-12-25 (decided method only): finance leases beside a debt line that does not hold them are debt, and long-term loans filed under their own names where no usual long-term line is filed. v29 2026-12-23 (decided method only): short-term investments are at most the filed total of cash and short-term investments less the cash line (a company that counts them inside its cash equivalents had them twice); base takes tau_override with every other option as before   # v28 2026-12-22 (decided method only): cash interest paid is k0_interest also where cash covers the debt and no interest expense is tagged (it stayed in the non-operating items, held flat; the cost of debt stays unused, delta 0)   # v27 2026-12-22 outside audit (decided method only): base["nonop"] is built after the interest is resolved, so a substituted interest (cash interest paid, or the filing text's) is no longer inside the non-operating items of the base year, nor of the earlier years (nonop_history); the interest added back to derive operating income is k0_interest also where cash covers the debt; a D&A line smaller than the amortization of the year leaves amortization out (da_leaves_amortization_out), so depreciation is never negative; base["dilution0"], the base year's diluted less basic count   # v26 2026-12-21 (decided method only): a base year whose negative minority share dominates while pretax income is at or below 0 in most filed years is refused (nci_negative_loss_dominant, nci_loss_dominant); an all-class year-end count far above the EPS count with a material minority share is stamped upc_share_classes_unresolved (upc_unresolved)   # v25 2026-12-20 (decided method only): base["nonop"]["op_check"], operating income against gross profit less SG&A per filed year (op_check)   # v24 2026-12-20 G2 and the outside review (decided method only): base["nonop"], the per-year non-operating items other than interest (K_other_e = OI_e - PT_e - IE_e + C_e x bill_e, the year's own bill rate from bill_history) and the tagged lines below operating income; G4 a negative minority share is 0 in pt_ex, k0 and the bridge alike (nci_negative_zeroed); G3 the preferred charge scales to the year-end balance where it moved over 20% (both balances at least 5 x the dividends) and a balance under 2 x the dividends is par only; G5 dilution carried additively (year-end basic + max(0, diluted - basic)), stamps for a count outside the band and dilution masked by a loss   # v23 2026-12-19 base audit (decided method only): G3 preferred dividends held as a fixed pretax charge pdiv/(1-tau) unless the diluted EPS counts the preferred as converted; G4 the minority share (k0_nci) scales with revenue beside interest where it is a share of profits (a negative one stays flat, stamped); G5 the year-end outstanding count (times the diluted/basic ratio) where it differs from the weighted-average count by more than 1%; G1 base["cash_detail"], the counted cash line and the restricted cash filed outside it   # v22 2026-12-15 DA2 (decided method only): the plant rule uses the gross-plant vintages only where they fit the filed capex, else net plant (gross plant keeps fully depreciated assets), and holds the base year's amortization flat where no amortization schedule is filed   # v21 v21 2026-11-19 a filed finance-lease liability is the debt wherever no debt tag resolves, also where cash would cover any debt the interest allows (it was taken as no debt: 0); where no short-term investment tag is filed, the available-for-sale debt securities maturing within one year (fair value, at most the filed total) are the short-term investments of the base and opening years (stamped st_investments_from_afs_debt_maturing_within_one_year); a name with a short-term investment tag, or with no such maturity figure for the base year, is unchanged   # v20 2026-11-19 finance-lease liabilities are the debt where no debt tag resolves and the base would be refused (the filed total, or the present value of the filed payments; parts reconciled; stamped debt_from_finance_lease_liability); names that passed before are unchanged   # v19 2026-11-19 WO_UV5: where the IFRS finance-cost bundle gives a cost of debt outside the band, ifrs-full:InterestExpense of the same year is used if it gives one inside the band (stamped interest_ifrs_expense_for_finance_costs, base["interest_ifrs_expense"]); a pooled capex or D&A series read from the filing holds the filing's years only (an assertion refusal ix_series_mixed replaces the old flag; history_short names the filing's columns); names that passed before are unchanged   # v18 2026-11-19 WO_UV3: diluted shares from class-of-stock members (proven against the member EPS by check_shares, no rescaling) where no other count resolves; every ix_read stamp of a figure the base uses reaches base["stamps"]; names that passed before are unchanged   # v17 2026-11-19 WO_UV2: senior-notes debt tags where no debt tag resolves (parts reconciled), cash interest also supplies the base year's interest where operating income is derived, an unclassified balance sheet gives working capital 0 for every family (flag working_capital_unclassified_balance_sheet), partnership units with per-unit EPS as the diluted count, a filed 0.0 preferred balance is a value and preferred dividends are taken as 0 where EPS x shares reconciles (financial route), derived-pretax and redeemable-NCI flags; names that passed before are unchanged   # v16 2026-11-19 WO_NC9c: base() takes real_estate (the decided method's real-estate family: an unclassified balance sheet gives working capital 0, a stale operating-income tag gives pretax plus interest, each stamped; False is byte-identical)   # v15 2026-11-18 WO_NC8: base() takes interest_override (the interest on borrowings stated from the filing text) where the tagged figure gives a cost of debt outside the band; stamped interest_from_filing_text, base["interest_from_filing"], the lease and financing-interest additions are not made for it, a kd_out_of_band refusal carries .figures   # v14 2026-11-18 WO_NC3: tax_rate's last rung is the statutory rate the company files for the base year (stamped tax_rate_statutory_fallback), base() carries it with a second rate (tax_fallback) and takes tau_override for the value at that rate   # v13 2026-11-18 WO_NC2: base["stamps"] also carry the substitute labels and scope stamps of equity, capex, D&A, current items and pretax income   # v12 2026-11-17 WO_NC1: labelled substitutes (period-end share count, cash interest paid) only where the exact figure is absent; base["substitutes"] only when one is used   # v11 2026-11-07 coverage A: check_shares accepts a diluted share count filed in thousands where the rescaled count reconciles with filed diluted EPS   # v10 2026-11-03 F_SPEC_valuation_menu v1.3 (F11): base["ytd"], the facts' year-to-date pair of year 1 (menu option ytd)   # v9 2026-11-03 F_SPEC_valuation_menu F6: tau = 0 where no income tax is filed; IFRS 16 lease liabilities in debt where lease interest is in the interest; kd with the financing interest outside nonoperating interest   # v8 2026-11-03 F_SPEC_valuation_menu §2.1, §6: record.rev_growth; stamps for zero and outside-band tax, kd unused at delta 0, OI from pretax plus interest, ADS share scale   # v7 2026-10-31 CROSS_CHECK_Q3 5/6 and Q3b N4/N5/N8: the financial base's data rules, common equity   # v6 2026-10-30 WO_Q6: base_financial record book_growth_max; v5 2026-10-30 B12b bounds: delta cap, negative equity at the cap, interest-only K_0 scaling   # v4 2026-10-30 B12: K_0 scales with revenue, delta at the book ratio   # v3 2026-10-30 CROSS_CHECK_Q2: net-debt delta, NCI bounds, vintages bounds, stamps
POOL_YEARS = 5
SHEET_GAP = 0.01                   # A5: a smaller difference between the debt read and the balance sheet's lines is issue costs and rounding
SHARES_YEAR_END_TOL = 0.01          # G5 (decided only): the year-end count replaces the weighted-average count when they differ by more than this
SHARES_YEAR_END_BAND = (0.75, 1.33) # G5: a year-end count outside this ratio to the basic weighted count is another class or scale: not used
PREF_PAR_MULT, PREF_CARRY_MULT, PREF_MOVE = 2.0, 5.0, 0.20   # G3 (outside review 2026-12-19): a balance under 2 x the year's dividends is a par value (a yield
                                                              # over 50%); balances of at least 5 x (a yield of at most 20%) that moved over 20% scale the charge
MIN_POOL_YEARS = 3
TAX_BAND = (0.0, 0.35)
PERSISTENT_SPREAD = 0.05
STATUTORY_UPLIFT = 0.055       # WO_NC3: the upper quartile of (measured rate - filed statutory rate) on 28 stored US filers, 2026-11-18: the second rate of a statutory fallback
TAX_DEPART = 0.05            # ruling 9: the latest in-band rate is used only within 5 points of the in-band median
KD_BAND = (0.01, 0.20)       # ruling 5 (the audited coverage rule)
KD_SMALL_DEBT, KD_SMALL_INTEREST, KD_CONVERTIBLE = .05, .005, .50          # rate_kept
SHARES_TOL = 0.05            # ruling 5: NI / diluted shares against filed diluted EPS
RONIC0_CAP = 1.0             # ruling 21 (the doctrine's cap)
EPS_ROUNDING = 0.006         # CROSS_CHECK_Q2 N15
PREF_PROOF_EPS = 0.06        # _verified_shares: the rounding is a tenth of the EPS or less
SCALE_PROOF = 1.5            # the decided method only (check_shares(loose=True)): net income per share within this factor of the filed diluted EPS proves the
                             # count's SCALE (a scale slip is a factor of 1,000); the gap itself is another numerator (preferred or participating shares, a
                             # minority's share) and is stamped. Measured 2026-11-27 on the 9 site stocks refused: gaps of 6% to 23%, one of 45% (still refused)
SCALE_GAP_PREFIX = "shares_scale_proven_eps_gap:"
NCI_MATERIAL, NCI_DOMINANT = 0.10, 0.25   # N9
NCI_LOSS_YEARS = 3           # outside review 2026-12-20: pretax income at or below 0 in at least this many of the last POOL_YEARS filed years (with a dominant negative minority share: no call)
UPC_NCI_MATERIAL = 0.05      # outside review 2026-12-20: a minority share above this part of |operating income| is material for the Up-C flag
VINTAGE_LIFE = (5, 40)       # N8
VINTAGE_RATIO_TOL = 0.5
PLANT_LIFE = (3, 40)         # DA1: the plausible life of plant, a data check (a life outside it is stamped and the next rule tried)
DA_HISTORY_WARN = 0.5        # DA1: the plant rule's year-5 ratio more than 50% from the pooled history: a warning stamp only, never a refusal


FIT_CAPEX_BAND = (0.5, 2.0)  # DA2: the vintages fit's newest vintages over the filed capex of the same years must sit in this band


def short_lived(f, e0, r0, c_ratio, d_ratio, ppe, stamps, am0):
    """What of the spending the read adds to the filed plant line is written off over tracked.SHORT_YEARS instead of the plant's life, or None
    (2026-12-26). `am0`: the base year's amortization where the company files the schedule by which it runs off, else None. Old and new are never both counted:
      with plant figures: software and contract costs up to what the base year filed for them, only where that schedule holds amortization of at least as
      much, so the old costs run off by it;
      without (or where the plant line leaves out most of what is depreciated): the spending above both the filed plant spending and the depreciation
      the pooled ratio already carries, so the old costs in that ratio stand for the new ones that replace them. Drilling is long-lived plant: not this."""
    if ppe is None:
        why = [s for s in stamps if s.startswith("da_fallback:")]
        drilled = any(v["end"] == e0 and "OilAndGas" in v["tag"] for v in (f.get("capex") or {}).get("values", []))
        none = any(s == "da_fallback:no_plant_figures" or (m := re.search(r"life_out_of_range\(life (-?[\d.]+)\)", s)) and float(m[1]) < PLANT_LIFE[0] for s in why)
        out = {"from": max(c_ratio, d_ratio), "cap": None} if none and not drilled else None
    else:
        spent = sum(_by_end(f, k).get(e0) or 0.0 for k in ("software_developed", "software_bought", "intangibles_bought"))
        out = {"from": c_ratio, "cap": spent / r0} if spent > 0 and am0 is not None and am0 >= spent else None
    if out:
        stamps.append("spending_beyond_plant_written_off_over_five_years")
    return out


HAIR = 0.10                 # a total of depreciation and amortization less than this below the amortization line in a year still holds it
PART_MIN = 0.01             # scheduled_amortization: the amortization the line leaves out counts from this share of revenue on


def holds_amortization(f, da, am, ends):
    """Whether a filed total of depreciation and amortization holds the amortization of acquired intangibles (2026-12-22: a total smaller than it cannot).
    2026-12-29: a total under it by a hair in some year before the last still does, unless the depreciation filed on a line of its own shows that both together are more
    than the total, over the years that file all three. (One total was 98% and 99% of the amortization in two early years; it was then taken to hold none, and the amortization was added back
    twice, inside the depreciation and by its filed schedule.)"""
    short = [e for e in ends if e in am and e in da and da[e] < am[e]]
    if not short:
        return True
    dep = _by_end(f, "depreciation_line")
    three = [e for e in ends if e in am and e in da and e in dep]
    return ends[-1] not in short and all(da[e] >= (1 - HAIR) * am[e] for e in short) and sum(dep[e] + am[e] for e in three) <= (1 + HAIR) * sum(da[e] for e in three)


def scheduled_amortization(f, e0, prev, da0, am0, next1, r0):
    """The base year's amortization of acquired intangibles: the filed line `am0`, or more where the line holds only a part of it (the part inside operating
    expenses, not the one inside the cost of sales). The proof is the schedule filed a year earlier: it told of more for this very year than the line shows. A
    purchase in the year does the opposite, it lifts the line above that schedule. The amount: that schedule's, or `next1`, the first year of the newest
    schedule, where purchases have lifted it since; always within the total `da0`."""
    told = _by_end(f, "amort_next_1").get(prev)
    if told is None or not min(told, next1) - am0 > PART_MIN * r0:
        return am0
    return next((a for a in sorted((told, next1), reverse=True) if a < da0), am0)


def write_off_path(filed, after, pace, left):
    """(the write-off of a balance in years 1 to 5, what is left of it after them). `filed`: the schedule's yearly amounts, None from the first one the company does
    not give; those years go on at the last filed amount, or at `pace` where none is filed, until the balance `left` is used up. A rest within 5% of the balance is
    none. No balance: `after` as filed, and nothing past year 5 where that is not filed either."""
    out = list(itertools.takewhile(lambda a: a is not None, filed))
    rest = after if left is None else max(0.0, left - sum(out))
    if out and left is not None and rest <= 0.05 * left:
        rest = 0.0
    pace = next((a for a in reversed(out) if a > 0), pace)
    while len(out) < 5:
        out.append(pace if rest is None else min(pace, rest))
        rest = None if rest is None else rest - out[-1]
    return out, rest or 0.0


def amortization_left_out(f, e0, prev, da0, holds):
    """(the base year's amortization of acquired intangibles, its next five years, what is left after them), where the depreciation line `da0` does not hold it and the
    company's filings do not carry the schedule basis of ruling 19 (every pooled year, all five years); else None (2026-12-30: it was then added back
    nowhere, though the margins are after it). `holds`: whether the line does by its tag and by holds_amortization; where the company files no yearly
    amortization, a line under what its schedule tells for the year holds none."""
    sched, told = [_by_end(f, f"amort_next_{k}").get(e0) for k in range(1, 6)], _by_end(f, "amort_next_1").get(prev)
    am0 = _by_end(f, "amortization").get(e0, _by_end(f, "amortization_ifrs").get(e0))
    if am0 is None:
        am0 = sched[0] if told is None else told
        holds = am0 is None or da0 >= am0
    if holds or not am0 > 0:
        return None
    return am0, *write_off_path(sched, _by_end(f, "amort_after_5").get(e0), am0, intangibles_left(f, e0))


def rest_of_the_schedule(f, e0, sched, am0):
    """(the five filed years, what is left after them) of a schedule whose company does not tag the amount after year five (2026-12-30: it was taken as nothing,
    at one company in five with a schedule). The rest is the filed balance of the intangibles that are written off, net or gross less accumulated, less the five years; none filed,
    or within 5%: nothing. Where the schedule holds under half of the year's charge `am0` (some leave their software out of it), the rest goes on beside it at
    the pace of the part left out, and ends with the balance."""
    gross, gone = _by_end(f, "intangibles_gross").get(e0), _by_end(f, "intangibles_written_off").get(e0)
    left = _by_end(f, "intangibles_finite").get(e0, None if gross is None or gone is None else gross - gone)
    rest = 0.0 if left is None else left - sum(sched)
    if rest <= 0.05 * (left or 0.0):
        return sched, 0.0
    out, beside = [], am0 - sched[0] if am0 > 2 * sched[0] else 0.0
    for a in sched:
        out.append(a + min(beside, rest))
        rest -= out[-1] - a
    return out, rest


NO_SAVING_USUAL = 0.77       # the median share at the 35 valued companies that file the deferred tax on their intangibles (2026-12-30)
DEFERRED_RATE = 0.25         # the rate, federal and state, those deferred taxes are measured at


def without_tax_saving(f, e0):
    """(the share of the amortization of acquired intangibles that lowers no tax bill, where from). A company bought by its shares keeps its old tax
    basis: the buyer's books then carry a deferred tax liability on the intangibles, the tax its amortization will not save. The filed liability, less the filed deferred
    tax asset on them, over DEFERRED_RATE x their balance; neither filed: the usual share."""
    owed, asset = _by_end(f, "tax_liability_intangibles").get(e0), _by_end(f, "tax_asset_intangibles").get(e0)
    left = max(_by_end(f, "intangibles_finite").get(e0, 0.0), _by_end(f, "intangibles").get(e0, 0.0))
    if (owed is None and asset is None) or not left > 0:
        return NO_SAVING_USUAL, "usual"
    return min(1.0, max(0.0, (owed or 0.0) - (asset or 0.0)) / (DEFERRED_RATE * left)), "filed"


def written_off_assets(f, e0, prev, da_left, scheduled, holds):
    """2026-12-29: the filed net balance of everything the depreciation `da_left` is written off from: plant, capitalized software where it has a line of its
    own, and acquired intangibles where neither a filed schedule nor another line writes them off. 0.0 where none is filed."""
    plant, soft, gone = _by_end(f, "ppe_net"), _by_end(f, "software_net"), _by_end(f, "software_written_off").get(e0)
    p, s = plant.get(e0) or 0.0, soft.get(e0) or 0.0
    if s and s <= p and gone is not None and prev in plant:                # is the software inside the plant line? the year's change of that line says so
        spent, cx = sum(_by_end(f, k).get(e0) or 0.0 for k in ("software_developed", "software_bought")), _by_end(f, "capex").get(e0) or 0.0
        dep = da_left - (0.0 if scheduled or not holds else _by_end(f, "amortization").get(e0) or 0.0)
        moved = p - plant[prev]
        if abs(moved - (cx + spent - dep)) < abs(moved - (cx - (dep - gone))):
            s = 0.0
    other = 0.0 if scheduled or not holds else intangibles_left(f, e0) or 0.0
    return p + s + other


def intangibles_left(f, e0):
    """The filed balance of the acquired intangibles still to be written off; None where none is filed. The line that leaves out names and licences kept
    for ever comes first."""
    return _by_end(f, "intangibles_finite").get(e0, _by_end(f, "intangibles").get(e0))


def plant_rule(ppe, net0, da0, d_ratio, c_ratio, r0, stamps, amort_flat=0.0, capex_filed=(), amort_left=None, assets=0.0, da_assets=0.0):
    """DA1 (2026-12-08) and DA2 (2026-12-15), the decided method: the plant the depreciation path is built from, or None for the pooled ratio.
    Appends its stamps. The forecast's depreciation must follow the capex the read chose (desk.da_org_path: existing plant runs off, each
    year's capex depreciates over the life), starting from the base year's level, not the 5-year average. Rules, in order:
      1. filed gross plant (prior and base year), net plant and base-year depreciation: the vintages rule, life = prior gross / depreciation,
         used only where it fits the filing (DA2): the fit's vintage growth is inside desk.FIT_G, not at its end, and its newest vintages
         (one per year of `capex_filed`, the filed capex of the pooled years, newest last) sum to FIT_CAPEX_BAND of that filed capex.
         Gross plant keeps fully depreciated assets on the books; where it does, the fit needs a past far above the filed record and fails
         this test (on 2026-12-15, 23 of 55 stored names: newest vintages 0.08-0.47 of filed capex, or the fit at its -30% end);
      2. otherwise net plant and base-year depreciation, with past capex taken as flat (uniform vintages): life L solves
         net / depreciation = (L + 1) / 2, gross = L x depreciation; rule "net_rollforward". (Net plant alone overstates the life where
         capex has been growing fast, which is why the fitted vintages come first where they fit.);
      3. (2026-12-29) otherwise every filed asset the depreciation is written off from: `assets` against `da_assets` (written_off_assets). A life in
         PLANT_LIFE: rule 2 on them ("assets_rollforward"). A life from 1 year to PLANT_LIFE: what stands on the balance sheet is written off within
         that life and new spending over the least plant life ("assets_run_off"). Never more is written off than there is: the pooled ratio went on
         adding back the write-off of software and equipment long gone, at companies that hardly spend any more. A life under 1 year means that the assets
         filed cannot carry even the past year's write-off, so others (leased fleets, wells, concessions) stand behind it: not this rule;
      4. none of these, or base-year depreciation not above 0: the pooled ratio, stamped da_fallback:<why>.
    amort_flat (DA2): where the company files no amortization schedule (ruling 19: the pooled ratio then keeps the amortization), the base
    year's amortization of acquired intangibles is held flat in dollars on top of the plant path, so the plant rule never drops it, until their filed
    balance `amort_left` is written off (2026-12-29; None: no balance filed, no end known).
    A pooled ratio below 0 is a data fault (depreciation cannot be negative): stamped da_pooled_ratio_negative."""
    if d_ratio < 0:
        stamps.append("da_pooled_ratio_negative")
    if not da0 > 0:
        stamps.append("da_fallback:base_year_depreciation_not_positive")
        return None
    out = None
    if ppe is not None:
        life = ppe["gross_prior"] / da0
        if not PLANT_LIFE[0] <= life <= PLANT_LIFE[1]:
            stamps.append(f"da_vintages_life_out_of_range(life {life:.1f})")
        else:
            _, g, vint = desk.vintages_fit(ppe)
            cx = [float(c) for c in capex_filed][-len(vint):]
            fit = sum(vint[:len(cx)]) / sum(cx) if cx and sum(cx) > 0 else None
            edge = min(g - desk.FIT_G[0], desk.FIT_G[1] - g) < 0.005
            if fit is not None and not edge and FIT_CAPEX_BAND[0] <= fit <= FIT_CAPEX_BAND[1]:
                out = dict(ppe, rule="vintages")
            else:
                stamps.append(f"da_vintages_not_fit(growth {g:+.3f}, newest vintages {'n/a' if fit is None else f'{fit:.2f}'} of filed capex)")
    if out is None:
        if not (net0 is not None and net0 > 0):
            stamps.append("da_fallback:no_plant_figures")
            return whole_rule(assets, da_assets, stamps)
        life = 2.0 * net0 / da0 - 1.0
        if not PLANT_LIFE[0] <= life <= PLANT_LIFE[1]:
            stamps.append(f"da_fallback:net_plant_life_out_of_range(life {life:.1f})")
            return whole_rule(assets, da_assets, stamps) if life < PLANT_LIFE[0] else None
        g = life * da0
        out = {"gross_prior": g, "gross": g, "net": net0, "da_org_0": da0, "rule": "net_rollforward"}
        stamps.append(f"da_net_rollforward(life {life:.1f})")
    if amort_flat > 0:
        out["amort_flat"] = amort_flat
        if amort_left is not None:
            out["amort_left"] = amort_left
        stamps.append("da_amortization_held_flat_no_schedule")
    path, _ = desk.da_org_path(5, [r0] * 6, [c_ratio * r0] * 5, d_ratio, out)
    if d_ratio > 0 and abs(path[4] / r0 / d_ratio - 1) > DA_HISTORY_WARN:
        stamps.append(f"da_differs_from_history({path[4] / r0 / d_ratio - 1:+.0%})")
    return out


def whole_rule(assets, da_assets, stamps):
    """plant_rule's third rule: the plant dict of tracked._da_path, or None."""
    life = 2.0 * assets / da_assets - 1.0 if da_assets > 0 else 0.0
    if not 1.0 <= life <= PLANT_LIFE[1]:
        return None
    rule, g = "assets_rollforward" if life >= PLANT_LIFE[0] else "assets_run_off", life * da_assets
    stamps.append(f"da_{rule}(life {life:.1f})")
    return {"gross_prior": g, "gross": g, "net": assets, "da_org_0": da_assets, "rule": rule, **({"life": life} if life < PLANT_LIFE[0] else {})}


DELTA_CAP = 0.75             # B12b (OPINION_B12b_fable.md): the book delta's ceiling
ZERO_TAX_TOL = 0.02          # F_SPEC §6 tax (a): net income within 2% of pretax income less NCI
NEAR_ZERO_TAX = 0.01         # F_SPEC v1.2: a measured median within 1 point of 0 is a zero rate, stamped
COVER_WINDOW_DAYS = 120      # WO_NC1: a cover-page share count counts for a year end only when dated within 120 days after it
DEBT_TOTAL_EXCLUDES_SHORT = {"LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"}
CURRENT_INCLUDES_SHORT = {"DebtCurrent", "CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings"}
DEBT_PART_INCLUDES_LEASES = {"LongTermDebtAndCapitalLeaseObligations", "LongTermDebtAndCapitalLeaseObligationsCurrent"}
DEBT_INCLUDES_LEASES = {"DebtAndCapitalLeaseObligations", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"}


def _by_end(f, concept):
    return {v["end"]: v["value"] for v in (f.get(concept) or {}).get("values", [])}


def check_shares(f, e0, numer, shares, stamps, what, strict=False, eps=None, loose=False):
    """Ruling 5 / N15: the per-share scale of the filed diluted shares, proven against filed diluted EPS. Returns the shares to use.
    Coverage A 2026-11-07: a count filed in thousands (the XBRL scale slip measured on SWBI) is rescaled when the count times 1e3
    reconciles, stamped. Nothing else is accepted (a 1e6 slip is not measured on any filer, so it stays refused). Not accepted, measured 11-07: reconciling on the filed diluted numerator (an
    if-converted convertible would then count as shares and as debt, CHEF), and preferred dividends without a filed preferred balance
    (State Street files its preferred in equity untagged after 2013): both stay refused."""
    eps = _by_end(f, "eps_diluted").get(e0) if eps is None else eps          # WO_UV2: the per-unit EPS of a partnership is passed in
    if not eps:
        stamps.append("shares_unreconciled_no_eps")
        return shares
    ok = lambda x: _eps_ok(x, eps)
    for k in (1.0, 1e3):
        if ok(numer / (shares * k)):
            if k != 1.0:
                stamps.append(f"shares_filed_scale_x{k:.0e}_eps_reconciled")
            return shares * k
    if loose and not strict and 1 / SCALE_PROOF <= (numer / shares) / eps <= SCALE_PROOF:      # a filed weighted-average count only, never a substitute
        stamps.append(f"{SCALE_GAP_PREFIX}{(numer / shares) / eps - 1:+.0%}")
        return shares
    if strict or "per_share_basis_unverified" not in stamps:              # strict (WO_NC1, a substitute count): the ADS allowance does not apply; F_SPEC §6: a 20-F/40-F filer (an ADS ratio) is valued
        raise DeskRefusal("shares_scale_unverified", f"{what} / diluted shares {numer / shares:.6g} against filed diluted EPS {eps:.6g}")
    stamps.append("shares_scale_unverified_ads")
    return shares


def own_holders_shares(f, e0, numer, shares, stamps):
    """The diluted count without the units of outside partners (2026-12-28). Where partners can swap their units for shares, the diluted count holds those units while the
    profit and the book used here are the company's own holders' alone: the filed diluted EPS adds the partners' profit back. The count is then the filed basic one, but
    only where own profit per diluted share misses the filed diluted EPS from below, own profit per basic share meets it, an outside share of the profit or the book is
    filed, and no convertible note is in the diluted count (its interest is added back in the same way)."""
    eps, basic = _by_end(f, "eps_diluted").get(e0), _by_end(f, "basic_shares").get(e0)
    outside = any(_by_end(f, c).get(e0) for c in ("nci_income", "nci_equity"))
    if not eps or not basic or not basic < shares or not outside or _by_end(f, "shares_of_convertibles").get(e0) or _eps_ok(numer / shares, eps) or not _eps_ok(numer / basic, eps):
        return shares
    stamps[:] = [s for s in stamps if not s.startswith(SCALE_GAP_PREFIX)] + [f"shares_without_partners_units:{basic:.0f}_of_{shares:.0f}"]
    return basic


def _eps_ok(x, eps):
    """N15: net income per share `x` against filed diluted EPS `eps`: within SHARES_TOL, or within EPS_ROUNDING (EPS is filed to the cent)."""
    return abs(x / eps - 1) <= SHARES_TOL or abs(x - eps) <= EPS_ROUNDING


def _verified_shares(f, e0, numer, substitutes, stamps, what, loose=False):
    """(shares, substituted) for `numer` at the base year `e0`, proven against filed diluted EPS (check_shares). WO_UV2: where no diluted
    weighted-average count is filed but the partnership's diluted unit count and its per-unit diluted EPS are, the units are the count, and
    they are proven against that per-unit EPS; units that do not reconcile are not used (shares_unavailable, as before). Otherwise as before.
    2026-12-29 (`loose`, the decided method): the filed EPS is after preferred dividends, so a count refused on net income is proven on net income less the FILED
    preferred dividends, which _preferred_charge charges in the value. Not on the filed income to common (Neon, 12-29): it is also lower by what is charged nowhere
    (a preferred's accretion, the share of participating securities). Not at an EPS where the rounding to the cent proves nothing (PREF_PROOF_EPS)."""
    lp, lp_eps = _by_end(f, "lp_units_diluted").get(e0), _by_end(f, "eps_lp_diluted").get(e0)
    if e0 not in _by_end(f, "diluted_shares") and lp is not None and lp > 0 and lp_eps:
        try:
            n = check_shares(f, e0, numer, lp, [], what, strict=True, eps=lp_eps)
        except DeskRefusal as e:
            if e.code != "shares_scale_unverified":
                raise
            raise DeskRefusal("shares_unavailable", f"diluted shares for {e0}; the diluted partnership units are filed but do not reconcile with the filed per-unit EPS ({e})")
        stamps.append("shares_from_partnership_units_reconciled_with_per_unit_eps")
        return n, False
    try:
        shares, sub = _shares_or_substitute(f, e0, substitutes)
    except DeskRefusal as e:
        if e.code != "shares_unavailable":
            raise
        got = _ix_shares(f, e0, numer, stamps, what)                      # WO_UV3: only where the base would be refused for the count
        if got is None:
            raise
        return got, False
    try:
        return check_shares(f, e0, numer, shares, stamps, what, strict=sub, loose=loose), sub
    except DeskRefusal as e:
        pdiv, eps = _by_end(f, "preferred_dividends").get(e0) or 0.0, _by_end(f, "eps_diluted").get(e0)
        if e.code != "shares_scale_unverified" or not loose or sub or not pdiv > 0 or abs(eps) < PREF_PROOF_EPS or not _eps_ok((numer - pdiv) / shares, eps):
            raise
        stamps.append("shares_proven_after_preferred_dividends")
        return shares, sub


def _ix_shares(f, e0, numer, stamps, what):
    """WO_UV3: the diluted count of the fiscal year `e0` from the class-of-stock members of the newest annual filing's inline XBRL (ix_figures.
    share_candidates), or None. Each candidate (one member, or the sum of members that file one EPS) is proven against ITS OWN filed diluted EPS
    with check_shares, strict, and is used only at the scale the tag states (a count that only reconciles after check_shares' thousands
    rescale is not used). Exactly one count may reconcile: none, or two different ones, and nothing is read."""
    ix = f.get("_ix_shares")
    if not ix or ix["end"] != e0:
        return None
    ok = {}
    for c in ix["candidates"]:
        try:
            n = check_shares(f, e0, numer, c["shares"], [], what, strict=True, eps=c["eps"])
        except DeskRefusal:
            continue
        if n == c["shares"]:
            ok[n] = c
    if len(ok) != 1:
        return None
    n, c = next(iter(ok.items()))
    stamps.append(f"{SHARES_STAMP}:{ix['accession']}:{'+'.join(m.split(':')[-1] for m in c['members'])}")
    stamps.append("shares_reconciled_with_class_eps")
    return n


def _eps_reconciles(f, e, numer):
    """WO_UV2: whether `numer` / the filed diluted shares of year `e` matches that year's filed diluted EPS (check_shares' reconciliation, counts in
    thousands included); False where either is not filed."""
    eps, shares = _by_end(f, "eps_diluted").get(e), _by_end(f, "diluted_shares").get(e)
    return bool(eps) and shares is not None and shares > 0 and any(_eps_ok(numer / (shares * k), eps) for k in (1.0, 1e3))


def shares_substitute(f, e0):
    """WO_NC1: (count, taxonomy, tag) of the period-end share count to stand in for an absent diluted weighted-average count for the base
    year `e0`, or None: the count filed for that year end (us-gaap CommonStockSharesOutstanding, ifrs-full NumberOfSharesOutstanding, in that
    order, as facts lists them), else the cover-page count (dei) dated within COVER_WINDOW_DAYS after the year end (the earliest such date)."""
    pe = _by_end(f, "shares_period_end").get(e0)             # facts takes the highest-priority tag per year end
    if pe is not None and pe > 0:
        return pe, taxonomy_of("shares_period_end", _tag(f, "shares_period_end", e0)), _tag(f, "shares_period_end", e0)
    lo, hi = date.fromisoformat(e0), date.fromisoformat(e0) + timedelta(days=COVER_WINDOW_DAYS)
    cover = sorted((v["end"], v["value"], v["tag"]) for v in (f.get("shares_cover") or {}).get("values", [])
                   if v["value"] > 0 and lo < date.fromisoformat(v["end"]) <= hi)
    return (cover[0][1], taxonomy_of("shares_cover", cover[0][2]), cover[0][2]) if cover else None


def interest_substitute(f, e0):
    """WO_NC1: (expense, taxonomy, tag) to stand in for a gross interest expense not filed for the base year `e0`, or None: cash interest
    paid, when positive. A net interest line is NOT taken (coordinator's audit 2026-11-17): it nets interest income, which the base
    already removes at the bill rate, and no name of the measured corpus needed it."""
    for v in (f.get("interest_paid") or {}).get("values", []):
        if v["end"] == e0 and v["value"] > 0:
            return v["value"], taxonomy_of("interest_paid", v["tag"]), v["tag"]
    return None


INTEREST_SAME = 0.005      # two filed figures are one and the same within this share
INTEREST_PART = 2.0        # cash interest paid above this many times the filed line and the interest on cash together: the line is a part of the interest, not net
INTEREST_INSIDE = 0.25     # interest filed as operating income is inside operating income where what else stands between that and pretax income is at most this share of it and of the bill interest on cash
INTEREST_NET_SHARE = 0.5   # cash interest paid above the filed line by this share of the bill interest on cash or more: the line is net of interest income


def _net_charge(net, gap):
    """The charge a filed net interest line stands for. Its tag is an income (a charge is negative), but some file the charge as a positive figure, in one
    year and not in the next: the sign that is nearer to what stands between operating and pretax income."""
    return min((-net, net), key=lambda x: abs(gap - x))


def made_gross(line, paid, i_pre):
    """The interest on the debt behind a filed `line` with nothing beside it, or None where the line is the whole charge already. The cash interest `paid` tells
    the two apart (2026-12-29): as much as the line, the interest earned sits inside operating income; above it by much of the interest on cash `i_pre`, the line
    is net of it. Held net, the interest earned was charged twice once the debt costs today's rate: outside the debt's interest, and inside its new rate."""
    return min(paid, line + i_pre) if paid is not None and i_pre > 0 and paid - line >= INTEREST_NET_SHARE * i_pre else None


def interest_basis(f, e0, gap, k0_int, i_pre, *, tagged, derived):
    """2026-12-26 (decided only): which filed line is the base year's interest, and where the interest earned on cash sits. `gap` is operating less pretax
    income. Returns (interest, its concept or None for `k0_int` as read, cash_apart, the interest the rate is measured on where it is not the one read, whether
    the years before are read as the filed line alone).
    The interest: where no gross expense is filed, cash interest paid stood in for it, and the gap between the charge and the payment sat in the "other"
    items, where the read could take it for a one-year spike and remove it. The accrued line the income statement prints is taken instead, the one of the
    filed lines nearest to `gap`.
    cash_apart: the interest earned on cash is inside the interest (a net line) or inside operating income (one derived from pretax income), so none of the
    "other" items offsets the bill interest code takes out of earnings: code holds that amount itself, flat, out of the read's reach. A line tagged as gross is
    net where nothing else stands between operating and pretax income and the cash paid says so (made_gross), or where the cash paid says so and no interest
    income is filed. A line under 0, or one that is a small part of what was paid (INTEREST_PART): there the cash paid is the interest, of the rate, of the debt it stands for and of every year of the history (2026-12-29: it
    was the rate's alone, so the debt the forecast starts from came out too small, once below 0); the interest earned is then among the other items, where
    the interest code imputes on cash offsets it."""
    paid = interest_substitute(f, e0)
    alone = lambda: (k0_int, None, True, None, False) if (gross := made_gross(k0_int, paid and paid[0], i_pre)) is None else (gross, None, False, gross, True)      # noqa: E731
    if derived:
        return alone()
    if not k0_int:
        return k0_int, None, False, None, False
    if not tagged:
        net, other = _by_end(f, "interest_net").get(e0), _by_end(f, "interest_expense_other").get(e0)
        net = None if net is None else _net_charge(net, gap)
        lines = [(abs(gap - k0_int), 2, k0_int, None)] + ([(abs(gap - net), 0, net, "interest_net")] if net is not None and net > 0 else []) + (
            [(abs(gap - other), 1, other, "interest_expense_other")] if other is not None and other > 0 else [])
        _, _, k, concept = min(lines)
        if concept:
            apart = concept == "interest_net" or abs(gap - k) <= INTEREST_SAME * k
            gross = made_gross(k, k0_int, i_pre) if apart else None
            return (k, concept, apart, None, False) if gross is None else (gross, concept, False, gross, True)
    if abs(gap - k0_int) <= INTEREST_SAME * k0_int:
        return alone()
    if tagged and paid is not None and (k0_int < 0 or e0 not in _by_end(f, "interest_income")):
        gross = made_gross(k0_int, paid[0], i_pre)
        if k0_int < 0 or (gross is not None and paid[0] > INTEREST_PART * (k0_int + i_pre)):
            return paid[0], "interest_paid", False, paid[0], False
        if gross is not None:
            return gross, None, False, gross, True
    if k0_int < 0:                                                         # an income under the tag of a charge, and no payment filed: no interest, the income stays among the other items
        return 0.0, None, False, None, False
    return k0_int, None, False, None, False


def _label(concept, tax, tag):
    return f"{SUBSTITUTE_PREFIX}{concept}:{tax}:{tag}"


def _shares_or_substitute(f, e0, substitutes):
    """(shares, substituted): the filed diluted weighted-average count for `e0`; where none is filed (None, not 0) a period-end count
    (WO_NC1), appended to `substitutes` and then reconciled strictly with filed diluted EPS, which a substitute needs: without a filed
    diluted EPS for the year it stays refused. Else shares_unavailable as before."""
    shares = _by_end(f, "diluted_shares").get(e0)
    if shares is None:
        sub = shares_substitute(f, e0)
        if sub is None:
            raise DeskRefusal("shares_unavailable", f"diluted shares for {e0}")
        if _by_end(f, "eps_diluted").get(e0) is None:
            raise DeskRefusal("shares_unavailable", f"diluted shares for {e0}; a period-end count ({sub[2]}) is filed but no diluted EPS to reconcile it")
        substitutes.append(_label("diluted_shares", sub[1], sub[2]))
        return sub[0], True
    if not shares > 0:
        raise DeskRefusal("shares_unavailable", f"diluted shares for {e0}")
    return shares, False


def _tag(f, concept, end):
    return next((v["tag"] for v in (f.get(concept) or {}).get("values", []) if v["end"] == end), None)


def statutory_rate(f, e0):
    """WO_NC3: (rate, "<taxonomy>:<tag>") of the statutory tax rate the company files for the fiscal year end `e0` in its own rate
    reconciliation, when it lies in TAX_BAND; else None. A filed 0.0 is a rate."""
    for v in (f.get("statutory_tax_rate") or {}).get("values", []):
        if v["end"] == e0 and TAX_BAND[0] <= v["value"] <= TAX_BAND[1]:
            return v["value"], f"{taxonomy_of('statutory_tax_rate', v['tag'])}:{v['tag']}"
    return None


def tax_rate(f, e0=None):
    """V8: (tau, stamp). The in-band years (provision / pretax in [0, 0.35], positive pretax) of the last 8: with >= 3 of them, their median
    unless the latest year is in band and within 5 points of it (then the latest); with fewer, the latest if in band; else a persistent
    rate (>= 3 measured years, all >= 0, within 5 points): their median. F6: else, with no income-tax fact filed at all (the base year's
    pretax income derived by facts._derive), a zero rate. F_SPEC §6: else, with no provision filed for the base year `e0`
    and its filed net income within 2% of pretax income less NCI, a zero rate; else, with >= 3 measured years, zero when their median
    is within 1 point of 0 (v1.2), else their UNCLAMPED median when it lies in [0, 1); else (WO_NC3) the statutory rate the company files for
    `e0` when it lies in the band, stamped tax_rate_statutory_fallback (the last rung: every rung above comes first); else refused."""
    tax, pre = _by_end(f, "tax_provision"), _by_end(f, "pretax_income")
    years = sorted(set(tax) & set(pre))
    rates = [(e, tax[e] / pre[e]) for e in years if pre[e] > 0][-8:]
    band = [t for _, t in rates if TAX_BAND[0] <= t <= TAX_BAND[1]]
    latest_in_band = rates and rates[-1][0] == years[-1] and TAX_BAND[0] <= rates[-1][1] <= TAX_BAND[1]
    if len(band) >= 3:
        med = statistics.median(band)
        if latest_in_band and abs(rates[-1][1] - med) <= TAX_DEPART:
            return rates[-1][1], "tax_rate_measured"
        return med, "tax_rate_multi_year_median"
    if latest_in_band:
        return rates[-1][1], "tax_rate_measured_short_history"
    recent = [t for _, t in rates]
    if len(recent) >= 3 and min(recent) >= 0 and max(recent) - min(recent) <= PERSISTENT_SPREAD and max(recent) < 1:
        return statistics.median(recent), "tax_rate_persistent_outside_band"
    e0 = e0 if e0 is not None else max(pre, default=None)
    if any(v["end"] == e0 and has_stamp(v, PRETAX_FROM_NI) for v in (f.get("pretax_income") or {}).get("values", [])):
        return 0.0, "tax_zero_no_tax_filed"                                # F6: no income-tax fact of any kind is filed (facts._derive)
    ni, nci = _by_end(f, "net_income").get(e0), _by_end(f, "nci_income").get(e0, 0.0)
    if e0 in pre and e0 not in tax and ni is not None and abs(ni - (pre[e0] - nci)) <= ZERO_TAX_TOL * abs(pre[e0] - nci):
        return 0.0, "tax_zero_no_provision"
    if len(recent) >= 3 and abs(statistics.median(recent)) < NEAR_ZERO_TAX:   # F_SPEC v1.2: a shipper's ~0% median (INSW -0.06%)
        return 0.0, "tax_rate_median_near_zero"
    if len(recent) >= 3 and 0 <= statistics.median(recent) < 1:
        return statistics.median(recent), "tax_rate_median_outside_band"
    sr = statutory_rate(f, e0)
    if sr is not None:
        return sr[0], "tax_rate_statutory_fallback"
    raise DeskRefusal("tax_unavailable", f"no usable measured tax rate (latest {rates[-1][1] if rates else None}); no statutory rate in the band is filed for {e0}")


def debt_total(f, end, decided=False):
    """(debt at fiscal-year end `end`, how) or (None, None) when no debt tag is filed for it (rulings 5, 27).
    `decided` (2026-12-25): a LongTermDebt that is the long-term line to the dollar, beside a part due within a year, is that line under a second name
    and no total: the lines are added up."""
    tot, nc, cur, sh = (_by_end(f, k).get(end) for k in ("debt_total", "debt_noncurrent", "debt_current", "debt_short"))
    if decided and tot is not None and tot == nc and cur and _tag(f, "debt_total", end) == "LongTermDebt":
        tot = None
    if tot is not None:
        t = _tag(f, "debt_total", end)
        if t in DEBT_TOTAL_EXCLUDES_SHORT and sh is not None:
            return tot + sh, f"{t}+short"
        return tot, t
    if nc is None and cur is None and sh is None:
        return None, None
    parts = (nc or 0.0) + (cur or 0.0)
    if sh is not None and _tag(f, "debt_current", end) not in CURRENT_INCLUDES_SHORT:
        parts += sh
    return parts, "components"


def noncurrent_loans(f, end):
    """The long-term borrowing of a year for which none of the usual long-term debt lines is filed: loans, a line of credit and unsecured bonds
    under their own names (one shipowner's balance sheet: only the $168 million due within a year was read, of $900 million). 0 where a usual line is filed."""
    if end in _by_end(f, "debt_noncurrent"):
        return 0.0
    return sum(_by_end(f, k).get(end) or 0.0 for k in ("line_of_credit_noncurrent", "loans_noncurrent", "unsecured_debt_noncurrent"))


def _rounding_unit(values):
    """The largest power of ten that divides every non-zero figure: the precision the filing printed them at (1 when none is rounded)."""
    ints, unit = [abs(int(round(v))) for v in values if v], 1
    while ints and all(i % (unit * 10) == 0 for i in ints):
        unit *= 10
    return unit


def senior_debt(f, end):
    """WO_UV2: (debt at `end`, how) from the senior-notes tags, or (None, None). SeniorNotes is the total; SeniorLongTermNotes is its non-current part
    and SeniorNotesCurrent its current part (a current part not filed is none). The total is used only when it is filed beside its non-current
    part and the parts sum to it within the rounding of the filed figures (each printed figure is off by at most half the unit it is printed in,
    so the sum of n figures by at most n/2 units); otherwise nothing is read. A long-term line of credit, filed apart from the notes, is added."""
    tot, nc, cur = (_by_end(f, k).get(end) for k in ("debt_senior_total", "debt_senior_noncurrent", "debt_senior_current"))
    if tot is None or nc is None:
        return None, None
    figures = [tot, nc] + ([cur] if cur is not None else [])
    if abs(nc + (cur if cur is not None else 0.0) - tot) > len(figures) / 2 * _rounding_unit(figures):
        return None, None
    loc = _by_end(f, "line_of_credit_noncurrent").get(end)
    return tot + (loc if loc is not None else 0.0), "SeniorNotes" + ("+LongTermLineOfCredit" if loc is not None else "")


def finance_lease_debt(f, end):
    """(finance-lease liability at `end`, how) or (None, None): the debt of a company whose only borrowing is finance leases. The filed total
    (FinanceLeaseLiability) is used; where it is not filed, the present value the lease maturity table states (the payments due less the
    undiscounted excess, both filed). Either figure is refused where a filed part contradicts it: the current and non-current parts, when both
    are filed, must sum to it within the rounding of the filed figures (as senior_debt), and a non-current part alone must not exceed it."""
    tot, nc, cur, due, exc = (_by_end(f, k).get(end) for k in ("finance_lease_total", "finance_lease_noncurrent", "finance_lease_current",
                                                               "finance_lease_payments_due", "finance_lease_undiscounted_excess"))
    how = "FinanceLeaseLiability"
    if tot is None and due is not None and exc is not None:
        tot, how = due - exc, "FinanceLeaseLiabilityPaymentsDue-UndiscountedExcessAmount"
    if tot is None:
        return (nc + cur, "FinanceLeaseLiabilityNoncurrent+Current") if nc is not None and cur is not None else (None, None)
    figures = [v for v in (tot, nc, cur, due, exc) if v is not None]
    slack = len(figures) / 2 * _rounding_unit(figures)
    if nc is not None and cur is not None and abs(nc + cur - tot) > slack:
        return None, None
    if nc is not None and nc > tot + slack:
        return None, None
    return tot, how


E0_DEFERRED = "earnings_base_not_positive_in_base_year"     # the stamp of base(defer_e0=True) where X_0 is not above 0
E0_PRETAX_POSITIVE = "base_year_pretax_income_positive"     # with it: the filed pretax income is above 0, and X_0 is not only by the cash interest and minority share code takes out


def rate_kept(kd, debt, interest, cash, market_cap, notes):
    """Why a cost of debt outside KD_BAND does not stop the valuation (decided method, 2026-12-29), or None. The debt is priced at the filed rate now and at the market's rate after ten years
    (tracked.value), so a low filed rate leaves out a few years of interest at most: no matter where cash covers the debt or the debt is under KD_SMALL_DEBT of the market value, and no error
    where convertible notes, which pay 0% to 1%, are KD_CONVERTIBLE of it or more. What the market will ask is then not read from the filed rate (tracked.OWN_RATE). A high one is fees on a small debt where the year's interest is under KD_SMALL_INTEREST of the market value."""
    if kd > KD_BAND[1]:
        return "small_interest" if interest <= KD_SMALL_INTEREST * market_cap else None
    if kd <= 0:
        return None
    return ("cash_covers_the_debt" if debt <= cash else "small_debt" if debt <= KD_SMALL_DEBT * market_cap else
            "convertible_notes" if sum(n["principal"] for n in notes or ()) >= KD_CONVERTIBLE * debt else None)


def base(f, *, market_cap, bill_rate, tau_override=None, interest_override=None, real_estate=False, interest_swap=None, defer_e0=False, decided=False,
         bill_history=None):
    """The measured base for value_operating. `market_cap` (USD, from the formation's price row) sets delta at market weights (O5);
    `bill_rate` (a fraction, or None) is the 3-month bill rate over the base fiscal year (the cash term). `bill_history` (the decided method only;
    {fiscal year end: that year's bill rate or None}) prices the cash term of the earlier years in base["nonop"]; None: no earlier year is priced. `tau_override` (WO_NC3):
    replaces the rate tax_rate returns in the base, RONIC and the NCI term, nothing else (the value at a statutory fallback's second rate).
    `interest_override` (WO_NC8, a number in the filing's currency): replaces the tagged interest expense of the base year where it is read, in the
    cost of debt, the interest scaled with revenue (k0_interest) and the interest added back in RONIC; the IFRS 16 lease and financing-interest
    additions are not made (the figure is the interest on borrowings alone). The band still applies. None: byte-identical to before.
    `real_estate` (WO_NC9c, the decided method's real-estate family only; False: byte-identical to before): two data rules that real-estate balance
    sheets and income statements fail structurally are replaced, each stamped. (1) No current assets and no current liabilities filed for the base
    year (an unclassified balance sheet): working capital is 0 (`nwc_not_classified_taken_as_0`); one of the two filed still refuses. (2) The
    operating-income tag is stale: operating income is pretax income plus interest expense for every year, as when the tag is never filed
    (`oi_from_pretax_plus_interest`, `operating_income_tag_stale_not_used`). Nothing else is relaxed.
    WO_UV2, every family: an unclassified balance sheet (no current assets and no current liabilities for the base year) gives working capital 0 also
    where total assets and total liabilities are filed for that year (`working_capital_unclassified_balance_sheet`); where operating income is derived
    and the base year has no gross interest expense, cash interest paid supplies it (as the labelled substitute below does); where no debt tag resolves
    and the filed interest would exceed cash even at the band's lowest rate, the senior-notes tags are read for both years (senior_debt).
    WO_UV5, every family: where the interest read is the IFRS finance-cost bundle (ifrs-full:FinanceCosts) and the cost of debt it gives is outside the band,
    ifrs-full:InterestExpense of the same year is tried: base calls itself with that figure as the interest (`interest_swap` names the refused and the
    used tag; the lease and financing-interest additions are not made, as for any other stated interest) and returns that base if it passes the band,
    stamped. No tolerance against cash interest. If it is also outside, the first refusal stands (and says so)."""
    rev = _by_end(f, "revenue")
    ends = sorted(rev)[-POOL_YEARS:]
    if len(ends) < MIN_POOL_YEARS:
        raise DeskRefusal("history_short", f"{len(ends)} fiscal years of revenue; at least {MIN_POOL_YEARS} are needed to pool")
    e0 = ends[-1]
    if any(not rev[e] > 0 for e in ends):
        raise DeskRefusal("revenue_not_positive", f"a pooled year has revenue <= 0: {[(e, rev[e]) for e in ends if not rev[e] > 0]}")
    stale = {c: d for c, d in (f.get("_stale") or {}).items() if c in ("net_income", "capex", "da", "revenue", "pretax_income", "operating_income")}
    # WO_NC9c: a stale operating-income tag is replaced below, not refused. `decided` (the decided method only; False: as before) does the same for every
    # family: a company that stopped filing the tag is then treated as one that never filed it.
    oi_stale = (real_estate or decided) and stale.pop("operating_income", None) is not None
    if stale:
        raise DeskRefusal("facts_stale", f"concepts end before the latest revenue year {e0}: {stale}")
    if f.get("_latest_annual_period") and f["_latest_annual_period"] > e0:
        raise DeskRefusal("base_year_not_latest_annual", f"the newest eligible annual report is for {f['_latest_annual_period']}, the facts end {e0}")
    marks = {x for c in ("revenue", *ITEM_SUBSTITUTES) for v in (f.get(c) or {}).get("values", []) for x in (v.get("stamp") or "").split(";")}
    stamps = ["rou_depreciation_not_separated", "leases_not_modeled"] + sorted(x for x in marks if x.startswith(SUBSTITUTE_SCOPE_PREFIX))     # WO_NC2
    substitutes = sorted(x for x in marks if x.startswith(SUBSTITUTE_PREFIX))
    stamps += _ix_marks(f, ends)                                           # WO_UV3: figures read from the filing's inline XBRL
    if real_estate:
        stamps.append("real_estate_base")                                    # WO_NC9c
    if any((v.get("form") or "").startswith(("20-F", "40-F")) for v in f["revenue"]["values"]):
        stamps.append("per_share_basis_unverified")                         # ruling 18: no ADS ratio is applied
    else:
        stamps.append("split_after_fy0_unchecked")                          # CROSS_CHECK_Q2 #18: split detection not built
    tau, s = tax_rate(f, e0)
    stamps.append(s)
    tax_fallback = None
    if s == "tax_rate_statutory_fallback":                                 # WO_NC3: the filed rate drives the value; a second rate rides beside it
        pre_all = _by_end(f, "pretax_income")
        n_pre = [pre_all[e] for e in ends if e in pre_all]                  # the pooled window's fiscal years with a filed pretax income
        tax_fallback = {"rate": tau, "rate_alt": tau + STATUTORY_UPLIFT, "source_tag": statutory_rate(f, e0)[1],
                        "positive_pretax_years": sum(x > 0 for x in n_pre), "pretax_years": len(n_pre)}
        stamps.append(f"tax_fallback_positive_pretax_years:{tax_fallback['positive_pretax_years']}_of_{tax_fallback['pretax_years']}")
    if tau_override is not None:
        tau = tau_override
    if any(has_stamp(v, PRETAX_DERIVED) for v in (f.get("pretax_income") or {}).get("values", [])):          # WO_UV2: derived or widened figures stay visible
        stamps.append(PRETAX_DERIVED)
    if any(v["end"] == e0 and has_stamp(v, "nci_income_includes_redeemable_nci") for v in (f.get("nci_income") or {}).get("values", [])):
        stamps.append("nci_income_includes_redeemable_nci")
    ni, da, cx, am, pt, oi = (_by_end(f, k) for k in ("net_income", "da", "capex", "amortization", "pretax_income", "operating_income"))
    if not oi or oi_stale:                                                 # F_SPEC §6: OperatingIncomeLoss not filed in any year (WO_NC9c: or, for real estate, stale)
        ie_all = _by_end(f, "interest_expense")
        oi = {e: pt[e] + ie_all[e] for e in pt if e in ie_all}
        stamps.append("oi_from_pretax_plus_interest")
        if oi_stale:
            stamps.append("operating_income_tag_stale_not_used")
        if e0 in pt and e0 not in ie_all:                                  # WO_UV2: no gross interest for the base year: cash interest paid, where the base would be refused
            sub = interest_substitute(f, e0)
            if sub is not None:
                oi[e0] = pt[e0] + sub[0]
                substitutes.append(_label("interest_expense", sub[1], sub[2]))
                stamps.append("oi_interest_from_cash_interest_paid")
        if decided:                                                        # the same stand-in for the record's other years, so the margin record is not one year long
            more = [e for e in ends[:-1] if e in pt and e not in ie_all and interest_substitute(f, e) is not None]
            for e in more:
                oi[e] = pt[e] + interest_substitute(f, e)[0]
            if more:
                stamps.append(f"oi_record_years_from_cash_interest_paid:{len(more)}")
    for name, series in (("net_income", ni), ("da", da), ("capex", cx), ("pretax_income", pt), ("operating_income", oi)):
        if e0 not in series:
            raise DeskRefusal("input_missing" if name not in ("operating_income",) else "bridge_unavailable", f"{name} for the latest fiscal year {e0}")
    pool = [e for e in ends if e in da and e in cx]
    if len(pool) < MIN_POOL_YEARS:
        raise DeskRefusal("history_short", f"{len(pool)} years with revenue, D&A and capex; at least {MIN_POOL_YEARS} are needed" + _single_source_note(f))
    # ruling 19: the amortization basis holds in every pooled year, or nowhere
    sched = [_by_end(f, f"amort_next_{k}").get(e0) for k in range(1, 6)]
    after = _by_end(f, "amort_after_5").get(e0)
    use_amort = all(a is not None for a in sched) and all(e in am for e in pool)
    da_tag = {v["end"]: v["tag"] for v in f["da"]["values"]}
    da_without_am = set(DA_EXCLUDES_AMORTIZATION)
    if decided:                                    # a total that does not hold the amortization, whatever the tag is called
        more = {t for t in {da_tag[e] for e in pool} - da_without_am if not holds_amortization(f, da, am, [e for e in pool if da_tag[e] == t])}
        da_without_am |= more
        stamps += [f"da_leaves_amortization_out:{t}" for t in sorted(more)]
    if use_amort:
        a0, amort_schedule, amort_after = am[e0], sched, (after if after is not None else 0.0)
        if decided and not real_estate and da_tag[e0] not in da_without_am:
            a0 = scheduled_amortization(f, e0, ends[-2], da[e0], am[e0], sched[0], rev[e0])
        if after is None:
            if decided and not real_estate:
                amort_schedule, amort_after = rest_of_the_schedule(f, e0, sched, am[e0])
            stamps.append("amortization_after_year5_not_filed" + (":from_the_balance" if amort_after > 0 or amort_schedule != sched else ""))
    else:
        a0, amort_schedule, amort_after = 0.0, [0.0] * 5, 0.0
        stamps.append("amortization_basis_not_filed_every_year")
        alone = amortization_left_out(f, e0, ends[-2], da[e0], da_tag[e0] not in da_without_am) if decided and not real_estate else None
        if alone:
            a0, amort_schedule, amort_after = alone
            da_without_am.add(da_tag[e0])
            stamps.append(f"amortization_outside_the_depreciation_line:{a0:.0f}")
    # the cash term (ruling 6)
    cash = _by_end(f, "cash")
    if e0 not in cash:
        raise DeskRefusal("input_missing", f"cash for {e0}")
    sti = _by_end(f, "st_investments")
    if not sti:                                    # no short-term investment tag: the filed maturity table of the AFS debt securities
        afs = _by_end(f, "afs_debt_total")
        within = {e: min(v, afs.get(e, v)) for e, v in _by_end(f, "afs_debt_within_one_year").items() if e in (e0, ends[-2])}
        if e0 in within:
            sti = within
            stamps.append("st_investments_from_afs_debt_maturing_within_one_year" + ("" if ends[-2] in within else ":opening_year_not_filed"))
    if decided:                                    # 2026-12-23: investments the cash line already holds are not counted again
        both = _by_end(f, "cash_and_st_total")
        inside = [e for e in sti if e in both and e in cash and sti[e] > max(0.0, both[e] - cash[e])]
        sti = {e: max(0.0, both[e] - cash[e]) if e in inside else v for e, v in sti.items()}
        if e0 in inside:
            stamps.append("st_investments_already_in_the_cash_line")
    c_l = cash[e0] + sti.get(e0, 0.0)
    if bill_rate is None:
        i_pre, excess_cash = 0.0, 0.0
        stamps.append("cash_term_not_available_no_bill_rate")
    else:
        i_pre, excess_cash = c_l * bill_rate, c_l
    nci = _by_end(f, "nci_income").get(e0)
    if nci is None:
        nci = 0.0
        stamps.append("nci_not_filed")
    elif decided and nci_loss_dominant(f, e0):                          # outside review 2026-12-20: no sound value from GAAP earnings here
        raise DeskRefusal("nci_negative_loss_dominant", f"NCI {nci:.6g} against pretax income {pt[e0]:.6g}; pretax income at or below 0 in most filed years")
    elif pt[e0] > 0 and abs(nci) / pt[e0] > NCI_DOMINANT:                # N9: the K_0 dollar hold of the NCI share is not valid then
        raise DeskRefusal("nci_dominant", f"NCI {nci:.6g} is {abs(nci) / pt[e0]:.0%} of pretax income")
    elif pt[e0] > 0 and abs(nci) / pt[e0] > NCI_MATERIAL:
        stamps.append("nci_material")
    pref_charge, preferred = (_preferred_charge(f, e0, ends[-2], ni.get(e0), tau, stamps) if decided else (0.0, None))       # G3
    nci_eff = max(nci, 0.0) if decided else nci      # G4 (outside review 2026-12-19): losses allocated to a minority (tax-equity allocations) are no lasting credit
    if decided and nci < 0:
        stamps.append("nci_negative_zeroed")
    pt_ex = pt[e0] - i_pre - nci_eff / (1 - tau) - pref_charge
    x0 = (pt_ex + a0) * (1 - tau)
    if not x0 > 0:
        if not defer_e0:
            raise DeskRefusal("e0_not_positive", f"X_0 = {x0:.6g}: no earnings base (O7)")
        stamps.append(E0_DEFERRED)        # the decided method only (False: as before): its forecast is the read's margins, and X_0 enters it through ronic0 alone
        if pt[e0] > 0:
            stamps.append(E0_PRETAX_POSITIVE)
    k0 = oi[e0] - pt_ex
    k0_int = (_by_end(f, "interest_expense").get(e0) or 0.0) if interest_override is None else interest_override                  # B12b: only interest scales with revenue (debt grows with it)
    stamps.append("bridge_constant_from_base_year")
    r_sum = sum(rev[e] for e in pool)
    part = use_amort and a0 != am[e0]              # the amortization line holds a part of it: only the base year's is known whole
    d_ratio = (da[e0] - a0) / rev[e0] if part else sum(da[e] - (am[e] if use_amort and da_tag[e] not in da_without_am else 0.0) for e in pool) / r_sum
    if part:
        stamps.append(f"amortization_line_holds_a_part:{am[e0]:.0f}_of_{a0:.0f}")
    c_ratio = sum(cx[e] for e in pool) / r_sum
    capex_record = {e: cx[e] / rev[e] for e in pool}
    ac, lc, eq, ie, gw, ia = (_by_end(f, k) for k in ("assets_current", "liabilities_current", "equity", "interest_expense", "goodwill",
                                                       "intangibles"))
    ta, tl = _by_end(f, "assets_total"), _by_end(f, "liabilities_total")
    unclassified = e0 not in ac and e0 not in lc and (real_estate or (e0 in ta and e0 in tl))     # WO_NC9c: neither filed for the base year: an unclassified balance sheet (WO_UV2: every family, total assets and liabilities filed)
    if not (e0 in ac and e0 in lc) and not unclassified:
        raise DeskRefusal("input_missing", f"current assets and current liabilities for {e0}")
    debt0, how0 = debt_total(f, e0, decided)
    if how0 and how0.startswith("LongTermDebt") and _tag(f, "debt_current", e0) == "LongTermDebtCurrent":
        stamps.append("debt_total_tag_ambiguous")                          # CROSS_CHECK_Q2 #27 (MTCH)
    prev = ends[-2]
    debt_prev, _ = debt_total(f, prev, decided)
    if decided and how0 == "components" and (more := noncurrent_loans(f, e0)):       # A5 (2026-12-25): only the part due within a year was read
        debt0, how0 = debt0 + more, "components+noncurrent_loans"
        debt_prev = debt_prev + noncurrent_loans(f, prev) if debt_prev is not None else None
        stamps.append("debt_noncurrent_part_from_loan_tags")
    sheet, sheet_cur, later = (_by_end(f, k) for k in ("debt_on_balance_sheet", "debt_on_balance_sheet_current", "debt_current_shown_later"))       # A5: the decided method asks for them
    cur_added = 0.0
    if decided and how0 == "components" and e0 in later and e0 not in _by_end(f, "debt_current") and e0 not in _by_end(f, "debt_short"):
        debt0, cur_added, how0 = debt0 + later[e0], later[e0], "components+current_shown_later"
        debt_prev = debt_prev + later.get(prev, 0.0) if debt_prev is not None else None
        stamps.append("debt_current_from_a_later_quarter")
    from_sheet = decided and debt0 is None and bool(sheet.get(e0)) and prev in sheet      # no listed tag at all, nor the senior-notes or lease tags below: the balance sheet's own lines
    if from_sheet and senior_debt(f, e0)[0] is None and finance_lease_debt(f, e0)[0] is None:
        debt0, debt_prev, how0, cur_added = sheet[e0], sheet[prev], "balance_sheet_lines", sheet_cur[e0]
        stamps.append(f"debt_from_balance_sheet_lines:{_tag(f, 'debt_on_balance_sheet', e0)}")
    interest = ie.get(e0) if interest_override is None else interest_override                              # WO_NC8
    if decided and how0 == "balance_sheet_lines" and not interest and _by_end(f, "interest_in_inventory").get(e0):
        interest = _by_end(f, "interest_in_inventory")[e0]                  # the debt's rate and capital; not in k0_interest: the cost of sales holds it already
        stamps.append("interest_inside_the_cost_of_sales")
    if interest_swap is not None:
        stamps.append(f"interest_ifrs_expense_for_finance_costs:refused={interest_swap[0]}:used={interest_swap[1]}")          # WO_UV5
    elif interest_override is not None:
        stamps.append("interest_from_filing_text")
    if debt0 is None:
        # F_SPEC §6: kd is unused when delta = 0 (desk.equity_ronic). With no debt tag, delta is 0 when even the most debt the filed
        # interest allows at the band's lowest rate (interest / KD_BAND[0]) is covered by cash and short-term investments
        if interest and interest / KD_BAND[0] > c_l:
            (s0, h0), (sp, _) = senior_debt(f, e0), senior_debt(f, prev)        # WO_UV2: only where the base would be refused
            stamp = "debt_from_senior_notes_tags_parts_reconciled"
            if s0 is None or sp is None:
                (s0, h0), (sp, _) = finance_lease_debt(f, e0), finance_lease_debt(f, prev)
                stamp = "debt_from_finance_lease_liability"
            if s0 is None or sp is None:
                raise DeskRefusal("debt_unavailable", f"interest expense {interest:.6g} is filed for {e0} but no debt tag resolves")
            debt0, how0, debt_prev = s0, h0, sp
            stamps.append(stamp)
        else:
            (s0, h0), (sp, _) = finance_lease_debt(f, e0), finance_lease_debt(f, prev)
            if s0 is not None and sp is not None:                          # a filed lease liability is debt, covered by cash or not
                debt0, how0, debt_prev = s0, h0, sp
                stamps.append("debt_from_finance_lease_liability")
            else:
                debt0, how0 = 0.0, "no_debt_filed"
                stamps += ["no_debt_filed"] + (["debt_unresolved_bounded_by_interest", "kd_unused_delta_zero"] if interest else [])
    if debt_prev is None:
        debt_prev = 0.0 if how0 == "no_debt_filed" else None
    if debt_prev is None:
        raise DeskRefusal("debt_unavailable", f"no debt tag resolves for the opening year {prev}")
    sub_interest = None
    if debt0 > 0 and not interest:
        sub_interest = interest_substitute(f, e0) if (e0 not in ie and debt0 > c_l) else None      # WO_NC1: only where the base would be refused
        if sub_interest is not None:
            interest, k0_int = sub_interest[0], sub_interest[0]
            if _label("interest_expense", sub_interest[1], sub_interest[2]) not in substitutes:
                substitutes.append(_label("interest_expense", sub_interest[1], sub_interest[2]))
        elif debt0 > c_l:
            raise DeskRefusal("debt_without_interest", f"debt {debt0:.6g} at {e0} with no filed interest expense")
        else:
            stamps.append("kd_unused_delta_zero")                         # F_SPEC §6: net debt <= 0, so delta = 0
            paid = interest_substitute(f, e0) if decided and e0 not in ie and interest_override is None else None
            if paid is not None and not k0_int:                            # the debt still costs its interest, whatever cash stands beside it
                k0_int = paid[0]
                stamps.append("interest_paid_held_as_interest_cash_covers_debt")
    if decided:                                    # G2, once the interest is resolved (2026-12-22: before it, a substituted interest sat inside the non-operating items and was zeroed with them)
        if not k0_int and "oi_interest_from_cash_interest_paid" in stamps:
            k0_int = oi[e0] - pt[e0]                                       # the interest added back to derive OI_0 is interest, also where cash covers the debt
        concept = rate_on = None
        as_filed = False
        apart = "oi_from_pretax_plus_interest" in stamps
        free = interest_override is None and interest_swap is None and None in [_by_end(f, "floor_plan_notes").get(e) for e in (e0, prev)]
        if apart or free:
            k0_int, concept, apart, rate_on, as_filed = interest_basis(f, e0, oi[e0] - pt[e0], k0_int, i_pre if free else 0.0, tagged=e0 in ie, derived=apart)
        earned = _by_end(f, "interest_income_operating").get(e0)           # 2026-12-31: a payment company earns interest on its customers' money as revenue. What code imputes on that cash
        if free and not apart and not as_filed and earned is not None and i_pre > 0 and earned >= INTEREST_NET_SHARE * i_pre and abs(oi[e0] - pt[e0] - k0_int) <= INTEREST_INSIDE * min(earned, i_pre):
            apart = True                                                   # then stood among the "other" items as a cost of the same size; the read took it out there, and code a second time with the cash
            stamps.append("interest_on_cash_inside_operating_income")
        if concept:
            stamps.append(f"interest_as_charged:{_tag(f, concept, e0)}")
        if apart:
            stamps.append("interest_on_cash_held_apart")
        if as_filed:
            stamps.append("interest_net_line_made_gross")
        nonop = nonop_history(f, ends, oi, pt, e0, oi[e0] - pt[e0] + (0.0 if apart else i_pre) - k0_int, cash, sti, bill_history or {}, stamps, k0_int, concept, apart or as_filed)
        if apart or as_filed:
            nonop["cash_apart"] = i_pre if apart else 0.0                  # held flat by code, outside the "other" items
        nonop["op_check"] = op_check(f, e0)                                # 2026-12-20
    # F6: IFRS 16 puts the interest on lease liabilities in finance costs. Where the base year's filed lease interest lies inside the
    # interest read, the lease liabilities (both years) are debt, so kd, delta, the capital and the interest added back share one basis;
    # their current part leaves working capital as current debt does
    li, ll = _by_end(f, "lease_interest_ifrs16").get(e0), _by_end(f, "lease_liabilities_ifrs16")
    lease_cur = 0.0
    if (interest and sub_interest is None and li is not None and 0 < li <= interest and e0 in ll and prev in ll and how0 != "no_debt_filed"
            and how0 not in DEBT_INCLUDES_LEASES and interest_override is None          # not for a substituted interest: whether it holds the lease interest is not filed
            and not (decided and _by_end(f, "financing_liabilities_ifrs").get(e0) == debt0)):      # 2026-12-25: IAS 7's total of all financing liabilities, leases included, is the borrowings line: they are inside it
        debt0, debt_prev, how0 = debt0 + ll[e0], debt_prev + ll[prev], f"{how0}+lease_liabilities"
        stamps.append("debt_includes_ifrs16_lease_liabilities")
        if e0 in _by_end(f, "lease_liabilities_current_ifrs16"):
            lease_cur = _by_end(f, "lease_liabilities_current_ifrs16")[e0]
        else:
            stamps.append("current_lease_liabilities_not_separated")
    # A5 (2026-12-25), the same for a US filer's finance leases: their interest is inside the interest expense, so the liability is debt too, unless the
    # debt line read already holds it. (One retailer: $1.4 billion of debt was read, $2.0 billion of finance leases beside it was not, and the interest
    # of both looked like a rate of 18%, which the refinancing then took down to 6%.) Operating leases stay in the rent, inside operating costs.
    held = {_tag(f, k, e0) for k in ("debt_noncurrent", "debt_current")} if how0.startswith("components") else {how0.split("+")[0]}
    printed = _tag(f, "debt_on_balance_sheet", e0) or ""
    if (decided and how0 != "no_debt_filed" and "debt_from_finance_lease_liability" not in stamps and not held & (DEBT_INCLUDES_LEASES | DEBT_PART_INCLUDES_LEASES)
            and not (how0 == "balance_sheet_lines" and "lease" in printed.lower())):
        (s0, h0), (sp, _) = finance_lease_debt(f, e0), finance_lease_debt(f, prev)
        if sp is None and not any(prev in _by_end(f, k) for k in ("finance_lease_total", "finance_lease_noncurrent", "finance_lease_current", "finance_lease_payments_due")):
            sp = 0.0                                                       # 2026-12-26: leases that came in the base year, with a company bought: no line for the year before
        if s0 and sp is not None:
            debt0, debt_prev, how0 = debt0 + s0, debt_prev + sp, f"{how0}+finance_leases"
            stamps.append("debt_includes_finance_lease_liability")
            if e0 in _by_end(f, "finance_lease_current"):
                lease_cur = _by_end(f, "finance_lease_current")[e0]
            else:
                stamps.append("current_lease_liabilities_not_separated")
    # A5 (2026-12-25): never less than the balance sheet prints. A line under a name of its own beside a listed debt tag (convertible notes next to loans, a
    # credit line next to a term loan) was left out, and with it what the shareholders do not own; its interest then looked like a high rate on the rest
    if decided and e0 in sheet and sheet[e0] - debt0 > SHEET_GAP * sheet[e0]:
        counted_cur = _by_end(f, "debt_current").get(e0, 0.0) + _by_end(f, "debt_short").get(e0, 0.0) + lease_cur + cur_added
        cur_added += min(sheet[e0] - debt0, max(0.0, sheet_cur[e0] - counted_cur))
        stamps.append(f"debt_raised_to_the_balance_sheet_lines:{sheet[e0] - debt0:.0f}:{printed}")
        debt0, debt_prev, how0 = sheet[e0], max(debt_prev, sheet.get(prev, 0.0)), f"{how0}+balance_sheet_lines"
    # F6: InterestExpenseNonoperating excludes, by its definition, the interest a financing arm reports inside operating expenses
    # (FinancingInterestExpense), while the debt tags carry that arm's debt: kd takes both interests (kd only; the bridge keeps the former)
    kd_interest = interest
    if decided and rate_on is not None:
        kd_interest = rate_on
        if not as_filed:
            stamps.append("kd_on_cash_interest_paid_filed_line_is_net")
    fin = _by_end(f, "financing_interest").get(e0)
    if interest and fin is not None and interest_override is None and _tag(f, "interest_expense", e0) == "InterestExpenseNonoperating":
        kd_interest = interest + fin
        stamps.append("kd_includes_financing_interest")
    # A5 (2026-12-25): a dealer's floor plan, the notes its inventory is bought with. They stay in working capital (a current liability that grows with
    # sales) and their interest stays a cost that grows with sales: it is not the interest of the debt counted here, and the refinancing never touches it
    floor, owed = 0.0, [_by_end(f, "floor_plan_notes").get(e) for e in (e0, prev)]
    if decided and interest and None not in owed and sum(owed) > 0:
        floor = _by_end(f, "floor_plan_interest").get(e0)
        tagged = floor is not None and 0 < floor < interest
        floor = floor if tagged else interest * sum(owed) / (sum(owed) + debt0 + debt_prev)           # not filed apart: one rate over the notes and the debt
        interest, kd_interest, k0_int = interest - floor, kd_interest - floor, max(0.0, k0_int - floor)
        stamps.append("floor_plan_interest_kept_apart_from_debt" + ("" if tagged else ":by_balance"))
    kd = kd_interest / ((debt0 + debt_prev) / 2) if interest and debt0 + debt_prev > 0 else 0.0
    at_end = debt0 / ((debt0 + debt_prev) / 2) if decided and interest and debt0 + debt_prev > 0 else 1.0
    if abs(at_end - 1) > 0.1:
        stamps.append(f"opening_debt_is_the_year_end_debt:{at_end:.2f}_of_the_average")
    swap_note = ""
    if interest and debt0 + debt_prev > 0 and not KD_BAND[0] <= kd <= KD_BAND[1]:
        alt = _by_end(f, "interest_expense_ifrs").get(e0)                  # WO_UV5: the IFRS interest expense where the bundle is out of band
        if interest_override is None and _tag(f, "interest_expense", e0) == "FinanceCosts" and alt is not None and alt > 0:
            try:
                return base(f, market_cap=market_cap, bill_rate=bill_rate, tau_override=tau_override, interest_override=alt, real_estate=real_estate,
                            interest_swap=("ifrs-full:FinanceCosts", "ifrs-full:InterestExpense"), defer_e0=defer_e0, decided=decided,
                            bill_history=bill_history)
            except DeskRefusal as second:
                if second.code != "kd_out_of_band":
                    raise
                swap_note = f"; ifrs-full:InterestExpense ({alt:.6g}) for the same year is also outside"
    kept = rate_kept(kd, max(debt0, debt_prev), kd_interest, c_l, market_cap, f.get("_convertibles")) if decided and interest and debt0 + debt_prev > 0 and not KD_BAND[0] <= kd <= KD_BAND[1] else None
    if kept:
        stamps.append(f"cost_of_debt_outside_the_band_kept:{kept}:{kd:.4f}")
    if interest and debt0 + debt_prev > 0 and not KD_BAND[0] <= kd <= KD_BAND[1] and not kept:
        refusal = DeskRefusal("kd_out_of_band", f"kd = interest / average debt = {kd:.4f}, outside {KD_BAND}" + swap_note + (
            "; the interest stated from the filing text, in place of the tagged figure, is also outside" if interest_override is not None else ""))
        refusal.figures = {"fy0": e0, "tag": _tag(f, "interest_expense", e0), "interest": interest, "kd_interest": kd_interest, "debt0": debt0,     # WO_NC8: what the cloud read is shown
                           "debt_prev": debt_prev, "debt_basis": how0, "kd": kd}
        raise refusal
    cur_debt = _by_end(f, "debt_current").get(e0, 0.0) + (_by_end(f, "debt_short").get(e0, 0.0)
                                                           if _tag(f, "debt_current", e0) not in CURRENT_INCLUDES_SHORT else 0.0) + lease_cur + cur_added
    if unclassified:
        nwc0 = 0.0
        stamps += ["nwc_not_classified_taken_as_0", "working_capital_unclassified_balance_sheet"]
    else:
        nwc0 = (ac[e0] - cash[e0] - sti.get(e0, 0.0)) - (lc[e0] - cur_debt)
    w = nwc0 / rev[e0]
    if not (prev in eq and prev in cash):
        raise DeskRefusal("input_missing", f"equity and cash for {prev} (the opening capital)")
    for c in ("goodwill", "intangibles", "st_investments"):
        if not (sti if c == "st_investments" else _by_end(f, c)):
            stamps.append(f"{c}_not_filed_taken_as_0")                    # N14
    # ruling 21: tangible capital, the return capped at 100%
    tangible = eq[prev] + debt_prev - cash[prev] - sti.get(prev, 0.0) - gw.get(prev, 0.0) - ia.get(prev, 0.0)
    ronic0 = (x0 + (interest or 0.0) * (1 - tau)) / tangible if tangible > 0 else float("inf")
    if not ronic0 > 0 and E0_DEFERRED not in stamps:                      # deferred: the base-year return is not used (decided_value.value_inputs)
        raise DeskRefusal("ronic_not_positive", f"RONIC_0 = {ronic0:.6g}")
    if ronic0 > RONIC0_CAP:
        ronic0 = RONIC0_CAP
        stamps.append("ronic0_capped_at_100pct" if tangible > 0 else "tangible_capital_not_positive_ronic0_capped")
    if not (market_cap and market_cap > 0):
        raise DeskRefusal("market_cap_unavailable", "delta needs the market value of equity")
    net_debt = max(0.0, debt0 - c_l)                                       # N10: net of cash and short-term investments
    delta_market = net_debt / (net_debt + market_cap)                     # O5's market weight, kept as a diagnostic
    if e0 not in eq:
        raise DeskRefusal("input_missing", f"book equity for {e0}")
    # B12 (b12_leverage.json): the book ratio new capital is funded at; B12b bounds (OPINION_B12b_fable.md): capped at DELTA_CAP, and a
    # negative book equity is valued at the cap, stamped, not refused
    if net_debt <= 0:
        delta = 0.0
    elif eq[e0] <= 0:
        delta = DELTA_CAP
        stamps.append("book_equity_negative_delta_at_cap")
    else:
        delta = net_debt / (net_debt + eq[e0])
        if delta > DELTA_CAP:
            delta = DELTA_CAP
            stamps.append("delta_book_capped")
    if how0 in ("DebtAndCapitalLeaseObligations", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"):
        stamps.append("debt_includes_finance_leases")
    if delta > 0:
        stamps.append("leverage_book_ratio_assumed")                      # B12: debt grows with the business at its book ratio
    shares, shares_sub = _verified_shares(f, e0, ni[e0], substitutes, stamps, "NI", loose=decided)
    stamps.append("shares_period_end_not_weighted_average" if shares_sub else "shares_weighted_average_diluted")
    shares_weighted = shares
    if decided and not shares_sub:
        shares = year_end_shares(f, e0, shares, stamps, ni.get(e0))       # G5
    if decided:
        upc = upc_unresolved(f, e0, shares)
        if upc is not None:
            stamps.append(f"upc_share_classes_unresolved: all classes {upc:.2f} x the share count used, with a material minority share; the value per share may be overstated")
    # ruling 4: the vintages D&A rule from filed PP&E (prior gross, gross, net, D&A_org of the base year); else pooled, stamped
    short = None
    gross, net = _by_end(f, "ppe_gross"), _by_end(f, "ppe_net")
    holds = da_tag[e0] not in da_without_am
    no_saving, how_saving = without_tax_saving(f, e0) if decided and not real_estate else (0.0, "")
    if no_saving > 0 and (sum(amort_schedule) > 0 or (holds and am.get(e0, 0.0) > 0)):
        stamps.append(f"amortization_without_a_tax_saving:{no_saving:.0%}_{how_saving}")
    da_org0 = da[e0] - ((a0 if use_amort else am.get(e0, 0.0)) if holds else 0.0)   # N8: always without amortization
    ppe = ({"gross_prior": gross[prev], "gross": gross[e0], "net": net[e0], "da_org_0": da_org0}
           if prev in gross and e0 in gross and e0 in net and gross[e0] > 0 and da_org0 > 0 else None)
    if decided and not real_estate:
        am_flat = am[e0] if (not use_amort and e0 in am and am[e0] > 0 and holds) else 0.0   # DA2
        da_assets = da_org0 if use_amort else da[e0]
        ppe = plant_rule(ppe, net.get(e0), da_org0, d_ratio, c_ratio, rev[e0], stamps, amort_flat=am_flat,
                          capex_filed=[cx[e] for e in pool], amort_left=intangibles_left(f, e0), da_assets=da_assets,
                          assets=written_off_assets(f, e0, prev, da_assets, use_amort, holds))   # DA1/DA2: depreciation follows the read's capex
        if ppe is None or not ppe["rule"].startswith("assets_"):           # there all new spending is written off within the life of the assets it joins
            short = short_lived(f, e0, rev[e0], c_ratio, d_ratio, ppe, stamps, a0 if use_amort else None)
    elif ppe is None:
        stamps.append("da_vintages_no_gross_ppe")
    else:
        # N8: the vintages rule only within bounds: life in [5, 40], its year-5 D&A ratio (flat revenue, pooled capex) within +-50% of pooled
        life = round(ppe["gross_prior"] / ppe["da_org_0"])
        path, _ = desk.da_org_path(5, [rev[e0]] * 6, [c_ratio * rev[e0]] * 5, d_ratio, ppe)
        if not (VINTAGE_LIFE[0] <= life <= VINTAGE_LIFE[1] and abs(path[4] / rev[e0] / d_ratio - 1) <= VINTAGE_RATIO_TOL):
            ppe = None
            stamps.append(f"da_vintages_out_of_bounds(life {life})")
    return {"version": INPUTS_VERSION, "fy0": e0, "ppe": ppe, "revenue_hist": [rev[e] for e in ends], "R0": rev[e0], "x0": x0, "m0": x0 / rev[e0],
            "oi0": oi[e0], "k0": k0, "k0_interest": k0_int, **({"k0_floor_plan": floor} if floor else {}), "op_margin0": oi[e0] / rev[e0], "d_ratio": d_ratio, "c_ratio": c_ratio, "w": w, "tau": tau,
            "ronic0": ronic0, "delta": delta, "delta_market": delta_market, "kd": kd, "debt0": debt0, "debt_basis": how0, **({"debt_end_to_average": at_end} if decided else {}), "shares": shares, "excess_cash": excess_cash,
            "cash_interest_pretax": i_pre, "bill_rate": bill_rate, "amort_schedule": amort_schedule, "amort_thereafter": amort_after,
            "amort_no_saving": no_saving, "da_holds_amortization": holds, "p_ratio": 0.0, "rou_ratio": 0.0, "stamps": stamps + substitutes, **({"substitutes": substitutes} if substitutes else {}),
            **({"tax_fallback": tax_fallback} if tax_fallback else {}),
            **({"options": {k: True for k, on in (("defer_e0", defer_e0), ("decided", decided)) if on}} if defer_e0 or decided else {}),
            **({"interest_from_filing": {"value": interest_override, "tagged_value": ie.get(e0), "kd_used": kd}} if interest_override is not None and interest_swap is None else {}),
            **({"interest_ifrs_expense": {"value": interest_override, "refused_tag": interest_swap[0], "used_tag": interest_swap[1],
                                          "tagged_value": ie.get(e0), "kd_used": kd}} if interest_swap is not None else {}),
            **({"real_estate": True} if real_estate else {}),
            # G4: a share of profits scales with revenue; a minority absorbing losses is 0 (above)
            **({"k0_nci": nci_eff / (1 - tau), "preferred": preferred, "shares_weighted": shares_weighted, "nonop": nonop,
                "dilution0": None if shares_sub else dilution0(f, e0, shares_weighted),
                "cash_detail": cash_detail(f, e0, cash[e0], sti.get(e0, 0.0))} if decided else {}),     # G1, G3, G4, G5
            "da_rule": (ppe.get("rule") or "vintages") if ppe else "pooled", **({"short_lived": short} if short else {}),
            "ytd": _ytd(f, e0),
            "record": {"op_margin": {e: oi[e] / rev[e] for e in ends if e in oi}, "capex_ratio": capex_record,
                       "rev_growth_max": max(rev[ends[i]] / rev[ends[i - 1]] - 1 for i in range(1, len(ends))),
                       "rev_growth": {c[i]: rev[c[i]] / rev[c[i - 1]] - 1 for c in [_year_chain(ends)] for i in range(1, len(c))}}}  # F_SPEC §2.1


def _preferred_charge(f, e0, prev, ni0, tau, stamps):
    """G3 (decided only): (pretax charge, record). The base year's filed preferred dividends are a claim ahead of the common holders; held as a fixed
    pretax charge pdiv / (1 - tau) (the after-tax dividend, a perpetual preferred) inside K_0. Not charged where the filed diluted EPS reconciles on
    net income BEFORE the preferred dividends (the preferred counted as converted in the diluted shares: charging it would count it twice), nor where
    the preferred is gone at the base year's end: every preferred balance filed for that date (in equity, its liquidation preference, or in temporary
    equity) is 0 while one was above 0 a year before (converted into common, which the year-end count then holds, or redeemed). Where a preferred
    balance is filed with no dividends for the year, nothing is guessed: stamped."""
    pdiv = _by_end(f, "preferred_dividends").get(e0)
    concepts = ("preferred_equity", "preferred_liquidation", "preferred_temporary")
    now = [v for c in concepts for v in [_by_end(f, c).get(e0)] if v is not None]
    before = [v for c in concepts for v in [_by_end(f, c).get(prev)] if v is not None]
    bal = max(now, default=None)
    if pdiv is None or not pdiv > 0:
        if bal is not None and bal > 0:
            stamps.append("preferred_balance_filed_without_dividends_not_charged")
        return 0.0, None
    if now and max(now) == 0 and max(before, default=0.0) > 0:
        stamps.append("preferred_gone_at_year_end_not_charged")
        return 0.0, {"dividends": pdiv, "balance": 0.0, "charge_pretax": 0.0, "if_converted": False, "gone": True}
    eps, sh = _by_end(f, "eps_diluted").get(e0), _by_end(f, "diluted_shares").get(e0)
    run_rate, scaled = pdiv, None
    bal_prev = max(before, default=None)
    if bal is not None and 0 < bal < PREF_PAR_MULT * pdiv:            # outside review 2026-12-19: a balance under 2 x the dividends is a par value, not the claim
        stamps.append("pdiv_par_value_only")
    elif bal is not None and bal_prev is not None and min(bal, bal_prev) >= PREF_CARRY_MULT * pdiv and abs(bal / bal_prev - 1) > PREF_MOVE:
        run_rate = pdiv * bal / ((bal_prev + bal) / 2)                # a partial redemption or an issue during the year: the year-end balance's dividends
        scaled = {"balance_prev": bal_prev, "balance": bal, "dividends_filed": pdiv}
        stamps.append("pdiv_scaled_to_yearend_balance")
    if eps and sh and ni0 is not None:
        err = lambda n: min(abs(n / (sh * k) - eps) for k in (1.0, 1e3))           # noqa: E731
        if err(ni0) < err(ni0 - pdiv):
            stamps.append("preferred_counted_as_converted_in_diluted_eps_not_charged")
            return 0.0, {"dividends": pdiv, "balance": bal, "charge_pretax": 0.0, "if_converted": True}
    else:
        stamps.append("preferred_charge_eps_not_checked")
    stamps.append("preferred_dividends_held_as_fixed_charge")
    return run_rate / (1 - tau), {"dividends": pdiv, "balance": bal, "charge_pretax": run_rate / (1 - tau), "if_converted": False,
                                  **({"scaled_to_yearend": scaled} if scaled else {})}


def nci_loss_dominant(f, e0):
    """Outside review 2026-12-20 (decided only): True where the base year's minority share is negative and dominant (|NCI| above NCI_DOMINANT of
    the larger of |pretax income| and |operating income|, or pretax income at or below 0 while net income to the company is above 0) and pretax
    income is at or below 0 in at least NCI_LOSS_YEARS of the last POOL_YEARS filed years. A GAAP residual-earnings value is not reliable then:
    the earnings base is losses offset by allocations to a minority (such as tax-equity structures)."""
    nci, pt = _by_end(f, "nci_income").get(e0), _by_end(f, "pretax_income")
    if nci is None or not nci < 0 or e0 not in pt:
        return False
    oi, ni = _by_end(f, "operating_income").get(e0), _by_end(f, "net_income").get(e0)
    big = max(abs(pt[e0]), abs(oi) if oi is not None else 0.0)
    dominant = abs(nci) > NCI_DOMINANT * big or (pt[e0] <= 0 and ni is not None and ni > 0)
    ends = sorted(e for e in pt if e <= e0)[-POOL_YEARS:]
    return dominant and sum(1 for e in ends if pt[e] <= 0) >= NCI_LOSS_YEARS


def upc_unresolved(f, e0, shares):
    """Outside review 2026-12-20 (decided only, a flag): the ratio of the filed year-end count of all classes to the share count used, where it
    is above SHARES_YEAR_END_BAND's top and the base year's minority share is above UPC_NCI_MATERIAL of |operating income| (an Up-C whose
    sponsor's units sit in the minority share: whole-company earnings over one class overstate the value per share); else None."""
    pe, nci, oi = _by_end(f, "shares_period_end").get(e0), _by_end(f, "nci_income").get(e0), _by_end(f, "operating_income").get(e0)
    if pe is None or nci is None or oi is None or not shares > 0 or not pe / shares > SHARES_YEAR_END_BAND[1]:
        return None
    return pe / shares if abs(nci) > UPC_NCI_MATERIAL * abs(oi) else None


def year_end_shares(f, e0, shares, stamps, ni0=None):
    """G5 (decided only): the share count at the base year's end. The filed year-end outstanding count, times the year's diluted/basic weighted ratio
    (from v24: plus the year's dilution, diluted less basic weighted, at least 0) at the scale check_shares proved for the diluted count, replaces the weighted-average count `shares` where the two differ by more
    than SHARES_YEAR_END_TOL (a buyback or an issue during the year). Not used, stamped, where a part is not filed or the year-end count is not
    within SHARES_YEAR_END_BAND of the basic weighted count (another class of stock, or another scale)."""
    pe, basic, dil = (_by_end(f, "shares_period_end").get(e0), _by_end(f, "basic_shares").get(e0) or _by_end(f, "basic_shares_ifrs").get(e0),
                      _by_end(f, "diluted_shares").get(e0))
    if not (pe and basic and dil and pe > 0 and basic > 0 and dil > 0):
        stamps.append("shares_year_end_not_checked")
        return shares
    if not SHARES_YEAR_END_BAND[0] <= pe / basic <= SHARES_YEAR_END_BAND[1]:
        stamps.append(f"share_count_yearend_outside_band:{pe / basic:.2f}")
        return shares
    if ni0 is not None and ni0 < 0 and dil == basic:
        stamps.append("dilution_masked_by_loss")                          # a loss year's diluted count leaves out anti-dilutive options and units
    scale = shares / dil                                                  # the scale check_shares proved for the diluted count
    cand = (pe + max(0.0, dil - basic)) * scale                            # outside review 2026-12-19: dilution is added, not multiplied (a buyback does not shrink the options)
    if abs(cand / shares - 1) <= SHARES_YEAR_END_TOL:
        return shares
    stamps.append(f"shares_year_end_outstanding_used:{cand / shares - 1:+.1%}")
    return cand


def dilution0(f, e0, shares_weighted):
    """The base year's dilution in shares (diluted less basic weighted-average count, at least 0) at the scale check_shares proved for the diluted
    count, as year_end_shares adds it; None where either count is not filed. The decided method adds it to an interim's basic count."""
    basic, dil = _by_end(f, "basic_shares").get(e0) or _by_end(f, "basic_shares_ifrs").get(e0), _by_end(f, "diluted_shares").get(e0)
    return max(0.0, dil - basic) * shares_weighted / dil if basic and dil else None


def cash_detail(f, e0, cash0, sti0):
    """G1 (decided only): what the cash counted as excess is. `line` the tag counted; `includes_restricted` whether that line includes restricted
    cash; `restricted_outside` the restricted cash the company reports OUTSIDE the counted line (the filed total including restricted cash less the
    counted line, both at the base year's end; None where not both are filed or the difference is negative); `restricted_filed` every filed
    restricted-cash figure of the base year (total, current, noncurrent)."""
    tag = _tag(f, "cash", e0)
    total = _by_end(f, "cash_incl_restricted").get(e0)
    incl = tag is not None and "RestrictedCash" in tag
    outside = 0.0 if incl else (total - cash0 if total is not None and total >= cash0 else None)
    filed = {k: v for k in ("restricted_cash", "restricted_cash_current", "restricted_cash_noncurrent")
             for v in [_by_end(f, k).get(e0)] if v is not None and v > 0}
    return {"line": tag, "cash": cash0, "st_investments": sti0, "includes_restricted": incl, "ifrs": tag == "CashAndCashEquivalents",           # the ifrs-full tag (us-gaap files ...AtCarryingValue)
            "restricted_outside": outside, "restricted_filed": filed}


NONOP_LINES = {"nonop_equity_method": ("equity-method income", "recurring", "positive = income"),
               "nonop_pension": ("pension cost other than service cost", "recurring", "positive = a cost"),
               "nonop_fx": ("foreign-exchange gains and losses", "transient", "positive = a gain"),
               "nonop_extinguishment": ("gains and losses on extinguishing debt", "transient", "positive = a gain"),
               "nonop_investments": ("gains and losses on investments", "transient", "positive = a gain"),
               "nonop_other": ("other non-operating income and expense", "mixed", "positive = income")}


def nonop_history(f, ends, oi, pt, e0, k_other0, cash, sti, bills, stamps, k0_int=0.0, concept=None, cash_apart=False):
    """G2 (decided only): {"history": {end: K_other}, "k_other0", "lines": {concept: {end: value}}, "years_left_out": [...]}. K_other is every item
    between operating income and pretax income other than the interest on debt and the interest code imputes on cash:
    K_other_e = OI_e - PT_e - IE_e + C_e x bill_e, each year at its own bill rate (`bills`); the base year is code's own k_other0, so the series and
    the bridge agree exactly. An earlier year enters only where its interest and its bill rate are known (else it would mix interest in): years left
    out are named; a company that files no interest in any year has 0 in every year (as k0_int). Where the base year's own interest `k0_int` is not a
    tagged one (cash interest paid, or the filing text's), an untagged earlier year takes its cash interest paid, and is left out where none is
    filed: 0 there would leave the interest in the earlier years and out of the base year, a false spike (outside audit 2026-12-22). `concept`, `cash_apart`:
    interest_basis; every year is read on the base year's line, and without the imputed interest on cash where code holds it apart. The years are the last POOL_YEARS with operating and
    pretax income, whether or not revenue is filed for them. The minority share and preferred dividends are outside it (both are held by code apart)."""
    ie_all, hist, out = _by_end(f, "interest_expense"), {e0: k_other0}, []
    stand_in = e0 not in ie_all and k0_int != 0
    for e in sorted(x for x in pt if x in oi and x < e0)[-(POOL_YEARS - 1):]:
        ie_e = ie_all.get(e) if ie_all or stand_in else 0.0            # no interest filed in any year, the base year's included: 0 in every year
        if concept:
            ie_e = _by_end(f, concept).get(e)
            ie_e = _net_charge(ie_e, oi[e] - pt[e]) if ie_e is not None and concept == "interest_net" else ie_e
        elif ie_e is None:
            sub = interest_substitute(f, e)
            ie_e = sub[0] if sub is not None and (stand_in or oi[e] == pt[e] + sub[0]) else None
        if ie_e is None or (bills.get(e) is None and not cash_apart):
            out.append(e)
            continue
        hist[e] = oi[e] - pt[e] - ie_e + (0.0 if cash_apart else (cash.get(e, 0.0) + sti.get(e, 0.0)) * bills[e])
    if out:
        stamps.append(f"nonop_history_years_left_out:{len(out)}")
    lines = {c: {e: v for e, v in _by_end(f, c).items() if e in hist} for c in NONOP_LINES}
    return {"history": dict(sorted(hist.items())), "k_other0": k_other0, "lines": {c: v for c, v in lines.items() if v}, "years_left_out": out}


OP_CHECK_REV, OP_CHECK_OI = 0.01, 0.05      # an excess counts where it is above 1% of revenue and 5% of |operating income| (scan 2026-12-20)


def op_check(f, e0):
    """Operating-income check (operator 2026-12-20; record docs/RR_oi_check_2026-12-20.md, stocks-workspace): {end: {oi, gp, sga, revenue, excess,
    material}} for the last POOL_YEARS years to e0 whose gross profit and SG&A are filed, excess = OI - (GP - SG&A), material where it is above
    OP_CHECK_REV of revenue and OP_CHECK_OI of |OI|. Gross profit: GrossProfit, else revenue less cost of revenue; SG&A: the one line, else G&A plus
    selling expense. R&D is not taken out (it sits inside SG&A or cost of sales at some filers). Only a filed operating income is tested (one
    derived from pretax income is not a filed line). Empty where the base year cannot be tested."""
    oi = _by_end(f, "operating_income")
    gp, cor, rev = _by_end(f, "op_gross_profit"), _by_end(f, "op_cost_of_revenue"), _by_end(f, "revenue")
    sga, ga, sell = _by_end(f, "op_sga"), _by_end(f, "op_ga"), _by_end(f, "op_selling")
    out = {}
    for e in sorted(x for x in oi if x <= e0)[-POOL_YEARS:]:
        g = gp.get(e, rev[e] - cor[e] if e in rev and e in cor else None)
        s = sga.get(e, ga.get(e, 0.0) + sell.get(e, 0.0) if e in ga or e in sell else None)
        if g is None or s is None:
            continue
        x, R = oi[e] - (g - s), rev.get(e)
        out[e] = {"oi": oi[e], "gp": g, "sga": s, "revenue": R, "excess": x,
                  "material": R is not None and x > OP_CHECK_REV * abs(R) and x > OP_CHECK_OI * abs(oi[e])}
    return out if e0 in out else {}


def _single_source_note(f):
    """WO_UV5: what a pooled series read from the filing's inline XBRL is made of, for a refusal's wording: the filing's years only, the feed's years
    under another tag left out. Empty where nothing was read for capital spending or D&A."""
    one = ((f.get("_ix") or {}).get("single_source")) or {}
    return "".join(f"; {c} is taken from the filing's own columns only ({len(n['read'])} fiscal years: {', '.join(n['read'])}), "
                   f"the feed's figures for {', '.join(n['dropped']) or 'no other year'} are another tag and are not pooled with them" for c, n in sorted(one.items()))


def _ix_marks(f, ends):
    """WO_UV3: the ix_read stamps (document, tag or member) of every figure the base uses, one per figure, sorted: the facts' values of the fiscal
    years `ends`. WO_UV5: a pooled series (capex, D&A) that holds years read from the filing holds nothing else but years the feed filed under the very
    tag of the filing's one undimensioned line (the same concept); any other mix is refused (ix_series_mixed), an assertion, as the facts build none."""
    marks = {x for c, d in f.items() if not c.startswith("_") for v in d["values"] if v["end"] in ends for x in (v.get("stamp") or "").split(";")
             if x.startswith(IX_STAMP + ":")}
    for c in ("capex", "da"):
        vals = [v for v in (f.get(c) or {}).get("values", []) if v["end"] in ends]
        stamp = lambda v: next((x for x in (v.get("stamp") or "").split(";") if x.startswith(IX_STAMP + ":")), None)    # noqa: E731
        read = [stamp(v) for v in vals if stamp(v)]
        if read and len(read) < len(vals):
            lines = {x.split(":", 3)[3] for x in read}
            names = next(iter(lines)).split("+") if len(lines) == 1 else []
            others = [v for v in vals if not stamp(v)]
            if len(names) != 1 or "[" in names[0] or any(names[0].split(":")[-1] != v["tag"] for v in others):
                raise DeskRefusal("ix_series_mixed", f"{c}: years read from the filing's inline XBRL are pooled with years of another source or tag "
                                                     f"({[(v['end'], v['tag']) for v in others]})")
    return sorted(marks)


def _ytd(f, e0):
    """F11: the facts' year-to-date pair of year 1 when it is measured against this base year (else not available, with why)."""
    y = f.get("_ytd")
    if y is None:
        return {"rev_growth": None, "op_margin": None, "absent": "no year-to-date record in the facts", "op_margin_absent": None}
    if y.get("fy0") != e0:
        return dict(y, rev_growth=None, op_margin=None, absent=f"year-to-date record measured against {y.get('fy0')}, the base year is {e0}")
    return y


def bridge_x_margin(b, op_margins, revenues, amort=None):
    """Analyst operating margins (GAAP basis) to X margins: X_t = (op_t R_t + A_t - K_0 R_t / R_0)(1 - tau). The non-operating items
    (interest above all) scale with revenue, as debt does at a book ratio (B12, b12_leverage.json); `amort` the A_t of the same years
    (None: 0, as for the long run)."""
    if b.get("k0") is None:
        raise DeskRefusal("bridge_unavailable", "no bridge constant: operating income or pretax income for the base year is not filed")
    amort = amort or [0.0] * len(op_margins)
    k_int = b.get("k0_interest", 0.0) + b.get("k0_floor_plan", 0.0) + b.get("k0_nci", 0.0)              # G4 (decided bases only carry k0_nci): the minority share grows with the business
    k_other = b["k0"] - k_int
    return [(m * r + a - k_int * r / b["R0"] - k_other) * (1 - b["tau"]) / r for m, r, a in zip(op_margins, revenues, amort)]


def _year_chain(ends):
    """The fiscal-year ends chained back from the latest, each 350-380 days before the next (a stray quarter or a changed year-end
    is skipped; the chain stops at a gap)."""
    from datetime import date
    if not ends:
        return []
    out = [ends[-1]]
    for e in reversed(ends[:-1]):
        gap = (date.fromisoformat(out[0]) - date.fromisoformat(e)).days
        if 350 <= gap <= 380:
            out.insert(0, e)
        elif gap > 380:
            break
    return out


def base_financial(f, decided=False):
    """The measured base for value_financial (O3). The driver is opening common book equity: "revenue" R_t = common book equity at the
    start of year t and the "margin" m_t = ROE on it, so E_t = R_t m_t and Flow_t = E_t - (R_{t+1} - R_t), the retained-equity identity.
    Common means after preferred stock: its carrying value comes out of book, and its dividends out of net income (CROSS_CHECK_Q3 6).
    The operating base's data rules apply (CROSS_CHECK_Q3 5): staleness on the route's own series, the newest annual report, an
    unreconciled ProfitLoss refused, net income per diluted share reconciled with filed diluted EPS, and the per-share stamps."""
    eq_all, ni_all = _by_end(f, "equity"), _by_end(f, "net_income")
    carry, liq = _by_end(f, "preferred_equity"), _by_end(f, "preferred_liquidation")
    nic, pdiv = _by_end(f, "ni_common"), _by_end(f, "preferred_dividends")
    # Q3b N5: a preferred carried in APIC (filed PreferredStockValue 0) is taken at its liquidation preference, stamped. Par-valued
    # carrying, late tagging and redemption inside the record are not handled (Q3c-7, carried: no census name today)
    pref = {e: (carry[e] if carry.get(e, 0.0) > 0 else liq[e]) for e in set(carry) | set(liq)
            if carry.get(e, 0.0) > 0 or e in liq}
    at_liq = any(not carry.get(e, 0.0) > 0 and liq.get(e, 0.0) > 0 for e in pref)
    zero = {e for e in carry if carry[e] == 0.0 and e not in pref}          # WO_UV2: a balance filed as 0.0 is a value (carried at 0, no liquidation preference filed)
    ends = _year_chain(sorted(eq_all))[-(POOL_YEARS + 1):]               # Q3b N8: year-ends 350-380 days apart
    if len(ends) < MIN_POOL_YEARS:
        raise DeskRefusal("history_short", f"{len(ends)} fiscal-year equity balances; at least {MIN_POOL_YEARS}")
    e0 = ends[-1]
    ni_last = max(ni_all, default=None)                       # a bank files no revenue concept, so facts._stale cannot see it
    if ni_last != e0:
        raise DeskRefusal("facts_stale", f"equity ends {e0}, net income ends {ni_last}")
    if f.get("_latest_annual_period") and f["_latest_annual_period"] > e0:
        raise DeskRefusal("base_year_not_latest_annual", f"the newest eligible annual report is for {f['_latest_annual_period']}, the facts end {e0}")
    for v in (f.get("net_income") or {}).get("values", []):
        if v["end"] in ends[1:] and v.get("stamp") == "profitloss_basis_unverified":           # Q3b N4: ends[0] is the opening balance
            raise DeskRefusal("profitloss_basis_unverified", f"ProfitLoss for {v['end']} reconciles with diluted EPS on neither basis")
    substitutes = []
    stamps = ["financial_driver_book_equity", "shares_weighted_average_diluted", "financial_classification_unverified"] + _ix_marks(f, ends)
    if any((v.get("form") or "").startswith(("20-F", "40-F")) for v in f["equity"]["values"]):
        stamps.append("per_share_basis_unverified")                         # ruling 18: no ADS ratio is applied
    else:
        stamps.append("split_after_fy0_unchecked")
    # preferred stock (CROSS_CHECK_Q3 6): filed in any year used, it must be filed in every one, with its dividends or income to common
    has_pref = any(pref.get(e, 0.0) > 0 for e in ends)
    first = None
    if has_pref:
        # years before the first filed preferred hold none (an issue in the record); a year missing after it is refused (Q3b b4: BFH)
        first = min(e for e in ends if e in pref)
        if decided and any(pdiv.get(e, 0.0) > 0 for e in ends if e < first) and len(ends) - ends.index(first) >= MIN_POOL_YEARS:
            ends = ends[ends.index(first):]             # 2026-12-29: dividends were paid on it before its first filed balance, so it was there, its amount unknown: the record starts with the balance
            stamps.append(f"history_from_first_filed_preferred:{first}")
        missing = []
        for e in (x for x in ends if x >= first and x not in pref and x not in zero):
            # WO_UV2: a year with no balance filed, right after a year whose balance was filed as 0.0, is 0 when that year's preferred dividends
            # are filed as 0 or its income to common equals net income (to the dollar)
            last = max((x for x in ends if x < e and (x in pref or x in zero)), default=None)
            if last in zero and ((e in pdiv and pdiv[e] == 0.0) or (e in nic and e in ni_all and abs(nic[e] - ni_all[e]) < 0.5)):
                zero.add(e)
                stamps.append(f"preferred_balance_not_filed_taken_as_0:{e}")
            else:
                missing.append(e)
        if missing:
            raise DeskRefusal("preferred_series_incomplete", f"preferred stock filed from {first}, not for {missing}")
        if first > ends[0]:
            stamps.append(f"preferred_first_filed:{first}")
        pref = {e: pref.get(e, 0.0) for e in ends}
        stamps.append("preferred_subtracted_at_liquidation_preference" if at_liq else "preferred_subtracted_at_carrying_value")
    eq = {e: eq_all[e] - (pref[e] if has_pref else 0.0) for e in ends}
    ni = {}
    for e in ends[1:]:
        if e not in ni_all:
            continue
        if not has_pref or (e < first and e not in nic and e not in pdiv):     # before the issue: no preferred, no dividends
            ni[e] = ni_all[e]
        elif e in nic:
            ni[e] = nic[e]
        elif e in pdiv:
            ni[e] = ni_all[e] - pdiv[e]
        elif _eps_reconciles(f, e, ni_all[e]):                                # WO_UV2: no dividends filed: none, where EPS x shares reconciles without them
            ni[e] = ni_all[e]
            stamps.append(f"preferred_dividends_taken_as_0_eps_times_shares_reconciles:{e}")
        else:
            raise DeskRefusal("preferred_dividends_unavailable", f"preferred stock is filed but neither income to common nor preferred dividends for {e}")
    if e0 not in ni:
        raise DeskRefusal("input_missing", f"net_income for the latest fiscal year {e0}")
    opening = eq[ends[-2]]
    if not (ni[e0] > 0 and opening > 0):
        raise DeskRefusal("e0_not_positive", f"E_0 = {ni[e0]:.6g}, opening common equity {opening:.6g}")
    shares, shares_sub = _verified_shares(f, e0, ni[e0], substitutes, stamps, "income to common", loose=decided)
    if shares_sub:
        stamps[stamps.index("shares_weighted_average_diluted")] = "shares_period_end_not_weighted_average"
    elif decided:
        shares = own_holders_shares(f, e0, ni[e0], shares, stamps)
    aoci = _by_end(f, "aoci").get(e0)
    if aoci is not None and eq_all[e0]:
        stamps.append(f"aoci_in_book_not_separated:{aoci / eq_all[e0]:+.3f}")   # CROSS_CHECK_Q3 11: its share of book
    roe_hist = {ends[i]: ni[ends[i]] / eq[ends[i - 1]] for i in range(1, len(ends)) if ends[i] in ni and eq[ends[i - 1]] > 0}
    growth = {ends[i]: eq[ends[i]] / eq[ends[i - 1]] - 1 for i in range(1, len(ends)) if eq[ends[i - 1]] > 0}
    # V3g bounds (CROSS_CHECK_Q3 2, 4): the highest growth net of issuance (growth above that year's ROE is new capital), the lowest as filed
    retained = [min(g, roe_hist[e]) for e, g in growth.items() if e in roe_hist]
    # R_0 = common book equity at the start of the base year, R_1 = at its end (the start of year 1): E_1 = R_1 ROE_1
    return {"version": INPUTS_VERSION, "route": "financial", "fy0": e0, "R0": opening, "R1": eq[e0], "e0": ni[e0],
            "roe0": ni[e0] / opening, "book_hist": [eq[e] for e in ends], "shares": shares, "excess_cash": 0.0,
            "record": {"roe": roe_hist, "book_growth": growth, "common_equity": eq, "income_to_common": ni,
                       "preferred": {e: (pref[e] if has_pref else 0.0) for e in ends}, "book_growth_max": max(retained) if retained else None,
                       "book_growth_min": min(growth.values()) if growth else None},
            "stamps": stamps + substitutes, **({"substitutes": substitutes} if substitutes else {})}
