"""decided.v5.3 (2026-12-30): a capital event since the base year given as the exact sum of amounts printed in its quotes counts, and its parts are kept."""
import json
from decimal import Decimal
from pathlib import Path

import pytest

import decided_value as D
import test_audit_v39 as A39
from test_audit_v39 import M
from test_decided_value import Q3END

ROW = {"id": "F3", "quote": "Proceeds from disposal of vessels | 247,177,233 | 11,000,000"}
SAID = {"id": "P4", "quote": "receiving total sale proceeds, net of commission, of $167.4 million."}
parts = lambda v, scale, *quotes: D.summed_parts(Decimal(v), scale, list(quotes))      # noqa: E731
amounts = lambda *a: [p["amount"] for p in parts(*a) or []]                            # noqa: E731


def test_a_statement_row_and_a_sentence_add_up():
    assert parts("414577233", "units", ROW, SAID) == [{"amount": 247177233.0, "id": "F3", "row": True}, {"amount": 167.4e6, "id": "P4", "row": False}]
    paid = {"id": "F3", "quote": "Acquisition of business, net of cash acquired | (391,845) | 0"}
    owed = {"id": "P4", "quote": "it had $338.6 million of non-recourse funding debt that remained in place"}
    assert amounts("730445", "thousands", paid, owed) == [391845e3, 338.6e6]
    assert amounts("730.4", "millions", paid, owed) == [391845e3, 338.6e6]                      # given rounded: within half of its last digit
    assert amounts("948600000", "units", {"id": "F3", "quote": "Cash disbursed | 391,845 | 0"}, {"id": "F3", "quote": "assumed $556,755,000 of secured debt"}) == [391845e3, 556755e3]


def test_two_amounts_of_one_sentence_add_up_and_two_cells_of_one_row_do_not():
    assert amounts("3.9", "billions", {"id": "P1", "quote": "$2.2 billion in cash and the assumption of $1.7 billion of indebtedness"}) == [2.2e9, 1.7e9]
    assert parts("258177233", "units", ROW) is None                                             # this year's figure and last year's


def test_what_is_not_the_exact_sum_is_none():
    assert parts("414577234", "units", ROW, SAID) is None
    assert parts("730500", "thousands", ROW, SAID) is None
    assert parts("247177233", "units", ROW) is None                                             # one amount is no sum
    assert parts("265.6", "millions", {"id": "P1", "quote": "for $247.1 million and 18.5 million common shares"}) is None      # a number of shares is no money


def test_the_sum_is_an_event_and_other_items_keep_the_one_number_rule():
    texts = {q["id"]: q["quote"] for q in (ROW, SAID)}
    fig = {"value": 414577233, "scale": "units", "quotes": [ROW, SAID]}
    obj = {"since_base_year": {"interim_date": Q3END, **{k: None for k in D.SINCE_KEYS}, "disposals_received": fig}}
    problems, read = D.read_events(obj, {"fy0": "2025-12-31"}, texts, Q3END, xbrl=True)
    got = D.resolve_events({"found": True, "end": Q3END, "events": {}}, read)["figures"]["disposals_received"]
    assert problems == [] and read["dropped"] == [] and got["amount"] == 414577233.0 and got["source"] == "read" and [p["row"] for p in got["parts"]] == [True, False]
    obj["since_base_year"].update(disposals_received=None, shares_outstanding=fig)
    assert D.read_events(obj, {"fy0": "2025-12-31"}, texts, Q3END, xbrl=True)[1]["dropped"] == ["shares_outstanding"]
    assert D._checked_item(dict(fig, what="cash"), "cash_not_free", texts)[1] is None


