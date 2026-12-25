"""decided.v4.0 (operator and outside review 2026-12-24): the BUY rule's chance, what it does to the news watch, the tax path and the similar cases of a run, the
monthly market premium and its alarms. Generic names and synthetic numbers only."""
import json
from datetime import datetime, timezone

import pytest

import decided_value as D
import gemini_ondemand as G
import news_watch as N
import test_decided_value as TD
import watch
from qwen_c.tests import test_value_checks as C
from qwen_c.value import coe, desk, ranges, tracked
from tools import market_premium as MP
from tools import reference_closure as RC

PROB = {"bear": 0.25, "base": 0.5, "bull": 0.25}


def dist(lo, hi, zero=0.0):
    return {"grid": [lo + (hi - lo) * k / 100 for k in range(101)], "zero": zero}


def row(dists, base=140.0, price=100.0, k=1.0):
    vals = {"bear": base * 0.8, "base": base, "bull": base * 1.2}
    return {"valued": True, "price_at_publish": price, **{f"value_{n}": x * k for n, x in vals.items()}, "value_per_filed_share": vals, "seed_base": {"1000": base, "3000": base},
            "decided": {"distributions": dists}}


# ---- the BUY rule ----

def test_a_buy_needs_the_value_above_the_price_in_65_percent_of_the_cases():
    v, why, a = G.verdict(row([dist(60, 180)] * 2), 0.09, PROB)
    assert v == "BUY" and a > 4 and why.endswith("the value is above the price in 67% of similar cases")
    v, why, a = G.verdict(row([dist(60, 160)] * 2), 0.09, PROB)
    assert v == "WATCH" and a > 4 and why.endswith("the value is above the price in 60% of similar cases (BUY needs 65% or more)")
    assert G.verdict(row([dist(60, 180), dist(60, 150)]), 0.09, PROB)[0] == "WATCH"                     # the mean of the two runs: 61%
    assert G.verdict(row(None), 0.09, PROB)[0] == "BUY"                                                   # a value made before v4.0, until it is valued again
    assert G.verdict(row([dist(0, 300)] * 2, base=90.0), 0.09, PROB)[0] == "AVOID"                        # the chance never lifts a verdict


def test_the_chance_is_read_in_the_quoted_unit():
    r = row([dist(60, 180)] * 2, k=0.5, price=50.0)                                                      # two quoted units to a filed share
    chance, at = G.chance_of(r)
    assert chance == pytest.approx(2 / 3, abs=1e-3) and at == pytest.approx(0.5 * (60 + 0.35 * 120), abs=1e-3)


def test_the_overlay_row_carries_the_chance_and_not_the_distributions():
    r = dict(row([dist(60, 180)] * 2), tax_range={"rate": 0.2, "distributions_alt": [dist(1, 2)] * 2}, chance_above_price=0.67)
    out = G.overlay_row(r)
    assert out["chance_above_price"] == 0.67 and "distributions" not in json.dumps(out) and r["tax_range"]["distributions_alt"]


def test_the_news_watch_sizes_a_move_of_the_verdict_by_the_chance_too():
    s = {"verdict": "BUY", "alpha_pts": 12.0, "ke": 0.09, "value_base": 140.0, "value_per_filed_share": {"base": 140.0}, "seed_base": {"1000": 140.0, "3000": 140.0}, "price_at_publish": 100.0}
    by_return = N.verdict_moves(s)["down"]
    assert by_return < -0.1 and N.verdict_moves(dict(s, price_at_buy_chance=102.0))["down"] == pytest.approx(100 / 102 - 1)      # a 2% lower value takes the chance under 65%
    assert N.verdict_moves(dict(s, price_at_buy_chance=1000.0))["down"] == by_return
    w = dict(s, verdict="WATCH", price_at_buy_chance=80.0)
    assert N.verdict_moves(w)["up"] == pytest.approx(0.25) and N.verdict_moves(dict(w, price_at_buy_chance=0.0))["up"] is None
    assert N.grade({"value_effect": 30, "direction": "better"}, w)[0] is True and N.grade({"value_effect": 30, "direction": "better"}, dict(w, price_at_buy_chance=0.0))[0] is False


# ---- a run ----

