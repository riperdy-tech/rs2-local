"""ranges.py: the low and high value and the chance, from the similar cases (operator and outside review 2026-12-24)."""
import pytest

from qwen_c.value import ranges as G

INP = {"g": [0.05] * 5, "m": [0.12] * 5, "ml": 0.12, "terminal_growth": 0.03}
RNG = {"gr": [0.03, 0.07], "ml": [0.09, 0.15], "terminal_growth": [0.02, 0.035]}
NAMES = ("g", "m", "ml", "gr")


def key(group="ordinary", swing=0.02, unfiled=1.0):
    return {"group": group, "swing": swing, "unfiled": unfiled}


def test_the_table_names_nobody_and_holds_what_the_code_reads():
    t = G.table()
    assert set(t["groups"]) == set(G.CASES) and all(len(g["windows"]) >= G.CASES[k] and {len(w) for w in g["windows"]} == {7 if k == "ordinary" else 6} for k, g in t["groups"].items())
    assert t["groups"]["financial"]["widen"] == {"mid": 1.5, "long": 1.3} and "reader_over_cases" not in t["groups"]["real_estate"]


def test_the_cases_are_those_nearest_in_margin_and_swing_and_are_centred():
    thin, fat = G.cases("ordinary", 0.03, 0.01), G.cases("ordinary", 0.30, 0.10)
    assert len(thin) == len(fat) == 400 and G.half([x[2] for x in thin]) < 0.6 * G.half([x[2] for x in fat])
    for k in range(4):
        assert abs(G.quantile(sorted(x[k] for x in fat), .5)) < 1e-9
    assert G.half([x[3] for x in fat]) == pytest.approx(1.0) and G.cases("ordinary", 0.03, None) != thin


def test_the_readers_width_scales_by_its_square_root_within_limits():
    mid = G.table()["groups"]["ordinary"]["reader_over_cases"]["growth"]
    assert G.scale("ordinary", mid * 0.05, 0.05, "growth") == pytest.approx(1.0) and G.scale("ordinary", mid * 0.05 * 1.44, 0.05, "growth") == pytest.approx(1.2)
    assert G.scale("ordinary", 0.0, 0.05, "growth") == 0.7 and G.scale("ordinary", 1.0, 0.05, "growth") == 1.4 and G.scale("real_estate", 1.0, 0.05, "margin") == 1.0


def test_year_one_moves_by_the_unfiled_part_and_growth_for_ever_stays_under_its_caps():
    full, part = G.shocked(INP, RNG, key(), NAMES, 0.09)[0], G.shocked(INP, RNG, key(unfiled=0.25), NAMES, 0.09)[0]
    for a, b in zip(full, part):
        assert b["g"][0] - 0.05 == pytest.approx(0.25 * (a["g"][0] - 0.05), abs=1e-12) or a["g"][0] == -0.6
        assert a["g"][1:] == b["g"][1:] and b["m"][0] - 0.12 == pytest.approx(0.25 * (a["m"][0] - 0.12), abs=1e-9)
        assert a["terminal_growth"] <= 0.045 and 0.015 - 1e-12 <= a["terminal_growth"]
    assert max(x["terminal_growth"] for x in G.shocked(INP, RNG, key(), NAMES, 0.045)[0]) == pytest.approx(0.025)      # two points under the rate


def test_a_return_above_the_cap_is_not_cut_down_to_it():
    j = G.shocked(dict(INP, m=[1.1] * 5), RNG, key("financial"), NAMES, 0.10)[0]
    assert all(x["m"][4] <= 1.1 for x in j) and max(x["m"][4] for x in j) == 1.1


