"""beta.py - a company's own measured market risk for the cost of equity (B1, 2026-12-08; the operator's ruling of 2026-11-16, built on
the Claude arm as WO_F and ported here; v3 2026-12-15):

    beta_own  = a slope-winsorized, decay-weighted beta (Welch 2022, "Simply better market betas"): daily simple returns of the stock on
                SPY's over the last MAX_DAYS common trading days before T (at least MIN_DAYS); each day's stock return is clipped to
                [min(-2m, 4m), max(-2m, 4m)] where m is that day's market return, and weighted exp(-RHO * age in trading days)
    beta_se   = its standard error (weighted least squares)
    beta_used = w beta_own + (1 - w) the sector loading (Blume-adjusted, coe), clamped to [0.5, 2.0]
    w         = TAU2 / (TAU2 + beta_se^2)   (Vasicek: a precisely measured beta counts for more, a noisy one leans on its sector)

The clip bounds are Welch's. The decay is a one-year half-life (RHO = ln 2 / 252), not Welch's 2/252 (about 4 months): tested
2026-12-15 against the weekly betas realized afterwards on the screener universe (about 3,000 names over $300M), at outcome horizons of
2 years (two periods), 4 and 6 years, against v2 (weekly OLS over 260 weeks with Vasicek), daily OLS, Dimson lags, weekly Welch, and
Welch at 4 months, 1 year and no decay. Every daily winsorized variant beat v2 at every horizon (100% of 2000 bootstrap resamples).
The 4-month decay was best at 2 and 4 years by 0.01-0.02 of RMSE, the 1-year decay best of the decayed ones at 6 years, and the
4-month decay moved a median 0.16-0.22 in six months (39-54% of names by more than 0.2, about a point of the rate) against 0.06-0.12
for the 1-year: a valuation's rate is a long-run figure, so the 1-year decay was chosen for nearly the same accuracy and a third to
half the churn. That choice was made after seeing the results (records: docs/RR_valuation_depreciation_and_rate_2026-12-08.md,
stocks-workspace).

TAU2 is the spread of true betas around the sector loading: the variance of (own beta - prior) less the mean squared standard error,
measured on this estimator 2026-12-15 at 0.102 and 0.103 (screener universe, peer prior, to 2024 and to 2022) and 0.125 (98 analysed
names, MRI loadings, to 2026-11); 0.10 is used. At the median standard error (0.05) the weight on the own beta is 0.98.

The clamp [0.5, 2.0] was tested the same day against floors of none to 0.7 and caps 2.0, 2.5 and none: no other clamp was better at every
horizon and the RMSE differences were under 0.005. Betas estimated under 0.5 came true over two years (mean realized 0.28 in 2025-26)
but drifted up over longer ones (0.53 at 4 years, 0.70 at 6), so for a long-run rate the floor is supported by outcomes; it is kept.

Prices: Yahoo daily bars through yfinance, adjusted for splits and dividends (auto_adjust). A bar is used only when its day ended before
T (bar date < T's date), so nothing after the decision is read. Each symbol's bars are cached under the main checkout's cache/beta_daily/
and fetched again when the cache is older than REFETCH_DAYS or ends before the day T needs. Offline, only the cache is read.
A name without MIN_DAYS days, or whose prices cannot be had, gets None and the reason: coe then uses the sector loading alone, stamped.
"""
import json
import math
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

BETA_VERSION = "m3q.beta.v3"
MARKET = "SPY"
MAX_DAYS, MIN_DAYS = 1260, 250
RHO = math.log(2) / 252
TAU2 = 0.10
CLAMP = (0.5, 2.0)
REFETCH_DAYS = 6


def cache_dir():
    """cache/beta of this repository's main checkout (a worktree shares its git directory), as coe.closure_path finds the closure."""
    here = Path(__file__).resolve().parent
    common = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], cwd=here, text=True).strip()
    root = (here / common).resolve().parent if not Path(common).is_absolute() else Path(common).resolve().parent
    return root / "cache" / "beta_daily"


