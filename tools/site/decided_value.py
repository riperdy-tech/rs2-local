"""decided_value.py - WO_NC7: the cloud read decides the valuation inputs; code pins the facts, checks the reply and values it (operator 2026-11-18).

Asked once per run, two runs per name (the seeds 1000 and 3000 of the menu method, kept as the run labels), only by the cloud arms
(gemini_ondemand.analyze with VALUE_METHOD "decided"), for the operating and commodity routes. Nothing under qwen_c/ changes: Qwen's prompts
and the menu method are not touched.

    code pins the facts   vrun.prepare: tax, leverage, working capital, depreciation rule, shares, cash, cost of equity (unchanged), and
                          for the prompt only the revenue, growth and operating margin of every filed year
    the read decides      one JSON object: the situation, 7 inputs, a low and a high for 3 of them (the values with about a 1 in 4 chance
                          of being undershot and overshot), a reason with exact quotes for every input, the largest risks, a confidence
    code checks           shape and counts, margins inside (-1, 1), long-run growth below the cost of equity, the long-run return above 0 and
                          above long-run growth, low <= input <= high, a verified quote for every input. A failure gets ONE repair turn
                          naming what was wrong; a second failure is `decision_invalid`, no value. Code never changes a number the read gave.
    code values           tracked.value on the pinned base with the read's numbers: base; bear and bull (v4.0) = the values with a quarter of the
                          similar companies' cases below and above, the read's ranges scaling how far the cases move it (ranges.py), and the
                          share of the cases worth more than the price; the weights 25/50/25 are checks.PROB
    flags, not clamps     a margin or growth outside the company's own filed record, a long-run return above the base year's, a base year
                          judged not representative, a low confidence, quotes verified n of m
    reference number      the value at the code's old defaults (the record-neutral menu value), code only, kept beside the new one

WO_NC9a (phase 2, decided.v2): the same call also states, each null where the filings do not say, the cash that is not free (restricted, held for
customers, a minimum the company states) and the non-operating one-offs of the base year, each with exact quotes whose digits code checks (the rule
of interest_from_filing.py); and two situation flags (tax rate and debt level representative). The valuation then uses a COPY of the base:
excess_cash less that cash, the interest earned on it put back into the earnings base, and the one-offs taken out of the held constant k0; bear
and bull use the same copy; the result keeps the pinned base and `decided.adjustments`. Nothing under qwen_c/ changes.

WO_NC10a (decided.v3): the balance sheet moves to the newest interim by CAPITAL EVENTS only (the flows stay on the base year): acquisitions paid, buybacks, share
issues, special distributions (a disposal with the other sign) since the base year end, and the share count at the interim. Code reads them first from the latest
10-Q's year-to-date XBRL (facts.capital_events); the reply's optional `since_base_year` gives the same from the newest interim in the packet (quotes and digits
checked as above), is the source where code found none, and where the packet holds an interim and the read gives null it is a repair turn. Code wins where both
give a figure (a disagreement over 2% is a flag). adjust_base applies them on the same copy after the cash-not-free step; `decided.adjustments.capital_events`
records source, figures, before and after. No interim and no filed 10-Q: nothing changes from v2.
"""
import itertools
import json
import math
import statistics
import re
import sys
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import rs2_data  # noqa: E402
from qwen_c import contract, runner, sec_store, tasks  # noqa: E402
from qwen_c.value import bought, checks, coe, desk, distributions, facts, inputs, ix_figures, menu, ranges, run as vrun, stress, task as vtask, tracked  # noqa: E402
import interest_from_filing as IFF  # noqa: E402                    # WO_NC9a: the digit-in-quote rule and the scales

DECIDED_VERSION = "decided.v5.13 2027-01-02 what was charged before the base year's end and is still owed comes off the value; debt that came with a purchase counts where a tag or a dividend hid it; operating income filed before overhead is mended; before that (v5.12): a write-off that costs no cash stays out of year 1, a cash charge stays in"     # v5.11 (2027-01-02): the newest share count by class of stock, and what outside owners can sell back. v5.10 (2027-01-02): the stress value (qwen_c/value/stress.py) beside each run; the minority holders' profit from its parts (facts v36). v5.9.1: a price beside a value per filed share is the price of a filed share (filed_price). v5.9 (2026-12-31): the base year's items below operating income are held for ever only where the current year still shows them (side_this_year, nonop_profile: stopped, asked). v5.8 (2026-12-30): before the read, what a non-operating item moves is measured against the price, not against a value a boom year made (nonop_profile). v5.7 (2026-12-30): the cash and investments that back the claims and the capital of a company's insurers are not free cash and grow with it (insurers_cash, facts v33). v5.6 (2026-12-30): the deficit of pension and retiree plans is taken off after tax (facts v32); the forecast starts from the debt at the end of the base year, not from the average one its interest was paid on (inputs v41). v5.5 (2026-12-30): the plant and intangibles of a business sold after the newest interim report leave with its share of the revenue (bought.sold_after), and the read counts debt the buyer took over. v5.4 (2026-12-30): what the filed amortization schedule leaves of the filed balance is written off after it (inputs v40). v5.3 (2026-12-30): a purchase or sale since the base year given as the exact sum of printed amounts counts (it was dropped); the write-offs of a business bought or sold since, from the interim report (qwen_c.value.bought); the debt that came with it (debt_taken_over); no working capital on the revenue it brought (growth_from_deals); amortization outside the depreciation line is added back everywhere, and saves tax only as far as the filed deferred taxes say (inputs v39). v5.2 (2026-12-29): the reader takes the book value of used equipment sold every year off the capital spending and counts completed sales of large assets since the base year (nothing did); inputs v38, ix_figures v6. v5.1 (2026-12-29): amortization out of depreciation once and whole, depreciation no further than the filed assets (inputs v37, tracked v5); a net interest line made gross; similar cases near in size (ranges v3). v5.0 (2026-12-29): the record says what became of margins 10 points or more from a company's own past (margin_stand); one question back where a forecast's new plant earns less than it costs (new_spending); a small cash note that fails its check twice is left out (cash_left_out); inputs v36. v4.9 (operator 2026-12-28, agreed with the outside reviewer): old debt is refinanced at what such companies later paid (tracked v3), not at the coverage table alone; a tax rate the read calls over goes to the statutory one where this year shows none; disputed taxes are taken off; partners' units leave the financial route's share count; no value under 0. v4.8 (operator 2026-12-27): a third of a beta's distance from 1 is charged and the rate band follows (coe v8); a business sold since the base year holds the verdict as a separation does (gemini_ondemand). v4.7 (outside review 2026-12-26): the interest the income statement charges stands where only interest paid was read, and what a net interest line leaves out is the interest on cash (inputs v34); a convertible note counts once, as debt under its conversion price and as shares above it (as_converted); software and contract costs are written off over five years, and plant filed together with finance leases is read (tracked v2); a purchase or sale a later filing says was completed after the newest interim report counts (task text). v4.6 (outside review 2026-12-25): the debt is never less than the lines the balance sheet prints, own tags included (inputs v33); the similar cases of a company whose margins swung more than twice as far as theirs are moved apart (ranges v2). v4.5 (outside review 2026-12-25, every debt line held against the balance sheet): the part due within a year where the filed total is only the long-term line, and no lease twice (inputs v32). v4.4 (A5, outside review 2026-12-25): the interest on a dealer's floor-plan notes is a cost that grows with sales, no longer the debt's (its notes were never in the debt): the refinancing leaves it alone and it does not raise the debt's rate; a stored reply may quote a filing that has left the packet since. v4.3 (C3, outside review 2026-12-25): the record prints the return the company earned on the tangible capital it added, the BASE RATES what companies earned on theirs, and the task asks for the reason to differ; a stored forecast is kept. v4.2 (A5, outside review 2026-12-25): finance leases and long-term loans filed under their own names are debt (inputs v30); no new forecast. v4.1.1 (outside review 2026-12-25): the record asks for unbiased expected cash flows with their real troubles in them, no safety margin on top; country.py v1.1. v4.1 (operator and outside review 2026-12-25): the required return holds the points for the countries the sales come from (coe v7, country.py, countries.py), and the record says so. v4.0 (operator and outside review 2026-12-24, record stocks-workspace docs/VALUATION_CHECKLIST.md): the market premium of two methods over 12 months (coe v6); debt that adds up, its refinancing, other items flat in dollars, a tax rate that goes where such rates go (tracked.py); low and high from what happened to similar companies (ranges.py); the prompt's base rates of organic growth and of commodity margins, failed companies included. v3.10 (operator 2026-12-23): a year's cash counts from the middle of the year (desk.roll_years); an insurer's beta is at least 0.72 (coe v5); a run names the model that judged it. v3.9 (own audit 2026-12-23, record docs/RR_valuation_audit_2026-12-23.md): dividends paid since the base year leave the value (capital_position); cash first pays the debt, and net cash left is at face beside an operating equity discounted at the stock's beta unlevered for it (net_cash); the proceeds of a large sale are held to the interim's filed balance (tax and other payments left it); where the read says the filed tax rate will not last, the current year's filed rate, between the filed and the statutory one (tax_adjusted). Inputs v29, facts v22.   # v3.8.7 (operator 2026-12-22): cash interest paid is interest also where cash covers the debt (inputs v28); v3.8.6 reports it does not touch are kept (KEPT_BY_COVERED_DEBT).   # v3.8.6 (outside audit 2026-12-22): a substituted interest is no longer inside the non-operating items (it was zeroed with them), depreciation is never negative (inputs v27); the newest interim's basic share count carries the dilution (interim_dilution); a broker-dealer or exchange funded by its customers' balances takes the financial route (value_family v3). Earlier v3.8 reports none of these touches are kept (KEPT_BY_AUDIT).   # v3.8.5 (outside review and operator 2026-12-20): a base year whose negative minority share dominates while pretax income is at or below 0 in most filed years is not valued (nci_negative_loss_dominant: a GAAP residual-earnings value is not reliable there); an Up-C whose all-class count is far above the share count used is flagged upc_share_classes_unresolved (inputs v26). Reports valued on v3.8.4 (and those kept from earlier versions) that neither touches are kept (UNCHANGED_BY_NCI_LOSS).   # v3.8.4 (QC 2026-12-20): a non-operating history too short to test (under OP_PERSISTENT years) counts as a leak where the operating-income check persists and the base year's non-operating cost offsets at least OP_OFFSET of the excess; reports valued on v3.8.3 that this does not touch are kept (UNCHANGED_BY_SHORT_LEAK).   # v3.8.3 (operator 2026-12-20): the operating-income check (filed operating income against gross profit less SG&A): stamped and stated in the record only where it trips; where the excess persists and the items below are a net cost, mode zero is refused and code's figure never 0 (inputs v25, facts v20). Reports valued on v3.8.2 that the check does not trip are kept (UNCHANGED_BY_OP_CHECK).   # v3.8.2 (operator 2026-12-20): where the two runs' non-operating amounts alone move the value 5% or more apart, both are valued at code's own amount (nonop_tiebreak), the reads' kept and stamped.   # v3.8.1 (GLM trial 2026-12-20): where a history of 3+ years trips no check the base year is held whatever the read answers (a shorter history keeps the read's checked answer); an answer still refused at the last attempt falls back to code's figure (0 on a swinging series, else the earlier years' median), flagged; wider ended and transient terms.   # v3.8 (G2 and the outside review 2026-12-19): the non-operating items other than interest are the read's non_operating_recurring (zero, itemized or a filed anchor), checked against their filed history; null keeps the base year where no check trips; the record shows the history and its tagged lines; a negative minority share is 0; the preferred charge follows the year-end balance; dilution is added to the year-end count (inputs v24, facts v19).   # v3.7 (base audit 2026-12-19): cash_not_free is cash INSIDE the counted line (the record names the line and the restricted cash filed outside it) and a named amount equal to that outside cash is refused; preferred dividends held as a fixed charge; the minority share grows with revenue; the year-end share count (inputs v23). v3.6: capex_to_revenue counts the right-of-use additions of future leases where the depreciation includes right-of-use assets. v3.5: the plant rule takes the life from net plant and keeps amortization with no schedule (inputs v22); capex_to_revenue counts every capitalized outlay; flags depreciation_above_capex and capex_below_record. v3.4: the own beta is a daily winsorized beta with a one-year decay (beta v3, coe v4); the rate band is the beta's measured error times the premium. v3.3: the own-beta weight is Vasicek (beta v2, coe v3). v3.2: depreciation follows the read's capex (inputs.plant_rule), the cost of equity from the company's own beta (coe v2, beta.py), the value at +-1 point of the rate, the EBITDA-margin flag
# v3.1 2026-11-20 WO_NC10a: a checked read figure above the XBRL one is used (the XBRL concept is narrower);
# where the XBRL is there, a read figure that fails its check is dropped and stamped, not a repair turn or a no call; a cover page with one
# count per class of stock keeps the base share count (the read's figure is not used); so does a count only the read gives that moves more
# than the buybacks and issues explain.
# v3: the capital events since the base year (v2: cash not free, base-year one-offs, tax and debt flags; the method label stays decided.v1)
METHOD = "decided.v1"
FAMILIES = vrun.ROUTED                    # the financial route keeps the menu until it is tested the same way
VARIANTS = {}                             # WO_NC9c: family -> the module that registered itself here (decided_real_estate): record text, task text, extra checks
ALL_YEARS = 100                           # facts.build's `years`: every filed fiscal year the company facts hold, for the prompt's record only

INPUT_KEYS = ("rev_growth", "op_margin", "long_run_op_margin", "terminal_growth", "fade_years", "return_on_new_investment_long_run", "capex_to_revenue")
SCALAR_KEYS = INPUT_KEYS[2:]
RANGE_KEYS = ("long_run_op_margin", "rev_growth_y3", "terminal_growth")
TRIPLE = ("yes", "no", "unclear")
CONFIDENCE = ("low", "medium", "high")
SIGNS = ("charge", "gain")                # WO_NC9a: a one-off of the base year (until v3.7)
# G2 (v3.8, 2026-12-20; record stocks-workspace docs/RR_non_operating_items_2026-12-19.md): the non-operating items other than interest
NONOP_MODES = ("zero", "itemized", "historical_anchor")
NONOP_ANCHORS = ("base_year", "median_5y")
NONOP_CATEGORIES = ("equity_method", "pension_non_service", "recurring_fee_or_royalty", "other_recurring")
NONOP_SIGNS = ("cost", "income")
NONOP_MATERIAL = 0.05        # a change of value this large (of the larger of |value| and the price) is material: SAB 99's 5% rule of thumb
NONOP_SPIKE_MAD = 2.5        # a base year further from the earlier years' median than 2.5 x their median absolute deviation ...
NONOP_SPIKE_FLOOR = 0.5      # ... and than half that median is a spike. Measured over 357 runs (181 names): 2 x and 2.5 x differ on one name, whose
                             # base year continues a small rise (not a spike); 3 x changes nothing further
NONOP_TREND_STEP = 2.0       # a series moving the same way every year is a trend, not a spike, while its last step is at most 2 x the largest earlier one
NONOP_FLIPS, NONOP_FLIP_YEARS = 2, 4      # two or more changes of sign over at least four years: a series swinging around zero (with 3 years one one-off looks the same)
NONOP_ASK = 0.10             # 2026-12-31: with no figures of the current year on file, the read is asked where the held amount is worth this share of the price
NONOP_Q1_DAYS = 120          # a year to date this short is one quarter: at a yearly rate it proves little by itself
NONOP_NEAR_K0 = 0.05         # an itemized amount within 5% of a swinging base year reproduces it
NONOP_TAG_TOL = 0.01         # an itemized amount within 1% of a tagged line of the base year is that line
NONOP_INTEREST_TOL = 0.05    # an itemized amount within 5% of the interest or the minority share code already holds is that claim again
NONOP_TRANSIENT_TERMS = ("impairment", "write-down", "write down", "writedown", "extinguishment", "gain on sale", "loss on sale", "gain on the sale",
                         "loss on the sale", "disposal", "mark-to-market", "mark to market", "remeasurement", "foreign currency", "foreign exchange",
                         "gain (loss)", "gains (losses)", "(gain) loss", "(gains) losses", "gain/loss", "unrealized")   # trial 2026-12-20: a line named for a gain OR a loss swings
NONOP_ENDED_TERMS = ("terminat", "ended", "sold", "sell", "sale of", "held for sale", "divest", "discontinu", "exit", "expired", "expiration",
                     "wound down", "wind down", "winding down", "dispos", "repaid", "settled")     # stems (trial 2026-12-20: "agreement to sell" was missed)
EVENT_KEYS = ("acquisitions_paid", "buybacks_paid", "shares_issued_proceeds", "special_distributions", "disposals_received")     # WO_NC10a: capital events since the base year
SUM_KEYS = tuple(k for k in EVENT_KEYS if k != "buybacks_paid")          # may be the sum of printed amounts; the cash paid for shares is one line of the statement
SINCE_KEYS = EVENT_KEYS + ("shares_outstanding",)
DEAL_GROWTH_MAX = 5.0       # since_base_year.growth_from_deals: a larger share of revenue is a percentage, not a fraction
EVENT_DIFF_TOL = 0.02                     # the read and the filed XBRL figure may differ by this much (of the XBRL figure) before the disagreement is flagged
RESTRICTED_MATCH_TOL = 0.01               # G1: a cash_not_free within this of a restricted-cash figure filed outside the counted line is refused
SHARES_REPLACE_TOL = 0.01                 # the interim share count replaces the base count only where it differs by more than this
EVENTS_MATERIAL = 0.05                    # events summing to this share of the market cap are flagged
INTERIM_FORMS = ("10-Q", "10-Q/A")        # evidence of kind six_k_interim is an interim report too
SITUATION_FLAGS = ("tax_rate_representative", "debt_level_representative")      # WO_NC9a: flags only, no number moves
# WO_UV2: stamps of the base that the run's flags also carry, so a reader of the site sees them: no EPS to prove the share count, and each reading made where a figure was not filed
SURFACED_STAMPS = (inputs.E0_DEFERRED, "shares_unreconciled_no_eps", "working_capital_unclassified_balance_sheet", "pretax_derived_from_net_income_nci_tax", "nci_income_includes_redeemable_nci",
                   "debt_from_senior_notes_tags_parts_reconciled", "oi_interest_from_cash_interest_paid", "shares_from_partnership_units_reconciled_with_per_unit_eps")
SURFACED_PREFIXES = (inputs.SCALE_GAP_PREFIX, "oi_record_years_from_cash_interest_paid:", "preferred_dividends_taken_as_0_eps_times_shares_reconciles:", "preferred_balance_not_filed_taken_as_0:",
                     "ix_read:", "interest_ifrs_expense_for_finance_costs:", "shares_from_ix_class_members:", "shares_reconciled_with_class_eps", "shares_without_partners_units:")     # WO_UV3: figures read from the filing's inline XBRL
FADE_YEARS = (1, 25)                      # the range the prompt states for fade_years (the reference test's own)

SYSTEM = ("You are an equity analyst setting the inputs of a discounted cash flow valuation for one company, from its filings. Decide each "
          "input for THIS company. Do not default to a generic number: say what this company's situation is and what follows from it. "
          "Use only the evidence in this conversation; quote it exactly. Where the evidence does not support a view, say so and give your "
          "best estimate with a wide range.")

BASE_RATES = ("BASE RATES (measured on filed history of many companies; information, not instructions)\n"
              "Ordinary companies: about half of the gap between the latest margin and the 5-year median is still there 2 to 10 years later. "
              "Cyclical/commodity companies (oil, gas, mining, metals, chemicals, fertilizer, shipping), the ones that later failed or were bought counted up to "
              "their last report: 6 to 10 years after a year with a margin of 9% (the middle company) the margin was 6%; for one company in four it was under -2%, for one in "
              "four above 18%. A margin 3 points or more ABOVE the company's own 5-year median (middle: 20% against 9%) was 7% later: nothing of the gap was left after years "
              "of high prices, a fifth of it after years of low ones. A margin as far BELOW it (middle: -2% against 14%) was 6% later: about 60% of the way back.\n"
              "Revenue growth a year over the next five years, companies that neither bought nor sold businesses: ordinary companies 3.5% in the middle, one in four "
              "under -0.6%, one in four above 8.1%. By their latest year's growth: shrinking 1.9%, 0 to 5% 2.5%, 5 to 10% 4.1%, 10 to 20% 5.4%, above 20% 7.1%. "
              "Commodity companies 3.4%, one in four under -4%, one in four above 11%, whatever the latest year was. All ordinary companies, the businesses they "
              "bought included: 5.0%.\n"
              "After-tax return on ADDED tangible capital (operating profit added over tangible capital added), ordinary and commodity companies (no real estate or financial ones) whose tangible capital grew by "
              "a quarter or more: over 5 years 12% in the middle, one in four under -2%, one in four above 34%; over 10 years 14%, under 0%, above 35%. By the return they "
              "started from, middle over 5 and 10 years: 0 to 10% 5% and 5%, 10 to 20% 12% and 13%, 20 to 30% 10% and 12%, above 30% 17% and 19%. Commodity companies 8% and 10%. A company's own return on the capital it added in the last five years says little about the next "
              "five: after 0 to 10% the middle company earned 5% on what it added next, after 10 to 20% 11%, after 20 to 40% 16%, above 40% 20%.")

