"""coe.py - the code-owned cost of equity of 3Q (SPEC_m3q §2), the revision-18 anchor ported from capability_test (rev 26):

    COE = max(rf, g_anchor) + adjusted sector loading x closure ERP

rf: rs2_data.anchor_risk_free_rate (MRI); g_anchor: rs2_data.anchor_terminal_g; the Blume-adjusted loading: rs2_data.coe_loading(sector);
the closure premium: rs2_data.reference_closure (rs2's market-consistent ERP; no fallback to MRI's premium). Every leg must exist, or the
cost of equity is refused by name. Point in time: a leg dated after T is refused unless allow_after_T (the E2 regression on consumed
dates only), and then stamped `anchor_after_T`.

THE ARCHIVAL MODE (J2 v0.2 section 7 item 1; OFF unless selected). Selected only by a non-empty environment variable RS2_ARCHIVAL_COE_DIR
naming a pinned directory that holds copies of every leg - cost_of_capital_anchor.json (rf, the sector loading), long_run_growth_anchor.json
(g_anchor) and reference_closure.json (the premium) - and manifest.json, {"files": {name: {"sha256": ...}}} for at least those three. Every
listed file is hashed on every call; a missing manifest, a missing required file or a sha256 that does not match REFUSES
(coe_archival_unreadable / coe_archival_sha256_mismatch). In that mode, and only there, the after-T check and the 45-day age checks (the
anchors' and the closure's) are skipped; every other rule of the live accessors holds (the same fields, the degraded growth anchor refused,
the closure's publish rules). The provenance then carries the stamp `coe_archival_pinned` and `archival` = {dir, manifest_sha256, files}.
Without the variable nothing here changes.

THE EXTERNAL PREMIUM (archival v2, WO_street_S1_build deliverable 1, 2026-11-09; operator-approved for the Qwen-versus-analysts test at
T 2026-06-15, whose reference closure cannot be rebuilt: it needs Street estimates first saved 2026-10-04). Only in the archival mode and
only when the manifest declares "premium": "external": the premium is read from external_premium.json, {"erp": float, "asof":
"YYYY-MM-DD", "source": str, "source_sha256": str} (erp within the closure's bounds 0.0005..0.20, asof a date, source and its 64-hex
sha256 non-empty), instead of reference_closure.json, and the required files are the two anchors and external_premium.json. An unusable
premium is a missing leg (coe_unavailable, the reason named), as an unusable closure is. The provenance adds the stamp
`coe_external_premium` and `external_premium` = {erp, asof, source, source_sha256}; `closure_erp`/`closure_asof` carry that premium and
its date. A manifest without the key is the closure path, unchanged: its record keeps CLOSURE_ARCHIVAL_VERSION, so J2/K2 results stay
byte-identical. Any other value of the key refuses (coe_archival_unreadable).
"""
import hashlib
import json
import math
import os
import re
import subprocess
from datetime import date
from pathlib import Path

import rs2_data
from qwen_c.value import beta as beta_mod
from qwen_c.value import country
from qwen_c.value.desk import DeskRefusal

COE_VERSION = "m3q.coe.v1"
COE_OWN_VERSION = "m3q.coe.v8"     # v8 2026-12-27: a third of the distance of the beta from 1 is charged below 1, two thirds above (charged). v7 2026-12-25: plus the points for the countries the company earns in (country.py). v6 2026-12-24: the premium is market_premium.json (two methods, 12-month average), not one month's solve. v5 2026-12-23: an insurer's beta is at least INSURER_BETA_MIN. v4 2026-12-15: the own beta is a daily winsorized beta with a one-year decay (beta.py v3). v3 2026-12-14: the own-beta weight is Vasicek (beta.py), not 2/3. v2 B1 2026-12-08: with a ticker (the decided method), the loading is the company's own beta blended with the sector's (beta.py)
ARCHIVAL_VERSION = "m3q.coe.archival.v2"     # v2 2026-11-09: the external premium (manifest "premium": "external")
CLOSURE_ARCHIVAL_VERSION = "m3q.coe.archival.v1"   # what a closure-premium pinned set records: its computation is v1's, unchanged
ARCHIVAL_ENV = "RS2_ARCHIVAL_COE_DIR"
ARCHIVAL_STAMP = "coe_archival_pinned"
ARCHIVAL_FILES = ("cost_of_capital_anchor.json", "long_run_growth_anchor.json", "reference_closure.json")
EXTERNAL_FILES = ("cost_of_capital_anchor.json", "long_run_growth_anchor.json", "external_premium.json")
EXTERNAL_STAMP = "coe_external_premium"
_SHA256 = re.compile(r"[0-9a-f]{64}")
_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