def test_low_and_high_are_the_quarters_a_loss_is_zero_and_the_chance_reads_the_same_list():
    out = G.spread(lambda j: 100 * j["ml"] - 5, INP, RNG, key(), NAMES, 0.09)
    assert out == G.spread(lambda j: 100 * j["ml"] - 5, INP, RNG, key(), NAMES, 0.09) and out["cases"] == 400 and out["refused"] == 0
    assert out["grid"][25] == pytest.approx(out["low"], rel=1e-5) and out["grid"][75] == pytest.approx(out["high"], rel=1e-5) and out["grid"][0] == 0.0 and out["zero"] > 0
    assert G.chance([out], out["low"]) == pytest.approx(0.75, abs=0.01) and G.chance([out], 0.0) == pytest.approx(1 - out["zero"], abs=0.011)
    assert G.chance([out], 1e9) == 0.0 and G.chance([out], -1.0) == 1.0


def test_a_long_run_margin_of_nothing_is_worth_nothing_and_half_refused_is_no_range():
    assert G.spread(lambda j: 5.0, INP, RNG, key(), NAMES, 0.09)["zero"] == pytest.approx(sum(j["ml"] <= .002 for j in G.shocked(INP, RNG, key(), NAMES, 0.09)[0]) / 400)
    n = [0]

    def odd(j):
        n[0] += 1
        return None if n[0] % 5 else 1.0
    assert G.spread(odd, INP, RNG, key(), NAMES, 0.09) is None


def test_the_price_at_a_chance_is_its_inverse():
    two = [{"grid": [float(k) for k in range(101)]}, {"grid": [0.0] * 40 + [float(k) for k in range(61)]}]
    p = G.price_at(two, 0.40)
    assert G.chance(two, p) == pytest.approx(0.40, abs=1e-6) and G.chance(two, p * 1.01) < 0.40
    assert G.price_at(two, 0.85) == 0.0                                                      # one run is worth nothing in 40% of its cases


def test_the_key_of_a_company():
    assert G.key_of("operating", [0.1, 0.12, 0.11, 0.13, 0.12], 1) == {"version": G.VERSION, "table": G.table()["version"], "group": "ordinary", "swing": pytest.approx(0.011402, abs=1e-5), "unfiled": 0.75}
    assert G.key_of("commodity", [0.1, 0.2, 0.3], None)["swing"] is None and G.key_of("financial", [], None)["unfiled"] == 1.0


def test_a_company_whose_margins_swung_far_more_than_its_cases_gets_wider_cases():
    """The nearest cases of a rare swing are far calmer companies: held against what then happened, their quarter points held 41 of 100 outcomes, not 50 (check36, 2026-12-25)."""
    import statistics
    w = G.table()["groups"]["ordinary"]["windows"]
    assert G.apart(0.10, [0.05] * 9) == 1.0 and G.apart(None, [0.05]) == 1.0 and G.apart(0.40, [0.08] * 9) == pytest.approx(2.5 ** .5) and G.apart(0.04, [0.004] * 9) == 1.0
    calm, wild = G.cases("ordinary", 0.30, 0.10), G.cases("ordinary", 0.30, 0.45)
    top = sorted(w, key=lambda x: -(x[1] or 0))[:80]
    assert G.half([x[1] for x in wild]) > 1.3 * G.half([x[1] for x in calm]) and statistics.median(x[1] for x in top) > 0.30
    assert G.half([x[3] for x in wild]) == pytest.approx(1.0)                                # the later growth was not measured and is left


def test_the_swing_is_ranked_among_all_windows_the_unknown_ones_at_the_middle():
    """v1 left the windows of unknown swing out of the count: the most volatile company stood at rank 0.68 of the ordinary table and got calm cases."""
    w = G.table()["groups"]["ordinary"]["windows"]
    swings = sorted(x[1] for x in w if x[1] is not None)
    assert len(swings) < 0.7 * len(w)
    far = G.apart(swings[-20], [x[1] for x in w if x[1] is not None and x[1] > swings[-400]][:200])
    k_now = G.half([x[1] for x in G.cases("ordinary", 0.05, swings[-20])]) / G.half([x[1] for x in G.cases("ordinary", 0.05, swings[len(swings) // 2])])
    assert far < 2 and k_now > 1.6
