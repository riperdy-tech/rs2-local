"""alerts.py - a failure that takes a part of the system out of use is told on Telegram, not only logged (operator 2026-12-07: "in future,
you must flag in telegram", after the Claude sign-in expired on 12-05 and the site worker only logged it for two days).

flag(key, problem): the caller says, each time it looks, whether the part named `key` works (problem None) or not (a sentence saying what
is out of use and why). A problem that has lasted `after` is told once, again every `every` while it lasts, and its end is told once. One
transient error is not an alert: give it an `after`. The state is cache/gemini_site/alerts.json of this checkout; the daily status
(daily_report.py) lists every open problem under Systems. Nothing here stops, retries or changes the part itself.

Callers: the site worker (gemini_ondemand: quota meters, publish, SEC fetches, reader calls, the filing check), the news watch's morning
(news_watch.morning), and the hourly look at the other jobs (watch.py)."""
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "cache" / "gemini_site" / "alerts.json"


def _main_checkout():
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True,
                       check=True)
    return Path(r.stdout.strip()).parent


def notify_telegram(text):
    """The operations bot of the repository's main working tree (ops.notify_telegram: best effort, False when it is not set up)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("rs2_ops", _main_checkout() / "ops.py")
    ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ops)
    return ops.notify_telegram(text)


def _read():
    try:
        return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    except ValueError:
        return {}


def flag(key, problem, after=timedelta(0), every=timedelta(hours=24), now=None, notify=None):
    """Records whether `key` works and tells Telegram as the module says. Returns the text sent (or tried), else None."""
    now = now or datetime.now(timezone.utc)
    st = _read()
    row, text = st.get(key), None
    if problem is None:
        if row is None:
            return None
        if row.get("told"):
            text = f"✅ Works again: {row['problem']}"
        st.pop(key)
    else:
        row = {**(row or {"since": now.isoformat(timespec="seconds"), "told": None}), "problem": problem, "after_s": after.total_seconds()}
        since = datetime.fromisoformat(row["since"])
        if now - since >= after and (row["told"] is None or now - datetime.fromisoformat(row["told"]) >= every):
            text = f"⚠ {problem} (since {since.astimezone():%m-%d %H:%M})"
        st[key] = row
    sent = bool(text) and (notify or notify_telegram)(text)
    if sent and problem is not None:
        row["told"] = now.isoformat(timespec="seconds")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")
    return text


def drop(key):
    """Ends `key` without a message, once its problem has been told; one not told yet (Telegram was down) is tried again."""
    st = _read()
    if (st.get(key) or {}).get("told"):
        st.pop(key)
        STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")
    elif key in st:
        flag(key, st[key]["problem"])


def open_keys(prefix):
    """The keys with a recorded problem that start with `prefix` (a caller that looks at a set of findings ends the ones no longer found)."""
    return [k for k in _read() if k.startswith(prefix)]


def open_problems(now=None, skip=()):
    """[(since, problem)] of the problems that have lasted their `after`, oldest first, keys starting with a `skip` prefix left out: what the
    daily status lists."""
    now = now or datetime.now(timezone.utc)
    rows = [r for k, r in _read().items() if not k.startswith(tuple(skip))
            and now - datetime.fromisoformat(r["since"]) >= timedelta(seconds=r.get("after_s", 0))]
    return sorted((r["since"], r["problem"]) for r in rows)
