"""watch.py - an hourly look at the jobs whose failures their own exit codes do not show (operator 2026-12-07: "in future, you must flag in
telegram"; the sweep of that day). Each look is told through alerts.flag, so a problem is told once, again daily (MRI warnings weekly),
and its end once; the daily status lists every open problem. Run by the site worker at the start of each pass (gemini_ondemand.work),
at most once an hour. It reads only; it stops, restarts or changes nothing.

  workflow:<file>   the newest finished run of a stock-screener GitHub workflow (WORKFLOWS) failed: the local task that dispatches it
                    ended well, so nothing else sees it (6 failures in the 100 runs before 2026-12-07)
  site_build        an update of the site was not built by its host SITE_BUILD after it was pushed, nor any since: the push itself ended well. On
                    2026-12-25 the host passed one over in silence; on 2026-12-30 it refused most of a day's, and a look at the newest update
                    alone saw nothing, because a newer one came every two minutes
  control_agent     the control agent (a 5-minute task whose .vbs wrapper always exits 0, so a crash is invisible to the scheduler) has
                    not stamped its hourly state sync (cache/state_sync_last.json, written even when the sync raises) for AGENT_QUIET
  telegram_bot      the request bot has not polled Telegram for BOT_QUIET (it retries forever and only prints its errors)
  closure           the monthly reference closure carries a flag, or is older than CLOSURE_DAYS
  country_premium   the table of country premiums cannot be used, or a newer edition is out and was not read (COUNTRY_DAYS)
  mri_health        MRI's own health watch (outputs/health_watch.json) has not run for MRI_QUIET; mri:<code>:<subject> each of its
                    findings (it reports them to GitHub only)
"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import alerts  # noqa: E402
import paths  # noqa: E402

EVERY = timedelta(hours=1)
STATE = alerts.STATE.with_name("watch.json")
WORKFLOWS = {"price-refresh.yml": "the site's live prices", "schedule-data-fetch.yml": "the screener's daily data and scoring",
             "kis-sync.yml": "the KIS sync"}
FAILED = {"failure", "timed_out", "startup_failure"}
BOT_QUIET = timedelta(minutes=20)
AGENT_QUIET = timedelta(hours=3)
CLOSURE_DAYS = 40
SITE_BUILD = timedelta(hours=1)
COUNTRY_DAYS = 230              # editions are of January and July and come out some weeks later
MRI_QUIET = timedelta(hours=26)
DOOR4_LATE = timedelta(days=10)


def _age(iso, now):
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return now - (t if t.tzinfo else t.astimezone())


def gh(args):
    """gh's stdout, run in the publish clone, so gh names the repository. Read as UTF-8: a commit message with a dash or a Chinese character in
    it does not decode in this PC's own code page, and the whole answer was lost (2026-12-29)."""
    return subprocess.run(["gh", *args], cwd=str(paths.resolve("screener_publish_repo")), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, check=True).stdout


def workflows(run=None):
    """{workflow file: problem or None}. `run(args)` returns gh's stdout; gh is run in the publish clone, so it names the repository."""
    run = run or gh
    out = {}
    for wf, what in WORKFLOWS.items():
        runs = [r for r in json.loads(run(["run", "list", "--workflow", wf, "--limit", "10", "--json", "status,conclusion,createdAt,url"]))
                if r["status"] == "completed" and r["conclusion"] != "cancelled"]
        last = runs[0] if runs else None
        out[wf] = (f"GitHub workflow {wf} failed (run of {last['createdAt'][:16]}Z, {last['url']}); {what} may be stale."
                   if last and last["conclusion"] in FAILED else None)
    return out


def site_build(now, run=None):
    """The oldest commit on the site's main that came after the last build (GitHub's newest Production deployment), once it is SITE_BUILD old. `run(args)` as in workflows()."""
    run = run or gh
    built = json.loads(run(["api", "repos/{owner}/{repo}/deployments?environment=Production&per_page=1"]))
    since = json.loads(run(["api", f"repos/{{owner}}/{{repo}}/compare/{built[0]['sha']}...main"]))["commits"] if built else []
    if built and (not since or _age(since[0]["commit"]["committer"]["date"], now) < SITE_BUILD):
        return None
    state = json.loads(run(["api", "repos/{owner}/{repo}/commits/main/status"]))
    why = state["statuses"][0].get("description") or state["state"] if state["statuses"] else "no build started"
    return (f"The site's host has built none of the last {len(since)} updates, the first of {since[0]['commit']['committer']['date'][:16]}Z ({why}); " if since else f"The site's host has built nothing ({why}); ") + \
        "stockpeak.net shows older data until the next update is built."


def control_agent(now, main):
    f = main / "cache" / "state_sync_last.json"
    at = json.loads(f.read_text(encoding="utf-8"))["ts"] if f.exists() else None
    return None if at and _age(at, now) < AGENT_QUIET else         f"RS2-Control-Agent has not run since {(at or 'never')[:16]}: no heartbeat, remote commands or rs2-state backup."


def telegram_bot(now, main):
    f = main / "cache" / "telegram_bot_ok.json"
    if not f.exists():
        return None                                # not written yet (the bot before 2026-12-07): nothing to judge
    at = json.loads(f.read_text(encoding="utf-8"))["at"]
    return None if _age(at, now) < BOT_QUIET else f"The Telegram request bot has not reached Telegram since {at[:16]}: requests go unanswered."


def closure(now, main):
    f = main / "cache" / "reference_closure.json"
    if not f.exists():
        return "The reference closure file is missing."
    d = json.loads(f.read_text(encoding="utf-8"))
    if d.get("flag") is not None:
        return f"The reference closure of {d.get('asof')} carries a flag: {d['flag']}."
    old = (now.date() - datetime.strptime(d["asof"], "%Y-%m-%d").date()).days
    return None if old <= CLOSURE_DAYS else f"The reference closure is {old} days old (asof {d['asof']}); its monthly rebuild has not run."


