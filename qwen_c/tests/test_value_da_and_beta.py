"""DA1 and B1 (2026-12-08, PLAN_valuation_depreciation_and_rate_2026-12-08.md and its amendment 1): the hard gates on the depreciation path
and the company's own beta. Hand-built figures; no network."""
import math
import random
import statistics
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

def test_a_step_up_in_capex_is_kept_with_a_warning_only():
    # a cloud company's case: a plausible life, a year-5 ratio far from the 5-year history -> kept, with a warning stamp only
    stamps = []
    out = inputs.plant_rule(plant(), 55.0, 10.0, d_ratio=0.03, c_ratio=0.05, r0=100.0, stamps=stamps)
    assert out["rule"] == "net_rollforward"
    assert any(s.startswith("da_differs_from_history") for s in stamps)


def test_gross_plant_with_fully_depreciated_assets_does_not_set_the_life():
    # DA2, a payments company's base year (millions): gross 9,814 with net 1,700 and depreciation 788. Gross / depreciation is 11 years, net says 3.3;
    # the life comes from net plant, so steady capex near the base year's depreciation keeps the path near it (it fell 60% under vintages)
    stamps = []
    out = inputs.plant_rule(plant(gross_prior=8991.0, gross=9814.0, net=1700.0, da0=788.0), 1700.0, 788.0, d_ratio=0.0383, c_ratio=0.0256,
                            r0=33172.0, stamps=stamps, capex_filed=[908.0, 706.0, 623.0, 683.0, 852.0])
    assert out["rule"] == "net_rollforward" and any(s.startswith("da_vintages_not_fit") for s in stamps)
    assert out["gross"] == pytest.approx(788.0 * (2 * 1700.0 / 788.0 - 1))
    da = path(out, [33172.0] * 6, [0.0256 * 33172.0] * 5)
    assert all(0.75 * 788.0 <= d <= 1.15 * 0.0256 * 33172.0 for d in da)


def test_fitted_vintages_are_kept_for_a_fast_grower_whose_fit_matches_its_filed_capex():
    # DA2: capex growing 25% a year for longer than a 6-year life; net plant alone would say a far longer life (young plant), the vintages
    # fit reproduces the filed capex and is used
    g, life = 0.25, 6
    vint = [100.0 * (1 + g) ** (-a) for a in range(life + 1)]            # newest first; one extra (prior year's oldest) for the prior gross
    gross, gross_prior = sum(vint[:life]), sum(vint[1:life + 1])
    net = sum(v * (1 - a / life) for a, v in enumerate(vint[:life]))
    da0 = gross_prior / life
    stamps = []
    out = inputs.plant_rule(plant(gross_prior=gross_prior, gross=gross, net=net, da0=da0), net, da0, d_ratio=0.1, c_ratio=0.2, r0=500.0,
                            stamps=stamps, capex_filed=list(reversed(vint[:5])))
    assert out["rule"] == "vintages", stamps
    assert 2 * net / da0 - 1 > 1.2 * life                                    # what the net-plant rule would have said


def test_no_filed_capex_means_the_fit_cannot_be_checked_and_net_plant_is_used():
    stamps = []
    assert inputs.plant_rule(plant(), 55.0, 10.0, d_ratio=0.1, c_ratio=0.1, r0=100.0, stamps=stamps)["rule"] == "net_rollforward"
    assert any("n/a of filed capex" in s for s in stamps)


