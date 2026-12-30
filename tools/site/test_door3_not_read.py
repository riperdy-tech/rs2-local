"""Operator 2026-12-28, "Then dont read it": the names only Door 3 lists are not read again; the BUYs that are not on the list are."""
import json

import pytest

import gemini_ondemand as G  # noqa: E402
import news_watch as N  # noqa: E402


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path / "ondemand")
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "SITE", tmp_path)
    monkeypatch.setattr(G, "LOG", tmp_path / "worker.log")
    monkeypatch.setattr(G, "OVERLAY", tmp_path / "overlay.json")
    monkeypatch.setattr(G, "FILING_CHECK_STATE", tmp_path / "filing_check.json")
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "queue.jsonl")
    monkeypatch.setattr(G.Q.book_paths, "operator_excluded", lambda: ["OUT"])
    monkeypatch.setattr(G.Q, "list_names", lambda: ["ONE", "THREE", "HELD3"])
    monkeypatch.setattr(G.Q, "door3_only", lambda: {"THREE", "HELD3"})
    monkeypatch.setattr(G, "method_stale", set)
    monkeypatch.setattr(G, "ARM", "sonnet")
    G.OVERLAY.write_text(json.dumps({"tickers": {"HELD3": {"verdict": "BUY"}, "THREE": {"verdict": "AVOID"}, "OFF": {"verdict": "BUY"},
                                                 "OUT": {"verdict": "BUY"}, "GONE": {"verdict": "WATCH"}}}), encoding="utf-8")
    return tmp_path


def _all():
    out = []
    while (n := G.next_name()) is not None:
        out.append(n)
    return out


def test_a_door_3_name_is_not_refreshed_and_a_buy_off_the_list_is(site):
    assert G.not_read() == {"THREE"} and G.read_names() == ["ONE", "HELD3", "OFF"]
    assert sorted(t for t, *_ in _all()) == ["HELD3", "OFF", "ONE"]


def test_a_request_for_a_door_3_name_is_still_read(site):
    (site / "queue.jsonl").write_text(json.dumps({"ticker": "THREE", "source": "web"}) + "\n", encoding="utf-8")
    assert G.next_name() == ("THREE", "web", True)


def test_a_new_method_values_a_door_3_name_again_only_without_a_model(site, monkeypatch):
    monkeypatch.setattr(G, "method_stale", lambda: {"THREE"})
    assert "THREE" not in [t for t, *_ in _all()]
    monkeypatch.setattr(G, "STALE_ONLY", True)
    assert _all() == []
    monkeypatch.setattr(G, "NO_CALLS", True)
    assert _all() == [("THREE", "method_changed", False)]


def test_the_filing_check_asks_for_the_buys_off_the_list_and_not_for_door_3(site, monkeypatch):
    G.ONDEMAND.mkdir()
    for t in ("ONE", "THREE", "OFF", "GONE"):
        (G.ONDEMAND / f"{t}.json").write_text(json.dumps({"ticker": t, "date": "2026-12-01T00:00:00Z"}), encoding="utf-8")
    monkeypatch.setattr(G, "triggering_filing", lambda subs, since, now, **k: None)
    asked = []
    r = G.check_filings(get=lambda url: asked.append(url) or "{}", ciks={t: t for t in ("ONE", "THREE", "OFF", "GONE")})
    assert r["checked"] == 2 and r["errors"] == [] and [u.split("CIK")[1] for u in asked] == ["ONE.json", "OFF.json"]


def test_the_news_watch_leaves_door_3_names_out(site):
    G.ONDEMAND.mkdir()
    for t in ("ONE", "THREE", "HELD3"):
        (G.ONDEMAND / f"{t}.json").write_text(json.dumps({"ticker": t, "tasks": {task: [{"claim": "x"}] for _, task in N.POINT_TASKS}}), encoding="utf-8")
    assert set(N.reports()) == {"ONE", "HELD3"}


def test_a_list_that_cannot_be_read_leaves_nobody_out(site, monkeypatch):
    def boom():
        raise RuntimeError("no verified screener run")
    monkeypatch.setattr(G.Q, "door3_only", boom)
    assert G.not_read() == set()


def test_a_door_3_name_never_read_does_not_keep_the_fill_open(site):
    assert G.fill_state({"ONE", "HELD3"}) == (2, 2) and G.fill_state({"ONE"}) == (2, 1)


