"""decided.v5.3 (2026-12-30): a capital event since the base year given as the exact sum of amounts printed in its quotes counts, and its parts are kept."""
from decimal import Decimal

import decided_value as D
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
