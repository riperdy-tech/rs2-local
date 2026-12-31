"""packet.py - the input contract `m3m.packet.v1` of qwen_c (SPEC_m3m_qwen_pipeline.md §3).

`build(ticker, T, screener_commit, online=..., verified_record=...)` freezes, for one ticker and one decision time T, the screener's row
(git blobs at a verified commit) and the company's own SEC documents (through sec_store) into one packet dict. `canonical_bytes` is the one
byte form a packet is stored and hashed in. `build` reads no clock: T is an argument. With online=False it gives byte-identical output
over the same store state and commit; the store is append-only and `get` serves the LATEST receipt of a url, so a later online fetch of a
submissions JSON changes what an offline build reads. The determinism gate is replay.py, which reads only the pinned bytes (get_pinned).

ELIGIBILITY. A filing is used only when effective_at(accepted_at(acceptanceDateTime)) <= T (policy SEC_POLICY, re-implemented from
m3l_sec_pit_asof.py; no cross-repository import). An ineligible filing that would otherwise have been chosen for a slot is listed in
`excluded` with its accession and effective_at.

EVIDENCE, in this fixed order (ids S0, then F1..., then P1..., sequential within their letter):
  S0 screener_row       identity and market fields of the stocks.json record only (S0_FIELDS), `key: value` lines (0 prints as 0);
                        Last_Updated is labelled as the price as-of. Nothing from factor_scores_dual_door.json is evidence: its blob
                        is pinned in the header for audit only
  F  statement          balance sheet, income statement, cash flows: FilingSummary R reports of the latest eligible 10-Q/10-K/20-F/40-F
  P  annual_section     Business, Risk Factors, MD&A of the latest eligible 10-K / 20-F / 40-F
  P  gc_note            that annual report's going-concern passages (v6), right after its sections
  P  quarterly_section  MD&A and Part II Item 1A of the latest eligible 10-Q accepted after that annual report
  P  gc_note            that 10-Q's going-concern passages (v6), right after its sections
  P  amendment          up to MAX_AMENDMENTS eligible 10-K/A, 10-Q/A, 20-F/A, 40-F/A accepted after that annual report, newest first:
                        the primary document from its first Item heading, at most AMENDMENT_CAP characters
  P  gc_note            each amendment's going-concern passages (v6), right after it
  P  release            the latest eligible 8-K Item 2.02 release: every EX-99.x exhibit of the filing (EX-99, EX-99.1, EX-99.2, ... in
                        exhibit order) read together to RELEASE_CAP (sec_primary.select_text rules); one accepted more than
                        RELEASE_MAX_DAYS before T is not used and is annotated release_stale
  P  six_k_interim      (v8) a foreign private issuer (annual report a 20-F or 40-F): the newest eligible 6-K accepted after that
                        annual report whose period of report ends >= SIX_K_PERIODIC_DAYS before its acceptance (an interim report),
                        its EX-99.x exhibits (the 6-K document itself when it has none) to RELEASE_CAP, as the release slot; (v13) or a
                        newer one that holds the results of a quarter or half-year though it is dated its own filing day (_newest_results)
  P  six_k              (v8) that issuer's other eligible 6-Ks of the OTHER_8K_DAYS before T accepted after the annual report, newest
                        first, at most MAX_SIX_K, each to OTHER_8K_CAP, as the other-8-K slot. Why (audit B 2026-11-07): such a filer
                        files no 10-Q or 8-K, so its interim results, deals and events reach the SEC only as 6-Ks; without them the
                        packet held nothing after the annual report (up to ~10 months: GSL, HAFN, GASS missed their H1 results)
  P  other_8k           (v12: and the 8-K with the terms of a purchase or merger still open, _open_deal) eligible 8-Ks of the OTHER_8K_DAYS before T with a listed item, newest first, at most MAX_OTHER_8K: the 8-K body,
                        one segment (its Item heading to the next Item heading) for each listed item of OTHER_8K_ITEMS, the segments
                        sharing OTHER_8K_CAP evenly (v6), then its EX-99.x exhibits in what remains. Contracts and other exhibits
                        (EX-1, EX-3, EX-4, EX-10, ...) are never used. The 8-K chosen for the release slot is one of these too when
                        it lists an item of OTHER_8K_ITEMS (an Item 4.02 beside its Item 2.02), release exhibit or none
A section is found only by its heading in the cleaned text and ends at the next item heading; a heading followed by under TOC_MIN_CHARS
characters before the next item heading is a table-of-contents entry and is skipped. A section or statement that cannot be found is an
annotation, never a guess and never a whole-document fallback. Every cut is marked with sec_primary.OMIT.

GOING-CONCERN NOTE (v6). The notes to the financial statements are outside every section, and a going-concern conclusion (ASC 205-40) is
written there. For the annual report, the 10-Q and each amendment of the packet, the paragraphs of the primary document that match
`going concern` or `substantial doubt` and are not already a line of that filing's sections in the packet, each with the paragraph before
and after, merged where they overlap, in document order, to GC_CAP characters (a gap between two passages is marked with sec_primary.OMIT). Over the cap the
passages with `substantial doubt` go first and, within each group, the later first (see gc_passages: the document-order cut kept the
forward-looking-statements preamble of a 10-K and lost its Going Concern note), and the passages left out are annotated
`gc_passages_omitted`. The match is neutral: it names two phrases and no class, label or outcome. A filing with no match is annotated
`gc_text_not_found: <accession>` (a normal outcome).

TRIMMING (_trim, v11). TOTAL_CAP applies to every item except the gc_notes. The event filings (EVENT_KINDS) are never cut: they are the newest
evidence and at most MAX_OTHER_8K + 1 + MAX_SIX_K items of OTHER_8K_CAP. Their room comes from the annual report's risk factors, down to
RISK_KEEP characters. What is still over the cap is cut from the END of the evidence list, as in v5: the release first, then the amendments,
the 10-Q's sections, the annual report's sections and the statements. Why (2026-12-26): once the cloud readers took a release of up to 60,000
characters, the event filings, last in the list, were the first to go: 140 of 301 published reads had lost some and 121 all of them.
The gc_notes are never cut by _trim; each is bounded by GC_CAP, so a packet holds at most
TOTAL_CAP + 4 * GC_CAP characters (about 66k tokens at runner.CHARS_PER_TOKEN, inside NUM_CTX). Why: in v6 the notes counted against
TOTAL_CAP, and on the DEV regression rebuild (CROSS_CHECK_O 6a, m3n/n7) they pushed out the event 8-Ks of PTHS (Item 4.02) and EONR
(Item 3.01), which v5 had carried. A supplement must not displace the time-critical evidence.

HEADER. `screener` carries the commit, the three blob shas and `verified_row`, the verified record's row as found (run_id, verdict, pair,
output_commit, run_updated_at). `builder_code` carries the sha256 of the builder's source files (line ends normalised to LF) and the
exchange_calendars and tzdata versions.

REFUSALS (PacketRefused; a degraded packet is never built): an excluded ticker; a screener commit that is not on a PASS / pair PASS row of
the verified record; a verified row without a readable GitHub `run_updated_at`, or with one after T; a T outside the trading calendar;
a ticker missing from that commit's stocks.json or from its factor profiles; no CIK; a screener commit dated after T; a T older than the
oldest row of the submissions' filings.recent (older filings are in filings.files, which v1 does not read).
A document that cannot be had (NotInStore offline, FetchFailed online, StoreCorrupt) raises too.
One exception (2026-11-19): an 8-K or 6-K whose full submission text is over the store's size cap (sec_store.TooLarge) is left out and
annotated `filing_too_large_not_read: <slot> <accession>`; the name is still built. Annual and quarterly reports still raise.

TWO REGIMES (SPEC_m3n_event_validation.md section 2; `regime` is a top-level field of every packet). `verified` (the default) is all of the
above. `archival_sec_acceptance_v1` builds a packet for a historical T from SEC documents under the same acceptance rule and the screener
commit that was the last to touch stocks.json at or before T (the frame). It is an archival reconstruction, never evidence about this
system's history. It differs from `verified` only here: no verified record is needed, read or accepted (`verified_record` is refused);
`screener` carries regime, `screener_commit_verified: false`, `commit_time_utc` (the commit's committer time, UTC Z) and `verified_row: null`;
a commit whose committer time is after T is refused (`frame_commit_after_T`), and so is one at which stocks.json does not exist
(`stocks_json_absent`); no factor profile is required (the factor blob is pinned if the commit has one, else null; it is audit-only in both
regimes); the CIK comes from the commit's cik_map.json, else from the `cik` argument (the packet records `cik_source` "cik_map" or
"argument"), and both present and unequal is refused (`cik_conflict`). The screener repository is passed in (the stock-screener
development checkout) and is read only through git. Evidence selection, the acceptance rule, the caps and the excluded tickers are the same.
"""
import argparse
import calendar
import hashlib
import html
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

import sec_guidance
import sec_primary
from sec_guidance import _has_item_202
from sec_primary import _is_text_exhibit, _items_list, _split_documents, _units, blocks_of, canonical, prefix_text, select_text

from qwen_c import sec_store

CONTRACT = "m3m.packet.v1"
BUILDER_VERSION = "m3m.packet.builder.v13"     # v13 2026-12-29: a foreign filer's results in a 6-K dated its own filing day are its interim report;
                                               # v12 2026-12-27: the 8-K with the terms of a purchase or merger not yet completed (_open_deal);
                                               # v11 2026-12-26: the event filings (other_8k, six_k) are never cut (_trim): 140 of 301 reads had
                                               #   lost some, the 8-K that said a sale was completed among them;
                                               # v10 2026-12-06: a 40-F's annual sections come from its exhibits (forty_f_sections);
                                               #   "Items 1. and 2." and "Description of Business" headings; a section titled
                                               #   without its item number (find_bare, annotated section_heading_without_item);
                                               # v9 2026-11-07 K2 v0.2 ruling 2: regime archival_sec_only_v1 (S0 from SEC and the price at T);
                                               # v8 2026-11-07 audit B: the six_k slot (a 20-F/40-F filer's 6-Ks after its annual report);
                                               # v7 2026-10-29: gc_notes outside TOTAL_CAP, so they never push out an 8-K (CROSS_CHECK_O 6a);
                                               # v6 2026-10-29: the going-concern note, the 8-K body shared across its listed items (WO_N6);
                                               # v5 2026-10-29: the release slot keeps its other items, reads every EX-99.x, Item 7.01 (WO_N5);
                                               # v4 2026-10-29: 8-K Item 1.02, the archival regime and the packet's `regime` (3N)