# Operator 2026-12-23: insurers are not valued below about 9.1% a year (0.72 at that day's rates: 5.02% + 0.72 x 5.70%). Their shares move little with
# the market (own betas of 0.1 to 0.5), but what they are paid to carry, a catastrophe or a wrong reserve, does not show in that. Filed SIC codes of the
# companies that carry insurance risk; not health plans (6324), title insurers (6361) or brokers (6411).
INSURER_BETA_MIN = 0.72
INSURER_SIC = (6311, 6321, 6331, 6351, 6399)


# The market has never paid for beta as the theory says: from 1928 to 2003 the lowest-beta tenth of US stocks returned 11.1% a year where the theory gives
# 8.3%, the highest 13.7% where it gives 16.8% (Fama and French 2004), 0.31 of the theory's slope; on this screener's names over the last years 0.13
# (stocks-workspace check46). And a measured beta drifts back toward 1 over the years a valuation covers (Levi and Welch 2017). So the premium is charged on
# 1 + slope x (beta - 1): the average stock's rate is as before, a calm stock's higher, a volatile one's lower. Before, a health insurer with a beta
# of 0.5 was discounted at 7.2% and came out at 2.5 times its price (operator, 2026-12-27).
# Below 1 the slope is the measured one. Above 1 it is steeper (outside review, 2026-12-28): there the line is flat, or falls, because volatile stocks are
# bid up (Hong and Sraer 2016), and a price too high is no reason to ask for less. What stays is the drift of the beta itself back toward 1: 0.75 x 0.90 over
# ten years (Levi and Welch 2017).
SLOPE_BELOW, SLOPE_ABOVE = 0.33, 0.67
LINE_SLOPE_SD = 0.30       # how far off a slope may be, in the premium: a spread of one beta moves 20% to 24% a year, 75 to 86 years, a premium of about 8 points
PREMIUM_SD = 0.007         # how far off the premium itself may be: Damodaran's own monthly figures since 2008 spread by 0.5 to 0.8 points (ERPbymonth.xlsx)
BETA_FORECAST_SD = 0.35    # how far the beta used misses the beta realized afterwards, the truth's own noise taken out: 0.33 at 2 years, 0.32 at 4, 0.41 at 6
                           # (beta v3, screener universe, 2026-12-15; docs/RR_valuation_depreciation_and_rate_2026-12-08.md, stocks-workspace)


def slope(beta):
    return SLOPE_ABOVE if beta > 1.0 else SLOPE_BELOW


def charged(beta):
    """The beta the premium is charged on."""
    return 1.0 + slope(beta) * (beta - 1.0)


def half_width(beta, erp):
    """The rate's error from the beta (its forecast error, as far as it is charged), the slope of the line, both together, and the premium itself."""
    b, s = BETA_FORECAST_SD, LINE_SLOPE_SD
    above = 0.5 * (1.0 + math.erf((beta - 1.0) / (b * 2 ** 0.5)))        # how likely the true beta is above 1: near 1 the error reaches both sides of the kink
    k = SLOPE_BELOW + (SLOPE_ABOVE - SLOPE_BELOW) * above
    return (erp ** 2 * ((k * b) ** 2 + (s * (beta - 1.0)) ** 2 + (s * b) ** 2) + (PREMIUM_SD * charged(beta)) ** 2) ** 0.5


def insurer(sic):
    return str(sic or "").strip().isdigit() and int(str(sic).strip()) in INSURER_SIC


