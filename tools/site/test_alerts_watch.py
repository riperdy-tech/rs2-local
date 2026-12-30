"""alerts.flag's telling rule and watch.py's looks, on recorded inputs. No network, no Telegram, no scheduler."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import alerts  # noqa: E402
import watch  # noqa: E402

T0 = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def test_a_problem_is_told_after_its_grace_listed_and_its_end_told_once(_quiet_alerts):
    assert alerts.flag("publish", "Publishing fails.", after=timedelta(hours=1), now=T0) is None
    assert alerts.open_problems(now=T0) == []                                              # inside its grace: not yet a problem
    assert alerts.flag("publish", "Publishing fails (git).", after=timedelta(hours=1), now=T0 + timedelta(hours=1)).startswith("⚠ Publishing fails (git).")
    assert alerts.open_problems(now=T0 + timedelta(hours=1)) == [(T0.isoformat(timespec="seconds"), "Publishing fails (git).")]
    assert alerts.open_problems(now=T0 + timedelta(hours=1), skip=("pub",)) == []
    assert alerts.flag("publish", None, now=T0 + timedelta(hours=2)) == "✅ Works again: Publishing fails (git)."
    assert len(_quiet_alerts) == 2 and alerts.open_keys("") == []


def gh(runs):
    return lambda args: json.dumps(runs[args[args.index("--workflow") + 1]])


def test_the_hourly_look_tells_a_failed_workflow_a_dead_agent_a_quiet_bot_a_flagged_closure_and_mri_findings(tmp_path, monkeypatch, _quiet_alerts):
    monkeypatch.setattr(watch.paths, "resolve", lambda key: tmp_path)
    main, mri = tmp_path / "main", tmp_path / "mri"
    (main / "cache").mkdir(parents=True)
    mri.mkdir()
    (main / "cache" / "telegram_bot_ok.json").write_text(json.dumps({"at": "2026-12-07T11:30:00+00:00"}), encoding="utf-8")
    (main / "cache" / "state_sync_last.json").write_text(json.dumps({"ts": "2026-12-07T08:00:00+00:00", "result": "no changes"}), encoding="utf-8")
    (main / "cache" / "reference_closure.json").write_text(json.dumps({"asof": "2026-11-15", "flag": "coverage_low"}), encoding="utf-8")
    (mri / "health_watch.json").write_text(json.dumps({"generated_at": "2026-12-07T05:10:07+00:00", "findings": [
        {"code": "input_carried_forward", "severity": "warning", "subject": "CPI", "detail": "91 days old"}]}), encoding="utf-8")
    runs = {"price-refresh.yml": [{"status": "in_progress", "conclusion": "", "createdAt": "2026-12-07T11:00:00Z", "url": "u0"},
                                  {"status": "completed", "conclusion": "failure", "createdAt": "2026-12-07T03:15:00Z", "url": "u1"},
                                  {"status": "completed", "conclusion": "success", "createdAt": "2026-12-06T03:15:00Z", "url": "u2"}],
            "schedule-data-fetch.yml": [{"status": "completed", "conclusion": "success", "createdAt": "2026-12-07T01:00:00Z", "url": "u3"}],
            "kis-sync.yml": []}
    for k in range(2):                                     # the workflow is told after an hour; the rest at once
        watch.look(now=T0 + timedelta(hours=k), main=main, outputs=mri, gh=gh(runs))
    told = "\n".join(_quiet_alerts)
    assert "GitHub workflow price-refresh.yml failed (run of 2026-12-07T03:15Z, u1)" in told and "schedule-data-fetch" not in told
    assert "RS2-Control-Agent has not run since 2026-12-07T08:00" in told and "Telegram request bot has not reached Telegram since 2026-12-07T11:30" in told
    assert "reference closure of 2026-11-15 carries a flag: coverage_low" in told and "MRI warning: input_carried_forward CPI: 91 days old" in told
    n = len(_quiet_alerts)
    (mri / "health_watch.json").write_text(json.dumps({"generated_at": "2026-12-07T13:00:00+00:00", "findings": []}), encoding="utf-8")
    runs["price-refresh.yml"].insert(0, {"status": "completed", "conclusion": "success", "createdAt": "2026-12-07T13:30:00Z", "url": "u4"})
    (main / "cache" / "state_sync_last.json").write_text(json.dumps({"ts": "2026-12-07T13:50:00+00:00", "result": "raised"}), encoding="utf-8")
    watch.look(now=T0 + timedelta(hours=2), main=main, outputs=mri, gh=gh(runs))
    ended = _quiet_alerts[n:]
    assert sorted(x.split(":")[1].split()[0] for x in ended) == ["GitHub", "MRI", "RS2-Control-Agent"]   # each end told once
    assert all(x.startswith("✅ Works again") for x in ended)


def test_a_site_update_its_host_never_built_is_told_after_an_hour(monkeypatch, tmp_path):
    monkeypatch.setattr(watch.paths, "resolve", lambda key: tmp_path)
    asked = []

    def api(statuses, after=("11:00", "11:58")):
        def run(a):
            asked.append(a[1])
            return json.dumps({"state": "failure", "statuses": statuses} if a[1].endswith("/status") else [{"sha": "a" * 40}] if "/deployments" in a[1] else
                              {"commits": [{"commit": {"committer": {"date": f"2026-12-07T{t}:00Z"}}} for t in after]})
        return run
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    assert watch.site_build(now - timedelta(minutes=1), api([])) is None and len(asked) == 2          # still time to build
    assert watch.site_build(now, api([], after=())) is None                                            # the newest is built
    assert "no build started" in watch.site_build(now, api([]))
    told = watch.site_build(now, api([{"context": "host", "description": "Deployment rate limited"}]))  # a newer update came two minutes ago: 2026-12-30
    assert "none of the last 2 updates" in told and "2026-12-07T11:00Z (Deployment rate limited)" in told


def test_the_answer_of_gh_is_read_as_utf_8_whatever_a_commit_message_holds(monkeypatch, tmp_path):
    """2026-12-29: a dash and Chinese characters in a commit message did not decode in this PC's own code page, and the answer came back as None."""
    monkeypatch.setattr(watch.paths, "resolve", lambda key: tmp_path)
    real, text = watch.subprocess.run, '{"commit": {"message": "A simpler site \u2014 \u4f30\u503c\u2026"}}'
    code = f"import sys; sys.stdout.buffer.write({text!r}.encode('utf-8'))"
    monkeypatch.setattr(watch.subprocess, "run", lambda args, **kw: real([sys.executable, "-c", code], **kw))
    assert watch.gh(["api", "x"]) == text


def test_the_hourly_look_runs_once_an_hour_and_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.json")
    looks = []
    monkeypatch.setattr(watch, "look", lambda now: looks.append(now) or 1 / 0)
    watch.hourly(T0)
    watch.hourly(T0 + timedelta(minutes=59))
    watch.hourly(T0 + timedelta(hours=1))
    assert looks == [T0, T0 + timedelta(hours=1)]


def test_a_missing_or_late_list_for_the_fourth_door_is_told(tmp_path):
    now, f = datetime(2027, 1, 20, tzinfo=timezone.utc), tmp_path / "candidates.json"
    assert "no candidate list" in watch.door4_list(now, f)
    f.write_text(json.dumps({"checked": {}}), encoding="utf-8")          # a first run that never finished
    assert "no candidate list" in watch.door4_list(now, f)
    f.write_text(json.dumps({"asof": "2027-01-11T00:00:00Z"}), encoding="utf-8")
    assert watch.door4_list(now, f) is None
    f.write_text(json.dumps({"asof": "2027-01-09T00:00:00Z"}), encoding="utf-8")
    assert "11 days old" in watch.door4_list(now, f)
