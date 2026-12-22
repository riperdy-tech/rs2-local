"""distributions.py - the dividends a company has paid per quoted share since its base fiscal year's end (2026-12-23).

The desk values the equity at the base year's end and rolls it forward to T at the required return. Rolled forward, the value holds year 1's cash
flow whole, and a holder at T no longer gets what of it was already paid out: V(T) = V(0)(1 + r) - dividends paid. Source: Yahoo's dividend record
of the quoted share (ex-dates, split-adjusted, special dividends included), the one source that covers a filer of any form in the quoted unit. A
record that cannot be read gives None with the reason, never 0."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

DISTRIBUTIONS_VERSION = "m3q.distributions.v1"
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


def paid_since(symbol, fy0, T, *, online, fetch=None, root=None, now=None):
    """({"per_share", "payments", "from", "to"}, None), or (None, why): the dividends that went ex after `fy0` and by T's date."""
    p = (Path(root) if root is not None else cache_dir()) / f"{symbol.replace('/', '_')}.json"
    have = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    now = now or datetime.now(timezone.utc)
    if online and (have is None or have["fetched_at"] < (now - timedelta(days=REFETCH_DAYS)).isoformat()):
        try:
            rows = (fetch or yahoo_dividends)(symbol)
        except Exception as e:  # noqa: BLE001  a failed download is a reason, never a crash; an earlier record is still used
            if have is None:
                return None, f"dividend_download_failed:{type(e).__name__}"
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            have = {"symbol": symbol, "fetched_at": now.isoformat(), "dividends": rows}
            p.write_text(json.dumps(have), encoding="utf-8")
    if have is None:
        return None, "no_dividend_record_offline"
    end = str(T.date())
    paid = [[d, a] for d, a in have["dividends"] if fy0 < d <= end]
    return {"per_share": sum(a for _, a in paid), "payments": paid, "from": fy0, "to": end}, None