TASK = """TASK. Decide the valuation inputs for this company and return ONE JSON object and nothing else (no text before or after it).
Use fractions, not percents: 0.05 means 5%, 0.5059 means 50.59%. Operating margin is on the same GAAP basis as the operating margin in the FILED RECORD (operating income / revenue). Year 1 is the fiscal year after the base year in the FILED RECORD; years 1 to 5 are five consecutive fiscal years.
What each input means: rev_growth = revenue growth of years 1..5 (list of 5), organic growth only: your capex_to_revenue leaves out the purchase of businesses, so do not carry forward past growth that came from buying them (the revenue of an acquisition listed in since_base_year does belong in it: code takes its price off the value); op_margin = operating margin of years 1..5 (list of 5), on that GAAP basis with one exception. Code takes the operating profit of these years as cash once tax is off and yearly depreciation and amortization are added back, and it adds nothing else back. So leave out a write-off of long-lived assets that costs no cash (an impairment of goodwill, intangible assets, plants, wells or property), also one already booked in the reported months of year 1, and give the amount year 1 leaves out in year_1_write_offs_left_out. Everything else stays in as the company files it: yearly depreciation, amortization and share-based pay, write-downs of inventory and receivables, and every charge settled in cash, whether already paid or still owed, one-time cash charges too (a judgment, a settlement, severance): in the year that bears it, not in the years after. Research or a business bought and charged to profit at once: leave out the portion whose price the cash flow statement shows as paid for acquisitions (acquisitions_paid: code takes it off separately) and keep any other portion in; long_run_op_margin = the operating margin the company fades to over fade_years after year 5 and keeps for ever; terminal_growth = revenue growth for ever after that fade (growth fades linearly from year 5's to this); fade_years = the number of years (a whole number, 1 to 25) of that fade; return_on_new_investment_long_run = the after-tax return on tangible capital earned on new investment in the long run (same basis as the return on tangible capital in the FILED RECORD, which also prints the return at which growth adds no value). New investment is not the base year: judge it from the return on ADDED tangible capital, the company's own in the FILED RECORD where one is printed and the group's in the BASE RATES, and say in its reason why it should earn more or less than those; capex_to_revenue = all capital spending / revenue, held in years 1..5: purchases of property and equipment, and every other cash outlay the company capitalizes and then depreciates or amortizes inside its operating costs (capitalized software and development costs, capitalized contract, customer-acquisition or subscriber costs, purchased customer accounts), including the spending your revenue growth needs; it leaves out acquisitions of businesses (code takes those from since_base_year). Where the company sells used equipment of its own year after year (a fleet of trucks, cars, railcars, ships or rental equipment), no other input counts that cash: take off this spending the book value of what it sells (the sale price less the gain, or plus the loss) where that gain sits in operating income by itself, and the whole sale price where the filing nets the gain into depreciation. The capital expenditure of the FILED RECORD is usually the property-and-equipment line alone: where the cash flow statement shows other such outlays, add them and quote their lines. Where the depreciation includes right-of-use assets (leases capitalized under IFRS 16, or finance leases), the leases the company takes on in years 1..5 (new and renewed leases, chartered vessels or aircraft, leased stores or networks) count as capital spending too, though no cash leaves on the investing line: the code deducts only the lease liabilities already on the balance sheet, as debt; quote the right-of-use additions where filed. Depreciation in years 1..5 follows this capex.
Ranges: for long_run_op_margin, rev_growth_y3 (the growth of year 3, standing for the level of all five years) and terminal_growth, give [low, high]: the values you judge have about a 1 in 4 chance of being undershot (low) and about a 1 in 4 chance of being overshot (high). Your own input lies between them.
Three optional items for the earnings base; each is null where the filings do not say, and you do not estimate any. cash_not_free: cash INSIDE the figure the FILED RECORD counts as excess (its cash line names the filed line it is) that the company cannot spend freely: cash held for customers, a minimum operating cash the company itself states, restricted cash only where the filing says it is part of that line; never cash the company reports on a line outside it (code already leaves that out); code counts all other cash in that figure as excess and adds it to the value at face. value = the amount as printed in the filing, digits only; scale = the unit the filing states for that line. non_operating_recurring: the non-operating items other than interest (the FILED RECORD shows their history: everything between operating income and pretax income except the interest on debt and the interest on cash) that the company will keep bearing every year; code holds that amount flat in dollars for ever. Where the FILED RECORD says no check tripped on a history it could test, answer null: code holds the base year's amount whatever you answer. Where a check tripped, choose a mode (null is refused). Where the history is too short to test, null keeps the base year's amount; choose a mode only where the filings show the base year's items will not recur at that amount. "zero": the items are one-offs or swing around zero (foreign-exchange gains and losses, investments or warrants marked to market, gains and losses on disposals, impairments, debt extinguishment); code holds 0. "historical_anchor": the line is a steady recurring stream; anchor = base_year or median_5y, and code takes that figure from the FILED RECORD (you give no number). "itemized": specific recurring streams sit under one-offs; list each recurring item: label, category (equity_method, pension_non_service, recurring_fee_or_royalty or other_recurring), sign (cost or income), value = the pre-tax annual amount as printed, scale, and quotes that contain the number; code sums them. Never list the interest on debt, the minority share or preferred dividends (code holds each apart), a one-off, or an operating item (your margins hold those). base_year_explanation_quote: an exact quote {id, quote} saying what the base year's main non-operating items were; required for zero where they are material and for an amount outside the range of the filed years; a zero for items filed with the same sign every year needs a quote that the business or contract behind them ended or was sold. rationale: one or two sentences. charged_before_still_owed: cash the company still had to pay at the end of the base year for a charge it had booked by then, where the margins you forecast leave that charge out as a one-off: a lawsuit or settlement, a large restructuring programme, the clean-up of sites it no longer uses. No year of your forecast holds these payments (never put them in op_margin), so code takes them off the value. Null where nothing of size was owed, or where your margins hold a yearly charge of that kind. value = the amount still owed at the base year's end as the filings or the FILED RECORD print it (several may be summed, a quote for each); where the filing gives only the charge and nothing of it was paid by then, the charge. covered_by_others = the part insurers or a fund will pay, where the filing states it and that money is not in the cash of the FILED RECORD, else null. last_payment_year = the calendar year of the last payment, null where not stated. tax_deductible = yes where the filing shows a tax benefit for it or it is paid to private parties, no for a fine or penalty, partly for a mix, not_stated. It does not hold a charge booked in year 1 (that stays in year 1's op_margin, and so does a release of such a provision in year 1), nor pensions, taxes, leases, debt or a later price for a business bought. since_base_year: the capital events from the end of the base year to the newest interim report in the evidence (a 10-Q, or a 6-K interim report), read from that report; null only where the evidence holds no interim report dated after the base year. interim_date = that report's period end, YYYY-MM-DD. Each figure is {value, scale, quotes} (value = the amount as printed, digits only, a positive number in the currency of the FILED RECORD; null for a figure the filings do not state; where it is the sum of printed amounts, value = that sum, with a quote for each of them): acquisitions_paid = cash paid for businesses net of cash acquired, plus debt assumed; buybacks_paid = cash paid to repurchase common shares (not shares withheld for employees' taxes, nor preferred stock redeemed); shares_issued_proceeds = cash received from issuing shares; special_distributions = distributions to shareholders beyond the regular dividend; disposals_received = cash received from completed sales of businesses, plus the loans and notes the buyer took over where that cash leaves them out (no other liabilities), and from sales of large assets (ships, buildings, land) that are not among the yearly sales of used equipment taken off capex_to_revenue; the whole price is counted here, so leave the gain or loss on those same sales out of op_margin; shares_outstanding = the shares outstanding at the interim date or on its cover page. growth_from_deals = [year 1, year 2]: the part of your own rev_growth in years 1 and 2 that comes from businesses bought (above 0) or sold (below 0) since the base year's end, as fractions like rev_growth (a business bought in mid-year adds to both years); your judgement, no quotes; null where there was none (code takes no working capital for this part: the price held it). Acquired businesses belong in your forecast inputs, and code takes their price off the value from these figures, so you neither leave an acquisition out of your inputs nor lower them for its cost. Likewise a business sold since the base year leaves your forecast inputs (its earnings are gone; code adds the cash received from these figures). A purchase or sale of a business completed after that report, where a later filing in the evidence says it was completed and what was paid, belongs in acquisitions_paid or disposals_received too, quoted from that filing; one that is only announced does not, and then neither do its revenue and profit belong in your inputs. Ordinary earnings, capital spending and regular dividends of the period are not events: year 1 already holds them. Two further judgements, flags only (no number moves): tax_rate_representative = whether the tax rate in the FILED RECORD is one the company can keep paying; debt_level_representative = whether the total debt in the FILED RECORD is the level the company will keep relative to its size; each is yes, no or unclear with one sentence.
Every reason needs at least one exact quote copied character for character from the evidence item it cites (id = the id in brackets at the head of the item, e.g. F1 or P2; the FILED RECORD has id REC and any reason may cite it). Do not quote the PRIOR READ: it is not evidence. biggest_risks: the largest risks to your inputs; bear_value = the number that input would have if the risk happened.
Schema:
{"situation": {"cyclical": "yes|no|unclear", "margin_position": "<plain words: why the margin is where it is>", "base_year_representative": "yes|no|unclear", "why": "<2-4 sentences>",
  "tax_rate_representative": {"answer": "yes|no|unclear", "why": "<one sentence>"}, "debt_level_representative": {"answer": "yes|no|unclear", "why": "<one sentence>"}},
 "inputs": {"rev_growth": [y1,y2,y3,y4,y5], "op_margin": [y1,y2,y3,y4,y5], "long_run_op_margin": x, "terminal_growth": x, "fade_years": n, "return_on_new_investment_long_run": x, "capex_to_revenue": x},
 "ranges": {"long_run_op_margin": [low, high], "rev_growth_y3": [low, high], "terminal_growth": [low, high]},
 "cash_not_free": null or {"value": <as printed>, "scale": "units|thousands|millions|billions", "what": "<restricted cash, cash held for customers, ...>", "quotes": [{"id": "<evidence id>", "quote": "<exact text>"}]},
 "non_operating_recurring": null or {"mode": "zero|itemized|historical_anchor", "anchor": "base_year|median_5y" or null, "items": [{"label": "<the item>", "category": "equity_method|pension_non_service|recurring_fee_or_royalty|other_recurring", "sign": "cost|income", "value": <as printed>, "scale": "units|thousands|millions|billions", "quotes": [{"id": "<evidence id>", "quote": "<exact text>"}]}], "base_year_explanation_quote": null or {"id": "<evidence id>", "quote": "<exact text>"}, "rationale": "<1-2 sentences>"},
 "year_1_write_offs_left_out": null or {"value": <as printed, or the sum of printed amounts>, "scale": "units|thousands|millions|billions", "what": "<what was written off, and research bought that is in acquisitions_paid>", "quotes": [{"id": "<evidence id>", "quote": "<exact text>"}]},
 "charged_before_still_owed": null or {"value": <as printed, or the sum of printed amounts>, "scale": "units|thousands|millions|billions", "what": "<what is owed and to whom>", "quotes": [{"id": "<evidence id>", "quote": "<exact text>"}], "covered_by_others": null or {"value": <as printed>, "scale": "units|thousands|millions|billions", "what": "<who pays>", "quotes": [{"id": "<evidence id>", "quote": "<exact text>"}]}, "last_payment_year": null or YYYY, "tax_deductible": "yes|no|partly|not_stated"},
 "since_base_year": null or {"interim_date": "YYYY-MM-DD", "acquisitions_paid": null or {"value": <as printed>, "scale": "units|thousands|millions|billions", "quotes": [{"id": "<evidence id>", "quote": "<exact text>"}]}, "buybacks_paid": <same>, "shares_issued_proceeds": <same>, "special_distributions": <same>, "disposals_received": <same>, "shares_outstanding": <same>, "growth_from_deals": null or [2 numbers]},
 "reasons": {"<each key of inputs>": {"why": "<1-3 sentences tied to this company>", "quotes": [{"id": "<evidence id>", "quote": "<exact text>"}]}},
 "biggest_risks": [{"risk": "...", "input_hit": "<key of inputs>", "bear_value": x}],
 "confidence": "low|medium|high"}"""


# ---------------------------------------------------------------- the prompt
def _money(v):
    return f"${v / 1e6:,.1f} million"


def _by_end(f, concept):
    return {v["end"]: v["value"] for v in (f.get(concept) or {}).get("values", [])}


def _consecutive(prev_end, end):
    """Two fiscal-year ends one year apart (the bounds of inputs._year_chain)."""
    return 350 <= (date.fromisoformat(end) - date.fromisoformat(prev_end)).days <= 380


def _f4(x):
    return "n/a" if x is None else f"{x:.4f}"


COUNTRY_SHOWN = .01                     # the charge a year from which the record speaks of it


def country_line(prov):
    """What the record says of the charge for the countries (qwen_c/value/country.py), so that a forecast is not lowered for the same risk a second time; empty
    under COUNTRY_SHOWN. A forecast made before the charge existed is not asked again for it (2026-12-25): 16 of the 17 it concerns held no such margin, and
    asking again changed the model of 14 of them, so that a change of the rate moved values by the change of reader."""
    c = prov.get("country") or {}
    if (c.get("points") or 0.0) < COUNTRY_SHOWN:
        return ""
    top = ", ".join(f"{x['place']} {x['share']:.0%}" for x in sorted(c["rows"], key=lambda x: -x["points"])[:3])
    return (f" Of r, {c['points']:.4f} a year is the risk premium for the countries the sales come from (most of it: {top}). Forecast unbiased expected cash flows in US dollars: what you expect "
            f"war, inflation, a falling currency or controls there to do to sales and margins, on average over good and bad outcomes, belongs in the forecast. Do not add a safety margin for country "
            f"risk on top: that premium is already in r.")


def record_text(f, f_all, b, r, prov, no_oi="no operating income being filed"):
    """(text of the item [REC], {"margins": {end: operating margin}, "growths": {end: growth}}): every filed fiscal year's revenue, growth and
    operating margin (f_all), then the pinned base (b) as the prompt shows it. Facts computed by code from the filings."""
    rev, oi = _by_end(f_all, "revenue"), _by_end(f_all, "operating_income")
    basis = "operating income / revenue"
    if not oi:                                                  # as inputs.base: no operating income filed in any year
        pt, ie = _by_end(f_all, "pretax_income"), _by_end(f_all, "interest_expense")
        oi, basis = {e: pt[e] + ie[e] for e in pt if e in ie}, f"(pretax income + interest expense) / revenue, {no_oi}"
    ends = sorted(rev)
    margins, growths = {}, {}
    lines = ["[REC] FILED RECORD (computed by code from the filings; facts). Currency: USD as filed. Fiscal years, oldest first.",
             f"fiscal year end | revenue | revenue growth vs prior fiscal year | operating margin ({basis})"]
    for i, e in enumerate(ends):
        if i and rev[ends[i - 1]] > 0 and _consecutive(ends[i - 1], e):
            growths[e] = rev[e] / rev[ends[i - 1]] - 1
        if e in oi and rev[e] > 0:
            margins[e] = oi[e] / rev[e]
        lines.append(f"{e} | {_money(rev[e])} | {_f4(growths.get(e))} | {_f4(margins.get(e))}")
    if q := (f_all.get("_mended") or {}).get("operating_income"):
        lines.append(mended_line(q))
    lines.append(f"Base year (the last filed fiscal year): ended {b['fy0']}; base-year revenue {_money(b['R0'])}.")
    da, rev_p, cx = _by_end(f, "da"), _by_end(f, "revenue"), b["record"]["capex_ratio"]
    lines.append("Pooled years (the last 5 fiscal years with revenue): fiscal year end | capital expenditure / revenue | depreciation and amortization as filed / revenue")
    for e in sorted(cx):
        lines.append(f"{e} | {cx[e]:.4f} | {'n/a' if e not in da else f'{da[e] / rev_p[e]:.4f}'}")
    lines.append(f"Pooled over those years: capital expenditure / revenue {b['c_ratio']:.4f}; depreciation (without amortization of acquired intangibles) / revenue {b['d_ratio']:.4f}.")
    lines.append(f"Base year: return on tangible capital {b['ronic0']:.4f}; tax rate {b['tau']:.4f}; total debt {_money(b['debt0'])}; cash counted as excess {_money(b['excess_cash'])}; "
                 f"net debt (debt less that cash) {_money(b['debt0'] - b['excess_cash'])}.")
    if not b.get("real_estate"):                                                                      # real estate adds depreciation back: another basis
        lines.append(added_return_line(f_all, b))                                                     # C3
    if b.get("margin_stand"):
        lines.append(stand_line(b["margin_stand"]))
    if c := year1_charges(b):
        lines.append(year1_charges_line(b, c))
    if b.get("still_owed"):
        lines.append(owed_line(b))
    if b.get("cash_detail"):
        lines.append(cash_line_text(b["cash_detail"]))                                                # G1
    if ins := (b.get("capital") or {}).get("insurers"):
        lines.append(f"Of that cash {_money(ins['cash'])} is not free: claims of {_money(ins['claims'])} and policyholders' money of {_money(ins['policies'] + ins['reserves'])} are owed, the insurers inside the "
                     f"company hold capital of {_money(ins['capital'])}, and long-term investments of {_money(ins['invested'])} are there for it. Code already leaves that cash out of excess cash: do not name it in cash_not_free.")
    if b.get("nonop_profile"):
        lines += nonop_lines(b)                                                                     # G2
    else:
        lines.append(f"Non-operating items that the valuation holds in dollars for ever (K_0 = base-year operating income less pretax income without the interest earned on cash and the minority share; positive = a net cost): "
                     f"{_money(b['k0'])}, of which interest on debt {_money(b['k0_interest'])}"
                     + (f" and the minority holders' share {_money(b['k0_nci'])} (these two grow with revenue)" if b.get("k0_nci") else "")
                     + (f" and preferred dividends {_money(b['preferred']['charge_pretax'])} before tax (held flat)" if (b.get("preferred") or {}).get("charge_pretax") else "")
                     + ".")             # WO_NC9a: what the one-offs would be taken out of; G3/G4
    lines.append(f"Return on new investment at which growth adds no value (code, after the company's leverage): {menu.neutral_ronic(b, r):.4f}.")
    lines.append(f"Cost of equity r {r:.4f}; long-run nominal growth anchor g_anchor {_f4(prov.get('g_anchor'))}.{country_line(prov)}")
    return "\n".join(lines), {"margins": margins, "growths": growths}


def added_return_line(f, b):
    """C3 (outside review 2026-12-25): the company's own after-tax return on the tangible capital it added over 5 and 10 years, two-year average operating profit at
    both ends, on the base's tax rate. Only where the capital grew by ADDED_MIN or more: over a small change the ratio is noise, however great the company."""
    oi, eq, cash, sti, gw, ia = (_by_end(f, k) for k in ("operating_income", "equity", "cash", "st_investments", "goodwill", "intangibles"))
    ends = [e for e in sorted(oi) if e <= b["fy0"]]
    def capital(e):
        d = inputs.debt_total(f, e)[0]
        return None if e not in eq or e not in cash else eq[e] + (d or 0.0) - cash[e] - sti.get(e, 0.0) - gw.get(e, 0.0) - ia.get(e, 0.0)
    out = []
    for k in (5, 10):
        if len(ends) < k + 2 or not all(_consecutive(x, y) for x, y in zip(ends[-k - 2:], ends[-k - 1:])):
            out.append(f"{k} years: not filed")
            continue
        c0, c1 = capital(ends[-k - 1]), capital(ends[-1])
        if c0 is None or c1 is None or c0 <= 0 or c1 < (1 + ADDED_MIN) * c0:
            out.append(f"{k} years: " + ("not filed" if c0 is None or c1 is None else "tangible capital flat, shrinking or not positive; use the group's figures in the BASE RATES"))
            continue
        made = (oi[ends[-1]] + oi[ends[-2]] - oi[ends[-k - 1]] - oi[ends[-k - 2]]) / 2 * (1 - b["tau"])
        out.append(f"{k} years: {made / (c1 - c0):.4f} (after-tax operating profit {_money(made)} on {_money(c1 - c0)} of tangible capital)")
    return "This company's own after-tax return on the tangible capital it added: " + "; ".join(out) + "."


# What became of an operating margin STAND_MIN or more away from the middle of the company's own 3 to 5 years before it (company-years with sales of $300 million or more, up to 2023;
# companies that later failed or were bought kept at their last report; check66_after_a_peak_all_companies.py): cases, companies, the share of the gap still there after 1, 2 and 3
# years at the middle company, and one in four under and one in four above after 3 years. The readers kept 90% to 99% of a rise from a profit and took a fall as wholly made good
# (check67_readers_on_peaks.py). Rises from a loss to under STAND_HIGH stayed whole, as the readers have them: no line. How much of a fall comes back goes with the margin that is
# left: under -STAND_EVEN, around nothing, or a profit of STAND_EVEN or more
STAND_MIN, STAND_HIGH, STAND_EVEN = .10, .30, .05
STAND = {"rise_ordinary": (582, 344, (.87, .74, .65), .07, 1.04), "rise_commodity": (299, 150, (.68, .37, .37), -.21, .98), "rise_from_loss": (74, 53, (.90, .78, .74), .36, .97),
         "fall_loss_ordinary": (724, 514, (.47, .34, .33), .02, .94), "fall_loss_commodity": (228, 149, (.42, .31, .29), -.12, 1.00),
         "fall_even_ordinary": (352, 292, (.82, .72, .65), .12, 1.21), "fall_even_commodity": (69, 58, (.78, .41, .65), .01, 2.42),
         "fall_profit_ordinary": (358, 213, (.99, 1.00, 1.00), .41, 1.50), "fall_profit_commodity": (111, 74, (1.00, 1.00, 1.06), .47, 2.39)}
WHAT = {"rise": "rises from years with a profit", "rise_from_loss": f"companies, rises to a margin of {STAND_HIGH:.0%} or more from years of losses", "fall_loss": f"falls from years with a profit to a loss of over {STAND_EVEN:.0%} of sales",
        "fall_even": f"falls from years with a profit to a margin between -{STAND_EVEN:.0%} and {STAND_EVEN:.0%}", "fall_profit": f"falls from years with a profit to a margin still at {STAND_EVEN:.0%} or more"}


def margin_stand(f, b, family):
    """Where the base year's operating margin stands far from the company's own earlier years: {margin, middle, years, case}, else None (also for real estate, whose margins are another basis,
    for fewer than three earlier years, and for a fall from a loss, which was not measured)."""
    rev, oi = _by_end(f, "revenue"), _by_end(f, "operating_income")
    m = {e: oi[e] / rev[e] for e in sorted(set(rev) & set(oi)) if rev[e] > 0}
    past = [v for e, v in m.items() if e < b["fy0"] and int(b["fy0"][:4]) - int(e[:4]) <= 5][-5:]
    if family not in ("operating", "commodity") or b["fy0"] not in m or len(past) < 3:
        return None
    m0, mid, group = m[b["fy0"]], statistics.median(past), "commodity" if family == "commodity" else "ordinary"
    if abs(m0 - mid) < STAND_MIN or (mid <= 0 and m0 < STAND_HIGH):
        return None
    fall = "fall_loss" if m0 < -STAND_EVEN else "fall_even" if m0 < STAND_EVEN else "fall_profit"
    case = f"{fall}_{group}" if m0 < mid else "rise_from_loss" if mid <= 0 else f"rise_{group}"
    return {"margin": m0, "middle": mid, "years": len(past), "case": case}


def stand_line(st):
    """The record's line on such a margin: what to set aside first, the measured share of the gap still there, and the margins that is at this company in year 3. Neon (2026-12-29) would
    leave the company's own margins out, as targets that draw a forecast; they stay as a range, since the readers did not use the group's figures alone (BASE_RATES)."""
    n, firms, kept, low, high = STAND[st["case"]]
    gap, group = st["margin"] - st["middle"], st["case"].rsplit("_", 1)[-1]
    who = WHAT["rise_from_loss"] if st["case"] == "rise_from_loss" else f"{group} companies, {WHAT[st['case'].rsplit('_', 1)[0]]}"
    least = f"had {low:.0%} of it or less" if low >= 0 else "had all of it closed and more"
    lo, mid, hi = sorted(st["middle"] + k * gap for k in (low, kept[2], high))
    return (f"Base-year margin against the company's own past: {st['margin']:.4f}, {abs(gap) * 100:.0f} points {'above' if gap > 0 else 'below'} {st['middle']:.4f}, the middle of the {st['years']} fiscal years before it. "
            f"First set aside a charge or gain in the base year's operating income that the filings name and the earlier years did not have (one that comes back most years stays in); what follows is for the gap that is "
            f"left. What became of gaps of {STAND_MIN * 100:.0f} points or more (filed history, {n} cases of {firms} {who}; those that later failed or were bought counted up to their last report): the middle company "
            f"still had {kept[0]:.0%} of the gap one year later, {kept[1]:.0%} after two years and {kept[2]:.0%} after three; after three years one in four {least} and one in four still had {high:.0%} or more. On this "
            f"company's gap that is a margin of about {mid:.0%} in year 3, under {lo:.0%} for one in four and above {hi:.0%} for one in four. Information, not an instruction: say in the reasons for op_margin and "
            f"long_run_op_margin what closes this company's gap, or keeps it open, faster or slower than that.")


def nonop_lines(b):
    """G2: the record's lines on the non-operating items other than interest: the filed history, the tagged lines, what code holds apart, and the
    checks on the history (nonop_profile)."""
    pf, h = b["nonop_profile"], b["nonop"]
    lines_tag = [(c, inputs.NONOP_LINES[c]) for c in inputs.NONOP_LINES if c in h["lines"]]
    out = ["Non-operating items other than interest (code: operating income less pretax income less the interest on debt" + (
           "" if h.get("cash_apart") is not None else ", plus the interest code imputes on cash") + "; positive = a net cost). Code holds the base year's amount flat in dollars for ever unless non_operating_recurring says otherwise.",
           "fiscal year end | non-operating items other than interest" + "".join(f" | {n} as tagged ({sg})" for _, (n, _k, sg) in lines_tag)]
    for e, k in h["history"].items():
        out.append(f"{e} | {_money(k)}" + "".join(f" | {_money(h['lines'][c][e]) if e in h['lines'][c] else 'n/a'}" for c, _ in lines_tag))
    held = [f"interest on debt {_money(b['k0_interest'])} (grows with revenue)"]
    if h.get("cash_apart"):
        held.append(f"the interest earned on cash, taken out of earnings at the bill rate because the cash is counted apart, {_money(h['cash_apart'])} (held flat)")
    if b.get("k0_floor_plan"):
        held.append(f"interest on floor-plan notes {_money(b['k0_floor_plan'])} (grows with revenue)")
    if b.get("k0_nci"):
        held.append(f"the minority holders' share {_money(b['k0_nci'])} before tax (grows with revenue)")
    if (b.get("preferred") or {}).get("charge_pretax"):
        held.append(f"preferred dividends {_money(b['preferred']['charge_pretax'])} before tax (held flat)")
    out.append("Held by code apart, never to be included in non_operating_recurring: " + "; ".join(held) + ".")
    if h["years_left_out"]:
        out.append(f"Years left out of the history (interest or the bill rate not filed): {', '.join(h['years_left_out'])}.")
    med_p = "n/a" if pf["median_prior"] is None else _money(pf["median_prior"])
    out.append(f"Over these years: lowest {_money(pf['low'])}, highest {_money(pf['high'])}, median {_money(pf['median'])}, median of the years before the "
               f"base year {med_p}; changes of sign {pf['sign_changes']}.")
    if now := pf.get("now"):
        out.append(f"The same items in the current fiscal year ({now['days']} days to {now['end']}, the company's own interim report): {_money(now['run'])} at a yearly rate"
                   + (f"; {_money(now['ttm'])} over the last twelve months." if now["ttm"] is not None else "."))
    tripped = [t for t, on in (("the base year is far from the earlier years' median (a one-year spike)", pf["spike"]),
                               ("the series changes sign repeatedly (it swings around zero)", pf["flips"]),
                               ("the current year no longer shows most or much of the base year's amount: find what ended or was a one-off, and hold only what still comes in or is still paid", pf.get("stopped")),
                               ("no figure of the current year is on file and the amount weighs heavily on the value: look in the filings for a one-off or an ended item inside it; historical_anchor "
                                "base_year is right where there is none", pf.get("asked"))) if on]
    out.append("Checks on this history: " + ("; ".join(tripped) + ". non_operating_recurring is required (null is refused)." if tripped else
                                             "none can be run: fewer than three years are filed, so null keeps the base year's amount unless the filings "
                                             "show its items will not recur." if pf["short"] else
                                             "none tripped; code holds the base year's amount (answer null)."))
    return out + op_lines(pf.get("op"))