def test_amortization_with_no_schedule_is_held_flat_on_the_plant_path():
    # DA2, a software company's case: D&A 223 of which amortization of acquired intangibles 135, no schedule filed. The plant path is built from the
    # 88 of depreciation and the 135 is added each year, so the cash flow keeps the add-back the pooled ratio gave it
    stamps = []
    out = inputs.plant_rule(None, 187.0, 88.0, d_ratio=0.0982, c_ratio=0.035, r0=2515.0, stamps=stamps, amort_flat=135.0)
    assert out["amort_flat"] == 135.0 and "da_amortization_held_flat_no_schedule" in stamps
    without = path(dict(out, amort_flat=0.0), [2515.0] * 6, [88.0] * 5)
    with_a = path(out, [2515.0] * 6, [88.0] * 5)
    assert all(w - o == pytest.approx(135.0) for w, o in zip(with_a, without))
    assert not any(s.startswith("da_differs_from_history") for s in stamps)       # 223 against a pooled 9.8% of 2,515: near history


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
    out = inputs.plant_rule(plant(gross_prior=900.0), 55.0, 10.0, d_ratio=0.1, c_ratio=0.1, r0=100.0, stamps=stamps)   # 90 years by gross
    assert out["rule"] == "net_rollforward" and out["gross"] == pytest.approx(100.0)                                      # L = 10 by net
    assert any(s.startswith("da_vintages_life_out_of_range") for s in stamps)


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


def daily(start="2021-11-01", n=1870, f=lambda i: 1.0):
    from datetime import date, timedelta
    d0 = date.fromisoformat(start)
    out, p = [], 100.0
    for i in range(n):
        p *= 1 + f(i)
        out.append((str(d0 + timedelta(days=i)), p))
    return out


MK = [0.01 * ((i * 7) % 5 - 2) + 0.001 for i in range(2000)]


def test_beta_is_the_slope_and_uses_no_day_after_T():
    s, m = beta.daily_returns(daily(f=lambda i: 1.5 * MK[i]), T), beta.daily_returns(daily(f=lambda i: MK[i]), T)
    assert max(s) <= "2026-12-06"                                   # a bar is used only when its day ended before T
    b, se, n, first, last = beta.welch(s, m)
    assert b == pytest.approx(1.5, rel=1e-6) and n == beta.MAX_DAYS and last == "2026-12-06"


def test_too_few_days_gives_no_beta():
    s = beta.daily_returns(daily(start="2026-06-01", n=200, f=lambda i: MK[i]), T)
    assert beta.welch(s, s)[0] is None


def test_welch_clips_extreme_days_and_weighs_recent_days_more():
    ds = [f"d{i:04d}" for i in range(1000)]
    m = {d: MK[i] for i, d in enumerate(ds)}
    s = {d: m[d] for d in ds}
    s[ds[500]] = 0.80                                               # one jump day: clipped to the bound set by that day's market return
    b_clip = beta.welch(s, m)[0]
    assert b_clip == pytest.approx(1.0, abs=0.15)
    s2 = {d: (0.5 if i < 500 else 1.5) * m[d] for i, d in enumerate(ds)}
    assert beta.welch(s2, m)[0] > 1.2                               # the recent half counts for more (equal weights give 1.0)


def test_standard_error_is_the_weighted_least_squares_formula():
    import math
    import random
    import numpy as np
    rnd = random.Random(3)
    ds = [f"d{i:04d}" for i in range(600)]
    m = {d: rnd.gauss(0, 0.02) for d in ds}
    s = {d: 1.2 * m[d] + rnd.gauss(0, 0.03) for d in ds}
    b, se, n, *_ = beta.welch(s, m)
    x = np.array([m[d] for d in ds]); y = np.clip([s[d] for d in ds], np.minimum(-2 * x, 4 * x), np.maximum(-2 * x, 4 * x))
    W = np.exp(-beta.RHO * np.arange(n)[::-1]); W = W / W.sum()
    X = np.column_stack([np.ones(n), x])
    A = np.linalg.inv(X.T @ (X * W[:, None]))
    c = A @ (X.T @ (W * y)); e = y - X @ c
    cov = (W * e * e).sum() * n / (n - 2) * A @ (X.T @ (X * (W * W)[:, None])) @ A
    assert b == pytest.approx(c[1], rel=1e-9) and se == pytest.approx(math.sqrt(cov[1, 1]), rel=1e-9)


