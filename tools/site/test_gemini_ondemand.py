"""The Gemini list worker's verdict label and its refresh rule (gemini_ondemand.verdict / last_analysed)."""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gemini_ondemand as G  # noqa: E402


PROB = {"bear": 0.25, "base": 0.5, "bull": 0.25}


def _row(price, bear=18.0, base=20.0, bull=22.0, valued=True, seeds=(20.0, 20.0)):
    return {"valued": valued, "value_bear": bear, "value_base": base, "value_bull": bull, "price_at_publish": price,
            "no_value_reason": "why", "value_per_filed_share": {"base": base},
            "seed_base": {str(1000 + 2000 * i): v for i, v in enumerate(seeds)}}


def test_alpha_is_the_claude_arms_formula():
    # value = price: the expected return is the required return, alpha 0; value 1.331 x price over 3 years at ke 0: 10 points
    assert abs(G.alpha_pts(10.0, 10.0, 0.09)) < 1e-9
    assert abs(G.alpha_pts(13.31, 10.0, 0.0) - 10.0) < 1e-9
    assert G.alpha_pts(0.0, 10.0, 0.09) == -100.0


def test_verdict_bands():
    ke = 0.10                                          # expected value 20 in every row below
    assert G.verdict(_row(20.5), ke, PROB)[0] == "AVOID"            # value under the price: alpha below zero
    assert G.verdict(_row(21.0), ke, PROB)[0] == "AVOID"
    assert G.verdict(_row(19.0), ke, PROB)[0] == "WATCH"            # above zero, under 4 points
    assert G.verdict(_row(17.0), ke, PROB)[0] == "BUY"              # (20/17)^(1/3) x 1.1 - 1.1 = 6.1 points
    v, why, a = G.verdict(_row(17.0, seeds=(20.0, 17.5)), ke, PROB)  # one run alone does not reach 4 points
    assert v == "WATCH" and "two runs" in why and a > 4


def test_verdict_no_call():
    assert G.verdict(_row(5.0, valued=False), 0.1, PROB)[:2] == ("NO_CALL", "why")
    assert G.verdict(_row(None), 0.1, PROB)[0] == "NO_CALL"
    assert G.verdict(_row(0.0), 0.1, PROB)[0] == "NO_CALL"          # a price of zero cannot be compared with
    assert G.verdict(_row(17.0), None, PROB)[0] == "NO_CALL"        # no required return on record
    assert G.verdict(_row(17.0), 0.1, None)[0] == "NO_CALL"


def test_refusal_is_retried_next_day(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    iso = lambda h: (datetime.now(timezone.utc) - timedelta(hours=h)).isoformat().replace("+00:00", "Z")  # noqa: E731
    for t, h, an in (("DONE", 25, "complete"), ("REFUSED", 25, "not run"), ("FRESHREF", 2, "not run")):
        (tmp_path / f"{t}.json").write_text(json.dumps({"ticker": t, "date": iso(h), "analysis": an}), encoding="utf-8")
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "no_queue.jsonl")
    monkeypatch.setattr(G.Q, "list_names", lambda: ["DONE", "FRESHREF", "REFUSED", "NEW"])
    assert G.next_name() == ("REFUSED", "list", False)


def test_a_report_valued_on_an_older_method_version_is_due(tmp_path, monkeypatch):
    # a change of method re-values the names it touched through the worker: fresh reports, one on the current version, one on an older one,
    # one never on the decided method (the menu), one financial report on its own current version
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "no_queue.jsonl")
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for t, dec in (("CUR", {"version": G.decided_value.DECIDED_VERSION}), ("OLD", {"version": "decided.v0 an older one"}), ("MENU", None),
                   ("FIN", {"version": G.decided_financial.DECIDED_VERSION})):
        (tmp_path / f"{t}.json").write_text(json.dumps({"ticker": t, "date": now, "analysis": "complete", "valued": True, "decided": dec}), encoding="utf-8")
    monkeypatch.setattr(G.Q, "list_names", lambda: ["CUR", "MENU", "FIN", "OLD"])
    monkeypatch.setattr(G, "VALUE_METHOD", "decided")
    assert G.method_stale() == {"OLD"} and G.next_name() == ("OLD", "method_changed", False) and G.next_name() is None
    monkeypatch.setattr(G, "VALUE_METHOD", "menu")
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims2")
    assert G.method_stale() == set() and G.next_name() is None                # the decided method off: nothing is due by version


