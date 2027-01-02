"""decided.v4.7 (outside review 2026-12-26): the interest the income statement charges; short-lived spending written off over five years; a convertible note
counted once; a share count that jumps is told. Generic canned companies only."""
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import alerts  # noqa: E402
import decided_value as D  # noqa: E402
import gemini_ondemand as G  # noqa: E402
from test_audit_v386 import C, E0, M, _base, _s  # noqa: E402
from qwen_c.value import ix_figures, ixbrl, tracked  # noqa: E402

NOW = date(2026, 12, 31)
BILL_INTEREST = 7 * M * 0.04          # the canned company's cash at the bill rate


# ---- the interest ----
def _paid(**over):
    return _base(interest_expense=None, interest_paid=_s(2, 2, 2, 2, 2, tag="InterestPaidNet"), **over)


def test_a_filed_net_line_stands_for_the_interest_paid_and_the_interest_on_cash_is_held_apart():
    old, b = _paid(), _paid(interest_net=_s(-3, -3, -3, -3, -3, tag="InterestIncomeExpenseNonoperatingNet"))
    assert old["k0_interest"] == 2 * M and b["k0_interest"] == 3 * M and b["k0"] == pytest.approx(old["k0"])                 # whose it is, not how much
    assert b["nonop"]["cash_apart"] == pytest.approx(BILL_INTEREST) and b["nonop"]["k_other0"] == pytest.approx(0) and set(b["nonop"]["history"].values()) != {None}
    assert "interest_as_charged:InterestIncomeExpenseNonoperatingNet" in b["stamps"] and "interest_on_cash_held_apart" in b["stamps"]
    assert b["k0"] == pytest.approx(b["k0_interest"] + b["nonop"]["k_other0"] + b["nonop"]["cash_apart"] + b["k0_nci"])


def test_the_line_nearest_the_gap_is_the_interest():
    b = _paid(interest_expense_other=_s(2.8, 2.8, 2.8, 2.8, 2.8, tag="InterestExpenseOperating"))                          # 16 - 13 = 3: 2.8 is nearer than the 2 paid
    assert b["k0_interest"] == 2.8 * M and "cash_apart" not in b["nonop"]
    far = _paid(interest_expense_other=_s(9, 9, 9, 9, 9, tag="InterestExpenseOther"))
    assert far["k0_interest"] == 2 * M and not any(s.startswith("interest_as_charged") for s in far["stamps"])
    income = _base(interest_expense=None, interest_paid=_s(2, 2, 2, 2, 2, tag="InterestPaidNet"), pretax_income=_s(16, 17, 18, 19, 20), interest_net=_s(1, 1, 1, 1, 1))
    assert income["k0_interest"] == 2 * M                                                                                  # a net income (pretax above operating) is no charge


def test_a_net_line_filed_with_the_wrong_sign_in_a_year_is_still_the_charge():
    b = _paid(interest_net=_s(-2, -2, 2, -2.5, -3))                                                                         # 14 - 12 = 2 in the third year
    assert b["k0_interest"] == 3 * M and max(map(abs, b["nonop"]["history"].values())) < 0.01 * M


def test_a_line_tagged_gross_with_nothing_beside_it_is_net():
    b = _base(interest_expense=_s(3, 3, 3, 3, 3))
    assert b["k0_interest"] == 3 * M and b["nonop"]["cash_apart"] == pytest.approx(BILL_INTEREST) and b["nonop"]["k_other0"] == pytest.approx(0)
    assert "cash_apart" not in _base()["nonop"]                                                                            # 1 of interest in a gap of 3: a gross line and other items


