"""The daily Telegram status: which jobs are problems, the news, the re-reads, the quota, the AI book's table, one report a session. No
scheduler, network or Telegram here."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily_report as R  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 28, 14, 0, tzinfo=KST)          # a Saturday here: the day after a US Friday


def task(name, state="Ready", result=0, last="2026-11-28T06:00:01", nxt="2026-11-29T06:00:00"):
    return {"name": name, "state": state, "result": result, "last": last, "next": nxt}


def logs(tmp_path, news=("2026-11-28T07:12:00 gather 2026-11-27: 2 stocks", "2026-11-28T07:32:52 act: 1 stocks"), worker="2026-11-28T13:49:00 [gemini] nothing to analyse"):
    n, w = tmp_path / "news.log", tmp_path / "worker.log"
    n.write_text("\n".join(news) + "\n", encoding="utf-8")
    w.write_text(worker + "\n", encoding="utf-8")
    return {"news_log": n, "worker_log": w}


def nav(date, value, **benches):
    return {"date": date, "nav": value, "benches": benches}


def ledgers(book, written="2026-11-28T03:49:00Z"):
    return {"last_updated": written, "ledgers": {R.BOOK: book}}


BOOK = {"nav_series": [nav("2026-11-26", 100.0, SPY=100.0, AGG=50.0, QQQ=200.0, IWM=10.0, DRAM=5.0, SOXL=20.0),
                       nav("2026-11-27", 101.0, SPY=110.0, AGG=50.0, QQQ=198.0, IWM=10.0, DRAM=5.5, SOXL=22.0)],
        "state": {"cash": 1.01, "holdings": {f"S{k}": {"entry_price": 10.0} for k in range(6)}},
        "last_marks": {f"S{k}": 10.0 + k for k in range(6)},
        "trades": [{"date": "2026-11-26", "side": "buy", "ticker": "OLD"}, {"date": "2026-11-27", "side": "buy", "ticker": "S5"},
                   {"date": "2026-11-27", "side": "buy", "ticker": "S4"}, {"date": "2026-11-27", "side": "sell", "ticker": "OLD"}]}


def test_a_failed_last_run_and_an_overdue_start_are_problems_and_a_running_task_is_not():
    tasks = [task("RS2-A"), task("RS2-B", result=2), task("RS2-C", nxt="2026-11-28T13:00:00"), task("RS2-D", nxt="2026-11-28T13:50:00"),
             task("RS2-E", state="Running", result=2147946720, nxt="2026-11-28T12:00:00"), task("RS2-F", result=267011, last=None, nxt=None)]
    assert R.task_problems(tasks, NOW) == ["RS2-B: last run (2026-11-28T06:00:01) ended with error code 2", "RS2-C: did not start at 2026-11-28T13:00:00"]


def test_all_ran_is_said_only_when_the_tasks_and_the_three_results_are_in_order(tmp_path):
    parts, session = R.compose(NOW, [task("RS2-A"), task("MRI-B")], ledgers(BOOK), **logs(tmp_path))
    assert parts[:2] == ["\U0001F4CA Daily status · Sat 11-28 14:00", "✅ Systems: all 2 jobs ran · news, site worker and close run checked"]
    assert session == "2026-11-27"


def test_a_job_that_ended_well_and_did_nothing_is_a_problem(tmp_path):
    quiet = logs(tmp_path, news=("2026-11-27T07:12:00 gather 2026-11-26: 2 stocks", "2026-11-28T07:12:00 gather 2026-11-27: 2 stocks"),
                 worker="2026-11-28T12:30:00 [gemini] nothing to analyse")
    parts, _ = R.compose(NOW, [task("RS2-A")], ledgers(BOOK, written="2026-11-27T16:24:35Z"), **quiet)
    assert parts[1:5] == ["⚠️ Systems: 3 problems", "   • news watch: today's log has no gather and act lines",
                          "   • site worker: no log line in the last hour",
                          "   • site: the paper ledgers were not written after today's close run (last 2026-11-27T16:24:35Z)"]


def test_the_site_run_is_not_asked_for_on_a_day_after_no_us_session_and_unreadable_sources_are_said(tmp_path):
    sunday = datetime(2026, 11, 29, 14, 0, tzinfo=KST)
    ok = logs(tmp_path, news=("2026-11-29T07:12:00 gather 2026-11-28: 2 stocks", "2026-11-29T07:32:52 act: 0 stocks"), worker="2026-11-29T13:49:00 [gemini] x")
    assert "all 1 jobs ran" in R.compose(sunday, [task("RS2-A", nxt="2026-11-30T06:00:00")], ledgers(BOOK, written="2026-11-28T03:49:00Z"), **ok)[0][1]
    parts, session = R.compose(sunday, None, None, **ok)
    assert "   • the Windows scheduler could not be read" in parts and "   • site: the paper ledgers could not be read" in parts and session is None


def test_the_book_is_a_table_of_day_and_since_start_beside_the_six_lines_and_names_the_trades_of_the_session():
    out, session = R.book_lines(BOOK)
    assert session == "2026-11-27" and out[0] == "\U0001F4BC AI book · session 11-27 (day 2)"
    assert isinstance(out[1], R.Pre) and out[1].splitlines() == [
        "             Day  Since 11-26", "AI book   +1.00%       +1.00%", "60/40     +6.00%       +6.00%", "QQQ       -1.00%       -1.00%",
        "SPY      +10.00%      +10.00%", "IWM       +0.00%       +0.00%", "DRAM     +10.00%      +10.00%", "SOXL     +10.00%      +10.00%"]
    assert out[2:] == ["6 stocks · cash 1.0%", "\U0001F7E2 Bought: S4, S5", "\U0001F534 Sold: OLD",
                       "▲ Best: S5 +50.0% · S4 +40.0% · S3 +30.0%", "▼ Worst: S0 +0.0% · S1 +10.0% · S2 +20.0%"]


def test_a_first_day_has_no_day_change_and_a_missing_line_reads_n_a_and_zero_is_a_value():
    one = dict(BOOK, nav_series=[nav("2026-11-27", 100.0, SPY=110.0, QQQ=198.0)], state={"cash": 0.0, "holdings": {}})
    out, _ = R.book_lines(one)
    rows = out[1].splitlines()
    assert rows[1] == "AI book      n/a       +0.00%" and out[2] == "0 stocks · cash 0.0%"
    assert rows[2] == "60/40        n/a          n/a" and rows[4] == "SPY          n/a       +0.00%" and rows[7] == "SOXL         n/a          n/a"


def test_many_names_are_cut_with_a_count_and_a_session_is_reported_once_and_an_empty_book_says_so():
    many = dict(BOOK, trades=[{"date": "2026-11-27", "side": "buy", "ticker": f"T{k:02d}"} for k in range(45)])
    line = R.book_lines(many)[0][3]
    assert line.startswith("\U0001F7E2 Bought: T00, T01") and line.endswith("T39 and 5 more")
    assert R.book_lines(BOOK, last_reported="2026-11-27") == (["\U0001F4BC AI book: no new session since 11-27 · value 101.00 (+1.00% since 11-26)"],
                                                              "2026-11-27")
    assert R.book_lines({"nav_series": [], "state": {"cash": 100.0, "holdings": {}}})[1] is None
    assert R.book_lines(None)[1] is None


def test_sixty_forty_is_set_back_every_close_and_skips_a_day_missing_a_close():
    rows = [nav("d1", 1, SPY=100.0, AGG=100.0), nav("d2", 1, SPY=110.0), nav("d3", 1, SPY=121.0, AGG=110.0)]
    assert R.sixty_forty(rows) == {"d1": 100.0, "d3": 100.0 * (1 + 0.6 * 0.21 + 0.4 * 0.10)}


def warning(t, at, serious=True, direction="worse", kind="news", version="news_check.v3", reader="gemini"):
    return {"ticker": t, "at": at, "serious": serious, "direction": direction, "kind": kind, "check_version": version, "reader": reader,
            "headline": "headline " + t}


def test_news_gives_the_counts_the_readers_and_the_serious_warnings_of_the_day_held_first(tmp_path):
    lg = logs(tmp_path, news=("2026-11-28T07:12:00 gather 2026-11-27: 2 stocks",
                              "2026-11-28T07:28:06 check: 128 stock-days checked, 15 warnings (2 serious), 0 left unread, 9 reader calls, 1 tokens",
                              "2026-11-28T07:32:52 act: 1 stocks"))["news_log"]
    day = tmp_path / "checks" / "2026-11-27"
    day.mkdir(parents=True)
    for k, row in enumerate([{"reader": "ollama:qwen4:35b"}] * 3 + [{"reader": "gemini", "first_read": {"reader": "ollama:qwen4:35b"}},
                                                                    {"reader": "gemini"}]):
        (day / f"S{k}.json").write_text(json.dumps(row), encoding="utf-8")
    rows = [warning("AAA", "2026-11-27T22:00:00Z"), warning("BBB", "2026-11-27T22:00:00Z"), warning("CCC", "2026-11-27T22:00:00Z", direction="better"),
            warning("DDD", "2026-11-27T22:00:00Z", version=None), warning("EEE", "2026-11-26T22:00:00Z"), warning("FFF", "2026-11-27T22:00:00Z"),
            warning("HHH", "2026-11-27T22:00:00Z", serious=False, kind="price_move", version=None, reader="code")]
    out = R.news_lines(NOW, lg, rows, tmp_path / "checks", mine={"BBB", "HHH"})
    assert out == ["\U0001F4F0 News: 128 stocks checked · 15 warnings · 2 serious", "   Reader: qwen4 4 · gemini 1 (cloud re-sized 1)",
                   "   ⚠ HELD BBB: headline BBB", "   ⚠ AAA: headline AAA", "   ⚠ FFF: headline FFF", "   and 1 more stocks (on the site)",
                   "   Held large moves: HHH"]
    assert R.news_lines(NOW, logs(tmp_path)["news_log"], rows, tmp_path / "checks", set()) == ["\U0001F4F0 News: no check ran today"]


def test_re_reads_count_the_day_by_why_the_queues_and_the_label_changes():
    now_ov = {"AAA": {"date": "2026-11-28T01:00:00Z", "source": "news warning (news:x)", "verdict": "WATCH", "valued": True, "value_base": 116.0},
              "BBB": {"date": "2026-11-27T20:00:00Z", "source": "screener list refresh", "verdict": "BUY", "valued": True, "value_base": 150.0},
              "CCC": {"date": "2026-11-27T04:00:00Z", "source": "new filing (x)", "verdict": "AVOID", "valued": True, "value_base": 85.0},
              "DDD": {"date": "2026-11-28T02:00:00Z", "source": "on request (telegram)", "verdict": "BUY"}}
    method = {"EEE": {"date": "2026-11-28T02:00:00Z", "source": "on request (method_changed)", "verdict": "BUY"}}
    old = lambda v, x: {"verdict": v, "valued": True, "value_base": x}  # noqa: E731
    before = {"AAA": old("BUY", 140.0), "BBB": old("BUY", 150.0), "CCC": old("AVOID", 60.0)}
    prices = {t: [100.0, None] for t in now_ov}
    waiting = [{"source": "news"}, {"source": "news"}, {"source": "new_filing"}, {"source": "telegram"}]
    assert R.reread_lines(NOW, now_ov, before, waiting, prices) == ["\U0001F501 Re-reads (24 h): 3 done: 1 news · 1 refresh · 1 request",
                                                            "   Waiting: 4 (1 filing · 2 news · 1 request)", "   Label changes: AAA Significantly undervalued → Undervalued, "
                                                            "CCC Overvalued → Fairly valued"]
    assert R.reread_lines(NOW, {**now_ov, **method}, before, [], prices)[:2] == ["\U0001F501 Re-reads (24 h): 3 done: 1 news · 1 refresh · 1 request",          # not a request
                                                                                 "   Priced again after a change of method, as a rule without a new read: 1"]
    assert R.reread_lines(NOW, now_ov, None, [])[1:] == ["   Waiting: 0", "   Label changes: the overlay of 24 hours ago could not be read"]
    assert R.reread_lines(NOW, None, None, []) == ["\U0001F501 Re-reads: the site's overlay could not be read"]


def test_the_label_is_the_sites():
    """The cases of the site's own test (lib/desk/yardstick.test.ts): whole percent, 15 is fair, the strict label needs the BUY."""
    row = lambda v, x, **k: {"verdict": v, "valued": True, "value_base": x, **k}  # noqa: E731
    at = lambda v, x: R.label(row(v, x), 100.0)  # noqa: E731
    assert [at("BUY", 130.0), at("WATCH", 130.0), at("BUY", 115.0), at("WATCH", 115.4), at("AVOID", 85.0), at("AVOID", 84.0)] == [
        "Significantly undervalued", "Undervalued", "Fairly valued", "Fairly valued", "Fairly valued", "Overvalued"]
    assert R.label(row("WATCH", 130.0, price_at_publish=100.0), None) == "Undervalued"
    assert R.label({"verdict": "NO_CALL", "valued": False, "value_base": None}, 100.0) == R.label(row("WATCH", 130.0), None) == "Not valued"
    assert R.label(row("AVOID", 0.0), 100.0) == "Overvalued"