SEC_POLICY = "sec_acceptance_next_full_xnys_session_late_after_1730_plus_one_v1"
REGIME_VERIFIED = "verified"
REGIME_ARCHIVAL = "archival_sec_acceptance_v1"
REGIME_SEC_ONLY = "archival_sec_only_v1"        # v9: a historical T before any screener frame (K2): S0 is a row the caller builds
REGIMES = (REGIME_VERIFIED, REGIME_ARCHIVAL, REGIME_SEC_ONLY)
EXCLUDED_TICKERS = ("MG", "MOV", "SENEA", "SENEB")

REPO = Path(__file__).resolve().parent.parent
PACKETS_DIR = REPO / "cache" / "m3m" / "packets"

STOCKS_PATH = "public/data/stocks.json"
FACTOR_PATH = "public/data/factor_scores_dual_door.json"
CIK_MAP_PATH = "public/data/cik_map.json"

TOTAL_CAP = 140_000
STATEMENT_CAP = 8_000
RELEASE_CAP = 14_000
OTHER_8K_CAP = 4_000
GC_CAP = 6_000
OTHER_8K_DAYS = 120
MAX_OTHER_8K = 4
DEAL_LOOK = 3                    # v12: how many older Item 1.01 8-Ks are opened to find one that names a purchase or merger
DEAL = re.compile(r"agreement and plan of merger|merger agreement|business combination agreement|arrangement agreement|share exchange agreement"
                  r"|(?:stock|share|equity|asset|interest)s? purchase agreement|agreement to acquire", re.I)
OTHER_8K_ITEMS = ("1.01", "1.02", "1.03", "2.01", "2.03", "2.04", "2.06", "3.01", "4.01", "4.02", "5.02", "7.01", "8.01")
RELEASE_MAX_DAYS = 120
AMENDMENT_CAP = 4_000
MAX_AMENDMENTS = 2
SIX_K_FORMS = ("6-K", "6-K/A")
SIX_K_PERIODIC_DAYS = 7          # v8: a 6-K whose period of report ends >= 7 days before its acceptance is an interim report. Measured
                                 # 2026-11-07 on 1,091 6-Ks of 25 foreign private issuers since 2025: 960 at 0-6 days (event notices dated
                                 # the day they are filed), 131 at >= 20 days (interim reports), none at 7-19
MAX_SIX_K = 4                    # the event 6-Ks, as MAX_OTHER_8K
SIX_K_LOOK = 20                  # v13: how many 6-Ks dated their own filing day are opened to find the newest results among them
RESULTS_READ = 60_000            # ... and how much of each is read for it
RESULTS_PERIODS = 20             # a results report names its quarter or half-year this often and is full of figures, or its opening lines say what it is.
RESULTS_DIGITS = 0.05            # Measured 2026-12-29 on 269 such 6-Ks of 54 foreign filers: all 44 found are results, one report of 45 is missed, and no
RESULTS_PERIODS_SHORT = 10       # other notice is taken for one (two strategy days name a quarter 21 and 42 times, with under 5% digits)
_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_PERIOD = r"(?:(?:first|second|third|fourth|1st|2nd|3rd|4th)[- ](?:fiscal )?quarter|[1-4]Q ?'?(?:20)?2\d|Q[1-4]|(?:three|six|nine|3|6|9)[- ]months?(?: periods?)? ended|half[- ]year|first half|H[12])"
RESULTS_PERIOD = re.compile(rf"\b{_PERIOD}\b", re.I)
RESULTS_OPENING = re.compile(rf"\b{_PERIOD}\b.{{0,80}}\b(?:results|earnings)\b|\b(?:results|interim report)\b.{{0,80}}\b(?:{_PERIOD}|(?:three|six|nine)[- ]month)\b", re.I)
STATEMENT_NAMES = re.compile(r"(?:balance sheets?|cash flows?|income statements?|statements? of (?:\w+ ){0,3}(?:operations|income|profit|earnings|loss|financial position))", re.I)
TOC_MIN_CHARS = 1_500
SHORT_MIN_CHARS = 100            # a short section kept only as the last of two or more headings (find_section); an amendment's heading
MIN_TRIMMED = 600
EVENT_KINDS = ("other_8k", "six_k")     # never cut (v11)
RISK_KEEP = 14_000                       # the annual report's risk factors give the event filings their room down to this many characters

PERIODIC_FORMS = ("10-Q", "10-K", "20-F", "40-F")
ANNUAL_FORMS = ("10-K", "20-F", "40-F")
AMENDMENT_FORMS = ("10-K/A", "10-Q/A", "20-F/A", "40-F/A")
EIGHT_K_FORMS = ("8-K", "8-K/A")

# S0: the stocks.json fields printed, in this order, with their label (CROSS_CHECK_M ruling 3.1). Nothing else of the row is evidence.
S0_FIELDS = (("symbol", "symbol"), ("name", "name"), ("sector", "sector"), ("industry", "industry"), ("country", "country"),
             ("price", "price"), ("marketCap", "marketCap"), ("Last_Updated", "price as-of (Last_Updated, zone not stated)"),
             ("last_listed", "last_listed"))
VERIFIED_FIELDS = ("run_id", "verdict", "pair", "output_commit", "run_updated_at")
BUILDER_FILES = (("packet.py", Path(__file__)), ("sec_primary.py", Path(sec_primary.__file__)),
                 ("sec_guidance.py", Path(sec_guidance.__file__)))

EASTERN = ZoneInfo("America/New_York")
_CAL = []


class PacketError(Exception):
    pass


class PacketRefused(PacketError):
    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


# ---- the acceptance rule (m3l_sec_pit_asof.py, policy SEC_POLICY) --------------------------------------------------------------

def _calendar():
    if not _CAL:
        # explicit bounds: the library's default bounds are relative to today, and a build must not depend on the clock
        _CAL.append(xcals.get_calendar("XNYS", start="2005-01-01", end="2031-12-31"))
    return _CAL[0]


def accepted_at(value):
    """SEC acceptanceDateTime as UTC. A Z-suffixed clock has been reported both as UTC and as Eastern wall clock mislabeled Z; until a
    filing header corroborates it, the LATER reading is used so that a filing is never selected too early. A naive clock is Eastern."""
    if not isinstance(value, str) or not value:
        raise ValueError("SEC acceptanceDateTime missing")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=EASTERN).astimezone(timezone.utc)
    as_utc = dt.astimezone(timezone.utc)
    as_eastern_wall = dt.replace(tzinfo=None).replace(tzinfo=EASTERN).astimezone(timezone.utc)
    return max(as_utc, as_eastern_wall)


