"""The record's line on a base-year margin far from the company's own earlier years (decided.v5.0, 2026-12-29)."""
import pytest

import decided_value as D

ENDS = [f"{y}-12-31" for y in range(2019, 2026)]


def facts_of(margins, ends=ENDS):
    s = lambda vs: {"values": [{"end": e, "value": v, "tag": "T"} for e, v in zip(ends, vs)]}                                      # noqa: E731
    return {"revenue": s([100.0] * len(margins)), "operating_income": s([100.0 * m for m in margins])}


def stand(margins, family="operating", fy0="2025-12-31", ends=ENDS):
    return D.margin_stand(facts_of(margins, ends), {"fy0": fy0}, family)


def test_a_rise_and_a_fall_get_the_case_they_were_measured_as():
    assert stand([.5, .5, .10, .12, .08, .10, .25]) == {"margin": .25, "middle": pytest.approx(.10), "years": 5, "case": "rise_ordinary"}         # 2019 is out of the window
    assert stand([.10] * 6 + [.25], "commodity")["case"] == "rise_commodity"
    assert stand([.20] * 6 + [-.06])["case"] == "fall_loss_ordinary" and stand([.20] * 6 + [-.04])["case"] == "fall_even_ordinary"
    assert stand([.20] * 6 + [.04], "commodity")["case"] == "fall_even_commodity" and stand([.30] * 6 + [.10])["case"] == "fall_profit_ordinary"
    assert {D.WHAT.get(c) or D.WHAT[c.rsplit("_", 1)[0]] for c in D.STAND} == set(D.WHAT.values())
    assert stand([-.10] * 6 + [.35])["case"] == "rise_from_loss" == stand([-.10] * 6 + [.35], "commodity")["case"]


def test_no_line_where_nothing_was_measured_or_the_margin_is_in_its_range():
    assert stand([.10] * 6 + [.19]) is None                                      # nine points
    assert stand([-.10] * 6 + [.20]) is None                                     # out of losses to a modest margin: such rises stayed whole
    assert stand([-.10] * 6 + [-.40]) is None                                    # a fall from a loss
    assert stand([.10, .10, .30], ends=ENDS[-3:]) is None                        # two earlier years
    assert stand([.10] * 6 + [.30], "real_estate") is None and stand([.10] * 6 + [.30], fy0="2026-12-31") is None


def test_the_line_says_what_the_measured_share_is_at_this_company():
    line = D.stand_line(stand([.10] * 6 + [.30]))
    assert "0.3000, 20 points above 0.1000, the middle of the 5 fiscal years before it" in line and "582 cases of 344 ordinary companies, rises from years with a profit;" in line
    assert "still had 87% of the gap one year later, 74% after two years and 65% after three; after three years one in four had 7% of it or less and one in four still had 104% or more" in line
    assert "a margin of about 23% in year 3, under 11% for one in four and above 31% for one in four" in line and "Information, not an instruction" in line
    fall = D.stand_line(stand([.20] * 6 + [-.10], "commodity"))                                                     # the quarter that came back furthest is the high one
    assert "30 points below 0.2000" in fall and "228 cases of 149 commodity companies, falls from years with a profit to a loss of over 5% of sales" in fall
    assert "one in four had all of it closed and more" in fall and "about 11% in year 3, under -10% for one in four and above 24% for one in four" in fall
    assert "74 cases of 53 companies, rises to a margin of 30% or more from years of losses;" in D.stand_line(stand([-.10] * 6 + [.35]))


def test_only_a_company_with_the_line_is_asked_again():
    b = dict(R0=100.0, x0=9.0, ronic0=.26)
    st = stand([.10] * 6 + [.30])
    assert "margin_stand" not in D.seen_by_read(b) and D.same_to_the_read(D.seen_by_read(b), D.seen_by_read(dict(b, margin_stand=None)))
    assert not D.same_to_the_read(D.seen_by_read(b), D.seen_by_read(dict(b, margin_stand=st)))
    assert D.same_to_the_read(D.seen_by_read(dict(b, margin_stand=st)), D.seen_by_read(dict(b, margin_stand=dict(st, margin=.30 + 1e-12))))
