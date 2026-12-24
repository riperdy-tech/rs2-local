"""B1 (2026-12-08): the verdict at a lower and a higher required return is an annotation; the verdict itself is unchanged. B2 band (2026-12-15):
the band is the beta's measured error times the premium."""
import gemini_ondemand as G

PROB = {"bear": 0.25, "base": 0.5, "bull": 0.25}


def row(base=100.0):
    return {"valued": True, "price_at_publish": 100.0, "value_bear": base * 0.8, "value_base": base, "value_bull": base * 1.2,
            "value_per_filed_share": {"bear": base * 0.8, "base": base, "bull": base * 1.2}, "seed_base": {"1000": base, "3000": base}}


def spread_of(lo, hi):
    return {"grid": [lo + (hi - lo) * k / 100 for k in range(101)], "zero": 0.0}


def band(lo, hi):
    return {"ke_low": 0.08, "ke_high": 0.10, "values_low": {"bear": lo * 0.8, "base": lo, "bull": lo * 1.2},
            "values_high": {"bear": hi * 0.8, "base": hi, "bull": hi * 1.2}}


def test_no_band_gives_none():
    assert G.verdicts_across_rate_band(row(), None, PROB, "AVOID") is None
    assert G.verdicts_across_rate_band(row(), dict(band(1, 1), values_low=None), PROB, "AVOID") is None


def test_the_band_verdicts_use_each_side_s_values_and_rate():
    out = G.verdicts_across_rate_band(row(), band(130.0, 80.0), PROB, "WATCH")
    assert out == {"low": "BUY", "high": "AVOID"}


def test_the_band_verdicts_use_each_side_s_chance_too():
    b = dict(band(130.0, 80.0), distributions_low=[spread_of(60.0, 180.0)] * 2, distributions_high=[spread_of(40.0, 120.0)] * 2)
    assert G.verdicts_across_rate_band(row(), b, PROB, "WATCH")["low"] == "BUY"                 # above the price of 100 in two cases of three
    b["distributions_low"] = [spread_of(60.0, 160.0)] * 2                                            # in 60%
    assert G.verdicts_across_rate_band(row(), b, PROB, "WATCH")["low"] == "WATCH"


def test_a_quoted_unit_scale_is_applied():
    r = dict(row(), value_per_filed_share={"bear": 40.0, "base": 50.0, "bull": 60.0})        # one quoted share = 2 filed shares
    r["seed_base"] = {"1000": 50.0, "3000": 50.0}
    out = G.verdicts_across_rate_band(r, band(65.0, 40.0), PROB, "WATCH")
    assert out == {"low": "BUY", "high": "AVOID"}


def test_band_is_the_measured_beta_error_times_the_premium(monkeypatch):
    import decided_value as D
    seen = []
    monkeypatch.setattr(D, "values", lambda b, rr, inp, rng: (seen.append(rr) or {"bear": 1.0, "base": 2.0, "bull": 3.0}, [], {"distribution": rr}))
    out = D.rate_band({}, 0.10, {}, {}, 0.05)
    assert out["half_width"] == D.BETA_FORECAST_SD * 0.05
    assert seen == [0.10 - 0.35 * 0.05, 0.10 + 0.35 * 0.05] and out["ke_low"] == seen[0] and out["ke_high"] == seen[1] and (out["distribution_low"], out["distribution_high"]) == tuple(seen)


def test_the_two_runs_band_keeps_its_width():
    import decided_value as D
    run = lambda v: {"decided": {"rate_band": {"ke_low": 0.08, "ke_high": 0.12, "half_width": 0.02,
                                              "values_low": {"bear": v, "base": v, "bull": v}, "values_high": {"bear": 1.0, "base": 1.0, "bull": 1.0},
                                              "distribution_low": v, "distribution_high": 1.0}}}
    out = D.band_of_runs(run(4.0), run(6.0))
    assert out["half_width"] == 0.02 and out["values_low"]["base"] == 5.0 and out["distributions_low"] == [4.0, 6.0]