def _sign_changes(xs):
    sg = [1 if x > 0 else -1 for x in xs if x != 0]
    return sum(1 for a, c in zip(sg, sg[1:]) if a != c)


def _mad(xs):
    m = statistics.median(xs)
    return statistics.median([abs(x - m) for x in xs])


def _trend(xs):
    """A series that moves the same way every year, its last step at most NONOP_TREND_STEP x the largest earlier step (3 years at least)."""
    st = [c - a for a, c in zip(xs, xs[1:])]
    if len(xs) < 3 or not (all(x > 0 for x in st) or all(x < 0 for x in st)):
        return False
    return abs(st[-1]) <= NONOP_TREND_STEP * max(abs(x) for x in st[:-1])


def _spike_far(prior, k):
    """Whether `k` is far from the earlier years `prior` (at least 2): further from their median than NONOP_SPIKE_MAD x their MAD and than
    NONOP_SPIKE_FLOOR x |median|, and not the continuation of a trend."""
    if len(prior) < 2 or _trend(list(prior) + [k]):
        return False
    m = statistics.median(prior)
    return abs(k - m) > max(NONOP_SPIKE_MAD * _mad(prior), NONOP_SPIKE_FLOOR * abs(m))


def nonop_impact(vf, price, k1, k2, by_price=False):
    """|V(k1) - V(k2)| / max(|V(K_0)|, price): the share of value a change of the held non-operating amount moves. `vf(k)` values the run with k
    held (None where it cannot); None where any value is missing. `vf(None)` is V at the base year's amount. by_price (2026-12-30): against the price alone, where one is known:
    before the read V rests on the base year's margin, and in a boom year a gain worth a quarter of the price was 2% of it."""
    v0, v1, v2 = vf(None), vf(k1), vf(k2)
    if v0 is None or v1 is None or v2 is None:
        return None
    den = price if by_price and price else max(abs(v0), price or 0.0)
    return abs(v1 - v2) / den if den > 0 else None


def _material(i):
    """A missing impact counts as material: the check then rests on the history alone (the reader must judge)."""
    return i is None or i >= NONOP_MATERIAL


def side_this_year(b, f, ev):
    """The base year's other non-operating items in the current fiscal year (2026-12-31): {"run": the year to date at a yearly rate, "ttm": the last twelve months or None, "days",
    "end"} on the base year's own definition, or None without the interim's operating and pretax income. The interest is the interim's where the base year's is the same filed tag,
    else the base year's, by days; the interest imputed on cash is the base year's."""
    s = (ev or {}).get("side")
    if not s or not b.get("nonop"):
        return None
    year, paid = s["days"] / 365.0, b.get("k0_interest") or 0.0
    same = s["interest"] and s["interest_tag"] == inputs._tag(f, "interest_expense", b["fy0"]) and abs((_by_end(f, "interest_expense").get(b["fy0"]) or 0.0) - paid) <= 0.01 * abs(paid)
    got = [(s["interest"][i] if same and s["interest"][i] is not None and s["interest"][i] > 0 else paid * year) for i in (0, 1)]
    now, then = (None if s["oi"][i] is None or s["pretax"][i] is None else s["oi"][i] - s["pretax"][i] - got[i] for i in (0, 1))
    imputed = 0.0 if "cash_apart" in b["nonop"] else b.get("cash_interest_pretax") or 0.0
    return {"run": now / year + imputed, "ttm": None if then is None else b["nonop"]["k_other0"] + now - then, "days": s["days"], "end": s["end"]}


def still_there(k0, k):
    """The part of the base year's amount k0 that an amount k of a later period still shows: k held between 0 and k0. A one-off of the later period, on either side, is no part of it."""
    return min(max(k, min(k0, 0.0)), max(k0, 0.0))


def nonop_profile(b, bar, r, price, now=None):
    """G2, before any call: the history's statistics and the checks the record states. The impacts here use the record-neutral reply (code's own
    inputs, checks._neutral_op), the only forecast that exists before the read; where it cannot be valued the checks rest on the history alone.
    spike: the base year far from the earlier years (_spike_far) and material against their median; flips: NONOP_FLIPS changes of sign over at
    least NONOP_FLIP_YEARS years and the base year material against 0; short: fewer than 2 earlier years and the base year material against 0.
    2026-12-31 (a gain of $5.6bn on a stake sold, of the usual size of the years before, was held for ever): stopped: what the current year (`now`, side_this_year) no longer shows
    of the base year's amount is material, at a yearly rate and, where only one quarter is reported, over the last twelve months too; asked: no figure of the current year is on
    file, and the held amount is worth NONOP_ASK of the price or more. left: what code itself holds of a stopped amount, the middle one of the base year and what both measures show."""
    h = b["nonop"]
    series, k0 = list(h["history"].values()), h["k_other0"]
    prior = series[:-1]

    def vf(k):
        try:
            return checks._neutral_op(dict(b, k0=b["k0"] + ((k0 if k is None else k) - k0)), bar, r)[0]
        except (KeyError, TypeError, ValueError, ArithmeticError, AssertionError, desk.DeskRefusal):
            return None
    med_p = statistics.median(prior) if len(prior) >= 2 else None
    i_zero = nonop_impact(vf, price, k0, 0.0, by_price=True)
    i_med = nonop_impact(vf, price, k0, med_p, by_price=True) if med_p is not None else None
    n_sign = _sign_changes(series)
    spike = med_p is not None and _spike_far(prior, k0) and _material(i_med)
    flips = len(series) >= NONOP_FLIP_YEARS and n_sign >= NONOP_FLIPS and _material(i_zero)
    short = len(prior) < 2 and _material(i_zero)
    stopped, left = False, None
    if now:
        both = [still_there(k0, k) for k in (now["run"], now["ttm"]) if k is not None]
        gone = [nonop_impact(vf, price, k0, k, by_price=True) for k in both]
        rough = [abs(k0 - k) * (1 - b.get("tau", 0.21)) / r / b["shares"] / price if price and b.get("shares") else 0.0 for k in both]      # no neutral value: a flat stream for ever,
        big = [x >= NONOP_ASK if g is None else g >= NONOP_MATERIAL for g, x in zip(gone, rough)]                                          # and because that is rough, twice the size
        stopped = all(big if now["days"] <= NONOP_Q1_DAYS else big[:1])
        left = statistics.median([k0, *both]) if len(both) == 2 else both[0]
    asked = not now and not (spike or flips) and len(prior) >= 2 and i_zero is not None and i_zero >= NONOP_ASK
    return {"k_other0": k0, "years": len(series), "low": min(series), "high": max(series), "median": statistics.median(series), "median_prior": med_p,
            "mad_prior": _mad(prior) if med_p is not None else None, "sign_changes": n_sign, "trend": _trend(series),
            "same_sign": all(x > 0 for x in series) or all(x < 0 for x in series), "impact_zero": i_zero, "impact_median_prior": i_med,
            "value_basis": "record_neutral" if vf(None) is not None else "unavailable", "price": price,
            "spike": spike, "flips": flips, "short": short, "now": now, "stopped": stopped, "left": left, "asked": asked, "flagged": spike or flips or stopped or asked, "op": op_profile(h)}


OP_PERSISTENT = 3      # material excess in at least 3 of the tested years (at most 5) is persistent; K_other a net cost in 3 of 5 likewise


OP_OFFSET = 0.5                   # QC 2026-12-20: a base-year non-operating cost at least this share of the operating-income excess offsets it


def op_profile(h):
    """Operating-income check (operator 2026-12-20): what the filed operating income against gross profit less SG&A (inputs.op_check) says, from
    h["op_check"] and the non-operating history. tripped: the base year's excess is material and gross profit is above SG&A (else the gross-profit
    tag means something else: no line, no stamp). base_only: tripped, with earlier years tested and none of them material (a likely one-off gain
    inside operating income). leak: tripped, the excess material in OP_PERSISTENT of the tested years, and K_other a net cost in OP_PERSISTENT of
    its years with a positive earlier median, or, the history being shorter than that, a base-year cost offsetting the excess (short_leak)
    (the operating-income tag likely leaves recurring costs below it, in K_other). None where the base
    year cannot be tested."""
    oc = h.get("op_check") or {}
    if not oc:
        return None
    e0 = max(oc)
    y0, prior = oc[e0], [oc[e] for e in sorted(oc) if e < e0]
    n_mat = sum(1 for y in oc.values() if y["material"])
    ks = list(h["history"].values())
    kp = ks[:-1]
    k_cost = sum(1 for k in ks if k > 0) >= OP_PERSISTENT and len(kp) >= 2 and statistics.median(kp) > 0
    tripped = y0["material"] and y0["gp"] > y0["sga"]
    k_offsets = short_leak(len(ks), ks[-1], y0["excess"])
    return {"years": oc, "excess0": y0["excess"], "gp_above_sga": y0["gp"] > y0["sga"], "n_material": n_mat, "n_years": len(oc),
            "tripped": tripped, "base_only": tripped and bool(prior) and not any(y["material"] for y in prior),
            "leak": tripped and n_mat >= OP_PERSISTENT and (k_cost or k_offsets), "k_cost": k_cost, "k_offsets": k_offsets}


def short_leak(n_years, k0, excess0):
    """QC 2026-12-20: where the non-operating history is too short to show a persistent net cost (under OP_PERSISTENT years: earlier years left out
    for want of filed interest), a base-year net cost of at least OP_OFFSET of the operating-income excess stands in for it: the excess and the cost
    offset each other, the pattern of an operating-income tag that leaves recurring costs below it. Zeroing such a cost removed it from the earnings."""
    return n_years < OP_PERSISTENT and k0 > 0 and excess0 > 0 and k0 >= OP_OFFSET * excess0


def op_lines(op):
    """The record's line on the operating-income check, only where it tripped (op_profile); else []."""
    if not op or not op["tripped"]:
        return []
    by = ", ".join(f"{e[:4]} {_money(y['excess'])}" for e, y in op["years"].items())
    head = (f"Operating income check: the filed operating income exceeds gross profit less SG&A by {_money(op['excess0'])} in the base year "
            f"(excess by year: {by}). ")
    if op["leak"]:
        return [head + f"It does so in {op['n_material']} of {op['n_years']} years, and the non-operating items above are "
                + ("a net cost in most years: " if op["k_cost"] else "a net cost in the base year offsetting at least half of that excess: ") +
                "the operating-income tag likely leaves out recurring operating costs, which then sit in these non-operating items. "
                "non_operating_recurring mode zero is refused here: itemize the items that recur, or anchor to the filed history."]
    if op["base_only"]:
        return [head + "The earlier years show no such excess, indicating a likely one-off gain inside operating income: do not anchor the forecast "
                "operating margins to this spike unless the filings confirm it recurs."]
    return [head + "This is an operating gain inside operating income (recurring or not) or a difference in what the tags cover: check the filings "
            "before anchoring the forecast operating margins to the base year."]


def cash_line_text(cd):
    """G1: the record's sentence on what the cash counted as excess is, from inputs.cash_detail."""
    sti = f" plus short-term investments {_money(cd['st_investments'])}" if cd["st_investments"] else ""
    if cd["includes_restricted"]:
        what = "the filed line that INCLUDES restricted cash (the company files no plain cash line for the base year)"
    elif cd["ifrs"]:
        what = "the IFRS cash and cash equivalents line (whether restricted cash is part of it is what the filing's cash note says)"
    else:
        what = "the filed cash and cash equivalents line"
        if cd["restricted_outside"]:
            what += (f", which leaves out the restricted cash the company reports outside it: {_money(cd['restricted_outside'])} "
                     "(code already leaves that out of excess cash)")
    return f"Cash counted as excess: {_money(cd['cash'])} from {what}{sti}."


def restricted_outside_match(amount, cd):
    """G1: (name, figure) of the restricted cash filed outside the counted line that `amount` equals within RESTRICTED_MATCH_TOL, else None. Only
    where code knows such cash exists (restricted_outside > 0): a counted line that includes restricted cash, an IFRS line, or no total filed
    match nothing (a company's own minimum or customer cash inside its cash stays nameable)."""
    if not cd or not cd.get("restricted_outside"):
        return None
    filed = cd.get("restricted_filed") or {}
    cands = [("restricted cash filed outside the counted line", cd["restricted_outside"])] + [(k.replace("_", " "), v) for k, v in sorted(filed.items())]
    if "restricted_cash_current" in filed and "restricted_cash_noncurrent" in filed:
        cands.append(("restricted cash, current and noncurrent", filed["restricted_cash_current"] + filed["restricted_cash_noncurrent"]))
    return next(((n, v) for n, v in cands if v > 0 and abs(amount / v - 1) <= RESTRICTED_MATCH_TOL), None)


def prior_read(an):
    """(text, kept, dropped): the stored read's claims that the code's support check passed, with their mechanism where there is one."""
    out, dropped = [], 0
    for tid, t in ((an or {}).get("tasks") or {}).items():
        for c in (t or {}).get("claims") or []:
            if c.get("support") != "supported":
                dropped += 1
                continue
            out.append(f"- [{tid}] {c.get('claim')}" + (f" Mechanism: {c['mechanism']}" if c.get("mechanism") else ""))
    return ("\n".join(out) if out else "(none)"), len(out), dropped


LEFT_OUT = "(the last {n} notes are left out for length)"


def fitted(build, prior):
    """(messages, notes left out, fits). `build(prior text)` gives the messages. A reader's channel may cut a long request (runner.PROMPT_BYTE_LIMIT,
    set by the cloud worker; absent or None: no limit), and the cut takes the request's tail, which is the task and its schema (2026-11-26: every
    `decision_invalid` of the cloud arm was such a request). So PRIOR READ, another analyst's notes and not evidence, loses its last notes until
    the request fits. fits is False when it is too long even with no note."""
    limit = getattr(runner, "PROMPT_BYTE_LIMIT", None)
    size = lambda ms: sum(len(m["content"].encode("utf-8")) for m in ms)  # noqa: E731
    msgs = build(prior)
    if not limit or size(msgs) <= limit:
        return msgs, 0, True
    notes = re.split(r"\n(?=- \[)", prior) if prior.startswith("- [") else []
    over, cut = size(msgs) - limit + len(LEFT_OUT.format(n=len(notes))) + 1, 0
    while over > 0 and cut < len(notes):
        cut += 1
        over -= len(notes[-cut].encode("utf-8")) + 1
    if cut:
        msgs = build("\n".join(notes[:len(notes) - cut] + [LEFT_OUT.format(n=cut)]))
    return msgs, cut, size(msgs) <= limit


PREV_CUT = "(the start of this reply is left out for length)\n"


def fitted_retry(build, prior, retry):
    """fitted() for a request that may carry the repair turn; `build(prior text, retry)` gives the messages. The repair turn carries the whole
    previous reply, and a long reply to a long request can push the repair over the limit when the first request fit (2026-12-04: a valuation's
    second seed lost a value that its first seed gave, as `request_too_long`). Then, once every note of the prior read is out, the previous reply
    loses its start until the request fits: the JSON the repair asks to keep is at its end. Too long even with nothing of it left: fits is False."""
    msgs, cut, fits = fitted(lambda p: build(p, retry), prior)
    if fits or not retry:
        return msgs, cut, fits
    prev, problems = retry
    over = sum(len(m["content"].encode("utf-8")) for m in msgs) - runner.PROMPT_BYTE_LIMIT
    raw = prev.encode("utf-8")
    keep = len(raw) - over - len(PREV_CUT.encode("utf-8"))
    short = PREV_CUT + (raw[-keep:].decode("utf-8", errors="ignore") if keep > 0 else "")
    return fitted(lambda p: build(p, (short, problems)), prior)


def too_long(result, run_dir, attempts):
    """The no-call of a request that does not fit the reader's channel even with no note of the prior read."""
    result.update(status="no_call", reason="request_too_long", attempts=attempts,
                  detail=f"the request is over {runner.PROMPT_BYTE_LIMIT} bytes with no note of the prior read; a longer request loses its task")
    return _write(run_dir, result)


NEWS_VERSION = "decided.news.v1 2026-11-28"     # operator 2026-11-28: a news re-read's valuation is given the press reports and why it was re-read


def news_note(cause):
    """The block a news re-read's valuation request carries after the prior read: what the news check flagged, and how a press report may be used."""
    return ("WHY THIS RE-READ (written by code)\nThe daily news check raised these warnings on the company after the filings above were read:\n"
            + ("\n".join(f"- {c}" for c in cause) or "- (no line was recorded)")
            + "\nThe evidence items of kind news (ids N1, N2, ...) are press reports, not company filings, and no filing may yet confirm them. Judge what "
              "they report as you judge any evidence. Where a report changes what you expect of the company's revenue, margins, reinvestment or risks, set "
              "your inputs and ranges for it, cite the news item in that input's reason with an exact quote, and say there that the source is a press "
              "report. Where a report changes nothing you expect, leave your inputs as the filings support them. A fall or a rise in the share price is "
              "not by itself a reason to change an input.")


def news_shown(news, packet):
    """The packet a news re-read's valuation is SHOWN and may quote (the SEC packet plus its press reports, as the reading had it); every figure
    is still prepared from the SEC packet. Refused when it is not the same stock at the same decision time."""
    shown, _ = runner.load_packet(news["packet"])
    if (shown["ticker"], shown["decision_time_utc"]) != (packet["ticker"], packet["decision_time_utc"]):
        raise desk.DeskRefusal("news_packet_mismatch", "the news packet is not this packet with press reports added")
    return shown


def news_that_fits(shown, build, prior):
    """(the packet shown, the ids of the press reports left out). `build(packet, prior text)` gives the first request's messages. A request
    that is too long even with the notes of the prior read left out (fitted) loses its last press reports until it fits: the filings are what every
    figure comes from, the warnings' lines (news_note) still say what was reported, and a no-call would take a value the filings alone give
    (2026-11-28, the first live morning: one stock's value was lost to `request_too_long`). With no press report left it is as without news."""
    out = []
    while not fitted(lambda p: build(shown, p), prior)[2]:
        items = [e for e in shown["evidence"] if e.get("kind") == "news"]
        if not items:
            break
        out.insert(0, items[-1]["fact_id"])
        shown = dict(shown, evidence=[e for e in shown["evidence"] if e is not items[-1]])
    return shown, out


def news_record(news, texts, verified, left_out=()):
    """What a news re-read's valuation did with the press reports: the items it was shown, those a verified quote of a reason cites, the
    inputs whose reason cites one, and the items left out for length (news_that_fits)."""
    cited = {k: sorted({q["id"] for q in kept if re.fullmatch(r"N\d+", q["id"])}) for k, (kept, _) in verified.items()}
    return {"version": NEWS_VERSION, "items": sorted((i for i in texts if re.fullmatch(r"N\d+", i)), key=lambda i: int(i[1:])),
            "cited": sorted({i for v in cited.values() for i in v}, key=lambda i: int(i[1:])), "inputs": sorted(k for k, v in cited.items() if v),
            "cause": list(news["cause"]), "left_out_for_length": list(left_out)}


def messages(packet, rec, prior, retry=None, task=None, note=None):
    """[system, user] (+ the repair turn: the previous reply and what was wrong). The packet is shown with its prices masked. `note` (a news
    re-read only): news_note's block, after the prior read."""
    user = "\n\n".join([tasks.render_packet(vtask.mask_price(packet)), rec,
                        "PRIOR READ (another analyst's notes, unverified; not evidence, not to be quoted)\n" + prior]
                       + ([note] if note else []) + [BASE_RATES, task or TASK])
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    if retry:
        prev, problems = retry
        msgs += [{"role": "assistant", "content": prev},
                 {"role": "user", "content": "These inputs did not pass the code checks. Reply again with the whole JSON; keep what passed:\n"
                                             + "\n".join(f"- {p}" for p in problems)}]
    return msgs


# ---------------------------------------------------------------- the checks
def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _item_shape(it, label, with_sign):
    """WO_NC9a: the form of the cash_not_free object or of one base_year_one_offs item."""
    if not isinstance(it, dict):
        return [f"{label} must be an object"]
    p, v = [], IFF._printed(it.get("value"))
    if v is None or not v.is_finite() or not v > 0:
        p.append(f"{label}.value must be a number above 0, as printed in the filing")
    if it.get("scale") not in IFF.SCALES:
        p.append(f"{label}.scale must be one of {', '.join(IFF.SCALES)}")
    if with_sign and it.get("sign") not in SIGNS:
        p.append(f"{label}.sign must be one of {', '.join(SIGNS)}")
    if not (isinstance(it.get("what"), str) and it["what"].strip()):
        p.append(f"{label}.what is missing")
    if not isinstance(it.get("quotes"), list):
        p.append(f"{label}.quotes must be a list")
    return p


def _adjustment_shape(obj):
    """WO_NC9a: both keys must be present, each null or well formed (a reply of the v1 shape, without them, is invalid)."""
    p = []
    if "cash_not_free" not in obj:
        p.append("cash_not_free is missing (null where the filings do not say)")
    elif obj["cash_not_free"] is not None:
        p += _item_shape(obj["cash_not_free"], "cash_not_free", False)
    if "non_operating_recurring" not in obj:
        p.append("non_operating_recurring is missing (null keeps the base year's amount where no check tripped)")
    elif obj["non_operating_recurring"] is not None:
        p += _nonop_shape(obj["non_operating_recurring"])
    if obj.get("year_1_write_offs_left_out") is not None:
        p += _item_shape(obj["year_1_write_offs_left_out"], "year_1_write_offs_left_out", False)
    if (it := obj.get(STILL_OWED)) is not None:
        p += _item_shape(it, STILL_OWED, False)
        if isinstance(it, dict):
            if it.get("covered_by_others") is not None:
                p += _item_shape(it["covered_by_others"], f"{STILL_OWED}.covered_by_others", False)
            if it.get("tax_deductible") not in OWED_TAX:
                p.append(f"{STILL_OWED}.tax_deductible must be one of {', '.join(OWED_TAX)}")
            y = it.get("last_payment_year")
            if y is not None and not (isinstance(y, int) and not isinstance(y, bool) and 2000 <= y <= 2100):
                p.append(f"{STILL_OWED}.last_payment_year must be a calendar year or null")
    return p


def _nonop_shape(nr):
    """G2: the form of non_operating_recurring."""
    L = "non_operating_recurring"
    if not isinstance(nr, dict):
        return [f"{L} must be null or an object"]
    p = []
    if nr.get("mode") not in NONOP_MODES:
        p.append(f"{L}.mode must be one of {', '.join(NONOP_MODES)}")
    if nr.get("mode") == "historical_anchor" and nr.get("anchor") not in NONOP_ANCHORS:
        p.append(f"{L}.anchor must be one of {', '.join(NONOP_ANCHORS)} for mode historical_anchor")
    if nr.get("mode") == "itemized":
        items = nr.get("items")
        if not (isinstance(items, list) and items):
            p.append(f"{L}.items must be a list of at least one item for mode itemized")
        else:
            for i, it in enumerate(items):
                lab = f"{L}.items[{i}]"
                if not isinstance(it, dict):
                    p.append(f"{lab} must be an object")
                    continue
                p += _item_shape(dict(it, what=it.get("label")), lab, False)
                if it.get("category") not in NONOP_CATEGORIES:
                    p.append(f"{lab}.category must be one of {', '.join(NONOP_CATEGORIES)}")
                if it.get("sign") not in NONOP_SIGNS:
                    p.append(f"{lab}.sign must be one of {', '.join(NONOP_SIGNS)}")
    q = nr.get("base_year_explanation_quote")
    if q is not None and not (isinstance(q, dict) and isinstance(q.get("id"), str) and isinstance(q.get("quote"), str)):
        p.append(f"{L}.base_year_explanation_quote must be null or {{id, quote}}")
    if not (isinstance(nr.get("rationale"), str) and nr["rationale"].strip()):
        p.append(f"{L}.rationale is missing")
    return p


def _valid_date(x):
    try:
        return isinstance(x, str) and date.fromisoformat(x) is not None
    except ValueError:
        return False


