"""news_watch: the gather's new-headline rule, the reader's prompt and the code checks on its answer, the several-stock split, the
warnings, the re-read cap, the site fields. Synthetic rows and replies; no network, no model."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import news_watch as N  # noqa: E402

DAY = "2026-11-25"
REAL_HELD, REAL_CAP, REAL_CLOUD = N.held, N.rereads_cap, N.cloud_reader
NOW = datetime(2026, 11, 25, 21, 0, tzinfo=timezone.utc)


def claim(s):
    return {"claim": s, "support": "supported"}


def report(ticker="AAA", date="2026-11-10T00:00:00Z", accepted="2026-11-05T21:00:00Z"):
    return {"ticker": ticker, "date": date, "based_on": {"accepted_utc": accepted, "decision_time": date},
            "tasks": {"risks": [claim("Loss of the largest customer would cut revenue."), claim("A patent suit is pending.")],
                      "competitive_position": [claim("Two rivals are adding capacity.")],
                      "growth_thesis": [claim("The new plant must open in 2027.")],
                      "material_events": [claim("The company agreed to buy a smaller rival.")]}}


def row(title, snippet="", url=None):
    return {"title": title, "snippet": snippet, "url": url or "https://news.example/" + title.replace(" ", "-").lower(), "source": "wire",
            "date": DAY, "found_by": ["w_name"]}


ROWS = [row("Alpha Corp loses its largest customer to a rival", "Alpha Corp said its largest customer will not renew its supply contract."),
        row("Alpha Corp largest customer walks away", "The customer accounted for a fifth of Alpha Corp revenue."),
        row("Alpha Corp shares fall 9 percent")]
POINT_IDS = {"R1", "R2", "C1", "G1"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name, sub in (("NEWS", ""), ("RAW", "raw"), ("SEEN", "seen"), ("CHECKS", "checks"), ("WARNINGS", "warnings.jsonl"),
                      ("STATE", "state.json"), ("USAGE", "usage.jsonl"), ("LOG", "log"), ("TRACK", "track.json")):
        monkeypatch.setattr(N, name, tmp_path / sub if sub else tmp_path)
    monkeypatch.setattr(N, "reports", lambda: {"AAA": report()})
    monkeypatch.setattr(N, "held", lambda reps=None: set())           # no stock is held unless a test says so (holding)
    monkeypatch.setattr(N, "rereads_cap", lambda room=None: 3)        # the lean cap unless a test says so; the meter is never asked
    monkeypatch.setattr(N, "companies", lambda: {"AAA": "Alpha Corp"})
    monkeypatch.setattr(N, "last_close", lambda t, stocks=None: 12.5)
    monkeypatch.setattr(N, "cloud_reader", lambda: None)              # no cloud reader unless a test passes one
    monkeypatch.setattr(N.paths, "resolve", lambda key: tmp_path / "screener")
    (tmp_path / "screener").mkdir()
    (tmp_path / "screener" / "stocks.json").write_text(json.dumps(
        [{"symbol": "AAA", "name": "Alpha Corp", "industry": "Steel", "sector": "Basic Materials", "price": 12.5}]), encoding="utf-8")
    return tmp_path


def event(**k):
    return {"items": ["N1", "N2"], "touches": ["R1"], "new_matter": False, "direction": "worse", "serious": True,
            "why": "The largest customer will not renew.", "quote_item": "N1", "quote": "largest customer will not renew its supply contract", **k}


# ------------------------------------------------------------ gather
def test_a_first_gather_is_the_baseline_and_a_later_day_keeps_only_what_is_new(home):
    assert N.new_rows("AAA", "2026-11-24", ROWS[:1]) == ([], True)
    assert N.new_rows("AAA", DAY, ROWS) == (ROWS[1:], False)
    assert N.new_rows("AAA", "2026-11-26", ROWS) == ([], False)


def test_the_same_headline_at_another_address_is_not_new(home):
    N.new_rows("AAA", "2026-11-24", ROWS[:1])
    assert N.new_rows("AAA", DAY, [row(ROWS[0]["title"].upper() + "!", url="https://other.example/x")])[0] == []


def test_seen_keys_are_dropped_after_the_keep_window(home):
    N.new_rows("AAA", "2026-09-01", ROWS[:1])
    assert N.new_rows("AAA", DAY, ROWS[:1])[0] == ROWS[:1]


def test_gather_writes_one_file_a_stock_and_counts_a_failed_search(home, monkeypatch):
    monkeypatch.setattr(N, "reports", lambda: {"AAA": report(), "BBB": report("BBB")})

    def search(company, ticker, day):
        if ticker == "BBB":
            raise RuntimeError("every news query failed")
        return ROWS
    out = N.gather(search=search, now=NOW, sleep=lambda s: None)
    assert (out["gathered"], out["errors"], out["with_new"]) == (1, ["BBB"], 0)          # a first gather is not "new"
    assert json.loads((home / "raw" / "AAA" / f"{DAY}.json").read_text(encoding="utf-8")) == {
        "ticker": "AAA", "day": DAY, "company": "Alpha Corp", "found": 3, "first_gather": True, "rows": []}
    assert "error" in json.loads((home / "raw" / "BBB" / f"{DAY}.json").read_text(encoding="utf-8"))
    again = N.gather(search=lambda c, t, d: ROWS, now=NOW, sleep=lambda s: None)          # a rerun takes only the stock that failed
    assert again["gathered"] == 1


def test_gather_pauses_between_batches_and_keeps_the_docker_marker(home, monkeypatch):
    monkeypatch.setattr(N, "reports", lambda: {f"T{i:02d}": report(f"T{i:02d}") for i in range(N.GATHER_BATCH + 1)})
    monkeypatch.setattr(N, "companies", lambda: {})
    slept = []
    N.gather(search=lambda c, t, d: [], now=NOW, sleep=slept.append, marker=home / "cache" / "monitor_gather.running")
    assert slept == [N.GATHER_PAUSE_S] and (home / "cache" / "monitor_gather.running").exists()


# ------------------------------------------------------------ the prompt and the checks on a reply
def test_the_prompt_carries_the_stocks_own_points_its_known_events_and_earlier_warnings():
    p = N.prompt([("AAA", "Alpha Corp", report(), DAY, ROWS, [{"day": "2026-11-20", "headline": "Fire at Alpha plant", "why": "A plant fire stopped output."}])])
    for s in ("R1: Loss of the largest customer", "R2: A patent suit", "C1: Two rivals", "G1: The new plant", "- The company agreed to buy",
              "W1: (2026-11-20) Fire at Alpha plant | A plant fire stopped output.", "N1: Alpha Corp loses its largest customer", '"N3"',
              "one company"):
        assert s in p
    assert "AAA.R1" not in p


def test_a_several_stock_prompt_names_every_id_by_its_stock():
    p = N.prompt([("AAA", "Alpha Corp", report(), DAY, ROWS, []), ("BBB", "Beta Inc", report("BBB"), DAY, ROWS[:1], [])])
    assert "AAA.R1: Loss" in p and "BBB.N1: Alpha" in p and '"AAA.N3"' in p and "several companies" in p


def test_an_event_passes_when_its_items_points_and_quote_are_real():
    e = N.checked_event(event(), ROWS, POINT_IDS)
    assert e["ok"] and e["failed"] == [] and [h["title"] for h in e["headlines"]] == [ROWS[0]["title"], ROWS[1]["title"]]


@pytest.mark.parametrize("change, why", [
    ({"quote": "largest customer has cancelled every order"}, "quote_not_in_item"),
    ({"quote": "largest customer"}, "quote_not_in_item"),                                 # under four words
    ({"quote_item": "N2"}, "quote_not_in_item"),                                          # the words are another item's
    ({"quote_item": "N3"}, "quote_item_unknown"),                                         # not one of the event's items
    ({"items": ["N1", "N9"]}, "item_unknown"),
    ({"touches": ["R7"]}, "point_unknown"),
    ({"touches": []}, "no_point_and_not_new"),
])
def test_an_event_that_fails_a_check_is_kept_with_its_reason(change, why):
    e = N.checked_event(event(**change), ROWS, POINT_IDS)
    assert not e["ok"] and why in e["failed"]


def test_a_new_matter_needs_no_point():
    assert N.checked_event(event(touches=[], new_matter=True), ROWS, {"R1"})["ok"]


def test_a_reply_is_parsed_from_json_with_text_around_it_and_refused_otherwise():
    assert N.parse_reply('Here:\n{"events": []}\n') == []
    assert N.parse_reply("nothing") is None and N.parse_reply('{"items": []}') is None


def test_a_several_stock_reply_is_split_and_a_mixed_event_is_set_aside():
    ev = [{"items": ["AAA.N1"], "touches": ["AAA.R1"], "quote_item": "AAA.N1"},
          {"items": ["BBB.N1"], "touches": ["AAA.R1"], "quote_item": "BBB.N1"},            # another stock's point
          {"items": ["N1"], "touches": [], "quote_item": "N1"},                            # no stock named
          {"items": ["CCC.N1"], "touches": [], "quote_item": "CCC.N1"}]                    # a stock that was not asked
    per = N.split_batch(ev, ["AAA", "BBB"])
    assert per["AAA"] == [{"items": ["N1"], "touches": ["R1"], "quote_item": "N1"}] and per["BBB"] == [] and len(per["_mixed"]) == 3


def test_a_ticker_with_a_dot_keeps_its_ids():
    per = N.split_batch([{"items": ["AB.C.N2"], "touches": ["AB.C.R1"], "quote_item": "AB.C.N2"}], ["AB.C"])
    assert per["AB.C"] == [{"items": ["N2"], "touches": ["R1"], "quote_item": "N2"}]


# ------------------------------------------------------------ readers
def jobs(*tickers):
    return [(t, t, report(t), DAY, ROWS, []) for t in tickers]


def never(*a, **k):
    pytest.fail("not expected to be called")


def test_the_local_reader_takes_one_stock_a_call(home):
    calls = []

    def ollama(model, text, label):
        calls.append(label)
        return '{"events": []}'
    out = N.read_jobs(jobs("AAA", "BBB"), reader="ollama:m", ollama=ollama, cloud=never)
    assert calls == [f"AAA:{DAY}", f"BBB:{DAY}"] and out == {"AAA": ("ollama:m", []), "BBB": ("ollama:m", [])}


def test_a_stock_the_local_reader_cannot_read_goes_to_gemini_in_batches(home):
    def ollama(model, text, label):
        raise OSError("connection refused")
    sent = []

    def gemini(text, label):
        sent.append(label)
        return json.dumps({"events": [{"items": ["AAA.N1"], "touches": ["AAA.R1"], "quote_item": "AAA.N1"}]})
    out = N.read_jobs(jobs("AAA", "BBB"), reader="ollama:m", ollama=ollama, cloud=lambda: ("gemini", gemini))
    assert sent == [f"{DAY}:AAA,BBB"] and out["AAA"][0] == "gemini" and len(out["AAA"][1]) == 1 and out["BBB"] == ("gemini", [])


def test_a_large_local_size_is_read_again_by_the_cloud_and_the_local_read_is_kept(home):
    def ollama(model, text, label):
        return json.dumps({"events": [{"items": ["N1"], "value_effect": "-2.5%" if label.startswith("AAA") else 1.9}]})
    sent = []

    def gemini(text, label):
        sent.append(label)
        return json.dumps({"events": [{"items": ["N1"], "value_effect": -6}]})
    out = N.read_jobs(jobs("AAA", "BBB"), reader="ollama:m", ollama=ollama, cloud=lambda: ("gemini", gemini))
    assert sent == [f"{DAY}:AAA"]                                          # 1.9 stays local; |-2.5| reaches ESCALATE
    assert out["AAA"] == ("gemini", [{"items": ["N1"], "value_effect": -6}], ("ollama:m", [{"items": ["N1"], "value_effect": "-2.5%"}]))
    assert out["BBB"] == ("ollama:m", [{"items": ["N1"], "value_effect": 1.9}])


def test_with_no_cloud_reader_the_large_local_read_stands(home):
    ev = [{"items": ["N1"], "value_effect": 8}]
    out = N.read_jobs(jobs("AAA"), reader="ollama:m", ollama=lambda m, t, l: json.dumps({"events": ev}), cloud=lambda: None)
    assert out == {"AAA": ("ollama:m", ev)}
    out = N.read_jobs(jobs("AAA"), reader="ollama:m", ollama=lambda m, t, l: json.dumps({"events": ev}),
                      cloud=lambda: ("gemini", lambda text, label: None))
    assert out == {"AAA": ("ollama:m", ev)}


def test_the_check_file_keeps_the_local_read_the_cloud_replaced(home):
    gathered(home)
    out = N.check(now=NOW, reader="ollama:m", ollama=lambda m, text, label: json.dumps({"events": [event(value_effect=3)]}),
                  cloud=lambda: ("gemini", lambda text, label: json.dumps({"events": [event(value_effect=-7)]})))
    assert out["checked"] == 1
    f = json.loads((home / "checks" / DAY / "AAA.json").read_text(encoding="utf-8"))
    assert f["reader"] == "gemini" and f["events"][0]["value_effect"] == -7
    assert f["first_read"]["reader"] == "ollama:m" and f["first_read"]["events"][0]["value_effect"] == 3
    assert N.warnings_log()[0]["reader"] == "gemini"


def test_no_reader_leaves_the_stock_unread(home):
    assert N.read_jobs(jobs("AAA"), reader="cloud", cloud=lambda: None) == {"AAA": None}


# ------------------------------------------------------------ check, act, the site
def gathered(home, day=DAY, rows=ROWS, first=False):
    N._write(home / "raw" / "AAA" / f"{day}.json", {"ticker": "AAA", "day": day, "company": "Alpha Corp", "first_gather": first, "rows": rows})


def test_check_writes_the_check_file_and_one_warning_an_event(home):
    gathered(home)
    reply = json.dumps({"events": [event(), event(items=["N3"], quote_item="N3", quote="no such words in the item")]})
    out = N.check(now=NOW, reader="ollama:m", ollama=lambda m, text, label: reply)
    assert out == {"checked": 1, "warnings": 1, "serious": 1, "unread": 0, "calls": 0, "tokens": 0}     # the test reader writes no usage row
    w = N.warnings_log()[0]
    assert (w["ticker"], w["day"], w["outlets"], w["touches"][0]["id"], w["close_at_warning"]) == ("AAA", DAY, 2, "R1", 12.5)
    assert w["touches"][0]["claim"].startswith("Loss of the largest customer")
    assert [e["ok"] for e in json.loads((home / "checks" / DAY / "AAA.json").read_text(encoding="utf-8"))["events"]] == [True, False]
    assert N.check(now=NOW, reader="ollama:m", ollama=never)["checked"] == 0


def test_an_unread_stock_raises_nothing_and_is_taken_again(home):
    gathered(home)
    out = N.check(now=NOW, reader="cloud", cloud=lambda: ("gemini", lambda text, label: None))
    assert out["unread"] == 1 and not (home / "checks" / DAY / "AAA.json").exists()      # the next run takes it again


def warn(home, ticker, wid, day=DAY, serious=True, direction="worse", version=N.CHECK_VERSION):
    with (home / "warnings.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": wid, "ticker": ticker, "day": day, "at": f"{day}T21:30:00Z", "reader": "gemini", "check_version": version,
                            "serious": serious, "direction": direction,
                            "new_matter": False, "why": "why " + wid, "quote": "q", "touches": [], "headline": "headline " + wid,
                            "url": "u", "source": "s", "outlets": 1}) + "\n")


def acting(home, monkeypatch, tickers):
    monkeypatch.setattr(N, "reports", lambda: {t: report(t) for t in tickers})


HIT = ("8-K", "0001-26-000001")


def test_act_tells_once_and_queues_the_stock_that_has_filed_first(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB", "CCC", "DDD"])
    for t in ("AAA", "BBB", "CCC", "DDD"):
        warn(home, t, t.lower() + "1")
    warn(home, "BBB", "b2", serious=False)
    queued, told = [], []

    def enqueue(w, hit):
        queued.append((w["ticker"], hit))
        return True

    def notify(text):
        told.append(text)
        return True
    out = N.act(now=NOW, notify=notify, enqueue=enqueue, filed=lambda t, since, now: HIT if t == "DDD" else None)
    assert queued == [("DDD", HIT), ("AAA", None), ("BBB", None)] and out["over_cap"] == ["CCC"]
    assert out["told"] == 0 and told == []                   # no held stock: nothing is sent at once, the daily status counts them
    later = datetime(2026, 11, 26, 21, 0, tzinfo=timezone.utc)
    assert N.act(now=later, notify=never, enqueue=enqueue, filed=lambda t, since, now: None)["queued"] == ["CCC"]      # nothing is told twice
    assert N.act(now=later, notify=never, enqueue=never, filed=never)["queued"] == []           # all settled


def test_act_queues_up_to_the_cap_worst_first(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB", "CCC", "DDD", "EEE"])
    for t, wid, d in (("AAA", "a1", "better"), ("BBB", "b1", "worse"), ("CCC", "c1", "worse"), ("DDD", "d1", "unclear"), ("EEE", "e1", "worse")):
        warn(home, t, wid, direction=d)
    queued = []

    def enqueue(w, hit):
        queued.append(w["ticker"])
        return True
    out = N.act(now=NOW, notify=lambda text: True, enqueue=enqueue, filed=lambda t, since, now: HIT)
    assert queued == ["BBB", "CCC", "EEE"] and out["over_cap"] == ["DDD", "AAA"]
    later = datetime(2026, 11, 26, 21, 0, tzinfo=timezone.utc)
    assert N.act(now=later, notify=never, enqueue=enqueue, filed=lambda t, since, now: HIT)["queued"] == ["DDD", "AAA"]     # the next day takes the rest


def test_a_stock_already_queued_is_settled_and_does_not_use_the_cap(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB", "CCC", "DDD"])
    for t in ("AAA", "BBB", "CCC", "DDD"):
        warn(home, t, t.lower())
    out = N.act(now=NOW, notify=lambda text: True, enqueue=lambda w, hit: w["ticker"] != "AAA", filed=lambda t, since, now: HIT)
    assert out["queued"] == ["BBB", "CCC", "DDD"] and out["over_cap"] == []
    assert N.act(now=NOW, notify=never, enqueue=never, filed=never)["queued"] == []


def test_a_report_made_after_the_warning_settles_it_and_an_unreadable_sec_list_still_queues(home, monkeypatch):
    monkeypatch.setattr(N, "reports", lambda: {"AAA": report(date="2026-11-26T00:00:00Z"), "BBB": report("BBB")})
    warn(home, "AAA", "a1")
    warn(home, "BBB", "b1")
    warn(home, "CCC", "c1")                                       # no report any more
    queued = []

    def filed(t, since, now):
        raise OSError("SEC unreachable")

    def enqueue(w, hit):
        queued.append((w["ticker"], hit))
        return True
    out = N.act(now=NOW, notify=lambda text: True, enqueue=enqueue, filed=filed)
    assert out["queued"] == ["BBB"] and queued == [("BBB", None)]
    assert sorted(json.loads((home / "state.json").read_text(encoding="utf-8"))["settled"]) == ["a1", "b1", "c1"]


def test_filed_since_takes_the_newest_event_or_periodic_filing_after_the_report(home):
    keys = ("accessionNumber", "form", "filingDate", "acceptanceDateTime", "reportDate", "items", "primaryDocument")
    rows = [("A-3", "4", "2026-11-20", "2026-11-20T14:00:00.000Z", "", "", "d.htm"),
            ("A-2", "8-K", "2026-11-18", "2026-11-18T14:00:00.000Z", "", "8.01", "d.htm"),
            ("A-1", "8-K", "2026-11-01", "2026-11-01T14:00:00.000Z", "", "1.01", "d.htm")]
    subs = json.dumps({"filings": {"recent": {k: [r[i] for r in rows] for i, k in enumerate(keys)}}}).encode()
    since = datetime(2026, 11, 10, tzinfo=timezone.utc)
    assert N.filed_since("AAA", since, NOW, get=lambda url: subs, ciks={"AAA": "0000000001"}) == ("8-K", "A-2")
    assert N.filed_since("AAA", datetime(2026, 11, 22, tzinfo=timezone.utc), NOW, get=lambda url: subs, ciks={"AAA": "0000000001"}) is None
    with pytest.raises(ValueError):
        N.filed_since("AAA", since, NOW, get=lambda url: subs, ciks={})


def test_the_site_shows_recent_warnings_and_marks_a_serious_one_raised_after_the_report(home):
    warn(home, "AAA", "old", day="2026-11-01")                   # outside the show window, and before the report was made
    warn(home, "AAA", "note", day="2026-11-20", serious=False)
    warn(home, "AAA", "new", day="2026-11-24")
    warn(home, "BBB", "other")
    news, review = N.for_site(report(), N.warnings_log(), now=NOW)
    assert [w["id"] for w in news] == ["new", "note"] and review["id"] == "new" and review["since"] == "2026-11-24"
    again = report(date="2026-11-25T00:00:00Z")                  # read again after the warning: no longer under review, the news still shown
    assert N.for_site(again, N.warnings_log(), now=NOW) == (news, None)
    assert N.for_site(report("ZZZ"), N.warnings_log(), now=NOW) == ([], None)


def test_the_track_record_logs_the_closes_around_a_warning_as_they_come(home):
    warn(home, "AAA", "w1", day="2026-11-24")
    warn(home, "BBB", "w2", day="2026-11-24")
    days = ["2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25"]

    def prices(ticker, now):
        if ticker == "BBB":
            raise RuntimeError("no completed-session close")
        return {"closes": [{"date": d, "close": 10.0 + k} for k, d in enumerate(days)]}
    out = N.track(now=NOW, prices=prices)
    assert out == {"w1": {"ticker": "AAA", "day": "2026-11-24", "serious": True, "direction": "worse", "held": None, "kind": "news",
                          "before": 11.0, "at": 12.0, "after_1": 13.0, "after_20": None, "after_60": None}}   # the stock with no prices waits for the next run
    days += [f"2026-12-{d:02d}" for d in range(1, 21)]
    assert N.track(now=NOW, prices=prices)["w1"]["after_20"] == 10.0 + 22


def test_the_cloud_reader_is_gemini_then_sonnet_then_none(home, monkeypatch):
    low = {"gemini": True, "sonnet": False}
    arm = []
    monkeypatch.setattr(N.G, "set_arm", arm.append)
    monkeypatch.setattr(N.G, "quota_low", lambda: low[arm[-1]])
    assert REAL_CLOUD()[0] == "sonnet"
    low["gemini"] = False
    assert REAL_CLOUD()[0] == "gemini"
    low.update(gemini=True, sonnet=True)
    assert REAL_CLOUD() is None


def test_on_a_first_gather_only_headlines_the_engine_dates_as_recent_are_new(home):
    rows = [dict(ROWS[0], age_hours=5.0), dict(ROWS[1], age_hours=72.0), dict(ROWS[2], age_hours=None)]
    assert N.new_rows("AAA", DAY, rows) == (rows[:1], True)
    assert N.new_rows("AAA", "2026-11-26", rows) == ([], False)            # the baseline rows are seen, not new the day after


@pytest.mark.parametrize("line, hours", [("23 hours ago | The Journal on MSN", 23.0), ("40 minutes ago | Wire", 40 / 60), ("1 day ago | X", 24.0),
                                         ("3 days ago | X", 72.0), ("The Journal", None), ("", None), (None, None)])
def test_the_age_of_a_headline_is_read_from_the_engines_own_line(line, hours):
    assert N.age_hours(line) == hours


def test_search_keeps_one_row_a_headline_with_the_publisher_line_and_drops_other_companies(home):
    asked = []

    def get(url):
        asked.append(url)
        return {"results": [
            {"url": "https://a.example/1", "title": "Alpha Corp wins a contract", "content": "x", "metadata": "2 hours ago | Daily Wire", "engine": "bing news"},
            {"url": "https://b.example/2", "title": "ALPHA CORP wins a contract!", "content": "x", "metadata": "3 hours ago | Other"},
            {"url": "https://c.example/3", "title": "Beta Inc opens a plant", "content": "nothing on the company", "metadata": "1 hour ago | Wire"},
            {"url": "https://marketbeat.com/x", "title": "Alpha Corp rating", "content": "", "metadata": "1 hour ago | MB"}]}
    rows = N.search_news("Alpha Corp", "AAA", DAY, get_json=get, sleep=lambda s: None)
    assert len(asked) == len(N.M.NEWS_QUERIES) and len(rows) == 1
    assert rows[0]["source"] == "2 hours ago | Daily Wire" and rows[0]["age_hours"] == 2.0 and len(rows[0]["found_by"]) == len(N.M.NEWS_QUERIES)

    def down(url):
        raise OSError("refused")
    with pytest.raises(RuntimeError):
        N.search_news("Alpha Corp", "AAA", DAY, get_json=down, sleep=lambda s: None)


def test_a_stock_day_no_reader_took_for_days_is_no_longer_checked(home):
    gathered(home, day="2026-11-20")
    assert N.check(now=NOW, reader="cloud", cloud=never)["checked"] == 0


def test_the_gather_stops_when_the_first_searches_all_fail(home, monkeypatch):
    monkeypatch.setattr(N, "reports", lambda: {f"T{i:02d}": report(f"T{i:02d}") for i in range(40)})
    calls = []

    def down(company, ticker, day):
        calls.append(ticker)
        raise RuntimeError("every news query failed")
    out = N.gather(search=down, now=NOW, sleep=never)
    assert len(calls) == N.DOWN_AFTER and len(out["errors"]) == 40 and out["gathered"] == 0


def test_the_reader_is_told_the_industry_and_a_later_day_is_told_the_earlier_days_warning(home):
    gathered(home, day="2026-11-24", rows=ROWS[:1])
    gathered(home, rows=ROWS[1:])
    seen = []

    def ollama(model, text, label):
        seen.append(text)
        return json.dumps({"events": [event(items=["N1"])]}) if label.endswith("2026-11-24") else '{"events": []}'
    assert N.check(now=NOW, reader="ollama:m", ollama=ollama)["warnings"] == 1
    assert "COMPANY AAA: Alpha Corp (Steel, Basic Materials)." in seen[0] and "Today is 2026-11-24" in seen[0]
    assert "W1: (2026-11-24) Alpha Corp loses its largest customer to a rival | The largest customer will not renew." in seen[1]
    assert "WARNINGS ALREADY RAISED ON THIS COMPANY:\n(none)" in seen[0]


def test_a_company_with_no_industry_on_file_is_named_alone():
    assert N.company_line("ZZZ", "Zed Inc", {}) == "Zed Inc" and N.company_line("ZZZ", None, {}) == "ZZZ"


def test_the_backup_copies_the_record_and_nothing_else(home):
    warn(home, "AAA", "w1")
    (home / "state.json").write_text("{}", encoding="utf-8")
    (home / "usage.jsonl").write_text("{}", encoding="utf-8")
    assert N.backup(dest=home / "state_repo" / "news_watch") == ["warnings.jsonl", "state.json"]
    assert sorted(p.name for p in (home / "state_repo" / "news_watch").iterdir()) == ["state.json", "warnings.jsonl"]


# ------------------------------------------------------------ the re-read with press reports
def test_the_evidence_of_a_re_read_is_the_lead_report_of_each_warning_serious_first(home):
    warn(home, "AAA", "note", day="2026-11-24", serious=False)
    warn(home, "AAA", "s1", day="2026-11-23")
    warn(home, "AAA", "old", day="2026-11-01")
    warn(home, "BBB", "other")
    rows_log = N.warnings_log()
    for w in rows_log:
        w["url"] = "https://news.example/" + w["id"]
    N._write(home / "raw" / "AAA" / "2026-11-24.json", {"rows": [{"url": "https://news.example/note", "snippet": "The snippet the check read."}]})

    def fetch(url, title):
        if url.endswith("s1"):
            return "  The whole article under the headline s1. " + "x" * 9000
        raise OSError("blocked")
    rows, ids = N.evidence_rows("AAA", "2026-11-25T21:00:00Z", fetch=fetch, log_rows=rows_log)
    assert ids == ["s1", "note"]
    assert rows[0]["text_from"] == "article" and len(rows[0]["text"]) == N.EVIDENCE_CHARS and rows[0]["date"] == "2026-11-23"
    assert rows[0]["text"].startswith("headline s1.\n\nThe whole article")
    assert rows[1]["text"] == "headline note. The snippet the check read." and rows[1]["text_from"] == "headline_and_snippet"
    assert rows[1]["publisher"] == "news.example" and all(N.hashlib.sha256(r["text"].encode("utf-8")).hexdigest() == r["text_sha256"] for r in rows)


def test_the_valuation_is_given_the_reading_without_its_news_cited_claims():
    an = {"status": "ok", "tasks": {"material_events": {"claims": [{"claim": "from a filing", "fact_ids": ["P1"]},
                                                                  {"claim": "from the press", "fact_ids": ["N1"]},
                                                                  {"claim": "both", "fact_ids": ["F2", "N3"]}]},
                                    "risks": {"claims": [{"claim": "no ids"}]}, "thesis_change": None}}
    out = N.without_news_claims(an)
    assert [c["claim"] for c in out["tasks"]["material_events"]["claims"]] == ["from a filing"]
    assert out["tasks"]["risks"]["claims"] == [{"claim": "no ids"}] and len(an["tasks"]["material_events"]["claims"]) == 3
    assert N.without_news_claims(None) == {}


def test_a_shell_page_or_another_page_is_not_the_article():
    headline = "Alpha Corp loses its largest customer to a rival"
    assert not N.is_article("MSN", headline) and not N.is_article(None, headline)
    assert not N.is_article("Cookie settings and navigation. " * 60, headline)
    assert N.is_article("Alpha Corp said its largest customer left for a rival. " + "More of the report. " * 40, headline)


# ------------------------------------------------------------ held names (PLAN_held_names_monitor_2026-11-27)
def holding(monkeypatch, *tickers):
    monkeypatch.setattr(N, "held", lambda reps=None: set(tickers))


def test_held_is_the_watched_stocks_the_published_overlay_rates_buy(home, monkeypatch):
    monkeypatch.setattr(N, "held", REAL_HELD)
    monkeypatch.setattr(N.G, "OVERLAY", home / "overlay.json")
    reps = {t: report(t) for t in ("AAA", "BBB", "CCC")}
    assert N.held(reps) == set()                                                           # no overlay file: nothing is held
    N._write(home / "overlay.json", {"tickers": {"AAA": {"verdict": "BUY", "analysis": "complete"}, "BBB": {"verdict": "WATCH", "analysis": "complete"},
                                                 "CCC": {"verdict": "BUY", "analysis": "not run"}, "ZZZ": {"verdict": "BUY", "analysis": "complete"}}})
    assert N.held(reps) == {"AAA"}                                                         # not WATCH, not a stock never analysed, not an unwatched stock


def test_a_held_stock_whose_warning_is_worse_or_unclear_is_queued_first_inside_the_same_cap(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB", "CCC", "DDD", "EEE"])
    holding(monkeypatch, "BBB", "CCC", "DDD")
    for t, wid, d in (("AAA", "a1", "worse"), ("BBB", "b1", "worse"), ("CCC", "c1", "better"), ("DDD", "d1", "unclear"), ("EEE", "e1", "worse")):
        warn(home, t, wid, direction=d)
    queued, told = [], []

    def enqueue(w, hit):
        queued.append(w["ticker"])
        return True
    out = N.act(now=NOW, notify=lambda text: told.append(text) or True, enqueue=enqueue, filed=lambda t, since, now: HIT if t == "AAA" else None)
    # held and not better first (BBB worse, DDD unclear), then the others as before: the one that has filed, then worst first
    assert queued == ["BBB", "DDD", "AAA"] and out["over_cap"] == ["EEE", "CCC"] and len(queued) == N.REREADS_A_DAY_LEAN
    lines = told[0].splitlines()                              # the alert names held stocks only, worst first, and their re-reads
    assert lines[0] == f"⚠ News watch {DAY}: serious warning on 3 held stocks" and out["told"] == 3
    assert [ln.split(" (")[0] for ln in lines[1:4]] == ["HELD BBB", "HELD DDD", "HELD CCC"] and lines[4:] == ["Re-read queued: BBB, DDD"]


def test_with_no_held_stock_the_order_and_the_message_are_as_before(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB"])
    warn(home, "AAA", "a1", direction="unclear")
    warn(home, "BBB", "b1")
    told = []
    out = N.act(now=NOW, notify=lambda text: told.append(text) or True, enqueue=lambda w, hit: True, filed=lambda t, since, now: None)
    assert out["queued"] == ["BBB", "AAA"] and told == []


def code_warn(home, ticker, kind, key, serious, direction):
    w = N.code_warning(ticker, DAY, kind, key, serious, direction, "why " + key, "headline " + key, report(ticker), None)
    with (home / "warnings.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(w) + "\n")
    return w


def test_a_held_stocks_price_move_is_told_once_and_queues_no_re_read(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB"])
    holding(monkeypatch, "AAA")
    code_warn(home, "AAA", "price_move", "2026-11-24", False, "worse")
    code_warn(home, "BBB", "price_move", "2026-11-24", False, "worse")           # no longer held: not told
    told = []
    out = N.act(now=NOW, notify=lambda text: told.append(text) or True, enqueue=never, filed=never)
    assert out == {"told": 0, "queued": [], "over_cap": []} and told == []          # counted in the daily status, not sent at once
    assert N.act(now=NOW, notify=never, enqueue=never, filed=never)["told"] == 0
    news, review = N.for_site(report(), N.warnings_log(), now=NOW)
    assert [w["serious"] for w in news] == [False] and review is None                # shown on the stock's page, the stock is not under review


def test_critical_filings_are_the_8_ks_with_a_critical_item_since_the_report(home):
    keys = ("accessionNumber", "form", "filingDate", "acceptanceDateTime", "reportDate", "items", "primaryDocument")
    rows = [("A-6", "10-Q", "2026-11-21", "2026-11-21T14:00:00.000Z", "", "", "d.htm"),
            ("A-5", "8-K/A", "2026-11-20", "2026-11-20T14:00:00.000Z", "", "1.03", "d.htm"),
            ("A-4", "8-K", "2026-11-18", "2026-11-18T14:00:00.000Z", "", "4.02,2.06,9.01", "d.htm"),
            ("A-3", "8-K", "2026-11-17", "2026-11-17T14:00:00.000Z", "", "2.02,9.01", "d.htm"),
            ("A-2", "8-K", "2026-11-16", "2026-11-16T14:00:00.000Z", "", "", "d.htm"),
            ("A-1", "8-K", "2026-11-01", "2026-11-01T14:00:00.000Z", "", "3.01", "d.htm")]
    subs = json.dumps({"filings": {"recent": {k: [r[i] for r in rows] for i, k in enumerate(keys)}}}).encode()
    since = datetime(2026, 11, 10, tzinfo=timezone.utc)
    got = N.critical_filings("AAA", since, NOW, get=lambda url: subs, ciks={"AAA": "0000000001"})
    assert got == [("A-4", "8-K", ["2.06", "4.02"], "0000000001"), ("A-5", "8-K/A", ["1.03"], "0000000001")]      # oldest first; earnings, no item, before the report: none
    assert N.critical_filings("AAA", datetime(2026, 11, 24, tzinfo=timezone.utc), NOW, get=lambda url: subs, ciks={"AAA": "0000000001"}) == []
    with pytest.raises(ValueError):
        N.critical_filings("AAA", since, NOW, get=lambda url: subs, ciks={})
    assert set(N.CRITICAL_ITEMS) == set(N.M.P0_ITEMS)


def closes(last, n=70):
    from datetime import date, timedelta
    d0 = date(2026, 8, 1)
    pts = [{"date": (d0 + timedelta(days=k)).isoformat(), "close": 100.0 + (0.5 if k % 2 else -0.5)} for k in range(n)]
    pts.append({"date": (d0 + timedelta(days=n)).isoformat(), "close": last})
    return pts


def test_held_signals_raise_a_serious_warning_for_a_critical_filing_and_a_plain_one_for_a_price_move(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB"])
    holding(monkeypatch, "AAA")
    asked = []

    def filings(t, since, now):
        asked.append(t)
        return [("A-4", "8-K", ["2.06", "4.02"], "0000000001")]

    def prices(t, now):
        c = closes(75.0)
        return {"closes": c, "expected_session": c[-1]["date"]}
    out = N.held_signals(now=NOW, filings=filings, prices=prices)
    assert asked == ["AAA"] and out == {"held": 1, "filing_events": ["AAA"], "price_moves": ["AAA"], "price_falls": [], "errors": []}       # the stock not held is not looked at
    f, m = N.warnings_log()
    assert (f["kind"], f["serious"], f["direction"], f["reader"], f["held"], f["quote"], f["touches"]) == ("filing_event", True, "unclear", "code", True, None, [])
    assert "item 2.06, a material impairment; item 4.02, earlier financial statements are not to be relied on" in f["why"] and "CIK=0000000001" in f["url"]
    assert (m["kind"], m["serious"], m["direction"], m["url"]) == ("price_move", False, "worse", None) and "-25% over 5 sessions" in m["why"]
    assert N.held_signals(now=NOW, filings=filings, prices=prices)["filing_events"] == [] and len(N.warnings_log()) == 2      # nothing is raised twice
    # the serious one is told and queued as any serious warning; the re-read's press reports do not take a code warning
    queued = []
    N.act(now=NOW, notify=lambda text: True, enqueue=lambda w, hit: queued.append((w["ticker"], w["kind"])) or True, filed=lambda t, since, now: HIT)
    assert queued == [("AAA", "filing_event")]
    assert N.evidence_rows("AAA", "2026-11-25T21:00:00Z", fetch=never, log_rows=N.warnings_log()) == ([], [])


def test_a_quiet_price_a_lagging_quote_and_an_unreadable_source_raise_nothing(home, monkeypatch):
    holding(monkeypatch, "AAA")
    none = lambda t, since, now: []                                                  # noqa: E731
    quiet = closes(100.5)
    assert N.held_signals(now=NOW, filings=none, prices=lambda t, now: {"closes": quiet, "expected_session": quiet[-1]["date"]})["price_moves"] == []
    lag = closes(75.0)
    assert N.held_signals(now=NOW, filings=none, prices=lambda t, now: {"closes": lag, "expected_session": "2026-12-31"})["price_moves"] == []

    def broken(*a):
        raise OSError("unreachable")
    out = N.held_signals(now=NOW, filings=broken, prices=broken)
    assert out["errors"] == ["SPY", "AAA", "AAA"] and N.warnings_log() == []


def test_a_readers_warning_says_whether_the_stock_was_held_and_the_record_keeps_it(home, monkeypatch):
    gathered(home)
    holding(monkeypatch, "AAA")
    N.check(now=NOW, reader="ollama:m", ollama=lambda m, text, label: json.dumps({"events": [event()]}))
    w = N.warnings_log()[0]
    assert w["held"] is True
    days = ["2026-11-24", "2026-11-25", "2026-11-26"]
    row = N.track(now=NOW, prices=lambda t, now: {"closes": [{"date": d, "close": 10.0 + k} for k, d in enumerate(days)]})[w["id"]]
    assert row["held"] is True and row["kind"] == "news"


def test_the_checks_token_count_takes_a_row_that_carries_only_its_parts(home):
    gathered(home)

    def reader(m, text, label):
        with N.USAGE.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": "9999-01-01T00:00:00Z", "reader": "sonnet", "input_tokens": 100, "output_tokens": 20, "thinking_tokens": 5}) + "\n")
            f.write(json.dumps({"at": "9999-01-01T00:00:00Z", "reader": "gemini", "total_tokens": 1000, "input_tokens": 900}) + "\n")
        return json.dumps({"events": []})
    out = N.check(now=NOW, reader="ollama:m", ollama=reader)
    assert (out["calls"], out["tokens"]) == (2, 1125)


def test_one_move_is_told_once_and_a_later_move_again(home, monkeypatch):
    from datetime import timedelta
    holding(monkeypatch, "AAA")
    none = lambda t, since, now: []                                                  # noqa: E731

    def prices(last):
        c = closes(75.0)
        c[-1]["date"] = last
        return lambda t, now: {"closes": c, "expected_session": last}
    assert N.held_signals(now=NOW, filings=none, prices=prices("2026-11-25"))["price_moves"] == ["AAA"]
    assert N.held_signals(now=NOW + timedelta(days=1), filings=none, prices=prices("2026-11-26"))["price_moves"] == []      # the same move, the next session
    assert N.held_signals(now=NOW + timedelta(days=6), filings=none, prices=prices("2026-12-01"))["price_moves"] == []
    assert N.held_signals(now=NOW + timedelta(days=7), filings=none, prices=prices("2026-12-02"))["price_moves"] == ["AAA"]


def test_the_cap_is_ten_while_the_reader_for_news_has_room_and_three_when_it_has_not(home, monkeypatch):
    assert (N.REREADS_A_DAY, N.REREADS_A_DAY_LEAN) == (10, 3)
    assert REAL_CAP(lambda: True) == 10 and REAL_CAP(lambda: False) == 3
    names = [f"S{k:02d}" for k in range(12)]
    acting(home, monkeypatch, names)
    for t in names:
        warn(home, t, t.lower())
    told = []
    out = N.act(now=NOW, notify=lambda text: told.append(text) or True, enqueue=lambda w, hit: True, filed=lambda t, since, now: None, cap=10)
    assert out["queued"] == names[:10] and out["over_cap"] == names[10:] and told == []
    later = datetime(2026, 11, 26, 21, 0, tzinfo=timezone.utc)
    assert N.act(now=later, notify=never, enqueue=lambda w, hit: True, filed=lambda t, since, now: None)["queued"] == names[10:]      # the fixture's cap of 3 covers the two left


def series(*pts):
    return [{"date": d, "close": c} for d, c in pts]


def test_the_fall_since_the_last_read_is_measured_against_the_market_from_the_close_of_the_read_day():
    stock = series(("2026-11-06", 50.0), ("2026-11-09", 40.0), ("2026-11-10", 30.0), ("2026-11-24", 21.0))
    market = series(("2026-11-06", 100.0), ("2026-11-09", 100.0), ("2026-11-10", 100.0), ("2026-11-24", 70.0))
    rel, own = N.fall_since_read(stock, market, "2026-11-10")
    assert round(own, 6) == -0.3 and round(rel, 6) == 0.0                     # the market fell as much: no fall against it
    rel, own = N.fall_since_read(stock, market, "2026-11-08")                  # read on a weekend: the Friday close is the reference
    assert round(own, 6) == -0.58 and round(rel, 6) == -0.4
    assert N.fall_since_read(stock, market, "2026-11-01") is None              # no close on or before the read day
    assert N.fall_since_read(stock, market[:-1], "2026-11-10") is None         # the market has no close on the stock's newest date
    assert N.fall_since_read(series(("2026-11-06", 0.0), ("2026-11-24", 1.0)), market, "2026-11-06") is None   # 0.0 is a close, not a base


def test_a_held_stocks_fall_against_the_market_since_its_last_read_is_serious_once_a_report_and_queues_a_re_read(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB"])
    holding(monkeypatch, "AAA", "BBB")
    none = lambda t, since, now: []                                                  # noqa: E731
    flat = [("2026-11-%02d" % d, 100.0) for d in range(3, 26)]
    paths = {"SPY": flat, "AAA": flat[:-1] + [("2026-11-25", 79.0)], "BBB": flat[:-1] + [("2026-11-25", 81.0)]}

    def prices(t, now):
        return {"closes": series(*paths[t]), "expected_session": "2026-11-25"}
    out = N.held_signals(now=NOW, filings=none, prices=prices)
    assert out["price_falls"] == ["AAA"] and out["errors"] == []                     # 21% down; 19% is not 20%
    w = [x for x in N.warnings_log() if x["kind"] == "price_fall"]
    assert len(w) == 1 and (w[0]["ticker"], w[0]["serious"], w[0]["direction"], w[0]["reader"]) == ("AAA", True, "worse", "code")
    assert "fell 21% against SPY (-21% on its own) from the close of the day the stock was last read (2026-11-10)" in w[0]["why"]
    assert N.held_signals(now=NOW, filings=none, prices=prices)["price_falls"] == []    # one a report
    queued = []
    N.act(now=NOW, notify=lambda text: True, enqueue=lambda w, hit: queued.append((w["ticker"], w["kind"])) or True, filed=lambda t, since, now: None)
    assert queued == [("AAA", "price_fall")]
    assert N.evidence_rows("AAA", "2026-11-25T21:00:00Z", fetch=never, log_rows=N.warnings_log()) == ([], [])   # no press report to hand on
    # the re-read makes a new report: the reference is that day's close, and only a further fall raises another
    monkeypatch.setattr(N, "reports", lambda: {"AAA": report("AAA", date="2026-11-25T22:00:00Z"), "BBB": report("BBB")})
    assert N.held_signals(now=NOW, filings=none, prices=prices)["price_falls"] == []


def test_the_market_price_unread_checks_no_fall_and_says_so(home, monkeypatch):
    holding(monkeypatch, "AAA")
    none = lambda t, since, now: []                                                  # noqa: E731

    def prices(t, now):
        if t == "SPY":
            raise OSError("unreachable")
        return {"closes": series(("2026-11-09", 100.0), ("2026-11-25", 50.0)), "expected_session": "2026-11-25"}
    out = N.held_signals(now=NOW, filings=none, prices=prices)
    assert out["errors"] == ["SPY"] and out["price_falls"] == []
    assert "SPY prices not read, no fall checked" in N.LOG.read_text(encoding="utf-8")


# ------------------------------------------------------------ the serious grade (news_check.v2, operator 2026-12-06)
def standing(verdict="WATCH", alpha=2.0, ke=0.08, seeds=(10.0, 10.0), price=10.0, reason=None):
    return {"verdict": verdict, "alpha_pts": alpha, "ke": ke, "value_base": 10.0, "value_per_filed_share": {"base": 10.0},
            "seed_base": {"1000": seeds[0], "3000": seeds[1]}, "price_at_publish": price, "market_cap_at_publish": 2.5e9,
            "equity_value": 3.0e9, "verdict_reason": reason}


def test_verdict_moves_is_the_value_change_that_crosses_each_boundary():
    s = standing("WATCH", alpha=2.0, seeds=(10.0, 10.0), price=10.0)
    m = N.verdict_moves(s)
    run = N.G.alpha_pts(10.0, 10.0, 0.08)                               # a run valued at the price: about -0 points
    assert m["up"] == pytest.approx(((1.08 + 0.04) / (1.08 + min(2.0, run) / 100)) ** 3 - 1)     # the lower run binds for BUY
    assert m["down"] == pytest.approx((1.08 / 1.10) ** 3 - 1)
    for v in (m["up"], m["down"]):                                       # scaling the value by it lands on the boundary
        assert ((1 + v) ** (1 / 3) * (1.08 + (min(2.0, run) if v > 0 else 2.0) / 100) - 1.08) * 100 == pytest.approx(4.0 if v > 0 else 0.0)
    assert N.verdict_moves(standing("AVOID", alpha=-5.0))["down"] is None and N.verdict_moves(standing("BUY", alpha=9.0))["up"] is None
    assert N.verdict_moves(standing("NO_CALL")) is None and N.verdict_moves(None) is None


def test_grade_is_serious_only_when_the_effect_reaches_a_verdict_change():
    buy = standing("BUY", alpha=9.0, seeds=(13.0, 13.0))
    down = N.verdict_moves(buy)["down"]
    assert N.grade({"value_effect": 40, "direction": "better"}, buy)[0] is False          # a BUY has no verdict above
    assert N.grade({"value_effect": round(down * 100) - 1, "direction": "worse"}, buy)[0] is True
    assert N.grade({"value_effect": round(down * 100) + 2, "direction": "worse"}, buy)[0] is False
    assert N.grade({"value_effect": -40, "direction": "unclear"}, buy)[0] is True          # unclear: both sides are tried
    near = standing("WATCH", alpha=3.9, seeds=(10.5, 10.5), price=9.0)
    assert 0 < N.verdict_moves(near)["up"] < N.RUN_SPREAD
    assert N.grade({"value_effect": 3, "direction": "better"}, near)[0] is False            # under the re-read's own spread
    assert "spread" in N.grade({"value_effect": 3, "direction": "better"}, near)[1]
    assert N.grade({"value_effect": None, "direction": "worse"}, buy) == (True, "the reader gave no value effect")
    assert N.grade({"value_effect": 0.0, "direction": "worse"}, buy)[0] is False            # 0.0 is a value, not an absence


def test_a_stock_with_no_verdict_is_serious_only_when_the_event_bears_on_the_reason():
    nc = standing("NO_CALL", reason="an offer to acquire the company is announced and pending")
    assert N.grade({"value_effect": 50, "direction": "better", "bears_on_no_verdict": False}, nc)[0] is False
    assert N.grade({"value_effect": 0, "direction": "unclear", "bears_on_no_verdict": True}, nc)[0] is True
    assert N.grade({"value_effect": 6, "direction": "worse"}, None)[0] is True             # no published row: the spread alone


def test_the_reader_is_told_the_size_and_a_no_verdict_reason_but_not_the_verdict():
    text = N.block("AAA", "Alpha Corp", report(), DAY, ROWS, [], standing("NO_CALL", reason="diluted share count not filed"))
    assert "SIZE: market value about $2.50 bn; the analysis values the equity at about $3.00 bn." in text
    assert "NO VERDICT ON THIS STOCK BECAUSE: diluted share count not filed." in text
    text = N.block("AAA", "Alpha Corp", report(), DAY, ROWS, [], standing("BUY", alpha=9.0))
    assert "BUY" not in text and "alpha" not in text and "NO VERDICT" not in text
    assert "SIZE:" not in N.block("AAA", "Alpha Corp", report(), DAY, ROWS, [])


def test_value_effect_is_read_as_a_number_or_none():
    assert [N._effect(x) for x in (-6, "-6%", " 12.5 ", 0, "n/a", None, True, float("nan"))] == [-6.0, -6.0, 12.5, 0.0, None, None, None, None]


def test_check_grades_each_warning_against_the_published_standing(home, monkeypatch):
    monkeypatch.setattr(N.G, "OVERLAY", home / "overlay.json")
    N._write(home / "overlay.json", {"tickers": {"AAA": standing("BUY", alpha=9.0, seeds=(13.0, 13.0))}})
    gathered(home)
    small = event(value_effect=-4, effect_basis="a small customer")
    big = event(items=["N3"], quote_item="N3", quote=ROWS[2]["title"][:40], value_effect=-60, effect_basis="half the revenue")
    out = N.check(now=NOW, reader="ollama:m", ollama=lambda m, text, label: json.dumps({"events": [small, big]}))
    ws = N.warnings_log()
    assert out["serious"] == 1 and [w["serious"] for w in ws] == [False, True]
    assert ws[1]["value_effect"] == -60 and ws[1]["verdict_at_check"] == "BUY" and ws[1]["check_version"] == N.CHECK_VERSION
    assert "could move the verdict BUY down" in ws[1]["serious_why"] and "spread" in ws[0]["serious_why"]


# ------------------------------------------------------------ repeats of one event (2026-12-06)
def test_repeat_of_names_the_earlier_warning_by_its_id_and_a_bad_id_is_noted_not_failed():
    prior = [{"id": "aaa111", "day": "2026-11-20"}, {"id": "bbb222", "day": "2026-11-22"}]
    e = N.checked_event(event(repeat_of="W2"), ROWS, POINT_IDS, prior)
    assert e["ok"] and e["repeat_of"] == "bbb222" and e["notes"] == []
    e = N.checked_event(event(repeat_of="W9"), ROWS, POINT_IDS, prior)
    assert e["ok"] and e["repeat_of"] is None and e["notes"] == ["repeat_of_unknown: W9"]
    assert N.checked_event(event(repeat_of=None), ROWS, POINT_IDS, prior)["repeat_of"] is None


def test_a_batch_reply_frees_repeat_of_of_its_ticker():
    ev = {"items": ["AAA.N1"], "touches": ["AAA.R1"], "quote_item": "AAA.N1", "repeat_of": "AAA.W1"}
    assert N.split_batch([ev], ["AAA", "BBB"])["AAA"][0]["repeat_of"] == "W1"
    assert N.split_batch([{**ev, "repeat_of": "BBB.W1"}], ["AAA", "BBB"])["_mixed"]           # a warning of another stock


def test_the_reader_is_told_every_warning_since_the_report_when_that_is_older_than_the_window():
    rows = [{"ticker": "AAA", "day": d, "id": d} for d in ("2026-11-01", "2026-11-12", "2026-11-20", "2026-11-24")] + [{"ticker": "BBB", "day": "2026-11-20", "id": "x"}]
    old = report(date="2026-11-10T00:00:00Z")
    assert [w["id"] for w in N.told_before(rows, "AAA", old, DAY, "2026-11-15")] == ["2026-11-12", "2026-11-20", "2026-11-24"]
    new = report(date="2026-11-22T00:00:00Z")
    assert [w["id"] for w in N.told_before(rows, "AAA", new, DAY, "2026-11-15")] == ["2026-11-20", "2026-11-24"]
    text = N.block("AAA", "Alpha Corp", old, DAY, ROWS, [{"day": "2026-11-20", "headline": "Alpha signs a deal", "why": "A deal."}], prefix="AAA.")
    assert "WARNINGS ALREADY RAISED ON THIS COMPANY:\nAAA.W1: (2026-11-20) Alpha signs a deal | A deal." in text


def test_an_offer_for_the_whole_company_is_serious_for_a_stock_with_a_verdict_whatever_its_size():
    buy = standing("BUY", alpha=9.0, seeds=(13.0, 13.0))
    s, why = N.grade({"value_effect": 3, "direction": "better", "offer_for_company": "announced"}, buy)
    assert s is True and "offer for the whole company" in why
    assert N.grade({"value_effect": 3, "direction": "better", "offer_for_company": None}, buy)[0] is False
    nc = standing("NO_CALL", reason="an offer to acquire the company is announced and pending")
    assert N.grade({"value_effect": 0, "direction": "unclear", "offer_for_company": "announced", "bears_on_no_verdict": False}, nc)[0] is False
    assert N.checked_event(event(offer_for_company="maybe"), ROWS, POINT_IDS)["offer_for_company"] is None
    assert N.checked_event(event(offer_for_company="ended"), ROWS, POINT_IDS)["offer_for_company"] == "ended"


def test_a_warning_graded_before_check_v2_is_shown_but_queues_nothing_and_marks_no_review(home, monkeypatch):
    acting(home, monkeypatch, ["AAA", "BBB"])
    holding(monkeypatch, "AAA")
    warn(home, "AAA", "a1", version=None)                     # the reader called it serious itself (v1)
    warn(home, "BBB", "b1")                                   # graded by code (v2 or later)
    told = []
    out = N.act(now=NOW, notify=lambda text: told.append(text) or True, enqueue=lambda w, hit: True, filed=lambda t, since, now: None)
    assert out["queued"] == ["BBB"] and told == []
    news, review = N.for_site(report("AAA"), N.warnings_log(), now=NOW)
    assert [w["serious"] for w in news] == [False] and review is None
    assert N.graded_serious(N.code_warning("AAA", DAY, "price_fall", "k", True, "worse", "w", "h", report("AAA"), None))