def yahoo_daily(symbol):
    """[(bar date YYYY-MM-DD, adjusted close)] for the last 6 years. Raises on a failed download."""
    import yfinance as yf
    h = yf.Ticker(symbol.replace(".", "-")).history(period="6y", interval="1d", auto_adjust=True)     # Yahoo writes a class share BRK.B as BRK-B
    rows = [(str(i.date()), float(c)) for i, c in zip(h.index, h["Close"]) if c == c and c > 0]
    if not rows:
        raise ValueError(f"no daily prices for {symbol}")
    return rows


def closes(symbol, T, *, online, fetch=yahoo_daily, root=None, now=None):
    """(bars, why): the symbol's daily bars from the cache, fetched first when online and the cache is stale; why is None or a reason."""
    d = Path(root) if root is not None else cache_dir()
    p = d / f"{symbol.replace('/', '_')}.json"
    have = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    now = now or datetime.now(timezone.utc)
    need = str((T.date() - timedelta(days=7)))
    stale = have is None or have["fetched_at"] < (now - timedelta(days=REFETCH_DAYS)).isoformat() or (have["bars"] and have["bars"][-1][0] < need)
    if stale and online:
        try:
            bars = [b for b in fetch(symbol) if b[0] < str(now.date())]     # a bar of the fetch day may be a session still open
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


def daily_returns(bars, T):
    """{bar date: simple return} over bars dated before T's date."""
    cut = str(T.date())
    use = [(d, c) for d, c in bars if d < cut]
    return {use[i][0]: use[i][1] / use[i - 1][1] - 1 for i in range(1, len(use))}


def welch(stock, market):
    """(beta, standard error, days, first, last) over the last MAX_DAYS common days; beta and se None under MIN_DAYS."""
    ds = sorted(set(stock) & set(market))[-MAX_DAYS:]
    n = len(ds)
    if n < MIN_DAYS:
        return None, None, n, ds[0] if ds else None, ds[-1] if ds else None
    x = [market[d] for d in ds]
    y = [min(max(stock[d], min(-2 * m, 4 * m)), max(-2 * m, 4 * m)) for d, m in zip(ds, x)]
    wt = [math.exp(-RHO * (n - 1 - k)) for k in range(n)]
    tot = sum(wt)
    W = [v / tot for v in wt]
    mx = sum(a * b for a, b in zip(W, x))
    my = sum(a * b for a, b in zip(W, y))
    sxx = sum(a * (b - mx) ** 2 for a, b in zip(W, x))
    if sxx == 0:
        return None, None, n, ds[0], ds[-1]
    b = sum(a * (u - mx) * (v - my) for a, u, v in zip(W, x, y)) / sxx
    s2 = sum(a * (v - my - b * (u - mx)) ** 2 for a, u, v in zip(W, x, y)) * n / (n - 2)
    se = (s2 * sum(a * a * (u - mx) ** 2 for a, u in zip(W, x))) ** 0.5 / sxx
    return b, se, n, ds[0], ds[-1]


def own_beta(ticker, T, *, online, fetch=yahoo_daily, root=None, now=None):
    """{beta_own, beta_se, days, first_day, last_day, why}: beta_own None with the reason when it cannot be measured."""
    s, why = closes(ticker, T, online=online, fetch=fetch, root=root, now=now)
    m, why_m = closes(MARKET, T, online=online, fetch=fetch, root=root, now=now)
    if s is None or m is None:
        return {"beta_own": None, "beta_se": None, "days": 0, "first_day": None, "last_day": None, "why": why or f"market:{why_m}"}
    b, se, n, first, last = welch(daily_returns(s, T), daily_returns(m, T))
    return {"beta_own": b, "beta_se": se, "days": n, "first_day": first, "last_day": last,
            "why": None if b is not None else f"fewer_than_{MIN_DAYS}_days({n})"}


def own_weight(beta_se):
    return TAU2 / (TAU2 + beta_se ** 2)


def blend(beta_own, beta_se, loading):
    """(beta_used before the clamp, beta_used, source, weight on the own beta)."""
    if beta_own is None:
        return loading, loading, "sector_only", 0.0
    w = own_weight(beta_se)
    raw = w * beta_own + (1 - w) * loading
    return raw, min(CLAMP[1], max(CLAMP[0], raw)), "own_vasicek", w