def zero_events_as_none(obj):
    """The cash events of since_base_year read as 0 are set to null, and their names returned. A filing that shows no buyback (a dash or a
    zero) and a filing that does not mention one leave the same event, none, and code adds or subtracts nothing either way: refusing the
    0 refused whole valuations for it (Haiku, 2026-12-16: 6 of 26 valuation runs). shares_outstanding is not a cash event; a 0 there stays invalid.
    A figure of any of the since_base_year keys given as an object whose value is null ({"value": null, ...}) states no number, the same as the
    null the brief asks for, and is set to null too: refusing it left 2 names without a value (2026-12-18). So is a write-off left out of year 1."""
    left = obj.get("year_1_write_offs_left_out") if isinstance(obj, dict) else None
    if isinstance(left, dict) and (left.get("value") is None or IFF._printed(left["value"]) == 0):
        obj["year_1_write_offs_left_out"] = None
    owed = obj.get(STILL_OWED) if isinstance(obj, dict) else None
    if isinstance(owed, dict):
        if isinstance(c := owed.get("covered_by_others"), dict) and (c.get("value") is None or IFF._printed(c["value"]) == 0):
            owed["covered_by_others"] = None
        if owed.get("value") is None or IFF._printed(owed["value"]) == 0:
            obj[STILL_OWED] = None
    sby = obj.get("since_base_year") if isinstance(obj, dict) else None
    if not isinstance(sby, dict):
        return []
    zeroed = []
    for k in SINCE_KEYS:
        if isinstance(sby.get(k), dict) and sby[k].get("value") is None:
            sby[k] = None
            zeroed.append(k)
            continue
        v = IFF._printed(sby[k].get("value")) if k in EVENT_KEYS and isinstance(sby.get(k), dict) else None
        if v is not None and v == 0:
            sby[k] = None
            zeroed.append(k)
    return zeroed


def _since_shape(obj):
    """WO_NC10a: since_base_year is optional (absent or null); an object has an interim_date and, for each figure, null (or absent) or {value, scale, quotes}."""
    sby = obj.get("since_base_year")
    if sby is None:
        return []
    if not isinstance(sby, dict):
        return ["since_base_year must be null or an object"]
    p = [] if _valid_date(sby.get("interim_date")) else ["since_base_year.interim_date must be a date, YYYY-MM-DD"]
    g = sby.get("growth_from_deals")
    if g is not None and not (isinstance(g, list) and len(g) == 2 and all(_num(x) and abs(x) <= DEAL_GROWTH_MAX for x in g)):
        p.append(f"since_base_year.growth_from_deals must be null or a list of 2 numbers between -{DEAL_GROWTH_MAX:g} and {DEAL_GROWTH_MAX:g}, fractions like rev_growth")
    for k in SINCE_KEYS:
        if sby.get(k) is not None:
            p += _item_shape(dict(sby[k], what=k) if isinstance(sby[k], dict) else sby[k], f"since_base_year.{k}", False)
    return p


def shape_problems(obj):
    """What is wrong with the reply's form (names, types, counts), or []."""
    if not isinstance(obj, dict):
        return ["the reply is not a JSON object"]
    p = []
    sit = obj.get("situation")
    if not isinstance(sit, dict):
        p.append("situation is missing or not an object")
    else:
        p += [f"situation.{k} must be one of {', '.join(TRIPLE)}" for k in ("cyclical", "base_year_representative") if sit.get(k) not in TRIPLE]
        p += [f"situation.{k} is missing" for k in ("margin_position", "why") if not (isinstance(sit.get(k), str) and sit[k].strip())]
        for k in SITUATION_FLAGS:                                                                  # WO_NC9a
            e = sit.get(k)
            if not (isinstance(e, dict) and e.get("answer") in TRIPLE and isinstance(e.get("why"), str) and e["why"].strip()):
                p.append(f"situation.{k} must be {{answer: one of {', '.join(TRIPLE)}, why: one sentence}}")
    inp = obj.get("inputs")
    if not isinstance(inp, dict):
        p.append("inputs is missing or not an object")
    else:
        p += [f"inputs.{k} must be a list of 5 numbers" for k in ("rev_growth", "op_margin")
              if not (isinstance(inp.get(k), list) and len(inp[k]) == 5 and all(_num(x) for x in inp[k]))]
        p += [f"inputs.{k} must be a number" for k in SCALAR_KEYS if not _num(inp.get(k))]
        fy = inp.get("fade_years")
        if _num(fy) and not (float(fy).is_integer() and FADE_YEARS[0] <= fy <= FADE_YEARS[1]):
            p.append(f"inputs.fade_years must be a whole number from {FADE_YEARS[0]} to {FADE_YEARS[1]}")
    rng = obj.get("ranges")
    if not isinstance(rng, dict):
        p.append("ranges is missing or not an object")
    else:
        p += [f"ranges.{k} must be a list [low, high] of 2 numbers" for k in RANGE_KEYS
              if not (isinstance(rng.get(k), list) and len(rng[k]) == 2 and all(_num(x) for x in rng[k]))]
    why = obj.get("reasons")
    if not isinstance(why, dict):
        p.append("reasons is missing or not an object")
    else:
        for k in INPUT_KEYS:
            e = why.get(k)
            if not (isinstance(e, dict) and isinstance(e.get("why"), str) and e["why"].strip() and isinstance(e.get("quotes"), list)):
                p.append(f"reasons.{k} must be {{why: text, quotes: a list}}")
    p += _adjustment_shape(obj)
    p += _since_shape(obj)                                                                         # WO_NC10a
    risks = obj.get("biggest_risks")
    if not (isinstance(risks, list) and all(isinstance(x, dict) and isinstance(x.get("risk"), str) and x["risk"].strip() and x.get("input_hit") in INPUT_KEYS for x in risks)):
        p.append("biggest_risks must be a list of {risk: text, input_hit: a key of inputs, bear_value: a number}")
    if obj.get("confidence") not in CONFIDENCE:
        p.append(f"confidence must be one of {', '.join(CONFIDENCE)}")
    return p


def scenario_inputs(inp, rng, side):
    """The inputs with every ranged input at its low (side 0) or its high (side 1): the long-run margin and the long-run growth at the
    bound, and the five yearly growths moved together by (the bound - the year-3 growth)."""
    shift = rng["rev_growth_y3"][side] - inp["rev_growth"][2]
    return dict(inp, rev_growth=[g + shift for g in inp["rev_growth"]], long_run_op_margin=rng["long_run_op_margin"][side],
                terminal_growth=rng["terminal_growth"][side])


def numeric_problems(obj, r):
    """The numeric checks of a reply of valid shape: margins inside (-1, 1), long-run growth below r, the long-run return above 0 and above
    long-run growth, low <= input <= high. The range ends are valued, so the same domain checks apply to them."""
    inp, rng, p = obj["inputs"], obj["ranges"], []
    for k, xs in (("op_margin", inp["op_margin"]), ("long_run_op_margin", [inp["long_run_op_margin"], *rng["long_run_op_margin"]])):
        p += [f"{k} {x} is outside (-1, 1)" for x in xs if not -1 < x < 1]
    base = {"long_run_op_margin": inp["long_run_op_margin"], "rev_growth_y3": inp["rev_growth"][2], "terminal_growth": inp["terminal_growth"]}
    for k in RANGE_KEYS:
        lo, hi = rng[k]
        if not lo <= base[k] <= hi:
            p.append(f"ranges.{k} [{lo}, {hi}] must contain the input {base[k]} (low <= input <= high)")
    gs = [inp["terminal_growth"], *rng["terminal_growth"]]
    p += [f"terminal_growth {g} is not below the cost of equity {r:.4f}" for g in gs if not g < r]
    ron = inp["return_on_new_investment_long_run"]
    if not ron > 0:
        p.append(f"return_on_new_investment_long_run {ron} is not above 0")
    p += [f"return_on_new_investment_long_run {ron} is not above terminal_growth {g}" for g in gs if ron > 0 and not ron > g]
    for name, side in (("base", None), ("low", 0), ("high", 1)):                   # a revenue path needs growth above -1 in every year
        gr = inp["rev_growth"] if side is None else scenario_inputs(inp, rng, side)["rev_growth"]
        p += [f"rev_growth of the {name} case, year {t}: {g:.4f} is not above -1" for t, g in enumerate(gr, 1) if not g > -1]
    return p


SPENDING_NET, SPENDING_STEADY = .05, .10


YEAR1_CHARGE = 0.01             # a write-off of this share of a year's sales is shown to the read, and asked about once where its year 1 does not leave it out


def year1_charges(b):
    """What the reported months of year 1 were charged with that is no cash cost of the year, or that is a purchase: {"write_offs": {line: amount}, "research_bought": ...}
    of lines worth YEAR1_CHARGE of a year's sales or more, else None. Until 2027-01-02 the same write-off was left out by one run and kept in as cash by the next:
    19 of 331 stocks had one, in about 7 it cost 2% to 15% of the value."""
    y = b.get("ytd") or {}
    if y.get("fy0") != b.get("fy0") or not b.get("R0"):
        return None
    big = {k: {t: v for t, v in x.items() if v >= YEAR1_CHARGE * b["R0"]} for k, x in (y.get("charges") or {}).items()}
    return big if any(big.values()) else None


def mended_line(q):
    e = max(q["filed"])
    less = "selling, general and administrative costs" + (" and research costs" if q["research_taken_off"] else "")
    return (f"Operating income in this record is gross profit less {less} ({_money(q['used'][e])} in the year to {e}). The figure the company files under that name ({_money(q['filed'][e])}) is the total of its "
            f"divisions before costs they do not carry, and stands above its own pretax income plus interest in the same years. Write-offs and restructuring are not in the operating income shown here; "
            f"every other cost of running the business is.")


def year1_charges_line(b, c):
    y, out = b["ytd"], []
    if w := c.get("write_offs"):
        most = max(w.values())
        s = f"write-offs of long-lived assets, no cash: {'; '.join(f'{t} {_money(v)}' for t, v in w.items())} (one line may hold another, and may hold some cash costs)"
        if y.get("before_write_offs") and y.get("op_margin") is not None:
            s += f"; operating margin of these months {y['op_margin']:.4f}, already without them"
        elif y.get("operating_income") is not None and y.get("revenue"):
            s += f"; operating margin of these months {y['operating_income'] / y['revenue']:.4f} as filed, about {(y['operating_income'] + most) / y['revenue']:.4f} without the largest"
        out.append(s)
    if q := c.get("research_bought"):
        out.append(f"research bought and charged to profit at once: {'; '.join(f'{t} {_money(v)}' for t, v in q.items())}")
    return (f"In the reported months of year 1 ({y['start']} to {y['end']}), from the company's own report: {'. Also '.join(out)}. Check these against the filing; they are no target for year 1, "
            f"which has months not yet reported.")


def year1_left_out(obj, texts):
    """(problems, record or None) of the reply's year_1_write_offs_left_out."""
    it = obj.get("year_1_write_offs_left_out")
    return _checked_item(it, "year_1_write_offs_left_out", texts, sums=True) if it is not None else ([], None)


def year1_question(c, left):
    """The one question back where a filed write-off is not named as left out, else None (first turn only; the answer is then accepted, and flagged where it names none)."""
    w = (c or {}).get("write_offs")
    if not w or (left or {}).get("amount", 0.0) >= 0.5 * max(w.values()):
        return None
    t = max(w, key=w.get)
    return (f"year_1_write_offs_left_out: the reported months of year 1 hold a write-off of {_money(w[t])} ({t}) that costs no cash, and your reply does not name it as left out. Where year 1's op_margin counts it, take it out "
            f"and give the amount here with a quote; where op_margin is already without it, keep op_margin and give the amount. Where that line is a cash cost, or is not in operating income, keep null and say so "
            f"in the reason for op_margin. Do not raise op_margin for any other reason")


STILL_OWED, OWED_TAX = "charged_before_still_owed", {"yes": 1.0, "no": 0.0, "partly": 0.5, "not_stated": 0.5}        # the share of the payments that saves tax
OWED_SHOWN, OWED_YEARS, OWED_RATE = 0.02, 3, 0.025        # of the market value: shown to the read and asked about; years of payment where none is stated; the most above the Treasury it is discounted at


def owed_shown(got, mc):
    """The filed balances for charges booked before the base year's end (facts.still_owed) where together they are worth OWED_SHOWN of the market value, else None."""
    return got if got and mc and sum(got.values()) >= OWED_SHOWN * mc else None


def owed_line(b):
    return (f"Held on the balance sheet at the base year's end for charges already booked and not yet paid: {'; '.join(f'{k} {_money(v)}' for k, v in b['still_owed'].items())}. See charged_before_still_owed.")


def owed_read(obj, b, texts):
    """(problems, record or None) of the reply's charged_before_still_owed: {"amount", "covered", "years", "tax_share", "rate", "charge", ...}. charge = what is owed beyond what others pay,
    in even payments to the last year (OWED_YEARS where none is stated), less the tax they save, at the company's cost of debt after tax: it is a debt, and what it costs to borrow the
    money instead is the measure of it. The rate is held to OWED_RATE above the Treasury, so that a company near default does not owe less for it. (2027-01-02: a grocer's settlement of 15% of
    its market value, charged in its base year and payable over years, was in no figure of ours.)"""
    it = obj.get(STILL_OWED)
    if it is None:
        return [], None
    p, got = _checked_item(it, STILL_OWED, texts, sums=True)
    cover = None
    if it.get("covered_by_others") is not None:
        q, cover = _checked_item(it["covered_by_others"], f"{STILL_OWED}.covered_by_others", texts, sums=True)
        p = p + q
    if p:
        return p, None
    if got["amount"] > 0.5 * b["R0"]:
        return [f"{STILL_OWED}: {got['amount']:,.0f} is more than half a year's sales; check the scale and that it is what was still owed"], None
    net = max(0.0, got["amount"] - (cover or {}).get("amount", 0.0))
    last, cap = it.get("last_payment_year"), b.get("capital") or {}
    years = min(40, max(1, last - int(b["fy0"][:4]))) if last else OWED_YEARS
    tau, rf = b.get("tau_long", b["tau"]), cap.get("rf")
    kd = b["kd"] if b.get("kd") else (rf or 0.0) + tracked.NO_DEBT_RATE
    rate = (kd if rf is None else min(kd, rf + OWED_RATE)) * (1 - tau)
    each = net / years * (1 - OWED_TAX[it["tax_deductible"]] * tau)
    return [], dict(got, covered=(cover or {}).get("amount", 0.0), years=years, last_payment_year=last, tax_deductible=it["tax_deductible"], rate=rate, charge=sum(each / (1 + rate) ** (k + 0.5) for k in range(years)))


def owed_question(b, owed):
    """The one question back where the filed balance is not named as still owed, else None (first turn only; the answer is then accepted, and flagged where it names none)."""
    w = b.get("still_owed")
    if not w or (owed or {}).get("amount", 0.0) >= 0.5 * sum(w.values()):
        return None
    return (f"{STILL_OWED}: at the base year's end the company held {'; '.join(f'{_money(v)} for {k}' for k, v in w.items())}, charged before and not yet paid, and your reply does not name it. Where your margins leave "
            f"such charges out as one-offs, give what was still owed here with a quote (the FILED RECORD's line may be quoted). Where your margins hold a yearly charge of that kind, keep null for it and say so in the "
            f"reason for op_margin. Do not change any margin for it")


def new_spending(b, r, inp, v):
    """What the forecast's own new plant earns, where a check of it means something: {net, share, made, earns, cost}, else None. net = capital spending less depreciation of years 1 to 4
    (what is spent in year 5 hardly earns in it), SPENDING_NET of sales or more; made = after-tax operating profit of year 5 over the base year's, with a margin within SPENDING_STEADY of the base
    year's own (a margin on its way elsewhere says nothing about new plant); earns < cost, the after-tax rate lenders and owners ask. A regulated utility stood at a fifth of its price
    this way (check68_new_spending_live.py)."""
    if not b.get("oi0") or not b.get("R0"):
        return None
    sales = [float(b["R0"])]
    for g in inp["rev_growth"]:
        sales.append(sales[-1] * (1 + float(g)))
    net = sum(float(inp["capex_to_revenue"]) * s - d for s, d in zip(sales[1:5], v["da_path"]))
    m0, m5, tau, d = b["oi0"] / b["R0"], float(inp["op_margin"][-1]), b["tau"], b.get("delta") or 0.0
    if net < SPENDING_NET * sum(sales[1:5]) or abs(m5 - m0) > SPENDING_STEADY * abs(m0):
        return None
    made, cost = (sales[-1] * m5 - b["oi0"]) * (1 - tau), r * (1 - d) + (b.get("kd") or 0.0) * (1 - tau) * d
    return None if made >= cost * net else {"net": net, "share": net / sum(sales[1:5]), "made": made, "earns": made / net, "cost": cost}


def spending_question(q):
    """The one question back on such a forecast (first turn only; an answer that keeps the inputs is accepted and flagged)."""
    return (f"inputs: your forecast puts {_money(q['net'])} of new capital spending beyond depreciation into years 1 to 4 ({q['share']:.0%} of sales), and after-tax operating profit in year 5 is {_money(abs(q['made']))} "
            f"{'above' if q['made'] >= 0 else 'below'} the base year's: {q['earns']:.1%} on that spending, where its lenders and owners ask {q['cost']:.1%}. Check rev_growth, op_margin and capex_to_revenue against each "
            f"other once more. Change an input only where the filings show it does not fit the others; where they fit (plant not in service yet, replacement at higher cost, spending that is required or meant to earn "
            f"little), keep all three and say which it is, with a quote, in the reason for capex_to_revenue")


def verify_quotes(obj, texts):
    """{key of inputs: (the quotes found word for word in the item they cite, the number given)}."""
    out = {}
    for k in INPUT_KEYS:
        qs = obj["reasons"][k]["quotes"]
        kept = []
        for q in qs:
            i, s = (q.get("id"), q.get("quote")) if isinstance(q, dict) else (None, None)
            if isinstance(i, str) and isinstance(s, str) and i in texts and contract.quote_found(s, [texts[i]]):
                kept.append({"id": i, "quote": s})
        out[k] = (kept, len(qs))
    return out


def quote_problems(verified):
    return [f"reasons.{k} has no quote found word for word in the item it cites" for k, (kept, n) in verified.items() if not kept]


# ---------------------------------------------------------------- the adjusted base (WO_NC9a)
_AMOUNT = re.compile(r"([$€£]\s?)?(" + IFF._NUM.pattern + r")\s*(thousand|million|billion)?\b(?![^|.;]{0,25}\bshares\b)", re.I)      # a printed amount with its scale word; not a number of shares


def summed_parts(v, scale, kept):
    """[{"amount", "id", "row"}] where the item is the exact sum of two to four amounts printed in its found quotes, or None (2026-12-30). A purchase is the cash paid
    plus the debt taken over, and a sale completed after the interim report adds to those in it: no line prints either sum. One amount from a statement row (its other
    cells are other periods), any number from a sentence, each with its scale word or in full after a currency sign; the statements' amounts share one scale."""
    unit = IFF.SCALES[scale]
    tol = unit * Decimal(1).scaleb(v.as_tuple().exponent) / 2          # half of the last digit given
    for bare in IFF.SCALES.values():
        groups = []
        for q in kept:
            row = "|" in q["quote"]
            opts = [(Decimal(n.replace(",", "")) * (IFF.SCALES[w.lower() + "s"] if w else bare if row else 1), q["id"], row) for sign, n, w in _AMOUNT.findall(q["quote"])
                    if w or row or sign]
            opts = [o for o in opts if o[0] > 0]
            groups += [opts] if row else [[o] for o in opts]
        for n in range(2, min(4, len(groups)) + 1):
            for picked in itertools.combinations(groups[:12], n):
                for parts in itertools.product(*picked):
                    if abs(sum(p[0] for p in parts) - v * unit) <= tol:
                        return [{"amount": float(a), "id": i, "row": r} for a, i, r in parts]
    return None


def _checked_item(it, label, texts, sums=False):
    """(problems, record): the item's quotes found word for word in the item they cite, and the printed number in at least one of them (`sums`: or the sum of numbers
    printed in them, whose `parts` the record then holds)."""
    v, kept = IFF._printed(it["value"]), []
    for q in it["quotes"]:
        i, s = (q.get("id"), q.get("quote")) if isinstance(q, dict) else (None, None)
        if isinstance(i, str) and isinstance(s, str) and i in texts and contract.quote_found(s, [texts[i]]):
            kept.append({"id": i, "quote": s})
    if not kept:
        return [f"{label} has no quote found word for word in the item it cites"], None
    carrying = [k for k in kept if IFF.digits_in_quote(v, [k["quote"]])]
    parts = summed_parts(v, it["scale"], kept) if sums and not carrying else None
    if not carrying and not parts:
        return [f"{label}: the number {it['value']!r} does not appear in any quote that was found word for word"], None
    return [], {"printed": it["value"], "scale": it["scale"], "amount": float(v * IFF.SCALES[it["scale"]]), "what": it["what"].strip(),
                "quotes": carrying + [k for k in kept if k not in carrying], "quotes_given": len(it["quotes"]), **({"parts": parts} if parts else {})}


BETA_CAP = 2.0                       # the beta clamp's top (qwen_c.value.beta.CLAMP): unlevering for cash never takes the operating equity's beta above it
DISPOSAL_MATERIAL = 0.05             # a sale of businesses or assets at least this share of the market cap is held to the interim's filed balance


def capital_position(b, a, events):
    """What leaves the adjusted base `a`'s excess cash besides the capital events, in place; returns the record, or None where the run carries no
    `capital` (b["capital"]: market_cap, price, rf, erp, dividends, balance).
    dividends: V(T) = V(0)(1 + r) - dividends paid. The desk rolls the base year's value forward to T, so year 1's cash flow is in it whole; what the
    company has already paid out of it is not a holder's at T. Every dividend that went ex since the base year's end, in total (per quoted share x
    market cap / price), less the special distributions already taken off as an event.
    disposal: proceeds are counted before the tax on the gain. Where they are DISPOSAL_MATERIAL of the market cap or more and the interim's balance is
    filed, the net cash the events imply is held to the filed one plus the dividends paid by then (year 1's own earnings could only raise it). A part of the
    proceeds told in a sentence beside the statement's row came in after that balance (2026-12-30) and stands outside the comparison."""
    cap = b.get("capital")
    if not cap:
        return None
    rec, special, sold, later = {"dividends": None, "disposal_held_to_interim": None}, 0.0, 0.0, 0.0
    if events is not None:
        special, sold = events["figures"]["special_distributions"]["amount"], events["figures"]["disposals_received"]["amount"]
        parts = events["figures"]["disposals_received"].get("parts") or []
        later = sum(p["amount"] for p in parts if not p["row"]) if any(p["row"] for p in parts) else 0.0
    div, mc, px, total = cap.get("dividends"), cap.get("market_cap"), cap.get("price"), 0.0
    if div and mc and px and mc > 0 and px > 0:
        total = div["per_share"] * mc / px
        rec["dividends"] = {"per_share": div["per_share"], "total": total, "already_an_event": special, "taken_off": max(0.0, total - special)}
    bal = cap.get("balance")
    paid = dividends_by(bal, div, mc, px, special)
    taken = debt_taken_over(b, a, events, bal, mc, paid, later) if events is not None else None
    if taken:
        rec["debt_taken_over"] = taken
        a["excess_cash"] -= taken["amount"]
    if bal and mc and mc > 0 and sold - later >= DISPOSAL_MATERIAL * mc:
        implied, filed = a["excess_cash"] - later - b["debt0"], bal["cash"] + bal["st"] - bal["debt"]
        over = implied - (filed + paid)
        if over > 0:
            rec["disposal_held_to_interim"] = {"implied_net_cash": implied, "filed_net_cash": filed, "taken_off": over, "interim": bal["end"]}
            a["excess_cash"] -= over
    if rec["dividends"]:
        a["excess_cash"] -= rec["dividends"]["taken_off"]
    return rec


def dividends_by(bal, div, mc, px, special):
    """The dividends paid between the base year's end and the interim's, beside the special ones told as an event: as the interim's cash flow statement gives them, else those that went
    ex by then. Until 2027-01-02 all that went ex up to today were counted against the interim's balance, one quarter too many."""
    if not bal:
        return 0.0
    if bal.get("dividends") is not None:
        return max(0.0, bal["dividends"] - special)
    per_share = sum(a for d, a in (div or {}).get("payments", []) if d <= bal["end"])
    return max(0.0, per_share * mc / px - special) if mc and px else 0.0


