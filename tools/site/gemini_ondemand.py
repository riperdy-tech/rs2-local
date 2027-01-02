"""gemini_ondemand.py - the screener list analysed with Gemini answering in Qwen's place (operator 2026-11-16).

    python tools/site/gemini_ondemand.py [--arm gemini|opus|sonnet|sonnet_medium|haiku|glm] work [--max-names N] [--no-publish] [--stale-only [--no-calls]]   # one worker per arm, no GPU
    python tools/site/gemini_ondemand.py [--arm gemini|opus] build | publish | status | meter
    python tools/site/gemini_ondemand.py check-filings      # NC10b: queue every name whose SEC list holds a filing newer than its report (run daily)

A name is analysed exactly as qwen_ondemand analyses it (the same packet builder, reading run, family, valuation at seeds
1000 and 3000, value of record and report), with one thing replaced in this process: the function that sends a request to
the model. It sends the same system and user messages to Gemini 4 Hydrogen at high effort through the `agy` command and
hands the reply back in Ollama's shape, so the parsing, the quote check, the valuation checks and the arithmetic are the
same code. No GPU is used. Everything is written under cache/gemini_site, cache/m3m and cache/m3q of THIS checkout.

Pacing: before every name and after any failed call the worker reads the account's own meter (`agy -p /usage`) and waits
for the reset when the five-hour or the weekly allowance left is under its floor. Thinking effort is never lowered.

Two arms share the list for the first fill (operator 2026-11-16: "consider using claude as well for a faster baseline
fill"): `gemini` (Gemini 4 Hydrogen through agy, from the top of the list) and `opus` (Claude Opus 5.5 through the Claude
Code command line on the Claude subscription, from the bottom). Both run at high effort with the same messages; a name is
claimed before it is started so the two never analyse the same one; each report records its model. Each arm paces itself
on its own account's meter. The opus arm leaves a small margin for the coordinating session on the same subscription.

Requests come first: the site's Analyze button and Telegram /analyze write qwen_ondemand's queue (cache/site/queue.jsonl of
the repository's main working tree); while the Qwen site worker is on hold these workers take them, oldest first, whatever
the name's age (operator 2026-11-16: the analysis is the cloud models' job).

Filings (WO_NC10 part B): every report records `based_on`, the newest periodic or interim filing in its packet and the packet's decision
time. check_filings() reads SEC's submissions list of each name with a report (sec_store, online) and queues the name in
filing_queue.jsonl (beside the operators' queue; qwen_ondemand's worker never reads it) when a 10-Q, 10-K, 20-F, 40-F, an interim 6-K
(period of report ends packet.SIX_K_PERIODIC_DAYS or more before acceptance) or an 8-K with item 2.02 or 2.01 became effective after that decision
time. next_name() order: operator requests, then these, then the list. The cloud arms build packets with a 60,000 character release cap.

List: research_now then watchlist by rank, operator-excluded names left out, a name re-analysed when its newest Gemini
analysis is older than REFRESH_DAYS (30: the backstop when nothing happened; operator 2026-11-16). Refreshes are spread out (operator
2026-12-07, "Spread it out"): the list was mostly read in two bursts (11-16/17 and 11-26/27), so its 30-day refreshes would fall due
in bursts too. When nothing else is due, the gemini arm takes the oldest list name at least EARLY_MIN_DAYS old early, until the day's
list refreshes reach the even pace, the list's size over REFRESH_DAYS. Sonnet never reads early (it shares the Claude allowance).

The verdict (verdict()) is the rule the operator ruled for Claude's valuation (stocks-workspace baselines/opus SPEC 4 and
5), applied to this valuation's own numbers: the expected value is the three values weighted by the valuation's own
probabilities, the expected return over 3 years is compared with the name's own required return, BUY needs 4 points a year
or more and both seeds reaching it, WATCH is above zero, AVOID is zero or less, NO_CALL when the name is not valued. (The
first rule, 2026-11-16 18:00, read BUY below the bear value and WATCH from bear to base; the bear value sits only 0 to
15% under the base, so WATCH never occurred in the first 28 names.) Paper only.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "paper_books"))
sys.path.insert(0, str(HERE))
import alerts  # noqa: E402
import watch  # noqa: E402
import paths  # noqa: E402
import decided_financial  # noqa: E402
import decided_value  # noqa: E402
import decided_real_estate  # noqa: E402                       # WO_NC9c: registers the real-estate variant of decided_value
import qwen_ondemand as Q  # noqa: E402
import qwen_site  # noqa: E402
import why_losses  # noqa: E402
import interest_from_filing  # noqa: E402
import countries  # noqa: E402
import wide_search  # noqa: E402
from qwen_c import packet as P, runner, sec_store  # noqa: E402
from qwen_c.value import desk, distributions, facts as vfacts, inputs as vinputs, ranges, stress, run as vrun  # noqa: E402

PY = sys.executable
EFFORT = "high"                       # operator 2026-11-16: thinking effort is not negotiable
# floors: the share of an allowance left under which the arm waits. gemini: about one name's cost (operator 2026-11-16: no
# reserve needed). opus: the operator is not using Claude Code until the first fill is done (2026-11-16), so only what the
# coordinating session needs to keep supervising is left.
ARMS = {"gemini": {"model": "gemini-4-hydrogen-high", "floors": {"gemini-5h": 0.08, "gemini-weekly": 0.025}},
        "opus": {"model": "claude-opus-5-5", "floors": {"claude-5h": 0.10, "claude-weekly": 0.05}},
        # sonnet: the same route as opus with the smaller model, at the same effort (operator 2026-11-17: test whether it gets close
        # at less quota). The everyday reader. Operator 2026-12-25, "Lock Sonnet 5.6 medium as the standard reader": Sonnet 5.5 at high
        # effort put values 10% above GLM's, 5.6 at medium effort within 1% (same instructions). The week down to its last 1% since operator
        # 2026-12-29 ("unless you explicitly need gemini helium analysis, run with sonnet"): it was 5% while Helium took over below it.
        # A fifth of the week is kept for the operator's own work, since the reader shares their subscription. It was two fifths from later that day
        # until operator 2026-12-30, "why not use claude?": what is left when the week resets is lost, and new stocks were waiting for it
        "sonnet": {"model": "claude-sonnet-5-6", "effort": "medium", "floors": {"claude-5h": 0.10, "claude-weekly": 0.20}},
        # sonnet_medium: operator 2026-12-24, "Use sonnet 5.6 medium effort ... For the 25": the names of ask_again() only, with its own lock and runs
        "sonnet_medium": {"model": "claude-sonnet-5-6", "effort": "medium", "floors": {"claude-5h": 0.10, "claude-weekly": 0.05}},
        # haiku: operator 2026-12-18, the rest of the v3.6 re-review on Claude Haiku (same messages, same effort, its own lock and runs)
        # Operator 2026-12-22, "Use haiku until 100%": it waits only at the last 1%, so no call is cut off by a spent allowance
        "haiku": {"model": "claude-haiku-5-5", "floors": {"claude-5h": 0.01, "claude-weekly": 0.01}},
        # glm: operator 2026-12-18, "Run GLM for the 112": GLM-5.3-Flash on Z.ai's pay-as-you-go API (paid by the token, no allowance to
        # pace on, so no floors), thinking at the API's highest effort; trial of 5 names 12-18: reading 88.9% of claims supported (Sonnet
        # 89.5%), values within 1-8% of Sonnet's, every valuation passing at its first attempt
        "glm": {"model": "glm-5.3-flash", "floors": {}},
        # helium: operator 2026-12-20, "share some usage with gemini's ... use gemini's new model - Helium on medium effort": Gemini
        # Helium through agy at medium effort, on the Gemini allowance, beside the GLM worker on the method-stale re-review (its own lock
        # and runs, from the top of the list while GLM takes the bottom); "Use up to 50% of weekly allowance for Gemini. GLM can finish off
        # the rest": it waits once half the Gemini week is left; operator 2026-12-21, "Raise Helium to 80% of weekly allowance": it waits
        # once a fifth of the Gemini week is left
        "helium": {"model": "gemini-helium-medium", "effort": "medium", "floors": {"gemini-5h": 0.08, "gemini-weekly": 0.20}}}
TOP_ARMS = ("gemini", "helium")                 # take due names from the top of the list; any other arm from the bottom
CLAUDE_ARMS = ("opus", "sonnet", "sonnet_medium", "haiku")      # answered through the Claude Code command line, paced on the Claude subscription's meter
API_ARMS = ("glm",)                             # answered through a paid API: no allowance meter
GLM_URL = "https://api.z.ai/api/paas/v4/chat/completions"
GLM_EFFORT = "max"                              # Z.ai's reasoning_effort scale; the trial ran at it
ARM = "gemini"
GEM_MODEL = ARMS[ARM]["model"]
SITE = ROOT / "cache" / "gemini_site"
ONDEMAND = SITE / "ondemand"
REPORTS = SITE / "gemini_c_reports"
OVERLAY = SITE / "gemini_c_overlay.json"
CLAIMS = SITE / "claims"
LOCK = SITE / "worker.lock"
LOG = SITE / "worker.log"
USAGE = SITE / "usage.jsonl"
AGY_CWD = SITE / "agy_cwd"
AGY_MAX_BYTES = 191_000                          # agy keeps the first 191,578 bytes of a message and cuts the rest without an error (measured 2026-11-26 on 12 cut requests)
PROMPT_BYTE_LIMIT = 190_000                      # what the valuation request's messages may sum to (decided_value.fitted); the rest is this module's wrapping
CLAIM_STALE_HOURS = 3
METER_ALERT_AFTER = timedelta(minutes=30)        # a meter failing this long is told on Telegram (one agy timeout is not)
SCHEMA = "gemini_c_site_v1"
REFRESH_DAYS = 30
AVOID_DAYS = 90                                   # an AVOID without a new filing or serious news waits this long (operator 2026-12-28: "Ok. 90 days.")
EARLY_MIN_DAYS = 15               # a list name this old may be refreshed early, to spread the refreshes out (operator 2026-12-07)
CLOUD_RELEASE_CAP = 60_000                       # NC10b: characters of an earnings release or interim 6-K the cloud arms read (Qwen's packets keep P.RELEASE_CAP)
FILING_QUEUE = "filing_queue.jsonl"
DEAL_DONE = "8-K 2.01"                      # triggering_filing's name for an 8-K that says a purchase or sale of a business was completed
FILING_CHECK_STATE = SITE / "filing_check.json"
FILING_CHECK_MIN_HOURS = 2                       # the check before a name runs at most this often (each online read of a submissions list is a new store receipt)
RETRY_REFUSED_HOURS = 24
# A packet or pipeline error of this kind is the network or SEC, not the company: the stock keeps its earlier report (refusal). The sweep of
# 2026-12-07 found 3 valued reports in 14 days (SEC timeouts and a 502) overwritten by a refusal and published as no call.
TRANSIENT = re.compile(r"TimeoutError|timed out|status=None|status=5\d\d|IncompleteRead|ConnectionError|URLError|getaddrinfo|RemoteDisconnected")
NO_MARKET_VALUE = "the screener's row holds no market value"        # a gap of the day's quotes, not the company: the earlier report is kept (2026-12-24: one was overwritten by a no call)
FLOORS = ARMS[ARM]["floors"]
SITE_FILES = ("public/data/gemini_c_overlay.json", "public/data/gemini_c_reports")
STATE = {"label": ""}
VALUE_METHOD = os.environ.get("VALUE_METHOD", "menu")      # WO_NC7: "menu" (default) or "decided" (the read decides the valuation inputs; operating and commodity names)
VALUE_METHODS = ("menu", "decided")
NO_CALLS, LEFT = False, set()    # work --stale-only --no-calls (2026-12-25): the arithmetic alone, on the stored forecasts, whatever allowance is left; the names that need a model (LEFT) stay stale
STALE_ONLY = False                # work --stale-only: this worker takes only names a method change left stale (operator 2026-12-18, GLM on the re-review)


def decided():
    """True when this process values operating and commodity names by decided_value (VALUE_METHOD, or --value-method)."""
    if VALUE_METHOD not in VALUE_METHODS:
        raise ValueError(f"VALUE_METHOD {VALUE_METHOD!r} is not one of {VALUE_METHODS}")
    return VALUE_METHOD == "decided"


def agy_exe():
    p = os.environ.get("AGY_EXE") or shutil.which("agy") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe")
    if not Path(p).exists():
        raise RuntimeError(f"agy not found (AGY_EXE, PATH, LOCALAPPDATA/agy/bin): {p}")
    return p


def set_arm(arm):
    """Selects the arm for this process: its model, its floors, and (not gemini) its own lock and usage file."""
    global ARM, GEM_MODEL, FLOORS, LOCK, USAGE, EFFORT
    ARM, GEM_MODEL, FLOORS = arm, ARMS[arm]["model"], ARMS[arm]["floors"]
    EFFORT = ARMS[arm].get("effort", "high")
    if "claude-weekly" in FLOORS:
        FLOORS = {**FLOORS, **(claude_account() or {}).get("floors", {})}
    if arm != "gemini":
        LOCK, USAGE = SITE / f"worker_{arm}.lock", SITE / f"usage_{arm}.jsonl"
    else:
        LOCK, USAGE = SITE / "worker.lock", SITE / "usage.jsonl"


# The arm of the everyday work (requests, new filings, news re-reads, list refreshes): operator 2026-12-23, "Sonnet until Jan 3rd 2027. GLM afterwards".
# `--arm daily` takes the day's own; a worker still running when the arm changes ends, and its task starts the next one.
DAILY_ARMS = (("sonnet", "2027-01-03"), ("glm", None))          # (arm, its last day, local time)
DAILY = False
STALE_ARMS = (("sonnet", "2026-12-31"), ("glm", None))          # who re-reviews the names a method change made stale. Operator 2026-12-25: "Run everything on sonnet not glm until end of this yr"
ASK_AGAIN_ARM = "sonnet_medium"                                  # the names of ask_again() are its own, and it takes no others


def daily_arm(today=None):
    today = today or datetime.now().date().isoformat()
    return next(arm for arm, last in DAILY_ARMS if last is None or today <= last)


def stale_arm(today=None):
    today = today or datetime.now().date().isoformat()
    return next(arm for arm, last in STALE_ARMS if last is None or today <= last)


def handed_over(home):
    """Whether this is the everyday worker and its arm's days are over."""
    return DAILY and daily_arm() != home


def leaves_stale_names():
    """Whether this worker leaves the names a method change made stale to a GLM re-review (--stale-only): the everyday worker, on a day whose re-review is
    not its own arm's (operator 2026-12-23, "Leave them to GLM"; stale_arm). A request, a new filing and the 30-day refresh are still its own, stale name or not."""
    return DAILY and ARM != stale_arm()


# Who reads a name when an arm's allowance is under its floor (same messages, same checks; the report records the model). Operator 2026-11-19: Gemini's go to
# Claude Sonnet. Sonnet's went to Gemini Helium from 2026-12-27 to 2026-12-29; operator 2026-12-29: "unless you explicitly need gemini helium analysis,
# run with sonnet", so that Gemini's week is kept for Neon, the reviewer. Sonnet's names now wait for Sonnet
FALLBACK = {"gemini": "sonnet"}


