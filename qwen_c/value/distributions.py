"""distributions.py - the dividends a company has paid per quoted share since its base fiscal year's end (2026-12-23).

The desk values the equity at the base year's end and rolls it forward to T at the required return. Rolled forward, the value holds year 1's cash
flow whole, and a holder at T no longer gets what of it was already paid out: V(T) = V(0)(1 + r) - dividends paid. Source: Yahoo's dividend record
of the quoted share (ex-dates, split-adjusted, special dividends included), the one source that covers a filer of any form in the quoted unit. A
record that cannot be read gives None with the reason, never 0.

The same source holds the splits of the quoted share (splits_since): the filing counts its shares before one that came later."""
import json
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

DISTRIBUTIONS_VERSION = "m3q.distributions.v2"      # v2 2026-12-25 splits_since; the dividends are unchanged. v1 2026-12-23
REFETCH_DAYS = 3


def cache_dir():
    """cache/dividends of this repository's main checkout, beside the beta's price cache."""
    from . import beta
    return beta.cache_dir().parent / "dividends"


def yahoo_dividends(symbol):
    """[(ex-date YYYY-MM-DD, amount a share)], oldest first. Raises on a failed download; a company that pays none gives []."""
    import yfinance as yf
    h = yf.Ticker(symbol.replace(".", "-")).history(period="3y", interval="1d", auto_adjust=False)
    if not len(h) or "Dividends" not in h:
        raise ValueError(f"no price record for {symbol}")
    return [(str(i.date()), float(v)) for i, v in h["Dividends"].items() if v == v and v > 0]


def yahoo_splits(symbol):
    """[(date YYYY-MM-DD, new shares for one old)], oldest first. Raises on a failed download; none is []."""
    import yfinance as yf
    h = yf.Ticker(symbol.replace(".", "-")).history(period="2y", interval="1d", auto_adjust=False)
    if not len(h) or "Stock Splits" not in h:
        raise ValueError(f"no price record for {symbol}")
    return [(str(i.date()), float(v)) for i, v in h["Stock Splits"].items() if v == v and v > 0]


def _record(symbol, key, root, online, fetch, now):
    """(the cached record of `symbol`, None), downloaded again after REFETCH_DAYS, or (None, why)."""
    p = Path(root) / f"{symbol.replace('/', '_')}.json"
    have = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    now = now or datetime.now(timezone.utc)
    if online and (have is None or have["fetched_at"] < (now - timedelta(days=REFETCH_DAYS)).isoformat()):
        try:
            rows = fetch(symbol)
        except Exception as e:  # noqa: BLE001  a failed download is a reason, never a crash; an earlier record is still used
            if have is None:
                return None, f"{key[:-1]}_download_failed:{type(e).__name__}"
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            have = {"symbol": symbol, "fetched_at": now.isoformat(), key: rows}
            p.write_text(json.dumps(have), encoding="utf-8")
    return (have, None) if have is not None else (None, f"no_{key[:-1]}_record_offline")


def paid_since(symbol, fy0, T, *, online, fetch=None, root=None, now=None):
    """({"per_share", "payments", "from", "to"}, None), or (None, why): the dividends that went ex after `fy0` and by T's date."""
    have, why = _record(symbol, "dividends", root if root is not None else cache_dir(), online, fetch or yahoo_dividends, now)
    if have is None:
        return None, why
    end = str(T.date())
    paid = [[d, a] for d, a in have["dividends"] if fy0 < d <= end]
    return {"per_share": sum(a for _, a in paid), "payments": paid, "from": fy0, "to": end}, None


def split_units(symbol, *, online, fetch=None, root=None, now=None):
    """(the quoted shares one share of an older filing may have become, None), or (None, why): the running product of the last two years' splits, the newest first,
    [] where there were none. Yahoo writes a spin-off as a split of odd size (1.067 for 1); only a split in small whole numbers changes the share count."""
    have, why = _record(symbol, "splits", root if root is not None else cache_dir().parent / "splits", online, fetch or yahoo_splits, now)
    if have is None:
        return None, why
    out, n = [], 1.0
    for _, r in reversed(have["splits"]):
        small = Fraction(r if r >= 1 else 1 / r).limit_denominator(10)
        if abs(float(small) / (r if r >= 1 else 1 / r) - 1) < 5e-4:
            n *= r
            out.append(n)
    return out, None
