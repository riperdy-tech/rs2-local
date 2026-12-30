"""The wider search (operator 2026-12-30): new stocks come after everything else, the short check can only stop one, and names without a value wait 90 days."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import daily_report as DR  # noqa: E402
import gemini_ondemand as G  # noqa: E402
import watch  # noqa: E402
import wide_search as W  # noqa: E402

NOW = datetime.now(timezone.utc)
z = lambda **ago: (NOW - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731


@pytest.fixture
def site(tmp_path, monkeypatch):
    for m, k, v in ((G, "ONDEMAND", "ondemand"), (G, "CLAIMS", "claims"), (G, "LOG", "worker.log"), (G, "OVERLAY", "overlay.json"), (W, "LIST", "wide.json"), (W, "CHECKS", "checks.jsonl")):
        monkeypatch.setattr(m, k, tmp_path / v)
    monkeypatch.setattr(G, "SITE", tmp_path)
    monkeypatch.setattr(G, "ARM", "sonnet")
    G.ONDEMAND.mkdir()
    return tmp_path


def the_list(*rows, **ago):
    W.LIST.write_text(json.dumps({"asof": z(**(ago or {"hours": 5})), "names": [{"ticker": t} if isinstance(t, str) else t for t in rows]}), encoding="utf-8")


def report(t, **d):
    (G.ONDEMAND / f"{t}.json").write_text(json.dumps({"ticker": t, "date": z(hours=1), "analysis": "complete", **d}), encoding="utf-8")


def test_the_weeks_stocks_by_what_became_of_them(site):
    the_list("READ", "OLD", "STOP", "FAILED", "KEPT", "NEW")
    report("READ"), report("OLD", date=z(days=100)), report("FAILED", analysis="not run"), report("KEPT", date=z(days=100), retry={"at": z(hours=1), "why": "timed out"})
    W.CHECKS.write_text("".join(json.dumps({"ticker": t, "at": at, "stopped": s}) + "\n" for t, at, s in (("STOP", z(hours=1), True), ("NEW", z(days=30), True), ("READ", z(hours=2), False))), encoding="utf-8")
    p = {k: [x["ticker"] for x in v] for k, v in W.progress(G.ONDEMAND).items()}
    assert p == {"read": ["READ"], "stopped": ["STOP"], "failed": ["FAILED", "KEPT"], "to_come": ["OLD", "NEW"]}      # a stop of an earlier list does not count for this one
    assert G.wide_name() == ("OLD", "wider search", False) and G.wide_name()[0] == "NEW" and G.wide_name() is None
    assert DR.wide_lines(G.ONDEMAND) == ["   New stocks this week: 6 · 1 read in full · 1 dropped at a short check · 2 to come · 2 failed"]


def test_an_old_list_or_none_gives_no_stock(site):
    assert G.wide_name() is None and DR.wide_lines(G.ONDEMAND) == []
    the_list("NEW", days=22)
    assert G.wide_name() is None


def test_new_stocks_come_last_and_only_to_the_everyday_worker_with_room(site, monkeypatch):
    the_list("NEW")
    monkeypatch.setattr(G, "take_lock", lambda: True), monkeypatch.setattr(G, "swap", lambda: None), monkeypatch.setattr(G.watch, "hourly", lambda: None)
    monkeypatch.setattr(G, "maybe_check_filings", lambda: None), monkeypatch.setattr(G, "choose_arm", lambda home: home), monkeypatch.setattr(G, "handed_over", lambda home: False)
    monkeypatch.setattr(G, "formation_hold", lambda: False), monkeypatch.setattr(G, "VALUE_METHOD", "decided"), monkeypatch.setattr(G, "LOCK", site / "none.lock")
    left, due, taken = {"claude-weekly": (0.24, None), "claude-5h": (0.9, None)}, [("LISTED", "list", False)], []
    monkeypatch.setattr(G, "wait_for_quota", lambda *a: left)
    monkeypatch.setattr(G, "next_name", lambda: due.pop() if due else None)

    def analyze(t, source):
        taken.append((t, source))
        report(t)
        return "ok"
    monkeypatch.setattr(G, "analyze", analyze)
    monkeypatch.setattr(G, "DAILY", True)
    G.work(None, False)
    assert taken == [("LISTED", "list")]                    # 24% of the week left: kept for the stocks we follow
    left["claude-weekly"] = (0.26, None)
    monkeypatch.setattr(G, "DAILY", False)
    G.work(None, False)
    assert len(taken) == 1
    monkeypatch.setattr(G, "DAILY", True)
    G.work(None, False)
    assert taken[1:] == [("NEW", "wider search")]
    assert W.room({}, True) and not W.room({}, False) and not W.room({"claude-weekly": (0.0, None)}, False)      # a figure that is missing is not room


def run(bear, base, bull, shares=100.0, **d):
    return {"ticker": "NEW", "status": "ok", "values": {"bear": bear, "base": base, "bull": bull}, "base": {"shares": shares}, **d}


def test_the_value_is_compared_in_the_unit_that_trades():
    quote = {"price": 10.0, "marketCap": 1000.0}
    assert W.value_to_price(run(4, 8, 12), quote, lambda t: ()) == pytest.approx(0.8)
    assert W.value_to_price(run(4, 8, 12, shares=200.0), quote, lambda t: ()) == pytest.approx(1.6)              # one quoted share is two filed ones
    assert W.value_to_price(run(4, 8, 12, status="no_call"), quote, lambda t: ()) is None
    assert W.value_to_price(run(4, 8, 12), {"price": None, "marketCap": 1000.0}, lambda t: ()) is None


@pytest.mark.parametrize("res,sample,stopped", [(run(4, 9.9, 16), False, True), (run(4, 10.0, 16), False, False), (run(1, 1, 1), True, False),
                                                 ({"ticker": "NEW", "status": "no_call", "reason": "decision_invalid"}, False, False), (run(0.0, 0.0, 0.0), False, True)])
def test_the_short_check_stops_only_what_is_worth_less_than_its_price(site, monkeypatch, res, sample, stopped):
    x = {"ticker": "NEW", "sample": sample, "code_share": 0.5}
    the_list(x)
    asked = {}
    monkeypatch.setattr(W.decided_value, "value", lambda *a, **k: asked.update(k) or res)
    c = W.short_check(x, "packet", 1, {"sector": "X", "market_cap": 1000.0, "family": "operating"}, {"price": 10.0, "marketCap": 1000.0}, lambda t: ())
    assert c["stopped"] is stopped and W.checks() == [c] and c["code_share"] == 0.5 and c["market_cap"] == 1000.0
    assert asked["analysis"] is None and asked["out_root"] == W.RUNS and "m3q" not in str(W.RUNS)                # never beside the runs a report is made of
    if stopped:
        assert W.progress(G.ONDEMAND)["stopped"] and G.wide_name() is None


def test_only_a_stock_the_code_is_not_sure_of_is_checked_first():
    x = lambda c, s=False: W.unsure({"code_share": c, "sample": s})  # noqa: E731
    assert x(0.45) and x(0.45, True) and not x(0.6) and not x(0.3, True) and not W.unsure({})


def test_a_name_without_a_value_waits_90_days_unless_the_reason_can_end_by_itself(site, monkeypatch):
    no = lambda k, **d: {"verdict": "NO_CALL", "valued": False, "analysis": "complete", "no_value_reason": G.qwen_site.NO_VALUE[k], **d}  # noqa: E731
    rows = {"SHORT": no("history_short"), "LATE": no("base_year_not_latest_annual"), "ANSWER": no("decision_invalid"), "PART": no("history_short", analysis="analysis_incomplete"),
            "OFFER": {"verdict": "NO_CALL", "valued": True, "analysis": "complete", "value_base": 5.0}, "RETRY": no("history_short"), "OURS": no("engine_defect"), "WATCH": {"verdict": "WATCH", "valued": True, "value_base": 5.0}}
    G.OVERLAY.write_text(json.dumps({"tickers": rows}), encoding="utf-8")
    for t in rows:
        report(t, **({"retry": {"at": z(hours=1), "why": "x"}} if t == "RETRY" else {}))
    monkeypatch.setattr(G.Q, "screener_prices", dict)
    assert G.avoids_waiting(list(rows)) == {"SHORT"}                      # an offer can fall through without a filing the check looks for


def test_a_late_list_is_told(tmp_path):
    f = tmp_path / "candidates.json"
    assert "no list" in watch.wide_list(NOW, f)
    f.write_text(json.dumps({"asof": z(days=3)}), encoding="utf-8")
    assert watch.wide_list(NOW, f) is None
    f.write_text(json.dumps({"asof": z(days=11)}), encoding="utf-8")
    assert "11 days old" in watch.wide_list(NOW, f)


@pytest.mark.parametrize("said, stopped, read", [(0.5, True, False), (1.1, False, True), (None, False, True)])
def test_a_new_stock_is_checked_before_its_reading_and_a_stopped_one_leaves_no_report(tmp_path, monkeypatch, said, stopped, read):
    import test_reading_reuse as TR
    runs, seeds, _ = TR.arrange(tmp_path, monkeypatch)
    (tmp_path / "ondemand" / "TEST.json").unlink()
    monkeypatch.setattr(G, "VALUE_METHOD", "decided")
    x = {"ticker": "TEST", "code_share": 0.5, "sample": False}
    monkeypatch.setattr(W, "entry", lambda t: x)
    order = []
    monkeypatch.setattr(G.countries, "ensure", lambda *a, **k: order.append("countries"))
    monkeypatch.setattr(W, "short_check", lambda x, *a: order.append("check") or {"value_to_price": said, "stopped": stopped, "why": "decision_invalid"})
    monkeypatch.setattr(G.runner, "run", lambda p, seed: order.append("reading") or {"status": "complete", "run_dir": str(tmp_path / "fresh")})
    monkeypatch.setattr(G.decided_value, "value", lambda *a, **k: {"status": "no_call", "reason": "decision_invalid"})
    st = G.analyze("TEST", W.SOURCE)
    assert order[:2] == ["countries", "check"] and ("reading" in order) is read
    assert st == ("stopped" if stopped else "ok") and (tmp_path / "ondemand" / "TEST.json").exists() is read
    if read:
        assert TR.written(tmp_path)["source"] == "wider search" and TR.written(tmp_path)["wider_search"] == dict(x, short_check=said)
    order.clear()
    x["code_share"] = 0.7
    assert G.analyze("TEST", W.SOURCE) == "ok" and "check" not in order and "reading" in order                    # the code check is sure enough: read straight away
    order.clear()
    G.analyze("TEST", "list")                                                   # a stock we follow is read as before, with no short check
    assert "check" not in order and "reading" in order


def test_a_new_stock_whose_read_failed_says_where_it_came_from(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path), monkeypatch.setattr(G, "LOG", tmp_path / "worker.log")
    assert G.refusal("NEW", W.SOURCE, z(hours=0), "packet refused: x") == "refused"
    assert json.loads((tmp_path / "NEW.json").read_text(encoding="utf-8"))["source"] == "wider search"


def test_news_is_watched_only_for_the_new_stocks_worth_more_than_their_price(site, monkeypatch):
    import news_watch as N
    monkeypatch.setattr(G.Q.book_paths, "operator_excluded", list)
    rows = {"DEAR": ("AVOID", W.SOURCE), "NONE": ("NO_CALL", W.SOURCE), "GOOD": ("BUY", W.SOURCE), "SOSO": ("WATCH", W.SOURCE), "LISTED": ("AVOID", "screener list refresh")}
    G.OVERLAY.write_text(json.dumps({"tickers": {t: {"verdict": v, "source": s} for t, (v, s) in rows.items()}}), encoding="utf-8")
    for t in rows:
        report(t, tasks={task: [{"claim": "x"}] for _, task in N.POINT_TASKS})
    assert set(N.reports()) == {"GOOD", "SOSO", "LISTED"}