@pytest.mark.tracked
def test_a_run_moves_the_tax_rate_and_the_cost_of_debt_and_records_both(tmp_path, monkeypatch):
    packet, b, *_ = TD.arrange(tmp_path, monkeypatch, [TD.reply()])
    res = TD.run(tmp_path, packet)
    tp, dt = res["decided"]["tax_path"], res["decided"]["debt"]
    assert res["status"] == "ok" and tp["from"] == b["tau"] and tp["basis"] == "three_years" and tp["to"] == pytest.approx(tp["weight"] * b["tau"] + (1 - tp["weight"]) * tracked.TAX_LEVEL)
    assert dt["kd_from"] == pytest.approx(b["kd"]) and dt["owed"][0] == pytest.approx(b["k0_interest"] / b["kd"])
    key = res["base"]["range_key"]
    assert key["group"] == "ordinary" and key["swing"] is not None and key["version"] == ranges.VERSION


def test_shipping_and_real_estate_keep_their_own_tax_law():
    f = dict(C.facts(), _sic="4412")
    tax = f["tax_provision"]
    f["tax_provision"] = dict(tax, values=[dict(v, value=v["value"] * k) for v, k in zip(tax["values"], (1, 1, 0.2, 1, 1.4))])       # a rate that jumps
    b = dict(TD.inputs.base(C.facts(), market_cap=180e6, bill_rate=0.04), tau=0.02)
    assert D.tax_path(f, b, "commodity")["tau_long"] == 0.02 and D.tax_path(dict(f, _sic="3571"), b, "real_estate")["tau_long"] == 0.02
    assert D.tax_path(dict(f, _sic="3571"), b, "operating")["tau_long"] != 0.02


# ---- the monthly premium ----

def closure(asof="2026-12-15", erp=0.0455, flag=None):
    return {"asof": asof, "trimmed_mid_year": {"erp": erp, "flag": flag}}


HIS = {f"2026-{m:02d}": 0.043 for m in range(1, 13)} | {"2025-12": 0.09}


def test_the_premium_is_the_mean_of_two_twelve_month_averages():
    doc = MP.update({"ours": {"2026-10": 0.0395, "2026-11": 0.0431}}, closure(), HIS)
    assert doc["erp"] == pytest.approx(((0.0395 + 0.0431 + 0.0455) / 3 + 0.043) / 2) and doc["problems"] == [] and (doc["ours_months"], doc["his_months"]) == (3, 12)      # a year-old month is out


def test_a_month_without_the_second_figure_counts_alone_and_says_so():
    doc = MP.update({"ours": {"2026-10": 0.0395}, "his": {k: v for k, v in HIS.items() if k != "2026-12"}}, closure(erp=0.044), None, "TimeoutError: no answer")
    assert doc["his_months"] == 11 and "2026-12 is not in (TimeoutError: no answer)" in doc["problems"][0] and doc["held"] is None


def test_an_alarm_holds_the_figure_until_it_is_accepted():
    old = {"ours": {"2026-11": 0.043}, "erp": 0.043}
    doc = MP.update(old, closure(erp=0.0520), HIS)
    assert doc["held"] and doc["erp"] == 0.043 and doc["proposed"] > 0.043 and "It stays at 4.30%" in doc["problems"][0]       # 0.9 points apart
    assert MP.update(old, closure(erp=0.0520), HIS, accept=True)["erp"] == doc["proposed"]
    assert "in one month" in MP.update(dict(old, erp=0.050), closure(erp=0.043), HIS)["held"]
    for bad in (closure(flag="bound_low"), closure(erp=0.15)):
        with pytest.raises(ValueError):
            MP.update(old, bad, HIS)


def test_no_one_company_moves_the_trimmed_premium():
    def solve(shift):
        members = [{"ticker": str(k), "cap": 10.0 if k else 25.0, "shares": 1.0, "estimates": None} for k in range(40)]
        value = lambda t, e, erp: (((25.0 * shift) if t == "0" else 10.0) * (0.09 + 0.001 * int(t)) / (0.05 + erp), 1.0)  # noqa: E731
        return RC.solve_trimmed(members, value, lambda t, erp: 0.0)
    a, b = solve(1.0), solve(20.0)
    assert a["flag"] is None and abs(a["erp"] - b["erp"]) < 0.004
    assert RC.trimmed_ratio([(1.0, 1.0), (2.0, 8.0), (100.0, 1.0)]) == pytest.approx(2.0)