def debt_taken_over(b, a, events, bal, mc, dividends, later):
    """The debt that came with a business bought since the base year and is in no figure of the events (2026-12-30: a merger paid in shares brought five billion of notes, and the
    cash flow statement shows only the little cash paid). Two measures from the interim report, the smaller counts: the debt's rise beyond what the company borrowed (the financing
    cash flow without shares, buybacks and distributions), and what the filed net cash is short of the net cash the events and the cash earned since (or spent, in a weak season) imply.
    Where the interim files no line of capital spending, the base year's share of the year-to-date revenue stands in for it (2027-01-02: one such purchase brought thirteen billion).
    None where that is not filed, or the purchases or the amount are not material."""
    free = (bal or {}).get("free_cash")
    if free is None and (bal or {}).get("earned") is not None and (sold := (b.get("ytd") or {}).get("revenue")) and b["ytd"].get("end") == bal["end"]:
        free = bal["earned"] - b["c_ratio"] * sold
    if not bal or not mc or None in (bal.get("debt_then"), bal.get("financing"), free):
        return None
    amt = {k: v["amount"] for k, v in events["figures"].items()}
    price = amt["acquisitions_paid"] + (events.get("stock_for_companies") or 0.0)
    if price < 0.5 * DISPOSAL_MATERIAL * mc:
        return None
    borrowed = bal["financing"] - amt["shares_issued_proceeds"] + amt["buybacks_paid"] + amt["special_distributions"] + dividends
    came = bal["debt"] - bal["debt_then"] - borrowed
    short = (a["excess_cash"] - later - bal["debt_then"] + free) - (bal["cash"] + bal["st"] - bal["debt"] + dividends)
    amount = min(came, short)
    return {"amount": amount, "debt_beyond_borrowing": came, "net_cash_short_by": short, "interim": bal["end"],
            **({"capital_spending_from_base_year": True} if bal["free_cash"] is None else {})} if amount >= bought.LEAST * mc and price + amount >= DISPOSAL_MATERIAL * mc else None


def net_cash(b, r):
    """(the base, the rate) the desk values the operating equity with: cash pays the debt first, and its interest goes with it; the net cash left is
    added at face, and the operating equity beside it is discounted at the stock's beta unlevered for that cash. The desk charges debt only through its
    interest, discounted at a rate above the debt's own, and adds cash at face: a company holding both had the cash counted in full and most of the debt
    not at all. The stock's own beta is that of the whole equity, net cash included: beta = beta_op x (E - C) / E. Unchanged without `capital`."""
    cap = b.get("capital")
    if not cap or not b.get("excess_cash"):
        return b, r
    debt, cash = b.get("debt0") or 0.0, b["excess_cash"]
    off = min(max(0.0, cash), debt)
    cut = (b.get("k0_interest") or 0.0) * off / debt if debt > 0 else 0.0
    out = dict(b, excess_cash=cash - off, k0=b["k0"] - cut, k0_interest=(b.get("k0_interest") or 0.0) - cut)
    left, mc, rf, erp, places = cash - off, cap.get("market_cap"), cap.get("rf"), cap.get("erp"), cap.get("country", 0.0)
    if left <= 0 or not (mc and mc > 0 and rf is not None and erp):
        return out, r
    beta = (r - places - rf) / erp                      # the points for its countries are not beta: they stay as they are
    share = left / mc
    beta_op = max(beta, min(BETA_CAP, beta / (1 - share) if share < 1 else BETA_CAP))
    return out, rf + beta_op * erp + places


TAX_NO = "tax_rate_from_current_year"
UNDER_ZERO, DISPUTED_FLAG = "value_under_zero_shown_as_0", 0.02


def tax_adjusted(f, b, market_cap, obj, code_ev):
    """(the base, the record or None): where the read says the base year's tax rate is not one the company can keep, the base at the current year's filed
    rate (the newest interim's, year to date), held between the base year's rate and the statutory one: from below, never above the filed statutory rate
    plus STATUTORY_UPLIFT (state tax; US filers); from above, never under the statutory rate. Where the year to date shows no usable rate (a loss before tax, a rate above
    tracked.TAX_MAX_FITTED, or no report of this year yet: v4.9), the statutory rate with that uplift. The filed base stays where no statutory rate is filed."""
    y1, fy0 = (code_ev or {}).get("tax"), b["fy0"]
    stat = inputs.statutory_rate(f, fy0)
    if obj["situation"]["tax_rate_representative"]["answer"] != "no" or b.get("tax_fallback") or not code_ev or stat is None:
        return b, None
    top = stat[0] + (inputs.STATUTORY_UPLIFT if abs(stat[0] - US_STATUTORY) < 1e-9 else 0.0)
    usable = y1 is not None and y1["rate"] <= tracked.TAX_MAX_FITTED
    tau = min(max(y1["rate"], min(b["tau"], stat[0])), max(b["tau"], top)) if usable else top
    if abs(tau - b["tau"]) < 0.01:
        return b, None
    try:
        a = vrun.base_at_tax(f, b, market_cap, tau)
    except desk.DeskRefusal:
        return b, None
    a.update({k: b[k] for k in ("nonop", "nonop_profile", "capital", "range_key", "convertibles") if k in b})
    return a, {"from": b["tau"], "to": tau, "current_year_rate": y1["rate"] if y1 else None, "statutory": stat[0], "basis": "current_year" if usable else "statutory"}


US_STATUTORY = 0.21
# A tax the company disputes is a debt of uncertain size: of what left the unrecognized tax benefits of 198 names since 2015, 35% was settled with the authorities,
# the rest lapsed or was written back (check60_disputed_tax_paid.py). Large ones, and those booked and not paid, were settled no more often (check65_unpaid_tax_later.py).
# It is owed whole only where the tax of the business itself goes unpaid: under half of the tax booked was paid in EVERY one of the last three years (two at least), that
# makes up half of the amount or more, and interest runs. One deduction claimed in one year is a dispute like any other
DISPUTED_PAID, DISPUTED_UNPAID, DISPUTED_INTEREST = 0.35, 0.5, 0.03


def disputed_tax_charge(got):
    """What of the disputed tax (facts.disputed_tax) is taken off the value: {"amount", "share", "charge", "basis", "end"} or None. The balance-sheet liability where
    filed; the gross unrecognized benefits, much of which is no debt, only where they are owed whole."""
    if not got:
        return None
    on = got["liability"] or got["gross"]
    amount, years = on["value"], sorted(set(got["booked"]) & set(got["paid"]))
    unpaid = sum(got["booked"][e] - got["paid"][e] for e in years) if len(years) >= 2 else 0.0
    never = len(years) >= 2 and all(got["booked"][e] > 0 and got["paid"][e] <= DISPUTED_UNPAID * got["booked"][e] for e in years)      # the yearly tax itself goes unpaid, not one deduction
    whole = amount > 0 and never and unpaid >= DISPUTED_UNPAID * amount and got["interest"] >= DISPUTED_INTEREST * amount
    if not amount > 0 or not (whole or got["liability"]):
        return None
    share = 1.0 if whole else DISPUTED_PAID
    return {"amount": amount, "share": share, "charge": share * amount, "basis": "liability" if got["liability"] else "unrecognized_benefits", "end": on["end"], "booked_not_paid": unpaid, "interest": got["interest"]}


def pension_charge(got, mc):
    """The deficit of pension and retiree plans (facts.pension_owed) taken off the value: what they owe beyond what is set aside for them, less the tax the payments save.
    A surplus is not added: it cannot be taken out. {"owed", "set_aside", "charge", "end"} or None, where it is under PENSION_LEAST of the market value."""
    owed = max(0.0, got["value"] - got["set_aside"]) if got else 0.0
    return {"owed": got["value"], "set_aside": got["set_aside"], "charge": owed * (1 - tracked.TAX_LEVEL), "end": got["end"]} if mc and mc > 0 and owed >= PENSION_LEAST * mc else None


REGULATED_BALANCES, REGULATED_PLANT = 0.05, 0.40      # shares of total assets


def regulated_utility(f, b, family):
    """Whether the company's debt is renewed at what utilities under rate regulation pay (tracked.SPREAD_LATER_REGULATED): the industry code, the margin, and the
    marks only regulated prices leave (facts.regulated_shares). The code alone took a gas exporter and a power producer for one (2027-01-02, found the same day);
    with the marks 24 of 24 utilities pass and none of 11 producers and exporters (check100_regulated_marks.py)."""
    s = f.get("_regulated") or {}
    return (family == "operating" and str(f.get("_sic") or "").strip() in map(str, tracked.REGULATED_SIC) and (b.get("op_margin0") or 0.0) >= tracked.REGULATED_MARGIN
            and (s.get("balances", 0.0) >= REGULATED_BALANCES or s.get("plant", 0.0) >= REGULATED_PLANT))


PENSION_LEAST = 0.01
OWNERS_GROWTH, OWNERS_DOMINANT = 0.025, 0.25


def outside_owners_charge(f, b, got, r, mc):
    """What the outside owners of subsidiaries hold beyond the worth of their share of the profit, which the value takes off already (2027-01-02, with Neon).
    Stakes they can sell back to the company are a debt of at least their filed balance: `charge`, or 0 under PENSION_LEAST of the market value. Ordinary stakes
    are not taken off at their balance; where all of it stands OWNERS_DOMINANT of the market value or more above the worth of their profit, the consolidated cash
    flows are in good part not the holders' and no value is given (`dominant`). {"redeemable", "ordinary", "worth", "charge", "dominant", "end"} or None."""
    got = got or {}
    put, rest = (got.get("redeemable") or {}).get("value") or 0.0, (got.get("ordinary") or {}).get("value")
    if rest is None:
        rest = _by_end(f, "nci_equity").get(b["fy0"]) or 0.0
    if not mc or not mc > 0 or not (put > 0 or rest > 0):
        return None
    worth = (b.get("k0_nci") or 0.0) * (1 - b["tau"]) / max(r - OWNERS_GROWTH, 0.02)
    over = max(0.0, put - worth)
    return {"redeemable": put, "ordinary": rest, "worth": worth, "charge": over if over >= PENSION_LEAST * mc else 0.0,
            "dominant": put + max(rest, 0.0) - worth >= OWNERS_DOMINANT * mc, "end": (got.get("redeemable") or {}).get("end") or b["fy0"]}


HELD_TO_REQUIRED = 1.86          # the capital health insurers hold over what their regulators require, 2025: 1.15, 1.48, 1.75, 1.86, 2.01, 2.04, 2.48; the middle one, where only the required one is filed


CLAIMS_LEAST = 0.05              # claims owed by a company without a regulated insurer (a physician group that takes the risk, a self-insured employer) count from this share of the market value on


def insurers_cash(got, excess, mc):
    """What of the cash counted as excess belongs to the insurers inside the company (facts.insurers_hold) and is not free: the claims owed, the policyholders' money and the capital
    they hold, less the long-term investments that back them first and are counted nowhere. Without a regulated insurer the claims alone, from CLAIMS_LEAST of the market value on.
    {..., "needed", "cash": the part that is counted cash, "grows": what must be there for a larger business, beside the claims and the premiums receivable already in working capital:
    the capital is held in premiums receivable too, and long-term reserves bring their own money (outside review 2026-12-30)}."""
    if not got or (got["capital"] is None and got["required"] is None and not (mc and got["claims"] >= CLAIMS_LEAST * mc)):
        return None
    how = "filed" if got["capital"] is not None else "required" if got["required"] is not None else "none"
    capital, there = {"filed": got["capital"], "required": HELD_TO_REQUIRED * (got["required"] or 0.0), "none": 0.0}[how], max(0.0, excess)
    needed = got["claims"] + got["policies"] + got["reserves"] + capital
    return dict(got, capital=capital, capital_from=how, needed=needed, cash=min(there, max(0.0, needed - got["invested"])),
                grows=min(max(0.0, needed - got["reserves"] - got["receivable"]), got["invested"] + there))


def adjust_base(b, cash, nonop_d=0.0, events=None):
    """(a copy of the base with the two adjustments, the record of them). cash = the checked cash_not_free record or None; nonop_d (G2, v3.8) = the
    base year's non-operating items other than interest less the amount the read holds (read_nonop: K_other_0 - K_recur; negative where the read
    holds more than the base year, a base-year gain masking a recurring cost). With N the cash that is not free and bill the base's bill rate,
    inputs.base built excess_cash = C, i_pre = C x bill, pt_ex = PT_0 - i_pre - NCI/(1 - tau), x0 = (pt_ex + A_0)(1 - tau), k0 = OI_0 - pt_ex. The
    earnings base before tax is higher by d = N x bill + nonop_d, so, OI_0 and every other part of the base being untouched:
        excess_cash' = C - N      (the desk adds it at face)       cash_interest_pretax' = i_pre - N x bill
        k0' = k0 - d              (k0_interest is not touched)     x0' = x0 + d (1 - tau)     m0' = x0' / R0
        w' = w + N / R0           (2026-11-27: inputs.base leaves ALL cash out of working capital because the desk adds it at face; cash that is not
                                   free is not added at face, so it is an operating asset and belongs in NWC_0. Without it a company that holds
                                   customers' money had the liability in NWC_0 and not the cash: w = -15.4 measured on one site stock, +0.53 with it)
    The insurers inside a company (2026-12-30, insurers_cash) work the same way without the read: N is their cash where that is more than the read names, and
    what backs them, the long-term investments too, grows with the revenue and stands in w' ("grows").
    which keeps the bridge exact: (OI_0 - k0' + A_0)(1 - tau) = x0'. ronic0 stays the filed base year's return (its tangible capital is not stored
    and is not rebuilt here), stamped. Raises DeskRefusal e0_not_positive when x0' is not above 0.
    events (WO_NC10a, from resolve_events; None = none, and then nothing below is done and the result is as v2's): applied on the same copy after the
    cash step, on the balance sheet only (excess cash and the share count; no flow of the base year moves):
        excess_cash'' = excess_cash' - acquisitions - buybacks - special distributions + shares issued + disposals
        shares' = the interim's outstanding count plus its dilution (interim_dilution), and replaces the base share count only where
        |shares' / shares - 1| > SHARES_REPLACE_TOL.
    The record of them is `capital_events` (before and after, each figure's source, the flags)."""
    n = cash["amount"] if cash is not None else 0.0
    ins = (b.get("capital") or {}).get("insurers")
    more = max(0.0, ins["cash"] - n) if ins else 0.0
    back = (n + more) * b["bill_rate"] if n + more else 0.0                 # a cash amount above 0 exists only where the base has a bill rate (excess_cash > 0)
    d = back + nonop_d
    a = dict(b, excess_cash=b["excess_cash"] - n, k0=b["k0"] - d, x0=b["x0"] + d * (1 - b["tau"]), cash_interest_pretax=b["cash_interest_pretax"] - back,
             w=b["w"] + max(n, ins["grows"] if ins else 0.0) / b["R0"])
    a["m0"] = a["x0"] / b["R0"]
    ce = apply_events(b, a, events) if events is not None else None
    held = capital_position(b, a, events)
    owed = {k: q for k in ("disputed_tax", "pension", "outside_owners", STILL_OWED) if (q := (b.get("capital") or {}).get(k))}       # claims on the value (disputed_tax_charge, pension_charge): after the net cash was held against the filed one
    if ins:
        owed["insurers"] = dict(ins, charge=more)
    a["excess_cash"] -= sum(q["charge"] for q in owed.values())
    moved = bought.apply(a, events, ((held or {}).get("debt_taken_over") or {}).get("debt_beyond_borrowing", 0.0)) if events is not None else None       # 2026-12-30: the write-offs that come with a business bought and go with one sold
    a["growth_from_deals"] = (events or {}).get("growth_from_deals")
    # a base year that lost money and was not refused for it (vrun.prepare(defer_e0=True)) is not refused here either: value_inputs takes the read's long-run
    # return from year 1. A base year with a filed pretax profit, whose X_0 is not positive only by the interest on cash code takes out, still is: the read's
    # cash_not_free is what returns that interest, and without it the held constant k0 is wrong.
    if not a["x0"] > 0 and (inputs.E0_DEFERRED not in b["stamps"] or inputs.E0_PRETAX_POSITIVE in b["stamps"]):
        raise desk.DeskRefusal("e0_not_positive", f"X_0 = {a['x0']:.6g} after the adjustments: no earnings base")
    stamps = (["cash_not_free_taken_out_of_excess_cash", "interest_on_cash_not_free_returned_to_the_earnings_base",
               "cash_not_free_counted_in_working_capital"] if cash is not None else []) \
        + (["non_operating_held_from_read"] if nonop_d else []) + (["ronic0_not_readjusted"] if cash is not None or nonop_d else []) + (ce["stamps"] if ce else [])
    return a, {"cash_not_free": cash, "nonop_taken_out": nonop_d, "excess_cash_before": b["excess_cash"], "excess_cash_after": a["excess_cash"],
               "k0_before": b["k0"], "k0_after": a["k0"], "k0_interest": b["k0_interest"], "x0_before": b["x0"], "x0_after": a["x0"],
               "w_before": b["w"], "w_after": a["w"],
               "cash_interest_returned": back, "capital_events": ce, "stamps": stamps, **({"capital_position": held} if held else {}), **({"bought": moved} if moved else {}), **owed}


SHARE_JUMP = 0.40          # operator's reviewer 2026-12-26: a count that moved by more than this needs a split, a sale of shares or a company paid for in shares


def jumped(ratio):
    """Whether a share count is more than SHARE_JUMP above, or as far below, the one it is held against."""
    return not 1 / (1 + SHARE_JUMP) <= ratio <= 1 + SHARE_JUMP


def interim_dilution(outstanding, q, base_year):
    """(shares to add to an interim's outstanding count, where from). The interim quarter's own diluted less basic weighted count (`q`,
    facts.capital_events) where the quarter made money and its basic count is on the outstanding count's scale (inputs.SHARES_YEAR_END_BAND); a
    loss quarter's diluted count leaves dilution out, so then, or where the filing gives none, the base year's (`base_year`, inputs.dilution0);
    neither filed: 0, said in the source."""
    lo, hi = inputs.SHARES_YEAR_END_BAND
    if q and lo <= outstanding / q["basic"] <= hi and not (q["net_income"] is not None and q["net_income"] <= 0):
        return max(0.0, q["diluted"] - q["basic"]), "from_interim_quarter"
    if base_year is not None:
        return base_year, "from_base_year"
    return 0.0, "not_filed_taken_as_0"


def apply_events(b, a, ev):
    """Applies the resolved capital events `ev` (resolve_events) to the adjusted copy `a` of the base `b`, in place; returns their record."""
    amt = {k: ev["figures"][k]["amount"] for k in EVENT_KEYS}
    net = -amt["acquisitions_paid"] - amt["buybacks_paid"] - amt["special_distributions"] + amt["shares_issued_proceeds"] + amt["disposals_received"]
    before = a["excess_cash"]
    a["excess_cash"] = before + net
    stamps, flags = list(ev["stamps"]), list(ev["flags"])
    sh = ev["shares_outstanding"]
    sh_rec = {"before": b["shares"], "interim": sh["amount"] if sh else None, "source": sh["source"] if sh else None, "replaced": False, "after": b["shares"]}
    count = None
    if sh is not None:                                         # 2026-12-22: an outstanding count is basic; the base count it replaces is diluted
        extra, how = interim_dilution(sh["amount"], ev.get("dilution"), b.get("dilution0"))
        count = sh["amount"] + extra
        sh_rec.update(dilution=extra, dilution_source=how, stock_for_companies=ev.get("stock_for_companies"))
    if count is not None and abs(count / b["shares"] - 1) > SHARES_REPLACE_TOL:
        use = True
        price = ev.get("price")
        if price is not None and price > 0:                    # what the events explain, at any price from half to double the price at T (the interim's range is not known to code)
            expl = sorted((amt["shares_issued_proceeds"] - amt["buybacks_paid"]) / (price * m) for m in (0.5, 2.0))
            slack, d = SHARES_REPLACE_TOL * b["shares"], count - b["shares"]
            sh_rec.update(change=d, explained_range=expl, price_used=price)
            if not expl[0] - slack <= d <= expl[1] + slack:
                flags.append(f"share_count_change_unexplained: shares {b['shares']:,.0f} to {count:,.0f} ({d:+,.0f}); issuing and buying back at "
                             f"{price:.2f} (half to double) explains {expl[0]:+,.0f} to {expl[1]:+,.0f}")
                # v3.1: a count only the read gives, moving more than the events explain, may sum classes of stock or mix shares and ADSs: not used
                use = sh["source"] != "read"
                if not use:
                    stamps.append("share_count_from_read_unexplained_base_count_kept")
        else:
            stamps.append("share_change_not_assessed_no_price")
        if use:
            a["shares"] = count
            if a.get("convertibles") and jumped(count / b["shares"]):                         # a split since moves the conversion price too, which the annual filing does not show
                a.pop("convertibles")
                stamps.append("convertible_notes_kept_as_debt_after_a_share_jump")
            elif a.get("convertibles") and sh_rec["dilution_source"] != "from_base_year":      # the interim's diluted count holds the shares that quarter counted
                a["convertibles"] = dict(a["convertibles"], in_count=(ev["dilution"].get("convertibles") or 0.0) if how == "from_interim_quarter" else 0.0)
            sh_rec.update(replaced=True, after=count)
            stamps.append("shares_from_latest_interim")
            if sh_rec["dilution_source"] == "not_filed_taken_as_0":
                stamps.append("interim_share_count_without_dilution_none_filed")
    gross = sum(abs(x) for x in amt.values())
    mc = ev.get("market_cap")
    if mc is not None and mc > 0 and gross >= EVENTS_MATERIAL * mc:
        flags.append(f"capital_events_over_5pct_of_market_cap: events sum to {gross:,.0f}, {gross / mc:.1%} of the market cap {mc:,.0f}")
    deals = max(amt["acquisitions_paid"] + (ev.get("stock_for_companies") or 0.0), amt["disposals_received"])
    if mc is not None and mc > 0 and deals >= EVENTS_MATERIAL * mc and not ev.get("asked_growth_from_deals"):       # a read from before 2026-12-30: working capital is taken on all its growth
        stamps.append("growth_from_deals_not_given")
    return {"interim_end": ev["interim_end"], "figures": ev["figures"], "net_effect_on_excess_cash": net, "gross_events": gross, "market_cap": mc,
            "excess_cash_before": before, "excess_cash_after": a["excess_cash"], "shares": sh_rec, "flags": flags, "stamps": stamps}


CASH_SMALL = .05          # cash_left_out: of the market value


def cash_left_out(b):
    """Whether a cash_not_free that failed its check a second time may simply be left out: all the cash counted, the most it could move, is at most CASH_SMALL of the market value (the amount
    named is not taken for it: its number is what failed). Three companies had no value at all for such an item, one of them for 0.5% of its market value (2026-12-29)."""
    cap = (b.get("capital") or {}).get("market_cap")
    return bool(cap) and b["excess_cash"] <= CASH_SMALL * cap


def read_adjustments(obj, b, texts, events=None, *, r=None, inp=None, price=None, attempt=1):
    """(problems, the adjusted base, its record, the checked cash, the held non-operating change nonop_d): the quotes and digits of cash_not_free
    checked, the cash above 0 and at most the cash counted as excess; non_operating_recurring checked by read_nonop (G2, where the base carries
    nonop_profile; else it holds the base year); the adjusted earnings base above 0. The record carries read_nonop's under "non_operating"."""
    problems, cash, nonop_d, nrec, left_out = [], None, 0.0, None, None
    if obj["cash_not_free"] is not None:
        pr, cash = _checked_item(obj["cash_not_free"], "cash_not_free", texts)
        problems += pr
        hit = restricted_outside_match(cash["amount"], b.get("cash_detail")) if cash is not None and cash["amount"] > 0 else None       # G1
        if hit:
            problems.append(f"cash_not_free {cash['amount']:,.0f} is the {hit[0]} ({hit[1]:,.0f}): that cash is reported outside the line counted as excess, "
                            "so code already leaves it out; name only cash inside the counted line, or null")
        elif cash is not None and not 0 < cash["amount"] <= b["excess_cash"]:
            problems.append(f"cash_not_free {cash['amount']:,.0f} is not above 0 and at most the cash and short-term investments counted as excess ({b['excess_cash']:,.0f})")
        elif cash is not None and (b.get("cash_detail") or {}).get("restricted_outside") and \
                "restricted cash" in (cash["what"] + " " + " ".join(q["quote"] for q in cash["quotes"])).lower():
            # G1 (outside review 2026-12-19): part of the restricted cash already outside the counted line, named again, is not caught by the exact match
            if attempt == 1:
                problems.append(f"cash_not_free {cash['amount']:,.0f} is described as restricted cash, and the company's restricted cash "
                                f"({b['cash_detail']['restricted_outside']:,.0f}) is already outside the line counted as excess: confirm with a quote that this "
                                "amount sits INSIDE the counted cash (a minimum balance the company states, cash held for customers), or null")
            else:
                cash = dict(cash, near_restricted=True)
        if problems and attempt > 1 and cash_left_out(b):
            left_out, problems, cash = problems[0], [], None
    if b.get("nonop_profile") and not problems:
        def vf(k):                                                       # the run valued with k held, at the read's own inputs (None: the base year)
            try:
                kk = b["nonop_profile"]["k_other0"] if k is None else k
                return value_inputs(adjust_base(b, cash, b["nonop_profile"]["k_other0"] - kk, events)[0], r, inp)[0]
            except (KeyError, TypeError, ValueError, ArithmeticError, AssertionError, desk.DeskRefusal):
                return None
        pr, nonop_d, nrec = read_nonop(obj.get("non_operating_recurring"), b, texts, vf, price, attempt)
        problems += pr
    if problems:
        return problems, b, None, None, 0.0
    try:
        a, adj = adjust_base(b, cash, nonop_d, events)
    except desk.DeskRefusal as e:
        return [f"the adjustments leave no earnings base: {e}"], b, None, None, 0.0
    if nrec is not None:
        try:                                                             # how the value moves with the held amount: the seeds' disagreement on it (combine_runs)
            step = max(abs(nrec["k_recur"]) * 0.01, 1e5)
            v0 = value_inputs(a, r, inp)[0]
            up, dn = value_inputs(dict(a, k0=a["k0"] + step), r, inp)[0], value_inputs(dict(a, k0=a["k0"] - step), r, inp)[0]
            nrec["value_slope"] = (up - dn) / (2 * step)
            nrec["value_affine"] = abs((up - v0) - (v0 - dn)) <= 0.01 * max(abs(up - v0), 1e-12)
        except (KeyError, TypeError, ValueError, ArithmeticError, AssertionError, desk.DeskRefusal):
            nrec["value_slope"] = None
    adj["non_operating"] = nrec
    if left_out:
        adj["cash_not_free_left_out"] = left_out
    return [], a, adj, cash, nonop_d


