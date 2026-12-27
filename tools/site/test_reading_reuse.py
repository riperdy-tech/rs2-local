"""Operator 2026-12-17: a change of the valuation method alone reuses the stock's last reading when no filing is new."""
import json
from pathlib import Path

import pytest

import gemini_ondemand as G  # noqa: E402
import test_why_losses as TW  # noqa: E402

T_OLD = "2026-12-07T15:08:10Z"
EVIDENCE = [{"fact_id": "F1", "kind": "statement", "form": "10-K", "source": {"accession": "A-1"}, "text": "x"},
            {"fact_id": "F2", "kind": "release", "form": "8-K", "source": {"accession": "A-2"}, "text": "y"},
            {"fact_id": "S", "kind": "screener_row", "source": None, "text": "row"}]


def arrange(tmp_path, monkeypatch, *, prev=None, old_evidence=EVIDENCE, new_evidence=EVIDENCE, prompt=None, contract=None, status="complete"):
    seeds, reports, sent = TW.arrange(tmp_path, monkeypatch, False)
    monkeypatch.setattr(G, "ROOT", tmp_path)
    monkeypatch.setattr(G, "VALUE_METHOD", "menu")
    packet = tmp_path / "packet.json"
    packet.write_text(json.dumps(dict(TW.PK, evidence=new_evidence)), encoding="utf-8")
    run = tmp_path / "cache" / "m3m_sonnet" / "runs" / f"TEST_{G.runner.t_compact(T_OLD)}_abc_1"
    run.mkdir(parents=True)
    (run / "analysis.json").write_text(json.dumps({"ticker": "TEST", "run_id": run.name, "decision_time_utc": T_OLD, "status": status,
                                                   "prompt_version": prompt or G.runner.tasks.PROMPT_VERSION,
                                                   "contract": contract or G.runner.contract.CONTRACT, "support_summary": {"claims": 3}}), encoding="utf-8")
    (run / "packet.json").write_text(json.dumps(dict(TW.PK, decision_time_utc=T_OLD, evidence=old_evidence)), encoding="utf-8")
    (run / "manifest.json").write_text(json.dumps({"model": {"tag": "claude-sonnet-5-5 via the Claude Code command line"}}), encoding="utf-8")
    (tmp_path / "ondemand").mkdir()
    (tmp_path / "ondemand" / "TEST.json").write_text(json.dumps(dict({"ticker": "TEST", "date": T_OLD, "analysis": "complete"}, **(prev or {}))), encoding="utf-8")
    runs = []
    monkeypatch.setattr(G.runner, "run", lambda p, seed: runs.append(p) or {"status": "complete", "run_dir": str(tmp_path / "fresh")})
    return runs, seeds, run


def written(tmp_path):
    return json.loads((tmp_path / "ondemand" / "TEST.json").read_text(encoding="utf-8"))


def test_a_method_change_with_the_same_filings_reuses_the_reading_and_values_again(tmp_path, monkeypatch):
    runs, seeds, run = arrange(tmp_path, monkeypatch)
    assert G.analyze("TEST", "method_changed") == "ok"
    rep = written(tmp_path)
    assert runs == [] and seeds == [1000, 3000]
    assert rep["reading"] == {"run_dir": f"cache/m3m_sonnet/runs/{run.name}", "date": T_OLD,
                              "model": "claude-sonnet-5-5 via the Claude Code command line", "reused": True}


def test_the_reading_found_through_the_field_is_reused_a_second_time(tmp_path, monkeypatch):
    runs, seeds, run = arrange(tmp_path, monkeypatch, prev={"date": "2026-12-15T00:00:00Z",
                                                           "reading": {"run_dir": f"cache/m3m_sonnet/runs/TEST_{G.runner.t_compact(T_OLD)}_abc_1"}})
    G.analyze("TEST", "method_changed")
    assert runs == [] and written(tmp_path)["reading"]["date"] == T_OLD


@pytest.mark.parametrize("kw", [
    {"new_evidence": EVIDENCE + [{"fact_id": "F3", "kind": "statement", "form": "10-Q", "source": {"accession": "A-3"}, "text": "z"}]},
    {"prompt": "m3m.prompt.v0"},
    {"contract": "m3m.analysis.v0"},
    {"prev": {"analysis": "analysis_incomplete"}},
    {"prev": {"news_read": {"warnings": []}}},
    {"status": "analysis_incomplete"},
])
def test_a_new_filing_new_questions_or_an_unfit_reading_reads_again(tmp_path, monkeypatch, kw):
    runs, seeds, run = arrange(tmp_path, monkeypatch, **kw)
    G.analyze("TEST", "method_changed")
    rep = written(tmp_path)
    assert len(runs) == 1 and rep["reading"]["reused"] is False and rep["reading"]["run_dir"] == "fresh"


def test_a_filing_that_only_left_the_window_reads_nothing_again_and_its_text_stays_quotable(tmp_path, monkeypatch):
    old = EVIDENCE + [{"fact_id": "P9", "kind": "other_8k", "form": "8-K", "source": {"accession": "A-0"}, "text": "an old notice"}]
    runs, seeds, run = arrange(tmp_path, monkeypatch, old_evidence=old)
    assert G.analyze("TEST", "method_changed") == "ok"
    assert runs == [] and seeds == [1000, 3000] and written(tmp_path)["reading"]["reused"] is True
    assert G.gone_items({"run_dir": str(run)}, {"evidence": EVIDENCE}) == {"P9": "an old notice"}


@pytest.mark.parametrize("effective, reads", [("2026-12-07T14:30:00Z", 0), ("2026-12-08T14:30:00Z", 1), (None, 1)])
def test_a_filing_the_earlier_packet_left_out_is_not_new_one_filed_since_is(tmp_path, monkeypatch, effective, reads):
    more = EVIDENCE + [{"fact_id": "P7", "kind": "other_8k", "form": "8-K", "source": {"accession": "A-7"}, "effective_at": effective, "text": "a deal"}]
    runs, seeds, run = arrange(tmp_path, monkeypatch, new_evidence=more)
    assert G.analyze("TEST", "method_changed") == "ok"
    assert len(runs) == reads and seeds == [1000, 3000]


@pytest.mark.parametrize("source", ["list", "new_filing:10-Q:A-3", "web"])
def test_only_a_method_change_reuses(tmp_path, monkeypatch, source):
    runs, seeds, run = arrange(tmp_path, monkeypatch)
    G.analyze("TEST", source)
    assert len(runs) == 1


def test_a_reading_not_on_disk_reads_again(tmp_path, monkeypatch):
    runs, seeds, run = arrange(tmp_path, monkeypatch, prev={"date": "2026-12-01T00:00:00Z"})
    G.analyze("TEST", "method_changed")
    assert len(runs) == 1


def test_the_list_refresh_counts_the_reading_age_not_the_report_date(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    (tmp_path / "A.json").write_text(json.dumps({"ticker": "A", "date": "2026-12-17T00:00:00Z", "analysis": "complete",
                                                 "reading": {"date": T_OLD, "reused": True}}), encoding="utf-8")
    (tmp_path / "B.json").write_text(json.dumps({"ticker": "B", "date": "2026-12-17T00:00:00Z", "analysis": "complete"}), encoding="utf-8")
    assert G.last_analysed() == {"A": T_OLD, "B": "2026-12-17T00:00:00Z"}
