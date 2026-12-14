"""DA1 and B1 (2026-12-08, PLAN_valuation_depreciation_and_rate_2026-12-08.md and its amendment 1): the hard gates on the depreciation path
and the company's own beta. Hand-built figures; no network."""
import math
from datetime import datetime, timezone

import pytest

from qwen_c.value import beta, coe, desk, inputs


def path(ppe, rev, capex, d_ratio=0.05):
    return desk.da_org_path(5, rev, capex, d_ratio, ppe)[0]


def rev_path(r0=100.0, g=0.05):
    out = [r0]
    for _ in range(5):
        out.append(out[-1] * (1 + g))
    return out


def plant(gross_prior=90.0, gross=100.0, net=55.0, da0=10.0, rule="vintages"):
    return {"gross_prior": gross_prior, "gross": gross, "net": net, "da_org_0": da0, "rule": rule}


# ---- the plant rule (inputs.plant_rule) ---------------------------------------------------------------------------------------------

def test_a_step_up_in_capex_no_longer_refuses_the_vintages_rule():
    # MSFT's case: a life inside the range, a year-5 ratio far from the 5-year history -> kept, with a warning stamp only
    stamps = []
    out = inputs.plant_rule(plant(), 55.0, 10.0, d_ratio=0.03, c_ratio=0.05, r0=100.0, stamps=stamps)
    assert out["rule"] == "vintages"
    assert any(s.startswith("da_differs_from_history") for s in stamps)


def test_no_gross_plant_rolls_forward_from_net_plant():
    stamps = []
    out = inputs.plant_rule(None, 55.0, 10.0, d_ratio=0.1, c_ratio=0.1, r0=100.0, stamps=stamps)
    assert out["rule"] == "net_rollforward"
    assert out["gross"] == pytest.approx(10.0 * (2 * 55.0 / 10.0 - 1))       # L = 2 net / D - 1 = 10, gross = L x D
    assert any(s.startswith("da_net_rollforward") for s in stamps)


@pytest.mark.parametrize("ppe,net0,da0,why", [
    (None, None, 10.0, "da_fallback:no_plant_figures"),
    (None, 55.0, 0.0, "da_fallback:base_year_depreciation_not_positive"),
    (None, 55.0, -1.0, "da_fallback:base_year_depreciation_not_positive"),
    (None, 500.0, 10.0, "da_fallback:net_plant_life_out_of_range"),          # L = 99 years: not plausible
])
def test_every_fallback_is_stamped(ppe, net0, da0, why):
    stamps = []
    assert inputs.plant_rule(ppe, net0, da0, d_ratio=0.1, c_ratio=0.1, r0=100.0, stamps=stamps) is None
    assert any(s.startswith(why) for s in stamps)


def test_an_implausible_gross_life_tries_net_plant():
    stamps = []
    out = inputs.plant_rule(plant(gross_prior=900.0), 55.0, 10.0, d_ratio=0.1, c_ratio=0.1, r0=100.0, stamps=stamps)   # 90 years
    assert out["rule"] == "net_rollforward" and any(s.startswith("da_vintages_life_out_of_range") for s in stamps)


def test_a_negative_pooled_ratio_is_stamped():
    stamps = []
    inputs.plant_rule(None, 55.0, 10.0, d_ratio=-0.03, c_ratio=0.1, r0=100.0, stamps=stamps)
    assert "da_pooled_ratio_negative" in stamps


# ---- hard gates on the path (desk.da_org_path) -----------------------------------------------------------------------------------