def _found_quote(q, texts):
    """The {id, quote} `q` when its quote is found word for word in the item it cites, else None."""
    if isinstance(q, dict) and isinstance(q.get("id"), str) and isinstance(q.get("quote"), str) and q["id"] in texts \
            and contract.quote_found(q["quote"], [texts[q["id"]]]):
        return {"id": q["id"], "quote": q["quote"]}
    return None


def read_nonop(nr, b, texts, vf, price, attempt):
    """G2 (v3.8): (problems, nonop_d = K_other_0 - K_recur, record). `nr` the read's non_operating_recurring; `vf(k)` the run valued at the read's own
    inputs with k held; the record's checks (b["nonop_profile"]) decide whether the history is flagged. Rules (refusals go to the one repair turn):
    null: the base year, refused where the history is flagged. zero: 0; a material zero needs base_year_explanation_quote; a zero of items filed
    with the same sign every year, where even the smallest year is material, needs that quote to say the business or contract ended or was sold.
    historical_anchor: base_year refused on a spike, any anchor refused on a swinging series; median_5y is the filed median. itemized: each item's
    quote found and carrying its number; a transient term in its label or quote, an amount equal to a transient tagged line, or the interest or
    minority share again, refused; the sum outside [min(0, lowest), max(0, highest)] refused unless base_year_explanation_quote is given (then
    flagged); the sum far from the earlier years (_spike_far, material) refused once, flagged at the second attempt; on a swinging series a sum
    within NONOP_NEAR_K0 of the base year with no item matched to a recurring tagged line refused. v3.8.1: a history of 3+ years with no check tripped
    holds the base year whatever the answer (recorded as unused_answer); a shorter one keeps the read's answer, checked; at the second attempt
    a refused answer falls back to _nonop_fallback."""
    pf, h = b["nonop_profile"], b["nonop"]
    series, k0, e0 = list(h["history"].values()), pf["k_other0"], b["fy0"]
    prior, flags, problems, items, L = series[:-1], [], [], [], "non_operating_recurring"
    which = ", ".join(t for t, on in (("a one-year spike", pf["spike"]), ("a series swinging around zero", pf["flips"]), ("an amount the current year no longer shows", pf.get("stopped")),
                                      ("a heavy amount without a figure of the current year", pf.get("asked"))) if on)
    beyond = lambda k: pf.get("stopped") and abs(k) > abs(pf["left"]) and k * k0 > 0 and _material(nonop_impact(vf, price, k, pf["left"]))      # noqa: E731  more than still comes in
    if pf["short"]:
        flags.append("short_non_operating_history")
    op = pf.get("op") or {}
    if op.get("tripped"):
        flags.append(f"operating_income_above_gross_less_sga: {op['excess0']:,.0f} in the base year, material in {op['n_material']} of {op['n_years']} years"
                     + ("; likely recurring costs below operating income" if op["leak"] else "; base year only" if op["base_only"] else ""))
    if not pf["flagged"] and (nr is None or len(prior) >= 2):   # trial 2026-12-20: a history tested with no check tripped holds the base year
        return [], 0.0, {"mode": "base_year_default", "k_recur": k0, "k_other0": k0, "items": [], "flags": flags, "profile": pf,   # whatever the read
                         "unused_answer": None if nr is None else nr.get("mode")}                                                 # answers (it split seeds)
    if nr is None:
        p = [f"{L} is null, but the FILED RECORD's checks on the non-operating history tripped ({which}): choose zero, itemized or historical_anchor"]
        return ([], *_nonop_fallback(pf, flags, p)) if attempt >= 2 else (p, 0.0, None)
    mode, eq = nr["mode"], None
    if nr.get("base_year_explanation_quote") is not None:
        eq = _found_quote(nr["base_year_explanation_quote"], texts)
        if eq is None:
            problems.append(f"{L}.base_year_explanation_quote is not found word for word in the item it cites")
    if mode == "zero":
        k = 0.0
        if op.get("leak"):                                           # operator 2026-12-20: recurring operating costs below a leaky operating-income tag
            problems.append(f"{L}: zero is refused: the filed operating income exceeds gross profit less SG&A in {op['n_material']} of {op['n_years']} "
                            "years and these items are " + ("a net cost in most years" if op.get("k_cost") else "a base-year net cost offsetting that excess") +
                            ", so they likely hold recurring operating costs; itemize what recurs "
                            "or anchor to the filed history")
        if _material(nonop_impact(vf, price, k0, 0.0)):
            if nr.get("base_year_explanation_quote") is None:
                problems.append(f"{L}: zero moves the value materially (the base year holds {k0:,.0f}); give base_year_explanation_quote")
            flags.append(f"non_operating_material_zeroed: {k0:,.0f}")
        if pf["same_sign"] and _material(nonop_impact(vf, price, min(series, key=abs), 0.0)) and \
                not (eq and any(t in eq["quote"].lower() for t in NONOP_ENDED_TERMS)):
            problems.append(f"{L}: zero for items filed with the same sign in every year ({', '.join(f'{x:,.0f}' for x in series)}) needs a "
                            "base_year_explanation_quote saying the business or contract behind them ended or was sold")
    elif mode == "historical_anchor":
        k = k0 if nr["anchor"] == "base_year" else statistics.median(series)
        if nr["anchor"] == "base_year" and pf["spike"]:
            problems.append(f"{L}: anchor base_year holds a one-year spike ({k0:,.0f} against an earlier median of {pf['median_prior']:,.0f}); "
                            "choose median_5y, zero or itemized")
        if beyond(k):
            problems.append(f"{L}: the {'base year' if nr['anchor'] == 'base_year' else 'five-year median'} ({k:,.0f}) is far more than the current year shows ({pf['now']['run']:,.0f} at a yearly rate); "
                            "itemize what still recurs, or choose zero")
        if pf["flips"]:
            problems.append(f"{L}: the history swings around zero ({pf['sign_changes']} changes of sign), so no filed figure is a lasting amount; "
                            + ("choose itemized" if op.get("leak") else "choose zero or itemized"))
    else:
        lines0 = {c: v.get(e0) for c, v in h["lines"].items() if v.get(e0)}
        held = [x for x in (b.get("k0_interest"), b.get("k0_floor_plan"), b.get("k0_nci")) if x]
        recurring_tag = False
        for i, it in enumerate(nr["items"]):
            lab = f"{L}.items[{i}]"
            pr, rec = _checked_item(dict(it, what=it["label"]), lab, texts)
            problems += pr
            if rec is None:
                continue
            amt, text = rec["amount"], (it["label"] + " " + " ".join(q["quote"] for q in rec["quotes"])).lower()
            hit = next((t for t in NONOP_TRANSIENT_TERMS if t in text), None)
            if hit:
                problems.append(f"{lab} reads as a one-off ('{hit}'): list only items that recur every year")
            tag = next((c for c, v in lines0.items() if abs(amt - abs(v)) <= NONOP_TAG_TOL * abs(v)), None)
            if tag and inputs.NONOP_LINES[tag][1] == "transient":
                problems.append(f"{lab} equals the base year's {inputs.NONOP_LINES[tag][0]} as tagged, a one-off line: leave it out")
            elif tag and inputs.NONOP_LINES[tag][1] == "recurring":
                recurring_tag = True
                rec["tag"] = tag
            if any(abs(amt - x) <= NONOP_INTEREST_TOL * abs(x) for x in held) and any(w in text for w in ("interest", "noncontrolling", "minority")):
                problems.append(f"{lab} is the interest or the minority share code already holds: leave it out")
            items.append(dict(rec, category=it["category"], sign=it["sign"]))
        k = sum(x["amount"] if x["sign"] == "cost" else -x["amount"] for x in items)
        lo, hi = min(0.0, min(series)), max(0.0, max(series))
        if not lo <= k <= hi:
            if nr.get("base_year_explanation_quote") is None:
                problems.append(f"{L}: the itemized amount {k:,.0f} is outside the filed years' range [{lo:,.0f}, {hi:,.0f}]; give base_year_explanation_quote "
                                "naming the base-year one-off that hides the recurring amount, or correct the items")
            else:
                flags.append(f"non_operating_outside_history: {k:,.0f} against [{lo:,.0f}, {hi:,.0f}]")
        if pf["median_prior"] is not None and _spike_far(prior, k) and _material(nonop_impact(vf, price, k, pf["median_prior"])):
            if attempt == 1:
                problems.append(f"{L}: the itemized amount {k:,.0f} is near a one-year spike, far from the earlier years' median {pf['median_prior']:,.0f}; "
                                "confirm every item recurs (not an impairment, a disposal or a market swing) and quote why the amount rose for good")
            else:
                flags.append(f"non_operating_above_history_trend: {k:,.0f} against an earlier median of {pf['median_prior']:,.0f}")
        if beyond(k):
            if attempt == 1:
                problems.append(f"{L}: the itemized amount {k:,.0f} is far more than the current year shows ({pf['now']['run']:,.0f} at a yearly rate); leave out what has ended or was a one-off, "
                                "or quote why it comes back")
            else:
                flags.append(f"non_operating_above_the_current_year: {k:,.0f} against {pf['now']['run']:,.0f}")
        if pf["flips"] and abs(k - k0) <= NONOP_NEAR_K0 * abs(k0) and not recurring_tag:
            problems.append(f"{L}: the itemized amount {k:,.0f} reproduces the swinging base year ({k0:,.0f}) with no item matched to a recurring tagged "
                            "line; list only the recurring streams")
    if problems:
        return ([], *_nonop_fallback(pf, flags, problems)) if attempt >= 2 else (problems, 0.0, None)
    return [], k0 - k, {"mode": mode, "anchor": nr.get("anchor"), "k_recur": k, "k_other0": k0, "items": items, "explanation": eq,
                        "rationale": nr["rationale"].strip(), "flags": flags, "profile": pf}


def nonop_code_figure(pf):
    """(k, rule): code's own non-operating amount for a history: 0 on a series swinging around zero, the earlier years' median on a spike, else the
    base year. Used where the read's answer is refused at the last attempt (_nonop_fallback) and where the two runs' answers split (nonop_tiebreak)."""
    leak = (pf.get("op") or {}).get("leak")              # 2026-12-20: never 0 where the items likely hold recurring operating costs
    return ((0.0, "zero: the series swings around zero") if pf["flips"] and not leak else
            (pf["median_prior"], "the earlier years' median") if pf["spike"] or (pf["flips"] and leak) else
            (pf["left"], "what the current year still shows of the base year") if pf.get("stopped") else
            (pf["k_other0"], "the base year: no check says otherwise" if pf.get("asked") else "the base year: the history is too short to test"))


def _nonop_fallback(pf, flags, problems):
    """G2 (trial 2026-12-20): (nonop_d, record) for a flagged history whose answer is still refused at the second attempt. Code holds its own figure,
    flagged, so one refused field never voids the valuation: 0 on a series swinging around zero, the earlier years' median on a spike, the base
    year on a history too short to test (where the read may answer although nothing is flagged)."""
    k0 = pf["k_other0"]
    k, rule = nonop_code_figure(pf)
    return k0 - k, {"mode": "fallback", "anchor": None, "k_recur": k, "k_other0": k0, "items": [], "explanation": None, "rationale": "", "profile": pf,
                    "refused": problems, "flags": flags + [f"non_operating_fallback_after_refusal: held {k:,.0f} ({rule}); the read's answer was refused at the last attempt"]}


# ---------------------------------------------------------------- the capital events since the base year (WO_NC10a)
def interim_in_packet(packet, fy0):
    """The newest period end (YYYY-MM-DD) of an interim report in the packet dated after the base year `fy0`: a 10-Q item (statements or sections) or a
    six_k_interim item. None where the packet holds none."""
    ends = [e.get("period") for e in packet.get("evidence") or []
            if (e.get("kind") == "six_k_interim" or e.get("form") in INTERIM_FORMS) and _valid_date(e.get("period")) and e["period"] > fy0]
    return max(ends, default=None)


def interim_cash_flow_in_packet(packet, fy0):
    """Whether an interim report in the packet dated after `fy0` holds a cash-flow statement (its investing-activities section)."""
    return any((e.get("kind") == "six_k_interim" or e.get("form") in INTERIM_FORMS) and _valid_date(e.get("period")) and e["period"] > fy0
               and "investing activities" in (e.get("text") or "").lower() for e in packet.get("evidence") or [])


def packet_price(packet):
    """The price at T in the packet's screener row (`price: x`), or None. Used only to size what issuing and buying back shares explains."""
    for e in packet.get("evidence") or []:
        if e.get("kind") == "screener_row":
            m = re.search(r"^price:\s*([0-9]+(?:\.[0-9]+)?)\s*$", e.get("text") or "", re.M)
            if m:
                return float(m.group(1))
    return None


def filed_price(ticker, price, market_cap, shares, *, online):
    """What one FILED share costs (2026-12-31): the quoted price times the quoted shares one filed share is (an ADS of several or of a part of one, a split since the filing), by the
    rule that turns the values into the quoted unit (qwen_site.shares_per_filed). Every value here is per filed share: beside the price of an ADS of 25 shares an item worth a fifth
    of the company looked like 1% of it."""
    if not price or not market_cap or not shares:
        return price
    import qwen_site
    ratio = market_cap / price / shares
    units = distributions.split_units(ticker, online=online)[0] if abs(ratio - 1) > qwen_site.UNIT_GAP else None
    return price * qwen_site.shares_per_filed(ratio, units or ())


def code_capital_events(cik, T, fy0, root=None, online=False):
    """facts.capital_events on the stored companyfacts and submissions (the files prepare() already read); {"found": False, "absent": why} where they are not stored.
    Where the cover gives the count by class of stock, which companyfacts leaves out, the filing's own document adds it up (ix_figures.cover_shares, 2027-01-02:
    27 US companies kept the base count although the buybacks since were taken off their cash)."""
    try:
        cf, subs, _ = facts.fetch(cik, T, online=False, root=root)
    except sec_store.StoreError as e:
        return {"fy0": fy0, "found": False, "absent": f"companyfacts_not_stored: {type(e).__name__}"}
    ev = facts.capital_events(cf, T, fy0, subs)
    if ev["found"] and ev["shares_outstanding"] is None:
        got = ix_figures.interim_cover(cik, subs, ev["accn"], ev["end"], online=online, root=root)
        if got:
            ev = dict(ev, shares_absent=None, shares_outstanding={"value": got["value"], "tag": f"ix:dei:EntityCommonStockSharesOutstanding ({got['classes']} classes)", "accn": ev["accn"],
                                                                  "end": ev["end"], "form": ev["form"], "filed": ev["filed"]})
    return dict(ev, disputed_tax=facts.disputed_tax(cf, T, subs), pension=facts.pension_owed(cf, T, subs), outside_owners=facts.outside_owners(cf, T, subs), still_owed=facts.still_owed(cf, T, fy0, subs),
                insurers=facts.insurers_hold(cf, T, fy0, subs, lambda: ix_figures.insurers_capital(cik, subs, T, fy0, root=root)))


def read_events(obj, b, texts, interim, xbrl=False):
    """(problems, the checked reading or None). `interim` = interim_in_packet. A reply with no since_base_year (or null) where the packet holds an
    interim report dated after the base year is a problem (one repair turn); each figure is checked as an item is (quote found word for word, its digits in a
    found quote) and must be above 0; interim_date must fall after the base year."""
    sby = obj.get("since_base_year")
    if sby is None:
        if interim:
            return [f"since_base_year is null, but the evidence holds an interim report for the period ended {interim}, after the base year ended {b['fy0']}: "
                    "give it from that report (null only for a single figure the filings do not state)"], None
        return [], None
    problems, figs, dropped = [], {}, []
    if sby["interim_date"] <= b["fy0"]:
        problems.append(f"since_base_year.interim_date {sby['interim_date']} is not after the base year's end {b['fy0']}")
    for k in SINCE_KEYS:
        if sby.get(k) is None:
            continue
        pr, rec = _checked_item(dict(sby[k], what=k), f"since_base_year.{k}", texts, sums=k in SUM_KEYS)
        if pr and xbrl:                       # v3.1: where the 10-Q's XBRL is there the read's figure is a cross-check: one that fails its check is dropped, not a repair
            dropped.append(k)
            continue
        problems += pr
        if rec is not None:
            figs[k] = rec
    if problems:
        return problems, None
    return [], {"interim_date": sby["interim_date"], "growth_from_deals": sby.get("growth_from_deals"), "asked_growth_from_deals": "growth_from_deals" in sby, "figures": {k: v for k, v in figs.items() if k != "shares_outstanding"}, "shares_outstanding": figs.get("shares_outstanding"),
                "dropped": dropped}


def _differs(code, read):
    return abs(read - code) > EVENT_DIFF_TOL * abs(code)


def resolve_events(code, read, market_cap=None, price=None):
    """The capital events to apply, or None where there are none to apply (no 10-Q of year 1 in the filed data and no interim reading: the value is as v2's).
    Per figure: the filed XBRL figure where code has it; else the read's checked figure; else 0 with the stamp `<event>_not_filed_taken_as_0`. Where both
    give one and differ by over EVENT_DIFF_TOL, it is flagged, and the read's checked figure is used when it is the LARGER (v3.1): each XBRL concept is
    narrower than the cash line it stands for (a business-combination tag at 0 while the statement prints "consideration for asset acquisitions"), and the
    read's figure is a single printed line whose digits were found in the filing. A smaller read figure leaves code's. The share count the same way. {"interim_end", "figures": {event: {"amount",
    "source": xbrl|read|none, ...}}, "shares_outstanding": {"amount", "source", ...} or None, "stamps", "flags", "market_cap", "price"}."""
    found = bool(code and code.get("found"))
    if not found and read is None:
        return None
    figs, stamps, flags = {}, [f"{k}_read_figure_failed_its_check_dropped" for k in (read or {}).get("dropped") or []], []
    for k in EVENT_KEYS:
        c = (code.get("events") or {}).get(k) if found else None
        r = (read["figures"] if read else {}).get(k)
        if c is not None:
            fig = {"amount": c["value"], "source": "xbrl", "tag": c["tag"], "accn": c["accn"], "start": c["start"], "end": c["end"], "form": c["form"], "filed": c["filed"]}
            if c.get("stamp"):
                stamps.append(f"{k}: {c['stamp']}")
            if r is not None:
                fig["read_amount"] = r["amount"]
                if _differs(c["value"], r["amount"]):
                    flags.append(f"capital_event_read_differs_from_xbrl: {k} xbrl {c['value']:,.0f}, read {r['amount']:,.0f}")
                    if r["amount"] > c["value"]:
                        fig = {"amount": r["amount"], "source": "read", "quotes": r["quotes"], "printed": r["printed"], "scale": r["scale"],
                               "xbrl_amount": c["value"], "xbrl_tag": c["tag"], "read_above_xbrl": True, **({"parts": r["parts"]} if r.get("parts") else {})}
        elif r is not None:
            fig = {"amount": r["amount"], "source": "read", "quotes": r["quotes"], "printed": r["printed"], "scale": r["scale"], **({"parts": r["parts"]} if r.get("parts") else {})}
        else:
            fig = {"amount": 0.0, "source": "none"}
            stamps.append(f"{k}_not_filed_taken_as_0")
        figs[k] = fig
    cs, rs = (code.get("shares_outstanding") if found else None), (read or {}).get("shares_outstanding")
    if found and cs is None and "classes of stock" in (code.get("shares_absent") or ""):
        rs = None                             # v3.1: one count per class on the cover page; a read's single figure would mix them with the base count's class
        stamps.append("shares_multi_class_base_count_kept")
    sh = None
    if cs is not None:
        sh = {"amount": cs["value"], "source": "xbrl", "tag": cs["tag"], "accn": cs["accn"], "end": cs["end"]}
        if rs is not None:
            sh["read_amount"] = rs["amount"]
            if _differs(cs["value"], rs["amount"]):
                flags.append(f"capital_event_read_differs_from_xbrl: shares_outstanding xbrl {cs['value']:,.0f}, read {rs['amount']:,.0f}")
    elif rs is not None:
        sh = {"amount": rs["amount"], "source": "read", "quotes": rs["quotes"], "printed": rs["printed"], "scale": rs["scale"]}
    if sh is None:
        stamps.append("shares_outstanding_at_interim_not_found_base_count_kept")
    interim_end = code["end"] if found else read["interim_date"]
    if found and read is not None and read["interim_date"] != code["end"]:
        flags.append(f"capital_event_interim_date_differs: xbrl {code['end']}, read {read['interim_date']}")
    return {"interim_end": interim_end, "figures": figs, "shares_outstanding": sh, "stamps": stamps, "flags": flags, "market_cap": market_cap, "price": price,
            "dilution": code.get("dilution") if found else None, "stock_for_companies": code.get("stock_for_companies") if found else None,
            "assets": code.get("assets") if found else None, "growth_from_deals": (read or {}).get("growth_from_deals"),
            "asked_growth_from_deals": (read or {}).get("asked_growth_from_deals", False)}


# ---------------------------------------------------------------- the numeric route
def convertible_terms(f, b, shares_scale=1.0):
    """{"notes": ix_figures.convertible_notes, "in_count": the shares of convertible notes the base year's diluted count already holds}, or None where the
    annual filing shows no such note owed (2026-12-26)."""
    notes = f.get("_convertibles")
    held = (_by_end(f, "shares_of_convertibles").get(b["fy0"]) or 0.0) * shares_scale
    return {"notes": notes, "in_count": min(held, 0.5 * b["shares"])} if notes else None


def as_converted(b, out):
    """`out` (value per share, desk result) with each convertible note counted once: as debt while the value a share is under its conversion price, as
    shares above it. The desk takes the notes off as debt, and a diluted count may hold their shares as well (US filers count them whatever the price),
    so those shares come out first. A holder who converts gives up the principal for new shares; bought calls (`cap`) hand the new shares back up to their price."""
    c, (v, d) = b.get("convertibles"), out
    if not c or not v > 0:
        return out
    S = b["shares"] - c["in_count"]
    E, turned = v * b["shares"], []
    for n in c["notes"]:
        X, F, cap = n["conversion_price"], n["principal"], n["cap"]
        if E / S <= X:
            continue
        new = F / X
        w = (E + F) / (S + new) if cap is None else (E + F + new * (cap - X)) / (S + new) if E / S > cap else E / S           # under the cap the calls hand every new share back
        E, S = w * (S + new), S + new
        turned.append(n["name"])
    return E / S, dict(d, value_per_share=E / S, value_with_notes_as_debt=v, shares_as_converted=S, converted=turned)


def converted_flag(b, v):
    """The line on the verdict where the notes are valued as shares at the read's own value, else nothing."""
    if not (v or {}).get("converted"):
        return []
    at = ", ".join(f"{n['conversion_price']:.2f}" for n in b["convertibles"]["notes"] if n["name"] in v["converted"])
    return [f"convertible_notes_counted_as_shares: conversion at {at}; {v['shares_as_converted']:,.0f} shares; the value a share with them as debt {v['value_with_notes_as_debt']:.2f}"]


