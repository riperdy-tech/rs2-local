"""Back up local-only depth state to the private rs2-state repo, and import
cloud-backstop ledger deltas back into the local ledger.

cache/ is gitignored in rs2-local; losing it resets the whole depth queue.
The cloud depth backstop (rs2-local .github/workflows/depth-cloud-backstop.yml)
also needs this state to run while the PC is off, and hands its new verdict
rows back via cloud_pending/depth_ledger_delta.jsonl, plus the membership rows
and depth_state.json records it wrote (merged here, never blindly overwritten).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import paths
from state_lock import rs2_state_lock

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
STATE_REPO = Path(paths.load_config()["rs2_state_dir"])
STATE_FILES = [
    "depth_ledger.jsonl",
    "depth_ondemand_ledger.jsonl",
    "depth_state.json",
    "depth_membership.jsonl",
    "depth_overlay.json",
    "depth_ondemand.jsonl",
    "depth_test_ledger.jsonl",
    "depth_ledger_events.jsonl",
    "country_premium.json",     # Damodaran's country premiums in use (2026-12-25)
    "market_premium.json",      # the months of the market premium: ours cannot be made again (2026-12-24)
    "reference_ledger.jsonl",   # revision 18 brief section 5.3: the forward ledger of the reference (append-only)
]
DELTA = Path("cloud_pending") / "depth_ledger_delta.jsonl"
CARRY_DIR = "paper_books"   # written outside this sync: uncommitted files there survive its reset


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=120)


def _import_cloud_delta(repo_dir: Path) -> int:
    """Append cloud-written ledger rows missing locally; truncate the delta."""
    delta_path = repo_dir / DELTA
    if not delta_path.exists():
        return 0
    delta_lines = [ln for ln in delta_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not delta_lines:
        return 0
    ledger = CACHE / "depth_ledger.jsonl"
    have = set()
    if ledger.exists():
        have = {ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()}
    new = [ln for ln in delta_lines if ln not in have]
    if new:
        with ledger.open("a", encoding="utf-8") as f:
            for ln in new:
                f.write(ln + "\n")
        # B5 (Phase 1 approval review, folded from P1.8): "every ledger append path calls
        # audit_verdict" was false here. Same function the PC append path (depth_pipeline.main())
        # calls, against the same local ledger these rows just landed in. Never fatal to the
        # sync — a bad row is audited and flagged, not dropped.
        import depth_pipeline as dp  # lazy: keeps this module's import footprint light
        for ln in new:
            try:
                t = json.loads(ln).get("ticker")
            except ValueError:
                continue
            if t:
                dp.audit_verdict(t, ledger)
    delta_path.write_text("", encoding="utf-8")
    return len(new)


def _corrected_membership_dates() -> set:
    """Dates a membership_correction event in the local events log deliberately removed.
    Without this, a row deleted locally is still in the state repo, looks like a cloud day
    the PC missed, and is merged straight back in."""
    events = CACHE / "depth_ledger_events.jsonl"
    out = set()
    if not events.exists():
        return out
    for ln in events.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            ev = json.loads(ln)
        except Exception:
            continue
        if ev.get("action") != "membership_correction":
            continue
        for r in ev.get("removed") or []:
            if isinstance(r, dict) and r.get("date"):
                out.add(r["date"])
    return out


def _import_cloud_membership(repo_dir: Path) -> int:
    """Merge membership snapshot rows the cloud continuity arm recorded while the PC was off.
    The dwell clocks (DEPTH_ORCHESTRATOR_CADENCE_20260825.md §4) advance one row per sweep-day;
    without this merge the PC's next push would overwrite the repo copy with its own file and
    the cloud days would vanish from every dwell count. Rows are keyed by date; the LOCAL row
    wins when both have the same date. Returns the number of rows added."""
    src = repo_dir / "cache" / "depth_membership.jsonl"
    if not src.exists():
        return 0
    def _rows(p: Path) -> dict:
        out = {}
        if p.exists():
            for ln in p.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                try:
                    out[json.loads(ln)["date"]] = ln
                except Exception:
                    continue
        return out
    local = CACHE / "depth_membership.jsonl"
    mine, theirs = _rows(local), _rows(src)
    removed = _corrected_membership_dates()
    new = {d: ln for d, ln in theirs.items() if d not in mine and d not in removed}
    if not new:
        return 0
    mine.update(new)
    CACHE.mkdir(parents=True, exist_ok=True)
    local.write_text("\n".join(mine[d] for d in sorted(mine)) + "\n", encoding="utf-8")
    return len(new)


def _import_cloud_state(repo_dir: Path) -> int:
    """Merge per-ticker ok/fail records the cloud continuity arm wrote to depth_state.json.
    Only rows the cloud itself stamped (arm == cloud_api) are candidates, and each replaces the
    local row only if it is NEWER (the "date" stamp is "%Y-%m-%d %H:%M" on both arms, TZ pinned
    to Taipei in the workflow, so string order is time order). Without this a name the PC failed
    and the cloud then completed would keep its stale failed record and be re-run locally for
    nothing; a name the cloud failed would not spend the shared retry budget. Returns rows taken."""
    src = repo_dir / "cache" / "depth_state.json"
    if not src.exists():
        return 0
    try:
        theirs = json.loads(src.read_text(encoding="utf-8-sig"))
    except Exception:
        return 0
    local = CACHE / "depth_state.json"
    try:
        mine = json.loads(local.read_text(encoding="utf-8-sig"))
    except Exception:
        mine = {}
    taken = 0
    for t, rec in theirs.items():
        if not isinstance(rec, dict) or rec.get("arm") != "cloud_api":
            continue
        if str(rec.get("date", "")) > str((mine.get(t) or {}).get("date", "")):
            mine[t] = rec
            taken += 1
    if taken:
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = local.with_suffix(".tmp")
        tmp.write_text(json.dumps(mine, indent=1), encoding="utf-8")
        tmp.replace(local)
    return taken


def main(repo_dir: Path | None = None) -> str:
    # tools/paper_books/run_monthly.py commits paper_books/ in the same clone; the reset below would drop its unpushed work.
    with rs2_state_lock() as held:
        if not held:
            return "skipped: the paper books run holds cache/rs2_state.lock"
        return _sync(repo_dir)


def _sync(repo_dir: Path | None = None) -> str:
    repo = Path(repo_dir) if repo_dir else STATE_REPO
    if not (repo / ".git").exists():
        return f"error: {repo} is not a git clone"
    # The state clone is DISPOSABLE: every PC-side file is regenerated from
    # CACHE each run, and the delta import is dedupe-idempotent (a discarded
    # unpushed truncation just re-imports 0 new rows and re-truncates). So we
    # never merge/rebase: clear any wedged rebase from a prior life, fetch, and
    # hard-reset to upstream. A lost push race returns an error and the next
    # run resets + retries — no state can wedge this permanently.
    _git(repo, "rebase", "--abort")  # harmless nonzero when no rebase in progress
    fetch = _git(repo, "fetch")
    if fetch.returncode != 0:
        return "error: fetch failed: " + (fetch.stderr or fetch.stdout).strip()[:300]
    # paper_books/ is written by long runs (the formation and archival runners) that commit later or never; the reset must not take their
    # uncommitted files (2026-11-04: it rolled the J2 index back 63 slots). They are carried across the reset and backed up below. A file
    # that upstream also changed is never overwritten: the sync stops until the two are reconciled.
    carry = _git(repo, "ls-files", "-m", "-o", "--exclude-standard", "-z", "--", CARRY_DIR).stdout.split("\0")
    carry = sorted({c for c in carry if c and (repo / c).is_file()})
    clash = set(carry) & set(_git(repo, "diff", "--name-only", "HEAD", "@{u}", "--", CARRY_DIR).stdout.split())
    if clash:
        return f"error: uncommitted {CARRY_DIR} files also changed upstream, not reset: {sorted(clash)[:5]}"
    # The carried files are never rewritten by the sync (2026-11-17, cross-check S6). Reading them, resetting hard and writing them
    # back left a window in which a writer's newer bytes (the holdings monitor appends its journal and replaces its state for hours
    # every day) were reverted by the reset and then overwritten with the older copy. So: move HEAD and the index to upstream without
    # touching the working tree, then restore from the index every changed file that is NOT carried, and delete the files upstream
    # deleted. The result equals a hard reset everywhere except the carried files, which stay exactly as their writers left them.
    keep = set(carry)
    gone = [g for g in _git(repo, "diff", "--name-only", "--diff-filter=D", "-z", "HEAD", "@{u}").stdout.split("\0") if g]
    # a file a killed run staged but never committed is in neither commit: a hard reset removed it, so this does too
    gone += [g for g in _git(repo, "diff", "--cached", "--name-only", "--diff-filter=A", "-z", "HEAD").stdout.split("\0") if g]
    reset = _git(repo, "reset", "-q", "@{u}")
    if reset.returncode != 0:
        return "error: reset failed: " + (reset.stderr or reset.stdout).strip()[:300]
    restore = sorted({c for c in _git(repo, "ls-files", "-m", "-d", "-z").stdout.split("\0") if c and c not in keep})
    for i in range(0, len(restore), 100):
        co = _git(repo, "checkout", "-q", "--", *restore[i:i + 100])
        if co.returncode != 0:
            return "error: restore after reset failed: " + (co.stderr or co.stdout).strip()[:300]
    for g in gone:
        if g not in keep and not g.startswith(CARRY_DIR + "/"):           # nothing under the carried folder is ever deleted here
            (repo / g).unlink(missing_ok=True)

    imported = _import_cloud_delta(repo)
    imported_mem = _import_cloud_membership(repo)
    imported_st = _import_cloud_state(repo)

    (repo / "cache").mkdir(exist_ok=True)
    for name in STATE_FILES:
        src = CACHE / name
        if src.exists():
            shutil.copy2(src, repo / "cache" / name)

    _git(repo, "add", "-A")
    if not _git(repo, "status", "--porcelain").stdout.strip():
        return "no changes"

    # meta stamp only when something actually changed — a fresh timestamp every
    # run would force an hourly commit forever (unbounded repo growth).
    (repo / "meta").mkdir(exist_ok=True)
    (repo / "meta" / "last_pc_sync.json").write_text(
        json.dumps({"ts": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
    _git(repo, "add", "-A")

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    commit = _git(repo, "commit", "-m", f"state sync {ts}")
    if commit.returncode != 0:
        return "error: commit failed: " + (commit.stderr or commit.stdout).strip()[:300]
    push = _git(repo, "push")
    if push.returncode != 0:
        return "error: push failed (next run resets + retries): " + (push.stderr or push.stdout).strip()[:300]
    n = sum(1 for name in STATE_FILES if (CACHE / name).exists())
    msg = f"synced {n} files"
    if imported:
        msg += f", import {imported} cloud rows"
    if imported_mem:
        msg += f", merge {imported_mem} cloud membership day(s)"
    if imported_st:
        msg += f", take {imported_st} cloud state row(s)"
    return msg


if __name__ == "__main__":
    result = main()
    print(result)
    sys.exit(1 if result.startswith("error") else 0)
