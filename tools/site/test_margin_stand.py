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
    assert stand([.20] * 6 + [-.05])["case"] == "fall_loss_ordinary" and stand([.20] * 6 + [.05], "commodity")["case"] == "fall_to_low"
    assert stand([.30] * 6 + [.10])["case"] == "fall_to_profit" and set(D.WHAT) == set(D.STAND)
    assert stand([-.10] * 6 + [.35])["case"] == "rise_from_loss" == stand([-.10] * 6 + [.35], "commodity")["case"]


def test_no_line_where_nothing_was_measured_or_the_margin_is_in_its_range():
    assert stand([.10] * 6 + [.19]) is None                                      # nine points
    assert stand([-.10] * 6 + [.20]) is None                                     # out of losses to a modest margin: such rises stayed whole
    assert stand([-.10] * 6 + [-.40]) is None                                    # a fall from a loss
    assert stand([.10, .10, .30], ends=ENDS[-3:]) is None                        # two earlier years
    assert stand([.10] * 6 + [.30], "real_estate") is None and stand([.10] * 6 + [.30], fy0="2026-12-31") is None


def test_the_line_says_what_the_measured_share_is_at_this_company():
    line = D.stand_line(stand([.10] * 6 + [.30]))
    assert "0.3000, 0.2000 above 0.1000, the middle of the 5 fiscal years before it" in line and "582 cases of 344 ordinary companies, rises from years with a profit, by 10 points or more" in line
    assert "of the rise, the middle company still had 87% one year later, 74% after two years, 65% after three and 71% after five" in line
    assert "a margin of 0.2740, 0.2480, 0.2300 and 0.2420 in years 1, 2, 3 and 5" in line and "Information, not an instruction" in line
    assert "one in four had 7% of it or less and one in four still had 104% or more" in line
    fall = D.stand_line(stand([.20] * 6 + [-.10], "commodity"))
    assert "0.3000 below 0.2000" in fall and "one in four had made good more than all of it and one in four still had 100% or more" in fall and "of the fall" in fall and "257 cases of 153 commodity companies, falls from years with a profit into a loss" in fall


def test_only_a_company_with_the_line_is_asked_again():
    b = dict(R0=100.0, x0=9.0, ronic0=.26)
    st = stand([.10] * 6 + [.30])
    assert "margin_stand" not in D.seen_by_read(b) and D.same_to_the_read(D.seen_by_read(b), D.seen_by_read(dict(b, margin_stand=None)))
    assert not D.same_to_the_read(D.seen_by_read(b), D.seen_by_read(dict(b, margin_stand=st)))
    assert D.same_to_the_read(D.seen_by_read(dict(b, margin_stand=st)), D.seen_by_read(dict(b, margin_stand=dict(st, margin=.30 + 1e-12))))