def test_steady_state_fixture_reproduces_its_history_within_1pct():
    # a company that has spent capex growing at g for longer than the life, at a steady capex / revenue, with depreciation consistent
    # with that history: the path keeps its depreciation / revenue within 1% when the forecast continues the same capex and growth
    g, life, c = 0.05, 10, 0.12
    w = [(1 + g) ** (-a) for a in range(life)]                    # vintage weights, newest first
    capex0 = c * 100.0
    vint = [capex0 * x for x in w]
    gross = sum(vint)
    net = sum(v * (1 - a / life) for a, v in enumerate(vint))
    # the desk's convention: a year's capex depreciates from the next year, so the base year's depreciation is last year's gross over the
    # life (prior gross = this gross / (1 + g) in a steady state), and life = prior gross / depreciation
    gross_prior = gross / (1 + g)
    da0 = gross_prior / life
    ppe = plant(gross_prior=gross_prior, gross=gross, net=net, da0=da0)
    rev = rev_path(100.0, g)
    capex = [c * r for r in rev[1:]]
    da = path(ppe, rev, capex)
    ratio0 = da0 / 100.0
    for t in range(1, 6):
        assert da[t - 1] / rev[t] == pytest.approx(ratio0, rel=0.01)


def test_more_capex_never_lowers_later_depreciation():
    ppe = plant()
    rev = rev_path()
    capex = [12.0, 13.0, 14.0, 15.0, 16.0]
    base = path(ppe, rev, capex)
    for j in range(5):
        bumped = list(capex)
        bumped[j] *= 1.5
        more = path(ppe, rev, bumped)
        assert all(y >= x - 1e-9 for x, y in zip(base, more))


@pytest.mark.parametrize("ppe", [plant(), plant(rule="net_rollforward", gross_prior=190.0, gross=190.0, net=100.0, da0=10.0)])
def test_plant_rolls_forward_and_never_goes_below_zero(ppe):
    rev = rev_path()
    for capex in ([0.0] * 5, [5.0] * 5, [40.0, 30.0, 0.0, 0.0, 0.0]):
        da = path(ppe, rev, capex)
        net = ppe["net"]
        for t in range(5):
            assert math.isfinite(da[t]) and da[t] >= 0
            net = net + capex[t] - da[t]
            assert net >= -1e-9


def test_depreciation_of_existing_plant_continues_when_capex_stops():
    da = path(plant(), rev_path(), [0.0] * 5)
    assert da[0] > 0                                               # the existing plant still runs off


def test_desk_names_the_rule():
    assert desk.da_org_path(5, rev_path(), [10.0] * 5, 0.05, plant(rule="net_rollforward"))[1] == "net_rollforward"
    assert desk.da_org_path(5, rev_path(), [10.0] * 5, 0.05, None)[1] == "pooled"


# ---- the company's own beta (beta.py, coe) --------------------------------------------------------------------------------------

T = datetime(2026, 12, 7, 11, 0, tzinfo=timezone.utc)


def weekly(start="2021-11-01", n=270, f=lambda i: 1.0):
    from datetime import date, timedelta
    d0 = date.fromisoformat(start)
    out, p = [], 100.0
    for i in range(n):
        p *= 1 + f(i)
        out.append((str(d0 + timedelta(days=7 * i)), p))
    return out


def test_beta_is_the_slope_and_uses_no_week_after_T():
    mk = [0.01 * ((i * 7) % 5 - 2) for i in range(400)]
    spy = weekly(f=lambda i: mk[i])
    stock = weekly(f=lambda i: 1.5 * mk[i])
    s, m = beta.weekly_returns(stock, T), beta.weekly_returns(spy, T)
    assert max(s) <= "2026-11-30"                                  # a bar is used only when its week ended before T
    b, n, first, last = beta.slope(s, m)
    assert b == pytest.approx(1.5, rel=1e-6) and n == beta.MAX_WEEKS


def test_too_few_weeks_gives_no_beta():
    s = beta.weekly_returns(weekly(start="2026-01-05", n=40), T)
    assert beta.slope(s, s)[0] is None


def test_blend_weights_by_precision_and_clamps():
    assert beta.blend(None, None, 1.2) == (1.2, 1.2, "sector_only", 0.0)
    raw, used, src, w = beta.blend(1.085, 0.155, 1.273)
    assert w == pytest.approx(0.10 / (0.10 + 0.155 ** 2)) and src == "own_vasicek"
    assert raw == pytest.approx(w * 1.085 + (1 - w) * 1.273) and used == raw
    assert beta.blend(1.085, 0.05, 1.273)[3] > beta.blend(1.085, 0.40, 1.273)[3]          # precise own beta counts for more
    assert beta.blend(3.5, 0.1, 1.0)[1] == 2.0 and beta.blend(-0.5, 0.1, 0.6)[1] == 0.5


