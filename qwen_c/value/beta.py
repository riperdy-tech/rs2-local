"""beta.py - a company's own measured market risk for the cost of equity (B1, 2026-12-08; the operator's ruling of 2026-11-16, built on
the Claude arm as WO_F and ported here unchanged):

    beta_own  = OLS slope of the stock's weekly simple returns on SPY's, over the last 260 complete weeks before T (at least 60)
    beta_used = w beta_own + (1 - w) the sector loading (Blume-adjusted, coe), clamped to [0.5, 2.0]
    w         = TAU2 / (TAU2 + se^2)   (Vasicek: se is the standard error of this stock's own slope, so a precisely measured beta
                counts for more and a noisy one leans on its sector; v2, 2026-12-14, replacing the fixed weight 2/3)

TAU2 is the spread of true betas around the sector loading: the measured variance of (own beta - prior) less the mean squared standard
error. Measured 2026-12-14 at 0.101 (2021-24 betas, peer prior), 0.125 (2021-22, peer prior) and 0.087 (2021-26, MRI loadings, 89 names);
0.10 is used. The weight moves little across that range (at the median se 0.155: 0.78 to 0.84). Tested against the betas realized
afterwards in two periods (records: docs/RR_valuation_depreciation_and_rate_2026-12-08.md, stocks-workspace), it had the lowest RMSE and
the fewest misses over 0.5 of the methods tried: sector loading only, own only, fixed 2/3, 1/2, 1/3, and a debt-adjusted peer beta.

Prices: Yahoo weekly bars through yfinance, adjusted for splits and dividends (auto_adjust). A bar is used only when its whole week ended
before T (bar date + 7 days <= T's date), so nothing after the decision is read. Each symbol's bars are cached under the main checkout's
cache/beta/ and fetched again when the cache is older than REFETCH_DAYS or ends before the week T needs. Offline, only the cache is read.
A name without 60 weeks, or whose prices cannot be had, gets None and the reason: coe then uses the sector loading alone, stamped.
"""
import json
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BETA_VERSION = "m3q.beta.v2"
MARKET = "SPY"
MAX_WEEKS, MIN_WEEKS = 260, 60
TAU2 = 0.10
CLAMP = (0.5, 2.0)
REFETCH_DAYS = 6


def cache_dir():
    """cache/beta of this repository's main checkout (a worktree shares its git directory), as coe.closure_path finds the closure."""
    here = Path(__file__).resolve().parent
    common = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], cwd=here, text=True).strip()
    root = (here / common).resolve().parent if not Path(common).is_absolute() else Path(common).resolve().parent
    return root / "cache" / "beta"


def yahoo_weekly(symbol):
    """[(bar date YYYY-MM-DD, adjusted close)] for the last 6 years. Raises on a failed download."""
    import yfinance as yf
    h = yf.Ticker(symbol.replace(".", "-")).history(period="6y", interval="1wk", auto_adjust=True)     # Yahoo writes a class share BRK.B as BRK-B
    rows = [(str(i.date()), float(c)) for i, c in zip(h.index, h["Close"]) if c == c and c > 0]
    if not rows:
        raise ValueError(f"no weekly prices for {symbol}")
    return rows


def closes(symbol, T, *, online, fetch=yahoo_weekly, root=None, now=None):
    """(bars, why): the symbol's weekly bars from the cache, fetched first when online and the cache is stale; why is None or a reason."""
    d = Path(root) if root is not None else cache_dir()
    p = d / f"{symbol.replace('/', '_')}.json"
    have = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    now = now or datetime.now(timezone.utc)
    need = str((T.date() - timedelta(days=14)))
    stale = have is None or have["fetched_at"] < (now - timedelta(days=REFETCH_DAYS)).isoformat() or (have["bars"] and have["bars"][-1][0] < need)
    if stale and online:
        try:
            bars = fetch(symbol)
        except Exception as e:  # noqa: BLE001  a failed download is a reason, never a crash; the cache (if any) is still used
            if have is None:
                return None, f"price_download_failed:{type(e).__name__}"
        else:
            d.mkdir(parents=True, exist_ok=True)
            have = {"symbol": symbol, "fetched_at": now.isoformat(), "bars": bars}
            p.write_text(json.dumps(have), encoding="utf-8")
    if have is None:
        return None, "no_cached_prices_offline"
    return have["bars"], None


def weekly_returns(bars, T):
    """{bar date: simple return} over bars whose week ended before T."""
    cut = T.date()
    use = [(d, c) for d, c in bars if date.fromisoformat(d) + timedelta(days=7) <= cut]
    return {use[i][0]: use[i][1] / use[i - 1][1] - 1 for i in range(1, len(use))}


def slope(stock, market):
    """(beta, weeks, first, last) over the common weeks, the last MAX_WEEKS; beta None under MIN_WEEKS."""
    ds = sorted(set(stock) & set(market))[-MAX_WEEKS:]
    if len(ds) < MIN_WEEKS:
        return None, len(ds), ds[0] if ds else None, ds[-1] if ds else None
    x = [market[d] for d in ds]
    y = [stock[d] for d in ds]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    vx = sum((a - mx) ** 2 for a in x)
    if vx == 0:
        return None, len(ds), ds[0], ds[-1]
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / vx, len(ds), ds[0], ds[-1]


def own_beta(ticker, T, *, online, fetch=yahoo_weekly, root=None, now=None):
    """{beta_own, weeks, first_week, last_week, why}: beta_own None with the reason when it cannot be measured."""
    s, why = closes(ticker, T, online=online, fetch=fetch, root=root, now=now)
    m, why_m = closes(MARKET, T, online=online, fetch=fetch, root=root, now=now)
    if s is None or m is None:
        return {"beta_own": None, "weeks": 0, "first_week": None, "last_week": None, "why": why or f"market:{why_m}"}
    sr, mr = weekly_returns(s, T), weekly_returns(m, T)
    b, n, first, last = slope(sr, mr)
    return {"beta_own": b, "beta_se": standard_error(sr, mr, b) if b is not None else None, "weeks": n, "first_week": first,
            "last_week": last, "why": None if b is not None else f"fewer_than_{MIN_WEEKS}_weeks({n})"}


def standard_error(stock, market, b):
    """The OLS standard error of slope b over the same weeks slope() used."""
    ds = sorted(set(stock) & set(market))[-MAX_WEEKS:]
    x = [market[d] for d in ds]
    y = [stock[d] for d in ds]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    vx = sum((a - mx) ** 2 for a in x)
    ss = sum((c - my - b * (a - mx)) ** 2 for a, c in zip(x, y))
    return (ss / (len(ds) - 2) / vx) ** 0.5


def own_weight(beta_se):
    return TAU2 / (TAU2 + beta_se ** 2)


def blend(beta_own, beta_se, loading):
    """(beta_used before the clamp, beta_used, source, weight on the own beta)."""
    if beta_own is None:
        return loading, loading, "sector_only", 0.0
    w = own_weight(beta_se)
    raw = w * beta_own + (1 - w) * loading
    return raw, min(CLAMP[1], max(CLAMP[0], raw)), "own_vasicek", w