def closure_path():
    """The closure artifact of this repository's main checkout (a worktree shares its git directory; the artifact is untracked cache).
    RS2_REFERENCE_CLOSURE, when set, is used verbatim: a formation's pinned copy (formation_value.py; the live file is rebuilt in place
    each month, so a later pass would otherwise read a premium dated after the decision, 2026-11-06)."""
    if os.environ.get("RS2_REFERENCE_CLOSURE", "").strip():
        return Path(os.environ["RS2_REFERENCE_CLOSURE"].strip())
    common = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], cwd=Path(__file__).resolve().parent, text=True).strip()
    root = (Path(__file__).resolve().parent / common).resolve().parent if not Path(common).is_absolute() else Path(common).resolve().parent
    return root / "cache" / "reference_closure.json"


MARKET_PREMIUM_MAX_AGE = 45


def market_premium():
    """(premium, asof, record), or (None, asof or None, why): the decided method's market premium (tools/market_premium.py, 2026-12-24), the file beside the
    closure artifact. No fallback to the closure's own premium: the two are made differently."""
    p = closure_path().with_name("market_premium.json")
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        erp, asof = float(d["erp"]), date.fromisoformat(d["asof"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        return None, None, f"no usable {p.name} ({type(e).__name__})"
    if not 0.02 < erp < 0.10 or (date.today() - asof).days > MARKET_PREMIUM_MAX_AGE:
        return None, asof, f"{p.name}: premium {erp} of {asof}"
    return erp, asof, {k: d.get(k) for k in ("version", "ours_months", "his_months", "held")}


def _asof(src):
    m = _DATE.findall(str(src or ""))
    return date.fromisoformat(m[-1]) if m else None


def archival_dir():
    """The pinned directory when the archival mode is selected (a non-empty RS2_ARCHIVAL_COE_DIR), else None."""
    v = os.environ.get(ARCHIVAL_ENV, "").strip()
    return Path(v) if v else None


def _pinned(d):
    """({file: bytes}, manifest sha256, {file: sha256}, external) of the pinned directory, every listed file rechecked; else DeskRefusal.
    external: the manifest declares "premium": "external"."""
    try:
        mbytes = (d / "manifest.json").read_bytes()
        manifest = json.loads(mbytes)
        files = manifest["files"]
        want = {f: (v["sha256"] if isinstance(v, dict) else None) for f, v in files.items()}
        premium = manifest.get("premium")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise DeskRefusal("coe_archival_unreadable", f"{ARCHIVAL_ENV}={d}: no readable manifest.json with files.<name>.sha256 ({e})") from None
    if premium not in (None, "external"):
        raise DeskRefusal("coe_archival_unreadable", f"{ARCHIVAL_ENV}={d}: the manifest's premium is {premium!r}; only \"external\" or none")
    external = premium == "external"
    missing = [f for f in (EXTERNAL_FILES if external else ARCHIVAL_FILES) if not want.get(f)]
    if missing:
        raise DeskRefusal("coe_archival_unreadable", f"{ARCHIVAL_ENV}={d}: the manifest lists no sha256 for {missing}")
    blobs = {}
    for f, sha in sorted(want.items()):
        try:
            b = (d / f).read_bytes()
        except OSError as e:
            raise DeskRefusal("coe_archival_unreadable", f"{ARCHIVAL_ENV}={d}: {f} unreadable ({e})") from None
        got = hashlib.sha256(b).hexdigest()
        if got != sha:
            raise DeskRefusal("coe_archival_sha256_mismatch", f"{ARCHIVAL_ENV}={d}: {f} hashes to {got}, the manifest pins {sha}")
        blobs[f] = b
    return blobs, hashlib.sha256(mbytes).hexdigest(), want, external


def external_premium(b):
    """(erp, asof, record) of external_premium.json's bytes, or (None, asof or None, the reason): the closure's bounds, a date, a source."""
    try:
        doc = json.loads(b)
    except ValueError:
        return None, None, "external_premium_not_json"
    if not isinstance(doc, dict):
        return None, None, "external_premium_not_an_object"
    erp, asof = doc.get("erp"), doc.get("asof")
    try:
        asof = date.fromisoformat(asof).isoformat() if isinstance(asof, str) and len(asof) == 10 else None
    except ValueError:
        asof = None
    if asof is None:
        return None, None, "external_premium_undated"
    if not (isinstance(erp, (int, float)) and not isinstance(erp, bool) and 0.0005 <= erp <= 0.20):
        return None, asof, "external_premium_has_no_usable_erp"
    src, ssha = doc.get("source"), doc.get("source_sha256")
    if not (isinstance(src, str) and src.strip() and isinstance(ssha, str) and _SHA256.fullmatch(ssha)):
        return None, asof, "external_premium_has_no_source_or_source_sha256"
    return float(erp), asof, {"erp": float(erp), "asof": asof, "source": src, "source_sha256": ssha}


def _archival_legs(d, sector):
    """The four legs from the pinned copies, by the live accessors' field rules without their age checks:
    ((rf, src), (g, src), (adj, raw, src), (erp, asof, why), archival record). With the external premium, `why` is its record when usable."""
    blobs, msha, want, external = _pinned(d)
    try:
        coc = json.loads(blobs["cost_of_capital_anchor.json"])
        lrg = json.loads(blobs["long_run_growth_anchor.json"])
    except ValueError as e:
        raise DeskRefusal("coe_archival_unreadable", f"{ARCHIVAL_ENV}={d}: an anchor copy is not JSON ({e})") from None
    coc, lrg = (x if isinstance(x, dict) else {} for x in (coc, lrg))
    rf = (coc.get("risk_free") or {}).get("nominal_10y")                  # rs2_data.anchor_risk_free_rate
    rf = (float(rf), rs2_data._coc_leg_source(coc, "nominal_10y")) if isinstance(rf, (int, float)) and rf > 0 else (None, "anchor_has_no_risk_free_leg")
    g = lrg.get("terminal_g_suggestion")                                 # rs2_data.anchor_terminal_g
    if lrg.get("degraded"):
        g = (None, f"long_run_growth_anchor_degraded({lrg.get('asof')})")
    else:
        g = (float(g), f"anchor_long_run_growth({lrg.get('asof')})") if isinstance(g, (int, float)) else (None, "long_run_growth_anchor_has_no_suggestion")
    sec_id = rs2_data.mri_sector_id(sector)                              # rs2_data.anchor_sector_loading and coe_loading
    raw = (coc.get("sector_loadings") or {}).get(sec_id) if sec_id else None
    load = (0.67 * float(raw) + 0.33, float(raw), rs2_data._coc_leg_source(coc, f"sector_loading:{sec_id}")) \
        if isinstance(raw, (int, float)) else (None, None, f"no_loading_for_sector({sec_id or sector})")
    if external:
        erp = external_premium(blobs["external_premium.json"])
    else:
        erp = rs2_data.reference_closure(d / "reference_closure.json", check_age=False)
    rec = {"version": ARCHIVAL_VERSION if external else CLOSURE_ARCHIVAL_VERSION, "dir": str(d), "manifest_sha256": msha, "files": want}
    if external:
        rec["premium"] = "external"
    return rf, g, load, erp, rec


def cost_of_equity(sector, T, *, closure=None, allow_after_T=False, ticker=None, online=False, own_beta=None, sic=None):
    """(r, provenance). T: aware datetime of the decision. In the archival mode (module docstring) the pinned copies are read and
    `closure` and `allow_after_T` are not used. `ticker` (B1, the decided method only; None: v1, unchanged): the loading is beta.blend of the
    company's own beta (beta.own_beta; `own_beta` replaces it in tests) and the sector loading; a beta that cannot be measured leaves the
    sector loading, stamped beta_sector_only:<why>. The premium is then charged on charged(beta) (v8). `sic` (with a ticker): the filed industry code; an insurer's beta is at least INSURER_BETA_MIN. The archival mode ignores `ticker` (its pinned legs hold no prices)."""
    d = archival_dir()
    if d is not None:
        (rf, rf_src), (ga, ga_src), load, (erp, erp_asof, erp_why), archival = _archival_legs(d, sector)
    else:
        rf, rf_src = rs2_data.anchor_risk_free_rate()
        ga, ga_src = rs2_data.anchor_terminal_g()
        load = rs2_data.coe_loading(sector)
        erp, erp_asof, erp_why = market_premium() if ticker is not None and closure is None else rs2_data.reference_closure(closure or closure_path())
        archival = None
    legs = {"rf": (rf, _asof(rf_src)), "g_anchor": (ga, _asof(ga_src)), "loading": (load[0] if load else None, None),
            "closure_erp": (erp, _asof(erp_asof))}
    missing = [k for k, (v, _) in legs.items() if v is None]
    if missing:
        raise DeskRefusal("coe_unavailable", f"missing {missing}" + (f"; closure: {erp_why}" if erp is None else "")
                          + (f"; archival {ARCHIVAL_ENV}={d}" if archival else ""))
    stamps = [f"coe_leg_undated:{k}" for k, (_, dt) in legs.items() if dt is None]      # ruling 29: the loading carries no date
    late = [k for k, (_, dt) in legs.items() if dt is not None and dt > T.date()]
    if archival:
        stamps.append(ARCHIVAL_STAMP)                                     # the after-T check is not applied to a pinned copy
        if archival.get("premium") == "external":
            stamps.append(EXTERNAL_STAMP)
    elif late:
        if not allow_after_T:
            raise DeskRefusal("coe_anchor_after_T", f"{late} dated after {T.date()}")
        stamps.append("anchor_after_T")
    loading, own, band = load[0], None, BETA_FORECAST_SD * erp
    if ticker is not None and not archival:
        own = (own_beta or beta_mod.own_beta)(ticker, T, online=online)
        raw_used, loading, src, w = beta_mod.blend(own["beta_own"], own.get("beta_se"), load[0])
        own = dict(own, version=beta_mod.BETA_VERSION, ticker=ticker, sector_loading=load[0], weight_own=w, tau2=beta_mod.TAU2,
                   beta_used_unclamped=raw_used, beta_used=loading, source=src)
        if src == "sector_only":
            stamps.append(f"beta_sector_only:{own['why']}")
        elif loading != raw_used:
            stamps.append(f"beta_clamped({raw_used:.3f})")
        band = half_width(loading, erp)                                   # of its own beta: a minimum makes nothing better known
        if insurer(sic) and loading < INSURER_BETA_MIN:
            stamps.append(f"beta_insurer_minimum({loading:.3f})")
            loading = INSURER_BETA_MIN
            own.update(beta_used=loading, insurer_minimum=INSURER_BETA_MIN)
        own.update(line_slope=slope(loading), beta_charged=charged(loading))
        loading = own["beta_charged"]
    places = None
    if ticker is not None and not archival:                               # B4 (2026-12-25): added to the rate, not multiplied by the beta
        try:
            _, places = country.of(ticker, closure_path().parent)
        except country.TableUnusable as e:
            raise DeskRefusal("coe_unavailable", f"missing ['country_premium']; {e}") from None
        if places["why"]:
            stamps.append(f"country_{places['why']}")
    r = max(rf, ga) + loading * erp + (places["points"] if places else 0.0)
    prov = {"version": COE_OWN_VERSION if own else COE_VERSION, "rf": rf, "rf_source": rf_src, "g_anchor": ga, "g_source": ga_src, "loading_adjusted": load[0],
            "loading_raw": load[1], "half_width": band, "closure_erp": erp, "closure_asof": str(erp_asof), "sector": sector, "stamps": stamps}
    if own:
        prov["beta"] = own
    if places:
        prov["country"] = places
    if ticker is not None and closure is None and not archival:
        prov["market_premium"] = erp_why
    if archival:
        prov["archival"] = dict(archival, legs_after_T=late)
        if archival.get("premium") == "external":
            prov["external_premium"] = erp_why
    return r, prov