def test_quota_reads_n_a_for_an_account_not_read_and_the_html_escapes_text_and_keeps_the_table_fixed_width(tmp_path):
    assert R.quota_lines({"gemini-weekly": (0.62, None), "gemini-5h": (0.9, None)}) == [
        "\U0001F50B Quota left", "   Gemini  week 62% · 5 h 90%", "   Claude  week n/a · 5 h n/a"]
    assert R.quota_lines({}, {"Claude": "signed out"})[2] == "   ⚠ Claude: not read (signed out)"
    parts, _ = R.compose(NOW, [task("RS2-A")], ledgers(BOOK), news=["News: A<B & C"], quota=["Q"], **logs(tmp_path))
    text = R.render(parts, True)
    assert "News: A&lt;B &amp; C" in text and "<pre>             Day  Since 11-26\nAI book" in text and text.count("<pre>") == 1
    assert "\n\nNews: A<B & C\n\nQ\n\n\U0001F4BC AI book" in R.render(parts, False)


def test_a_problem_the_caller_found_leads_the_message(tmp_path):
    parts, _ = R.compose(NOW, [task("RS2-A")], ledgers(BOOK), more_problems=["Claude quota meter not read, Claude is out of use: signed out"],
                         **logs(tmp_path))
    assert parts[1:3] == ["⚠️ Systems: 1 problem", "   • Claude quota meter not read, Claude is out of use: signed out"]