def test_what_came_in_after_the_interim_balance_is_not_held_to_it():
    bal = {"cash": 300.0, "st": 0.0, "debt": 100.0, "end": Q3END}
    base = {"debt0": 100.0, "capital": {"market_cap": 1000.0, "price": 10.0, "balance": bal}}
    ev = lambda **f: {"figures": {"special_distributions": {"amount": 0.0}, "disposals_received": f}}       # noqa: E731
    a = {"excess_cash": 450.0}
    row, said = {"amount": 250.0, "id": "F3", "row": True}, {"amount": 100.0, "id": "P4", "row": False}
    D.capital_position(base, a, ev(amount=350.0, parts=[row, said]))
    assert a["excess_cash"] == 400.0                                                            # 450 - 100 later - 100 debt against 200 filed: 50 over
    a = {"excess_cash": 450.0}
    D.capital_position(base, a, ev(amount=350.0))
    assert a["excess_cash"] == 300.0                                                            # one printed figure: held whole, as before
    a = {"excess_cash": 450.0}
    D.capital_position(base, a, ev(amount=140.0, parts=[dict(row, amount=40.0), said]))
    assert a["excess_cash"] == 450.0                                                            # sold by the interim: under 5% of the market value


# ---- debt that came with a business bought; the growth it brought ----------------------------------------------------------------------
BAL = {"cash": 50.0, "st": 0.0, "debt": 600.0, "end": Q3END, "debt_then": 100.0, "financing": -120.0, "free_cash": 100.0, "dividends": 20.0}


def deal(paid=40.0, stock=200.0, **bal):
    base = {"debt0": 100.0, "capital": {"market_cap": 1000.0, "price": 10.0, "balance": dict(BAL, **bal), "dividends": {"per_share": 0.2}}}
    ev = {"figures": {k: {"amount": 0.0} for k in D.EVENT_KEYS}, "stock_for_companies": stock}
    ev["figures"]["acquisitions_paid"]["amount"] = paid
    a = {"excess_cash": 80.0 - paid}
    return D.capital_position(base, a, ev), a


def test_notes_that_came_with_a_merger_paid_in_shares_are_debt():
    rec, a = deal()                                      # 500 more debt, though 100 was paid back (financing -120 with 20 of dividends): 600 came along
    t = rec["debt_taken_over"]
    assert t["debt_beyond_borrowing"] == 600.0 and t["net_cash_short_by"] == (40.0 - 100.0 + 100.0) - (50.0 - 600.0 + 20.0) and t["amount"] == 570.0
    assert a["excess_cash"] == 40.0 - 570.0 - 20.0       # the 550 net debt filed, before the 100 earned since (the forecast's year 1 holds it), with the 100 of debt the base carries


def test_a_buyer_who_borrowed_for_it_took_no_debt_over():
    rec, a = deal(paid=240.0, stock=0.0, debt=350.0, financing=230.0, cash=20.0, free_cash=-50.0)       # a weak season took 50
    assert "debt_taken_over" not in rec and a["excess_cash"] == 80.0 - 240.0 - 20.0
    assert "debt_taken_over" not in deal(paid=10.0, stock=0.0)[0] and "debt_taken_over" not in deal(financing=None)[0] and "debt_taken_over" not in deal(free_cash=None)[0]


def test_the_growth_that_came_with_a_business_takes_no_working_capital():
    assert D.bought_revenue({"growth_from_deals": [0.5, 0.04]}, [100.0, 160.0, 170.0]) == [50.0, 6.4, 0.0, 0.0, 0.0]
    assert D.bought_revenue({}, [100.0, 160.0]) == D.bought_revenue({"growth_from_deals": None}, [100.0, 160.0]) == [0.0] * 5
    shape = lambda g: D._since_shape({"since_base_year": {"interim_date": Q3END, "growth_from_deals": g}})      # noqa: E731
    assert shape(None) == shape([0.85, 0]) == shape([-0.1, -0.02]) == [] and shape([85.7, 4.5]) and shape([0.1]) and shape("0.1")
    sby = {"interim_date": Q3END, **{k: None for k in D.SINCE_KEYS}}
    for given in ({}, {"growth_from_deals": None}, {"growth_from_deals": [0.5, 0.04]}):
        read = D.read_events({"since_base_year": dict(sby, **given)}, {"fy0": "2025-12-31"}, {}, Q3END)[1]
        got = D.resolve_events({"found": True, "end": Q3END, "events": {}, "assets": {"plant": None}}, read)
        assert got["growth_from_deals"] == given.get("growth_from_deals") and got["asked_growth_from_deals"] == bool(given) and got["assets"] == {"plant": None}