def test_interest_earned_as_revenue_on_customers_money_is_no_other_item():
    """A payment company: next to nothing but 1 of interest between operating and pretax income; the interest its cash earns is revenue. The amount code imputes on the cash stood among the
    "other" items as a cost: the read set it to nothing, and code took it out again with the customers' money (2026-12-31)."""
    flat = {"pretax_income": _s(8.95, 9.95, 10.95, 11.95, 12.95), "operating_income": _s(10, 11, 12, 13, 14)}
    earns = lambda x: _base(interest_income_operating=_s(x, x, x, x, x, tag="InterestIncomeOperating"), **flat)      # noqa: E731
    before, b = _base(**flat), earns(0.5)
    assert before["nonop"]["k_other0"] == pytest.approx(0.05 * M + BILL_INTEREST) and "cash_apart" not in before["nonop"]
    assert b["nonop"]["k_other0"] == pytest.approx(0.05 * M) and b["nonop"]["cash_apart"] == pytest.approx(BILL_INTEREST) and "interest_on_cash_inside_operating_income" in b["stamps"]
    assert (b["k0"], b["x0"], b["excess_cash"]) == pytest.approx((before["k0"], before["x0"], before["excess_cash"]))                       # whose it is, not how much
    customers = {"amount": b["excess_cash"], "what": "customers' money", "quotes": []}
    a, _ = D.adjust_base(b, customers, b["nonop"]["k_other0"])
    assert a["k0"] == pytest.approx(b["k0_interest"] + b["k0_nci"])                                                                         # the interest is left, once
    assert "cash_apart" not in earns(0.05)["nonop"]                                                                                           # a small part of what the cash would earn
    assert "cash_apart" not in _base(interest_income_operating=_s(0.5, 0.5, 0.5, 0.5, 0.5, tag="InterestIncomeOperating"))["nonop"]          # 2 of other items beside it: not told apart
    corporate = dict(flat, pretax_income=_s(9.3, 10.3, 11.3, 12.3, 13.3))                                                                   # 0.3 of interest on its own cash below operating income,
    assert "cash_apart" not in _base(interest_income_operating=_s(4, 4, 4, 4, 4, tag="InterestIncomeOperating"), **corporate)["nonop"]      # beside a large interest on others' money inside it


def test_a_stored_forecast_stands_where_only_the_split_of_the_charges_changed():
    seen = lambda **k: D.seen_by_read({"R0": 1.0, "k0": 3.0, "k0_interest": 2.0, "nonop": {"history": {"a": 1.0}}, **k})      # noqa: E731
    calm, flagged = {"flagged": False, "years": 5}, {"flagged": True, "years": 5}
    moved = seen(k0_interest=3.0, nonop={"history": {"a": 0.0}})
    assert D.same_to_the_read(seen(), moved, calm) and not D.same_to_the_read(seen(), moved, flagged) and not D.same_to_the_read(seen(), moved)
    assert not D.same_to_the_read(seen(), moved, dict(calm, years=2)) and not D.same_to_the_read(seen(), seen(k0=4.0), calm)


# ---- short-lived spending ----
def _path(capex, short=None, ppe=None):
    return tracked._da_path([100.0] * 6, [capex] * 5, 0.03, ppe, short)[0]


def test_spending_above_what_the_pooled_ratio_depreciates_is_written_off_over_five_years():
    assert _path(5.0) == pytest.approx([3.0] * 5)                                                                          # before: never depreciated
    assert _path(5.0, {"from": 0.03, "cap": None}) == pytest.approx([3.0, 3.4, 3.8, 4.2, 4.6])                             # 2 a year, a fifth of each from the year after
    assert _path(3.0, {"from": 0.03, "cap": None}) == pytest.approx([3.0] * 5)                                             # nothing above it: nothing changes


def test_with_plant_figures_only_the_filed_software_is_written_off_and_the_rest_over_the_plants_life():
    ppe = {"gross_prior": 30.0, "gross": 30.0, "net": 16.5, "da_org_0": 3.0, "rule": "net_rollforward"}                      # life 10
    all_plant, split = _path(6.0, None, ppe), _path(6.0, {"from": 0.03, "cap": 0.02}, ppe)
    assert [s - p for s, p in zip(split, all_plant)] == pytest.approx([2.0 * (t - 1) * (1 / 5 - 1 / 10) for t in range(1, 6)])


