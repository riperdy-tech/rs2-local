"""decided.v3.8.5 (outside review and operator 2026-12-20), inputs v26: a base year whose negative minority share dominates while pretax income
is at or below 0 in most filed years is not valued (nci_negative_loss_dominant); an all-class year-end count far above the share count used,
with a material minority share, is flagged (upc_share_classes_unresolved). Generic canned companies only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily_report as R  # noqa: E402
import decided_value as DV  # noqa: E402
import gemini_ondemand as G  # noqa: E402
import qwen_site  # noqa: E402
from qwen_c.tests import test_value_checks as C  # noqa: E402
from qwen_c.value import desk, inputs  # noqa: E402

M = 1e6
E0 = C.ENDS[-1]


def _f(**over):
    return {**C.facts(), "eps_diluted": C.series([1.0] * 5), **over}


def _s(*v):
    return C.series([x * M for x in v])


def _base(f, decided=True):
    return inputs.base(f, market_cap=180 * M, bill_rate=0.04, decided=decided)


def _one(v):
    return {"values": [{"end": E0, "value": v, "tag": "T", "form": "10-K", "accn": "0001-25-000010"}]}


# ---- the no-call ----

def test_a_dominant_negative_minority_share_over_mostly_loss_making_years_is_flagged_by_the_check():
    # the yieldco shape: pretax losses in 4 of 5 years, net income to the company positive only through the minority's allocated losses
    f = _f(pretax_income=_s(-6, 128, -2, -3, -17), operating_income=_s(27, 147, 26, 20, 16), nci_income=_s(-13, 48, -9, -15, -40),
           net_income=_s(5, 58, 8, 9, 17))
    assert inputs.nci_loss_dominant(f, E0)


def test_the_check_needs_a_negative_dominant_share_and_most_years_at_a_loss():
    losses = dict(pretax_income=_s(-6, -1, -2, 12, 13))
    assert inputs.nci_loss_dominant(_f(nci_income=_s(-5, -5, -5, -5, -5), **losses), E0)          # |NCI| 5 above 25% of OI 16
    assert not inputs.nci_loss_dominant(_f(nci_income=_s(-5, -5, -5, -5, -5), pretax_income=_s(-6, -1, 11, 12, 13)), E0)   # 2 loss years
    assert not inputs.nci_loss_dominant(_f(nci_income=_s(5, 5, 5, 5, 5), **losses), E0)            # a positive minority share
    assert not inputs.nci_loss_dominant(_f(nci_income=_s(-1, -1, -1, -1, -1), **losses), E0)       # a small negative share (G4 zeroes it)
    assert not inputs.nci_loss_dominant(_f(**losses), E0)                                          # no minority share filed


def test_the_decided_base_refuses_it_in_plain_factual_words():
    f = _f(pretax_income=_s(-6, -1, -2, 12, 13), nci_income=_s(-5, -5, -5, -5, -5))
    with pytest.raises(desk.DeskRefusal) as e:
        _base(f)
    assert e.value.code == "nci_negative_loss_dominant"
    words = qwen_site.NO_VALUE["nci_negative_loss_dominant"]
    assert "negative in most years" in words and "such as tax-equity" in words and "HLBV" not in words
    with pytest.raises(desk.DeskRefusal) as e:
        _base(f, decided=False)                                     # the menu method: unchanged (its own N9 refusal)
    assert e.value.code == "nci_dominant"


def test_a_small_negative_minority_share_on_a_profitable_base_values_as_before():
    b = _base(_f(nci_income=_s(-0.5, -0.5, -0.5, -0.5, -0.5)))
    assert "nci_negative_zeroed" in b["stamps"] and not any(s.startswith("upc_share_classes_unresolved") for s in b["stamps"])


# ---- the Up-C flag ----

def test_an_all_class_count_far_above_the_share_count_with_a_material_minority_share_is_flagged():
    f = _f(shares_period_end=_one(60 * M), basic_shares=_one(10 * M), nci_income=_s(2, 2, 2, 2, 2))
    b = _base(f)
    assert b["shares"] == pytest.approx(10 * M)                     # the count is not changed: a flag only
    assert any(s.startswith("upc_share_classes_unresolved: all classes 6.00 x") for s in b["stamps"])
    assert inputs.upc_unresolved(f, E0, 10 * M) == pytest.approx(6.0)


def test_no_flag_within_the_band_or_without_a_material_minority_share():
    assert inputs.upc_unresolved(_f(shares_period_end=_one(12 * M), nci_income=_s(2, 2, 2, 2, 2)), E0, 10 * M) is None
    assert inputs.upc_unresolved(_f(shares_period_end=_one(60 * M), nci_income=_s(0.5, 0.5, 0.5, 0.5, 0.5)), E0, 10 * M) is None
    assert inputs.upc_unresolved(_f(shares_period_end=_one(60 * M)), E0, 10 * M) is None
    assert not any(s.startswith("upc_share_classes_unresolved") for s in
                   _base(_f(shares_period_end=_one(60 * M), basic_shares=_one(10 * M), nci_income=_s(2, 2, 2, 2, 2)), decided=False)["stamps"])


def test_the_daily_report_lists_every_flagged_name(tmp_path):
    for t, fl in (("FLAGGED", ["run 1000: upc_share_classes_unresolved: all classes 5.82 x the share count used"]), ("CLEAN", ["run 1000: quotes_verified"])):
        (tmp_path / f"{t}.json").write_text(json.dumps({"ticker": t, "decided": {"flags": fl}}), encoding="utf-8")
    (tmp_path / "NOVALUE.json").write_text(json.dumps({"ticker": "NOVALUE", "decided": None}), encoding="utf-8")
    (tmp_path / "PARTIAL.json").write_text("{", encoding="utf-8")
    assert R.upc_names(tmp_path) == ["FLAGGED"]
    assert R.upc_lines(["FLAGGED"]) == ["Up-C share classes unresolved, value per share may be overstated (build the minority-share split): FLAGGED"]
    assert R.upc_lines([]) == []


# ---- the selective re-run ----

def test_v385_re_values_only_the_kept_reports_either_rule_touches(tmp_path, monkeypatch):
    od, root = tmp_path / "ondemand", tmp_path / "root"
    od.mkdir()
    monkeypatch.setattr(G, "ONDEMAND", od)
    monkeypatch.setattr(G, "ROOT", root)
    monkeypatch.setattr(G, "VALUE_METHOD", "decided")
    monkeypatch.setattr(G, "_NCI_TOUCH", {})
    monkeypatch.setattr(G, "audit_touches", lambda rep: False)            # v3.8.6's own rule: test_audit_v386
    monkeypatch.setattr(G, "_OP_TOUCH", {})
    T = "2026-12-01T00:00:00Z"
    filed = {"1": _f(pretax_income=_s(-6, -1, -2, 12, 13), nci_income=_s(-5, -5, -5, -5, -5)),          # now no call
             "2": _f(shares_period_end=_one(60 * M), nci_income=_s(2, 2, 2, 2, 2)),                       # now flagged
             "3": _f(nci_income=_s(-0.5, -0.5, -0.5, -0.5, -0.5))}                                        # neither
    monkeypatch.setattr(G.vfacts, "build", lambda cik, t, **kw: filed[str(int(cik))])
    for t, cik in (("NOCALL", "1"), ("UPC", "2"), ("QUIET", "3"), ("NORUN", None)):
        (od / f"{t}.json").write_text(json.dumps({"ticker": t, "date": T, "valued": True, "decided": {"version": DV.UNCHANGED_BY_NCI_LOSS}}), encoding="utf-8")
        if cik:
            d = root / "cache" / "m3q_glm" / "runs" / f"{t}_20261201T000000Z_abc_decided_1000"
            d.mkdir(parents=True)
            (d / "result.json").write_text(json.dumps({"T": T, "base": {"fy0": E0, "shares": 10 * M},
                                                      "facts_provenance": {"companyfacts": {"url": f"https://data.sec.gov/api/xbrl/companyfacts/CIK000000000{cik}.json"}}}),
                                           encoding="utf-8")
    (od / "CURRENT.json").write_text(json.dumps({"ticker": "CURRENT", "date": T, "valued": True, "decided": {"version": DV.DECIDED_VERSION}}), encoding="utf-8")
    assert G.method_stale() == {"NOCALL", "UPC", "NORUN"}