def test_two_arms_never_take_the_same_name(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "no_queue.jsonl")
    monkeypatch.setattr(G.Q, "list_names", lambda: ["A", "B", "C"])
    monkeypatch.setattr(G, "ARM", "gemini")
    assert G.next_name()[0] == "A"                      # gemini: from the top
    monkeypatch.setattr(G, "ARM", "opus")
    assert [G.next_name()[0], G.next_name()[0]] == ["C", "B"]   # opus: from the bottom, and never the claimed A
    assert G.next_name() is None


def test_a_request_comes_before_the_list_and_is_taken_once(tmp_path, monkeypatch):
    q = tmp_path / "queue.jsonl"
    q.write_text(json.dumps({"ticker": "ASKED", "source": "web", "requested_at": "2026-11-16T00:00:00Z"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "queue_file", lambda: q)
    monkeypatch.setattr(G.Q, "list_names", lambda: ["A"])
    assert G.next_name() == ("ASKED", "web", True)      # even though it is not on the list and has no age
    assert G.next_name() == ("A", "list", False)        # the other arm does not take the same request


def test_gemini_refreshes_early_up_to_the_even_pace(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "no_queue.jsonl")
    iso = lambda d: (datetime.now(timezone.utc) - timedelta(days=d)).isoformat().replace("+00:00", "Z")  # noqa: E731
    monkeypatch.setattr(G.Q, "list_names", lambda: ["YOUNG", "OLDER", "OLDEST"] + [f"X{i}" for i in range(57)])   # 60 names: pace 2 a day
    monkeypatch.setattr(G, "last_analysed", lambda: {"YOUNG": iso(3), "OLDER": iso(20), "OLDEST": iso(25), **{f"X{i}": iso(1) for i in range(57)}})
    monkeypatch.setattr(G, "ARM", "sonnet")
    assert G.next_name() is None                                               # never early on a Claude arm
    monkeypatch.setattr(G, "ARM", "gemini")
    assert G.next_name() == ("OLDEST", "list", False)                         # the oldest first
    (tmp_path / "DONE1.json").write_text(json.dumps({"ticker": "DONE1", "source": "screener list refresh", "date": iso(0)}), encoding="utf-8")
    (tmp_path / "DONE2.json").write_text(json.dumps({"ticker": "DONE2", "source": "screener list refresh", "date": iso(0)}), encoding="utf-8")
    assert G.list_refreshes_today() == 2 and G.next_name() is None            # the day's pace is reached
    (tmp_path / "DONE2.json").unlink()
    assert G.next_name() == ("OLDER", "list", False)                          # YOUNG is under EARLY_MIN_DAYS and never early
    assert G.next_name() is None


def test_a_ticker_that_is_a_windows_device_name_gets_a_safe_file_name():
    assert G.site_stem("CON") == "CON_" and G.site_stem("nul") == "nul_" and G.site_stem("LPT1") == "LPT1_"
    assert G.site_stem("CONE") == "CONE" and G.site_stem("A") == "A"


def test_a_claim_of_a_process_that_is_gone_is_taken_over(tmp_path, monkeypatch):
    import formation_run as FR
    monkeypatch.setattr(G, "CLAIMS", tmp_path)
    (tmp_path / "X.json").write_text(json.dumps({"arm": "gemini", "pid": 999999, "at": "2026-11-16T00:00:00Z"}), encoding="utf-8")
    monkeypatch.setattr(FR, "pid_alive", lambda pid, since=None: True)
    assert G.claim("X") is False                     # its worker is alive: not ours
    monkeypatch.setattr(FR, "pid_alive", lambda pid, since=None: False)
    assert G.claim("X") is True                      # its worker is gone: taken over at once, not after three hours


def test_the_fill_is_complete_only_when_every_list_name_has_a_report(monkeypatch):
    monkeypatch.setattr(G.Q, "list_names", lambda: ["A", "B", "C"])
    assert G.fill_state({"A", "B", "X"}) == (3, 2) and G.fill_state({"A", "B", "C", "X"}) == (3, 3)

    def boom():
        raise RuntimeError("no verified screener run")
    monkeypatch.setattr(G.Q, "list_names", boom)
    assert G.fill_state({"A"}) == (None, None)            # an unreadable list is never a complete fill


def test_a_formation_hold_counts_only_while_its_process_lives(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(G, "SITE", tmp_path)
    assert not G.formation_hold()
    (tmp_path / "formation.hold").write_text(str(os.getpid()))
    assert G.formation_hold()
    (tmp_path / "formation.hold").write_text("not a pid")
    assert not G.formation_hold()


def test_a_request_over_the_command_lines_limit_is_not_sent(monkeypatch):
    asked = []
    monkeypatch.setattr(G, "_ask_gemini", lambda *a: asked.append(a))
    monkeypatch.setattr(G, "log", lambda m: None)
    kind, resp, detail = G.gemini_call({"messages": [{"role": "user", "content": "x" * (G.AGY_MAX_BYTES + 1)}]}, None, 10)
    assert kind == "infra_fatal" and resp is None and "over the limit" in detail and asked == []
    assert G.PROMPT_BYTE_LIMIT < G.AGY_MAX_BYTES < 191_578


def test_a_claude_arm_reads_its_floors_before_every_call_and_gemini_does_not(tmp_path, monkeypatch):
    waited = []
    monkeypatch.setattr(G, "wait_for_quota", lambda: waited.append(G.ARM))
    monkeypatch.setattr(G, "log", lambda m: None)
    for k in ("LOCK", "USAGE"):
        monkeypatch.setattr(G, k, getattr(G, k))                       # set_arm below repoints them; put back after the test
    monkeypatch.setattr(G, "SITE", tmp_path)                          # the usage lines go to the test's folder
    reply = ({"status": "SUCCESS", "response": "ok", "usage": {}}, "")
    monkeypatch.setattr(G, "_ask_claude", lambda *a: reply)
    monkeypatch.setattr(G, "_ask_gemini", lambda *a: reply)
    cur = G.ARM
    try:
        G.set_arm("sonnet")
        assert G.gemini_call({"messages": [{"role": "user", "content": "x"}]}, None, 10)[0] == "reply" and waited == ["sonnet"]
        G.set_arm("gemini")
        assert G.gemini_call({"messages": [{"role": "user", "content": "x"}]}, None, 10)[0] == "reply" and waited == ["sonnet"]
        assert G.ARMS["sonnet"]["floors"]["claude-5h"] == 0.10          # the ten per cent the operator keeps
        assert G.ARMS["sonnet"]["floors"]["claude-weekly"] == 0.20      # the reader shares the operator's subscription (2026-12-29, a fifth kept since 12-30)
    finally:
        G.set_arm(cur)


def test_a_report_left_without_a_value_by_a_cause_fixed_since_is_due_once_also_off_the_list(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "no_queue.jsonl")
    monkeypatch.setattr(G, "VALUE_METHOD", "decided")
    line, fixed = next(iter(G.FIXED_REFUSALS.items()))
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for t, date, why in (("BEFORE", "2026-11-21T00:00:00Z", line), ("OFFLIST", "2026-11-21T00:00:00Z", line), ("AFTER", "2027-01-01T00:00:00Z", line), ("SHUT", "2026-11-21T00:00:00Z", line),
                         ("OTHER", "2026-11-21T00:00:00Z", "share count does not reconcile with filed EPS")):
        (tmp_path / f"{t}.json").write_text(json.dumps({"ticker": t, "date": date, "analysis": "complete", "valued": False, "no_value_reason": why}), encoding="utf-8")
    monkeypatch.setattr(G.Q, "list_names", lambda: ["AFTER", "BEFORE"])
    monkeypatch.setattr(G.Q.book_paths, "operator_excluded", lambda: ["SHUT"])            # an excluded name is never taken
    monkeypatch.setattr(G, "last_analysed", lambda: {"AFTER": now, "BEFORE": now, "OTHER": now, "OFFLIST": now})
    assert fixed > "2026-11-21" and G.method_stale() == {"BEFORE", "OFFLIST", "SHUT"}
    assert [G.next_name(), G.next_name(), G.next_name()] == [("BEFORE", "method_changed", False), ("OFFLIST", "method_changed", False), None]
    assert "no valuation route yet for a real estate company or trust" in G.FIXED_REFUSALS


def test_a_meter_failing_half_an_hour_is_told_once_a_day_and_its_recovery_once(tmp_path, monkeypatch):
    sent = []
    notify = lambda text: sent.append(text) or True  # noqa: E731
    t0 = datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc)
    err = RuntimeError("the Claude command line is signed out: run `claude auth login`")
    assert G.meter_failed("sonnet", err, now=t0, notify=notify) is None                          # one failure is not told
    assert G.meter_failed("sonnet", err, now=t0 + timedelta(minutes=20), notify=notify) is None
    text = G.meter_failed("sonnet", err, now=t0 + timedelta(minutes=30), notify=notify)
    assert text.startswith("\u26a0 Site worker: the sonnet quota meter cannot be read (the Claude command line is signed out") and len(sent) == 1
    assert text.endswith(f"(since {t0.astimezone():%m-%d %H:%M})")
    assert G.meter_failed("sonnet", err, now=t0 + timedelta(hours=10), notify=notify) is None                    # told once a day
    assert G.meter_failed("sonnet", err, now=t0 + timedelta(hours=24, minutes=30), notify=notify) is not None and len(sent) == 2
    assert G.meter_failed("gemini", None, now=t0, notify=notify) is None                          # an arm that never failed says nothing
    assert G.meter_failed("sonnet", None, now=t0 + timedelta(hours=25), notify=notify).startswith("\u2705 Works again: Site worker: the sonnet")
    assert G.meter_failed("sonnet", None, now=t0 + timedelta(hours=26), notify=notify) is None and len(sent) == 3
    G.meter_failed("gemini", err, now=t0, notify=notify)                                          # a short failure never told ends quietly
    assert G.meter_failed("gemini", None, now=t0 + timedelta(minutes=5), notify=notify) is None and len(sent) == 3
    G.meter_failed("opus", err, now=t0, notify=notify)                                            # an alert not sent is tried again
    assert G.meter_failed("opus", err, now=t0 + timedelta(hours=1), notify=lambda text: False) is not None
    assert G.meter_failed("opus", err, now=t0 + timedelta(hours=1, minutes=10), notify=notify) is not None and len(sent) == 4


def test_a_network_error_keeps_a_read_report_and_retries_it_like_a_refusal_but_a_company_refusal_is_written(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path / "ondemand")
    monkeypatch.setattr(G, "LOG", tmp_path / "worker.log")
    G._write_report({"ticker": "AAA", "date": "2026-11-20T00:00:00Z", "analysis": "complete", "valued": True})
    why = "packet refused: qwen_c.sec_store.FetchFailed: fetch failed: status=502 https://www.sec.gov/x.txt"
    assert G.refusal("AAA", "list", "2026-12-06T12:00:00Z", why) == "kept"
    kept = json.loads((tmp_path / "ondemand" / "AAA.json").read_text(encoding="utf-8"))
    assert kept["valued"] is True and kept["retry"] == {"at": "2026-12-06T12:00:00Z", "why": why}
    shift = timedelta(days=G.REFRESH_DAYS) - timedelta(hours=G.RETRY_REFUSED_HOURS)
    assert G.last_analysed()["AAA"] == (datetime(2026, 12, 6, 12, tzinfo=timezone.utc) - shift).isoformat()
    assert G.refusal("AAA", "list", "2026-12-07T12:00:00Z", "packet refused: PacketRefused: ticker_not_in_factor_profiles") == "refused"
    assert json.loads((tmp_path / "ondemand" / "AAA.json").read_text(encoding="utf-8"))["valued"] is False
    assert G.refusal("BBB", "list", "2026-12-07T12:00:00Z", why) == "refused"                    # no earlier report to keep


def test_split_for_cache_puts_the_packet_in_the_system_part():
    text = "Answer in one reply.\n===== SYSTEM =====\nS\n===== USER =====\nPACKET\n\nTASK risks. List the risks."
    shared, task = G.split_for_cache(text)
    assert shared == "Answer in one reply.\n===== SYSTEM =====\nS\n===== USER =====\nPACKET"
    assert task == "TASK risks. List the risks."
    assert shared + "\n\n" + task == text                       # same text, same order


def test_split_for_cache_uses_the_last_mark_and_leaves_unmarked_text_whole():
    assert G.split_for_cache("A\n\nTASK x quoted\n\nTASK y.")[1] == "TASK y."
    assert G.split_for_cache("no mark here") == ("", "no mark here")


def test_ask_claude_sends_the_packet_as_system_file(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(G, "SITE", tmp_path)

    def fake(args, stdin=None, timeout=None):
        f = args[args.index("--system-prompt-file") + 1]
        seen["system"], seen["stdin"] = open(f, encoding="utf-8").read(), stdin

        class R:
            stdout = json.dumps({"subtype": "success", "result": "ok", "usage": {"input_tokens": 2, "cache_read_input_tokens": 9,
                                                                                    "cache_creation_input_tokens": 1, "output_tokens": 3}})
            stderr = ""
        return R()
    monkeypatch.setattr(G, "_claude", fake)
    res, _ = G._ask_claude("PACKET\n\nTASK risks.", 10)
    assert seen["system"].endswith("\n\nPACKET") and seen["system"].startswith(G.CLAUDE_SYSTEM)
    assert seen["stdin"] == "TASK risks."
    assert res["usage"]["cache_read_tokens"] == 9 and res["usage"]["cache_write_tokens"] == 1
    assert not list(tmp_path.glob("claude_system_*"))            # the file is removed after the call


def test_claude_reset_times_are_read_from_the_usage_report():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 8, 12, 40, tzinfo=timezone.utc)
    assert G.claude_reset("Dec 9, 1:29am", "Asia/Seoul", now) == "2026-12-08T16:29:00Z"
    assert G.claude_reset("Dec 10, 11:59pm", "Asia/Seoul", now) == "2026-12-10T14:59:00Z"
    assert G.claude_reset("Jan 2, 3pm", "Asia/Seoul", datetime(2026, 12, 30, tzinfo=timezone.utc)) == "2027-01-02T06:00:00Z"
    assert G.claude_reset(None, None, now) is None and G.claude_reset("soon", "Asia/Seoul", now) is None


def test_the_claude_meter_reads_the_reset_wherever_it_sits_on_the_line(monkeypatch):
    text = ("Current session: 46% used · 3h 38m of 5h · resets Dec 14, 3:29pm (Asia/Seoul)\n"
            "Current week (all models): 23% used · day 4 of 7 · resets Dec 17, 11:59pm (Asia/Seoul)\n")

    class R:
        stdout = json.dumps({"result": text})
    monkeypatch.setattr(G, "_claude", lambda args, stdin=None, timeout=None: R())
    m = G.meter_claude()
    assert m["claude-5h"][0] == 0.54 and m["claude-5h"][1].endswith(":29:00Z")
    assert m["claude-weekly"][1].endswith("T14:59:00Z")
    R.stdout = json.dumps({"result": "Current session: 10% used\nCurrent week (all models): 20% used\n"})
    assert G.meter_claude() == {"claude-5h": (0.9, None), "claude-weekly": (0.8, None)}


def test_cloud_replies_skip_the_ollama_context_post_check():
    """2026-12-18: a cloud reader cuts nothing silently, so prompt + output past num_ctx is not context_overflow."""
    big = {"message": {"content": "{}"}, "done": True, "prompt_eval_count": 58844, "eval_count": 70943}
    assert G._OLLAMA_REPLY_PROBLEM(big, 98304)[0] == "context_overflow"
    assert G.cloud_reply_problem(big, 98304) is None
    assert G.cloud_reply_problem({**big, "prompt_eval_count": None}, 98304) is None
    assert G.cloud_reply_problem({"error": "boom"}, 98304)[0] == "infra_retry"
    assert G.cloud_reply_problem({"message": {}, "done": False}, 98304)[0] == "infra_retry"


# ---------------------------------------------------------------- the GLM arm (operator 2026-12-18) and the stale-only worker
def test_the_glm_arm_has_no_meter_and_answers_through_the_api(tmp_path, monkeypatch):
    import io
    monkeypatch.setattr(G, "SITE", tmp_path)
    G.set_arm("glm")
    try:
        assert G.meter() == {} and G.quota_low() is False and G.FLOORS == {} and G.LOCK.name == "worker_glm.lock"
        sent = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout):
            sent.append((json.loads(req.data), req.headers["Authorization"], timeout))
            return Resp(json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": "{\"a\": 1}", "reasoning_content": "x"}}],
                                    "usage": {"prompt_tokens": 100, "completion_tokens": 40, "completion_tokens_details": {"reasoning_tokens": 30},
                                              "prompt_tokens_details": {"cached_tokens": 60}}}).encode())
        import urllib.request
        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        monkeypatch.setattr(G, "_glm_key", lambda: "k")
        res, _ = G._ask_glm("hello", 30)
        body, auth, timeout = sent[0]
        assert body["model"] == "glm-5.3-flash" and body["reasoning_effort"] == "max" and body["thinking"] == {"type": "enabled"}
        assert auth == "Bearer k" and timeout == 30 and body["messages"] == [{"role": "user", "content": "hello"}]
        assert res["status"] == "SUCCESS" and res["response"] == "{\"a\": 1}" and res["usage"]["input_tokens"] == 100 and res["usage"]["cache_read_tokens"] == 60
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: (_ for _ in ()).throw(TimeoutError("slow")))
        assert G._ask_glm("hello", 30) == (None, "glm: TimeoutError: slow")
    finally:
        G.set_arm("gemini")