def test_software_counts_only_where_the_schedule_that_runs_the_old_off_holds_as_much():
    plant = {"ppe_gross": _s(38, 40, 42, 44, 46), "ppe_net": _s(20, 21, 22, 23, 24)}
    sched = {f"amort_next_{k}": _s(1, 1, 1, 1, 1) for k in range(1, 6)}
    soft = {"software_bought": _s(1, 1, 1, 1, 1), "software_developed": _s(0.5, 0.5, 0.5, 0.5, 0.5)}
    b = _base(**plant, **sched, **soft, amortization=_s(2, 2, 2, 2, 2))
    assert b["da_rule"] != "pooled" and b["short_lived"]["cap"] == pytest.approx(1.5 / 100) and "spending_beyond_plant_written_off_over_five_years" in b["stamps"]
    assert "short_lived" not in _base(**plant, **sched, **soft, amortization=_s(1, 1, 1, 1, 1))                             # 1 runs off, 1.5 is bought: the old is elsewhere
    assert "short_lived" not in _base(**plant, **soft, amortization=_s(2, 2, 2, 2, 2))                                      # no schedule: held flat, the new would come on top
    drilled = dict(C.facts()["capex"], values=[dict(v, tag="PaymentsToAcquireOilAndGasPropertyAndEquipment") for v in C.facts()["capex"]["values"]])
    assert "short_lived" in _base() and "short_lived" not in _base(capex=drilled)                                           # no plant figures: wells last long
    assert "short_lived" not in _base(decided=False, **plant, **sched, **soft, amortization=_s(2, 2, 2, 2, 2))


# ---- convertible notes ----
def _fact(name, value, unit="USD", end=E0, **dims):
    return ixbrl.Fact(f"us-gaap:{name}", None, end, tuple((f"us-gaap:{a}", f"x:{m}") for a, m in dims.items()), unit, 0, value, 0, 0, False)


def _doc(note="ConvertibleNotesDue2030Member", *more):
    at = {"DebtInstrumentAxis": note}
    return ixbrl.Doc([_fact("DebtInstrumentConvertibleConversionPrice1", 50.0, "USD/shares", "2025-02-01", **at), _fact("DebtInstrumentFaceAmount", 100 * M, end="2025-02-01", **at), *more])


def test_a_note_is_read_with_what_is_owed_on_it_and_its_cap():
    at = {"DebtInstrumentAxis": "ConvertibleNotesDue2030Member"}
    doc = _doc("ConvertibleNotesDue2030Member", _fact("LongTermDebt", 98 * M, **at), _fact("DerivativeCapPrice", 80.0, "USD/shares", "2025-02-01"))
    assert ix_figures.convertible_notes(doc, E0, NOW) == [{"name": "ConvertibleNotesDue2030Member", "conversion_price": 50.0, "principal": 100 * M, "cap": 80.0}]
    line = _doc("ConvertibleNotesDue2030Member", _fact("ConvertibleNotesPayableNetNoncurrent", 97 * M))                        # the balance sheet's own line, for the only note
    assert ix_figures.convertible_notes(line, E0, NOW)[0]["principal"] == 100 * M
    assert ix_figures.convertible_notes(_doc(), E0, NOW) == []                                                              # nothing owed at the year end
    due = _doc("ConvertibleNotesDue2026Member", _fact("LongTermDebt", 98 * M, DebtInstrumentAxis="ConvertibleNotesDue2026Member"))
    assert ix_figures.convertible_notes(due, E0, date(2027, 1, 2)) == [] and len(ix_figures.convertible_notes(due, E0, date(2025, 12, 31))) == 1   # it has fallen due since
    plain = _fact("LongTermDebt", 98 * M, DebtInstrumentAxis="SeniorNotesDue2030Member")
    assert ix_figures.convertible_notes(_doc("SeniorNotesDue2030Member", plain), E0, NOW) == []                             # the price's tag alone does not make it convertible
    assert ix_figures.convertible_notes(_doc("SeniorNotesDue2030Member", plain, _fact("DebtInstrumentConvertibleConversionRatio1", 0.02, "pure")), E0, NOW)[0]["principal"] == 100 * M
    called = _fact("DebtInstrumentConvertibleConversionPrice1", 1.017, "USD/shares", DebtInstrumentRedemptionPeriodAxis="DebtInstrumentRedemptionPeriodOneMember", **at)
    assert ix_figures.convertible_notes(_doc("ConvertibleNotesDue2030Member", _fact("LongTermDebt", 98 * M, **at), called), E0, NOW)[0]["conversion_price"] == 50.0