def test_cash_paid_for_shares_is_one_printed_line():
    texts = {q["id"]: q["quote"] for q in (ROW, SAID)}
    obj = {"since_base_year": {"interim_date": Q3END, **{k: None for k in D.SINCE_KEYS}, "buybacks_paid": {"value": 414577233, "scale": "units", "quotes": [ROW, SAID]}}}
    assert D.read_events(obj, {"fy0": "2025-12-31"}, texts, Q3END, xbrl=True)[1]["dropped"] == ["buybacks_paid"]


# ---- what pension and retiree plans owe (v5.6) ----

def test_the_plans_deficit_is_charged_after_tax_and_after_what_is_set_aside():
    got = {"value": 794.0, "set_aside": 0.0, "end": Q3END}
    q = D.pension_charge(got, 998.0)
    assert q["charge"] == pytest.approx(794.0 * (1 - D.tracked.TAX_LEVEL)) and q["owed"] == 794.0
    assert D.pension_charge(dict(got, value=545.0, set_aside=541.0), 3759.0) is None and D.pension_charge(dict(got, set_aside=900.0), 998.0) is None      # covered, more than covered
    assert D.pension_charge(got, 80000.0) is None and D.pension_charge(None, 998.0) is None and D.pension_charge(got, None) is None                      # under 1% of the market value


def test_a_claim_is_taken_off_after_the_net_cash_was_held_against_the_filed_one():
    bal = {"cash": 300.0 * M, "st": 0.0, "debt": 20.0 * M, "end": Q3END}
    plain = A39._b(excess_cash=5 * M)
    plain = dict(plain, capital=dict(plain["capital"], balance=bal))
    owed = dict(plain, capital=dict(plain["capital"], pension={"owed": 10 * M, "set_aside": 0.0, "charge": 8 * M, "end": Q3END}, disputed_tax={"charge": 1 * M}))
    sold = A39._events(disposals_received=400 * M)                                               # more than the interim's balance shows: held to it
    (a0, r0), (a1, r1) = D.adjust_base(plain, None, 0.0, sold), D.adjust_base(owed, None, 0.0, sold)
    assert r0["capital_position"]["disposal_held_to_interim"] == r1["capital_position"]["disposal_held_to_interim"] and r1["pension"]["charge"] == 8 * M and "pension" not in r0
    assert a1["excess_cash"] == pytest.approx(a0["excess_cash"] - 9 * M)


# ---- what the insurers inside a company must hold (v5.7) ----
def _hold(claims=170e6, policies=50e6, capital=230e6, required=90e6, invested=120e6, receivable=0.0, reserves=0.0):
    return {"claims": claims, "policies": policies, "reserves": reserves, "capital": capital, "required": required, "receivable": receivable, "invested": invested, "end": "2025-12-31"}


def test_the_cash_behind_the_claims_and_the_capital_of_its_insurers_is_not_free():
    two = lambda excess=354e6, mc=900e6, **k: (lambda q: q and (q["cash"], q["grows"]))(D.insurers_cash(_hold(**k), excess, mc))          # noqa: E731
    assert two() == (330e6, 450e6) and D.insurers_cash(_hold(), 354e6, None)["needed"] == 450e6                    # the long-term investments back it first
    assert two(200e6) == (200e6, 320e6) and two(invested=900e6) == (0.0, 450e6)                                      # never more than there is; all of it in investments
    assert two(receivable=100e6, reserves=10e6) == (340e6, 350e6)                                                    # premiums receivable carry part of the capital already
    assert D.insurers_cash(_hold(capital=None), 354e6, 900e6)["capital"] == pytest.approx(1.86 * 90e6) and D.insurers_cash(None, 354e6, 900e6) is None


def test_claims_owed_without_an_insurer_count_where_they_are_material():
    owed = lambda mc: D.insurers_cash(_hold(capital=None, required=None, policies=0.0, invested=0.0), 354e6, mc)          # noqa: E731
    assert (owed(900e6)["cash"], owed(900e6)["grows"], owed(900e6)["capital"]) == (170e6, 170e6, 0.0) and owed(9000e6) is None and owed(None) is None


