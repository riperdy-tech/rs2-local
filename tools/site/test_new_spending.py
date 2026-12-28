"""One question back where a forecast's own new plant earns less than its cost at a steady margin (decided.v5.0, 2026-12-29)."""
import pytest

import decided_value as D
from test_decided_value import arrange, reply, run

B = {"R0": 1000.0, "oi0": 250.0, "tau": .20, "delta": .5, "kd": .05}


def spend(growth=.05, margin=.25, capex=.40, da=200.0, b=B):
    return D.new_spending(b, .08, {"rev_growth": [growth] * 5, "op_margin": [.25] * 4 + [margin], "capex_to_revenue": capex}, {"da_path": [da] * 5})


def test_what_the_new_plant_earns_is_measured_only_at_a_steady_margin_and_for_real_spending():
    q = spend()                                                                  # sales 5,802 over five years; 2,321 spent less 1,000 written off
    assert q["net"] == pytest.approx(1320.8, abs=.1) and q["made"] == pytest.approx(250 * (1.05 ** 5 - 1) * .8) and q["earns"] == pytest.approx(.0418, abs=1e-4)
    assert q["cost"] == pytest.approx(.08 * .5 + .05 * .8 * .5)
    assert spend(growth=.10) is None                                             # 122 on 1,686: earns its 6%
    assert spend(capex=.21) is None                                              # 4% of sales beyond depreciation
    assert spend(margin=.22) is None and spend(margin=.28) is None               # a margin on its way elsewhere says nothing about new plant
    assert spend(b=dict(B, oi0=None)) is None and spend(growth=-.02)["made"] < 0


def test_the_question_names_the_three_inputs_and_the_two_rates():
    t = D.spending_question(spend())
    assert "4.2% on that spending" in t and "ask 6.0%" in t and all(k in t for k in ("rev_growth", "op_margin", "capex_to_revenue")) and "above the base year's" in t
    assert "below the base year's" in D.spending_question(spend(growth=-.02))


def test_it_is_asked_once_and_an_answer_that_keeps_its_inputs_is_accepted_and_flagged(tmp_path, monkeypatch):
    q = {"net": 9e6, "share": .1, "made": 1e6, "earns": .11, "cost": .20}
    monkeypatch.setattr(D, "new_spending", lambda *a: q)
    packet, _b, _bar, sent, _ = arrange(tmp_path, monkeypatch, [reply(), reply()])
    r = run(tmp_path, packet)
    assert r["status"] == "ok" and r["checked_attempt"] == 2 and len(sent) == 2 and r["attempts"][0]["problems"] == [D.spending_question(q)]
    assert any(x.startswith("new_spending_below_cost: the forecast's new plant earns 11.0% after tax against 20.0%") for x in r["decided"]["flags"])
