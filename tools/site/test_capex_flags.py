"""DA2 (2026-12-15): the capex flags are annotations on the read's capex; they never change a number."""
import decided_value as D


def base(d_ratio=0.152, c_ratio=0.037, ppe=None, r0=5128.0):
    return {"d_ratio": d_ratio, "c_ratio": c_ratio, "ppe": ppe, "R0": r0}


def test_depreciation_far_above_the_reads_capex_is_flagged():
    # a 2026-12-15 re-read: depreciation 15.2% of revenue, the read's capex 3.7% (subscriber accounts left out)
    out = D.capex_flags(base(), {"capex_to_revenue": 0.037}, "operating")
    assert len(out) == 1 and out[0].startswith("depreciation_above_capex")


def test_the_plant_paths_starting_level_is_the_depreciation_compared():
    ppe = {"da_org_0": 88.0, "net": 187.0}
    assert D.capex_flags(base(d_ratio=0.0982, ppe=ppe, r0=2515.0, c_ratio=0.0131), {"capex_to_revenue": 0.035}, "operating") == []


def test_capex_far_below_the_filed_record_is_flagged():
    out = D.capex_flags(base(d_ratio=0.02, c_ratio=0.167), {"capex_to_revenue": 0.025}, "operating")
    assert out == ["capex_below_record: capex 0.0250 against the filed pooled 0.1670"]


def test_real_estate_capex_is_upkeep_by_design_and_never_flagged():
    assert D.capex_flags(base(d_ratio=0.131, c_ratio=0.167), {"capex_to_revenue": 0.025}, "real_estate") == []


def test_a_consistent_read_has_no_flag():
    assert D.capex_flags(base(d_ratio=0.03, c_ratio=0.03), {"capex_to_revenue": 0.03}, "operating") == []