def test_the_decided_methods_rate_reads_the_new_premium_and_never_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(coe, "closure_path", lambda: tmp_path / "reference_closure.json")
    assert coe.market_premium()[0] is None
    (tmp_path / "market_premium.json").write_text(json.dumps({"erp": 0.043, "asof": str(datetime.now().date()), "version": "v", "ours_months": 3, "his_months": 12, "held": None}))
    assert coe.market_premium()[0] == 0.043
    (tmp_path / "market_premium.json").write_text(json.dumps({"erp": 0.043, "asof": "2026-01-15"}))
    assert coe.market_premium()[0] is None                                                                # older than 45 days
    monkeypatch.setattr(coe.rs2_data, "reference_closure", lambda *a, **k: (0.057, "2026-12-15", None))
    own = lambda *a, **k: {"beta_own": 1.0, "beta_se": 0.2}  # noqa: E731
    with pytest.raises(desk.DeskRefusal):
        coe.cost_of_equity("Technology", datetime.now(timezone.utc), ticker="AAA", own_beta=own)


def test_the_hourly_look_tells_a_missing_an_old_and_a_held_premium(tmp_path):
    (tmp_path / "cache").mkdir()
    now, f = datetime(2026, 12, 24, tzinfo=timezone.utc), tmp_path / "cache" / "market_premium.json"
    assert "missing" in watch.market_premium(now, tmp_path)
    f.write_text(json.dumps({"asof": "2026-12-15", "problems": []}))
    assert watch.market_premium(now, tmp_path) is None
    f.write_text(json.dumps({"asof": "2026-12-15", "problems": ["held"]}))
    assert watch.market_premium(now, tmp_path) == "held"
    f.write_text(json.dumps({"asof": "2026-10-15", "problems": []}))
    assert "70 days old" in watch.market_premium(now, tmp_path)


def test_interest_far_above_what_the_counted_debt_would_cost_is_flagged():
    v = dict(kd_from=.18, kd_to=.06, debt=[1000.0], tau_to=.25)
    assert D.debt_flags(v, .10, 2000.0)[0].startswith("interest_high_for_the_debt_counted: 18.0% on 1,000, refinanced at 6.0%; the saving is worth 45%")
    assert D.debt_flags(v, .10, 20000.0) == [] and D.debt_flags(dict(v, kd_from=.05), .10, 2000.0) == [] and D.debt_flags(v, .10, None) == []


def test_a_forecast_is_kept_where_only_the_debt_or_a_small_part_of_the_base_year_return_is_restated():
    b = dict(R0=100.0, x0=9.0, ronic0=.26, debt0=20.0, w=.18)
    s = lambda **k: D.seen_by_read(dict(b, **k))                                                                       # noqa: E731
    assert D.same_to_the_read(s(), s(ronic0=.23, debt0=60.0, w=.20)) and D.same_to_the_read(s(ronic0=.92), s(ronic0=.70))
    assert not D.same_to_the_read(s(), s(ronic0=.20)) and not D.same_to_the_read(s(), s(x0=8.9)) and not D.same_to_the_read(s(), D.seen_by_read(dict(R0=100.0, x0=9.0)))


def test_the_record_prints_the_return_on_added_capital_only_where_the_capital_grew_by_a_quarter():
    ends = [f"{y}-12-31" for y in range(2019, 2026)]
    s = lambda vs: {"values": [{"end": e, "value": v * 1e6, "tag": "T"} for e, v in zip(ends, vs)]}                    # noqa: E731
    f = lambda eq: dict(operating_income=s([10, 10, 12, 14, 16, 20, 20]), equity=s(eq), cash=s([0] * 7), goodwill=s([50] * 7))      # noqa: E731
    b = dict(fy0="2025-12-31", tau=.25)
    line = D.added_return_line(f([150, 150, 160, 170, 180, 190, 200]), b)
    assert "5 years: 0.1500 (after-tax operating profit $7.5 million on $50.0 million of tangible capital); 10 years: not filed." in line
    assert "5 years: tangible capital flat" in D.added_return_line(f([150] * 6 + [174]), b)                             # up 24%
    assert "0 to 10%" in D.BASE_RATES and "ADDED tangible capital" in D.TASK