def _b(in_count=0.0, cap=None, price=50.0):
    return {"shares": 10 * M, "convertibles": {"notes": [{"name": "N", "conversion_price": price, "principal": 100 * M, "cap": cap}], "in_count": in_count}}


def test_a_note_is_debt_below_its_conversion_price_and_shares_above_it():
    assert D.as_converted({"shares": 10 * M}, (60.0, {}))[0] == 60.0
    assert D.as_converted(_b(), (45.0, {}))[0] == 45.0                                                                      # debt, as the desk took it off
    v, d = D.as_converted(_b(), (62.0, {"x": 1}))
    assert v == pytest.approx((620 + 100) / 12) and d["converted"] == ["N"] and d["value_with_notes_as_debt"] == 62.0 and d["shares_as_converted"] == pytest.approx(12 * M)
    assert D.as_converted(_b(), (50.0001, {}))[0] == pytest.approx(50.0, abs=1e-3)                                          # no step at the conversion price
    assert D.as_converted(_b(), (-3.0, {}))[0] == -3.0


def test_shares_of_the_notes_already_in_the_diluted_count_come_out_first():
    assert D.as_converted(_b(in_count=2 * M), (36.0, {}))[0] == pytest.approx(45.0)                                          # debt and shares both: counted twice before
    assert D.as_converted(_b(in_count=2 * M), (60.0, {}))[0] == pytest.approx((600 + 100) / 10)                              # 8 + 2 million


def test_bought_calls_hand_the_new_shares_back_up_to_their_price():
    assert D.as_converted(_b(cap=80.0), (70.0, {}))[0] == pytest.approx(70.0)
    assert D.as_converted(_b(cap=80.0), (92.0, {}))[0] == pytest.approx((920 + 100 + 2 * 30) / 12)
    assert D.as_converted(_b(cap=80.0), (81.0, {}))[0] == pytest.approx((810 + 100 + 60) / 12)
    line = D.converted_flag(_b(), D.as_converted(_b(), (62.0, {}))[1])
    assert "conversion at 50.00" in line[0] and D.converted_flag(_b(), {}) == []


def test_the_terms_come_from_the_filing_and_the_base_years_count():
    f = {"_convertibles": [{"name": "N"}], "shares_of_convertibles": C.series([1.0, 2.0])}
    assert D.convertible_terms(f, {"fy0": E0, "shares": 10.0}) == {"notes": [{"name": "N"}], "in_count": 2.0} and D.convertible_terms({}, {"fy0": E0, "shares": 10.0}) is None