# Operator 2026-11-28: half of the Claude weekly allowance may go to the news re-reads, so that ten a day can be read.
# Since 2026-12-29 the room is the everyday reader's own (Gemini is kept for Neon): ten a day are queued while Sonnet has at least
# NEWS_ARM_WEEKLY_FLOOR of its weekly allowance left, or while the day's reader is paid by the token; otherwise news_watch queues three.
NEWS_ARM, NEWS_ARM_WEEKLY_FLOOR = "sonnet", 0.50


def news_arm_has_room():
    """True when the news re-reads have room: the everyday reader is paid by the token (API_ARMS), or Sonnet's weekly allowance left is at or
    above NEWS_ARM_WEEKLY_FLOOR and its five-hour allowance is not under its floor. A meter that cannot be read is never read as room. The
    arm of the process is left as it was."""
    if daily_arm() in API_ARMS:
        return True
    cur = ARM
    try:
        set_arm(NEWS_ARM)
        m = meter()
        return m["claude-weekly"][0] >= NEWS_ARM_WEEKLY_FLOOR and m["claude-5h"][0] >= FLOORS["claude-5h"]
    except Exception:  # noqa: BLE001
        return False
    finally:
        set_arm(cur)


def quota_low():
    """True when an allowance of the current arm is under its floor, or the meter cannot be read (never read as "there is room")."""
    try:
        m = meter()
        return any(m[k][0] < FLOORS[k] for k in FLOORS)
    except Exception:  # noqa: BLE001
        return True


def choose_arm(home):
    """Sets and returns the arm for the next name: `home`, or its FALLBACK when home's allowance is low and the fallback's is not."""
    set_arm(home)
    other = FALLBACK.get(home)
    if other is None or not quota_low():
        return home
    set_arm(other)
    if quota_low():
        set_arm(home)                       # both low: wait on the home arm's reset, as before
        return home
    log(f"{home} allowance is under its floor: this name goes to {other}")
    return other


def log(msg):
    SITE.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now().isoformat(timespec='seconds')} [{ARM}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _agy(args, stdin=None, timeout=None):
    AGY_CWD.mkdir(parents=True, exist_ok=True)
    return subprocess.run([agy_exe(), *args], input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          cwd=str(AGY_CWD), timeout=timeout)


def claude_account(now=None):
    """The other Claude account this reader uses for a time, or None for the computer's own sign-in. SITE/claude_account.json:
    {"folder": its sign-in folder under the home folder, "until": a UTC ISO time, "floors": {...} where it is shared with other work}. Operator
    2027-01-02: two accounts are signed in and either may be used. A folder that is not signed in fails the meter, which alerts as any meter does."""
    try:
        a = json.loads((SITE / "claude_account.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    return a if (now or datetime.now(timezone.utc)) < datetime.fromisoformat(a["until"].replace("Z", "+00:00")) else None


def _claude(args, stdin=None, timeout=None):
    account = claude_account()
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(Path.home() / account["folder"])} if account else None
    AGY_CWD.mkdir(parents=True, exist_ok=True)
    exe = os.environ.get("CLAUDE_EXE") or shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude.exe")
    if not Path(exe).exists():
        raise RuntimeError(f"claude not found (CLAUDE_EXE, PATH, ~/.local/bin): {exe}")
    return subprocess.run([exe, *args], input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          cwd=str(AGY_CWD), timeout=timeout, env=env)


def meter_claude():
    """The Claude subscription's meter from the command line's own usage report (no tokens), as fractions LEFT."""
    import re
    out = _claude(["-p", "/usage", "--output-format", "json", "--no-session-persistence"], timeout=180).stdout
    text = json.loads(out[out.index("{"):])["result"]
    # the reset may follow other parts on the line ("46% used · 3h 38m of 5h · resets Dec 14, 3:29pm (Asia/Seoul)", seen 2026-12-14)
    five = re.search(r"Current session:\s*(\d+)% used(?:[^\n]*?resets ([^(\n]+?)\s*\(([^)]+)\))?", text)
    week = re.search(r"Current week \(all models\):\s*(\d+)% used(?:[^\n]*?resets ([^(\n]+?)\s*\(([^)]+)\))?", text)
    if not (five and week):          # a signed-out command line answers /usage with a cost summary (seen 2026-12-05, sign-in expired)
        status = _claude(["auth", "status"], timeout=60).stdout
        signed_in = json.loads(status[status.index("{"):]).get("loggedIn") if "{" in status else None
        raise RuntimeError("the Claude command line is signed out: run `claude auth login`" if signed_in is False
                           else "the Claude usage report has no '% used' lines")
    return {"claude-5h": (1 - int(five.group(1)) / 100, claude_reset(five.group(2), five.group(3))),
            "claude-weekly": (1 - int(week.group(1)) / 100, claude_reset(week.group(2), week.group(3)))}


def claude_reset(when, zone, now=None):
    """'Dec 10, 11:59pm' in 'Asia/Seoul' (the usage report's words, no year) as a UTC ISO time, the next such moment; None when absent or
    not understood (the daily report then shows no date)."""
    from zoneinfo import ZoneInfo
    if not when:
        return None
    now = now or datetime.now(timezone.utc)
    for fmt in ("%b %d, %I:%M%p", "%b %d, %I%p", "%b %d %I:%M%p", "%b %d %I%p"):
        try:
            t = datetime.strptime(when.strip(), fmt)
            break
        except ValueError:
            continue
    else:
        return None
    try:
        tz = ZoneInfo(zone)
    except Exception:  # noqa: BLE001
        return None
    for year in (now.year, now.year + 1):
        at = t.replace(year=year, tzinfo=tz).astimezone(timezone.utc)
        if at > now - timedelta(days=1):
            return at.isoformat().replace("+00:00", "Z")
    return None


def meter():
    """{bucket id: (fraction of the allowance left, reset time ISO or None)} from the account's own usage report (no tokens). A failure is
    kept and told (meter_failed) and raised."""
    try:
        if ARM in API_ARMS:
            m = {}                                  # paid by the token: nothing to wait for
        elif ARM in CLAUDE_ARMS:
            m = meter_claude()
        else:
            out = _agy(["-p", "/usage", "--output-format", "json"], timeout=180).stdout
            d = json.loads(out[out.index("{"):])
            m = {b["id"]: (float(b["remaining_fraction"]), b.get("reset_time")) for g in d["command"]["data"]["groups"] for b in g["buckets"]}
    except Exception as e:
        meter_failed(ARM, e)
        raise
    meter_failed(ARM, None)
    return m


def meter_failed(arm, error, now=None, notify=None):
    """Tells Telegram when the arm's meter has failed for METER_ALERT_AFTER (alerts.flag): an unreadable meter keeps that reader out of use.
    Operator 2026-12-07 ("in future, you must flag in telegram"): the Claude sign-in expired on 12-05 and the worker only logged it for two
    days. `error` None: the meter read. Returns the text sent, or None."""
    problem = None if error is None else (f"Site worker: the {arm} quota meter cannot be read ({str(error)[:160] or type(error).__name__}); "
                                          f"the worker does not use {arm} until it reads.")
    return alerts.flag(f"meter:{arm}", problem, after=METER_ALERT_AFTER, now=now, notify=notify)


def wait_for_quota(home=None, do_publish=False):
    """Returns the meter once the current arm's allowances are at or above their floors; sleeps to the reset (an hour at most) otherwise.
    With `home`, the arm is chosen again before every reading: both arms low used to wait on the home arm's reset alone, so the worker sat
    out Gemini's weekly reset (days) after Sonnet's five-hour allowance had come back (2026-11-20). With `home` no name is in hand, and a worker asked to stand
    aside returns {} within a minute: one that waited three days for the week's reset held up every change of the engine (2026-12-31)."""
    while True:
        if home is not None:
            if formation_hold():
                return {}
            choose_arm(home)
            if handed_over(home):               # never sit out an allowance the next arm does not need
                return {}
        try:
            m = meter()
            low = [(k, *m[k]) for k in FLOORS if m[k][0] < FLOORS[k]]
        except Exception as e:  # noqa: BLE001  an unreadable meter is never read as "there is room"
            log(f"meter unreadable ({type(e).__name__}: {str(e)[:120]}); waiting 10 minutes")
            time.sleep(600)
            continue
        if not low:
            return m
        k, left, reset = max(low, key=lambda x: x[2] or "")
        secs = 1800.0
        if reset:
            secs = (datetime.fromisoformat(reset.replace("Z", "+00:00")) - datetime.now(timezone.utc)).total_seconds() + 120
        log(f"quota: {k} has {left:.1%} left (floor {FLOORS[k]:.0%}), resets {reset}; waiting")
        if do_publish:
            publish_when_due(at_once=True)
        for _ in range(int(min(max(secs, 120), 3600) // 60)):
            if home is not None and formation_hold():
                break
            time.sleep(60)


def _ask_gemini(text, timeout):
    """(result or None, detail): result = {status, response, usage{input_tokens, output_tokens, ...}}."""
    line = json.dumps({"event": "user", "message": {"content": text}}, ensure_ascii=False) + "\n"
    res = None
    r = _agy(["--model", GEM_MODEL, "--effort", EFFORT, "--sandbox", "--input-format", "stream-json", "--output-format",
              "stream-json", "-p", ""], stdin=line, timeout=timeout)
    for ln in (r.stdout or "").splitlines():
        if '"event":"result"' in ln:
            try:
                res = json.loads(ln)["result"]
            except ValueError:
                pass
    return res, f"agy: {(res or {}).get('error') or (r.stderr or '')[-300:]}"


CLAUDE_SYSTEM = "You are an analyst. Do exactly what the message asks, in one reply."
TASK_MARK = "\n\nTASK "


def split_for_cache(text):
    """(shared part, task part). The reading tasks of one name send the same evidence packet and differ only in the closing
    "TASK <name>." instruction. The command line caches a prompt only at its end, so sent as one message every call wrote the
    whole packet to the cache (at twice the input price) and none read it back. Sent as the system prompt, the packet is cached
    once and read back by the later tasks (measured 2026-12-11: 0.1 of the price, and the plan meter did not move on 271k cached
    tokens). The text reaching the model is the same text in the same order; only the split point is new. No mark: no split."""
    i = text.rfind(TASK_MARK)
    return (text[:i], text[i + 2:]) if i > 0 else ("", text)


def _ask_claude(text, timeout):
    """The same message to Claude through the Claude Code command line: no tools, no settings, no hooks, no session kept."""
    shared, task = split_for_cache(text)
    sys_file = None
    if shared:
        SITE.mkdir(parents=True, exist_ok=True)
        sys_file = SITE / f"claude_system_{os.getpid()}.txt"
        sys_file.write_text(CLAUDE_SYSTEM + "\n\n" + shared, encoding="utf-8")
        system = ["--system-prompt-file", str(sys_file)]
    else:
        system = ["--system-prompt", CLAUDE_SYSTEM]
    try:
        r = _claude(["-p", "--model", GEM_MODEL, "--effort", EFFORT, *system, "--tools", "", "--setting-sources", "",
                     "--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json"],
                    stdin=task, timeout=timeout)
    finally:
        if sys_file is not None:
            sys_file.unlink(missing_ok=True)
    try:
        d = json.loads(r.stdout[r.stdout.index("{"):])
    except ValueError:
        return None, f"claude: {(r.stderr or r.stdout or '')[-300:]}"
    u = d.get("usage") or {}
    ok = not d.get("is_error") and d.get("subtype") == "success"
    return ({"status": "SUCCESS" if ok else d.get("subtype") or "error", "response": d.get("result") or "",
             "usage": {"input_tokens": sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                                    "cache_read_input_tokens")),
                       "output_tokens": u.get("output_tokens"),
                       "thinking_tokens": (u.get("output_tokens_details") or {}).get("thinking_tokens"),
                       "cache_read_tokens": u.get("cache_read_input_tokens"),
                       "cache_write_tokens": u.get("cache_creation_input_tokens"), "stop_reason": d.get("stop_reason")}},
            f"claude: {d.get('api_error_status') or d.get('subtype')} {str(d.get('result'))[:200]}")


def _glm_key():
    """ZAI_API_KEY from the repository's main working tree's .secrets.json (alerts' rule for the main checkout); read at call time, never printed."""
    return json.loads((alerts._main_checkout() / ".secrets.json").read_text(encoding="utf-8-sig"))["ZAI_API_KEY"]


def _ask_glm(text, timeout):
    """The same message to GLM through Z.ai's chat completions API, thinking enabled; the result in _ask_gemini's shape."""
    import urllib.request
    body = {"model": GEM_MODEL, "messages": [{"role": "user", "content": text}], "thinking": {"type": "enabled"},
            "reasoning_effort": GLM_EFFORT, "max_tokens": 128000, "stream": False}
    req = urllib.request.Request(GLM_URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json",
                                                                                     "Authorization": f"Bearer {_glm_key()}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
    except Exception as e:  # noqa: BLE001  a failed call is retried by gemini_call
        return None, f"glm: {type(e).__name__}: {str(e)[:200]}"
    c, u = d["choices"][0], d.get("usage") or {}
    content = c["message"].get("content") or ""
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
    return ({"status": "SUCCESS" if c.get("finish_reason") in ("stop", "length") and content.strip() else f"finish:{c.get('finish_reason')}",
             "response": content,
             "usage": {"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens"),
                       "thinking_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"), "cache_read_tokens": cached,
                       "stop_reason": "max_tokens" if c.get("finish_reason") == "length" else c.get("finish_reason")}},
            f"glm: {c.get('finish_reason')}")


class NeedsModel(BaseException):
    """A --no-calls worker's name needs a model after all. Not an Exception: no handler on the way may record it as a failed read."""


def gemini_call(body, url, timeout):
    """Stands in for runner.call: (kind, response in Ollama's shape, detail). A failed call is retried after the quota check, so
    an exhausted allowance is waited out and never recorded as a failed task."""
    if NO_CALLS:
        raise NeedsModel
    parts = ["Answer in one reply. Do not call any tool, do not search, do not read or write files.\n"]
    for m in body["messages"]:
        parts.append(f"===== {m['role'].upper()} =====\n{m['content']}\n")
    line = "\n".join(parts)
    if len(line.encode("utf-8")) > AGY_MAX_BYTES:        # for either arm: the request is the same whichever reader takes it
        log(f"{STATE['label']} not sent: {len(line.encode('utf-8'))} bytes is over the limit of {AGY_MAX_BYTES}; its tail would be cut")
        return "infra_fatal", None, f"request of {len(line.encode('utf-8'))} bytes is over the limit of {AGY_MAX_BYTES}"
    if ARM in CLAUDE_ARMS:
        # Operator 2026-11-30: "keep 10% of each 5-hour window." The floors were read only before a name starts, and one name takes
        # about 20 to 28 points of the five-hour window, so a name started with 24% left ran it to nothing (twice on 2026-11-30).
        # Read before every call, the worker stops within one call of the floor and waits for the window to reset.
        wait_for_quota()
    detail = ""
    for attempt in (1, 2, 3):
        t0 = time.time()
        res = None
        try:
            res, detail = (_ask_claude if ARM in CLAUDE_ARMS else _ask_glm if ARM in API_ARMS else _ask_gemini)(line, timeout)
        except subprocess.TimeoutExpired:
            detail = f"{ARM} call timed out"
        u = (res or {}).get("usage") or {}
        with USAGE.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": Q.now_z(), "label": STATE["label"], "attempt": attempt, "status": (res or {}).get("status"),
                                "seconds": round(time.time() - t0, 1), "prompt_chars": len(line), **u}) + "\n")
        if res and res.get("status") == "SUCCESS" and (res.get("response") or "").strip():
            cut = u.get("stop_reason") == "max_tokens"           # Claude's own cut, named the way runner names Ollama's
            return "reply", {"message": {"role": "assistant", "content": res["response"]}, "done": True,
                             "done_reason": "length" if cut else "stop",
                             "prompt_eval_count": u.get("input_tokens"), "eval_count": u.get("output_tokens"),
                             "model": GEM_MODEL}, None
        log(f"{STATE['label']} call failed (attempt {attempt}): {detail[:200]}")
        time.sleep(60)
        wait_for_quota()
    return "infra_fatal", None, detail