def test_standard_error_is_the_ols_formula():
    import random
    rnd = random.Random(3)
    ds = [f"d{i:04d}" for i in range(200)]
    m = {d: rnd.gauss(0, 0.02) for d in ds}
    s = {d: 1.2 * m[d] + rnd.gauss(0, 0.03) for d in ds}
    b = beta.slope(s, m)[0]
    x = [m[d] for d in ds]; y = [s[d] for d in ds]
    import numpy as np
    X = np.column_stack([np.ones(len(x)), x])
    coef, res, *_ = np.linalg.lstsq(X, np.array(y), rcond=None)
    cov = res[0] / (len(x) - 2) * np.linalg.inv(X.T @ X)
    assert b == pytest.approx(coef[1]) and beta.standard_error(s, m, b) == pytest.approx(cov[1, 1] ** 0.5, rel=1e-9)


def test_cache_offline_and_failed_download(tmp_path):
    bars, why = beta.closes("XYZ", T, online=False, root=tmp_path)
    assert bars is None and why == "no_cached_prices_offline"

    def boom(s):
        raise OSError("down")
    bars, why = beta.closes("XYZ", T, online=True, fetch=boom, root=tmp_path, now=T)
    assert bars is None and why.startswith("price_download_failed")
    bars, why = beta.closes("XYZ", T, online=True, fetch=lambda s: weekly(), root=tmp_path, now=T)
    assert bars and why is None
    bars2, _ = beta.closes("XYZ", T, online=True, fetch=boom, root=tmp_path, now=T)          # fresh cache: no fetch
    assert [list(x) for x in bars2] == [list(x) for x in bars]


def test_coe_with_a_ticker_uses_the_blend_and_records_it(monkeypatch):
    monkeypatch.setattr(coe.rs2_data, "anchor_risk_free_rate", lambda: (0.05, "x(2026-12-01)"))
    monkeypatch.setattr(coe.rs2_data, "anchor_terminal_g", lambda: (0.0375, "y(2026-12-01)"))
    monkeypatch.setattr(coe.rs2_data, "coe_loading", lambda s: (1.273, 1.408, "z"))
    monkeypatch.setattr(coe.rs2_data, "reference_closure", lambda p: (0.0477, "2026-11-15", None))
    monkeypatch.delenv(coe.ARCHIVAL_ENV, raising=False)
    r0, p0 = coe.cost_of_equity("Technology", T, closure="c")
    assert p0["version"] == coe.COE_VERSION and "beta" not in p0
    own = lambda t, T, online: {"beta_own": 1.085, "beta_se": 0.155, "weeks": 260, "first_week": "a", "last_week": "b", "why": None}
    r1, p1 = coe.cost_of_equity("Technology", T, closure="c", ticker="MSFT", own_beta=own)
    w = 0.10 / (0.10 + 0.155 ** 2)
    used = w * 1.085 + (1 - w) * 1.273
    assert r1 == pytest.approx(0.05 + used * 0.0477) and p1["version"] == coe.COE_OWN_VERSION
    assert p1["beta"]["beta_used"] == pytest.approx(used) and p1["beta"]["source"] == "own_vasicek"
    assert p1["beta"]["weight_own"] == pytest.approx(w) and p1["beta"]["tau2"] == 0.10
    none = lambda t, T, online: {"beta_own": None, "weeks": 12, "first_week": None, "last_week": None, "why": "fewer_than_60_weeks(12)"}
    r2, p2 = coe.cost_of_equity("Technology", T, closure="c", ticker="NEWCO", own_beta=none)
    assert r2 == pytest.approx(r0) and "beta_sector_only:fewer_than_60_weeks(12)" in p2["stamps"]
