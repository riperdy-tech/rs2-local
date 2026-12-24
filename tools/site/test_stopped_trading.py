"""A name whose shares stopped trading (taken private, delisted or halted) is refused before any filing is read or model asked, and the
daily status lists it (2026-12-21). Only a fresh price download decides; a failed or empty one is never read as a stop. Generic names only."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily_report as R  # noqa: E402
import gemini_ondemand as G  # noqa: E402
import qwen_site  # noqa: E402

T = "2026-12-21T05:00:00Z"


def _bars(*days):
    return lambda t: [(d, 10.0) for d in days]


def test_a_last_close_more_than_two_weeks_old_is_a_stop_and_names_its_day():
    why = G.stopped_trading("AAA", T, fetch=_bars("2026-11-13", "2026-11-16"))
    assert why == f"{qwen_site.NO_VALUE['stopped_trading']} (last close 2026-11-16)"


def test_a_recent_close_or_a_holiday_gap_inside_the_window_is_not_a_stop():
    assert G.stopped_trading("AAA", T, fetch=_bars("2026-12-17", "2026-12-18")) is None
    assert G.stopped_trading("AAA", T, fetch=_bars("2026-12-07")) is None            # exactly STOPPED_DAYS before T


def test_a_failed_or_empty_download_is_never_a_stop():
    def boom(t):
        raise ValueError("no daily prices for AAA")
    assert G.stopped_trading("AAA", T, fetch=boom) is None
    assert G.stopped_trading("AAA", T, fetch=_bars()) is None


def test_a_bar_of_the_decision_day_itself_is_left_out():
    assert G.stopped_trading("AAA", T, fetch=_bars("2026-11-16", "2026-12-21"))      # a session still open on the day is not counted


def test_analyze_refuses_a_stopped_name_before_any_packet_or_call(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path / "ondemand")
    monkeypatch.setattr(G, "LOG", tmp_path / "worker.log")
    monkeypatch.setattr(G.Q, "verified_commit", lambda: ("c0ffee", "rec"))
    monkeypatch.setattr(G.Q, "now_z", lambda: T)
    monkeypatch.setattr(G, "stopped_trading", lambda t, when: f"{qwen_site.NO_VALUE['stopped_trading']} (last close 2026-11-16)")
    monkeypatch.setattr(G.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no packet for a stopped name")))
    assert G.analyze("AAA", "method_changed") == "refused"
    rep = json.loads((tmp_path / "ondemand" / "AAA.json").read_text(encoding="utf-8"))
    assert rep["valued"] is False and rep["no_value_reason"].startswith(qwen_site.NO_VALUE["stopped_trading"])
    assert "AAA" not in G.method_stale() or not G.decided()                         # a refused report is not re-valued by a method change


def test_a_missing_market_value_keeps_the_valued_report_and_rests_the_name_for_a_day(tmp_path, monkeypatch):
    import formation_value as FV
    od = tmp_path / "ondemand"
    od.mkdir()
    for k, v in (("SITE", tmp_path), ("ONDEMAND", od), ("LOG", tmp_path / "worker.log"), ("CLAIMS", tmp_path / "claims"), ("STALE_ONLY", True), ("ARM", "glm")):
        monkeypatch.setattr(G, k, v)
    now = G.Q.now_z()
    monkeypatch.setattr(G.Q, "verified_commit", lambda: ("c0ffee", "rec"))
    monkeypatch.setattr(G.Q, "now_z", lambda: now)
    monkeypatch.setattr(G, "stopped_trading", lambda t, when: None)
    monkeypatch.setattr(FV, "stocks_rows", lambda c: {"AAA": {"marketCap": 0}, "NEW": {"marketCap": 0}})
    (od / "AAA.json").write_text(json.dumps({"ticker": "AAA", "date": "2026-12-01T00:00:00Z", "valued": True, "analysis": "complete"}), encoding="utf-8")
    monkeypatch.setattr(G.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("reached the packet")))
    assert G.analyze("AAA", "method_changed") == "kept"
    rep = json.loads((od / "AAA.json").read_text(encoding="utf-8"))
    assert rep["valued"] is True and rep["retry"] == {"at": now, "why": G.NO_MARKET_VALUE}
    monkeypatch.setattr(G, "method_stale", lambda: {"AAA"})
    monkeypatch.setattr(G, "published_buys", lambda: set())
    monkeypatch.setattr(G.Q, "list_names", lambda: ["AAA"])
    monkeypatch.setattr(G.Q.book_paths, "operator_excluded", lambda: [])
    assert G.next_name() is None and G.resting(G._dt(now) + G.timedelta(hours=25)) == set()       # not at once again; the next day it is
    try:
        G.analyze("NEW", "web")
    except AssertionError as e:
        assert "reached the packet" in str(e)                                          # no earlier value to keep: read as before
    else:
        raise AssertionError("a name without an earlier value is read as before")


def test_the_daily_status_lists_stopped_names(tmp_path):
    d = tmp_path / "ondemand"
    d.mkdir()
    (d / "AAA.json").write_text(json.dumps({"ticker": "AAA", "valued": False,
                                            "no_value_reason": qwen_site.NO_VALUE["stopped_trading"] + " (last close 2026-11-16)"}), encoding="utf-8")
    (d / "BBB.json").write_text(json.dumps({"ticker": "BBB", "valued": True, "no_value_reason": None}), encoding="utf-8")
    (d / "CCC.json").write_text("{", encoding="utf-8")                              # a report being written is skipped
    assert R.stopped_names(d) == ["AAA"]
    assert R.stopped_lines(["AAA"]) == ["Stopped trading (taken private, delisted or halted), not valued; take off the screener list: AAA"]
    assert R.stopped_lines([]) == []
