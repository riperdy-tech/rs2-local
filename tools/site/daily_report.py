"""daily_report.py - one Telegram status message a day (operator, 2026-11-28; layout 2026-12-07): did every job run, what the morning's news
check found, what was re-read, how much of the cloud readers' allowances is left, how the AI book stands, what it bought and sold.

  python tools/site/daily_report.py send      the day's message (task RS2-Daily-Report, 14:00 local, after the site's post-close run)
  python tools/site/daily_report.py show      the same text printed, nothing sent, nothing recorded

SYSTEMS. Every scheduled task of this workspace that is not disabled (names RS2-... and MRI-...) is read from the Windows scheduler: a last
run that ended in an error and a next run that is overdue are problems. A task that ends well may still have done nothing, so three results
are checked as well: the news watch's log has today's gather and act lines, the site worker's log has a line in the last hour, and on the
days after a US session (Tuesday to Saturday here) the site's paper ledgers were written today after noon. Problems lead the message. This
message cannot be sent when the computer is off: its absence is then the alert.

NEWS. From the news watch's own record of the morning (operator 2026-12-07: the old morning message was "VERY long and unnecessarily
long"; it now alerts only on a serious warning on a held stock): the counts of today's check line, which reader read the stock-days (the
day's check files), and the serious warnings of the last 24 hours, at most NEWS_SHOWN, held stocks first. Every warning is on the site.

RE-READS. From the live site's analyst overlay (the publish clone's origin/main, fetched and read, never checked out): the reports made in
the last 24 hours by why they were made, the stocks waiting in the worker's queues, and the stocks whose label differs from the overlay
published 24 hours earlier.

QUOTA. The fraction left of the Gemini and Claude allowances, from each account's own usage report (gemini_ondemand.meter, no tokens).

RUNNERS. Operator 2026-12-23: "Always update telegram message to show active runners for each task, and if not enabled, put 'no runners'". One line
for each kind of AI work with the model that does it now, from the tasks that are enabled and the settings those jobs read.

AI BOOK. Read from the live site's paper_ledgers.json (same clone): the ledger `ai_book` of stock-screener's
track_paper_portfolios.py, which is the only owner of the book. Its value is an index (100 at the start), so profit and loss are per cent.
Beside it stand the lines the operator reads it against (2026-11-27): 60/40, QQQ, SPY, IWM, DRAM, SOXL, over the same sessions, in a
fixed-width table. 60/40 is 60% SPY and 40% AGG set back at every close, the same arithmetic as the site's lib/desk/nav.ts. The trades of
the newest session are named. A session already reported is not reported twice. Nothing here trades, and nothing here is advice.

The message is sent with Telegram's HTML mode (the table in <pre>); if that send fails, the same text goes again as plain text."""
import collections
import html
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import alerts  # noqa: E402
import gemini_ondemand as G  # noqa: E402
import news_watch  # noqa: E402
import paths  # noqa: E402

OWN_TASK = "RS2-Daily-Report"
TASK_PREFIXES = ("RS2-", "MRI-")
OK_RESULTS = {0, 267009, 267011}          # ended well; still running; never run yet
OVERDUE = timedelta(minutes=15)
WORKER_QUIET = timedelta(minutes=60)      # the worker's task starts every 15 minutes and logs each pass
LEDGER = "public/data/paper_ledgers.json"
OVERLAY = "public/data/gemini_c_overlay.json"
PRICES = "public/data/prices.json"
BOOK = "ai_book"
LINES = ("60/40", "QQQ", "SPY", "IWM", "DRAM", "SOXL")
NAMES_SHOWN = 40
NEWS_SHOWN = 3                            # serious warnings named in the message; the rest are counted
CHANGES_SHOWN = 8                         # label changes named; the rest are counted
FAIR_PCT = 15                             # the site's band for "Fairly valued" (lib/desk/yardstick.ts FAIR_PCT)
DAY = timedelta(hours=24)
STATE = G.SITE / "daily_report.json"
CHECK_LINE = re.compile(r" check: (\d+) stock-days checked, (\d+) warnings \((\d+) serious\)")
GATHER_LINE = re.compile(r" gather (\d{4}-\d\d-\d\d):")
REPRICED = "repriced"          # the worker's own round after a change of method: the stored reading is valued again, nobody asked for it and as a rule nothing is read
KINDS = (("new filing", "filing"), ("news warning", "news"), ("screener list refresh", "refresh"), ("wider search", "new stock"), ("on request (method_changed)", REPRICED))