def test_blend_weights_by_precision_and_clamps():
    assert beta.blend(None, None, 1.2) == (1.2, 1.2, "sector_only", 0.0)
    raw, used, src, w = beta.blend(1.085, 0.155, 1.273)
    assert w == pytest.approx(0.10 / (0.10 + 0.155 ** 2)) and src == "own_vasicek"
    assert raw == pytest.approx(w * 1.085 + (1 - w) * 1.273) and used == raw
    assert beta.blend(1.085, 0.05, 1.273)[3] > beta.blend(1.085, 0.40, 1.273)[3]          # precise own beta counts for more
    assert beta.blend(3.5, 0.1, 1.0)[1] == 2.0 and beta.blend(-0.5, 0.1, 0.6)[1] == 0.5


def test_cache_offline_and_failed_download(tmp_path):
    bars, why = beta.closes("XYZ", T, online=False, root=tmp_path)
    assert bars is None and why == "no_cached_prices_offline"

    def boom(s):
        raise OSError("down")
    bars, why = beta.closes("XYZ", T, online=True, fetch=boom, root=tmp_path, now=T)
    assert bars is None and why.startswith("price_download_failed")
    bars, why = beta.closes("XYZ", T, online=True, fetch=lambda s: daily(), root=tmp_path, now=T)
    assert bars and why is None
    bars2, _ = beta.closes("XYZ", T, online=True, fetch=boom, root=tmp_path, now=T)          # fresh cache: no fetch
    assert [list(x) for x in bars2] == [list(x) for x in bars]
    assert max(d for d, _ in bars) < str(T.date())                                        # the fetch day's bar is never stored


def test_coe_with_a_ticker_uses_the_blend_and_records_it(monkeypatch):
    monkeypatch.setattr(coe.rs2_data, "anchor_risk_free_rate", lambda: (0.05, "x(2026-12-01)"))
    monkeypatch.setattr(coe.rs2_data, "anchor_terminal_g", lambda: (0.0375, "y(2026-12-01)"))
    monkeypatch.setattr(coe.rs2_data, "coe_loading", lambda s: (1.273, 1.408, "z"))
    monkeypatch.setattr(coe.rs2_data, "reference_closure", lambda p: (0.0477, "2026-11-15", None))
    monkeypatch.delenv(coe.ARCHIVAL_ENV, raising=False)
    r0, p0 = coe.cost_of_equity("Technology", T, closure="c")
    assert p0["version"] == coe.COE_VERSION and "beta" not in p0
    own = lambda t, T, online: {"beta_own": 1.085, "beta_se": 0.155, "days": 1260, "first_day": "a", "last_day": "b", "why": None}
    r1, p1 = coe.cost_of_equity("Technology", T, closure="c", ticker="MSFT", own_beta=own)
    w = 0.10 / (0.10 + 0.155 ** 2)
    used = w * 1.085 + (1 - w) * 1.273
    assert r1 == pytest.approx(0.05 + coe.charged(used) * 0.0477) and p1["version"] == coe.COE_OWN_VERSION
    assert p1["beta"]["beta_used"] == pytest.approx(used) and p1["beta"]["source"] == "own_vasicek"
    assert p1["beta"]["weight_own"] == pytest.approx(w) and p1["beta"]["tau2"] == 0.10
    none = lambda t, T, online: {"beta_own": None, "beta_se": None, "days": 12, "first_day": None, "last_day": None, "why": "fewer_than_250_days(12)"}
    r2, p2 = coe.cost_of_equity("Technology", T, closure="c", ticker="NEWCO", own_beta=none)
    assert r2 == pytest.approx(0.05 + coe.charged(1.273) * 0.0477) and p2["beta"]["beta_used"] == 1.273 and "beta_sector_only:fewer_than_250_days(12)" in p2["stamps"]
    # an insurer's beta is at least INSURER_BETA_MIN (2026-12-23); a higher one, another industry and the menu method keep theirs
    low = lambda t, T, online: dict(own(t, T, online), beta_own=0.2, beta_se=0.01)
    r3, p3 = coe.cost_of_equity("Technology", T, closure="c", ticker="AAA", own_beta=low, sic="6331")
    assert r3 == pytest.approx(0.05 + coe.charged(0.72) * 0.0477) and p3["beta"]["beta_used"] == 0.72 and p3["beta"]["insurer_minimum"] == 0.72
    assert any(s.startswith("beta_insurer_minimum") for s in p3["stamps"])
    for sic in ("6324", "6411", "6022", None):
        assert coe.cost_of_equity("Technology", T, closure="c", ticker="AAA", own_beta=low, sic=sic)[0] == pytest.approx(0.05 + coe.charged(0.5) * 0.0477)
    assert coe.cost_of_equity("Technology", T, closure="c", ticker="AAA", own_beta=own, sic="6331")[0] == pytest.approx(r1)
    assert coe.cost_of_equity("Technology", T, closure="c", sic="6331")[0] == r0