def market_premium(now, main):
    f = main / "cache" / "market_premium.json"
    if not f.exists():
        return "The market premium file is missing: no stock can be valued."
    d = json.loads(f.read_text(encoding="utf-8"))
    old = (now.date() - datetime.strptime(d["asof"], "%Y-%m-%d").date()).days
    if old > CLOSURE_DAYS:
        return f"The market premium is {old} days old (asof {d['asof']}); its monthly update has not run."
    return "; ".join(d["problems"]) or None


def country_premium(now, main):
    from qwen_c.value import country
    try:
        doc = country.usable(json.loads((main / "cache" / "country_premium.json").read_text(encoding="utf-8")), now.date())
    except (OSError, ValueError) as e:          # TableUnusable is a ValueError
        return f"The country premium table cannot be used, so no stock can be valued ({e})."
    old = (now.date() - datetime.strptime(doc["asof"], "%Y-%m-%d").date()).days
    return None if old <= COUNTRY_DAYS else f"The country premium table is of {doc['asof']}: Damodaran's newer edition has not been read."


def door4_list(now, f=None):
    """The weekly list of cheap stocks for the screener's door 4 (stocks-workspace scripts/second_list.py door4); after 21 days the screener takes no new name from it."""
    f = f or alerts.ROOT / "cache" / "door4" / "candidates.json"
    d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    if not d.get("asof"):
        return "The screener's fourth door has no candidate list: it takes no new stock."
    old = _age(d["asof"], now)
    return None if old < DOOR4_LATE else f"The candidate list of the screener's fourth door is {old.days} days old: its weekly run has not finished."


def wide_list(now, f=None):
    """The week's stocks of the wider search (stocks-workspace scripts/second_list.py wide)."""
    import wide_search
    f = f or wide_search.LIST
    d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    if not d.get("asof"):
        return "The wider search has no list: no new stock is looked at."
    old = _age(d["asof"], now)
    return None if old < DOOR4_LATE else f"The list of the wider search is {old.days} days old: its weekly run has not finished."


def mri(now, outputs):
    """(problem of the run itself or None, {mri:<code>:<subject>: (severity, problem)})."""
    f = outputs / "health_watch.json"
    if not f.exists():
        return "MRI's health watch has never written outputs/health_watch.json.", {}
    d = json.loads(f.read_text(encoding="utf-8"))
    late = None if _age(d["generated_at"], now) < MRI_QUIET else f"MRI's health watch has not run since {d['generated_at'][:16]}."
    found = {f"mri:{x['code']}:{x.get('subject')}": (x["severity"], f"MRI {x['severity']}: {x['code']} {x.get('subject') or ''}: {x.get('detail') or ''}".strip())
             for x in d.get("findings") or []}
    return late, found


def look(now=None, main=None, outputs=None, gh=None, notify=None):
    """One look at everything; each part that cannot be looked at is itself a problem."""
    now = now or datetime.now(timezone.utc)
    main = main or alerts._main_checkout()
    flag = lambda key, problem, **kw: alerts.flag(key, problem, now=now, notify=notify, **kw)  # noqa: E731
    try:
        for wf, problem in workflows(gh).items():
            flag(f"workflow:{wf}", problem, after=timedelta(hours=1))
    except Exception as e:  # noqa: BLE001
        flag("workflow:gh", f"The GitHub workflow runs cannot be read ({type(e).__name__}: {str(e)[:120]}).", after=timedelta(hours=6))
    else:
        flag("workflow:gh", None)
    for key, part, kw in (("site_build", lambda: site_build(now, gh), {}),
                          ("control_agent", lambda: control_agent(now, main), {}),
                          ("telegram_bot", lambda: telegram_bot(now, main), {}),
                          ("door4_list", lambda: door4_list(now), {"every": timedelta(days=7)}),
                          ("wide_list", lambda: wide_list(now), {"every": timedelta(days=7)}),
                          ("closure", lambda: closure(now, main), {"every": timedelta(days=7)}),
                          ("market_premium", lambda: market_premium(now, main), {"every": timedelta(days=7)}),
                          ("country_premium", lambda: country_premium(now, main), {"every": timedelta(days=7)})):
        try:
            flag(key, part(), **kw)
        except Exception as e:  # noqa: BLE001
            flag(key, f"{key} cannot be checked ({type(e).__name__}: {str(e)[:120]}).", after=timedelta(hours=6))
    try:
        late, found = mri(now, outputs or paths.resolve("mri_outputs_dir"))
    except Exception as e:  # noqa: BLE001
        late, found = f"MRI's health watch cannot be read ({type(e).__name__}: {str(e)[:120]}).", None
    flag("mri_health", late)
    if found is not None:
        for key in alerts.open_keys("mri:"):
            if key not in found:
                flag(key, None)
        for key, (severity, problem) in found.items():
            flag(key, problem, every=timedelta(days=1 if severity == "critical" else 7))


def hourly(now=None):
    """look(), at most once an hour, True when it looked; never raises (the worker goes on)."""
    now = now or datetime.now(timezone.utc)
    try:
        if STATE.exists() and _age(json.loads(STATE.read_text(encoding="utf-8"))["at"], now) < EVERY:
            return
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({"at": now.isoformat(timespec="seconds")}), encoding="utf-8")
        look(now)
        return True
    except Exception as e:  # noqa: BLE001  the look is an addition: its own failure is printed and the worker goes on
        print(f"watch failed: {type(e).__name__}: {str(e)[:160]}", flush=True)


if __name__ == "__main__":
    look()
    print(json.dumps(alerts.open_problems(), indent=1))