_OLLAMA_REPLY_PROBLEM = runner.reply_problem


def cloud_reply_problem(resp, num_ctx):
    """runner.reply_problem without its num_ctx post-check. That check (ruling 4.2) exists because Ollama silently cuts the front
    of a prompt that overflows num_ctx; a cloud reader has no num_ctx and cuts nothing silently, so the check only refused good
    replies: Haiku, 2026-12-18, one reading task with 58,844 prompt and 70,943 output tokens (thinking included) was recorded as
    context_overflow. The error and empty-reply checks are kept."""
    resp = resp or {}
    return _OLLAMA_REPLY_PROBLEM({**resp, "prompt_eval_count": 0, "eval_count": 0}, num_ctx)


def swap():
    """The current arm's model in Qwen's place, in this process only. Called again for every name (work): the name goes to a FALLBACK arm in a running process, and
    the run records take the reader's name from here (2026-12-28: 20 names Helium read for Sonnet were recorded as Sonnet's)."""
    runner.call = gemini_call
    runner.reply_problem = cloud_reply_problem
    runner.PROMPT_BYTE_LIMIT = PROMPT_BYTE_LIMIT
    runner.gpu_preflight = lambda url: []
    via = "the Claude Code command line" if ARM in CLAUDE_ARMS else "the Z.ai API" if ARM in API_ARMS else "agy"
    runner.model_show = lambda url: {"swapped_for": f"{GEM_MODEL} via {via}, effort {GLM_EFFORT if ARM in API_ARMS else EFFORT}"}
    runner.ollama_raw.ollama_version = lambda base: f"not used ({ARM})"
    runner.MODEL = f"{GEM_MODEL} via {via}"
    runner.M3M_DIR = ROOT / "cache" / ("m3m" if ARM == "gemini" else f"m3m_{ARM}")       # its own run folders: two processes never append to one run ledger


THIN_RECORD = re.compile(r"pre_profit: operating income <= 0 in (\d+) of the last (\d+) fiscal years")
THIN_VERSION = "thin_record.v1 2026-11-27"
THIN_LABEL = "operating income was at or below zero in {n} of the last {m} fiscal years; the newest year earned an operating profit, and the value rests on it"


def thin_record(fam):
    """(family by the SIC, loss years, years looked at) for a name value_family calls pre-profit, else None. The rule (operating income at or below
    zero in 3 of the last 4 fiscal years) kept 14 site stocks without a value on 2026-11-26: 9 had earned an operating profit in their newest year
    and one loses only by the amortisation and write-downs of an acquisition, which the earnings base adds back. So on the site (decided method
    only; the formation keeps value_family's family) such a name is prepared as its SIC family: the code's own rules refuse it where there is no
    earnings base or no revenue, and what the loss record is, is said with the value (analyze)."""
    m = THIN_RECORD.match(fam.get("reason") or "")
    if not (decided() and fam.get("family") == "family_not_built" and m):
        return None
    import value_family
    return value_family.sic_family(fam.get("sic"))[0] or "operating", int(m[1]), int(m[2])


STOPPED_DAYS = 14                               # calendar days without a close (about ten trading days, a holiday week included)


def stopped_trading(t, T, fetch=None):
    """The no-value reason of a name whose shares stopped trading (2026-12-21: a company taken private and deregistered kept being valued
    against its last quoted price), or None: its last daily close, fetched now from Yahoo as the beta fetches it, is more than STOPPED_DAYS
    before T. A failed or empty download is never read as a stop (None), and neither is an old cached series: only a fresh fetch decides."""
    from qwen_c.value import beta
    try:
        bars = [b for b in (fetch or beta.yahoo_daily)(t) if b[0] < T[:10]]
    except Exception:  # noqa: BLE001  no prices now: the name is valued as before
        return None
    if not bars or bars[-1][0] >= str((_dt(T) - timedelta(days=STOPPED_DAYS)).date()):
        return None
    return f"{qwen_site.NO_VALUE['stopped_trading']} (last close {bars[-1][0]})"