def test_the_ask_again_names_are_one_arms_and_no_other_stale_only_worker_takes_them(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "SITE", tmp_path)
    monkeypatch.setattr(G, "ONDEMAND", tmp_path / "ondemand")
    monkeypatch.setattr(G, "decided", lambda: True)
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "STALE_ONLY", True)
    monkeypatch.setattr(G, "method_stale", lambda: {"AAA", "OLD"})
    monkeypatch.setattr(G, "published_buys", lambda: set())
    monkeypatch.setattr(G.Q, "list_names", lambda: ["AAA", "BBB", "OLD"])
    monkeypatch.setattr(G.Q.book_paths, "operator_excluded", lambda: [])
    assert G.ask_again() == set() and G.ask_again(drop="AAA") == set()
    (tmp_path / "ask_again.json").write_text(json.dumps(["AAA", "BBB"]), encoding="utf-8")
    monkeypatch.setattr(G, "ARM", "glm")
    assert G.next_name() == ("OLD", "method_changed", False) and G.next_name() is None
    monkeypatch.setattr(G, "ARM", G.ASK_AGAIN_ARM)
    assert {G.next_name()[0], G.next_name()[0]} == {"AAA", "BBB"} and G.next_name() is None
    assert G.ask_again(drop="AAA") == {"BBB"} == G.ask_again(drop="AAA")
    assert {(G.ARMS[a]["model"], G.ARMS[a]["effort"]) for a in (G.ASK_AGAIN_ARM, "sonnet")} == {("claude-sonnet-5-6", "medium")}         # one standard reader (operator 2026-12-25)