def test_its_insurers_cash_leaves_the_free_cash_and_grows_with_the_revenue():
    base = {"R0": 2000e6, "excess_cash": 354e6, "k0": 30e6, "x0": 60e6, "tau": 0.25, "w": -0.06, "bill_rate": 0.04, "cash_interest_pretax": 14.16e6, "k0_interest": 0.0, "stamps": [], "debt0": 0.0}
    ins = D.insurers_cash(_hold(), 354e6, 900e6)
    a, adj = D.adjust_base(dict(base, capital={"insurers": ins}), None)
    assert a["excess_cash"] == pytest.approx(24e6) and a["w"] == pytest.approx(-0.06 + 450 / 2000)
    assert a["k0"] == pytest.approx(30e6 - 330e6 * 0.04) and a["x0"] == pytest.approx(60e6 + 330e6 * 0.04 * 0.75) and adj["insurers"]["charge"] == 330e6
    named = {"amount": 100e6, "what": "customers' cash", "quotes": []}                                              # part of it named by the read: taken out once
    b, adj2 = D.adjust_base(dict(base, capital={"insurers": ins}), named)
    assert (b["excess_cash"], b["w"], b["x0"]) == pytest.approx((a["excess_cash"], a["w"], a["x0"])) and adj2["insurers"]["charge"] == 230e6
    c, _ = D.adjust_base(dict(base, capital={"insurers": None}), None)
    assert (c["excess_cash"], c["w"], c["k0"]) == (354e6, -0.06, 30e6)


# ---- one-off items against the price (v5.8) ----
def test_a_one_off_gain_is_seen_beside_a_boom_years_value(monkeypatch):
    b = {"k0": -520.0, "nonop": {"history": {"2023": 50.0, "2024": -12.0, "2025": 10.0, "2026": -520.0}, "k_other0": -520.0}}
    monkeypatch.setattr(D.checks, "_neutral_op", lambda b, bar, r: (1500.0 - b["k0"] * 0.05,))            # the boom year's margin for ever: seventeen times the price
    assert D.nonop_profile(b, {}, 0.09, 88.0)["spike"] and not D.nonop_profile(b, {}, 0.09, 1500.0)["spike"]       # a quarter of the price; 2% of a price that agrees with the value
    assert D.nonop_profile(b, {}, 0.09, None)["impact_median_prior"] == pytest.approx(530 * 0.05 / 1526)           # no price: against the value, as before
    vf = lambda k: 1500.0 + (0.0 if k is None else k)          # noqa: E731
    assert D.nonop_impact(vf, 100.0, 50.0, 0.0) == pytest.approx(50 / 1500) and D.nonop_impact(vf, 100.0, 50.0, 0.0, by_price=True) == 0.5       # after the read: the larger of the two, as before


# ---- a fault of our own takes no report away (2026-12-30) ----
CORRUPT = "packet refused: qwen_c.sec_store.StoreCorrupt: receipts.jsonl line 7 is not a receipt (a torn append?)"


def test_a_fault_of_our_own_leaves_the_earlier_report_and_stops_the_worker(tmp_path, monkeypatch):
    import gemini_ondemand as G
    told = {}
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(G, "log", lambda *a: None)
    monkeypatch.setattr(G.alerts, "flag", lambda key, text, **k: told.__setitem__(key, text))
    good = lambda t: G._write_report({"ticker": t, "date": "2026-12-20T00:00:00Z", "analysis": "complete", "valued": True, "value": 5.0})          # noqa: E731
    read = lambda t: json.loads((tmp_path / f"{t}.json").read_text(encoding="utf-8"))                                                       # noqa: E731
    assert G.own_fault(CORRUPT) and G.own_fault("pipeline error: KeyError: 'x'") and not G.own_fault("packet refused: qwen_c.packet.PacketRefused: [no_cik] none") and not G.own_fault(None)
    faults = []
    for n, t in enumerate(("AAA", "BBB", "CCC")):
        good(t)
        st = G.refusal(t, "list", "2026-12-30T00:00:00Z", CORRUPT)
        assert st == "kept" and read(t)["value"] == 5.0 and read(t)["valued"] and G.faulted(t, st, faults) is (n == 2)
    assert told["own_fault"].startswith("Site worker: it stopped") and "defect:AAA" not in told                           # one message, not one a stock
    faults = ["AAA"]
    good("DDD")
    assert G.faulted("DDD", "ok", faults) is False and faults == [] and told["own_fault"] is None                          # the next name went through: the fault is that stock's
    assert "keeps its earlier report" in told["defect:AAA"] and told["defect:DDD"] is None
    assert G.refusal("EEE", "list", "2026-12-30T00:00:00Z", CORRUPT) == "refused" and read("EEE")["valued"] is False         # no earlier report: the refusal is written
    assert G.refusal("DDD", "list", "2026-12-30T00:00:00Z", "packet refused: qwen_c.packet.PacketRefused: [no_cik] none") == "refused"