def value_inputs(b, r, inp):
    """(value per share, desk result): desk_value on the base with its cash netted against its debt (net_cash). Cash is worth its face at most: where
    the interest it saves is worth more than the cash itself (a dear loan, or a debt whose filed tags hold only part of it beside the whole interest: two
    of 169 names gained over a third, 2026-12-23), the cash is kept at face and the interest is charged whole, at the same rate."""
    n, rate = net_cash(b, r)
    out = desk_value(n, rate, inp)
    if n is not b and n["k0"] != b["k0"]:
        whole = desk_value(b, rate, inp)
        out = whole if whole[0] < out[0] else out
    return as_converted(b, out)


def bought_revenue(b, rev):
    """The revenue of years 1 to 5 that came with businesses bought (below 0: went with those sold), from the read's growth_from_deals. Its working capital was in
    the price, so the growth it brings takes none (2026-12-30)."""
    g = b.get("growth_from_deals") or (0.0, 0.0)
    return [g[0] * rev[0], g[1] * rev[1], 0.0, 0.0, 0.0]


def desk_value(b, r, inp):
    """(value per share, desk result) from numeric inputs, through tracked.value on the pinned base. Raises desk.DeskRefusal; AssertionError when V1
    (tracked.recompute) disagrees. `tau_long` and `capital` are on every base value() prepares; without them the tax rate and the cost of debt stay."""
    rev = [float(b["R0"])]
    for g in inp["rev_growth"]:
        rev.append(rev[-1] * (1 + float(g)))
    if b.get("k0") is None:
        raise desk.DeskRefusal("bridge_unavailable", "no bridge constant: operating income or pretax income for the base year is not filed")
    cap, ron = b.get("capital") or {}, float(inp["return_on_new_investment_long_run"])
    interest, nci = b.get("k0_interest") or 0.0, (b.get("k0_nci") or 0.0) + (b.get("k0_floor_plan") or 0.0)      # both grow with revenue
    # DA1: a negative pooled ratio is a data fault (stamped da_pooled_ratio_negative), never a negative depreciation
    d = {"revenue": rev, "op_margin": [float(m) for m in inp["op_margin"]], "op_margin_long": float(inp["long_run_op_margin"]),
         "capex": [float(inp["capex_to_revenue"]) * R for R in rev[1:]], "d_ratio": max(0.0, b["d_ratio"]), "ppe": b.get("ppe"), "short_lived": b.get("short_lived"), "w": b["w"], "p_ratio": b["p_ratio"], "rou_ratio": b["rou_ratio"],
         "amort_schedule": b["amort_schedule"], "amort_thereafter": b["amort_thereafter"], "amort_no_saving": b.get("amort_no_saving", 0.0), "bought_revenue": bought_revenue(b, rev), "other": b["k0"] - interest - nci, "nci": nci / b["R0"], "interest0": interest * b.get("debt_end_to_average", 1.0),
         "kd": b["kd"], "delta": b["delta"], "tau": b["tau"], "tau_long": b.get("tau_long", b["tau"]), "rf": cap.get("rf"), "country_debt": cap.get("country_debt", 0.0), "em_borrower": cap.get("em_borrower", False), "regulated": cap.get("regulated", False), "treasury_sold": cap.get("treasury_sold"), "baa": cap.get("baa"),
         "r": float(r), "g_T": float(inp["terminal_growth"]), "F": int(inp["fade_years"]),
         "ronic0": ron if inputs.E0_DEFERRED in b["stamps"] else b["ronic0"],      # no base-year return to start from: the read's long-run return throughout
         "ronic_T": ron, "shares": b["shares"], "excess_cash": b["excess_cash"], "stub_days": b["stub_days"], "real_estate": bool(b.get("real_estate")), "mid_year": bool(b.get("mid_year"))}
    v = tracked.value(d)
    tracked.recompute(d, v)
    return v["value_per_share"], v


RANGE_NAMES = ("rev_growth", "op_margin", "long_run_op_margin", "rev_growth_y3")


def tax_path(f, b, family):
    """The base with the tax rate it moves to (tracked.tax_long) and the record of it, from the filed yearly rates."""
    own = family == "real_estate" or (str(f.get("_sic") or "").strip().isdigit() and int(str(f["_sic"]).strip()) in tracked.TONNAGE_SIC)
    to, rec = tracked.tax_long(b["tau"], *(_by_end(f, k) for k in ("revenue", "pretax_income", "tax_provision")), b["fy0"], own_law=own)
    return dict(b, tau_long=to, tax_path=rec)


def range_key(f, b, family):
    """What the similar cases are chosen by (ranges.key_of): the filed operating margins of the last five years, and how much of year 1 is filed."""
    rev, oi = _by_end(f, "revenue"), _by_end(f, "operating_income")
    ends = [e for e in sorted(set(rev) & set(oi)) if e <= b["fy0"] and rev[e] > 0]
    return ranges.key_of(family, [oi[e] / rev[e] for e in ends if int(b["fy0"][:4]) - int(e[:4]) < 5], (b.get("ytd") or {}).get("quarter"), b["R0"])


def values(b, r, inp, rng):
    """({base, bear, bull: value per share}, [what the desk could not value], the base's desk result, its "distribution" the values of the similar cases)."""
    return range_values(value_inputs, RANGE_NAMES, b, r, inp, rng)


def range_values(value_of, names, b, r, inp, rng):
    """values() of both routes: base = the read's own inputs; bear and bull = the values with 1 similar case in 4 below and above (ranges.spread)."""
    try:
        base, v = value_of(b, r, inp)
    except (desk.DeskRefusal, ArithmeticError) as e:
        return {}, [f"the desk could not value the base inputs: {e}"], None
    if base < 0:                                                         # v4.9: a share is never worth less than nothing; the similar cases stop at 0 as well
        base, v = 0.0, dict(v, value_before_floor=base)

    def one(j):
        try:
            return value_of(b, r, j)[0]
        except (desk.DeskRefusal, ArithmeticError):
            return None
    dist = ranges.spread(one, inp, rng, b["range_key"], names, r)
    if dist is None:
        return {"base": base}, ["the desk could not value half of the similar cases (bear, bull)"], v
    return {"base": base, "bear": dist.pop("low"), "bull": dist.pop("high")}, [], dict(v, distribution=dist)


def old_defaults(b, bar, r):
    """(value per share, how) at the code's old defaults: the record-neutral reply of the menu method. Code only; never loses a valuation."""
    try:
        return checks._neutral_op(b, bar, r)
    except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError, OverflowError, AssertionError, desk.DeskRefusal) as e:
        return None, f"unavailable: {type(e).__name__}: {e}"


def surfaced_stamps(b):
    """WO_UV2: the stamps of the base `b` that the flags of a run repeat (SURFACED_STAMPS, SURFACED_PREFIXES), in the base's order."""
    return [s for s in b["stamps"] if s in SURFACED_STAMPS or s.startswith(SURFACED_PREFIXES)]


def flags_of(obj, b, rec, verified, vals):
    """The stamps of one run: flags and annotations, never a clamp or a gate."""
    inp, out = obj["inputs"], []
    for series, rows, label in ((rec["margins"], [(f"op_margin.y{t}", x) for t, x in enumerate(inp["op_margin"], 1)] + [("long_run_op_margin", inp["long_run_op_margin"])], "margin"),
                                (rec["growths"], [(f"rev_growth.y{t}", x) for t, x in enumerate(inp["rev_growth"], 1)], "growth")):
        if series:
            lo, hi = min(series.values()), max(series.values())
            out += [f"{label}_outside_filed_record: {k} {x:.4f} (filed {lo:.4f} to {hi:.4f})" for k, x in rows if not lo <= x <= hi]
    if inp["return_on_new_investment_long_run"] > b["ronic0"]:
        out.append(f"return_above_base_year: long-run {inp['return_on_new_investment_long_run']:.4f} against the base year's {b['ronic0']:.4f}")
    if obj["situation"]["base_year_representative"] == "no":
        out.append("base_year_not_representative")
    out += [f"{k}_no: {obj['situation'][k]['why'].strip()}" for k in SITUATION_FLAGS if obj["situation"][k]["answer"] == "no"]       # WO_NC9a: flags only
    if obj["confidence"] == "low":
        out.append("confidence_low")
    out += surfaced_stamps(b)
    n, m = sum(len(k) for k, _ in verified.values()), sum(t for _, t in verified.values())
    out.append(f"quotes_verified: {n} of {m}")
    if not vals["bear"] <= vals["base"] <= vals["bull"]:
        out.append(f"scenario_order_not_monotone: bear {vals['bear']:.4f}, base {vals['base']:.4f}, bull {vals['bull']:.4f}")
    return out


def _tax_range(f, b, market_cap, inp, rng, r, vals, cash=None, nonop_d=0.0, events=None, *, family):
    """The same read valued at the second rate of a statutory tax fallback, in the shape of run._tax_range. The first values are never touched.
    The same checked adjustments (cash, the held non-operating amount, capital events) are made on the second rate's base (WO_NC9a, WO_NC10a, G2)."""
    tf = b["tax_fallback"]
    tr = {"rate": tf["rate"], "rate_alt": tf["rate_alt"], "values": vals, "values_alt": None, "distribution_alt": None, "status_alt": None}
    try:
        second = tax_path(f, dict(vrun.alt_tax_base(f, b, market_cap), **{k: b[k] for k in ("capital", "range_key", "convertibles") if k in b}), family)
        alt, problems, v = values(adjust_base(second, cash, nonop_d, events)[0], r, inp, rng)
    except desk.DeskRefusal as e:
        return dict(tr, status_alt=f"no_call: {e.code}: {e}")
    except AssertionError as e:
        return dict(tr, status_alt=f"engine_defect: {e}")
    return dict(tr, values_alt=alt if not problems else None, distribution_alt=v["distribution"] if not problems else None,
                status_alt="ok" if not problems else "no_call: " + "; ".join(problems))


# ---------------------------------------------------------------- one run
def _write(run_dir, result):
    runner._write_json(run_dir / "result.json", result)
    return result


def read_analysis(q1):
    """The stored read (analysis.json of the Q1 run) from the Q1 result, or {}."""
    p = Path(q1.get("run_dir") or "") / "analysis.json"
    return json.loads(p.read_text(encoding="utf-8")) if q1.get("run_dir") and p.exists() else {}


ADDED_MIN = 0.25          # added_return_line: the growth of tangible capital from which its return is measured
RETURN_SAME, RETURN_HIGH = 0.05, 0.50          # same_to_the_read (2026-12-25)
SEEN = ("fy0", "R0", "oi0", "x0", "k0", "k0_interest", "k0_nci", "tau", "d_ratio", "c_ratio", "excess_cash", "shares", "ronic0", "R1", "e0", "roe0")


def seen_by_read(b):
    """What of the base `b` the FILED RECORD shows the read and its answer rests on, rounded to nine digits: the measured figures and the non-operating
    history. The rate (its charge for countries too), the debt, working capital, the price and the arithmetic after the read are not in it: they change no forecast."""
    skip = {"excess_cash", "shares"} if "R1" in b else set()             # the financial route: its answer rests on returns and book equity, not on the count or what was paid out
    b = dict(b, k0_interest=b["k0_interest"] + b["k0_floor_plan"]) if b.get("k0_floor_plan") else b                    # whose interest it is changes no forecast
    r9 = lambda v: float(f"{v:.9g}") if isinstance(v, (int, float)) and not isinstance(v, bool) else v              # noqa: E731
    return {**{k: r9(b[k]) for k in SEEN if k in b and k not in skip}, "nonop": {e: r9(v) for e, v in sorted(((b.get("nonop") or {}).get("history") or {}).items())},
            **({"margin_stand": {k: r9(v) for k, v in b["margin_stand"].items()}} if b.get("margin_stand") else {}), **({"year1_charges": c} if (c := year1_charges(b)) else {}),
            **({"still_owed": b["still_owed"]} if b.get("still_owed") else {})}


def same_to_the_read(shown, now, profile=None):
    """Whether two of seen_by_read ask the same forecast: equal, but for a base-year return on tangible capital restated by no more than RETURN_SAME
    (all above RETURN_HIGH alike), as when a lease joins the debt: the read forecasts the return on new investment, not that one.
    `profile` (nonop_profile of the base now): where its checks leave the other non-operating items to code, no answer of the read is used on them, so what is
    called interest and what is called other changes no forecast; their sum (k0) still has to be the same (2026-12-26)."""
    if profile and not profile["flagged"] and profile["years"] >= 3:
        shown, now = ({k: v for k, v in x.items() if k not in ("nonop", "k0_interest")} for x in (shown, now))
    x, y = shown.get("ronic0"), now.get("ronic0")
    close = x == y or (None not in (x, y) and abs(min(x, RETURN_HIGH) - min(y, RETURN_HIGH)) <= RETURN_SAME)
    return close and {**shown, "ronic0": 0} == {**now, "ronic0": 0}


def judge(n, stored):
    """The model whose judgement a run holds: this run's own, or for a stored reply valued again (attempt 0) the one that gave it, where known."""
    return stored.get("judge") if n == 0 else runner.MODEL.split(" via ")[0]


def as_quoted(texts, stored):
    """`texts` for checking a stored reply: the record also holds the lines of the earlier record it quoted, found word for word then. The record shows the
    required return of the day, so a reason that quotes that line would fail a day later and the judgement be asked again (found 2026-12-23).
    `gone`: the filings it was given that have since left the packet (2026-12-25)."""
    return dict({**(stored.get("gone") or {}), **texts}, REC="\n".join([texts["REC"], *(stored.get("quotes") or [])]))


def value(packet_path, cik, sector, market_cap, *, family, analysis=None, seed=runner.SEED_BASE, out_root=vrun.RUNS, online=True, root=None,
          allow_after_T=False, interest_override=None, news=None, stored=None):
    """`stored` (2026-12-23; None: exactly as before): {"reply": the checked reply of an earlier run on the same evidence, "shown": seen_by_read of the
    base it was given}. Where the base the read would now be shown is the same, the reply is checked and valued again and no model is asked: a change
    of arithmetic does not ask for the judgement again. "attempt": the turn it was accepted on, whose rules it is checked by (what the repair turn
    accepts with a stamp, the first turn sends back). A reply that no longer passes a check goes to the model as if there were none.
    `news` (a news re-read only; None: exactly as before): {"packet": the path of the same packet with its press reports added, "cause": the
    warnings' lines}. The reader is then shown that packet and news_note, and may quote a press report in a reason; every figure of the base is
    still prepared from the SEC packet. `decided.news` records which items the reasons cite.
    One run of the decided method (one decision call, plus one repair turn when a check fails); writes result.json and raw/attempt_<n>.json
    under out_root. The result has vrun.value's shape (status, values, base, cost_of_equity, checks.prob, stamps, versions) and `decided`.
    A name code refuses before any call is refused as the menu method refuses it. A call that gets no reply raises (the worker's failure path)."""
    packet, src = runner.load_packet(packet_path)
    run_dir = out_root / f"{packet['ticker']}_{runner.t_compact(packet['decision_time_utc'])}_{runner.sha256_bytes(src)[:12]}_decided_{seed}"
    (run_dir / "raw").mkdir(parents=True, exist_ok=True)
    result = {"ticker": packet["ticker"], "T": packet["decision_time_utc"], "packet_sha256": runner.sha256_bytes(src), "seed": seed,
              "versions": {"method": METHOD, "decided": DECIDED_VERSION, "desk": desk.DESK_VERSION, "facts": facts.FACTS_VERSION,
                           "inputs": inputs.INPUTS_VERSION, "checks": checks.CHECKS_VERSION, "coe": coe.COE_VERSION, "distributions": distributions.DISTRIBUTIONS_VERSION,
                           "contract": contract.CONTRACT, "model": runner.MODEL, "git": runner.git_state()},
              "authority": "diagnostic_only"}
    V = VARIANTS.get(family)                                           # WO_NC9c: the family's variant (record text, task text, extra checks), or None
    if V:
        result["versions"]["variant"] = V.VERSION
    try:
        if family not in FAMILIES and V is None:
            raise desk.DeskRefusal("family_not_routed", f"family {family!r}: the decided method values only {FAMILIES}")
        if any(e.get("kind") == "news" for e in packet.get("evidence") or []):         # as vrun.value
            raise desk.DeskRefusal("news_items_not_valued", "the packet holds news items; the valuation reads filings only")
        shown = news_shown(news, packet) if news else packet
        f, b, bar, record, r, prov, fy_ends = vrun.prepare(packet, cik, sector, market_cap, online=online, root=root, allow_after_T=allow_after_T, family=family,
                                                     interest_override=interest_override, defer_e0=True, decided=True, **(V.PREPARE if V else {}))      # WO_NC8, WO_NC9c
    except desk.DeskRefusal as e:
        result.update(status="no_call", reason=e.code, detail=str(e))
        return _write(run_dir, result)
    old_value, old_how = old_defaults(b, bar, r)                       # code only: before any call
    interim, price = interim_in_packet(packet, b["fy0"]), packet_price(packet)          # WO_NC10a
    T_ = runner._parse_t(packet["decision_time_utc"])
    code_ev = code_capital_events(cik, T_, b["fy0"], root, online)
    a_share = filed_price(packet["ticker"], price, market_cap, b["shares"], online=online)
    if b.get("nonop"):
        b = dict(b, nonop_profile=nonop_profile(b, bar, r, a_share, side_this_year(b, f, code_ev)))     # G2: the history's checks, before any call (the record states them)
    result.update(family=family, base=b, bar=bar, cost_of_equity=r, coe=prov, facts_provenance=f.get("_provenance"), stamps=b["stamps"] + prov.get("stamps", []))
    div, why_div = distributions.paid_since(packet["ticker"], b["fy0"], T_, online=online)
    b = dict(b, capital={"market_cap": market_cap, "price": price, "rf": prov.get("rf"), "erp": prov.get("closure_erp"), "dividends": div,
                         **({"country": prov["country"]["points"], "country_debt": prov["country"]["debt_points"], "em_borrower": prov["country"].get("em_borrower", False)} if prov.get("country") else {}),
                         "dividends_absent": why_div, "balance": (code_ev or {}).get("balance"),
                         "treasury_sold": rs2_data.bill_rate_mean(str(date.fromisoformat(b["fy0"]) - timedelta(days=1826)), b["fy0"], "DGS10")[0] if family != "financial" else None,
                         "baa": rs2_data.bill_rate_mean(str(T_.date() - timedelta(days=91)), str(T_.date()), "BAA10Y")[0] if family != "financial" else None,
                         "regulated": regulated_utility(f, b, family),
                         "disputed_tax": disputed_tax_charge((code_ev or {}).get("disputed_tax")) if family != "financial" else None,     # book equity is net of it already
                         "pension": pension_charge((code_ev or {}).get("pension"), market_cap) if family != "financial" else None,
                         "insurers": insurers_cash((code_ev or {}).get("insurers"), b["excess_cash"], market_cap) if family != "financial" else None})
    owners = outside_owners_charge(f, b, (code_ev or {}).get("outside_owners"), r, market_cap) if family != "financial" else None
    if owners and owners["dominant"]:
        result.update(status="no_call", reason="outside_owners_dominant", detail=f"outside owners' stakes of {owners['redeemable'] + owners['ordinary']:.6g} on the balance sheet against {owners['worth']:.6g} "
                      f"for their share of the profit, market value {market_cap:.6g}")
        return _write(run_dir, result)
    if owners and owners["charge"]:
        b["capital"]["outside_owners"] = owners
    b = dict(b, range_key=range_key(f, b, family), **({"convertibles": conv} if (conv := convertible_terms(f, b)) else {}))
    f_all = facts.build(cik, runner._parse_t(packet["decision_time_utc"]), online=False, root=root, years=ALL_YEARS, substitute_revenue=True, substitute_items=True)
    if family != "financial" and (owed := owed_shown((code_ev or {}).get("still_owed"), market_cap)):
        b = dict(b, still_owed=owed)
    if stand := margin_stand(f_all, b, family):
        b = dict(b, margin_stand=stand)
    result["base"] = b
    rec_text, rec = (V.record_text if V else record_text)(f, f_all, b, r, prov)
    prior, n_kept, n_dropped = prior_read(analysis)
    note, news_out = (news_note(news["cause"]) if news else None), []
    if news:
        shown, news_out = news_that_fits(shown, lambda s, p: messages(s, rec_text, p, None, V.TASK if V else None, note), prior)
    texts = contract.evidence_texts(vtask.mask_price(shown))
    texts["REC"] = rec_text
    attempts, retry, out, extra = [], None, None, None
    stored = stored if stored and same_to_the_read(stored["shown"], seen_by_read(b), b.get("nonop_profile")) else None
    for n in (0, 1, 2) if stored else (1, 2):
        msgs, left_out, fits = fitted_retry(lambda p, rt: messages(shown, rec_text, p, rt, V.TASK if V else None, note), prior, retry)
        if not fits:
            return too_long(result, run_dir, attempts)
        t0 = time.monotonic()
        kind, resp, detail = ("reply", {"message": {"content": stored["reply"]}, "done_reason": "stored"}, None) if n == 0 else \
            runner.call({"model": runner.MODEL, "stream": False, "messages": msgs}, runner.llm_provider.OLLAMA_URL, runner.TASK_TIMEOUT_S)
        secs = round(time.monotonic() - t0, 3)
        if kind != "reply":
            raise RuntimeError(f"decided call failed: {kind}: {detail}")
        content = ((resp or {}).get("message") or {}).get("content")
        obj, perr = runner.parse_reply(content)
        att = {"attempt": n, "seconds": secs, **{k: (resp or {}).get(k) for k in ("prompt_eval_count", "eval_count", "done_reason")},
               **({"prior_notes_left_out": left_out} if left_out else {})}
        verified = vals = base_v = adj = cash = nonop_d = ev = taxed = None
        bt = b
        if perr:
            problems = [f"not valid JSON: {perr}"]
        else:
            zeroed = zero_events_as_none(obj)
            if zeroed:
                att["zero_events_as_none"] = zeroed
            problems = shape_problems(obj) or (V.shape_problems(obj) if V else [])
            ref = V.refusal(obj) if V and not problems else None         # WO_NC9c: a refusal the read itself states (a lender), before any further check
            if ref:
                att.update(outcome="refused", problems=[])
                attempts.append(att)
                runner._write_json(run_dir / "raw" / f"attempt_{n}.json", {"messages": msgs, "response": content, "problems": [], "refusal": ref})
                result.update(status="no_call", reason=ref[0], detail=ref[1], attempts=attempts, decided={"situation": obj["situation"]})
                return _write(run_dir, result)
            if not problems:
                texts_n = texts if n else as_quoted(texts, stored)
                verified = verify_quotes(obj, texts_n)
                problems = numeric_problems(obj, r) + quote_problems(verified)
                bt, taxed = tax_adjusted(f, b, market_cap, obj, code_ev)
                bt = tax_path(f, bt, family)
                op, owed = owed_read(obj, bt, texts_n)
                if owed:
                    bt = dict(bt, capital=dict(bt["capital"], **{STILL_OWED: owed}))
                ep, read_ev = read_events(obj, b, texts_n, interim, xbrl=bool(code_ev and code_ev.get("found")))  # WO_NC10a
                ev = None if ep else resolve_events(code_ev, read_ev, market_cap, a_share)
                ap, b_adj, adj, cash, nonop_d = read_adjustments(obj, bt, texts_n, ev, r=r, inp=obj["inputs"], price=a_share, attempt=n or stored.get("attempt") or 1)       # WO_NC9a, G2
                wp, left = year1_left_out(obj, texts_n)
                ask = year1_question(year1_charges(b), left) if not wp else None
                ask_owed = owed_question(b, owed) if not op else None
                problems += ep + ap + wp + op + [q for q in (ask, ask_owed) if q and (n or stored.get("attempt") or 1) == 1]
                if V:
                    vp, extra = V.check(obj, texts_n, f, b)                 # WO_NC9c: the variant's own fields; its problems go to the repair turn with the others
                    problems += vp
            if not problems:
                try:
                    vals, problems, base_v = values(b_adj, r, obj["inputs"], obj["ranges"])
                except AssertionError as e:                               # an engine defect is recorded, never a crash
                    att.update(outcome="engine_defect", problems=[str(e)])
                    attempts.append(att)
                    runner._write_json(run_dir / "raw" / f"attempt_{n}.json", {"messages": msgs, "response": content, "problems": [str(e)]})
                    result.update(status="engine_defect", reason="engine_defect", detail=str(e), attempts=attempts)
                    return _write(run_dir, result)
            if not problems and family in FAMILIES and (n or stored.get("attempt") or 1) == 1 and (q := new_spending(b, r, obj["inputs"], base_v)):
                problems = [spending_question(q)]
        att.update(outcome="ok" if not problems else "invalid", problems=problems)
        attempts.append(att)
        runner._write_json(run_dir / "raw" / f"attempt_{n}.json", {"messages": msgs, "response": content, "problems": problems})
        if not problems:
            if left:
                adj["year_1_write_offs_left_out"] = left
            out = (n, obj, verified, vals, base_v, adj, cash, nonop_d, ev, bt, taxed)
            break
        retry = (content or "", problems) if n else None                 # a stored reply that fails is no conversation to repair
    result["attempts"] = attempts
    if out is None:
        result.update(status="no_call", reason="decision_invalid", detail="; ".join(attempts[-1]["problems"]))
        return _write(run_dir, result)
    n, obj, verified, vals, base_v, adj, cash, nonop_d, ev, bt, taxed = out
    inp, rng = obj["inputs"], obj["ranges"]
    flags = flags_of(obj, b, rec, verified, vals) + (extra["flags"] if V else [])
    if adj.get("non_operating"):                                                 # G2
        flags += adj["non_operating"]["flags"]
    if adj.get("cash_not_free_left_out"):
        flags.append(f"cash_not_free_left_out: {adj['cash_not_free_left_out']}")
    if (adj.get("cash_not_free") or {}).get("near_restricted"):                  # G1: accepted at the second attempt
        flags.append("non_free_cash_near_restricted")
    if ask:
        w = year1_charges(b)["write_offs"]
        flags.append(f"year_1_write_off_not_left_out: {max(w.values()):,.0f} ({max(w, key=w.get)}), {max(w.values()) / b['R0']:.0%} of a year's sales")
    if ask_owed:
        flags.append(f"charged_before_not_named_as_owed: {'; '.join(f'{k} {v:,.0f}' for k, v in b['still_owed'].items())} on the balance sheet of {b['fy0']}")
    if (q := adj.get(STILL_OWED)) and q["charge"] >= DISPUTED_FLAG * market_cap:
        flags.append(f"charged_before_still_owed_taken_off: {q['amount'] - q['covered']:,.0f} to be paid over {q['years']} years ({q['what']}), worth {q['charge'] / market_cap:.0%} of the market value")
    if taxed:
        adj["tax_rate"] = taxed
        flags.append(f"{TAX_NO}: {taxed['from']:.1%} to {taxed['to']:.1%} (this year to date {'no usable rate' if taxed['basis'] == 'statutory' else format(taxed['current_year_rate'], '.1%')}, statutory {taxed['statutory']:.1%})")
    if adj.get("disputed_tax") and adj["disputed_tax"]["charge"] >= DISPUTED_FLAG * market_cap:
        q = adj["disputed_tax"]
        flags.append(f"disputed_tax_taken_off: {q['share']:.0%} of {q['amount']:,.0f} the company holds for taxes it disputes ({q['end']}), {q['charge'] / market_cap:.0%} of the market value")
    if adj.get("pension") and adj["pension"]["charge"] >= DISPUTED_FLAG * market_cap:
        q = adj["pension"]
        flags.append(f"pension_deficit_taken_off: {q['owed'] - q['set_aside']:,.0f} owed to pension and retiree plans ({q['end']}), after tax {q['charge'] / market_cap:.0%} of the market value")
    if adj.get("outside_owners") and adj["outside_owners"]["charge"] >= DISPUTED_FLAG * market_cap:
        q = adj["outside_owners"]
        flags.append(f"stakes_outside_owners_can_sell_back_taken_off: filed at {q['redeemable']:,.0f} ({q['end']}), {q['charge'] / market_cap:.0%} of the market value above the worth of their profit")
    if (adj.get("insurers") or {}).get("charge"):
        q = adj["insurers"]
        flags.append(f"cash_of_its_insurers_left_out: {q['cash']:,.0f} of {b['excess_cash']:,.0f} backs claims of {q['claims']:,.0f}, policyholders' money of {q['policies'] + q['reserves']:,.0f} and capital of {q['capital']:,.0f}")
    if base_v.get("value_before_floor") is not None:
        flags.append(f"{UNDER_ZERO}: the read's own case gives {base_v['value_before_floor']:.2f} a share; the debt is worth more than the business")
    if (adj.get("capital_position") or {}).get("disposal_held_to_interim"):
        flags.append(f"disposal_proceeds_held_to_interim_balance: {adj['capital_position']['disposal_held_to_interim']['taken_off']:,.0f} of the sale proceeds had left the company by the interim")
    if why_div:
        flags.append(f"dividends_since_base_year_not_read: {why_div}")
    if family in FAMILIES and (q := new_spending(b, r, inp, base_v)):              # kept at the second turn
        flags.append(f"new_spending_below_cost: the forecast's new plant earns {q['earns']:.1%} after tax against {q['cost']:.1%} asked")
    flags += [s for s in b["stamps"] if s.startswith("upc_share_classes_unresolved")]       # outside review 2026-12-20: a flag on the verdict
    if adj["capital_events"]:                                                    # WO_NC10a: what was taken from the interim, and what is doubtful in it
        flags += adj["capital_events"]["flags"] + adj["capital_events"]["stamps"]
    if interim and not (code_ev or {}).get("found") and not interim_cash_flow_in_packet(packet, b["fy0"]):         # a figure absent because its statement is absent is not a zero
        flags.append(f"interim_cash_flow_statement_not_in_evidence: the interim for {interim} holds no cash-flow statement; capital events taken as 0 may be missing")
    dec = {"situation": obj["situation"], "inputs": inp, "ranges": rng, "risks": obj["biggest_risks"], "confidence": obj["confidence"],
           "reasons": {k: {"why": obj["reasons"][k]["why"], "quotes": verified[k][0], "quotes_given": verified[k][1]} for k in INPUT_KEYS},
           "scenarios": {s: {k: v for k, v in scenario_inputs(inp, rng, side).items() if k in ("rev_growth", "long_run_op_margin", "terminal_growth")}
                         for s, side in (("bear", 0), ("bull", 1))},
           "flags": flags, "adjustments": adj, "value_at_old_defaults": old_value, "old_defaults_inputs": old_how,
           "prior_read_claims": {"kept": n_kept, "dropped_unsupported": n_dropped},
           "diagnostics": {"equity_value": base_v["equity_value"], "tv_share": base_v["tv_pv"] / base_v["equity_value"] if base_v["equity_value"] else None,
                           "seam_ratio": base_v["seam_ratio"], "da_rule": base_v["da_rule"], "wedge_rate_5": base_v["wedge_rate_5"],
                           "depreciation_kept_rate": base_v["depreciation_kept_rate"]}}
    dec["rate"] = {k: prov.get(k) for k in ("version", "rf", "closure_erp", "loading_adjusted", "beta", "country")} | {"ke": r}           # B1
    dec["distribution"] = base_v["distribution"]
    dec["stress"] = stress_record(f, b_adj, r, inp, family)
    dec["debt"] = {k: base_v[k] for k in ("kd_from", "kd_to", "coverage")} | {"owed": [base_v["debt"][0], base_v["debt"][5], base_v["debt"][-1]]}
    dec["tax_path"] = bt["tax_path"]
    dec["rate_band"] = rate_band(b_adj, r, inp, rng, prov["half_width"])                                                                              # B1
    dec["flags"] = dec["flags"] + ebitda_flags(f, b, base_v, inp) + capex_flags(b, inp, family) + debt_flags(base_v, r, market_cap) + converted_flag(b_adj, base_v)      # DA1, DA2, A5
    if V:
        dec[V.KEY] = extra["record"]
    if news:
        dec["news"] = news_record(news, texts, verified, news_out)
        if dec["news"]["cited"]:
            dec["flags"] = flags + [f"press_reports_cited: {', '.join(dec['news']['cited'])} for {', '.join(dec['news']['inputs'])}"]
        if news_out:
            dec["flags"] = dec["flags"] + [f"press_reports_left_out_for_length: {', '.join(news_out)}"]
    result.update(status="ok", values=vals, checks={"prob": dict(checks.PROB), "version": DECIDED_VERSION}, inputs=obj, checked_attempt=n, judged_by=judge(n, stored), judged_attempt=n or stored.get("attempt"), decided=dec)
    if b.get("tax_fallback"):
        result["tax_range"] = _tax_range(f, bt, market_cap, inp, rng, r, vals, cash, nonop_d, ev, family=family)
    if adj.get("non_operating") and adj["non_operating"]["mode"] != "base_year_default":
        adj["non_operating"]["at_code_figure"] = at_code_figure(f, bt, market_cap, inp, rng, r, prov, cash, ev, adj["non_operating"]["profile"], family)
    return _write(run_dir, result)