def test_the_quota_section_shows_each_allowance_reset_date_in_korea_time():
    m = {"gemini-weekly": (0.005, "2026-12-12T22:16:40Z"), "gemini-5h": (1.0, "2026-12-08T17:58:26Z"),
         "claude-weekly": (0.06, "2026-12-10T14:59:00Z"), "claude-5h": (0.59, "2026-12-08T16:29:00Z")}
    assert R.quota_lines(m) == ["\U0001F50B Quota left", "   Gemini  week 0% (resets 12-13 07:16) · 5 h 100%",
                                "   Claude  week 6% (resets 12-10 23:59) · 5 h 59% (resets 12-09 01:29)"]


def _who(names, env=None, day="2026-12-28", waiting=0):
    lines = R.runner_lines([task(n) for n in names], datetime.fromisoformat(day + "T14:00:00+09:00"), env or {}, waiting)
    return [x.split(": ", 1)[1] for x in lines[1:]]


def test_the_message_names_the_runner_of_each_task_or_says_there_is_none():
    # operator 2026-12-23: "show active runners for each task, and if not enabled, put 'no runners'"
    assert _who([]) == ["no runners"] * 4
    env = {"NEWS_CLOUD": "sonnet", "MRI_DAILY_READ": "sonnet"}
    on = ["RS2-Daily-Site", "RS2-News-Watch", "MRI-Local-Daily"]
    assert _who(on, env) == ["Sonnet (until 01-03, then GLM)", "with the stock updates", "Qwen (local), then Sonnet", "Sonnet"]     # operator 2026-12-25: Sonnet re-reviews until the end of 2026
    assert _who(on, env, "2027-01-04")[:2] == ["GLM", "with the stock updates"]                              # the everyday runner re-reviews only once it is GLM
    assert _who(on, env, "2027-01-02")[1] == "no runners"
    assert _who(on, env, "2027-01-02", 12)[1] == "no runners (12 waiting for GLM)" and _who(on + ["RS2-GLM-Site"], env, "2027-01-02", 12)[1] == "GLM"
    assert _who(["RS2-Sonnet-Site"], waiting=12)[1] == "with the stock updates"
    assert _who(["RS2-GLM-Site", "RS2-Helium-Site"])[:2] == ["no runners", "GLM, Gemini Helium"]             # a re-review alone updates nothing else
    assert _who(on, {"NEWS_CLOUD": "off", "MRI_DAILY_READ": "off"})[2:] == ["Qwen (local)", "no runners"]
    assert "could not be read" in R.runner_lines(None, NOW, {})[0]


def test_the_runners_stand_in_every_message_after_the_systems(tmp_path):
    parts, _ = R.compose(NOW, [task("RS2-A")], ledgers(BOOK), runners=R.runner_lines([task("RS2-A")], NOW, {}), news=["News"], **logs(tmp_path))
    assert any("Runners" in p for p in parts) and parts.index(next(p for p in parts if "Runners" in p)) < parts.index("News")
