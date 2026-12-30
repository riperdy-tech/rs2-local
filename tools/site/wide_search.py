"""wide_search.py - the everyday worker's part of the wider search (operator 2026-12-30: cover more stocks and spend the reader only on those that are not ruled out;
docs in stocks-workspace, PLAN_wide_sieve_2026-12-30.md). Once a week code alone goes over the whole market and writes LIST, about 40 stocks (second_list.py wide). The worker takes them
after everything else is up to date and reads them in full like any stock. One the code is not sure of (UNSURE) gets the short check first: one valuation without the long reading, a fifth of
a full read. It can only stop a stock, never give it a label: one worth less than its price is written to CHECKS and left."""
import json
from datetime import datetime, timedelta, timezone

import alerts
import decided_value
import qwen_site
from qwen_c import runner

LIST = alerts.ROOT / "cache" / "wide" / "candidates.json"
CHECKS = alerts.ROOT / "cache" / "gemini_site" / "short_checks.jsonl"
RUNS = alerts.ROOT / "cache" / "short_check" / "runs"
SOURCE = "wider search"
# Of 30 stocks with a full read the short check put none of the 18 BUY and WATCH under their price, and 10 of 12 AVOID (2026-12-30). A check costs a fifth of a read, so it pays only where it
# stops more than one in five: of the stocks read with a code share from 0.4 to 0.6 over half were AVOID, from 0.8 one in eight. Above UNSURE a stock is read straight away. One in five of the
# checked is read in full whatever the check says (`sample`): they show what the stop costs.
UNSURE, STOP_UNDER = 0.60, 1.0
WEEKLY_FLOOR = 0.45          # of the Claude week: new stocks stop here, 5 points above the reader's own floor, so that new filings of the stocks we follow still find room
LIST_DAYS = 21               # an older list gives no stock


def _day(z):
    return datetime.fromisoformat(z.replace("Z", "+00:00"))


def checks():
    return [json.loads(x) for x in CHECKS.read_text(encoding="utf-8").splitlines() if x.strip()] if CHECKS.exists() else []


def this_week(now=None):
    """(the list's rows, when it was made); ([], None) where there is none or it is over LIST_DAYS old."""
    try:
        d = json.loads(LIST.read_text(encoding="utf-8"))
        if (now or datetime.now(timezone.utc)) - _day(d["asof"]) <= timedelta(days=LIST_DAYS):
            return d["names"], d["asof"]
    except (OSError, ValueError, KeyError):
        pass
    return [], None


def progress(ondemand, now=None):
    """{"read", "stopped", "failed", "to_come"}: this week's rows by what became of them. One whose read failed is not tried again before a later week's list."""
    rows, asof = this_week(now)
    stopped = {c["ticker"] for c in checks() if c["stopped"] and c["at"] >= asof} if rows else set()
    out = {"read": [], "stopped": [], "failed": [], "to_come": []}
    for x in rows:
        p = ondemand / f"{x['ticker']}.json"
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"date": ""}
        failed = (d.get("retry") or {}).get("at", "") >= asof or d["date"] >= asof and d.get("analysis") == "not run"
        out["failed" if failed else "read" if d["date"] >= asof else "stopped" if x["ticker"] in stopped else "to_come"].append(x)
    return out


def entry(t):
    """The stock's row of this week's list; {} where it has none."""
    return next((x for x in this_week()[0] if x["ticker"] == t), {})


def unsure(x):
    return x.get("code_share", 1.0) < UNSURE and not (x["sample"] and x["code_share"] < 0.40)          # one from under the weekly cut is there to be read


def room(meter, by_token):
    """Whether the reader's allowance has room for new stocks. One paid by the token has none to pace on: its week is the list's 40. A missing figure is not room."""
    return by_token or meter.get("claude-weekly", (0.0,))[0] >= WEEKLY_FLOOR


def value_to_price(res, quote, splits):
    """The run's value (low, middle and high weighted 25/50/25) over the price, in the unit that trades (qwen_site.quote_units), or None."""
    shares = decided_value.valued_shares(res)
    if res.get("status") != "ok" or not shares:
        return None
    row = {"equity_value": res["values"]["base"] * shares, "filed_shares": shares, "value_per_filed_share": res["values"]}
    qwen_site.quote_units({res["ticker"]: (row, {})}, {res["ticker"]: quote}, splits)
    return (row["value_bear"] + 2 * row["value_base"] + row["value_bull"]) / 4 / row["price_at_publish"] if "value_base" in row else None


def short_check(x, packet, cik, n, quote, splits):
    """The short check of one stock, `x` its row of the list: its row of CHECKS, `stopped` True where the full read is not worth its cost. A check that gives no value stops nothing, nor
    does it stop a stock of the list's sample."""
    res = decided_value.value(packet, str(cik), str(n["sector"]), float(n["market_cap"] or 0), family=str(n["family"]), analysis=None, seed=1000, out_root=RUNS)
    v = value_to_price(res, quote, splits)
    row = {"ticker": x["ticker"], "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "model": runner.MODEL, "price": quote.get("price"), "market_cap": quote.get("marketCap"), "value_to_price": v,
           "why": res.get("reason"), "code_share": x["code_share"], "sample": x["sample"], "stopped": v is not None and v < STOP_UNDER and not x["sample"]}
    CHECKS.parent.mkdir(parents=True, exist_ok=True)
    with CHECKS.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return row