# ---------------------------------------------------------------- systems

def scheduled_tasks():
    """[{name, state, last, result, next}] of the workspace's tasks that are not disabled; times are local ISO strings or None."""
    ps = ("Get-ScheduledTask | Where-Object { $_.State -ne 'Disabled' } | ForEach-Object { $i = $_ | Get-ScheduledTaskInfo; "
          "[pscustomobject]@{ name = $_.TaskName; state = [string]$_.State; result = $i.LastTaskResult; "
          "last = $(if ($i.LastRunTime) { $i.LastRunTime.ToString('s') }); next = $(if ($i.NextRunTime) { $i.NextRunTime.ToString('s') }) } } "
          "| ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=120, check=True).stdout
    rows = json.loads(out) if out.strip() else []
    rows = [rows] if isinstance(rows, dict) else rows
    return [r for r in rows if r["name"].startswith(TASK_PREFIXES) and r["name"] != OWN_TASK]


def task_problems(tasks, now):
    """One line for each task whose last run ended in an error or whose next run is overdue. A task that is running is neither."""
    out = []
    for t in sorted(tasks, key=lambda t: t["name"]):
        if t["state"] == "Running":
            continue
        if t["result"] not in OK_RESULTS:
            out.append(f"{t['name']}: last run ({t['last']}) ended with error code {t['result']}")
        elif t["next"] and datetime.fromisoformat(t["next"]) < now.replace(tzinfo=None) - OVERDUE:
            out.append(f"{t['name']}: did not start at {t['next']}")
    return out


ARM_NAMES = {"gemini": "Gemini", "sonnet": "Sonnet", "sonnet_medium": "Sonnet 5.6 (medium)", "glm": "GLM", "helium": "Gemini Helium", "haiku": "Haiku", "opus": "Opus"}
DAILY_TASK, NO_RUNNERS = "RS2-Daily-Site", "no runners"
STALE_TASKS = {"RS2-GLM-Site": "glm", "RS2-Helium-Site": "helium", "RS2-Haiku-Site": "haiku"}          # launchers with --stale-only
FULL_TASKS = {"RS2-Gemini-Site": "gemini", "RS2-Sonnet-Site": "sonnet", "RS2-Opus-Site": "opus"}


def stale_waiting():
    """How many reports wait for a re-review after a method change (gemini_ondemand.method_stale, under the method the workers value with)."""
    cur = G.VALUE_METHOD
    try:
        G.VALUE_METHOD = "decided"
        return len(G.method_stale())
    finally:
        G.VALUE_METHOD = cur


def runner_lines(tasks, now, env, waiting=0):
    """The RUNNERS section. `tasks` as scheduled_tasks gives them (the disabled ones are not in it; None: not read); `env` the settings of the jobs;
    `waiting` the reports that wait for a re-review, said where no runner takes them (the everyday one leaves them to GLM, operator 2026-12-23)."""
    if tasks is None:
        return ["\U0001F916 Runners: the Windows scheduler could not be read"]
    on, today = {t["name"] for t in tasks}, now.date().isoformat()
    daily = [ARM_NAMES[a] for t, a in FULL_TASKS.items() if t in on]
    shared = bool(daily)                                        # a full worker re-reviews too; the everyday one on its arm's days (stale_arm)
    if DAILY_TASK in on:
        arm = G.daily_arm(today)
        shared = shared or arm == G.stale_arm(today)
        last = dict(G.DAILY_ARMS)[arm]
        after = G.daily_arm((datetime.fromisoformat(last) + timedelta(days=1)).date().isoformat()) if last else None
        spent = G.FALLBACK.get(arm)                             # who reads while the arm's allowance is spent
        daily.insert(0, ARM_NAMES[arm] + (f" (until {last[5:]}, then {ARM_NAMES[after]})" if last else "") + (f", {ARM_NAMES[spent]} while its allowance is spent" if spent else ""))
    stale = [ARM_NAMES[a] for t, a in STALE_TASKS.items() if t in on]
    cloud = env.get("NEWS_CLOUD", "").strip().lower()
    news = "Qwen (local)" + {"off": "", "sonnet": ", then Sonnet", "gemini": ", then Gemini"}.get(cloud, ", then Gemini or Sonnet")
    macro = {"sonnet": "Sonnet", "off": NO_RUNNERS}.get(env.get("MRI_DAILY_READ", "").strip().lower(), "Gemini or Sonnet")
    rows = (("Stock updates (new filings, news, 30-day refresh (AVOID 90), requests, new stocks)", ", ".join(daily)),
            ("Re-review after a method change", ", ".join(stale) or ("with the stock updates" if shared else f"{NO_RUNNERS} ({waiting} waiting for GLM)" if waiting else "")),
            ("Morning news check", news if "RS2-News-Watch" in on else ""),
            ("Macro daily read", macro if "MRI-Local-Daily" in on else ""))
    return ["\U0001F916 Runners"] + [f"   • {what}: {who or NO_RUNNERS}" for what, who in rows]


def _stamps(path, since):
    """The log's lines stamped at or after `since` (lines start with a local ISO time)."""
    if not path.exists():
        return []
    return [line for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line[:19] >= since]


def result_problems(now, news_log, worker_log, ledger_written):
    """The three results a task's exit code does not show. `ledger_written`: the ledgers' last_updated (UTC ISO), or None when not read."""
    out, day = [], now.strftime("%Y-%m-%d")
    today = _stamps(news_log, day)
    if not any(" gather " in line for line in today) or not any(" act: " in line for line in today):
        out.append("news watch: today's log has no gather and act lines")
    if not _stamps(worker_log, (now - WORKER_QUIET).strftime("%Y-%m-%dT%H:%M:%S")):
        out.append("site worker: no log line in the last hour")
    if ledger_written is None:
        out.append("site: the paper ledgers could not be read")
    elif now.weekday() in (1, 2, 3, 4, 5):                      # Tuesday to Saturday here: the day after a US weekday
        noon = now.replace(hour=12, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        if datetime.fromisoformat(ledger_written.replace("Z", "+00:00")) < noon:
            out.append(f"site: the paper ledgers were not written after today's close run (last {ledger_written})")
    return out


# ---------------------------------------------------------------- news

def _utc(now):
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _reader_name(reader):
    return reader.split(":", 1)[1].split(":")[0] if reader.startswith("ollama:") else reader


def news_lines(now, news_log, warnings, checks, mine):
    """The news part: today's check counts, who read, the serious warnings of the last 24 hours (held first) and held stocks' large moves.
    `warnings` the news watch's log rows, `checks` its check directory, `mine` the held stocks."""
    today = _stamps(news_log, now.strftime("%Y-%m-%d"))
    counts = [m for m in (CHECK_LINE.search(x) for x in today) if m]
    if not counts:
        return ["\U0001F4F0 News: no check ran today"]
    n, w, s = counts[-1].groups()
    out = [f"\U0001F4F0 News: {n} stocks checked · {w} warnings · {s} serious"]
    gathered = [m.group(1) for m in (GATHER_LINE.search(x) for x in today) if m]
    files = [json.loads(p.read_text(encoding="utf-8")) for p in (checks / gathered[-1]).glob("*.json")] if gathered else []
    if files:
        local = collections.Counter(_reader_name(f["first_read"]["reader"]) if f.get("first_read") else _reader_name(f["reader"])
                                    for f in files if f.get("first_read") or f["reader"].startswith("ollama:"))
        cloud = collections.Counter(f["reader"] for f in files if not f.get("first_read") and not f["reader"].startswith("ollama:"))
        sized = sum(1 for f in files if f.get("first_read"))
        parts = [f"{k} {v}" for k, v in local.most_common()] + [f"{k} {v}" for k, v in cloud.most_common()]
        out.append("   Reader: " + " · ".join(parts) + (f" (cloud re-sized {sized})" if sized else ""))
    since = _utc(now - DAY)
    order = {"worse": 0, "unclear": 1, "better": 2}
    serious = sorted((x for x in warnings if x["at"] >= since and news_watch.graded_serious(x)),
                     key=lambda x: (x["ticker"] not in mine, order.get(x["direction"], 3), x["ticker"]))
    first = {}
    for x in serious:
        first.setdefault(x["ticker"], x)
    for t, x in list(first.items())[:NEWS_SHOWN]:
        out.append(f"   ⚠ {'HELD ' if t in mine else ''}{t}: {x['headline'][:80]}")
    if len(first) > NEWS_SHOWN:
        out.append(f"   and {len(first) - NEWS_SHOWN} more stocks (on the site)")
    moves = sorted({x["ticker"] for x in warnings if x["at"] >= since and x.get("kind") == "price_move" and x["ticker"] in mine})
    if moves:
        out.append("   Held large moves: " + ", ".join(moves))
    return out


# ---------------------------------------------------------------- re-reads

def _kind(source):
    return next((k for prefix, k in KINDS if str(source or "").startswith(prefix)), "request")


def label(row, price):
    """The label the site shows for an overlay row at `price` (operator 2026-12-29: the message uses the site's words): the rule of the site's
    `valueLabel` (lib/desk/yardstick.ts), so the two change together. Without a price the price of the valuation is used."""
    v, p = row.get("value_base"), price if price is not None else row.get("price_at_publish")
    if row.get("verdict") == "NO_CALL" or not row.get("valued") or v is None or not p:
        return "Not valued"
    pct = math.floor((v / p - 1) * 100 + 0.5)                         # halves go up, as in the site's Math.round
    if pct > FAIR_PCT:
        return "Significantly undervalued" if row.get("verdict") == "BUY" else "Undervalued"
    return "Fairly valued" if pct >= -FAIR_PCT else "Overvalued"


def reread_lines(now, ov_now, ov_before, waiting, prices=None):
    """The re-reads part. `ov_now`/`ov_before`: the overlay's tickers now and 24 hours ago (None: not read); `waiting`: the queues' rows;
    `prices`: the site's prices ({ticker: [price, its own older date]}). Both days are labelled at the price of today, so only a new valuation makes a change."""
    if ov_now is None:
        return ["\U0001F501 Re-reads: the site's overlay could not be read"]
    since = _utc(now - DAY)
    done = collections.Counter(_kind(v.get("source")) for v in ov_now.values() if isinstance(v, dict) and str(v.get("date") or "") >= since)
    repriced = done.pop(REPRICED, 0)
    n = sum(done.values())
    out = [f"\U0001F501 Re-reads (24 h): {n} done" + (": " + " · ".join(f"{done[k]} {k}" for _, k in KINDS + (("", "request"),) if done[k])
                                                    if n else "")]
    if repriced:
        out.append(f"   Priced again after a change of method, as a rule without a new read: {repriced}")
    wait = collections.Counter({"news": "news", "new_filing": "filing", "event": "set for a later day"}.get(q.get("source"), "request") for q in waiting)
    out.append(f"   Waiting: {len(waiting)}" + (" (" + " · ".join(f"{wait[k]} {k}" for k in ("filing", "news", "request", "set for a later day") if wait[k]) + ")"
                                                 if waiting else ""))
    if ov_before is None:
        out.append("   Label changes: the overlay of 24 hours ago could not be read")
        return out
    both = [(t, *(label(ov[t], ((prices or {}).get(t) or [None])[0]) for ov in (ov_before, ov_now))) for t in sorted(ov_now)
            if isinstance(ov_now[t], dict) and isinstance(ov_before.get(t), dict)]
    changes = [f"{t} {a} → {b}" for t, a, b in both if a != b]
    out.append("   Label changes: " + (", ".join(changes[:CHANGES_SHOWN]) + (f" and {len(changes) - CHANGES_SHOWN} more"
                                                                                    if len(changes) > CHANGES_SHOWN else "") if changes else "none"))
    return out


def wide_lines(ondemand=None):
    """How far the week's stocks of the wider search are (wide_search); [] where there is no list."""
    p = {k: len(v) for k, v in G.wide_search.progress(ondemand or G.ONDEMAND).items()}
    n = sum(p.values())
    return [f"   New stocks this week: {n} · {p['read']} read in full · {p['stopped']} dropped at a short check · {p['to_come']} to come" + (f" · {p['failed']} failed" if p["failed"] else "")] if n else []


def waiting_rows():
    """The rows of the worker's two queues: the operators' requests and the filings' queue (news re-reads and new filings)."""
    return news_watch.Q._jsonl(G.queue_file()) + news_watch.Q._jsonl(G.filing_queue_file())


def upc_lines(names):
    """The problem line for upc_names: listed every day while any name carries the flag."""
    return [f"Up-C share classes unresolved, value per share may be overstated (build the minority-share split): {', '.join(names)}"] if names else []


def stopped_lines(names):
    """The problem line for stopped_names: listed every day while any report says its shares stopped trading."""
    return [f"Stopped trading (taken private, delisted or halted), not valued; take off the screener list: {', '.join(names)}"] if names else []


def stopped_names(ondemand=None):
    """The names whose current report was refused because the shares stopped trading (gemini_ondemand.stopped_trading)."""
    d = ondemand or G.ONDEMAND
    out = []
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            rep = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue                                                  # a report being written: read again tomorrow
        if str(rep.get("no_value_reason") or "").startswith(G.qwen_site.NO_VALUE["stopped_trading"]):
            out.append(rep.get("ticker") or p.stem)
    return out


def upc_names(ondemand=None):
    """The names whose current report carries the flag upc_share_classes_unresolved (outside review 2026-12-20): an Up-C whose whole-company
    earnings are divided by one class of shares; the cue to build the read's split of the minority share against that filing."""
    d = ondemand or G.ONDEMAND
    out = []
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            rep = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue                                                  # a report being written: read again tomorrow
        if any("upc_share_classes_unresolved" in fl for fl in (rep.get("decided") or {}).get("flags") or []):
            out.append(rep.get("ticker") or p.stem)
    return out


# ---------------------------------------------------------------- quota

def read_quota():
    """({bucket id: (fraction left, reset)}, {account: why it was not read}) of both accounts. The arm is restored."""
    out, why, cur = {}, {}, G.ARM
    for name, arm in (("Gemini", "gemini"), ("Claude", "sonnet")):
        try:
            G.set_arm(arm)
            out.update(G.meter())
        except Exception as e:  # noqa: BLE001  said in the message
            why[name] = str(e)[:100] or type(e).__name__
    G.set_arm(cur)
    return out, why


def _resets(m, k, always):
    """' (resets MM-DD HH:MM)' in Korea time (operator 2026-12-08: the refresh dates were missing), or ''. The five-hour window's only when
    some of it is used."""
    from zoneinfo import ZoneInfo
    at = m.get(k, (None, None))[1]
    if not at or at.startswith("1970") or not (always or m[k][0] < 1):
        return ""
    return f" (resets {datetime.fromisoformat(at.replace('Z', '+00:00')).astimezone(ZoneInfo('Asia/Seoul')):%m-%d %H:%M})"


def quota_lines(m, why=None):
    f = lambda k: f"{m[k][0] * 100:.0f}%" if k in m else "n/a"  # noqa: E731
    line = lambda name, key: (f"   ⚠ {name}: not read ({why[name]})" if name in (why or {})  # noqa: E731
                              else f"   {name}  week {f(key + '-weekly')}{_resets(m, key + '-weekly', True)}"
                                   f" · 5 h {f(key + '-5h')}{_resets(m, key + '-5h', False)}")
    return ["\U0001F50B Quota left", line("Gemini", "gemini"), line("Claude", "claude")]


# ---------------------------------------------------------------- the book

def read_publish(path, before=None):
    """A file of the live site (the publish clone's origin/main, fetched; its working files are not touched), as of `before` (a UTC time)
    when given, or None."""
    repo = paths.resolve("screener_publish_repo")
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, timeout=120)  # noqa: E731
    try:
        rev = "origin/main"
        if before is None:
            g("fetch", "origin", "main")
        else:
            rev = g("rev-list", "-1", f"--before={before}", "origin/main", "--", path).stdout.decode().strip()
            if not rev:
                return None
        return json.loads(g("show", f"{rev}:{path}").stdout.decode("utf-8"))
    except Exception:  # noqa: BLE001  the report says it could not be read
        return None


def sixty_forty(rows):
    """{date: value}: 60% SPY and 40% AGG set back at every close, 100 at the first day both have a close; a day missing either is skipped
    (as lib/desk/nav.ts sixtyForty in stock-screener)."""
    out, prev, value = {}, None, 100.0
    for r in rows:
        spy, agg = (r.get("benches") or {}).get("SPY"), (r.get("benches") or {}).get("AGG")
        if spy is None or agg is None:
            continue
        if prev:
            value *= 1 + 0.6 * (spy / prev[0] - 1) + 0.4 * (agg / prev[1] - 1)
        prev = (spy, agg)
        out[r["date"]] = value
    return out


def _pct(a, b):
    return None if a is None or b is None or b == 0 else (a / b - 1) * 100


def _f(x, places=2):
    return "n/a" if x is None else f"{x:+.{places}f}%"


class Pre(str):
    """A block of the message sent fixed-width (<pre>)."""


def book_lines(book, last_reported=None):
    """(parts, session): the AI book's part of the message; a Pre part is the table. session is the newest session's date, None when the
    book has no row yet."""
    nav = [r for r in (book or {}).get("nav_series") or [] if r.get("nav") is not None]
    if not nav:
        return ["\U0001F4BC AI book: no row yet (it starts at the first close run after it was added)"], None
    first, last, prev = nav[0], nav[-1], (nav[-2] if len(nav) > 1 else None)
    session = last["date"]
    if session == last_reported:
        return [f"\U0001F4BC AI book: no new session since {session[5:]} · value {last['nav']:.2f} "
                f"({_f(_pct(last['nav'], 100.0))} since {first['date'][5:]})"], session
    hold = (book.get("state") or {}).get("holdings") or {}
    cash = (book.get("state") or {}).get("cash")
    mix = sixty_forty(nav)
    rows = [f"{'':<8}{'Day':>8}{'Since ' + first['date'][5:]:>13}",
            f"{'AI book':<8}{_f(_pct(last['nav'], prev['nav']) if prev else None):>8}{_f(_pct(last['nav'], 100.0)):>13}"]
    for name in LINES:
        v = (lambda r: mix.get(r["date"])) if name == "60/40" else (lambda r: (r.get("benches") or {}).get(name))
        rows.append(f"{name:<8}{_f(_pct(v(last), v(prev)) if prev else None):>8}{_f(_pct(v(last), v(first))):>13}")
    out = [f"\U0001F4BC AI book · session {session[5:]} (day {len(nav)})", Pre("\n".join(rows)),
           f"{len(hold)} stocks" + ("" if cash is None else f" · cash {cash / last['nav'] * 100:.1f}%")]
    trades = [t for t in book.get("trades") or [] if t.get("date") == session]
    for side, word in (("buy", "\U0001F7E2 Bought"), ("sell", "\U0001F534 Sold")):
        names = sorted(t["ticker"] for t in trades if t.get("side") == side)
        more = f" and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
        out.append(f"{word}: " + (", ".join(names[:NAMES_SHOWN]) + more if names else "none"))
    marks = book.get("last_marks") or {}
    moves = sorted(((_pct(marks.get(t), h.get("entry_price")), t) for t, h in hold.items() if _pct(marks.get(t), h.get("entry_price")) is not None))
    if len(moves) >= 6 and any(m for m, _ in moves):
        out.append("▲ Best: " + " · ".join(f"{t} {_f(m, 1)}" for m, t in reversed(moves[-3:])))
        out.append("▼ Worst: " + " · ".join(f"{t} {_f(m, 1)}" for m, t in moves[:3]))
    return out, session


# ---------------------------------------------------------------- the message

def compose(now, tasks, ledgers, last_reported=None, news_log=None, worker_log=None, news=(), rereads=(), quota=(), more_problems=(), runners=()):
    """(parts, session): the message as lines and Pre blocks, the sections in order, a blank line between. `tasks` None: the scheduler could
    not be read, which is itself a problem. `runners`, `news`, `rereads`, `quota`: their sections' lines, built by the caller. `more_problems`: lines the
    caller found (a quota meter that cannot be read: that reader is out of use, operator 2026-12-07 "you must flag in telegram")."""
    problems = ["the Windows scheduler could not be read"] if tasks is None else task_problems(tasks, now)
    problems += result_problems(now, news_log or news_watch.NEWS / "log", worker_log or G.LOG, (ledgers or {}).get("last_updated"))
    problems += list(more_problems)
    head = [f"\U0001F4CA Daily status · {now.strftime('%a %m-%d %H:%M')}"]
    if problems:
        head += [f"⚠️ Systems: {len(problems)} problem{'s' if len(problems) > 1 else ''}"] + [f"   • {p}" for p in problems]
    else:
        head.append(f"✅ Systems: all {len(tasks)} jobs ran · news, site worker and close run checked")
    book, session = book_lines(((ledgers or {}).get("ledgers") or {}).get(BOOK), last_reported)
    parts = []
    for section in (head, list(runners), list(news), list(rereads), list(quota), book):
        if section:
            parts += ([""] if parts else []) + section
    return parts, session


def render(parts, as_html):
    """The text to send: HTML (escaped, the table in <pre>) or plain."""
    if as_html:
        return "\n".join(f"<pre>{html.escape(p, quote=False)}</pre>" if isinstance(p, Pre) else html.escape(p, quote=False) for p in parts)
    return "\n".join(parts)


def main(send):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # the task's output file and a Windows console are not UTF-8 by default
    now = datetime.now().astimezone()
    try:
        tasks = scheduled_tasks()
    except Exception:  # noqa: BLE001  said in the message
        tasks = None
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    ledgers = read_publish(LEDGER)
    ov_now, ov_before = read_publish(OVERLAY), read_publish(OVERLAY, before=_utc(now - DAY))
    try:
        waiting = waiting_rows()
    except Exception:  # noqa: BLE001
        waiting = []
    try:
        stale = stale_waiting()
    except Exception:  # noqa: BLE001  the count is extra; the runners are said without it
        stale = 0
    news = news_lines(now, news_watch.NEWS / "log", news_watch.warnings_log(), news_watch.CHECKS, news_watch.held())
    meters, why = read_quota()
    parts, session = compose(now, tasks, ledgers, state.get("session"), news=news,
                             rereads=reread_lines(now, (ov_now or {}).get("tickers") if ov_now else None,
                                                  (ov_before or {}).get("tickers") if ov_before else None, waiting,
                                                  (read_publish(PRICES) or {}).get("prices")) + wide_lines(),
                             runners=runner_lines(tasks, now, os.environ, stale),
                             quota=quota_lines(meters, why), more_problems=[f"{n} quota meter not read, {n} is out of use: {w}" for n, w in why.items()]
                             + [f"{p} (since {s[5:16].replace('T', ' ')} UTC)" for s, p in alerts.open_problems(skip=("meter:",))]
                             + upc_lines(upc_names()) + stopped_lines(stopped_names()))
    print(render(parts, False), flush=True)
    if send:
        ok = news_watch.notify_telegram(render(parts, True), html=True) or news_watch.notify_telegram(render(parts, False))
        print("sent" if ok else "NOT SENT", flush=True)
        if ok:
            STATE.write_text(json.dumps({"session": session, "sent_at": now.isoformat(timespec="seconds")}), encoding="utf-8")
        return 0 if ok else 2
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("send", "show"):
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1] == "send"))