@pytest.mark.door3
def test_door_3_only_reads_the_doors_and_not_the_other_tags(monkeypatch):
    rows = {"A": ["DOOR_3_TREND_LEADER"], "B": ["DOOR_3_TREND_LEADER", "HYSTERESIS_RETAINED"], "C": ["DOOR_1_COMPOUNDER", "HYSTERESIS_RETAINED"],
            "D": ["DOOR_3_TREND_LEADER", "DOOR_2_VALUE_GAP"], "E": None, "F": ["DOOR_4_STEADY_VALUE"]}
    monkeypatch.setattr(G.Q, "screener_rows", lambda: {t: {"fct_nominated_doors": v} for t, v in rows.items()})
    assert G.Q.door3_only() == {"A", "B"}


# ---- operator 2026-12-28, "Ok. 90 days.": an AVOID waits 90 days for its refresh -----------------------------------------------------------

def _aged(site, monkeypatch, days, *, verdict="AVOID", value=8.0, price=10.0, **rep):
    from datetime import datetime, timedelta, timezone
    G.ONDEMAND.mkdir()
    monkeypatch.setattr(G.Q, "list_names", lambda: ["ONE"])
    monkeypatch.setattr(G.Q, "screener_prices", lambda: {} if price is None else {"ONE": price})
    G.OVERLAY.write_text(json.dumps({"tickers": {"ONE": {"verdict": verdict, "value_base": value}}}), encoding="utf-8")
    at = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    (G.ONDEMAND / "ONE.json").write_text(json.dumps(dict({"ticker": "ONE", "date": at}, **rep)), encoding="utf-8")
    return [t for t, *_ in _all()]


@pytest.mark.parametrize("days, kw, read", [
    (31, {}, False), (89, {}, False), (91, {}, True),                          # an AVOID above our value
    (31, {"price": 8.0}, True), (31, {"price": 5.0}, True),                    # its price came down to our value
    (31, {"price": None}, True), (31, {"value": None}, True),                  # nothing to compare: due as before
    (31, {"verdict": "WATCH"}, True), (31, {"verdict": "BUY"}, True), (29, {"verdict": "BUY"}, False),
    (31, {"value": 0.0}, False),                                               # a value of zero is a value
])
def test_an_avoid_waits_ninety_days_unless_its_price_came_down_to_our_value(site, monkeypatch, days, kw, read):
    assert _aged(site, monkeypatch, days, **kw) == (["ONE"] if read else [])


def test_an_avoid_whose_last_read_failed_is_tried_again(site, monkeypatch):
    assert _aged(site, monkeypatch, 31, retry={"at": "2026-12-01T00:00:00Z"}) == ["ONE"]


# ---- 2026-12-28: a name read by the fallback arm is recorded as that arm's ------------------------------------------------------------------

def test_the_records_name_the_arm_that_read_each_name(site, monkeypatch):
    for a in ("call", "reply_problem", "PROMPT_BYTE_LIMIT", "gpu_preflight", "model_show", "MODEL", "M3M_DIR"):
        monkeypatch.setattr(G.runner, a, getattr(G.runner, a, None), raising=False)
    monkeypatch.setattr(G.runner.ollama_raw, "ollama_version", None)
    for a in ("ARM", "GEM_MODEL", "FLOORS", "LOCK", "USAGE", "EFFORT"):
        monkeypatch.setattr(G, a, getattr(G, a))
    G.set_arm("sonnet")
    monkeypatch.setattr(G.watch, "hourly", lambda: None)
    monkeypatch.setattr(G, "formation_hold", lambda: False)
    monkeypatch.setattr(G, "maybe_check_filings", lambda: None)
    readers, names, seen = iter(["sonnet", "helium", "sonnet"]), iter([("A", "list", False), ("B", "list", False), None]), []
    monkeypatch.setattr(G, "choose_arm", lambda home: None)
    monkeypatch.setattr(G, "wait_for_quota", lambda home, do_publish: G.set_arm(next(readers)) or {})
    monkeypatch.setattr(G, "next_name", lambda: next(names))
    G.ONDEMAND.mkdir()
    (G.ONDEMAND / "A.json").write_text("{}", encoding="utf-8")

    def analyze(t, source):
        seen.append((t, G.runner.MODEL.split(" via ")[0], G.runner.M3M_DIR.name))
        return "refused"
    monkeypatch.setattr(G, "analyze", analyze)
    assert G.work(None, False) == 0
    assert seen == [("A", "claude-sonnet-5-6", "m3m_sonnet"), ("B", "gemini-helium-medium", "m3m_helium")]


def test_helium_leaves_the_refresh_of_a_buy_to_sonnet(site, monkeypatch):
    monkeypatch.setattr(G, "ARM", "helium")
    assert [t for t, *_ in _all()] == ["ONE"]                     # HELD3 and OFF are BUYs