def _accepted_earliest(value):
    """The EARLIER reading of the same clock: used only to decide that a filing existed at T and so belongs in `excluded`."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=EASTERN).astimezone(timezone.utc)
    return min(dt.astimezone(timezone.utc), dt.replace(tzinfo=None).replace(tzinfo=EASTERN).astimezone(timezone.utc))


def effective_at(accepted_utc, calendar=None):
    """The open of the first full NYSE session after the acceptance's Eastern date; at or after 17:30 ET one more session. A policy proxy
    for public dissemination, never an observed first-public time."""
    return _effective_at(accepted_utc) if calendar is None else _effective(accepted_utc, calendar)


@lru_cache(maxsize=100_000)
def _effective_at(accepted_utc):
    """On the calendar of today: one valuation asks this of the same thousand filings some forty times."""
    return _effective(accepted_utc, _calendar())


def _effective(accepted_utc, calendar):
    loc = accepted_utc.astimezone(EASTERN)
    target = pd.Timestamp(loc.date() + timedelta(days=1))
    if target < calendar.first_session:          # 3N 2026-10-29: a pre-2005 filing (funds); effective by the calendar's first open, before any T
        return calendar.first_session_open.to_pydatetime().astimezone(timezone.utc)
    session = calendar.date_to_session(target, direction="next")
    if loc.time() >= time(17, 30):
        session = calendar.next_session(session)
    return calendar.session_open(session).to_pydatetime().astimezone(timezone.utc)


def check_T_in_calendar(T):
    """Refuses (T_outside_calendar) a T before the calendar's first session open, or so late that the policy cannot be applied to a
    filing accepted at T (its effective session lies past the calendar's end)."""
    cal = _calendar()
    if T < cal.first_session_open.to_pydatetime():
        raise PacketRefused("T_outside_calendar", f"T {_z(T)} is before the calendar's first session open {_z(cal.first_session_open)}")
    try:
        effective_at(T, cal)
    except (xcals.errors.DateOutOfBounds, xcals.errors.RequestedSessionOutOfBounds) as e:
        raise PacketRefused("T_outside_calendar", f"T {_z(T)}: a filing accepted at T has no session in the calendar ({e})") from e


def _z(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_T(T):
    """T as an aware UTC datetime of whole seconds (an ISO string or an aware datetime)."""
    dt = datetime.fromisoformat(T.replace("Z", "+00:00")) if isinstance(T, str) else T
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise ValueError("T must be a timezone-aware time")
    if dt.microsecond:
        raise ValueError("T must be whole seconds")
    return dt.astimezone(timezone.utc)


def t_compact(T):
    return parse_T(T).strftime("%Y%m%dT%H%M%SZ")


# ---- bytes, git and the screener ------------------------------------------------------------------------------------------------

def canonical_bytes(packet):
    return json.dumps(packet, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def packet_sha256(packet):
    return hashlib.sha256(canonical_bytes(packet)).hexdigest()


def _decode(data):
    """Document bytes as text: UTF-8 when they are valid UTF-8, else Windows-1252 (EDGAR HTML often carries raw 0x92 quote bytes)."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def screener_repo():
    """The screener clone, through paths.py (key `screener_publish_repo`, the dedicated clone; never a written path)."""
    import paths
    return paths.resolve("screener_publish_repo", paths.load_config())


def _git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if r.returncode != 0:
        raise PacketError(f"git {' '.join(args)} failed in {repo}: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return r.stdout


def _resolve_commit(repo, commit):
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{10,40}", commit):
        raise PacketRefused("screener_commit_invalid", f"{commit!r} is not 10 to 40 hex characters")
    return _git(repo, "rev-parse", "--verify", "--quiet", f"{commit.lower()}^{{commit}}").decode("ascii").strip()


def verified_row(rows, commit_full):
    """The first row of a check_new_runs record that verifies `commit_full`: verdict PASS, pair PASS, and output_commit (at least 10 hex
    characters) a prefix of the commit. Refuses when none does."""
    if not isinstance(rows, list):
        raise PacketRefused("screener_commit_not_verified", "the verified record is not a list of rows")
    for r in rows:
        if not isinstance(r, dict):
            continue
        oc = r.get("output_commit")
        if (r.get("verdict") == "PASS" and r.get("pair") == "PASS" and isinstance(oc, str)
                and re.fullmatch(r"[0-9a-fA-F]{10,40}", oc) and commit_full.startswith(oc.lower())):
            return r
    raise PacketRefused("screener_commit_not_verified", f"{commit_full} is on no PASS / pair PASS row of the verified record")


def pinned_row(row):
    """The verified row as the header pins it: VERIFIED_FIELDS as found (a field the row lacks is null)."""
    return {k: row.get(k) for k in VERIFIED_FIELDS}


def check_run_time(verified, T):
    """The run-time check of a pinned verified row (CROSS_CHECK_M 2.1): GitHub's `run_updated_at` (the end of the run that witnessed the
    commit) must be a zoned ISO time at or before T. Refuses when it is missing, unreadable or after T."""
    raw = verified.get("run_updated_at") if isinstance(verified, dict) else None
    try:
        at = datetime.fromisoformat(raw.replace("Z", "+00:00")) if isinstance(raw, str) and raw else None
    except ValueError:
        at = None
    if at is None or at.tzinfo is None:
        raise PacketRefused("verified_run_time_missing", f"the verified row has no readable zoned run_updated_at ({raw!r})")
    if at.astimezone(timezone.utc) > T:
        raise PacketRefused("verified_run_after_T", f"the verified run ended at {raw}, after T {_z(T)}")


def _fmt(v):
    """A JSON value as S0 prints it: 0 and 0.0 print as 0, null as null, a float in its shortest round-trip form."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return "0" if v == 0 else repr(v)
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "[" + ", ".join(_fmt(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {_fmt(x)}" for k, x in v.items()) + "}"
    return str(v)


def s0_lines(row):
    """The S0 lines of a stocks.json row: S0_FIELDS only, in their order; a field the row lacks prints as `absent`."""
    return [f"{label}: {_fmt(row[k]) if k in row else 'absent'}" for k, label in S0_FIELDS]


def _blob(repo, commit_full, path):
    """The bytes of `path` at `commit_full`, or None when the commit has no such file."""
    if subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{commit_full}:{path}"], capture_output=True).returncode != 0:
        return None
    return _git(repo, "show", f"{commit_full}:{path}")


def _blob_sha(repo, commit_full, path):
    return _git(repo, "rev-parse", f"{commit_full}:{path}").decode("ascii").strip()


def _stock_row(stocks_blob, ticker, commit_full):
    rows = [r for r in json.loads(stocks_blob) if isinstance(r, dict) and r.get("symbol") == ticker]
    if not rows:
        raise PacketRefused("ticker_not_in_stocks", f"{ticker} is not in {STOCKS_PATH} at {commit_full}")
    if len(rows) > 1:
        raise PacketError(f"{ticker} has {len(rows)} rows in {STOCKS_PATH} at {commit_full}")
    return rows[0]


def _s0_item(commit_full, row, stocks_blob):
    lines = [f"stocks.json record ({STOCKS_PATH} at {commit_full}), identity and market fields only:"] + s0_lines(row)
    return {"kind": "screener_row", "name": "screener_row", "title": "Screener row: identity and market fields of the stocks.json record",
            "source": {"git_commit": commit_full, "path": STOCKS_PATH}, "form": None, "period": None,
            "accepted_raw": None, "effective_at": None, "raw_sha256": hashlib.sha256(stocks_blob).hexdigest(),
            "text": canonical("\n".join(lines))}


def _map_cik(cmap_blob, ticker):
    """The ticker's 10-digit CIK in a cik_map.json blob ({ticker: cik} or {"map": {ticker: cik}}), or None."""
    cmap = json.loads(cmap_blob) or {}
    cmap = cmap.get("map") if isinstance(cmap.get("map"), dict) else cmap
    raw = cmap.get(ticker)
    return str(raw).strip().zfill(10) if raw and str(raw).strip().isdigit() else None


def _screener(repo, commit_full, ticker, require_profile=True):
    """(S0 item, header fields, cik) from the screener blobs at `commit_full`, or a refusal. `require_profile=False` (a request for one
    name, not the book) builds a name that is in stocks.json but not among the factor profiles, and says so in the header
    (`factor_profile: false`); the packet reads nothing from a profile, so only the header differs."""
    blobs, shas = {}, {}
    for path in (STOCKS_PATH, FACTOR_PATH, CIK_MAP_PATH):
        blobs[path] = _git(repo, "show", f"{commit_full}:{path}")
        shas[path] = _blob_sha(repo, commit_full, path)
    row = _stock_row(blobs[STOCKS_PATH], ticker, commit_full)
    profiles = (json.loads(blobs[FACTOR_PATH]) or {}).get("profiles")
    has_profile = isinstance(profiles, dict) and isinstance(profiles.get(ticker), dict)
    if not has_profile and require_profile:
        raise PacketRefused("ticker_not_in_factor_profiles", f"{ticker} has no profile in {FACTOR_PATH} at {commit_full}")
    cik = _map_cik(blobs[CIK_MAP_PATH], ticker)
    if not cik:
        raise PacketRefused("no_cik", f"{ticker} has no CIK in {CIK_MAP_PATH} at {commit_full}")
    header = {"commit": commit_full, "stocks_blob_sha": shas[STOCKS_PATH], "factor_blob_sha": shas[FACTOR_PATH],
              "cik_map_blob_sha": shas[CIK_MAP_PATH]}
    if not has_profile:
        header["factor_profile"] = False
    return _s0_item(commit_full, row, blobs[STOCKS_PATH]), header, cik


def _cik_argument(cik):
    """The `cik` argument as a 10-digit string, or a refusal (cik_invalid)."""
    c = str(cik).strip() if cik is not None and not isinstance(cik, bool) else ""
    if not c.isdigit() or not 0 < int(c) or len(c) > 10:
        raise PacketRefused("cik_invalid", f"the cik argument {cik!r} is not a CIK of up to 10 digits")
    return c.zfill(10)


def _screener_archival(repo, commit_full, ticker, cik_arg, commit_time):
    """(S0 item, header fields, cik, cik_source) of the archival regime: stocks.json is required at the commit; cik_map.json and the factor
    profiles are not (see the module docstring). `commit_time` is the commit's committer time (an aware datetime)."""
    stocks_blob = _blob(repo, commit_full, STOCKS_PATH)
    if stocks_blob is None:
        raise PacketRefused("stocks_json_absent", f"{STOCKS_PATH} is touched by no commit at or before {commit_full}")
    row = _stock_row(stocks_blob, ticker, commit_full)
    cmap_blob, factor_blob = _blob(repo, commit_full, CIK_MAP_PATH), _blob(repo, commit_full, FACTOR_PATH)
    map_cik = _map_cik(cmap_blob, ticker) if cmap_blob is not None else None
    arg_cik = _cik_argument(cik_arg) if cik_arg is not None else None
    if map_cik and arg_cik and map_cik != arg_cik:
        raise PacketRefused("cik_conflict", f"{CIK_MAP_PATH} at {commit_full} gives {map_cik} for {ticker}, the cik argument {arg_cik}")
    cik = map_cik or arg_cik
    if not cik:
        raise PacketRefused("no_cik", f"{ticker} has no CIK in {CIK_MAP_PATH} at {commit_full} and no cik argument was given")
    header = {"commit": commit_full, "stocks_blob_sha": _blob_sha(repo, commit_full, STOCKS_PATH),
              "factor_blob_sha": _blob_sha(repo, commit_full, FACTOR_PATH) if factor_blob is not None else None,
              "cik_map_blob_sha": _blob_sha(repo, commit_full, CIK_MAP_PATH) if cmap_blob is not None else None,
              "regime": REGIME_ARCHIVAL, "screener_commit_verified": False, "commit_time_utc": _z(commit_time), "verified_row": None}
    return _s0_item(commit_full, row, stocks_blob), header, cik, "cik_map" if map_cik else "argument"


def _sec_only_s0(ticker, s0_row):
    """(S0 item, header fields) of regime archival_sec_only_v1 (K2 v0.2 ruling 2): `s0_row` holds S0_FIELDS keys only, built by the
    caller from SEC records and the closing price at T (this builder fetches nothing for it); its symbol must be the ticker. The item
    keeps kind screener_row (the S0 slot) with its own title and first line, so the model is told no screener record exists."""
    if not isinstance(s0_row, dict) or s0_row.get("symbol") != ticker:
        raise PacketRefused("s0_row_invalid", f"the S0 row must be a dict whose symbol is {ticker}")
    extra_keys = sorted(set(s0_row) - {k for k, _ in S0_FIELDS})
    if extra_keys:
        raise PacketRefused("s0_row_invalid", f"the S0 row carries keys outside S0_FIELDS: {', '.join(extra_keys)}")
    blob = canonical_bytes(s0_row)
    lines = ["Identity and market fields at T (SEC records and the closing price at T; no screener record exists for this date):"
             ] + s0_lines(s0_row)
    item = {"kind": "screener_row", "name": "screener_row", "title": "Identity and market fields at T (no screener record)",
            "source": {"git_commit": None, "path": None}, "form": None, "period": None, "accepted_raw": None, "effective_at": None,
            "raw_sha256": hashlib.sha256(blob).hexdigest(), "text": canonical("\n".join(lines))}
    header = {"commit": None, "regime": REGIME_SEC_ONLY, "s0_source": "sec_and_price_at_T", "s0_row_sha256": hashlib.sha256(blob).hexdigest(),
              "screener_commit_verified": False, "verified_row": None}
    return item, header


# ---- SEC documents --------------------------------------------------------------------------------------------------------------

class _Inputs:
    """The document reader of one build: bytes by url, every url used recorded once, in first-use order, with the sha256 of its bytes."""

    def __init__(self, get):
        self._get = get
        self.used = []
        self._seen = {}

    def __call__(self, url):
        data = self._get(url)
        sha = hashlib.sha256(data).hexdigest()
        if url in self._seen:
            if self._seen[url] != sha:
                raise PacketError(f"{url} gave two different byte strings in one build")
        else:
            self._seen[url] = sha
            self.used.append({"url": url, "sha256": sha})
        return data


def _base(cik, accession):
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"


def _filing_rows(subs):
    """The recent filings of a submissions JSON, one dict each, with their acceptance read by the policy (an unreadable clock: None)."""
    rec = (subs.get("filings") or {}).get("recent") or {}
    forms = rec.get("form") or []
    out = []
    for i, form in enumerate(forms):
        def col(name):
            v = rec.get(name) or []
            return v[i] if i < len(v) else ""
        acc = col("accessionNumber")
        if not acc:
            continue
        raw = col("acceptanceDateTime")
        try:
            accepted, earliest = accepted_at(raw), _accepted_earliest(raw)
        except (ValueError, TypeError):
            accepted = earliest = None
        out.append({"form": form, "accession": acc, "filed": col("filingDate"), "report_date": col("reportDate") or None,
                    "items": col("items"), "primary_document": col("primaryDocument"), "accepted_raw": raw,
                    "accepted": accepted, "earliest": earliest, "effective": effective_at(accepted) if accepted else None})
    return out


def _pick(rows, pred, slot, T, excluded, notes, limit=1):
    """The newest `limit` eligible rows satisfying `pred`, newest first. A newer ineligible row that existed at T is listed in `excluded`;
    a row with an unreadable acceptance clock is never used and is annotated."""
    cands = [r for r in rows if pred(r)]
    for r in cands:
        if r["accepted"] is None:
            notes.append(f"acceptance_unreadable: {slot} {r['accession']}")
    cands = sorted([r for r in cands if r["accepted"] is not None], key=lambda r: (r["accepted"], r["accession"]), reverse=True)
    chosen = []
    for r in cands:
        if len(chosen) >= limit:
            break
        if r["effective"] <= T:
            chosen.append(r)
        elif r["earliest"] <= T:
            excluded.append({"slot": slot, "accession": r["accession"], "form": r["form"], "accepted_raw": r["accepted_raw"],
                             "effective_at": _z(r["effective"])})
    return chosen


def _evidence(kind, name, title, row, url, raw, text):
    return {"kind": kind, "name": name, "title": title, "source": {"accession": row["accession"], "url": url}, "form": row["form"],
            "period": row["report_date"], "accepted_raw": row["accepted_raw"], "effective_at": _z(row["effective"]),
            "raw_sha256": hashlib.sha256(raw).hexdigest(), "text": text}


# -- FilingSummary statements

_STATEMENTS = ("balance_sheet", "income_statement", "cash_flows")
_STATEMENT_TITLE = {"balance_sheet": "balance sheet", "income_statement": "income statement", "cash_flows": "cash flow statement"}
_INCOME_WORD = re.compile(r"\b(income|operations|earnings|profit or loss|loss)\b", re.I)


def _reports(summary_xml):
    """[(ShortName, HtmlFileName, MenuCategory)] of a FilingSummary.xml in file order (sec_primary._short_names plus the category)."""
    out = []
    for m in re.finditer(r"<Report\b[^>]*>(.*?)</Report>", summary_xml, flags=re.S | re.I):
        b = m.group(1)
        sn = re.search(r"<ShortName>(.*?)</ShortName>", b, flags=re.S | re.I)
        hf = re.search(r"<HtmlFileName>(.*?)</HtmlFileName>", b, flags=re.S | re.I)
        mc = re.search(r"<MenuCategory>(.*?)</MenuCategory>", b, flags=re.S | re.I)
        if sn and hf:
            out.append((html.unescape(re.sub(r"\s+", " ", sn.group(1))).strip(), hf.group(1).strip(),
                        mc.group(1).strip() if mc else None))
    return out


def _income_rank(name):
    """0: an income statement; 1: a statement of comprehensive income only (used when the filer has no separate one); None: neither."""
    n = re.sub(r"retained earnings", "", name, flags=re.I)
    if re.search(r"\b(equity|cash flows?|financial position|balance sheets?|deficit)\b", n, re.I):
        return None
    m = _INCOME_WORD.search(n)
    c = re.search(r"\bcomprehensive\b", n, re.I)
    if m and (c is None or m.start() < c.start()):
        return 0
    if c and m and not re.search(r"\bother\s+comprehensive\b", n, re.I):
        return 1
    return None


def pick_statements(summary_xml):
    """{name: (ShortName, HtmlFileName)} of the balance sheet, income statement and cash flows among the primary statements (MenuCategory
    "Statements" when the summary has categories), by ShortName, never a parenthetical or a details report; first match in file order."""
    reps = _reports(summary_xml)
    if any(c is not None for _, _, c in reps):
        reps = [r for r in reps if (r[2] or "").lower() == "statements"]
    reps = [r for r in reps if not re.search(r"parenthetical|\bdetails?\b|\btables?\b|polic(y|ies)", r[0], re.I)]
    out = {}
    for sn, hf, _ in reps:
        if "balance_sheet" not in out and re.search(r"balance sheets?|financial position|financial condition|statements? of condition", sn, re.I):
            out["balance_sheet"] = (sn, hf)
        if "cash_flows" not in out and re.search(r"cash flows?", sn, re.I):
            out["cash_flows"] = (sn, hf)
    for rank in (0, 1):
        for sn, hf, _ in reps:
            if "income_statement" not in out and _income_rank(sn) == rank:
                out["income_statement"] = (sn, hf)
    return out


def _flatten_report(raw_text):
    """An R report as sec_primary flattens a segment table: one line per table row (cells joined by ' | '), paragraphs as lines."""
    rows = []
    for k, c in blocks_of(raw_text):
        rows += c if k == "t" else [c]
    return "\n".join(rows)


def _statements(cik, row, fetch, notes):
    base = _base(cik, row["accession"])
    url = f"{base}/FilingSummary.xml"
    summary = _decode(fetch(url))
    picks = pick_statements(summary)
    out = []
    for name in _STATEMENTS:
        if name not in picks:
            notes.append(f"statement_not_found: {name} {row['accession']}")
            continue
        sn, hf = picks[name]
        if not hf.lower().endswith(".htm"):
            notes.append(f"statement_not_html: {name} {row['accession']} {hf}")
            continue
        rurl = f"{base}/{hf}"
        raw = fetch(rurl)
        text = canonical(prefix_text(_flatten_report(_decode(raw)), STATEMENT_CAP))
        if not text:
            notes.append(f"statement_not_found: {name} {row['accession']}")
            continue
        out.append(_evidence("statement", name, f"{row['form']} {_STATEMENT_TITLE[name]}: \"{sn}\" ({hf})", row, rurl, raw, text))
    return out


# -- sections of 10-K, 10-Q and 20-F

_SEP = r"[\s.:;—–\-|]*"
_AFTER = r"(?=\s*[.:;—–\-|]|\s+[A-Z\[(]|\s*$)"
_PART = r"(?:(?i:part)\s+[IVXivx]+\b" + _SEP + r")?"


def _item_re(num):
    return r"^\s*" + _PART + r"(?i:items?)\s*" + num + _AFTER


_ANY_ITEM = re.compile(_item_re(r"(?P<num>\d{1,2}[A-Za-z]?)(?:\s*(?:and|&|,)\s*\d{1,2}[A-Za-z]?)?"))
_MDNA = r"management\W{0,3}s?\s+discussion"

# form -> [(name, item number pattern (None: 20-F Item 3.D), the item's own number, title pattern, label, cap)]
SECTIONS = {
    "10-K": [("business", r"1\.?(?:\s*(?:(?i:and)|&|,)\s*2)?", "1", r"(?:description\s+of\s+(?:the\s+)?)?business", "Item 1 Business", 20_000),
             ("risk_factors", r"1[Aa]", "1A", r"risk\s+factors", "Item 1A Risk Factors", 30_000),
             ("mdna", r"7", "7", _MDNA, "Item 7 Management's Discussion and Analysis", 30_000)],
    "20-F": [("business", r"4", "4", r"information\s+on\s+the\s+company", "Item 4 Information on the Company", 20_000),
             ("risk_factors", None, "3", None, "Item 3.D Risk Factors", 30_000),
             ("mdna", r"5", "5", r"operating\s+and\s+financial\s+review", "Item 5 Operating and Financial Review and Prospects", 30_000)],
    "10-Q": [("quarterly_mdna", r"2", "2", _MDNA, "Part I Item 2 Management's Discussion and Analysis", 15_000),
             ("quarterly_risk_factors", r"1[Aa]", "1A", r"risk\s+factors", "Part II Item 1A Risk Factors", 8_000)],
}
SECTIONS["40-F"] = [(name, None, None, None, label, cap) for name, label, cap in (
    ("business", "Annual Information Form, Description of the Business", 20_000), ("risk_factors", "Annual Information Form, Risk Factors", 30_000),
    ("mdna", "Management's Discussion and Analysis", 30_000))]   # read from the exhibits (forty_f_sections), not from item headings
_RISK_3D = re.compile(r"^\s*(?:(?i:item)\s*)?(?:3\s*\.?\s*)?D\s*[.:\-—–]?\s*\|?\s*(?i:risk\s+factors)\s*(?:\|\s*\d+\s*)?$")


# A section whose heading has no item number (the item numbers only in the contents or in a cross-reference index at the end): its title
# as a whole line. Found 2026-12-06 in 20-F and 10-K filings whose sections were all annotated not found. Only tried when the item heading
# is not found, and annotated section_heading_without_item.
BARE = {"10-K": {"business": r"(?:description\s+of\s+(?:the\s+)?)?business(?:\s+and\s+properties)?", "risk_factors": r"risk\s+factors",
                 "mdna": _MDNA + r"\s+and\s+analysis(?:\s+of\s+financial\s+condition\s+and\s+results\s+of\s+operations)?"},
        "20-F": {"business": r"information\s+on\s+the\s+company|business\s+overview", "risk_factors": r"risk\s+factors",
                 "mdna": r"operating\s+and\s+financial\s+review(?:\s+and\s+prospects)?"}}
BARE_LINE_MAX = 150


def _bare_re(title):
    return re.compile(r"^\W*(?:" + title + r")\W*$", re.I)


def find_bare(lines, own, form, name):
    """(start, end) of a section from a whole-line title with no item number, or None. The first such title whose text before the next
    heading (an item heading of another item, or the bare title of another section of the form) is at least TOC_MIN_CHARS; with no next
    heading the section runs to the document's end (the item's cap cuts it). A contents row carries a page number and does not match."""
    titles = BARE.get(form) or {}
    if name not in titles:
        return None
    mine = _bare_re(titles[name])
    others = [_bare_re(t) for n, t in titles.items() if n != name]
    for i, l in enumerate(lines):
        if len(l) > BARE_LINE_MAX or not mine.match(l):
            continue
        end = next((j for j in range(i + 1, len(lines)) if _is_boundary(lines[j], own) or (len(lines[j]) <= BARE_LINE_MAX and any(r.match(lines[j]) for r in others))),
                   len(lines))
        if sum(len(x) + 1 for x in lines[i + 1:end]) >= TOC_MIN_CHARS:
            return i, end
    return None


def doc_lines(raw_text):
    """The cleaned lines of a document: one per paragraph, one per table row (sec_primary.blocks_of)."""
    out = []
    for k, c in blocks_of(raw_text):
        out += c if k == "t" else [c]
    return out


def _heading_at(lines, i, num, title):
    """The number of lines the heading at line i spans (1, or 2 when 'Item 7.' and its title are separate lines), or 0."""
    if num is None:
        return 1 if _RISK_3D.match(lines[i]) else 0
    head = _item_re(num) + _SEP + r"(?i:" + title + r")"
    if re.match(head, lines[i]):
        return 1
    if i + 1 < len(lines) and re.match(_item_re(num) + _SEP + r"$", lines[i]) and re.match(r"^\s*(?i:" + title + r")", lines[i + 1]):
        return 2
    return 0


def _is_boundary(line, own):
    """An item heading of ANOTHER item: a running page header that repeats the section's own item does not end the section."""
    m = _ANY_ITEM.match(line)
    return bool(m) and m.group("num").upper() != own


def find_section(lines, num, own, title):
    """(start, end) line indexes of a section: its heading through the line before the next heading of another item. The first heading
    whose body is at least TOC_MIN_CHARS characters is the section; a shorter one is a contents entry. When no heading has such a body, a
    short section is still the section when it is the LAST of at least two headings of the item (the first being the contents entry) and
    its body holds at least SHORT_MIN_CHARS characters: a 10-Q's one-sentence "no material changes" Item 1A (audit 2026-10-29). A heading
    with no later item heading has no end and is skipped. None when nothing qualifies: not found, never a guess."""
    hits = []
    for i in range(len(lines)):
        n = _heading_at(lines, i, num, title)
        if not n:
            continue
        end = next((j for j in range(i + n, len(lines)) if _is_boundary(lines[j], own)), None)
        if end is None:
            continue
        body = sum(len(l) + 1 for l in lines[i + n:end])
        if body >= TOC_MIN_CHARS:
            return i, end
        hits.append((i, end, body))
    if len(hits) >= 2 and hits[-1][2] >= SHORT_MIN_CHARS:
        return hits[-1][0], hits[-1][1]
    return None


# -- a 40-F's annual sections. Its primary document is a cover and a list of exhibits: the annual information form (business, risk
# factors) and the MD&A are EX-99 exhibits, in no fixed order (found 2026-12-06: all five 40-F filers had no annual section in their
# packets). Each long EX-99 document is named by the first of three titles it carries; the MD&A exhibit is read from its start.

_DOC_TITLES = (("mdna", re.compile(_MDNA + r"\s+(?:and|&)\s+analysis", re.I)), ("aif", re.compile(r"annual\s+information\s+form", re.I)),
               ("statements", re.compile(r"consolidated\s+financial\s+statements|statements?\s+of\s+financial\s+position", re.I)))
EXHIBIT_MIN_CHARS = 50_000      # an annual information form, an MD&A or financial statements; a consent or a certification is far shorter
_AIF_HEADINGS = {"business": [r"(?:general\s+)?description\s+of\s+(?:the\s+)?(?:\w+\s+)?business|narrative\s+description(?:\s+of\s+the\s+business)?",
                              r"business\s+of\s+the\s+company|general\s+development\s+of\s+(?:the\s+)?business"],     # in order of preference
                 "risk_factors": [r"risk\s+factors"]}


def exhibit_kind(lines):
    """'mdna', 'aif' or 'statements': the title found on the earliest line of a document (an MD&A cites the annual information form
    further down, and the form cites the MD&A), or None."""
    hits = [(next((i for i, l in enumerate(lines) if r.search(l)), None), k) for k, r in _DOC_TITLES]
    hits = [(i, n, k) for n, (i, k) in enumerate(hits) if i is not None]
    return min(hits)[2] if hits else None


def aif_section(lines, name):
    """(start, end) of a section of an annual information form, or None. A heading is a whole line (no page number: a contents row has
    one); the section is the first such heading whose text before the next heading of any section is at least TOC_MIN_CHARS, preferring
    the first pattern of the section's list; it ends at the next heading of another section, else at the document's end."""
    heads = {n: [re.compile(r"^\W*(?:" + p + r")\W*$", re.I) for p in ps] for n, ps in _AIF_HEADINGS.items()}
    every = [i for i, l in enumerate(lines) if any(r.match(l) for rs in heads.values() for r in rs)]
    for r in heads[name]:
        for i in (i for i, l in enumerate(lines) if r.match(l)):
            nxt = next((j for j in every if j > i), len(lines))
            if sum(len(l) + 1 for l in lines[i + 1:nxt]) >= TOC_MIN_CHARS:
                other = next((j for j in every if j > i and not any(x.match(lines[j]) for x in heads[name])), len(lines))
                return i, other
    return None


def forty_f_sections(cik, row, fetch, kind, notes):
    """The annual sections of a 40-F from its full submission: business and risk factors from the annual information form exhibit
    (aif_section), the MD&A from its exhibit. A section not found is annotated section_not_found, as for any annual report."""
    url = f"{_base(cik, row['accession'])}/{row['accession']}.txt"
    raw = _submission(fetch, url, row, notes, "annual")
    docs = {}
    for dtype, fname, text, _ in (_split_documents(_decode(raw), with_description=True) if raw is not None else []):
        if dtype.upper().startswith("EX-99") and len(text) >= EXHIBIT_MIN_CHARS:
            lines = doc_lines(text)
            docs.setdefault(exhibit_kind(lines), (dtype, fname, text, lines))
    out = []
    for name, _, _, _, label, cap in SECTIONS["40-F"]:
        doc = docs.get("mdna" if name == "mdna" else "aif")
        hit = None if doc is None else (0, len(doc[3])) if name == "mdna" else aif_section(doc[3], name)
        if hit is None:
            notes.append(f"section_not_found: {name} {row['accession']}")
            continue
        dtype, fname, text, lines = doc
        out.append(_evidence(kind, name, f"{row['form']} {dtype} {label}", row, f"{_base(cik, row['accession'])}/{fname}", text.encode("utf-8"),
                             canonical(prefix_text(canonical("\n".join(lines[hit[0]:hit[1]])), cap))))
    return out


def _sections(cik, row, fetch, kind, notes):
    if row["form"] == "40-F":
        return forty_f_sections(cik, row, fetch, kind, notes)
    if not row.get("primary_document"):
        for name, *_ in SECTIONS[row["form"]]:
            notes.append(f"section_not_found: {name} {row['accession']}")
        return []
    url = f"{_base(cik, row['accession'])}/{row['primary_document']}"
    raw = fetch(url)
    lines = doc_lines(_decode(raw))
    out = []
    for name, num, own, title, label, cap in SECTIONS[row["form"]]:
        hit = find_section(lines, num, own, title)
        if hit is None:
            hit = find_bare(lines, own, row["form"], name)
            if hit is not None:
                notes.append(f"section_heading_without_item: {name} {row['accession']}")
        if hit is None:
            notes.append(f"section_not_found: {name} {row['accession']}")
            continue
        text = canonical(prefix_text(canonical("\n".join(lines[hit[0]:hit[1]])), cap))
        out.append(_evidence(kind, name, f"{row['form']} {label}", row, url, raw, text))
    return out


# -- 8-Ks

def _eight_k_docs(raw):
    docs = []
    for dtype, fname, text, desc in _split_documents(_decode(raw), with_description=True):
        if _is_text_exhibit(dtype, fname):
            docs.append({"type": dtype, "filename": fname, "raw": text, "description": desc})
    return docs


_EX99_NUMBER = re.compile(r"^EX-99(?:\.0*(\d+))?$", re.I)


def _release_docs(docs):
    """The release exhibits of an 8-K: every EX-99.x text document (EX-99, EX-99.1, EX-99.01, EX-99.2, ...), in exhibit order (EX-99, then
    by number; a type of another shape after them, in file order). A qwen_c-local reader: sec_primary._release_doc hard-codes EX-99.1,
    EX-99.01 and EX-99 and returns the first of them, so a shareholder letter or a presentation in EX-99.2 was never read (builder v5)."""
    def key(n_d):
        n, d = n_d
        m = _EX99_NUMBER.match(d["type"].strip())
        return (0, int(m.group(1)) if m and m.group(1) else 0, n) if m else (1, 0, n)
    return [d for _, d in sorted(((n, d) for n, d in enumerate(docs) if d["type"].upper().startswith("EX-99") and "raw" in d), key=key)]


def _submission(fetch, url, row, notes, slot):
    """The full submission text of an 8-K or 6-K, or None where it is over the store's size cap: the filing is then left out of the packet and
    annotated filing_too_large_not_read (one oversized exhibit file no longer refuses the whole name; the annual and quarterly reports are
    read from their primary documents, not from here, and still refuse)."""
    try:
        return fetch(url)
    except sec_store.TooLarge:
        notes.append(f"filing_too_large_not_read: {slot} {row['accession']}")
        return None


def _flag_truncated(text, row, cap, notes, flag):
    """NC10b: a release or interim report still cut at `cap` is annotated release_truncated. Only where the caller chose a cap (`flag`):
    the default build's annotations, and so its bytes, are unchanged."""
    if flag and sec_primary.OMIT_RE.search(text):
        notes.append(f"release_truncated: {row['accession']} cut at {cap} characters")


def _release(cik, row, fetch, notes, cap=RELEASE_CAP, flag_truncated=False):
    """The release item: every EX-99.x exhibit (_release_docs) read as one document, to RELEASE_CAP by sec_primary.select_text. The title names
    the exhibits the kept text reaches: those with a selection unit whose first 40 characters are in it (every exhibit, when the
    text fits). A filing with no readable EX-99.x exhibit is annotated release_exhibit_not_found."""
    url = f"{_base(cik, row['accession'])}/{row['accession']}.txt"
    raw = _submission(fetch, url, row, notes, "release")
    if raw is None:
        return []
    docs = _release_docs(_eight_k_docs(raw))
    blocks = [(d, blocks_of(d["raw"])) for d in docs]
    text = canonical(select_text([b for _, bs in blocks for b in bs], cap))
    if not text:
        notes.append(f"release_exhibit_not_found: {row['accession']}")
        return []
    _flag_truncated(text, row, cap, notes, flag_truncated)
    used = [f"{d['type']} {d['filename']}" for d, bs in blocks if any(canonical(t)[:40] in text for _, t in _units(bs) if canonical(t))]
    return [_evidence("release", "earnings_release", f"{row['form']} Item 2.02 earnings release ({', '.join(used)})", row, url, raw, text)]


def _six_k(cik, row, fetch, notes, kind, cap, flag_truncated=False):
    """A six_k_interim or six_k item (v8): a 6-K's EX-99.x exhibits (_release_docs order), else the 6-K document itself, read as one
    document to `cap` by sec_primary.select_text. The interim slot is chosen by the period-of-report gap or by _newest_results (v13), the
    event slots by date. A filing with no readable text is annotated six_k_text_not_found."""
    url = f"{_base(cik, row['accession'])}/{row['accession']}.txt"
    raw = _submission(fetch, url, row, notes, kind)
    if raw is None:
        return []
    all_docs = _eight_k_docs(raw)
    docs = _release_docs(all_docs) or [d for d in all_docs if d["type"].upper() in SIX_K_FORMS]
    blocks = [(d, blocks_of(d["raw"])) for d in docs]
    text = canonical(select_text([b for _, bs in blocks for b in bs], cap))
    if not text:
        notes.append(f"six_k_text_not_found: {row['accession']}")
        return []
    _flag_truncated(text, row, cap, notes, flag_truncated)
    used = [f"{d['type']} {d['filename']}" for d, bs in blocks if any(canonical(t)[:40] in text for _, t in _units(bs) if canonical(t))]
    label = "interim report" if kind == "six_k_interim" else "report"
    return [_evidence(kind, kind, f"{row['form']} {label} ({', '.join(used)})", row, url, raw, text)]


def _six_k_periodic(row):
    """v8: the 6-K's period of report ends >= SIX_K_PERIODIC_DAYS before its acceptance (an interim report, not an event notice)."""
    try:
        return (row["accepted"].date() - date.fromisoformat(row["report_date"])).days >= SIX_K_PERIODIC_DAYS
    except (TypeError, ValueError, AttributeError):
        return False


def is_results(text):
    """v13: whether a 6-K's text is a company's results for a quarter or half-year: it names the period often, and it is full of figures or
    its opening lines say so; a short one names it less often and names its statements. A foreign filer may date such a filing the day it is
    filed (25 of 44 did), as it dates an event notice."""
    n = len(RESULTS_PERIOD.findall(text))
    if n >= RESULTS_PERIODS and sum(c.isdigit() for c in text) >= RESULTS_DIGITS * len(text):
        return True
    return RESULTS_OPENING.search(re.sub(r"\s+", " ", text[:3_000])) is not None and (n >= RESULTS_PERIODS or n >= RESULTS_PERIODS_SHORT and _statement_kinds(text) >= 2)


def _statement_kinds(text):
    """How many different financial statements a text names."""
    return len({re.sub(r"\W+", " ", m.lower())[-12:] for m in STATEMENT_NAMES.findall(text)})


def results_period(text, accepted):
    """The month end a results report is for (YYYY-MM-DD): of the month ends 7 to 200 days before its acceptance the newest that the text names at least
    twice, else None. Such a filing's own period of report is its filing day."""
    seen = {}
    for m, d, y in [(m, d, y) for m, d, y in re.findall(r"\b([A-Z][a-z]{2,8})\.? (\d{1,2}),? (20\d\d)\b", text)] + [(m, d, y) for d, m, y in re.findall(r"\b(\d{1,2}) ([A-Z][a-z]{2,8})\.?,? (20\d\d)\b", text)]:
        k = _MONTHS.get(m[:3].lower())
        if k and int(d) == calendar.monthrange(int(y), k)[1]:
            seen[date(int(y), k, int(d))] = seen.get(date(int(y), k, int(d)), 0) + 1
    ends = [e for e, n in seen.items() if n >= 2 and SIX_K_PERIODIC_DAYS <= (accepted.date() - e).days <= 200]
    return max(ends).isoformat() if ends else None


def six_k_text(cik, row, fetch):
    """The text of a 6-K, up to RESULTS_READ of each document."""
    return "\n".join(e["text"] for e in _six_k(cik, row, fetch, [], "six_k_interim", RESULTS_READ))


def six_k_results_text(cik, row, fetch):
    """v13: the text of a 6-K that holds results (is_results), else None."""
    text = six_k_text(cik, row, fetch)
    return text if is_results(text) else None


def _newest_results(cik, rows, since, T, fetch):
    """v13: (row, period end) of the newest eligible 6-K accepted after `since` (all where None) that is dated its own filing day and holds results
    (is_results), or None. Of several of one day (a release and the report itself) the one with the most kinds of statement, then the longest; the
    period end is its own, or another's of that day where it names none."""
    best, end = None, None
    for r in _pick(rows, lambda r: r["form"] in SIX_K_FORMS and not _six_k_periodic(r) and (since is None or r["accepted"] is None or r["accepted"] > since),
                   "six_k_interim", T, [], [], limit=SIX_K_LOOK):
        if best and r["accepted"].date() != best[1]["accepted"].date():
            break
        text = six_k_results_text(cik, r, fetch)
        if text:
            rank, own = (_statement_kinds(text), len(text)), results_period(text, r["accepted"])
            end = end or own
            if best is None or rank > best[0]:
                best = (rank, r, own)
    return best and (best[1], best[2] or end)


def interim_row(cik, rows, after, T, fetch, excluded, notes):
    """The 6-K that stands for a foreign filer's interim report, or None: the newest eligible one after `after` with the period-of-report gap; of several for that
    period (v13: a letter or a notice may follow the report) the one with the most kinds of statement, then the longest; or results of a later period dated their
    own filing day (_newest_results), with that period as its report_date."""
    found = _pick(rows, lambda r: r["form"] in SIX_K_FORMS and (r["accepted"] is None or r["accepted"] > after) and _six_k_periodic(r), "six_k_interim", T, excluded, notes, limit=SIX_K_LOOK)
    same = [r for r in found if r["report_date"] == found[0]["report_date"]]
    if len(same) > 1:
        texts = {r["accession"]: six_k_text(cik, r, fetch) for r in same}
        same = [max(same, key=lambda r: (_statement_kinds(texts[r["accession"]]), len(texts[r["accession"]])))]
    newer = _newest_results(cik, rows, same[0]["accepted"] if same else after, T, fetch)
    if newer and not (same and newer[1] and newer[1] <= same[0]["report_date"]):
        return dict(newer[0], report_date=newer[1] or newer[0]["report_date"])
    return same[0] if same else None


def _item_head(items):
    """The heading of an item the filing lists (`Item 1.01`, `ITEM 8.01.`, `Items 1.01 and 2.03`, a table row `Item 8.01. | Other Events.`)."""
    return re.compile(r"^\s*(?i:items?)\s*(?:%s)(?!\d)(?:\s*(?:,|and|&)\s*\d{1,2}\.\d{2})*" % "|".join(re.escape(i) for i in items))


def eight_k_body_lines(lines, items):
    """The lines of an 8-K body from its first heading of an item the filing lists (`Item 1.01`, `ITEM 8.01.`, `Items 1.01 and 2.03`, a
    table row `Item 8.01. | Other Events.`), or None when the body has no such heading: the cover page is never used."""
    if not items:
        return None
    head = _item_head(items)
    start = next((n for n, l in enumerate(lines) if head.match(l)), None)
    return None if start is None else lines[start:]


def eight_k_item_segments(lines, items):
    """[(the item numbers of the heading, the lines)] of an 8-K body, one segment for each heading of an item the filing lists: from that
    heading to the line before the next such heading (the last to the end). The lines before the first heading are in no segment."""
    if not items:
        return []
    head = _item_head(items)
    marks = [(n, re.findall(r"\d{1,2}\.\d{2}", m.group(0))) for n, l in enumerate(lines) for m in [head.match(l)] if m]
    return [(nums, lines[n:marks[k + 1][0] if k + 1 < len(marks) else len(lines)]) for k, (n, nums) in enumerate(marks)]


def _share(texts, cap):
    """The texts cut to share `cap` characters (one newline between texts) evenly: the shortest first, each taking what it needs up to an equal
    share of what is left, so that space a text does not use passes to the longer ones. A text over its share is cut by prefix_text."""
    budget, left, alloc = cap - (len(texts) - 1), len(texts), {}
    for i in sorted(range(len(texts)), key=lambda i: (len(texts[i]), i)):
        alloc[i] = min(len(texts[i]), budget // left)
        budget -= alloc[i]
        left -= 1
    return [prefix_text(t, alloc[i]) for i, t in enumerate(texts)]


def _other_8k(cik, row, fetch, notes):
    """The other-8-K item (CROSS_CHECK_M 6.1b): the 8-K body, then the EX-99.x exhibits in file order, to OTHER_8K_CAP. The body is one segment
    for each listed item of OTHER_8K_ITEMS (eight_k_item_segments), which share OTHER_8K_CAP evenly (_share; builder v6: a long Item 1.01 no
    longer cuts off the Item 2.04 after it); a body with no heading of such an item is read from its first listed Item heading, as in v5.
    The exhibits fill what the body leaves. No other exhibit is read: contracts (EX-1, EX-3, EX-4, EX-10) and everything else are never used."""
    url = f"{_base(cik, row['accession'])}/{row['accession']}.txt"
    raw = _submission(fetch, url, row, notes, "other_8k")
    if raw is None:
        return []
    docs = _eight_k_docs(raw)
    its = _items_list(row["items"])
    parts = []                                                  # (label, canonical text)
    body = next((d for d in docs if d["type"].upper() in EIGHT_K_FORMS), None)
    lines = doc_lines(body["raw"]) if body is not None else []
    body_lines = eight_k_body_lines(lines, its) if body is not None else None
    exhibits = []
    for d in docs:
        if d["type"].upper().startswith("EX-99"):
            t = canonical("\n".join(doc_lines(d["raw"])))
            if t:
                exhibits.append((d["type"], t))
    if body_lines is None:
        notes.append(f"8k_item_heading_not_found: {row['accession']}")
    else:
        segments = [canonical("\n".join(ls)) for nums, ls in eight_k_item_segments(lines, its) if set(nums) & set(OTHER_8K_ITEMS)]
        segments = [t for t in segments if t] or [canonical("\n".join(body_lines))]
        if sum(len(t) for t in segments) + len(segments) - 1 + sum(len(t) + 1 for _, t in exhibits) > OTHER_8K_CAP:
            reserve = len(sec_primary.OMIT.format(n=1_000_000)) + 1 if exhibits else 0         # the final cut then leaves the body whole
            segments = _share(segments, OTHER_8K_CAP - reserve)
        if "\n".join(segments):
            parts.append((f"{body['type']} body", "\n".join(segments)))
    parts += exhibits
    if not parts:
        notes.append(f"8k_text_not_found: {row['accession']}")
        return []
    full = "\n".join(t for _, t in parts)
    text = canonical(prefix_text(full, OTHER_8K_CAP))
    kept = len(full) if len(full) <= OTHER_8K_CAP else text.rfind("\n")    # a cut text ends "\n" + the OMIT marker
    used, at = [], 0
    for label, t in parts:                                      # the title names only the documents the kept text reaches
        if at < kept:
            used.append(label)
        at += len(t) + 1
    return [_evidence("other_8k", "other_8k", f"{row['form']} Item{'s' if len(its) != 1 else ''} {', '.join(its)} ({', '.join(used)})",
                      row, url, raw, text)]


def _item_text(text, item):
    """The part of an 8-K's text under one item's heading, to the next item's; the whole text where that heading is not found, stands alone (two
    headings over one text) or a line under it takes in another item by reference. A heading starts its line; "as reported in Item 1.01" is none."""
    m = re.search(rf"^[ \t]*Item\s*{re.escape(item)}\b.*?(?=^[ \t]*Items?\s*\d\.\d\d\b|\Z)", text, re.I | re.S | re.M)
    under = [x for x in m.group(0).split("\n")[1:] if x.strip()] if m else []
    takes_in = any(re.search(r"\bincorporat(?:e|es|ed|ing)\b.{0,60}\breference\b", x, re.I) and re.search(rf"\bItems?\s*(?!{re.escape(item)})\d\.\d\d\b", x, re.I) for x in under)
    return m.group(0) if under and not takes_in else text


def _open_deal(cik, rows, shown, after, T, fetch, notes):
    """v12 (2026-12-27): the terms of a purchase or merger still open. A deal takes four to nine months, and the 8-K that gives its price leaves the
    OTHER_8K_DAYS before it is done: a bank's read had to guess how many shares it would issue. The newest Item 1.01 8-K since the annual report that is
    not shown already and names such an agreement; none when it or an 8-K after it reports a completion (Item 2.01), or an 8-K after it the end of such an
    agreement (Item 1.02 is most often a repaid loan's, so its text is read). A deal signed before the annual report is told there."""
    has = lambda r, item: r["form"] in EIGHT_K_FORMS and item in _items_list(r["items"])                                    # noqa: E731
    old = _pick(rows, lambda r: has(r, "1.01") and r["accession"] not in shown and r["accepted"] is not None and (after is None or r["accepted"] > after),
                "other_8k", T, [], [], limit=DEAL_LOOK)
    known = [r for r in rows if r["accepted"] is not None and r["effective"] <= T]
    for r in old:
        if any(has(x, "2.01") and x["accepted"] >= r["accepted"] for x in known):
            continue
        ends = [x for x in known if has(x, "1.02") and x["accepted"] > r["accepted"]]
        if any(DEAL.search(_item_text(e["text"], "1.02")) for x in ends for e in _other_8k(cik, x, fetch, [])):
            continue
        said = []
        found = _other_8k(cik, r, fetch, said)
        if found and DEAL.search(found[0]["text"]):
            notes += said
            return found
    return []


def amendment_lines(lines):
    """The lines of an amendment from its first Item heading, or None; from an EXPLANATORY NOTE heading instead when one comes before that
    Item heading (the note says why the amendment was filed, e.g. only to add an auditor report's date: without it an amended Item 8 reads
    like a restatement; audit 2026-10-29). A heading followed by under SHORT_MIN_CHARS characters before the next heading of another item
    is a contents entry, not the heading, and is skipped; a heading with no later item heading runs to the end."""
    for i, l in enumerate(lines):
        m = _ANY_ITEM.match(l)
        if not m:
            continue
        own = m.group("num").upper()
        end = next((j for j in range(i + 1, len(lines)) if _is_boundary(lines[j], own)), len(lines))
        if sum(len(x) + 1 for x in lines[i + 1:end]) >= SHORT_MIN_CHARS:
            note = next((j for j in range(i) if _EXPLANATORY.match(lines[j])), None)
            return lines[note if note is not None else i:]
    return None


_EXPLANATORY = re.compile(r"^\s*(?i:explanatory\s+note)\s*[.:]?\s*$")


def _amendment(cik, row, fetch, notes):
    """An amendment item (CROSS_CHECK_M 6.2a): the primary document from its first Item heading, at most AMENDMENT_CAP characters."""
    if not row.get("primary_document"):
        notes.append(f"amendment_text_not_found: {row['form']} {row['accession']}")
        return []
    url = f"{_base(cik, row['accession'])}/{row['primary_document']}"
    raw = fetch(url)
    body = amendment_lines(doc_lines(_decode(raw)))
    text = canonical(prefix_text(canonical("\n".join(body)), AMENDMENT_CAP)) if body else ""
    if not text:
        notes.append(f"amendment_text_not_found: {row['form']} {row['accession']}")
        return []
    return [_evidence("amendment", "amendment", f"{row['form']} amendment, from its first Item heading", row, url, raw, text)]


# -- the going-concern note

_GC_RE = re.compile(r"going\s+concern|substantial\s+doubt", re.I)
_SUBSTANTIAL_DOUBT = re.compile(r"substantial\s+doubt", re.I)
_GAP_ROOM = len(sec_primary.OMIT.format(n=1_000_000)) + 1


def gc_passages(lines, shown=(), cap=GC_CAP):
    """(text, passages found, passages kept) of the going-concern passages of a document's lines. A passage is a line matching `going concern`
    or `substantial doubt` that is not one of the lines in `shown` (the filing's sections already in the packet), with the line before and the
    line after; passages that overlap or touch are one. Over `cap` characters whole passages are kept, those with `substantial doubt` (the
    wording of the ASC 205-40 conclusion) before the rest and, within each, the later first (the notes to the financial statements come
    after the sections and are what the sections lack); the text is in document order, with a sec_primary.OMIT marker over the lines between
    two passages. A document at or under `cap` keeps every passage, in document order. ('', 0, 0) when no line matches."""
    spans = []                                                   # [first line, line after the last, has `substantial doubt`]
    for i, l in enumerate(lines):
        if _GC_RE.search(l) and l.strip() not in shown:
            lo, hi, strong = max(0, i - 1), min(len(lines), i + 2), bool(_SUBSTANTIAL_DOUBT.search(l))
            if spans and lo <= spans[-1][1]:
                spans[-1][1], spans[-1][2] = hi, spans[-1][2] or strong
            else:
                spans.append([lo, hi, strong])
    kept, used = [], 0
    for s in sorted(reversed(spans), key=lambda s: not s[2]):
        room = sum(len(x) + 1 for x in lines[s[0]:s[1]]) + _GAP_ROOM
        if used + room <= cap:
            kept.append(s)
            used += room
    if spans and not kept:                                       # one passage over the cap: the caller cuts it
        kept = [sorted(reversed(spans), key=lambda s: not s[2])[0]]
    kept.sort()
    out = []
    for k, (lo, hi, _) in enumerate(kept):
        if k:
            out.append(sec_primary.OMIT.format(n=sum(len(x) + 1 for x in lines[kept[k - 1][1]:lo])))
        out += lines[lo:hi]
    return "\n".join(out), len(spans), len(kept)


def _gc_note(cik, row, fetch, shown_items, notes):
    """The going-concern item of a filing (builder v6): gc_passages of its primary document, to GC_CAP characters. `shown_items` are the
    filing's section items in the packet; their lines are not repeated. A filing with no match is annotated gc_text_not_found; passages left
    out for the cap are annotated gc_passages_omitted."""
    shown = {l for it in shown_items for l in it["text"].split("\n")}
    if not row.get("primary_document"):
        notes.append(f"gc_text_not_found: {row['accession']}")
        return []
    url = f"{_base(cik, row['accession'])}/{row['primary_document']}"
    raw = fetch(url)
    text, found, kept = gc_passages(doc_lines(_decode(raw)), shown)
    text = canonical(prefix_text(canonical(text), GC_CAP))
    if not text:
        notes.append(f"gc_text_not_found: {row['accession']}")
        return []
    if kept < found:
        notes.append(f"gc_passages_omitted: {row['accession']} kept {kept} of {found} (over {GC_CAP} characters)")
    return [_evidence("gc_note", "gc_note", f"{row['form']} going concern and liquidity passages", row, url, raw, text)]


# ---- trimming, ids and the build ------------------------------------------------------------------------------------------------

def _trim(items, notes):
    """TOTAL_CAP characters of evidence text, gc_notes not counted and never cut, event filings counted and never cut (v11; see TRIMMING): the annual
    risk factors give the event filings their room, then the other items are cut in reverse order of the evidence list, each cut annotated; an item
    that would keep under MIN_TRIMMED characters is left out."""
    events = sum(len(i["text"]) for i in items if i["kind"] in EVENT_KINDS)
    risks = [(i, max(0, min(events, len(i["text"]) - RISK_KEEP))) for i in items if (i["kind"], i["name"]) == ("annual_section", "risk_factors")]
    for it, most in risks + [(i, None) for i in reversed(items) if i["kind"] not in ("gc_note", *EVENT_KINDS)]:
        excess = sum(len(i["text"]) for i in items if i["kind"] != "gc_note") - TOTAL_CAP
        if excess <= 0:
            break
        if most == 0:
            continue
        where = it["source"].get("accession") or it["source"].get("git_commit")
        room = len(it["text"]) - (excess if most is None else min(excess, most))
        if room < MIN_TRIMMED:
            items.remove(it)
            notes.append(f"trimmed_out: {it['kind']} {it['name']} {where} (packet over {TOTAL_CAP} characters)")
        else:
            it["text"] = canonical(prefix_text(it["text"], room))
            notes.append(f"trimmed: {it['kind']} {it['name']} {where} to {len(it['text'])} characters (packet over {TOTAL_CAP} characters)")
    return items


def _assign_ids(items):
    f = p = 0
    for it in items:
        if it["kind"] == "screener_row":
            fid = "S0"
        elif it["kind"] == "statement":
            f += 1
            fid = f"F{f}"
        else:
            p += 1
            fid = f"P{p}"
        it["fact_id"] = fid
    return items


def builder_code():
    """{file name: sha256 of its bytes with CRLF normalised to LF, ..., "exchange_calendars": version, "tzdata": version} (ruling 5.3)."""
    out = {name: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for name, path in BUILDER_FILES}
    for dist in ("exchange_calendars", "tzdata"):
        try:
            out[dist] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            out[dist] = None
    return out


def check_filings_window(rows, T):
    """Refuses (T_before_filings_recent) a T older than the oldest row of filings.recent (CROSS_CHECK_M 2.3): the filings of such a T
    are in filings.files, which v1 does not read. The oldest row is the one with the earliest readable acceptance (the policy reading)."""
    times = [r["accepted"] for r in rows if r["accepted"] is not None]
    if not times:
        raise PacketRefused("T_before_filings_recent", "filings.recent has no row with a readable acceptance clock")
    if T < min(times):
        raise PacketRefused("T_before_filings_recent", f"T {_z(T)} is older than the oldest filings.recent row, accepted {_z(min(times))}")


def _commit_time(repo, commit_full):
    return datetime.fromisoformat(_git(repo, "show", "-s", "--format=%cI", commit_full).decode("ascii").strip())


def _core(ticker, T, commit_full, repo, fetch, verified, regime=REGIME_VERIFIED, cik_arg=None, s0_row=None, require_profile=True, release_cap=None):
    """The packet of an already-verified commit (regime `verified`; `verified` is the pinned verified row, pinned_row) or of a frame commit
    (regime `archival_sec_acceptance_v1`; `verified` is None and `cik_arg` the CIK argument, if any). `fetch` is an _Inputs. Pure given the
    store, the repository, the builder's code and the arguments."""
    if regime not in REGIMES:
        raise PacketRefused("regime_invalid", f"{regime!r} is not one of {', '.join(REGIMES)}")
    flag_cut = release_cap is not None                  # NC10b: a caller-chosen cap (the cloud workers) also annotates a cut release
    release_cap = RELEASE_CAP if release_cap is None else release_cap
    check_T_in_calendar(T)
    extra = {}
    if regime == REGIME_SEC_ONLY:
        s0, sheader = _sec_only_s0(ticker, s0_row)
        cik = _cik_argument(cik_arg)
        extra["cik_source"] = "argument"
    elif regime == REGIME_ARCHIVAL:
        committed = _commit_time(repo, commit_full)
        if committed.astimezone(timezone.utc) > T:
            raise PacketRefused("frame_commit_after_T", f"{commit_full} is dated {committed.isoformat()}, after T {_z(T)}")
        s0, sheader, cik, cik_source = _screener_archival(repo, commit_full, ticker, cik_arg, committed)
        extra["cik_source"] = cik_source
    else:
        check_run_time(verified, T)
        s0, sheader, cik = _screener(repo, commit_full, ticker, require_profile)
        committed = _commit_time(repo, commit_full)
        if committed.astimezone(timezone.utc) > T:
            raise PacketRefused("screener_commit_after_T", f"{commit_full} is dated {committed.isoformat()}, after T {_z(T)}")
        sheader["verified_row"] = dict(verified)
    notes, excluded = [], []
    subs = json.loads(fetch(f"https://data.sec.gov/submissions/CIK{cik}.json"))
    rows = _filing_rows(subs)
    check_filings_window(rows, T)

    items = [s0]
    periodic = _pick(rows, lambda r: r["form"] in PERIODIC_FORMS, "statements", T, excluded, notes)
    if periodic:
        items += _statements(cik, periodic[0], fetch, notes)
    else:
        notes.append("no_eligible_filing: statements (10-Q, 10-K, 20-F or 40-F in the recent submissions)")
    annual = _pick(rows, lambda r: r["form"] in ANNUAL_FORMS, "annual", T, excluded, notes)
    if annual:
        sections = _sections(cik, annual[0], fetch, "annual_section", notes)
        items += sections + _gc_note(cik, annual[0], fetch, sections, notes)
    else:
        notes.append("no_eligible_filing: annual (10-K, 20-F or 40-F in the recent submissions)")
    after = annual[0]["accepted"] if annual else None
    quarterly = _pick(rows, lambda r: r["form"] == "10-Q" and (after is None or r["accepted"] is None or r["accepted"] > after),
                      "quarterly", T, excluded, notes)
    if quarterly:
        sections = _sections(cik, quarterly[0], fetch, "quarterly_section", notes)
        items += sections + _gc_note(cik, quarterly[0], fetch, sections, notes)
    else:
        notes.append("no_eligible_filing: quarterly (10-Q after the annual report in the recent submissions)")
    amendments = _pick(rows, lambda r: r["form"] in AMENDMENT_FORMS and (after is None or r["accepted"] is None or r["accepted"] > after),
                       "amendment", T, excluded, notes, limit=MAX_AMENDMENTS)
    for r in amendments:
        amendment = _amendment(cik, r, fetch, notes)
        items += amendment + _gc_note(cik, r, fetch, amendment, notes)
    release = _pick(rows, lambda r: r["form"] in EIGHT_K_FORMS and _has_item_202(r["items"]), "release", T, excluded, notes)
    if release and release[0]["accepted"] < T - timedelta(days=RELEASE_MAX_DAYS):
        notes.append(f"release_stale: {release[0]['accession']} accepted {release[0]['accepted_raw']}, more than {RELEASE_MAX_DAYS} days "
                     f"before T")
        release = []
    elif release:
        items += _release(cik, release[0], fetch, notes, release_cap, flag_cut)
    else:
        notes.append("no_eligible_filing: release (8-K Item 2.02 in the recent submissions)")
    since = T - timedelta(days=OTHER_8K_DAYS)
    others = _pick(rows, lambda r: (r["form"] in EIGHT_K_FORMS
                                    and (r["accepted"] is None or r["accepted"] >= since)
                                    and set(_items_list(r["items"])) & set(OTHER_8K_ITEMS)),
                   "other_8k", T, excluded, notes, limit=MAX_OTHER_8K)
    for r in others:
        items += _other_8k(cik, r, fetch, notes)
    items += _open_deal(cik, rows, {r["accession"] for r in others}, after, T, fetch, notes)
    if annual and annual[0]["form"] in ("20-F", "40-F"):                   # v8: a foreign private issuer's interim filings
        later = lambda r: r["form"] in SIX_K_FORMS and (r["accepted"] is None or r["accepted"] > after)
        interim = interim_row(cik, rows, after, T, fetch, excluded, notes)
        if interim:
            items += _six_k(cik, interim, fetch, notes, "six_k_interim", release_cap, flag_cut)
        else:
            notes.append("no_eligible_filing: six_k_interim (a 6-K interim report after the 20-F/40-F annual report)")
        skip = {interim["accession"]} if interim else set()
        six = _pick(rows, lambda r: later(r) and r["accession"] not in skip and (r["accepted"] is None or r["accepted"] >= since),
                    "six_k", T, excluded, notes, limit=MAX_SIX_K)
        for r in six:
            items += _six_k(cik, r, fetch, notes, "six_k", OTHER_8K_CAP)

    items = _assign_ids(_trim(items, notes))
    return {"contract": CONTRACT, "builder_version": BUILDER_VERSION, "builder_code": builder_code(), "regime": regime, "ticker": ticker,
            "cik": cik, **extra, "decision_time_utc": _z(T), "screener": sheader, "sec_policy": SEC_POLICY, "raw_inputs": list(fetch.used),
            "evidence": items, "annotations": notes, "excluded": excluded}


def _check_ticker(ticker):
    if not isinstance(ticker, str) or not ticker.strip():
        raise PacketRefused("ticker_invalid", repr(ticker))
    t = ticker.strip().upper()
    if t in EXCLUDED_TICKERS:
        raise PacketRefused("ticker_excluded", f"{t} is excluded from qwen_c")
    return t


def build(ticker, T, screener_commit, *, online, verified_record=None, screener_repo_path=None, store_root=None, regime=REGIME_VERIFIED,
          cik=None, s0_row=None, require_profile=True, release_cap=None):
    """The packet dict of `ticker` at decision time T over the screener commit `screener_commit`. Regime `verified` (the default) needs
    `verified_record`, the check_new_runs record (a path to its JSON, or the loaded list of rows), and takes no `cik`. Regime
    `archival_sec_acceptance_v1` takes no `verified_record`, and `cik` only for a commit whose cik_map.json lacks the ticker. See the module
    docstring for the refusals."""
    if regime not in REGIMES:
        raise PacketRefused("regime_invalid", f"{regime!r} is not one of {', '.join(REGIMES)}")
    t = _check_ticker(ticker)
    T = parse_T(T)
    if regime == REGIME_SEC_ONLY:                                           # v9 (K2): no screener commit, record or repository is read
        if verified_record is not None or screener_commit is not None:
            raise PacketRefused("argument_not_for_regime", f"regime {regime} reads no screener commit or verified record")
        if cik is None or s0_row is None:
            raise PacketRefused("argument_missing", f"regime {regime} needs the cik and the S0 row")
        fetch = _Inputs(lambda url: sec_store.get(url, online=online, root=store_root))
        return _core(t, T, None, None, fetch, None, regime, cik, s0_row, release_cap=release_cap)
    if s0_row is not None:
        raise PacketRefused("argument_not_for_regime", f"an S0 row is used only by regime {REGIME_SEC_ONLY}")
    if regime == REGIME_ARCHIVAL and verified_record is not None:
        raise PacketRefused("argument_not_for_regime", f"a verified record is not used by regime {regime}")
    if regime == REGIME_VERIFIED and cik is not None:
        raise PacketRefused("argument_not_for_regime", f"a cik argument is not used by regime {regime}: the CIK comes from cik_map.json")
    repo = Path(screener_repo_path) if screener_repo_path is not None else screener_repo()
    if isinstance(verified_record, (str, os.PathLike)):
        verified_record = json.loads(Path(verified_record).read_text(encoding="utf-8"))
    commit_full = _resolve_commit(repo, screener_commit)
    fetch = _Inputs(lambda url: sec_store.get(url, online=online, root=store_root))
    if regime == REGIME_ARCHIVAL:
        return _core(t, T, commit_full, repo, fetch, None, regime, cik, release_cap=release_cap)
    row = verified_row(verified_record, commit_full)
    return _core(t, T, commit_full, repo, fetch, pinned_row(row), require_profile=require_profile, release_cap=release_cap)


def save(packet, root=None):
    """Write the packet's canonical bytes to <root>/<ticker>_<T compact>.json, atomically. An existing file with other bytes is never
    overwritten (a PacketError); the same bytes are a no-op."""
    root = Path(root) if root is not None else PACKETS_DIR
    root.mkdir(parents=True, exist_ok=True)
    data = canonical_bytes(packet)
    path = root / f"{packet['ticker']}_{t_compact(packet['decision_time_utc'])}.json"
    if path.exists():
        if path.read_bytes() != data:
            raise PacketError(f"{path} exists with other bytes; packets are never overwritten")
        return path
    fd, tmp = tempfile.mkstemp(dir=str(root), prefix=".tmp_")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build one m3m.packet.v1 packet into cache/m3m/packets/")
    ap.add_argument("--ticker", required=True)
    ap.add_argument("--T", required=True, help="decision time, ISO with a zone (e.g. 2026-10-29T00:00:00Z), or 'now'")
    ap.add_argument("--commit", required=True, help="the screener output commit (regime archival: the frame commit)")
    ap.add_argument("--regime", choices=REGIMES, default=REGIME_VERIFIED)
    ap.add_argument("--verified-record", help="a check_new_runs out/check_<utc>.json (required for regime verified, refused for archival)")
    ap.add_argument("--screener-repo", help="the screener repository to read through git (regime archival: the stock-screener development "
                                            "checkout); default: the dedicated publish clone")
    ap.add_argument("--cik", help="the CIK, for an archival frame commit whose cik_map.json lacks the ticker")
    ap.add_argument("--online", action="store_true", help="fetch what the store lacks from SEC")
    ap.add_argument("--release-cap", type=int, help="characters kept of the earnings release and the 6-K interim report (default: RELEASE_CAP; the "
                    "cloud workers pass 60000); a release still cut is then annotated release_truncated")
    ap.add_argument("--no-profile-ok", action="store_true", help="regime verified: build a name that is in stocks.json but has no factor "
                    "profile (a request for one name); the header then carries factor_profile: false")
    a = ap.parse_args(argv)
    if a.regime == REGIME_VERIFIED and not a.verified_record:
        ap.error("--verified-record is required for --regime verified")
    T = datetime.now(timezone.utc).replace(microsecond=0) if a.T == "now" else a.T
    pk = build(a.ticker, T, a.commit, online=a.online, verified_record=a.verified_record, screener_repo_path=a.screener_repo,
               regime=a.regime, cik=a.cik, require_profile=not a.no_profile_ok, release_cap=a.release_cap)
    path = save(pk)
    print(json.dumps({"packet": str(path), "packet_sha256": packet_sha256(pk), "evidence": [e["fact_id"] for e in pk["evidence"]],
                      "annotations": pk["annotations"], "excluded": pk["excluded"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