def at_code_figure(f, b, market_cap, inp, rng, r, prov, cash, ev, pf, family):
    """v3.8.2: the same checked read valued with code's own non-operating amount (nonop_code_figure) in place of the read's: {k_recur, rule, values,
    rate_band, values_alt (the tax fallback's second rate, or None)}, kept for nonop_tiebreak; None where the desk refuses that amount."""
    k, rule = nonop_code_figure(pf)
    d = pf["k_other0"] - k
    try:
        bk = adjust_base(b, cash, d, ev)[0]
        vals, problems, v = values(bk, r, inp, rng)
    except (desk.DeskRefusal, AssertionError):
        return None
    if problems:
        return None
    alt = _tax_range(f, b, market_cap, inp, rng, r, vals, cash, d, ev, family=family) if b.get("tax_fallback") else {}
    return {"k_recur": k, "rule": rule, "values": vals, "distribution": v["distribution"], "rate_band": rate_band(bk, r, inp, rng, prov["half_width"]), "stress": stress_record(f, bk, r, inp, family),
            "values_alt": alt.get("values_alt"), "distribution_alt": alt.get("distribution_alt")}


def stress_record(f, b, r, inp, family):
    """What the stress value needs of a run (qwen_c/value/stress.py): the filed record, the base after the read's adjustments, the values at ever lower margins."""
    rev, pt, ie = (_by_end(f, k) for k in ("revenue", "pretax_income", "interest_expense"))
    oi = {**{e: pt[e] + ie[e] for e in pt if e in ie}, **_by_end(f, "operating_income")}              # a year without a filed operating income: pretax income before interest
    path = [b["R0"]]
    for g in inp["rev_growth"]:
        path.append(path[-1] * (1 + g))

    def one(j):
        try:
            return value_inputs(b, r, j)[0]
        except (desk.DeskRefusal, ArithmeticError):
            return None
    sic = str(f.get("_sic") or "").strip()
    t = stress.traits(rev, oi, b["fy0"], family, b["R0"] + sum(bought_revenue(b, path)), (b.get("debt0") or 0.0) - b["excess_cash"], int(sic) if sic.isdigit() else None)
    return stress.record(t, b["R0"], inp, one)


# ---------------------------------------------------------------- B1 and DA1 (2026-12-08)
def rate_band(b, r, inp, rng, half, values_of=None):
    """{ke_low, ke_high, half_width, values_low, values_high}: the same checked read valued at r -/+ half (coe.half_width: the error of the beta and of what
    a unit of beta earns; B1, B2, v4.8): the verdict's dependence on the rate is shown, never used to change it. A side the desk refuses is None,
    with its reason. `values_of`: the route's own `values` (the financial route has its own)."""
    out = {"ke_low": r - half, "ke_high": r + half, "half_width": half}
    for side, rr in (("low", r - half), ("high", r + half)):
        try:
            vals, problems, v = (values_of or values)(b, rr, inp, rng)
        except AssertionError as e:
            vals, problems = None, [str(e)]
        out[f"values_{side}"] = vals if not problems and len(vals) == 3 else None
        out[f"distribution_{side}"] = v["distribution"] if out[f"values_{side}"] else None
        if out[f"values_{side}"] is None:
            out[f"why_{side}"] = "; ".join(problems)
    return out


def ebitda_flags(f, b, v, inp):
    """DA1: the read's operating margin is after depreciation, and the depreciation now follows the read's capex. Where the margin plus the
    depreciation and amortization of a forecast year (the implied EBITDA margin) is above every filed year's, the read's margin and its
    capex do not fit together: a flag, never a change."""
    rev, oi, da = _by_end(f, "revenue"), _by_end(f, "operating_income"), _by_end(f, "da")
    hist = [(oi[e] + da[e]) / rev[e] for e in rev if e in oi and e in da and rev[e] > 0]
    if not hist or not v.get("da_path"):
        return []
    top = max(hist)
    r = [float(b["R0"])]
    for g in inp["rev_growth"]:
        r.append(r[-1] * (1 + float(g)))
    out = []
    for t in range(1, 6):
        m = float(inp["op_margin"][t - 1]) + (v["da_path"][t - 1] + v["amort_path"][t - 1]) / r[t]
        if m > top + 0.005:
            out.append(f"ebitda_margin_above_record: year {t} {m:.4f} (filed at most {top:.4f}); the read's margin and its capex may not fit together")
            break
    return out


REFI_SAVING = 0.10          # A5 (2026-12-25): the refinancing saving, as a share of the market value, above which the interest is flagged
CAPEX_GAP = 0.03          # DA2: base-year depreciation this far above the read's capex (of revenue) is flagged
CAPEX_LOW = 0.5           # DA2: a read capex below this share of the filed pooled ratio is flagged


def debt_flags(v, r, market_cap):
    """A5, a flag, never a change: the interest paid is so high for the debt counted that the refinanced rate saves shareholders more than REFI_SAVING of
    the market value. Either old, dear debt is replaced or was repaid in the year (right), or part of the interest is on borrowing the debt line does
    not hold, such as dealers' floor plans or financing obligations (then the saving is not real)."""
    k0, k1, owed = v["kd_from"], v["kd_to"], v["debt"][0]
    saved = (k0 - k1) * owed * (1 - v["tau_to"]) / r
    return [f"interest_high_for_the_debt_counted: {k0:.1%} on {owed:,.0f}, refinanced at {k1:.1%}; the saving is worth {saved / market_cap:.0%} of the market value; "
            f"part of the interest may be on borrowing that is not counted"] if market_cap and saved > REFI_SAVING * market_cap else []


def capex_flags(b, inp, family):
    """DA2: flags, never a change. depreciation_above_capex: the base year's depreciation (without amortization of acquired intangibles, the
    plant path's starting level, or the pooled ratio where no plant rule applies) is more than CAPEX_GAP of revenue above the read's capex,
    so the forecast's net investment is negative year after year: the read's capex may leave out capitalized spending (a security-alarm company's subscriber
    accounts on 2026-12-15). capex_below_record: the read's capex is under CAPEX_LOW of the filed pooled ratio. Neither for real estate, whose capex is
    upkeep by design."""
    cx, out = float(inp["capex_to_revenue"]), []
    ppe = b.get("ppe")
    d0 = ppe["da_org_0"] / b["R0"] if ppe and b.get("R0") else max(0.0, b["d_ratio"])
    if family != "real_estate" and d0 - cx > CAPEX_GAP:
        out.append(f"depreciation_above_capex: base-year depreciation {d0:.4f} of revenue against capex {cx:.4f}; the read's capex may leave out capitalized spending")
    if family != "real_estate" and b["c_ratio"] > 0 and cx < CAPEX_LOW * b["c_ratio"]:
        out.append(f"capex_below_record: capex {cx:.4f} against the filed pooled {b['c_ratio']:.4f}")
    return out


# ---------------------------------------------------------------- the two runs
def run_gap(a, c):
    """|a - c| / mean(|a|, |c|), or None when both are 0."""
    d = (abs(a) + abs(c)) / 2
    return None if d == 0 else abs(a - c) / d


# The two runs' base values further apart than this are stamped seeds_disagree (a warning on the site; the values are unchanged). 20% is the
# 95th percentile of run_gap over the 197 published reports of 2026-12-17 (median 4.9%, 90th 15.4%): it marks the widest twentieth.
SEED_GAP_MAX = 0.20


def gap_annotations(a, c):
    """["seeds_disagree: base values N% apart ..."] when run_gap of the two base values is over SEED_GAP_MAX, else []."""
    g = run_gap(a, c)
    return [f"seeds_disagree: base values {g:.0%} apart ({a:.2f} and {c:.2f}; over {SEED_GAP_MAX:.0%})"] if g is not None and g > SEED_GAP_MAX else []


def valued_shares(res):
    """The share count a run's values are per: the count after the capital events (apply_events) where they were applied, else the base's."""
    ce = ((res.get("decided") or {}).get("adjustments") or {}).get("capital_events")
    return ce["shares"]["after"] if ce else (res.get("base") or {}).get("shares")


def combine_runs(results):
    """(valued, v): the report's values from the two runs, {seed: result}. Both runs must have a valued result: there is no fallback to a default
    and no single-run value. v = {"values": the mean of the two runs' bear, base and bull, "annotations", "decided"}."""
    ok = {s: x for s, x in sorted(results.items()) if str(x.get("status", "")).startswith("ok")}
    if len(ok) != 2 or len(results) != 2:
        return False, {}
    (s1, a), (s2, c) = ok.items()
    cyc = {s: x["decided"]["situation"]["cyclical"] for s, x in ok.items()}
    unclear = len(set(cyc.values())) > 1
    flags = (["situation_unclear"] if unclear else []) + [f"run {s}: {fl}" for s, x in ok.items() for fl in x["decided"]["flags"]]
    d1 = a["decided"]
    # v3.1: the equity value and the share count the report quotes are those the values are per (the interim count where it replaced the base's),
    # never the base count times a per-share value made on another count. Two runs on different counts: the mean equity over the mean value.
    sa, sc = valued_shares(a), valued_shares(c)
    base = (a["values"]["base"] + c["values"]["base"]) / 2
    if sa is None or sc is None:
        shares = equity = None
    elif sa == sc or base == 0:                               # one count: the equity value as before (the mean value times the count)
        shares, equity = sa, base * sa
    else:
        equity = (a["values"]["base"] * sa + c["values"]["base"] * sc) / 2
        shares = equity / base
    return True, {"shares": shares, "equity_value": equity,
                  "values": {k: (a["values"][k] + c["values"][k]) / 2 for k in ("bear", "base", "bull")},
                  "annotations": ([f"seeds_disagree: situation.cyclical ({', '.join(f'{s} {y}' for s, y in cyc.items())})"] if unclear else [])
                                 + gap_annotations(a["values"]["base"], c["values"]["base"]) + nonop_gap_annotations(a, c, base),
                  "decided": {"version": DECIDED_VERSION, "method": METHOD, "runs": {s: reported(x) for s, x in ok.items()}, "distributions": [x["decided"]["distribution"] for x in (a, c)],
                              "run_gap": run_gap(a["values"]["base"], c["values"]["base"]), "situation_unclear": unclear, "flags": flags,
                              "value_at_old_defaults": d1["value_at_old_defaults"], "old_defaults_inputs": d1["old_defaults_inputs"],
                              "rate": d1.get("rate"), "rate_band": band_of_runs(a, c)}}


def reported(x):
    """A run's `decided` as the report keeps it: with its values, without the distributions behind the report's own (the run's result.json has them)."""
    d = dict(x["decided"], values=x["values"])
    d.pop("distribution")
    if d.get("rate_band"):
        d["rate_band"] = {k: v for k, v in d["rate_band"].items() if not k.startswith("distribution")}
    nr = (d.get("adjustments") or {}).get("non_operating")
    if nr and nr.get("at_code_figure"):
        al = {k: v for k, v in nr["at_code_figure"].items() if not k.startswith("distribution")}
        al["rate_band"] = {k: v for k, v in al["rate_band"].items() if not k.startswith("distribution")}
        d["adjustments"] = dict(d["adjustments"], non_operating=dict(nr, at_code_figure=al))
    return d


def nonop_gap(a, c, base):
    """G2: the share of value by which the two runs differ through the non-operating amount each holds alone: run a's value moved by the
    difference of the held amounts (a's measured slope, read_adjustments), over max(|mean base value|, price). None where either run lacks it."""
    na, nc = (((x["decided"].get("adjustments") or {}).get("non_operating")) for x in (a, c))
    if not na or not nc or na.get("value_slope") is None:
        return None
    den = max(abs(base), (na.get("profile") or {}).get("price") or 0.0)
    return abs(na["value_slope"] * (nc["k_recur"] - na["k_recur"])) / den if den > 0 else None


def nonop_tiebreak(results):
    """v3.8.2 (operator 2026-12-20, after the trial: GLM split two flagged names, Sonnet did not): where the two runs' held non-operating amounts alone
    move the value by NONOP_MATERIAL or more (nonop_gap), both runs are valued with code's own amount (at_code_figure) instead of the reads': the
    values, the rate band and the second tax rate's values are replaced, the reads' amounts kept in the record and stamped. {seed: result}, new
    dicts; unchanged where the gap is under the level, where either run is not valued, or where either lacks the code-figure valuation."""
    ok = {s: x for s, x in sorted(results.items()) if str(x.get("status", "")).startswith("ok")}
    if len(ok) != 2 or len(results) != 2:
        return results
    alts = {s: (((x.get("decided") or {}).get("adjustments") or {}).get("non_operating") or {}).get("at_code_figure") for s, x in ok.items()}
    if not all(alts.values()):
        return results
    (_, a), (_, c) = ok.items()
    g = nonop_gap(a, c, (a["values"]["base"] + c["values"]["base"]) / 2)
    if g is None or g < NONOP_MATERIAL:
        return results
    reads = {s: (x["decided"]["adjustments"]["non_operating"]["mode"], x["decided"]["adjustments"]["non_operating"]["k_recur"]) for s, x in ok.items()}
    out = dict(results)
    for s, x in ok.items():
        al, nr = alts[s], x["decided"]["adjustments"]["non_operating"]
        note = (f"non_operating_tiebreak_code_figure: the runs' non-operating amounts moved the value {g:.1%} apart "
                f"({'; '.join(f'run {t}: {m} {k:,.0f}' for t, (m, k) in reads.items())}); both valued at code's {al['k_recur']:,.0f} ({al['rule']})")
        nr2 = dict(nr, k_recur=al["k_recur"], read_mode=nr["mode"], read_k_recur=nr["k_recur"], mode="tiebreak_code_figure", read_values=x["values"])
        dec = dict(x["decided"], adjustments=dict(x["decided"]["adjustments"], non_operating=nr2), rate_band=al["rate_band"], distribution=al["distribution"], stress=al.get("stress"), flags=x["decided"]["flags"] + [note])
        y = dict(x, values=al["values"], decided=dec)
        if x.get("tax_range"):
            y["tax_range"] = dict(x["tax_range"], values=al["values"], values_alt=al["values_alt"], distribution_alt=al["distribution_alt"],
                                  status_alt="ok" if al["values_alt"] else x["tax_range"].get("status_alt"))
        out[s] = y
    return out


def nonop_gap_annotations(a, c, base):
    """G2: non_operating_seed_disagreement where the runs' held amounts alone move the value by NONOP_MATERIAL or more (annotation only)."""
    na, nc = (((x["decided"].get("adjustments") or {}).get("non_operating")) or {} for x in (a, c))
    if na.get("mode") == "tiebreak_code_figure" and nc.get("mode") == "tiebreak_code_figure":                # v3.8.2: resolved by nonop_tiebreak
        return [f"non_operating_seed_disagreement: resolved to code's figure {na['k_recur']:,.0f} (run {a['seed']} read {na['read_mode']} "
                f"{na['read_k_recur']:,.0f}; run {c['seed']} read {nc['read_mode']} {nc['read_k_recur']:,.0f})"]
    g = nonop_gap(a, c, base)
    if g is None or g < NONOP_MATERIAL:
        return []
    return [f"non_operating_seed_disagreement: {g:.1%} of value (run {a['seed']}: {na['mode']} {na['k_recur']:,.0f}; run {c['seed']}: {nc['mode']} {nc['k_recur']:,.0f})"]


def band_of_runs(a, c):
    """B1: the mean of the two runs' values at the low and the high rate, or None where either run has none."""
    ba, bc = (x["decided"].get("rate_band") for x in (a, c))
    if not ba or not bc:
        return None
    out = {"ke_low": ba["ke_low"], "ke_high": ba["ke_high"], "half_width": ba.get("half_width")}
    for side in ("low", "high"):
        va, vc = ba.get(f"values_{side}"), bc.get(f"values_{side}")
        out[f"values_{side}"] = {k: (va[k] + vc[k]) / 2 for k in ("bear", "base", "bull")} if va and vc else None
        out[f"distributions_{side}"] = [x[f"distribution_{side}"] for x in (ba, bc)] if va and vc else None
    return out


def tax_range_alt(ok):
    """(the mean of the two runs' values at the second rate or None, status_alt, {seed: base value at the second rate}, the two runs' distributions at it)."""
    alts = {s: ((x.get("tax_range") or {}).get("values_alt")) for s, x in ok.items()}
    seed_base = {s: (a or {}).get("base") for s, a in alts.items()}
    if all(alts.values()):
        return {k: sum(a[k] for a in alts.values()) / len(alts) for k in ("bear", "base", "bull")}, "ok", seed_base, [x["tax_range"]["distribution_alt"] for x in ok.values()]
    return None, next((str((x.get("tax_range") or {}).get("status_alt")) for s, x in ok.items() if not alts[s]), "not_available"), seed_base, None