def analyze(t, source):
    """One name end to end, as qwen_ondemand.analyze, in process; writes ondemand/<t>.json; returns its status. A name whose shares
    stopped trading is refused before any filing is read or model asked (stopped_trading)."""
    import formation_value as FV
    commit, record = Q.verified_commit()
    T = Q.now_z()
    stop = stopped_trading(t, T)
    if stop:
        return refusal(t, source, T, stop)
    prev = ONDEMAND / f"{t}.json"
    if prev.exists() and json.loads(prev.read_text(encoding="utf-8")).get("valued") and not (FV.stocks_rows(commit).get(t) or {}).get("marketCap"):
        return refusal(t, source, T, NO_MARKET_VALUE)
    r = subprocess.run([PY, "-m", "qwen_c.packet", "--ticker", t, "--T", T, "--commit", commit, "--verified-record", record,
                        "--screener-repo", str(Q.book_paths.screener_repo()), "--online", "--no-profile-ok", "--release-cap", str(CLOUD_RELEASE_CAP)], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    pk = Q._json_tail(r.stdout)
    if r.returncode or not pk.get("packet"):
        out = (r.stderr or r.stdout).strip()
        return refusal(t, source, T, f"packet refused: {out.splitlines()[-1][:200] if out else r.returncode}")
    packet = pk["packet"]
    t0 = time.time()
    STATE["label"] = f"{t}:q1"
    read_packet, news_read = packet, None
    if source.startswith("news:"):              # news_watch: the reading gets the press reports of the stock's warnings; so does the decided valuation (2026-11-28)
        import news_watch
        read_packet, news_read = news_watch.packet_with_news(t, packet)
        log(f"{t} news re-read: {news_read or 'no press report added'}")
    pkj = json.loads(Path(packet).read_text(encoding="utf-8"))
    cik = pkj.get("cik")
    row = FV.stocks_rows(commit).get(t) or {}
    fam = FV.name_family(cik, datetime.fromisoformat(T.replace("Z", "+00:00"))) if cik else {"family": None}
    n = {"packet": packet, "packet_sha256": pk.get("packet_sha256"), "cik": cik, "sector": row.get("sector"),
         "market_cap": row.get("marketCap"), "family": fam.get("family"), "family_reason": fam.get("reason")}
    if decided() and decided_real_estate.routes(fam):               # WO_NC9c: a real-estate name (not a mortgage REIT by the balance-sheet route) is valued by the decided method's real-estate variant
        n["family"] = decided_real_estate.FAMILY
    elif decided() and decided_real_estate.lender(fam):             # a mortgage REIT: the financial route
        n["family"] = decided_financial.FAMILIES[0]
    thin = thin_record(fam)
    if thin:
        n["family"] = thin[0]
    out_root = vrun.RUNS if ARM == "gemini" else ROOT / "cache" / f"m3q_{ARM}" / "runs"

    def ask_countries():                          # B4: where the sales are made, asked once per annual report; the required return reads the answer
        STATE["label"] = f"{t}:countries"
        countries.ensure(pkj, out_root / f"{pkj['ticker']}_{runner.t_compact(pkj['decision_time_utc'])}_{runner.sha256_bytes(Path(packet).read_bytes())[:12]}_countries", log=log)
    new = wide_search.entry(t) if source == wide_search.SOURCE else {}
    if decided() and wide_search.unsure(new) and n["family"] in decided_value.FAMILIES:            # new to us, and the code check is not sure of it: the short check first, which can only stop it
        ask_countries()
        STATE["label"] = f"{t}:short1000"
        c = wide_search.short_check(new, packet, cik, n, row, splits)
        log(f"{t} short check: {'no value (' + str(c['why']) + ')' if c['value_to_price'] is None else format(c['value_to_price'], '.0%') + ' of its price'}{', stopped' if c['stopped'] else ''}")
        if c["stopped"]:
            return "stopped"
        new = dict(new, short_check=c["value_to_price"])
        STATE["label"] = f"{t}:q1"
    q1, why_read = reusable_reading(t, pkj) if source == "method_changed" else (None, None)
    q1_reused = bool(q1)
    if q1:
        log(f"{t} reading of {q1['date']} reused: only the valuation method changed and no filing is new")
    else:
        if why_read:
            log(f"{t} read again: {why_read}")
        q1 = runner.run(read_packet, seed=1000)
        log(f"{t} Q1 {q1.get('status')} {round(time.time() - t0)} s")
    why, why_reason = None, None                  # WO_NC5: why a thin profit record is thin, asked once, before the two seeds (a base with a statutory tax fallback only)
    ifl, override = None, None                    # WO_NC8: the interest on borrowings from the filing text, asked once, only where the tagged interest gives a cost of debt outside the band
    prep = lambda **k: vrun.prepare(pkj, str(cik), str(n["sector"]), float(n["market_cap"] or 0), online=True, family=str(n["family"]), **({"real_estate": True} if n["family"] == decided_real_estate.FAMILY else {}),
                                      **({"defer_e0": True, "decided": True} if decided() and (n["family"] in decided_value.FAMILIES or n["family"] in decided_value.VARIANTS) else {}),
                                      **({"decided": True} if decided() and n["family"] in decided_financial.FAMILIES else {}), **k)[:2]  # noqa: E731
    if decided() and (n["family"] in decided_value.FAMILIES + decided_financial.FAMILIES or n["family"] in decided_value.VARIANTS):
        ask_countries()
    if decided() and n["family"] in decided_financial.FAMILIES:     # FB1: a company whose filed record shows its book is not its capital takes the operating route
        try:
            why_operating = decided_financial.book_not_capital(prep()[1], fam)
        except desk.DeskRefusal:                  # the financial route's own refusal is met again below, as before
            why_operating = None
        if why_operating:
            n["family"], n["family_reason"] = "operating", why_operating
            log(f"{t} {why_operating}")
    try:
        try:
            f, b = prep()
        except desk.DeskRefusal as e:
            if e.code != "kd_out_of_band" or not getattr(e, "figures", None):
                raise
            STATE["label"] = f"{t}:interest_from_filing"
            raw = out_root / f"{pkj['ticker']}_{runner.t_compact(pkj['decision_time_utc'])}_{runner.sha256_bytes(Path(packet).read_bytes())[:12]}_interest_from_filing"
            ifl, override = interest_from_filing.ask(pkj, e.figures, raw)
            log(f"{t} interest from the filing: {ifl['status']}")
            if override is None:
                raise
            f, b = prep(interest_override=override)           # the band still applies to the new rate: outside it, this raises kd_out_of_band again
            ifl["kd_used"] = b["interest_from_filing"]["kd_used"]
        oi0 = {v["end"]: v["value"] for v in (f.get("operating_income") or {}).get("values", [])}.get(b.get("fy0"))
        if thin and oi0 is not None and oi0 > 0:                  # a thin record whose newest year earned a profit: a filed fact, said with the value, nothing asked
            why = {"cause": "profit_in_newest_year", "label": THIN_LABEL.format(n=thin[1], m=thin[2]), "explanation": "", "quotes": [], "version": THIN_VERSION}
        # a thin record still losing by operating income, or a base year with no earnings base: why, from the filings (valued only where the cause does not recur)
        lost = vinputs.E0_DEFERRED in (b.get("stamps") or []) and vinputs.E0_PRETAX_POSITIVE not in b["stamps"]
        if b.get("tax_fallback") or (thin and not why) or lost:
            STATE["label"] = f"{t}:why_losses"
            raw = out_root / f"{pkj['ticker']}_{runner.t_compact(pkj['decision_time_utc'])}_{runner.sha256_bytes(Path(packet).read_bytes())[:12]}_why_losses"
            # no filing is new since the answer and only the valuation method changed: the answer stands (2026-12-28; until then every new method asked again)
            told = why_losses.kept(ONDEMAND / f"{t}.json") if q1_reused and source == "method_changed" and t not in ask_again() else None
            why, why_reason = told or why_losses.ask(pkj, f, raw)
            log(f"{t} why losses{' (kept)' if told else ''}: {why['cause']} {why_reason or 'valued'}")
    except desk.DeskRefusal as e:                 # the seeds record the same refusal
        if ifl and override is not None:
            ifl["kd_used"] = (getattr(e, "figures", None) or {}).get("kd")
    ov = {} if override is None else {"interest_override": override}      # WO_NC8: without it every call is exactly as before
    results = {}
    use_decided = decided() and (n["family"] in decided_value.FAMILIES + decided_financial.FAMILIES or n["family"] in decided_value.VARIANTS)      # WO_NC7, WO_NC9b: every other family keeps the menu; WO_NC9c: real estate
    an = decided_value.read_analysis(q1) if use_decided else None
    # operator 2026-11-28: the decided valuation of a news re-read is shown the press reports and why the stock is read again (it keeps the
    # reading's news-cited notes). The menu valuation is not: it refuses a packet that holds news.
    nw = {"news": {"packet": read_packet, "cause": news_watch.cause_lines(news_read["warnings"])}} if news_read and use_decided else {}
    for seed in (() if why_reason else Q.SEEDS):
        STATE["label"] = f"{t}:value{seed}"
        kept = {"stored": stored_reply(t, seed, gone_items(q1, pkj))} if q1_reused and source == "method_changed" and use_decided and t not in ask_again() else {}
        if use_decided:
            res = (decided_financial if n["family"] in decided_financial.FAMILIES else decided_value).value(packet, str(cik), str(n["sector"]), float(n["market_cap"] or 0), family=str(n["family"]), analysis=an, seed=seed, out_root=out_root, **ov, **nw, **kept)
        else:
            res = vrun.value(packet, str(cik), str(n["sector"]), float(n["market_cap"] or 0), family=str(n["family"]), seed=seed, out_root=out_root, **ov)
        results[str(seed)] = res
        log(f"{t} value seed {seed} {res.get('status')} {res.get('reason') or ''}")
    if why_reason:
        results["loss_record"] = {"status": "no_call", "reason": why_reason}
    prev = json.loads((ONDEMAND / f"{t}.json").read_text(encoding="utf-8")) if (ONDEMAND / f"{t}.json").exists() else {}        # the report this one replaces
    rep = Q.report(t, source, T, q1, n, results, commit, **ov)
    rep["model"] = judged_by(results, prev)
    rep["based_on"] = based_on(pkj)                                        # NC10b
    rep["reading"] = reading_record(q1, pkj)                               # which reading the report shows (2026-12-17)
    rep["release_truncated"] = [a.split()[1] for a in pkj.get("annotations") or [] if a.startswith("release_truncated:")]
    if source.startswith("new_filing:"):
        rep["source"] = f"new filing ({source})"
    elif source == wide_search.SOURCE:
        rep.update(source=source, wider_search=new)                        # why code picked it, and what the short check said
    elif source.startswith("news:"):                                       # news_watch: a serious news warning
        rep["source"] = f"news warning ({source})"
        rep["news_read"] = news_read
        if nw:                                  # what the valuation did with the press reports, and the value before this re-read
            used = {s: (results[s].get("decided") or {}).get("news") for s in map(str, Q.SEEDS) if isinstance(results.get(s), dict)}
            rep["news_read"] = dict(news_read, in_value={"inputs": sorted({k for u in used.values() if u for k in u["inputs"]}),
                                                         "runs_citing": sum(1 for u in used.values() if u and u["cited"]), "runs": len(used),
                                                         "value_before": (prev.get("value_per_filed_share") or {}).get("base")})
    if why:
        rep["loss_record"] = why
    if ifl:
        rep["interest_from_filing"] = ifl
    _write_report(rep)
    return "ok"


OWN_FAULTS = 3               # stocks in a row stopped by a fault of our own: the worker stands down, the rest are not tried


def own_fault(why):
    """Whether a refusal says our own code or files failed, not that the company's filings give no value: a broken pipeline, or a packet that ended on another error than its own refusal."""
    why = str(why or "")
    return why.startswith("pipeline error") or (why.startswith("packet refused") and "PacketRefused" not in why)


def refusal(t, source, T, why):
    """Writes the stock's refusal, except that an error of the network or SEC (TRANSIENT), a fault of our own (own_fault; 2026-12-30: one broken line in a shared file took the reports of
    167 stocks) or a missing market value leaves a report that was read
    in place: it gets `retry` {at, why} and is tried again in RETRY_REFUSED_HOURS (last_analysed, resting), and an hour of network errors is told (alerts)."""
    prev = ONDEMAND / f"{t}.json"
    old = json.loads(prev.read_text(encoding="utf-8")) if prev.exists() else None
    network = TRANSIENT.search(why)
    if (network or own_fault(why) or why == NO_MARKET_VALUE) and old and old.get("analysis") != "not run":
        _write_report({**old, "retry": {"at": T, "why": why}})
        log(f"{t} not read now ({why}); its report of {old['date']} is kept and tried again in {RETRY_REFUSED_HOURS} hours")
        if network:
            alerts.flag("sec_fetch", f"Site worker: SEC filings cannot be fetched ({why[:120]}); stocks keep their earlier reports meanwhile.",
                        after=timedelta(hours=1))
        return "kept"
    _write_report({"ticker": t, "date": T, "source": "screener list refresh" if source == "list" else source if source == wide_search.SOURCE else f"new filing ({source})" if source.startswith("new_filing:") else f"news warning ({source})" if source.startswith("news:") else f"on request ({source})",
                   "based_on": None, "release_truncated": [],
                   "model": GEM_MODEL, "analysis": "not run", "claims": None, "claims_supported": None, "in_code_book": False,
                   "qwen_book": None, "flags": [], "valued": False, "no_value_reason": why, "family": None, "tasks": {},
                   "valuation": None, "authority": "diagnostic: paper only, not investment advice"})
    log(f"{t} refused: {why}")
    return "refused"


# Operator 2026-12-17: a change of the valuation method alone does not read a stock's filings again. A report the method left stale
# keeps its reading when nothing filed is new, and only the valuation runs; the reading's age still drives the list refresh.
RETIRED_JUDGES = ("haiku",)      # models the operator no longer lets judge a value (2026-12-22): their forecasts are asked again, not valued again


def origin(run):
    """(the model whose forecast a valuation run holds, the attempt it was accepted on): as the run records them, or for runs written before that, its own
    where it answered, and for a stored forecast valued again those of the first run on disk that gave the same answer. (None, None) where that run is
    not found."""
    own = lambda r: ((r.get("versions") or {}).get("model", "").split(" via ")[0] or None, r.get("checked_attempt"))        # noqa: E731
    if run.get("judged_by"):
        return run["judged_by"], run.get("judged_attempt")
    if run.get("checked_attempt") != 0:
        return own(run)
    for p in sorted((ROOT / "cache").glob(f"m3q*/runs/{run['ticker']}_*_decided_{run['seed']}/result.json"), key=lambda p: p.parent.name):
        r = json.loads(p.read_text(encoding="utf-8"))
        if r.get("checked_attempt") != 0 and r.get("inputs") == run["inputs"]:
            return own(r)
    return None, None


def judged_by(results, prev):
    """The model whose judgement the report holds, or both, joined, where the two runs are two models'; without a valued run, this arm's."""
    names = [origin(r)[0] or prev.get("model") for s, r in results.items() if s != "loss_record" and r.get("status") == "ok"]
    return " and ".join(dict.fromkeys(n for n in names if n)) or GEM_MODEL


def stored_reply(t, seed, gone=None):
    """{"reply", "shown", "quotes": its verified quotes of the filed record, "judge", "attempt", "gone": gone_items where there are any} of the checked reply behind the report's valuation run of `seed`, or
    None: what decided_value.value checks and values again where the figures the read was shown are the same. A model's judgement is asked again only when
    what it judged has changed (2026-12-23), or when it is a retired model's (RETIRED_JUDGES)."""
    p = ONDEMAND / f"{t}.json"
    rep = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    for r in own_runs(rep) if rep.get("ticker") else []:
        if r.get("seed") == seed and r.get("status") == "ok" and r.get("inputs"):
            judge, attempt = origin(r)
            if judge and any(x in judge for x in RETIRED_JUDGES):
                return None
            quotes = [q["quote"] for x in ((r.get("decided") or {}).get("reasons") or {}).values() for q in x["quotes"] if q["id"] == "REC"]
            return {"reply": json.dumps(r["inputs"]), "shown": decided_value.seen_by_read(r["base"]), "quotes": quotes, "judge": judge, "attempt": attempt, **({"gone": gone} if gone else {})}
    return None


def reading_dir(rep):
    """The Q1 run folder whose reading a report shows: its `reading.run_dir` (under ROOT), else, for reports written before that field,
    the run of the report's own decision time in any arm's m3m folder; None when it is not on disk."""
    r = (rep.get("reading") or {}).get("run_dir")
    if r:
        d = ROOT / r
        return d if (d / "analysis.json").exists() else None
    if not rep.get("date"):
        return None
    pre = f"{rep['ticker']}_{runner.t_compact(rep['date'])}_"
    for root in sorted((ROOT / "cache").glob("m3m*")):
        for d in sorted((root / "runs").glob(pre + "*")):
            if (d / "analysis.json").exists():
                return d
    return None


def filed(pk):
    """The SEC accessions a packet's evidence holds (filings and press releases; the screener row has none)."""
    return {(e.get("source") or {}).get("accession") for e in pk.get("evidence") or []} - {None}


def reusable_reading(t, pkj):
    """(q1, None) when the stock's last reading can stand for this one, or (None, why it cannot). It can when the last report's reading
    is complete, was not a news re-read, no SEC document of the new packet was filed after it, and it answered today's questions
    (prompt version and contract)."""
    p = ONDEMAND / f"{t}.json"
    if not p.exists():
        return None, "no earlier report"
    prev = json.loads(p.read_text(encoding="utf-8"))
    if prev.get("analysis") != "complete":
        return None, f"the earlier reading is {prev.get('analysis')}"
    if prev.get("news_read"):
        return None, "the earlier reading was a news re-read"
    d = reading_dir(prev)
    if d is None:
        return None, "the earlier reading is not on disk"
    an = json.loads((d / "analysis.json").read_text(encoding="utf-8"))
    if an.get("ticker") != t or an.get("status") != "complete":
        return None, "the earlier reading is not a complete one of this stock"
    if an.get("prompt_version") != runner.tasks.PROMPT_VERSION or an.get("contract") != runner.contract.CONTRACT:
        return None, "the reading's questions changed since"
    try:
        old = json.loads((d / "packet.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "the earlier reading's packet is not on disk"
    # One that only left the window (an old 8-K) is no news: the reading stands (2026-12-25, two stocks were read again for it). Nor is one the packet of that
    # day left out though it was filed (2026-12-28: builder v11 no longer cuts the newest events, v12 adds an open deal's terms): it is read at the next reading.
    if {e["source"]["accession"] for e in pkj["evidence"] if (e.get("source") or {}).get("accession") and not (e.get("effective_at") and e["effective_at"] <= old["decision_time_utc"])} - filed(old):
        return None, "a filing is new since the earlier reading"
    try:
        model = json.loads((d / "manifest.json").read_text(encoding="utf-8"))["model"]["tag"]
    except (OSError, ValueError, KeyError, TypeError):
        model = None
    # the last report's own word on the reader comes first: manifests written before 2026-12-28 name the scheduled arm where the FALLBACK arm read (swap)
    return {"run_id": an.get("run_id"), "run_dir": str(d), "status": an["status"], "support_summary": an.get("support_summary"),
            "date": an["decision_time_utc"], "model": (prev.get("reading") or {}).get("model") or model, "reused": True}, None


def gone_items(q1, pkj):
    """{fact id: text} of the items a reused reading's packet held and today's leaves out: a stored reply may quote them."""
    old, now = (json.loads((Path(q1["run_dir"]) / "packet.json").read_text(encoding="utf-8")), {e.get("fact_id") for e in pkj.get("evidence") or []})
    return {e["fact_id"]: e.get("text") or "" for e in old.get("evidence") or [] if e.get("fact_id") not in now}


def reading_record(q1, pkj):
    """The report's `reading`: the Q1 run folder (relative to ROOT), when it read, by which model, and whether it was reused."""
    d = q1.get("run_dir")
    try:
        d = Path(d).resolve().relative_to(ROOT.resolve()).as_posix() if d else None
    except ValueError:
        d = str(d)
    return {"run_dir": d, "date": q1.get("date") or pkj["decision_time_utc"], "model": q1.get("model") or runner.MODEL,
            "reused": bool(q1.get("reused"))}


def _dt(z):
    return datetime.fromisoformat(z.replace("Z", "+00:00"))


def based_on(pk):
    """NC10b: the newest periodic or interim filing in a packet (a 10-Q, 10-K, 20-F or 40-F item, or the six_k_interim item) by acceptance, as
    {form, accession, period, accepted, accepted_utc, decision_time}; the filing fields are None when the packet holds none."""
    best = None
    for e in pk.get("evidence") or []:
        if e.get("form") in P.PERIODIC_FORMS or e.get("kind") == "six_k_interim":
            try:
                acc = P.accepted_at(e.get("accepted_raw"))
            except (ValueError, TypeError):
                continue
            if best is None or (acc, e["source"]["accession"]) > (best[0], best[1]["source"]["accession"]):
                best = (acc, e)
    out = {"form": None, "accession": None, "period": None, "accepted": None, "accepted_utc": None, "decision_time": pk["decision_time_utc"]}
    if best:
        acc, e = best
        out.update(form=e["form"], accession=e["source"]["accession"], period=e.get("period"), accepted=e["accepted_raw"], accepted_utc=P._z(acc))
    return out


def _write_report(rep):
    ONDEMAND.mkdir(parents=True, exist_ok=True)
    (ONDEMAND / f"{rep['ticker']}.json").write_text(json.dumps(rep, indent=1, sort_keys=True), encoding="utf-8")


# The verdict rule's two numbers are the Claude valuation arm's (baselines/opus calc.py H and BUY_ALPHA_PTS, SPEC 4 and 5,
# ruled by the operator); they are repeated here because nothing imports across repositories.
H_YEARS = 3
BUY_ALPHA_PTS = 4.0
# F2 (operator 2026-12-24): a BUY's value must also lie above its price in 65% or more of what happened to companies like it (ranges.chance, the mean of the two
# runs). An expected return carried by a few very high values is not enough: of 71 names over 4 points on 182, 27 were worth less than their price in over 35% of cases
BUY_CHANCE = 0.65


def alpha_pts(value, price, ke):
    """Expected return a year over H_YEARS less the required return, in points: ((V x (1+ke)^H / P)^(1/H) - 1 - ke) x 100."""
    if value <= 0:
        return -100.0
    return ((value * (1 + ke) ** H_YEARS / price) ** (1 / H_YEARS) - 1 - ke) * 100


def value_meta(rep):
    """(required return, {bear, base, bull: probability}) from the name's stored valuation result, or (None, None)."""
    stem = f"{rep['ticker']}_{runner.t_compact(rep['date'])}_"
    dec = bool(rep.get("decided"))              # the runs of the report's own method first: a decided report beside an older menu run
    dirs = [d for root in sorted((ROOT / "cache").glob("m3q*")) for d in sorted((root / "runs").glob(stem + "*"))]
    for d in sorted(dirs, key=lambda d: ("_decided_" in d.name) != dec):
        f = d / "result.json"
        if f.exists():
            r = json.loads(f.read_text(encoding="utf-8"))
            prob = (r.get("checks") or {}).get("prob")
            if str(r.get("status", "")).startswith("ok") and r.get("cost_of_equity") is not None and prob:
                return r["cost_of_equity"], prob
    return None, None


def own_runs(rep):
    """The result.json of the report's own decided valuation runs, any arm."""
    return [json.loads(r.read_text(encoding="utf-8")) for r in
            sorted((ROOT / "cache").glob(f"m3q*/runs/{rep['ticker']}_{runner.t_compact(decision_time(rep))}_*_decided_*/result.json"))]


def material_events(rep):
    """The supported claims of the read's `material_events` task, with event type, status and date, from the stored read behind the report: the run
    the report names (a reused reading is older than the report: found 2026-12-22, a re-valued name had lost its pending offer because the read
    was looked for under the report's own date), else the run of the report's date."""
    named = (rep.get("reading") or {}).get("run_dir")
    dirs = [ROOT / named] if named else []
    dirs += [d for root in sorted((ROOT / "cache").glob("m3m*")) for d in sorted((root / "runs").glob(f"{rep['ticker']}_{runner.t_compact(rep['date'])}_*_1"))]
    for d in dirs:
        f = d / "analysis.json"
        if f.exists():
            claims = ((json.loads(f.read_text(encoding="utf-8")).get("tasks") or {}).get("material_events") or {}).get("claims") or []
            return [c for c in claims if c.get("support") == "supported"]
    return []


# The claim itself must say that the company or its shares are what is being bought: a reader also files a purchase the company makes under this type.
COMPANY_IS_TARGET = re.compile(r"\bbe acquired\b|\b(?:acquire|buy|purchase)s? (?:the company|all\b|each\b|every\b)|\bmerger\b|tender offer|exchange ratio|scheme of arrangement"
                               r"|\bper (?:ordinary |common |class \w )?(?:share|ads|unit)\b|(?:right to receive|convert(?:s|ed)? into)", re.I)


def pending_offer(rep):
    """The read's supported claim that an acquisition of the company itself is announced and pending (event type `acquisition_of_the_company`,
    status `announced_pending`, the company the target), as {claim, date}, or None; an unsolicited proposal by a controlling holder is one.
    Operator 2026-11-19: a company under a signed offer trades at the offer, so a verdict on its standalone value misleads; build() gives it no
    verdict and says why, and the value stays on the page."""
    for c in material_events(rep):
        if c.get("event_type") == "acquisition_of_the_company" and c.get("status") == "announced_pending" and COMPANY_IS_TARGET.search(str(c.get("claim"))):
            return {"claim": c.get("claim"), "date": c.get("occurred_on")}
    return None


COMPLETED = re.compile(r"\b(?:consummat|complet|clos)(?:ed|ion)\b", re.I)


def acquired(rep):
    """The claim that the company has been bought and the deal is done, or None: its shares are only a claim on the price paid (2026-12-23)."""
    return next((c for c in material_events(rep) if c.get("event_type") == "acquisition_of_the_company" and c.get("status") == "occurred"
                 and COMPLETED.search(str(c.get("claim"))) and COMPANY_IS_TARGET.search(str(c.get("claim")))), None)


SEPARATION = re.compile(r"\bspin-?\s?off\b|\bspun[ -]off\b|\bsplit-?\s?off\b|\bseparation (?:of|into)\b", re.I)
_IN = r"(?:[^.;]|\.(?=\w)|(?:(?<=\b(?-i:[A-Z]))|(?<=\bInc)|(?<=\bCorp)|(?<=\bLtd)|(?<=\bCo))\.(?!\w))"                    # within one sentence
_DONE, _SALE, _PART = r"\b(?:complet|consummat|clos)(?:ed|ion|ing)\b", r"\b(?:sale|divestiture|disposition|disposal)\b(?![- ]?(?:and[- ])?leaseback)", r"\b(?:business(?:es)?|division|segment|subsidiar(?:y|ies))\b"
BUSINESS_SOLD = re.compile(rf"{_DONE}{_IN}{{0,80}}{_SALE}{_IN}{{0,160}}{_PART}|{_SALE}{_IN}{{0,160}}{_PART}{_IN}{{0,120}}{_DONE}|\b(?:sold|divested|disposed of)\b(?:(?!\bto\b|\bleas){_IN}){{0,80}}{_PART}", re.I)
SEPARATION_FALL = -0.25                 # the read's revenue falls by more than this in year 1 or 2


def _after(printed, fy0):
    """Whether the date an item prints is after the fiscal year end `fy0`; one that gives only a year: a later year. None printed: False."""
    m = re.search(r"([A-Z][a-z]+ \d{1,2}, \d{4})|(\d{4}-\d{2}-\d{2})", str(printed))
    if m:
        try:
            return (datetime.strptime(m.group(1), "%B %d, %Y") if m.group(1) else datetime.strptime(m.group(2), "%Y-%m-%d")).date().isoformat() > fy0
        except ValueError:
            pass
    y = re.search(r"\b(20\d\d)\b", str(printed))
    return bool(y) and y.group(1) > fy0[:4]


def separated_since_base_year(rep, runs):
    """A1 (operator 2026-12-22): the claim of a separation, or of the sale of a business (2026-12-27), completed after the base year, where a run's forecast drops revenue by over a quarter in
    year 1 or 2 and calls the base year not representative; else None. The filed plant, working capital and cash are then the old company's."""
    fy0 = next((r["base"]["fy0"] for r in runs if (r.get("base") or {}).get("fy0")), None)
    if fy0 is None or not any(min(((r.get("decided") or {}).get("inputs") or {}).get("rev_growth", [0.0])[:2]) < SEPARATION_FALL
                              and ((r.get("decided") or {}).get("situation") or {}).get("base_year_representative") == "no" for r in runs):
        return None
    return next((c for c in material_events(rep) if c.get("status") == "occurred" and (SEPARATION.search(str(c.get("claim"))) or BUSINESS_SOLD.search(str(c.get("claim")))) and _after(c.get("occurred_on"), fy0)), None)


UNPRICED_DEBT_SHARE, UNPRICED_INTEREST = 0.25, 0.02


def unpriced_debt(runs, market_cap):
    """B3 (operator 2026-12-22): the interest in the valuation as a share of the debt, where the debt is over a quarter of the market cap and that
    share is under 2% (a finance arm's interest sits in operating costs), else None. Code adds cash at face and charges debt through its interest
    alone, so such a value counts the cash and leaves most of the debt out. No interest found at all (0) is another fault and not this one.
    Measured on 168 names: one trips; the next is at 2.06%. From v3.9 (a base with `capital`) the cash pays the debt first (decided_value.net_cash):
    only the debt it does not cover is measured against the market cap."""
    for r in runs:
        b = r.get("base") or {}
        debt, paid = b.get("debt0"), b.get("k0_interest")
        cash = ((r.get("decided") or {}).get("adjustments") or {}).get("excess_cash_after", b.get("excess_cash")) if b.get("capital") else 0.0
        open_debt = (debt or 0.0) - max(0.0, cash or 0.0)
        if debt and paid and market_cap and open_debt > UNPRICED_DEBT_SHARE * market_cap and 0 < paid < UNPRICED_INTEREST * debt:
            return paid / debt
    return None


def held_back(rep, market_cap):
    """(reason, offer) why a valued name gets no verdict though its value stays on the page, or (None, None)."""
    offer = pending_offer(rep)
    if offer:
        return OFFER_REASON, offer
    done = acquired(rep)
    if done:
        return f"{ACQUIRED_REASON} ({done.get('occurred_on')})", None
    if rep.get("valued") and rep.get("decided"):
        runs = own_runs(rep)
        sep = separated_since_base_year(rep, runs)
        if sep:
            return f"{SEPARATION_REASON} ({sep.get('occurred_on')})", None
        share = unpriced_debt(runs, market_cap)
        if share is not None:
            return f"{UNPRICED_REASON} ({share:.1%} of the debt)", None
    return None, None


OFFER_REASON = "an offer to acquire the company is announced and pending: the price follows the offer's terms, not the company's standalone value"
ACQUIRED_REASON = "the company has been acquired: its shares are only a claim on the price paid, and are leaving the market"
SEPARATION_REASON = ("the company separated or sold a large business after its last annual report, so the filed accounts behind this value describe a different company; "
                     "it gets a verdict from its first annual report after that")
UNPRICED_REASON = ("the interest line in the accounts covers only a small part of the company's debt (the rest is charged to operating costs, as at a finance arm, or added to the cost of plant being built), "
                   "so this value counts the cash in full and leaves most of the debt out")


def splits(ticker):
    """The share counts a filed share may have become by splits (distributions.split_units); () where the record cannot be read, which is logged."""
    units, why = distributions.split_units(ticker, online=True)
    if why:
        log(f"{ticker} splits not read: {why}")
    return units or ()


def share_jump(row, rep, units=(), before=None):
    """What to tell the operator of a share count that moved by more than decided_value.SHARE_JUMP and is explained by nothing on record, else None
    (their reviewer, 2026-12-26: a split must never inflate a value unseen). Two places: from the annual report to the newest quarter, where a split
    (`units`, splits()), the shares sold and bought back or a company paid for in shares explain it; and from the count the value is per to the quoted
    one, where a split does, or the same ratio in `before`, the row published last (a depositary ratio, told when the name was new)."""
    known = [1.0, *units]
    off = lambda ratio: all(decided_value.jumped(ratio / u) for u in known)                                       # noqa: E731
    for run in ((rep.get("decided") or {}).get("runs") or {}).values():
        sh = ((run.get("adjustments") or {}).get("capital_events") or {}).get("shares") or {}
        was, now = sh.get("before"), sh["after"] if sh.get("replaced") else sh.get("interim")
        if not was or not now or not off(now / was):
            continue
        lo, hi = sh.get("explained_range") or (0.0, 0.0)
        paid = (sh.get("stock_for_companies") or 0.0) / (sh.get("price_used") or float("inf"))
        if not min(lo, 0.0) - SHARES_SLACK * was <= now - was <= hi + 2 * paid + SHARES_SLACK * was:
            return (f"{rep['ticker']}: shares went from {was / 1e6:,.1f}M in the annual report to {now / 1e6:,.1f}M in the newest quarter, and no split, share sale or "
                    "share-paid purchase on record explains it. Its value a share may be wrong.")
    price, cap, filed = row.get("price_at_publish"), row.get("market_cap_at_publish"), row.get("filed_shares")
    if not price or not cap or not filed or not off(cap / price / filed):
        return None
    ratio, b = cap / price / filed, before or {}
    if b.get("filed_shares") and b.get("price_at_publish") and b.get("market_cap_at_publish"):
        if not decided_value.jumped(ratio / (b["market_cap_at_publish"] / b["price_at_publish"] / b["filed_shares"])):
            return None
    return (f"{rep['ticker']}: the market quotes {ratio:.3g} times as many shares as its filings count, and no split is on record. If this is not a depositary share, "
            "its value a share may be wrong.")


def tell_defect(t):
    """A name left without a value by a fault of our own code (its last checks refused the result, or the pipeline broke) is told on Telegram, and its end
    is (2026-12-29: one stood in its report alone for a day)."""
    p = ONDEMAND / f"{t}.json"
    d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    why = str(d.get("no_value_reason") or "")
    kept = str((d.get("retry") or {}).get("why") or "")
    broken = not d.get("valued") and (why.startswith((qwen_site.NO_VALUE["engine_defect"], "engine_defect")) or own_fault(why))
    text = f"{t} has no value because of a fault in our own calculation ({why[:120]}). It needs a fix, not a new read." if broken else \
        f"{t} keeps its earlier report because of a fault in our own calculation ({kept[:120]}). It needs a fix." if own_fault(kept) and not TRANSIENT.search(kept) else None
    alerts.flag(f"defect:{t}", text, every=timedelta(days=7))


def faulted(t, st, faults):
    """After each name: `faults`, the names in a row a fault of our own stopped. True where there are OWN_FAULTS of them: the fault is not the names', one Telegram says so and the worker
    stands down. Fewer, and then a name that went through: each is told on its own (tell_defect)."""
    d = json.loads((ONDEMAND / f"{t}.json").read_text(encoding="utf-8")) if (ONDEMAND / f"{t}.json").exists() else {}
    why = (d.get("retry") or {}).get("why") if st == "kept" else d.get("no_value_reason") if st == "refused" else None
    if own_fault(why) and not TRANSIENT.search(why):
        faults.append(t)
        if len(faults) < OWN_FAULTS:
            return False
        alerts.flag("own_fault", f"Site worker: it stopped, {OWN_FAULTS} stocks in a row failed by a fault of our own ({why[:160]}). Stocks keep their earlier reports. It needs a fix.")
        return True
    if st == "ok":
        alerts.flag("own_fault", None)
    for name in [*faults, t]:
        tell_defect(name)
    faults.clear()
    return False


SHARES_SLACK = 0.10        # of the earlier count: awards and what lies between a weighted and an outstanding count


def tell_share_jumps(ov):
    """One Telegram a name and finding (again weekly while it lasts)."""
    now = {f"shares:{t}": r["share_jump"] for t, r in ov["tickers"].items() if r.get("share_jump")}
    for key, text in now.items():
        alerts.flag(key, text, every=timedelta(days=7))
    for key in alerts.open_keys("shares:"):
        if key not in now:
            alerts.drop(key)


def quoted_per_filed(row):
    """How many times a value per filed share is the value per quoted share (qwen_site.quote_units), or None."""
    filed = (row.get("value_per_filed_share") or {}).get("base")
    return row["value_base"] / filed if filed else None


def chance_of(row):
    """(the chance that the value is above the price, the highest price at which that chance is BUY_CHANCE), in the quoted unit; (None, None) for a value made
    before the method had them (it is valued again: method_stale)."""
    dists, price, k = (row.get("decided") or {}).get("distributions"), row.get("price_at_publish"), quoted_per_filed(row)
    if not dists or not price or not k:
        return None, None
    return ranges.chance(dists, price / k), ranges.price_at(dists, BUY_CHANCE) * k


def market_middle(stocks):
    """stress.middle of today's market: the site's own list of stocks and their filed years (no banks, insurers, real estate or biotech, as in the history)."""
    p = paths.resolve("screener_data_dir") / "fundamentals_history.json"
    hist = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    hist, rows = hist.get("tickers", hist), []
    for s in stocks:
        h = hist.get(s.get("symbol"))
        if not h or s.get("sector") in ("Financial Services", "Real Estate") or s.get("industry") == "Biotechnology":
            continue
        years = [h[y] for y in sorted(h)[-5:]]
        last = years[-1]
        debt = last.get("borrowings_total")
        if debt is None:
            debt = sum(last.get(k) or 0 for k in ("debt_lt_noncurrent", "debt_current", "short_term_borrowings_separate"))
        rows.append((s.get("marketCap"), [(y.get("revenue"), y.get("operating_income")) for y in years], debt - (last.get("cash") or 0) - (last.get("st_investments") or 0)))
    return stress.middle(rows)


def stress_of(row, mid):
    """(what a quoted share is worth at the profit companies this cheap went on to earn, the mean of the two runs; None) or (None, why it was not tested)."""
    if row.get("family") not in stress.GROUPS:
        return None, "kind"
    k, got = quoted_per_filed(row), [stress.value(x.get("stress"), row.get("market_cap_at_publish"), mid) for x in ((row.get("decided") or {}).get("runs") or {}).values()]
    why = next((w for v, w in got if v is None), None)
    if not got or why or not k:
        return None, why or "old"
    return sum(v for v, _ in got) / len(got) * k, None


def verdict(row, ke, prob):
    """(verdict, reason, alpha in points or None) in the quoted unit. A label, paper only."""
    if not row.get("valued"):
        return "NO_CALL", row.get("no_value_reason") or "not valued", None
    price = row.get("price_at_publish")
    vals = {k: row.get(f"value_{k}") for k in ("bear", "base", "bull")}
    if price is None or price <= 0 or any(v is None for v in vals.values()):
        return "NO_CALL", "no quoted price or market cap to compare the value with", None
    if ke is None or not prob:
        return "NO_CALL", "the valuation's required return or probabilities are not on record", None
    a = alpha_pts(sum(prob[k] * vals[k] for k in vals), price, ke)
    why = f"expected return {a:+.1f} points a year against the required return over {H_YEARS} years"
    if a <= 0:
        return "AVOID", why, a
    if a < BUY_ALPHA_PTS:
        return "WATCH", why + f" (BUY needs {BUY_ALPHA_PTS:g} or more)", a
    k = quoted_per_filed(row)
    seeds = [v for v in (row.get("seed_base") or {}).values() if v is not None]
    if k is None or len(seeds) < 2 or any(alpha_pts(v * k, price, ke) < BUY_ALPHA_PTS for v in seeds):
        return "WATCH", why + "; the two runs do not both reach BUY", a
    gap = decided_value.run_gap(*seeds) if len(seeds) == 2 else None
    if gap is not None and gap > decided_value.SEED_GAP_MAX:         # operator 2026-12-22: too far apart to act on
        return "WATCH", why + f"; the two runs are {gap:.1%} apart (BUY needs {decided_value.SEED_GAP_MAX:.0%} or less)", a
    chance = chance_of(row)[0]
    if chance is not None:
        why += f"; the value is above the price in {chance:.0%} of similar cases"
        if chance < BUY_CHANCE:
            return "WATCH", why + f" (BUY needs {BUY_CHANCE:.0%} or more)", a
    low, untested = row.get("stress_value"), row.get("stress_missing")
    if untested in stress.UNPROVEN:                     # operator 2027-01-02: the top label needs the test passed
        return "WATCH", why + "; the filed record is too short or has too little profit to test the value at the profit companies this cheap went on to earn (BUY needs it)", a
    if low is not None:
        why += f"; at the profit companies this cheap went on to earn a share is worth {low:.2f}"
        if low <= price:
            return "WATCH", why + f", not above the price of {price:.2f} (BUY needs it above)", a
    return "BUY", why, a


def _stress_moved(row, base):
    """The stress value moved with the value itself, for the verdicts on other rates (annotations)."""
    low = row.get("stress_value")
    return {"stress_value": None if low is None or not row.get("value_base") else low * base / row["value_base"]}


def verdict_differs_at_alt_tax_rate(row, ke, prob, v):
    """WO_NC3: whether the same verdict() on the values at the second rate of a statutory tax fallback gives a label other than `v`
    (the verdict at the filed rate); None when no second value was made. Annotation only: the label itself is unchanged."""
    tr = row.get("tax_range") or {}
    alt = tr.get("value_alt")
    if not alt:
        return None
    return verdict(dict(row, **_stress_moved(row, alt["base"]), value_bear=alt["bear"], value_base=alt["base"], value_bull=alt["bull"],
                        value_per_filed_share=tr["value_per_filed_share_alt"], seed_base=tr["seed_base_alt"],
                        decided={"distributions": tr.get("distributions_alt")}), ke, prob)[0] != v


def verdicts_across_rate_band(row, band, prob, v):
    """B1: {low, high: the verdict} of the same values made at the required return lower and higher by the beta's measured error (decided_value.rate_band),
    in the quoted unit as the row's; None when there is no band. Annotation only: the verdict itself is the one at the measured rate."""
    if not band or not band.get("values_low") or not band.get("values_high"):
        return None
    k = quoted_per_filed(row)
    if not k:
        return None
    out = {}
    for side in ("low", "high"):
        at = band[f"values_{side}"]
        move = at["base"] / row["value_per_filed_share"]["base"]                      # each run's own value moves with the mean of the two
        out[side] = verdict(dict(row, **_stress_moved(row, at["base"] * k), value_bear=at["bear"] * k, value_base=at["base"] * k, value_bull=at["bull"] * k, value_per_filed_share=at,
                                 seed_base={s: None if v is None else v * move for s, v in (row.get("seed_base") or {}).items()},
                                 decided={"distributions": band.get(f"distributions_{side}")}), band[f"ke_{side}"], prob)[0]
    return out


WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def site_stem(t):
    """The published report's file name for a ticker. A ticker that is a Windows device name (CON, PRN, AUX, NUL, COMn, LPTn)
    cannot be added by git on Windows, so it is published with a trailing underscore; the site applies the same rule
    (lib/data-service.ts reportStem). Found 2026-11-16: one such name stopped every publish for three hours, unnoticed."""
    return f"{t}_" if t.upper() in WINDOWS_RESERVED else t


def fill_state(have):
    """(names on the list, how many of them have a report), or (None, None) when the list cannot be read. The names the AI does not read (not_read) count
    on neither side: one that was never read must not keep the fill from being complete."""
    try:
        names, out = Q.list_names(), not_read()
        names = [t for t in names if t not in out]
    except Exception as e:  # noqa: BLE001  no verified screener run: the fill is then not called complete
        print(f"list unreadable: {type(e).__name__}: {str(e)[:120]}", flush=True)
        return None, None
    return len(names), sum(t in have for t in names)


def overlay_row(row):
    """The overlay's row of a name: the row, with the decided method's detail (tens of kilobytes a name; the stock page reads it from the
    per-name report) cut to the two fields that say the name was valued by it."""
    d, tr = row.get("decided"), row.get("tax_range")
    if tr:
        row = dict(row, tax_range={k: v for k, v in tr.items() if k != "distributions_alt"})
    return dict(row, decided={k: d.get(k) for k in ("method", "version")}) if d else row


def _last_published():
    """{ticker: row} of the overlay built last, {} where there is none."""
    try:
        return json.loads(OVERLAY.read_text(encoding="utf-8")).get("tickers") or {}
    except (OSError, ValueError):
        return {}


def build():
    rows = {}
    for p in sorted(ONDEMAND.glob("*.json")) if ONDEMAND.exists() else []:
        rep = json.loads(p.read_text(encoding="utf-8"))
        rows[rep["ticker"]] = ({k: v for k, v in rep.items() if k not in ("tasks", "valuation", "ticker", "authority")}, rep)
    s = json.loads((paths.resolve("screener_data_dir") / "stocks.json").read_text(encoding="utf-8"))
    s = s if isinstance(s, list) else s.get("stocks", s)
    quoted = {r["symbol"]: r for r in s if isinstance(r, dict) and r.get("symbol")}
    on_record, before = {}, _last_published()

    def split_units(t):
        return on_record.setdefault(t, splits(t))
    qwen_site.quote_units(rows, quoted, split_units)
    for t, (row, rep) in rows.items():
        jump = share_jump(row, rep, (), before.get(t)) and share_jump(row, rep, split_units(t), before.get(t))          # the record is read only for a jump
        row["share_jump"] = rep["share_jump"] = jump
    mid, companies = market_middle(s)
    for row, rep in rows.values():
        ke, prob = value_meta(rep) if row.get("valued") else (None, None)
        low, untested = stress_of(row, mid) if row.get("valued") and row.get("price_at_publish") else (None, None)
        for d in (row, rep):
            d.update(stress_value=low, stress_missing=untested)
        v, why, a = verdict(row, ke, prob)
        held, offer = held_back(rep, (quoted.get(rep["ticker"]) or {}).get("marketCap"))
        if held:                                # no verdict where the value misleads (an offer, a separation, debt left out); the value and alpha stay
            v, why = "NO_CALL", held + (f" (on the value alone: {v}, {why})" if a is not None else "")
        for d in (row, rep):
            d.update(verdict=v, verdict_reason=why, alpha_pts=a, ke=ke, pending_offer=offer)
        dists = (rep.get("decided") or {}).get("distributions")
        chance, at = chance_of(row) if a is not None else (None, None)
        for d in (row, rep):                    # F2: shown beside the value; price_at_buy_chance is what news_watch sizes a move of the verdict by
            d.update(chance_above_price=chance, price_at_buy_chance=at, share_worth_nothing=sum(x["zero"] for x in dists) / len(dists) if dists else None)
        if row.get("tax_range"):
            for d in (row, rep):
                d["verdict_differs_at_alt_tax_rate"] = verdict_differs_at_alt_tax_rate(row, ke, prob, v)
        dd = rep.get("decided") or {}
        if dd.get("rate"):                                                    # B1: the rate's legs and the company's own beta, in the overlay row too
            row["rate"] = dd["rate"]
        band = verdicts_across_rate_band(row, dd.get("rate_band"), prob, v) if a is not None else None
        for d in (row, rep):
            d["rate_band_verdicts"] = band
            d["verdict_depends_on_rate"] = None if band is None else any(x != v for x in band.values())
    import news_watch                       # here, not at the top: news_watch imports this module
    warned, events = news_watch.warnings_log(), Q._jsonl(filing_queue_file())
    for row, rep in rows.values():           # news on the stock since its analysis (news_watch.for_site); the value itself reads filings only
        news, review = news_watch.for_site(rep, warned)
        review = review or expected_event(rep["ticker"], events)
        rep.update(news=news, under_review=review)
        row.update(news_count=len(news), under_review=review)
    REPORTS.mkdir(parents=True, exist_ok=True)
    for t, (_, rep) in rows.items():
        (REPORTS / f"{site_stem(t)}.json").write_text(json.dumps(rep, indent=1, sort_keys=True), encoding="utf-8")
    for p in REPORTS.glob("*.json"):            # written over, then the leftovers dropped: a reader never finds the folder empty
        if p.name not in {f"{site_stem(t)}.json" for t in rows}:
            p.unlink()
    counts = {k: sum(r["verdict"] == k for r, _ in rows.values()) for k in ("BUY", "WATCH", "AVOID", "NO_CALL")}
    listed, covered = fill_state(set(rows))
    ov = {"schema": SCHEMA, "generated_at": Q.now_z(), "model": GEM_MODEL, "effort": EFFORT, "count": len(rows),
          "valued_count": sum(bool(r["valued"]) for r, _ in rows.values()), "verdict_counts": counts,
          # the first fill is complete when every list name has a report (analysed, or refused and on retry): the screener's
          # Claude paper books then follow these verdicts (track_paper_portfolios.ai_verdicts; operator 2026-11-16)
          "list_names": listed, "list_covered": covered, "fill_complete": listed is not None and listed > 0 and covered == listed,
          "verdict_rule": f"Expected value = the low, middle and high values weighted 25/50/25; low and high are the 25th and 75th percentiles of the value over what "
                          f"happened to similar companies. BUY: its return over {H_YEARS} years is {BUY_ALPHA_PTS:g} points a year or more above the required return, "
                          f"in both runs, which lie within 20% of each other, the value is above the price in {BUY_CHANCE:.0%} or more of the similar cases, and it stays "
                          "above the price at the profit that companies with this record and this price went on to earn (qwen_c/value/stress.py). "
                          "WATCH: above zero. AVOID: zero or less. NO_CALL: not valued.",
          "note": "Gemini reading of SEC filings in the place of the local model; values per share from code using Gemini's "
                  "choices, where both seeds agree. Paper only, not investment advice.",
          "market_cheapness": {"middle": mid, "companies": companies},            # what "cheap" is measured against today (stress.middle; few companies: the table's own)
          "tickers": {t: overlay_row(r) for t, (r, _) in sorted(rows.items())}}
    OVERLAY.write_text(json.dumps(ov, indent=1, sort_keys=True), encoding="utf-8")
    print(f"built {len(rows)} names ({ov['valued_count']} valued) {counts}", flush=True)
    return ov


def _main_checkout():
    """The repository's main working tree: the publish lock is shared with qwen_site and the depth publisher there."""
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True,
                       text=True, check=True)
    return Path(r.stdout.strip()).parent


def on_hold(now=None):
    """The time until which nothing is published, or None: the one in publish_hold.txt (UTC, ISO), once it is still to come. It ends by itself, so a
    forgotten hold cannot keep the site old (operator 2026-12-25: a method change waits for their sign-off while the scheduled workers go on)."""
    p = SITE / "publish_hold.txt"
    until = p.read_text(encoding="utf-8").strip() if p.exists() else ""
    return until if until and _dt(until) > (now or datetime.now(timezone.utc)) else None


_publishing = False


@contextmanager
def one_publisher():
    """One process at a time, from the building of the site files to the push: on 2026-12-31 three workers built them at the same minute, one emptied the folder the others were writing,
    and two of them died; a copy taken at that moment would have put a site without some of its reports online."""
    global _publishing
    if _publishing:                             # publish_when_due holds it already
        yield
        return
    try:
        with sec_store.one_at_a_time(SITE / "publishing.lock", 30):
            _publishing = True
            try:
                yield
            finally:
                _publishing = False
    except TimeoutError as e:
        sys.exit(f"ABORT: {e}")


def publish(again=False):
    """The two site files to stock-screener main through the dedicated publish clone, under the shared publish lock. `again`: a commit even where nothing changed, for a site whose
    host refused the last updates (a refused one is never built later by itself)."""
    with one_publisher():
        _publish(again)


def _publish(again):
    if ov := build():
        tell_share_jumps(ov)
    if until := on_hold():
        log(f"not published: on hold until {until}")
        return
    repo = paths.resolve("screener_publish_repo")
    # no sign-in prompt: a push that waited on the credential helper's window outlived its timeout and held the worker (2026-11-21)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, timeout=120, env=env)  # noqa: E731
    if "stock-screener" not in g("remote", "get-url", "origin").stdout:
        sys.exit("ABORT: the publish clone's origin is not stock-screener")
    qwen_site.LOCK = _main_checkout() / "cache" / "screener_publish.lock"
    if not qwen_site._lock():
        sys.exit("ABORT: screener_publish.lock held")
    try:
        if g("fetch", "origin", "main").returncode:
            sys.exit("ABORT: fetch failed")
        # qwen_site leaves its own files pending in the clone between its publishes; they are its to commit, not ours
        if g("status", "--porcelain", "--", ":!public/data/qwen_overlay.json", ":!public/data/m3o_books.json",
             ":!public/data/qwen_reports", *(f":!{p}" for p in SITE_FILES)).stdout.strip():
            sys.exit("ABORT: the publish clone has unexpected local changes")
        if g("checkout", "-B", "main", "origin/main").returncode:
            sys.exit("ABORT: could not reset the publish clone to origin/main")
        data = repo / "public" / "data"
        shutil.copyfile(OVERLAY, data / "gemini_c_overlay.json")
        if (data / "gemini_c_reports").exists():
            shutil.rmtree(data / "gemini_c_reports")
        shutil.copytree(REPORTS, data / "gemini_c_reports")
        for f in [data / "gemini_c_overlay.json", *sorted((data / "gemini_c_reports").glob("*.json"))]:
            json.loads(f.read_text(encoding="utf-8"))
        if (a := g("add", "-A", *SITE_FILES)).returncode:      # a failed add stages nothing and would read as "unchanged"
            sys.exit(f"ABORT: git add failed: {(a.stderr or a.stdout).strip()[:300]}")
        if g("diff", "--cached", "--check").returncode:
            sys.exit("ABORT: conflict markers in staged content")
        if g("diff", "--cached", "--quiet").returncode == 0 and not again:
            print("gemini site files unchanged: nothing to push", flush=True)
            return
        if g("-c", "commit.gpgsign=false", "commit", *(["--allow-empty"] if again else []), "-m", "gemini analysis: site update").returncode:
            sys.exit("ABORT: commit failed")
        for _ in range(5):
            g("fetch", "origin", "main")
            if g("rebase", "origin/main").returncode:
                g("rebase", "--abort")
                sys.exit("ABORT: rebase conflict against origin/main")
            if g("push", "origin", "main").returncode == 0:
                (SITE / "published_at").touch()
                print("pushed gemini site files", g("rev-parse", "--short", "HEAD").stdout.strip(), flush=True)
                return
            time.sleep(4)
        sys.exit("ABORT: push failed after 5 attempts")
    finally:                                   # none of OUR files is left pending in the clone, whatever happened
        g("reset", "-q", "--", *SITE_FILES)
        g("checkout", "-q", "--", *SITE_FILES)
        g("clean", "-fdq", "--", *SITE_FILES)
        qwen_site.LOCK.unlink(missing_ok=True)


PUBLISH_GAP = timedelta(minutes=30)


def publish_when_due(at_once=False, again=False):
    """The worker's publish: what is marked due (SITE/publish_due), at most every PUBLISH_GAP. The site's host builds 100 updates a day; on 2026-12-30 one after every stock made 178, and
    those over the limit were refused, the day's prices among them. What is still due goes with the next stock or the next pass of the task (15 minutes). `at_once`: a stock the operator
    asked for, or before a long wait. `again`: see publish(). While updates are on hold nothing is built either: with a hold on, every worker built the whole list after every stock, one
    after the other, and that took longer than the stocks (2026-12-31)."""
    due, sent = SITE / "publish_due", SITE / "published_at"
    if again:
        due.touch()
    nothing_to_send = lambda: not due.exists() or on_hold() or (not at_once and sent.exists() and time.time() - sent.stat().st_mtime < PUBLISH_GAP.total_seconds())      # noqa: E731
    if nothing_to_send():
        return
    try:
        with one_publisher():
            if nothing_to_send():               # another worker sent it while this one waited
                return
            due.unlink()                        # before the build: a stock finished meanwhile marks it again
            publish(again)
        alerts.flag("publish", None)
        if on_hold():
            due.touch()
    except (SystemExit, subprocess.TimeoutExpired) as e:      # a git step that timed out is a failed publish, not a dead worker
        due.touch()
        log(f"publish failed: {e}")
        alerts.flag("publish", f"Website publishing fails ({str(e)[:120]}); the site shows older reports until it works.",
                    after=timedelta(hours=1))


def resting(now=None):
    """The names whose report was kept through an error less than RETRY_REFUSED_HOURS ago: not taken again before then (a stale-only worker took such a name at once, again and again)."""
    since = ((now or datetime.now(timezone.utc)) - timedelta(hours=RETRY_REFUSED_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    reps = (json.loads(p.read_text(encoding="utf-8")) for p in (ONDEMAND.glob("*.json") if ONDEMAND.exists() else []))
    return {d["ticker"] for d in reps if (d.get("retry") or {}).get("at", "") > since}


def last_analysed():
    """{ticker: newest Gemini analysis date}; a refusal counts as RETRY_REFUSED_HOURS old-age less (retried the next day)."""
    out = {}
    shift = timedelta(days=REFRESH_DAYS) - timedelta(hours=RETRY_REFUSED_HOURS)
    for p in ONDEMAND.glob("*.json") if ONDEMAND.exists() else []:
        d = json.loads(p.read_text(encoding="utf-8"))
        date = (d.get("reading") or {}).get("date") or d["date"]     # a reused reading keeps its own age (2026-12-17)
        if d.get("analysis") == "not run":
            date = (datetime.fromisoformat(date.replace("Z", "+00:00")) - shift).isoformat()
        elif (d.get("retry") or {}).get("at", "") > date:          # a report kept through a network error (refusal): retried as a refusal is
            date = (datetime.fromisoformat(d["retry"]["at"].replace("Z", "+00:00")) - shift).isoformat()
        out[d["ticker"]] = date
    return out


# The start of a no-value line whose cause was fixed, and when the fix went live (a later time would read a stock again and again until it passed): a report that carries it and is older than the fix is read again, once (its new report is newer).
FIXED_REFUSALS = {
    qwen_site.NO_VALUE["e0_not_positive"]: "2026-11-26T16:00:00Z",                               # inputs.base(defer_e0): asked why, valued where the cause does not recur
    "no valuation route yet for a company with no operating profit": "2026-11-26T14:48:00Z",       # thin_record
    qwen_site.NO_VALUE["decision_invalid"]: "2026-12-28T19:10:00Z",                              # decided_value.cash_left_out; 2026-11-26: the request no longer loses its task (decided_value.fitted)
    "no valuation route yet for " + qwen_site.NOT_BUILT_KIND["reit_or_real_estate"]: "2026-11-20T00:00:00Z",     # WO_NC9c: the real-estate route
    qwen_site.NO_VALUE["kd_out_of_band"]: "2026-12-28T19:10:00Z",                                # inputs.rate_kept
    "engine_defect": "2026-12-29T13:30:00Z",                                                     # interest_basis: a net interest line under 0 made the debt under 0
}


FB1_AT = "2026-12-18T08:00:00Z"              # FB1 went live: a financial report refused before it, whose record FB1 touches, is valued again


def fb1_touches(rep):
    """Whether FB1 can change a financial report valued on decided.fin.v1: its runs' filed record (the result.json of the report's own decision
    time, in any arm's m3q runs folder) shows an ROE of at least 1 in the last 3 years (decided_financial.touched_by_fb1). No run on disk: True,
    so a report whose record cannot be read is re-valued rather than kept."""
    for r in sorted((ROOT / "cache").glob(f"m3q*/runs/{rep['ticker']}_{runner.t_compact(decision_time(rep))}_*_decided_*/result.json")):
        rec = (json.loads(r.read_text(encoding="utf-8")).get("base") or {}).get("record") or {}
        if rec.get("roe"):
            return decided_financial.touched_by_fb1(rec)
    return True


EMPTY_FIGURE_AT = "2026-12-18T11:30:00Z"      # a since_base_year figure with a null value is read as none (decided_value.zero_events_as_none)


def refused_for_an_empty_figure(rep):
    """Whether a run of the report's own decision time ended on the since_base_year value check, which refused a figure given with a null
    value until EMPTY_FIGURE_AT."""
    for r in sorted((ROOT / "cache").glob(f"m3q*/runs/{rep['ticker']}_{runner.t_compact(decision_time(rep))}_*_decided_*/result.json")):
        last = ((json.loads(r.read_text(encoding="utf-8")).get("attempts") or [{}])[-1].get("problems")) or []
        if any(m.startswith("since_base_year.") and ".value must be a number above 0" in m for m in last):
            return True
    return False


def ask_again(drop=None):
    """The names in SITE/ask_again.json: reports whose forecast is asked again under the reader's present instructions, though the figures it was shown are the
    same (operator 2026-12-24: a change of the instructions is asked again of the names it concerns, not of all). ASK_AGAIN_ARM's --stale-only worker takes
    them and the other --stale-only workers leave them; `drop` takes one off, once that worker tried it."""
    p = SITE / "ask_again.json"
    names = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    if drop in names:
        names.remove(drop)
        p.write_text(json.dumps(names), encoding="utf-8")
    return set(names)


def method_stale():
    """Names whose report was valued by the decided method on a version that is no longer the current one (WO_NC10: a change of method re-values
    every name it touched through the worker, never by a hand-run batch), or was left without a value by a cause fixed since (FIXED_REFUSALS).
    Empty where the decided method is off."""
    if not decided():
        return set()
    current = {decided_value.DECIDED_VERSION, decided_financial.DECIDED_VERSION}
    out = set()
    for p in ONDEMAND.glob("*.json") if ONDEMAND.exists() else []:
        d = json.loads(p.read_text(encoding="utf-8"))
        v = (d.get("decided") or {}).get("version")
        if d.get("valued") and v is not None and v not in current:                    # v3.9 and fin.v3 touch every value (dividends, cash)
            out.add(d["ticker"])
        elif (not d.get("valued") and d.get("family") in decided_financial.FAMILIES and str(d.get("date") or "") < FB1_AT
              and str(d.get("no_value_reason") or "").startswith(qwen_site.NO_VALUE["decision_invalid"]) and fb1_touches(d)):
            out.add(d["ticker"])                  # FB1: a financial report refused by the old ROE bound, re-valued once
        elif (not d.get("valued") and str(d.get("date") or "") < EMPTY_FIGURE_AT
              and str(d.get("no_value_reason") or "").startswith(qwen_site.NO_VALUE["decision_invalid"]) and refused_for_an_empty_figure(d)):
            out.add(d["ticker"])                  # a report refused for a since_base_year figure with a null value, re-valued once
        elif not d.get("valued") and str(d.get("date") or "") < next((when for line, when in FIXED_REFUSALS.items() if str(d.get("no_value_reason") or "").startswith(line)), ""):
            out.add(d["ticker"])
    return out


def claim(t):
    """True when this process now holds name t (an exclusive file; a claim whose process is gone, or older than
    CLAIM_STALE_HOURS, is a dead worker's and is taken over)."""
    CLAIMS.mkdir(parents=True, exist_ok=True)
    p = CLAIMS / f"{t}.json"
    if p.exists():
        import formation_run as FR
        try:
            dead = not FR.pid_alive(int(json.loads(p.read_text(encoding="utf-8"))["pid"]), p.stat().st_mtime)
        except (ValueError, KeyError, OSError):
            dead = False
        if dead or time.time() - p.stat().st_mtime > CLAIM_STALE_HOURS * 3600:     # its worker is gone, or it is too old
            p.unlink(missing_ok=True)
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    os.write(fd, json.dumps({"arm": ARM, "pid": os.getpid(), "at": Q.now_z()}).encode())
    os.close(fd)
    return True


def queue_file():
    """qwen_ondemand's request queue, in the repository's main working tree (where the site and the Telegram bot write it)."""
    return _main_checkout() / "cache" / "site" / "queue.jsonl"


def published_buys():
    """The names the last built overlay gives BUY; empty where there is none to read."""
    try:
        tickers = json.loads(OVERLAY.read_text(encoding="utf-8"))["tickers"]
    except (OSError, ValueError, KeyError):
        return set()
    return {t for t, r in tickers.items() if r.get("verdict") == "BUY"}


def not_read():
    """The names only Door 3 lists (the strongest price rise): the AI does not read them again (operator 2026-12-28, "Then dont read it": of 15 with a verdict
    none was a BUY). Not left out: a published BUY, which the AI book holds, and a request. A list that cannot be read leaves nobody out."""
    try:
        return Q.door3_only() - published_buys()
    except Exception as e:  # noqa: BLE001  no verified screener run
        log(f"door 3 names unreadable: {type(e).__name__}: {str(e)[:120]}")
        return set()


def read_names():
    """The names the everyday work keeps current (new filings, the 30-day refresh): the list in its order without not_read(), then the published BUYs that are
    not on it. The AI book holds every BUY; until 2026-12-28 a held stock that had left the list, or never was on it, was read again only for a serious
    warning of the news watch, not for its new quarterly report (22 of 49)."""
    names, out = Q.list_names(), not_read()
    return [t for t in names if t not in out] + sorted(published_buys() - set(names) - set(Q.book_paths.operator_excluded()))


# no value for a reason that can end without a new filing: SEC's own data comes later, the reader answers anew, our own code or files are put right
MAY_PASS_AGAIN = ("base_year_not_latest_annual", "decision_invalid", "engine_defect", "request_too_long", "coe_unavailable")


def avoids_waiting(names):
    """The names among `names` (read more than REFRESH_DAYS ago) whose refresh waits until AVOID_DAYS. An AVOID, but not one whose price is at or under the middle
    of our value: the rating was made at a higher price, so it is due as before. And a name without a value (2026-12-30: 40 of the 58 on the list had a reason in
    the filed figures, which a new read of the same filings cannot change), but for MAY_PASS_AGAIN. Not one whose last read failed and is to be tried again. What
    cannot be read waits for nothing."""
    if not names or not OVERLAY.exists():
        return set()
    try:
        rows, prices = json.loads(OVERLAY.read_text(encoding="utf-8"))["tickers"], Q.screener_prices()
    except Exception as e:  # noqa: BLE001  no verified screener run
        log(f"AVOIDs unreadable: {type(e).__name__}: {str(e)[:120]}")
        return set()
    out = set()
    for t in names:
        r, price = rows.get(t) or {}, prices.get(t)
        dear = r.get("verdict") == "AVOID" and price is not None and r.get("value_base") is not None and price > r["value_base"]
        why = str(r.get("no_value_reason") or "")
        if dear or r.get("verdict") == "NO_CALL" and r.get("analysis") == "complete" and why and not why.startswith(tuple(qwen_site.NO_VALUE[k] for k in MAY_PASS_AGAIN)):
            if not json.loads((ONDEMAND / f"{t}.json").read_text(encoding="utf-8")).get("retry"):
                out.add(t)
    return out


def next_name():
    """(ticker, source, from_queue) claimed for this arm, or None: a queued request first (oldest first; from_queue True), then a name with
    a new filing (from_queue "filing", source its reason; an entry whose name was analysed since it was queued is dropped; the published BUYs' filings,
    then the BUYs left on an older method, then the other filings: the AI book trades on them and an allowance may not reach all), then the next
    due name of read_names (30 days old, an AVOID 90 days (avoids_waiting), or valued on a method version that is no longer current): gemini from the top of the list, any other arm from the bottom.
    STALE_ONLY: the method-stale names only (ASK_AGAIN_ARM: the ask_again names only), those published as BUY first; requests, filings and list refreshes are left to the other workers.
    The everyday worker takes the method-stale names only on the days they are its arm's (leaves_stale_names)."""
    if STALE_ONLY:
        names, stale = Q.list_names(), (ask_again() if ARM == ASK_AGAIN_ARM else method_stale() - ask_again()) - resting() - LEFT - (set() if NO_CALLS else not_read())
        due = [t for t in (names if ARM in TOP_ARMS else reversed(names)) if t in stale] + sorted(stale - set(names) - set(Q.book_paths.operator_excluded()))
        buys = published_buys()
        for t in sorted(due, key=lambda t: t not in buys):         # the AI book trades on the BUY names: their corrections first (2026-12-22)
            if claim(t):
                return t, "method_changed", False
        return None
    for q in Q._jsonl(queue_file()):
        if claim(q["ticker"]):
            return q["ticker"], q.get("source") or "web", True
    buys, stale = published_buys(), set() if leaves_stale_names() else method_stale() - resting() - not_read()
    for first in (True, False):
        for q in Q._jsonl(filing_queue_file()):
            if to_come(q) or (q["ticker"] in buys) != first:
                continue
            p = ONDEMAND / f"{q['ticker']}.json"
            if p.exists() and _dt(decision_time(json.loads(p.read_text(encoding="utf-8")))) > _dt(q["queued_at"]):
                drop_filing(q["ticker"], q["reason"])
            elif claim(q["ticker"]):
                return q["ticker"], q["reason"], "filing"
        for t in sorted(stale & buys) if first else ():
            if claim(t):
                return t, "method_changed", False
    cutoff = (datetime.now(timezone.utc) - timedelta(days=REFRESH_DAYS)).isoformat()
    seen = last_analysed()
    names = read_names()
    slow = (datetime.now(timezone.utc) - timedelta(days=AVOID_DAYS)).isoformat()
    waiting = avoids_waiting([t for t in names if slow <= seen.get(t, "") < cutoff])
    if ARM == "helium":                         # reading for Sonnet (FALLBACK): the 30-day refresh of a BUY waits for Sonnet, a BUY of Helium alone does not enter the limits book
        waiting |= published_buys()
    for t in names if ARM in TOP_ARMS else reversed(names):
        if t in stale and claim(t):
            return t, "method_changed", False
        if seen.get(t, "") < cutoff and t not in waiting and claim(t):
            return t, "list", False
    for t in sorted(stale - set(names) - set(Q.book_paths.operator_excluded())):      # a name read on request is re-valued too; the list's names first
        if claim(t):
            return t, "method_changed", False
    if ARM == "gemini" and list_refreshes_today() < -(-len(names) // REFRESH_DAYS):
        early = (datetime.now(timezone.utc) - timedelta(days=EARLY_MIN_DAYS)).isoformat()
        for t in sorted((t for t in names if seen.get(t, "") < early and t not in waiting), key=lambda t: seen[t]):
            if claim(t):
                return t, "list", False
    return None


def set_aside():
    """The stocks the wider search read in full and did not find worth more than their price (AVOID, or no value). Their news is not watched: about 30 stocks a week join, the morning's
    gather and check already take three hours for 412, and nobody waits for news on them. One that the screener lists later is read as a listed stock, and is watched."""
    return {t for t, r in _last_published().items() if r.get("source") == wide_search.SOURCE and r.get("verdict") in ("AVOID", "NO_CALL")}


def wide_name():
    """(ticker, source, from_queue) of the next stock of this week's wider search, claimed, or None."""
    return next(((x["ticker"], wide_search.SOURCE, False) for x in wide_search.progress(ONDEMAND)["to_come"] if claim(x["ticker"])), None)


def list_refreshes_today(now=None):
    """The list refreshes whose report was made today (UTC): due or early, every arm."""
    day = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    n = 0
    for p in ONDEMAND.glob("*.json") if ONDEMAND.exists() else []:
        d = json.loads(p.read_text(encoding="utf-8"))
        n += d.get("source") == "screener list refresh" and str(d.get("date") or "").startswith(day)
    return n


def filing_queue_file():
    """The filings' queue: beside the operators' queue and shared by the arms, in a file the Qwen worker never reads."""
    return queue_file().with_name(FILING_QUEUE)


def to_come(q):
    """Whether a queue row is a re-read set for a later day (enqueue_event)."""
    return q.get("source") == "event" and _dt(q["queued_at"]) > datetime.now(timezone.utc)


def drop_filing(t, reason=""):
    """Takes t's rows out of the filings' queue. One set for a later day stays, unless the read was of the filing that says the deal is done."""
    f, done = filing_queue_file(), f":{DEAL_DONE}:" in reason
    keep = [q for q in Q._jsonl(f) if q["ticker"] != t or (to_come(q) and not done)]
    tmp = f.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(q) + "\n" for q in keep), encoding="utf-8")
    os.replace(tmp, f)


def decision_time(rep):
    """When the filings a report read stopped: its packet's decision time (`based_on`), else the report's own date (older reports, refusals)."""
    return (rep.get("based_on") or {}).get("decision_time") or rep["date"]


def triggering_filing(subs, since, now, results=lambda row: False):
    """(form, accession) of the newest filing on a submissions list (bytes) that became effective after `since` and by `now` and re-values
    the name, or None: a 10-Q, 10-K, 20-F or 40-F; a 6-K that is an interim report (P._six_k_periodic), or one dated its own filing day whose
    text `results(row)` finds to be results (2026-12-29: 25 of 44 foreign filers date theirs so); an 8-K with item 2.02 (results) or
    2.01 (a purchase or sale of a business completed, 2026-12-26: its price leaves the value with the business in it). Effective
    is the packet's own rule (P.effective_at): a filing accepted before `since` but effective after it was left out of that packet. One
    not yet effective at `now` cannot be in a packet yet and is taken at the check after it is."""
    best = None
    for r in P._filing_rows(json.loads(subs)):
        if r["accepted"] is None or not since < r["effective"] <= now:
            continue
        f = r["form"]
        if best is not None and (r["effective"], r["accession"]) <= (best["effective"], best["accession"]):
            continue
        if f in P.PERIODIC_FORMS or (f == "6-K" and (P._six_k_periodic(r) or results(r))) or (f == "8-K" and (P._has_item_202(r["items"]) or "2.01" in (r["items"] or ""))):
            best = r
    if best is None:
        return None
    deal = best["form"] == "8-K" and not P._has_item_202(best["items"])
    return DEAL_DONE if deal else best["form"], best["accession"]


RESULTS_SEEN = "2026-12-28T19:10:00Z"        # packet builder v13 is live: a reading made since then had a foreign filer's newest results before it


def missed_results(rep, subs, now, get):
    """("6-K", accession) of the interim report (P.interim_row) a foreign filer's last reading did not have, else None: it had none, one of an earlier period, or
    a letter with no statements where the report has them. Before v13 a report dated its own filing day was cut to 4,000 characters or left out, and it is older
    than the reading, so triggering_filing does not see it (check70_foreign_results_missed.py, 2026-12-29). The reading's own packet says what it had: a
    valuation repeated on an old reading names the newest packet's filings."""
    d = reading_dir(rep)
    if d is None or ((rep.get("reading") or {}).get("date") or rep["date"]) >= RESULTS_SEEN:
        return None
    try:
        old = json.loads((d / "packet.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    annual = next((e for e in old["evidence"] if e.get("form") in ("20-F", "40-F") and e.get("accepted_raw")), None)
    row = annual and P.interim_row(old.get("cik"), P._filing_rows(json.loads(subs)), P.accepted_at(annual["accepted_raw"]), now, get, [], [])
    if not row:
        return None
    had = [e for e in old["evidence"] if e.get("kind") == "six_k_interim"]
    if had and (had[0].get("period") or "") >= row["report_date"]:
        kinds = P._statement_kinds("\n".join(e.get("text") or "" for e in had))
        if kinds >= 2 or P._statement_kinds(P.six_k_text(old["cik"], row, get)) < 2:
            return None
    return row["form"], row["accession"]


def enqueue_filing(t, form, accession):
    """Queues t for re-valuation (one entry per name, none where an operator request already waits); True when added."""
    f = filing_queue_file()
    if any(q["ticker"] == t and not to_come(q) for q in Q._jsonl(f) + Q._jsonl(queue_file())):
        return False
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ticker": t, "source": "new_filing", "reason": f"new_filing:{form}:{accession}", "queued_at": Q.now_z()}) + "\n")
    return True


def enqueue_event(t, day, what):
    """A re-read of t set for `day` (YYYY-MM-DD), by which an event the filings only announce is expected to be done (2026-12-26: a purchase that will
    change the debt and the business). Until it has been read the stock is under review on the site (expected_event), so the paper books do not enter it.
    An 8-K that says the deal is done brings the read forward (triggering_filing). True when added."""
    f = filing_queue_file()
    if any(q["ticker"] == t and q.get("source") == "event" for q in Q._jsonl(f)):
        return False
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ticker": t, "source": "event", "reason": f"event:{day}", "queued_at": f"{day}T12:00:00Z", "what": what, "set_at": Q.now_z()}) + "\n")
    return True


def expected_event(t, rows):
    """The under-review mark of a stock whose re-read after an expected event is still to be done, else None."""
    q = next((q for q in rows if q["ticker"] == t and q.get("source") == "event"), None)
    return None if q is None else {"since": q["set_at"][:10], "headline": q["what"], "why": f"{q['what']} It is read again by {q['reason'].split(':')[1]}.", "id": q["reason"]}


def _ciks(names):
    """{ticker: 10-digit CIK} from the screener's cik_map.json at the commit the packets use."""
    commit, _ = Q.verified_commit()
    blob = subprocess.run(["git", "-C", str(Q.book_paths.screener_repo()), "show", f"{commit}:{P.CIK_MAP_PATH}"], capture_output=True, check=True).stdout
    return {t: P._map_cik(blob, t) for t in names}


def check_filings(get=None, now=None, names=None, ciks=None):
    """Reads the SEC submissions list of every name of read_names that has a report (valued or refused) and queues each name with a filing newer
    than its report (triggering_filing) or with results its last reading missed (missed_results). `get(url)` defaults to sec_store online. Returns {checked, stale, queued, errors}; a name whose
    list cannot be read is an error, logged, never a reason to stop."""
    get = get or (lambda url: sec_store.get(url, online=True))
    now = now or datetime.now(timezone.utc)
    names = read_names() if names is None else names
    reps = {}
    for p in ONDEMAND.glob("*.json") if ONDEMAND.exists() else []:
        d = json.loads(p.read_text(encoding="utf-8"))
        reps[d["ticker"]] = d
    names = [t for t in names if t in reps]
    ciks = _ciks(names) if ciks is None else ciks
    out = {"checked": 0, "stale": 0, "queued": [], "errors": []}
    for t in names:
        try:
            if not ciks.get(t):
                raise ValueError("no CIK in cik_map.json")
            filings = get(f"https://data.sec.gov/submissions/CIK{ciks[t]}.json")
            hit = triggering_filing(filings, _dt(decision_time(reps[t])), now,
                                    results=lambda r, cik=ciks[t]: P.six_k_results_text(cik, r, get) is not None) or missed_results(reps[t], filings, now, get)
            out["checked"] += 1
        except Exception as e:  # noqa: BLE001
            out["errors"].append(t)
            log(f"check-filings {t}: {type(e).__name__}: {str(e)[:120]}")
            continue
        if hit:
            out["stale"] += 1
            if enqueue_filing(t, *hit):
                out["queued"].append(t)
                log(f"check-filings {t}: queued, new_filing:{hit[0]}:{hit[1]}")
    FILING_CHECK_STATE.parent.mkdir(parents=True, exist_ok=True)
    FILING_CHECK_STATE.write_text(json.dumps({"at": Q.now_z(), **{k: out[k] for k in ("checked", "stale", "queued", "errors")}}), encoding="utf-8")
    log(f"check-filings: {out['checked']} checked, {out['stale']} with a newer filing, {len(out['queued'])} newly queued, {len(out['errors'])} errors")
    return out


def maybe_check_filings():
    """The check before a name, at most every FILING_CHECK_MIN_HOURS; a failure is logged and the worker goes on."""
    try:
        if FILING_CHECK_STATE.exists():
            at = _dt(json.loads(FILING_CHECK_STATE.read_text(encoding="utf-8"))["at"])
            if datetime.now(timezone.utc) - at < timedelta(hours=FILING_CHECK_MIN_HOURS):
                return
        r = check_filings()
        bad = len(r["errors"]) >= max(3, r["checked"] // 10)
        alerts.flag("filing_check", f"Site worker: the SEC filing check could not read {len(r['errors'])} of {r['checked'] + len(r['errors'])} "
                    f"stocks; new filings are not queued for a re-read meanwhile." if bad else None, after=timedelta(hours=5))
    except Exception as e:  # noqa: BLE001
        log(f"check-filings failed: {type(e).__name__}: {str(e)[:160]}")
        alerts.flag("filing_check", f"Site worker: the SEC filing check fails ({type(e).__name__}: {str(e)[:120]}); new filings are not queued "
                    f"for a re-read meanwhile.", after=timedelta(hours=5))


def take_lock():
    import formation_run as FR
    if LOCK.exists():
        try:
            if FR.pid_alive(int(LOCK.read_text().strip()), LOCK.stat().st_mtime):
                return False
        except ValueError:
            pass
    SITE.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(str(os.getpid()))
    return True


def formation_hold():
    """True while a month-end formation read asks this worker to stand aside: cache/gemini_site/formation.hold holds the process id of
    tools/paper_books/formation_chain.py and that process is alive (a hold left by a dead process asks nothing)."""
    import formation_run as FR
    try:
        return FR.pid_alive(int((SITE / "formation.hold").read_text().strip()))
    except (OSError, ValueError):
        return False


def work(max_names, do_publish):
    decided()                                   # WO_NC7: an unknown VALUE_METHOD stops the worker before it claims a name
    if not take_lock():
        print("another worker holds the lock", flush=True)
        return 0
    home, lock = ARM, LOCK                      # the scheduled arm and its lock (a name may go to the FALLBACK arm; the lock stays this one)
    try:
        swap()
        looked = watch.hourly()                 # the other jobs' failures that their exit codes do not show (operator 2026-12-07)
        if do_publish and not formation_hold():
            publish_when_due(again=bool(looked and alerts.open_keys("site_build")))      # what the last pass left, and an update the host refused
        done, faults = 0, []
        while max_names is None or done < max_names:
            if formation_hold():
                log("standing aside for the formation read")
                break
            choose_arm(home)
            maybe_check_filings()
            before = {} if NO_CALLS else wait_for_quota(home, do_publish)   # before the name is claimed: a claim held through a long quota wait is taken over by another arm, and the name was then read twice (2026-11-18)
            if formation_hold():                    # asked while it waited for its allowance
                log("standing aside for the formation read")
                break
            if handed_over(home):
                log(f"the everyday work goes to {daily_arm()} from today")
                break
            swap()                                  # the arm chosen for this name reads it and is named in its records
            nxt = next_name() or (wide_name() if DAILY and wide_search.room(before, ARM in API_ARMS) else None)      # stocks new to us, once those we follow are up to date
            if nxt is None:
                log("nothing to analyse")
                break
            t, source, queued = nxt
            log(f"{t} start ({source}) | left: " + ", ".join(f"{k} {before[k][0]:.1%}" for k in FLOORS if k in before))
            try:
                st = analyze(t, source)
            except NeedsModel:
                (CLAIMS / f"{t}.json").unlink(missing_ok=True)
                LEFT.add(t)
                log(f"{t} left: it needs a model")
                continue
            except Exception as e:  # noqa: BLE001  one name's failure is logged and the worker moves on
                st = refusal(t, source, Q.now_z(), f"pipeline error: {type(e).__name__}: {str(e)[:160]}")
            if queued == "filing":
                drop_filing(t, source)
            elif queued:
                Q.QUEUE = queue_file()
                Q.pop(t)
            (CLAIMS / f"{t}.json").unlink(missing_ok=True)
            if st != "kept":                    # whichever worker took it: a name of ask_again() is asked anew by any (kept), so once is enough
                ask_again(drop=t)
            done += 1
            log(f"{t} {st}")
            if faulted(t, st, faults):
                log(f"stopped: {OWN_FAULTS} names in a row failed by a fault of our own")
                break
            if st == "ok":
                alerts.flag("sec_fetch", None)
                status = json.loads((ONDEMAND / f"{t}.json").read_text(encoding="utf-8")).get("analysis")
                alerts.flag("reader_calls", None if status == "complete" else
                            f"Site worker: the {ARM} reader's calls fail ({t}: analysis {status}); reports are published without the reading.",
                            after=timedelta(hours=2))
            if do_publish and st != "stopped":
                (SITE / "publish_due").touch()
                publish_when_due(at_once=queued is True)
        for name in faults if len(faults) < OWN_FAULTS else ():
            tell_defect(name)
        return 0
    finally:
        if lock.exists() and lock.read_text().strip() == str(os.getpid()):
            lock.unlink()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=sorted(ARMS) + ["daily"], default="gemini", help="daily: the everyday work's arm of today (DAILY_ARMS)")
    ap.add_argument("--value-method", choices=VALUE_METHODS, help="WO_NC7: the valuation method (default: the VALUE_METHOD environment variable, else menu)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    wk = sub.add_parser("work")
    wk.add_argument("--max-names", type=int)
    wk.add_argument("--no-publish", action="store_true")
    wk.add_argument("--stale-only", action="store_true", help="only names a method change left stale (STALE_ONLY)")
    wk.add_argument("--no-calls", action="store_true", help="with --stale-only: value the stored forecasts again and leave the names that need a model (NO_CALLS)")
    for c in ("build", "publish", "status", "meter", "check-filings"):
        sub.add_parser(c)
    ev = sub.add_parser("read-on", help="read a stock again on a later day, after an event its filings only announce (enqueue_event)")
    ev.add_argument("ticker"), ev.add_argument("day"), ev.add_argument("what")
    a = ap.parse_args()
    DAILY = a.arm == "daily"
    set_arm(daily_arm() if DAILY else a.arm)
    VALUE_METHOD = a.value_method or VALUE_METHOD
    if a.cmd == "work":
        STALE_ONLY, NO_CALLS = a.stale_only, a.stale_only and a.no_calls
        sys.exit(work(a.max_names, not a.no_publish))
    elif a.cmd == "build":
        with one_publisher():
            build()
    elif a.cmd == "publish":
        publish()
    elif a.cmd == "check-filings":
        r = check_filings()
        print(json.dumps(r, indent=1))
        sys.exit(1 if r["errors"] else 0)
    elif a.cmd == "read-on":
        print("queued" if enqueue_event(a.ticker, a.day, a.what) else "already waiting")
    elif a.cmd == "meter":
        print(json.dumps(meter(), indent=1))
    else:
        seen = last_analysed()
        print("analysed:", len(seen), "| claimed:", len(list(CLAIMS.glob("*.json"))) if CLAIMS.exists() else 0,
              "| lock:", LOCK.read_text().strip() if LOCK.exists() else None)