def test_a_third_of_the_betas_distance_from_1_is_charged_below_1_and_two_thirds_above():
    """v8 (2026-12-27): the average stock's rate stays, a calm one's rises, a volatile one's falls; the menu method charges its loading in full."""
    assert coe.charged(1.0) == 1.0 and coe.charged(0.5) == pytest.approx(1 - 0.5 * coe.SLOPE_BELOW) and coe.charged(2.0) == pytest.approx(1 + coe.SLOPE_ABOVE)
    assert 0 < coe.SLOPE_BELOW < coe.SLOPE_ABOVE < 1


def test_the_rates_band_holds_the_betas_error_and_the_lines(monkeypatch):
    def by_draws(beta, erp, n=200_000):                                                      # each error drawn on its own, the rate made again
        g = random.Random(1)
        x = []
        for _ in range(n):
            true = beta + g.gauss(0, coe.BETA_FORECAST_SD)
            x.append((erp + g.gauss(0, coe.PREMIUM_SD)) * (1 + (coe.slope(true) + g.gauss(0, coe.LINE_SLOPE_SD)) * (true - 1)))
        return statistics.pstdev(x)
    for beta in (0.5, 0.9, 1.0, 1.1, 1.6, 2.0):
        assert coe.half_width(beta, 0.045) == pytest.approx(by_draws(beta, 0.045), rel=0.05)
    assert coe.half_width(1.001, 0.045) == pytest.approx(coe.half_width(1.0, 0.045), rel=0.01)             # no step at 1
    monkeypatch.setattr(coe.rs2_data, "anchor_risk_free_rate", lambda: (0.05, "x(2026-12-01)"))
    monkeypatch.setattr(coe.rs2_data, "anchor_terminal_g", lambda: (0.0375, "y(2026-12-01)"))
    monkeypatch.setattr(coe.rs2_data, "coe_loading", lambda s: (1.273, 1.408, "z"))
    monkeypatch.setattr(coe.rs2_data, "reference_closure", lambda p: (0.0477, "2026-11-15", None))
    monkeypatch.delenv(coe.ARCHIVAL_ENV, raising=False)
    own = lambda t, T, online: {"beta_own": 0.5, "beta_se": 0.001, "days": 1260, "first_day": "a", "last_day": "b", "why": None}
    _, p = coe.cost_of_equity("Technology", T, closure="c", ticker="AAA", own_beta=own)
    assert p["half_width"] == pytest.approx(coe.half_width(p["beta"]["beta_used"], 0.0477)) and p["beta"]["beta_charged"] == pytest.approx(coe.charged(p["beta"]["beta_used"]))
    assert coe.cost_of_equity("Technology", T, closure="c")[1]["half_width"] == pytest.approx(coe.BETA_FORECAST_SD * 0.0477)                      # charged in full