def test_one_worker_at_a_time_builds_and_publishes(tmp_path, monkeypatch):
    """Three workers built the site files in the same minute; one emptied the folder under the others and two died (2026-12-31)."""
    import subprocess
    import sys
    import gemini_ondemand as G
    from qwen_c import sec_store
    sent, told, one = [], [], sec_store.one_at_a_time
    monkeypatch.setattr(G, "SITE", tmp_path)
    monkeypatch.setattr(G, "log", told.append)
    monkeypatch.setattr(G.alerts, "flag", lambda *a, **k: None)
    monkeypatch.setattr(G, "_publish", sent.append)
    monkeypatch.setattr(G.sec_store, "one_at_a_time", lambda path, tries: one(path, 1))
    due = tmp_path / "publish_due"
    due.touch(), G.publish_when_due()                                            # its own lock does not stop it twice
    assert sent == [False] and not due.exists()
    other = subprocess.Popen([sys.executable, "-c", "import sys\nfrom pathlib import Path\nfrom qwen_c import sec_store\nwith sec_store.one_at_a_time(Path(sys.argv[1]), 1):\n    print('in', flush=True); sys.stdin.read()",
                              str(tmp_path / "publishing.lock")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=Path(__file__).resolve().parents[2])
    assert other.stdout.readline().strip() == b"in"
    try:
        due.touch(), G.publish_when_due()
        assert sent == [False] and due.exists() and "held by another program" in told[-1]        # it waits, says so, and stays due
        with pytest.raises(SystemExit):
            G.publish()
    finally:
        other.kill(), other.wait()
    G.publish_when_due()                                                         # the lock goes with the process that held it
    assert sent == [False, False] and not due.exists()


def test_the_worker_publishes_in_batches(tmp_path, monkeypatch):
    """The site's host builds 100 updates a day; one after every stock went over it (2026-12-30)."""
    import os
    import time
    import gemini_ondemand as G
    sent = []
    monkeypatch.setattr(G, "SITE", tmp_path)
    monkeypatch.setattr(G, "log", lambda *a: None)
    monkeypatch.setattr(G.alerts, "flag", lambda *a, **k: None)

    def publish(again=False, fail=False):
        if fail:
            raise SystemExit("ABORT: push failed")
        sent.append(again)
        (tmp_path / "published_at").touch()
    monkeypatch.setattr(G, "publish", publish)
    due = tmp_path / "publish_due"
    G.publish_when_due(at_once=True)
    assert sent == []                                                            # nothing is due
    due.touch(), G.publish_when_due()
    assert len(sent) == 1 and not due.exists()
    due.touch(), G.publish_when_due()
    assert len(sent) == 1 and due.exists()                                       # minutes later: it waits
    G.publish_when_due(at_once=True)
    assert len(sent) == 2 and not due.exists()                                   # the operator asked for the stock
    old = time.time() - G.PUBLISH_GAP.total_seconds() - 1
    due.touch(), os.utime(tmp_path / "published_at", (old, old)), G.publish_when_due()
    assert len(sent) == 3
    os.utime(tmp_path / "published_at", (old, old)), G.publish_when_due(again=True)
    assert sent == [False, False, False, True] and not due.exists()              # nothing is due, but the host refused the last one
    due.touch(), os.utime(tmp_path / "published_at", (old, old))
    monkeypatch.setattr(G, "publish", lambda again: publish(fail=True))
    G.publish_when_due()
    assert due.exists()                                                          # a failed one stays due
    monkeypatch.setattr(G, "publish", publish)
    (tmp_path / "publish_hold.txt").write_text("2999-01-01T00:00:00Z", encoding="utf-8")
    G.publish_when_due(), G.publish_when_due(at_once=True)
    assert due.exists() and len(sent) == 4                                       # and one on hold, for which nothing is built