def test_a_stale_only_worker_takes_only_method_stale_names(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "queue.jsonl")
    (tmp_path / "queue.jsonl").write_text(json.dumps({"ticker": "ASKED"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(G.Q, "list_names", lambda: ["OLD1", "DUE", "OLD2"])
    monkeypatch.setattr(G.Q.book_paths, "operator_excluded", lambda: [])
    monkeypatch.setattr(G, "method_stale", lambda: {"OLD1", "OLD2", "OFFLIST"})
    monkeypatch.setattr(G, "STALE_ONLY", True)
    monkeypatch.setattr(G, "ARM", "glm")
    monkeypatch.setattr(G, "OVERLAY", tmp_path / "overlay" / "o.json")      # none built: the list's order
    got = [G.next_name() for _ in range(4)]
    assert got == [("OLD2", "method_changed", False), ("OLD1", "method_changed", False), ("OFFLIST", "method_changed", False), None]


def test_the_everyday_worker_leaves_stale_names_to_glm_but_still_refreshes_them(tmp_path, monkeypatch):
    # operator 2026-12-23: "Leave them to GLM"
    monkeypatch.setattr(G, "ONDEMAND", tmp_path)
    monkeypatch.setattr(G, "queue_file", lambda: tmp_path / "queue.jsonl")
    (tmp_path / "queue.jsonl").write_text(json.dumps({"ticker": "ASKED"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(G.Q, "list_names", lambda: ["OLD1", "DUE", "OLD2"])
    monkeypatch.setattr(G.Q.book_paths, "operator_excluded", lambda: [])
    monkeypatch.setattr(G, "method_stale", lambda: {"ASKED", "OLD1", "OLD2", "OFFLIST"})
    monkeypatch.setattr(G, "last_analysed", lambda: {"OLD1": "2099-01-01", "DUE": "2000-01-01", "OLD2": "2000-01-01"})

    def taken(daily, arm, stale="glm"):
        monkeypatch.setattr(G, "stale_arm", lambda: stale)
        monkeypatch.setattr(G, "CLAIMS", tmp_path / f"claims_{daily}_{arm}_{stale}")
        monkeypatch.setattr(G, "DAILY", daily)
        monkeypatch.setattr(G, "ARM", arm)
        return [n[:2] for n in iter(G.next_name, None)]
    assert taken(True, "sonnet") == [("ASKED", "web"), ("OLD2", "list"), ("DUE", "list")]            # a stale name due for its refresh is refreshed
    everything = [("ASKED", "web"), ("OLD2", "method_changed"), ("DUE", "list"), ("OLD1", "method_changed"), ("OFFLIST", "method_changed")]
    assert taken(True, "glm") == everything and taken(False, "sonnet") == everything
    assert taken(True, "sonnet", "sonnet") == everything                                              # operator 2026-12-25: Sonnet's own until the end of 2026


def test_sonnet_re_reviews_until_the_end_of_2026_and_glm_after():
    assert [G.stale_arm(d) for d in ("2026-12-25", "2026-12-31", "2027-01-01")] == ["sonnet", "sonnet", "glm"]


def test_a_re_review_takes_the_published_buys_first_the_list_or_not(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(G, "OVERLAY", tmp_path / "o.json")
    (tmp_path / "o.json").write_text(json.dumps({"tickers": {"OLD1": {"verdict": "BUY"}, "OFFLIST": {"verdict": "BUY"}, "OLD2": {"verdict": "AVOID"}, "DUE": {"verdict": "BUY"}}}), encoding="utf-8")
    monkeypatch.setattr(G.Q, "list_names", lambda: ["OLD1", "DUE", "OLD2"])
    monkeypatch.setattr(G.Q.book_paths, "operator_excluded", lambda: [])
    monkeypatch.setattr(G, "method_stale", lambda: {"OLD1", "OLD2", "OFFLIST"})
    monkeypatch.setattr(G, "STALE_ONLY", True)
    monkeypatch.setattr(G, "ARM", "glm")
    assert [(G.next_name() or [None])[0] for _ in range(4)] == ["OLD1", "OFFLIST", "OLD2", None]


def test_the_helium_arm_asks_gemini_helium_at_medium_effort_under_its_own_lock_and_takes_the_top_of_the_list(monkeypatch):
    for k in ("LOCK", "USAGE", "EFFORT"):
        monkeypatch.setattr(G, k, getattr(G, k))                       # set_arm below repoints them; put back after the test
    cur = G.ARM
    try:
        G.set_arm("helium")
        assert (G.GEM_MODEL, G.EFFORT, G.LOCK.name, G.USAGE.name) == ("gemini-helium-medium", "medium", "worker_helium.lock", "usage_helium.jsonl")
        assert G.FLOORS == {"gemini-5h": 0.08, "gemini-weekly": 0.20} and "helium" in G.TOP_ARMS and G.ARM not in G.CLAUDE_ARMS + G.API_ARMS
        G.set_arm("gemini")
        assert G.EFFORT == "high"                                       # every other arm keeps high effort
        G.set_arm("glm")
        assert G.EFFORT == "high"
    finally:
        G.set_arm(cur)


def test_the_everyday_arm_is_sonnet_through_january_3_and_glm_after(monkeypatch):
    assert [G.daily_arm(d) for d in ("2026-12-23", "2027-01-03", "2027-01-04", "2027-06-01")] == ["sonnet", "sonnet", "glm", "glm"]
    monkeypatch.setattr(G, "daily_arm", lambda today=None: "glm")
    assert not G.handed_over("sonnet")                                  # a worker started for one arm is not the everyday one
    monkeypatch.setattr(G, "DAILY", True)
    assert G.handed_over("sonnet") and not G.handed_over("glm")


def test_the_everyday_worker_ends_when_its_days_are_over_without_waiting_for_an_allowance(tmp_path, monkeypatch):
    for k, v in (("DAILY", True), ("LOG", tmp_path / "w.log"), ("SITE", tmp_path), ("LOCK", tmp_path / "l"), ("ARM", "sonnet")):
        monkeypatch.setattr(G, k, v)
    monkeypatch.setattr(G, "daily_arm", lambda today=None: "glm")
    monkeypatch.setattr(G, "choose_arm", lambda home: home)
    for k in ("swap", "maybe_check_filings"):
        monkeypatch.setattr(G, k, lambda: None)
    monkeypatch.setattr(G.watch, "hourly", lambda: None)
    monkeypatch.setattr(G, "formation_hold", lambda: False)
    monkeypatch.setattr(G, "meter", lambda: (_ for _ in ()).throw(AssertionError("no meter is read")))
    monkeypatch.setattr(G, "next_name", lambda: (_ for _ in ()).throw(AssertionError("no name is taken")))
    monkeypatch.setattr(G, "VALUE_METHOD", "decided")
    assert G.work(None, False) == 0 and "goes to glm" in (tmp_path / "w.log").read_text(encoding="utf-8")


def test_a_worker_without_calls_values_what_needs_no_model_and_leaves_the_rest_stale(tmp_path, monkeypatch):
    for k, v in (("LOG", tmp_path / "w.log"), ("SITE", tmp_path), ("LOCK", tmp_path / "l"), ("CLAIMS", tmp_path / "claims"), ("ONDEMAND", tmp_path / "od"), ("OVERLAY", tmp_path / "o.json"),
                 ("ARM", "sonnet"), ("STALE_ONLY", True), ("NO_CALLS", True), ("LEFT", set()), ("VALUE_METHOD", "decided")):
        monkeypatch.setattr(G, k, v)
    for k in ("swap", "maybe_check_filings"):
        monkeypatch.setattr(G, k, lambda: None)
    monkeypatch.setattr(G.watch, "hourly", lambda: None)
    monkeypatch.setattr(G.alerts, "flag", lambda *a, **k: None)
    monkeypatch.setattr(G, "formation_hold", lambda: False)
    monkeypatch.setattr(G, "meter", lambda: (_ for _ in ()).throw(AssertionError("no meter is read")))
    monkeypatch.setattr(G.Q, "list_names", lambda: ["AAA", "BBB", "CCC"])
    stale = {"AAA", "BBB", "CCC"}
    monkeypatch.setattr(G, "method_stale", lambda: set(stale))
    monkeypatch.setattr(G, "ask_again", lambda drop=None: set())

    def analyze(t, source):
        if t == "BBB":
            try:
                G.gemini_call({"messages": []}, None, None)
            except Exception:  # noqa: BLE001  a step that records any failure as a failed read
                raise AssertionError("taken for a failed read")
        stale.discard(t)
        return "kept"
    monkeypatch.setattr(G, "analyze", analyze)
    assert G.work(None, False) == 0 and stale == {"BBB"} == G.LEFT and not list((tmp_path / "claims").glob("*.json"))


def test_a_hold_keeps_the_site_as_it_is_and_ends_by_itself(tmp_path, monkeypatch):
    for k, v in (("SITE", tmp_path), ("LOG", tmp_path / "w.log"), ("build", lambda: None)):
        monkeypatch.setattr(G, k, v)

    class Reached(Exception):
        pass
    monkeypatch.setattr(G.paths, "resolve", lambda k: (_ for _ in ()).throw(Reached()))
    (tmp_path / "publish_hold.txt").write_text("2999-01-01T00:00:00Z", encoding="utf-8")
    assert G.publish() is None and "on hold until 2999" in (tmp_path / "w.log").read_text(encoding="utf-8")
    (tmp_path / "publish_hold.txt").write_text("2026-12-25T00:00:00Z", encoding="utf-8")
    with pytest.raises(Reached):                                       # past: published as before
        G.publish()


def test_a_dead_workers_number_given_to_another_program_holds_no_lock(tmp_path, monkeypatch):
    import formation_run as FR
    assert FR.pid_alive(os.getpid()) and FR.pid_alive(os.getpid(), time.time())                              # this process, started before its lock was written
    assert not FR.pid_alive(os.getpid(), time.time() - 30 * 86400)                                           # a lock a month older than the process of that number
    monkeypatch.setattr(G, "SITE", tmp_path)
    monkeypatch.setattr(G, "LOCK", tmp_path / "w.lock")
    G.LOCK.write_text(str(os.getpid()))
    assert not G.take_lock()
    os.utime(G.LOCK, (time.time() - 30 * 86400,) * 2)
    assert G.take_lock()


def test_the_reader_uses_the_other_claude_account_until_its_time_is_over(tmp_path, monkeypatch):
    import types
    for name in ("SITE", "AGY_CWD", "ARM", "GEM_MODEL", "FLOORS", "LOCK", "USAGE", "EFFORT"):
        monkeypatch.setattr(G, name, getattr(G, name))              # set_arm changes them: restored after the test
    monkeypatch.setattr(G, "SITE", tmp_path)
    monkeypatch.setattr(G, "AGY_CWD", tmp_path / "cwd")
    monkeypatch.setenv("CLAUDE_EXE", str(tmp_path))
    seen = []
    monkeypatch.setattr(G.subprocess, "run", lambda *a, **k: seen.append(k["env"]) or types.SimpleNamespace(stdout=""))
    G._claude(["x"])
    G.set_arm("sonnet")
    own = dict(G.FLOORS)
    assert seen == [None] and G.claude_account() is None             # no file: the computer's own sign-in and the arm's own floors

    def name_it(until):
        (tmp_path / "claude_account.json").write_text(json.dumps({"folder": ".other", "until": until, "floors": {"claude-5h": 0.4}}), encoding="utf-8")
    name_it("2999-01-01T00:00:00Z")
    G._claude(["x"])
    assert seen[1]["CLAUDE_CONFIG_DIR"] == str(Path.home() / ".other") and seen[1]["CLAUDE_EXE"] == str(tmp_path)
    G.set_arm("sonnet")
    assert G.FLOORS == {**own, "claude-5h": 0.4}
    G.set_arm("gemini")
    assert "claude-5h" not in G.FLOORS
    name_it("2000-01-01T00:00:00Z")
    G._claude(["x"])
    G.set_arm("sonnet")
    assert seen[2] is None and G.FLOORS == own                       # its time is over