@pytest.mark.parametrize("count,quarter,want", [(11e6, 3e6, {"notes": [], "in_count": 0.6e6}), (16e6, 3e6, None)])
def test_the_interims_count_brings_its_own_converted_shares_and_a_split_sets_the_notes_aside(count, quarter, want):
    b = {"shares": 10e6, "excess_cash": 0.0, "dilution0": 0.0, "convertibles": {"notes": [], "in_count": 2e6}}
    a, zero = dict(b), {k: {"amount": 0.0} for k in D.EVENT_KEYS}
    ev = {"figures": zero, "stamps": [], "flags": [], "shares_outstanding": {"amount": count, "source": "xbrl"}, "interim_end": "x", "price": 10.0,
          "dilution": {"basic": count, "diluted": count + 0.7e6, "net_income": 1.0, "convertibles": 0.6e6}, "stock_for_companies": None}
    ce = D.apply_events(b, a, ev)
    assert a.get("convertibles") == want and ("convertible_notes_kept_as_debt_after_a_share_jump" in ce["stamps"]) is (want is None)


# ---- a share count that jumps ----
def _rep(now=20e6, rng=(0.0, 0.0), paid=None):
    sh = {"before": 10e6, "after": now, "interim": now, "replaced": True, "explained_range": list(rng), "price_used": 10.0, "stock_for_companies": paid}
    return {"ticker": "AAA", "decided": {"runs": {"1": {"adjustments": {"capital_events": {"shares": sh}}}}}}


def test_a_jump_since_the_annual_report_is_told_unless_something_on_record_explains_it():
    assert "10.0M in the annual report to 20.0M" in G.share_jump({}, _rep())
    assert G.share_jump({}, _rep(), (2.0,)) is None and G.share_jump({}, _rep(now=13e6)) is None                              # a split; within 40%
    assert G.share_jump({}, _rep(rng=(4e6, 12e6))) is None and G.share_jump({}, _rep(rng=(0.1e6, 0.4e6)))                    # shares sold for cash; far too few
    assert G.share_jump({}, _rep(paid=90e6)) is None and G.share_jump({}, _rep(paid=9e6))                                   # a company paid for in shares
    assert G.share_jump({}, _rep(now=5e6)) and G.share_jump({}, {"ticker": "AAA"}) is None                                   # a reverse split; a name not valued


def test_a_quoted_count_far_from_the_valued_one_is_told_once():
    row = {"price_at_publish": 10.0, "market_cap_at_publish": 1000.0, "filed_shares": 10.0}
    rep = {"ticker": "AAA"}
    assert "10 times as many shares" in G.share_jump(row, rep) and G.share_jump(row, rep, (10.0,)) is None
    assert G.share_jump(row, rep, (), row) is None and G.share_jump(row, rep, (), dict(row, market_cap_at_publish=100.0))      # an ADS ratio known; a new jump
    assert G.share_jump(dict(row, market_cap_at_publish=135.0), rep) is None and G.share_jump(dict(row, price_at_publish=None), rep) is None


def test_the_alert_is_sent_once_and_ends_without_a_word(monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "notify_telegram", lambda text: sent.append(text) or True)
    ov = {"tickers": {"AAA": {"share_jump": "AAA: a jump"}, "BBB": {}}}
    G.tell_share_jumps(ov), G.tell_share_jumps(ov)
    assert len(sent) == 1 and "AAA: a jump" in sent[0] and alerts.open_keys("shares:") == ["shares:AAA"]
    G.tell_share_jumps({"tickers": {}})
    assert len(sent) == 1 and alerts.open_keys("shares:") == []


def test_an_alert_telegram_did_not_take_is_tried_again(monkeypatch):
    sent, up = [], [False]
    monkeypatch.setattr(alerts, "notify_telegram", lambda text: up[0] and (sent.append(text) or True))
    alerts.flag("shares:AAA", "a jump", every=timedelta(days=7))
    up[0] = True
    alerts.drop("shares:AAA")
    assert len(sent) == 1 and alerts.open_keys("shares:")
    alerts.drop("shares:AAA")
    assert not alerts.open_keys("shares:")


# ---- a deal the filings only announce ----
@pytest.fixture
def queue(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "queue.jsonl")
    monkeypatch.setattr(G, "ONDEMAND", tmp_path / "ondemand")
    return lambda: [(q["ticker"], q["source"]) for q in G.Q._jsonl(G.filing_queue_file())]


