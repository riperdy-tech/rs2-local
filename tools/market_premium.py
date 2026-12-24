"""market_premium.py - the market premium the cloud valuation uses (operator 2026-12-24; Design 1 of stocks-workspace docs/VALUATION_CHECKLIST.md).

Until then it was one month's dollar-sum solve (reference_closure `erp`), in which a single company could move the premium by a point and which went from 4.77% to 5.70%
in a month. Now, once a month after the reference closure's build (tools/closure_monthly.py):

    ours    reference_closure's trimmed solve: the highest and lowest tenth of the companies (by size) left out, cash in the middle of the year
    his     Damodaran's figure for the S&P 500 of the same month, from other companies' figures by other arithmetic (dividends and buybacks at a payout that can last)
    in use  the mean of the two averages over the last 12 months; ours starts in October 2026, so until it has 12 months its average is of the months there are

A month without his figure counts with ours alone and says so. The figure in use does not change by itself, and the hourly look (tools/site/watch.py) tells Telegram, where
the two are more than ALARM_APART apart or the figure would move by more than ALARM_MOVE: `--accept` takes the proposed figure.

    python tools/market_premium.py --update [--accept]        # from cache/reference_closure.json, into cache/market_premium.json"""
import argparse
import io
import json
import statistics
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
CLOSURE, OUT = HERE / "cache" / "reference_closure.json", HERE / "cache" / "market_premium.json"
URL = "https://pages.stern.nyu.edu/~adamodar/pc/implprem/ERPbymonth.xlsx"
HIS_COLUMNS = ("ERP (T12 m with sustainable payout)", "ERP (T12m)")      # the first is empty in the earliest years
MONTHS = 12
ALARM_APART, ALARM_MOVE = .0075, .0030
VERSION = "market_premium.v1 2026-12-24"
BOUNDS = (.02, .10)                                                       # a figure outside is a misread file, not a premium


def his_months(data=None):
    """{YYYY-MM: premium} of his monthly file. Raises on a download error or a file that no longer reads as it did."""
    import openpyxl
    if data is None:
        with urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
            data = r.read()
    w = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    rows = w[w.sheetnames[0]].iter_rows(values_only=True)
    head = [str(c or "").strip() for c in next(rows)]
    cols = [head.index(c) for c in HIS_COLUMNS]
    out = {}
    for r in rows:
        v = next((r[c] for c in cols if len(r) > c and isinstance(r[c], (int, float))), None)
        if isinstance(r[0], (datetime, date)) and v is not None:
            if not BOUNDS[0] < v < BOUNDS[1]:
                raise ValueError(f"his premium of {r[0]:%Y-%m} reads {v}")
            out[f"{r[0]:%Y-%m}"] = float(v)
    if len(out) < MONTHS:
        raise ValueError(f"his file gives {len(out)} months")
    return out


def last(series, month, n=MONTHS):
    """The values of `series` {YYYY-MM: x} in the n months up to `month`."""
    y, m = int(month[:4]), int(month[5:7])
    first = y * 12 + m - n
    return [v for k, v in sorted(series.items()) if first < int(k[:4]) * 12 + int(k[5:7]) <= y * 12 + m]


def combine(ours, his, month):
    """The mean of the two averages over the last MONTHS months."""
    a, b = last(ours, month), last(his, month)
    return (statistics.mean(a) + statistics.mean(b)) / 2 if b else statistics.mean(a)


def update(doc, closure, his, why=None, accept=False):
    """The new artifact from the last one (None: none yet), the month's closure artifact and his months (None: not read, `why`; those of the last artifact stand)."""
    t = closure["trimmed_mid_year"]
    if t["flag"] is not None or not BOUNDS[0] < t["erp"] < BOUNDS[1]:
        raise ValueError(f"the trimmed solve of {closure['asof']} is not usable: {t}")
    month = closure["asof"][:7]
    ours = dict((doc or {}).get("ours") or {}, **{month: t["erp"]})
    his = dict((doc or {}).get("his") or {}, **(his or {}))
    his = {k: his[k] for k in sorted(his)[-2 * MONTHS:]}
    new, old, problems = combine(ours, his, month), (doc or {}).get("erp"), []
    apart = abs(ours[month] - his[month]) if month in his else None
    if apart is None:
        problems.append(f"Damodaran's premium of {month} is not in{f' ({why})' if why else ''}: the month counts with our own figure alone")
    held = None
    if not accept and apart is not None and apart > ALARM_APART:
        held = f"our market premium of {month} is {ours[month]:.2%} and Damodaran's {his[month]:.2%}, more than {ALARM_APART * 100:.2f} points apart"
    if not accept and old is not None and abs(new - old) > ALARM_MOVE:
        held = f"the market premium would go from {old:.2%} to {new:.2%}, more than {ALARM_MOVE * 100:.2f} points in one month"
    if held and old is not None:
        problems.append(f"{held}. It stays at {old:.2%} until someone looks (tools/market_premium.py --update --accept)")
    elif held:
        problems.append(held)
    return {"version": VERSION, "asof": closure["asof"], "erp": old if held and old is not None else new, "proposed": new, "held": held, "problems": problems,
            "ours": ours, "his": his, "ours_months": len(last(ours, month)), "his_months": len(last(his, month)), "source_his": URL,
            "built_at": datetime.now().isoformat(timespec="seconds")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--accept", action="store_true", help="take the proposed figure although an alarm holds it")
    a = ap.parse_args(argv)
    if not a.update:
        ap.print_help()
        return 1
    his = why = None
    try:
        his = his_months()
    except Exception as e:  # noqa: BLE001  the month then counts with ours alone, and says so
        why = f"{type(e).__name__}: {str(e)[:120]}"
    doc = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else None
    new = update(doc, json.loads(CLOSURE.read_text(encoding="utf-8")), his, why, a.accept)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(new, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    print(f"wrote {OUT}: {new['erp']:.4%} in use, {new['proposed']:.4%} proposed; {new['problems'] or 'no problem'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
