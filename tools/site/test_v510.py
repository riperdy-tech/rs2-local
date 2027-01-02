"""decided.v5.10: the top label also needs the value to stay above the price at the profit that companies this cheap went on to earn (operator 2027-01-02)."""
import json

import pytest

import decided_value as D
import gemini_ondemand as G
import news_watch as N
from qwen_c.value import stress

PROB = {"bear": .25, "base": .5, "bull": .25}


def _row(price=12.0, **k):
    return {"valued": True, "price_at_publish": price, "value_bear": 18.0, "value_base": 20.0, "value_bull": 22.0, "value_per_filed_share": {"base": 20.0},
            "seed_base": {"1": 20.0, "2": 20.0}, "family": "operating", **k}


def test_the_top_label_needs_the_stress_value_above_the_price():
    assert G.verdict(_row(stress_value=12.01), .1, PROB)[0] == "BUY"
    v, why, a = G.verdict(_row(stress_value=12.0), .1, PROB)
    assert v == "WATCH" and "not above the price" in why and a > 4


@pytest.mark.parametrize("why, label", [("years", "WATCH"), ("profit", "WATCH"), ("kind", "BUY"), ("old", "BUY"), (None, "BUY")])
def test_a_record_too_thin_to_test_does_not_get_it_and_other_kinds_of_company_do(why, label):
    assert G.verdict(_row(stress_missing=why), .1, PROB)[0] == label


def test_lower_labels_are_untouched():
    assert G.verdict(_row(25.0, stress_value=1.0), .1, PROB)[0] == "AVOID"
    assert G.verdict(_row(19.0, stress_value=1.0), .1, PROB)[1].endswith("(BUY needs 4 or more)")


def _rec(top):
    t = stress.traits({f"{y}-12-31": 1e9 for y in range(2021, 2026)}, {f"{y}-12-31": 1e8 for y in range(2021, 2026)}, "2025-12-31", "operating", 1e9, 0.0)
    return stress.record(t, 1e9, {"rev_growth": [.0] * 5, "op_margin": [.1] * 5, "long_run_op_margin": .1}, lambda i: top * i["op_margin"][-1] / .1)


def test_the_stress_value_is_the_mean_of_the_runs_in_the_quoted_unit():
    row = _row(market_cap_at_publish=1e13, value_per_filed_share={"base": 10.0}, decided={"runs": {"1": {"stress": _rec(8.0)}, "2": {"stress": _rec(12.0)}}})
    assert G.stress_of(row, -2.9) == (pytest.approx(20.0), None)                                   # two filed shares to a quoted one, and a price that asks for no cut
    assert G.stress_of(dict(row, family="bank"), -2.9) == (None, "kind")
    assert G.stress_of(dict(row, decided={"runs": {"1": {"stress": _rec(8.0)}, "2": {}}}), -2.9) == (None, "old")
    assert G.stress_of(dict(row, decided={"runs": {"1": {"stress": _rec(8.0)}, "2": {"stress": {"missing": "years"}}}}), -2.9) == (None, "years")


def test_the_markets_middle_comes_from_the_sites_own_list(tmp_path, monkeypatch):
    monkeypatch.setattr(G.paths, "resolve", lambda k: tmp_path)
    assert G.market_middle([]) == (stress.table()["market"]["middle"], 0)
    years = {str(y): {"revenue": 1e9, "operating_income": 1e8, "cash": 0, "borrowings_total": 0.0} for y in range(2020, 2026)}
    (tmp_path / "fundamentals_history.json").write_text(json.dumps({f"T{i}": years for i in range(900)}))
    rows = [{"symbol": f"T{i}", "marketCap": 2e9, "sector": "Real Estate" if i < 50 else "Industrials"} for i in range(900)]
    mid, n = G.market_middle(rows)
    assert n == 850 and mid == pytest.approx(-2.995732273553991)


def test_other_rates_move_the_stress_value_with_the_value():
    assert G._stress_moved(_row(stress_value=15.0), 10.0) == {"stress_value": 7.5}
    assert G._stress_moved(_row(), 10.0) == {"stress_value": None}


def test_no_news_lifts_a_stock_the_stress_value_holds():
    s = {"verdict": "WATCH", "alpha_pts": 6.0, "ke": .1, "value_per_filed_share": {"base": 20.0}, "price_at_publish": 12.0, "value_base": 20.0, "seed_base": {"1": 20.0, "2": 20.0},
         "price_at_buy_chance": 11.0}
    assert N.verdict_moves(s)["up"] == pytest.approx(12 / 11 - 1)
    assert N.verdict_moves(dict(s, stress_value=9.0))["up"] is None and N.verdict_moves(dict(s, stress_missing="years"))["up"] is None
    assert N.verdict_moves(dict(s, stress_value=13.0))["up"] == pytest.approx(12 / 11 - 1)


def test_the_record_uses_pretax_income_before_interest_where_no_operating_income_is_filed(monkeypatch):
    c = lambda m: {"values": [{"end": f"{y}-12-31", "value": v} for y, v in m.items()]}  # noqa: E731
    f = {"revenue": c({y: 1e9 for y in range(2021, 2026)}), "pretax_income": c({y: 8e7 for y in range(2021, 2026)}), "interest_expense": c({y: 2e7 for y in range(2021, 2026)}), "_sic": "3500"}
    monkeypatch.setattr(D, "value_inputs", lambda b, r, j: (100 * j["op_margin"][-1], None))
    rec = D.stress_record(f, {"R0": 1e9, "fy0": "2025-12-31", "debt0": 5e8, "excess_cash": 1e8}, .09, {"rev_growth": [0.0] * 5, "op_margin": [.1] * 5, "long_run_op_margin": .1}, "operating")
    assert rec["traits"]["average"] == pytest.approx(.1) and rec["traits"]["net_debt"] == 4e8 and rec["values"][-1] == pytest.approx(10.0)