def test_a_read_set_for_a_later_day_marks_the_stock_and_waits(queue, monkeypatch):
    assert G.enqueue_event("AAA", "2099-01-06", "It buys B for $5.") and not G.enqueue_event("AAA", "2099-01-06", "again")
    mark = G.expected_event("AAA", G.Q._jsonl(G.filing_queue_file()))
    assert mark["why"] == "It buys B for $5. It is read again by 2099-01-06." and mark["id"] == "event:2099-01-06" and G.expected_event("BBB", []) is None
    claimed = []
    monkeypatch.setattr(G, "claim", lambda t: claimed.append(t) or True)
    monkeypatch.setattr(G.Q, "list_names", lambda: [])
    monkeypatch.setattr(G, "leaves_stale_names", lambda: True)
    monkeypatch.setattr(G, "method_stale", lambda: set())
    monkeypatch.setattr(G, "last_analysed", lambda: {})
    assert G.next_name() is None and not claimed
    assert G.enqueue_filing("AAA", "10-Q", "A-1") and not G.enqueue_filing("AAA", "10-Q", "A-2")                            # it does not hold a filing up
    assert G.next_name() == ("AAA", "new_filing:10-Q:A-1", "filing")
    G.drop_filing("AAA", "new_filing:10-Q:A-1")
    assert queue() == [("AAA", "event")]                                                                                  # a quarterly report is not the deal
    G.drop_filing("AAA", f"new_filing:{G.DEAL_DONE}:A-3")
    assert queue() == []


def test_the_day_comes(queue, monkeypatch):
    G.enqueue_event("AAA", "2020-01-06", "It buys B.")
    monkeypatch.setattr(G, "claim", lambda t: True)
    assert G.next_name() == ("AAA", "event:2020-01-06", "filing")
    G.drop_filing("AAA", "event:2020-01-06")
    assert queue() == []


def test_an_eight_k_on_a_completed_deal_reads_the_stock_again():
    from test_gemini_filings import hit
    row = lambda items: ("A-8", "8-K", "2026-11-05T14:00:00.000Z", "2026-11-05", items)                                  # noqa: E731
    assert hit(row("2.01,2.03,9.01")) == ("8-K 2.01", "A-8") and hit(row("2.01,2.02")) == ("8-K", "A-8") and hit(row("1.01,8.01")) is None


def test_a_note_due_this_year_is_owed_until_the_month_it_falls_due():
    """2027-01-02: on 1 January every note due that year counted as repaid, and the holders' new shares were left out of the value."""
    def note(name):
        return _doc(name, _fact("LongTermDebt", 98 * M, DebtInstrumentAxis=name))
    n = lambda name, day, html="": len(ix_figures.convertible_notes(note(name), E0, day, html))             # noqa: E731
    assert n("ConvertibleNotesDue2027Member", date(2027, 1, 2)) == 1                                        # no month known: as the filing shows it
    assert n("ConvertibleNotesMaturingInAugust2027Member", date(2027, 8, 20)) == 1 and n("ConvertibleNotesMaturingInAugust2027Member", date(2027, 9, 1)) == 0
    says = "<p>In 2020 the company sold $100 million of 1% convertible senior notes. The convertible notes will <b>mature on</b> March&#160;15, 2027, unless converted earlier.</p>"
    assert n("ConvertibleNotesDue2027Member", date(2027, 3, 1), says) == 1 and n("ConvertibleNotesDue2027Member", date(2027, 4, 1), says) == 0
    two = says + "<p>The other convertible notes are due September 1, 2027.</p>"
    assert n("ConvertibleNotesDue2027Member", date(2027, 4, 1), two) == 1                                    # which of the two is not known
    assert n("ConvertibleNotesDue2027Member", date(2028, 1, 1), says) == 0
