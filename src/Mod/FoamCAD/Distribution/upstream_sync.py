#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Upstream synchronization rehearsal and core-patch audit (WP-A6).

Master Plan 3.2 sets the upstream policy this script enforces:

    Pin production work to an approved stable FoamCAD baseline.
    Maintain an explicit downstream core-patch inventory and patch budget.
    Rehearse upstream integration before each FoamCAD release train.

27 names the risk: "Excessive FoamCAD core changes -> difficult upstream
upgrades", mitigated by a thin core patch set. A budget nobody measures is not
a budget, so this script measures it and fails when it is exceeded.

Usage:
    python upstream_sync.py audit            # core-patch inventory vs budget
    python upstream_sync.py rehearse <ref>   # dry-run merge of an upstream ref
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

#: Paths owned by FoamCAD. Changes here are not core patches: 3.2 explicitly
#: wants product logic to live in FoamCAD-owned modules.
#:
#: `corpus/` is here because 21.3 puts it here: "the corpus ships with the
#: source". It is FoamCAD-authored evidence, not FoamCAD source, and it carries
#: none of the cost 3.2's budget exists to bound -- nothing in it has to be
#: re-applied over an upstream release, because upstream has never heard of it.
#:
#: It was added at the repo root for RG4 and immediately blew the budget: 43
#: files, 6542 lines against 2 and 20. The audit was right to shout -- it could
#: not tell a new top-level directory from a patch to FoamCAD's own tree -- and
#: right to be run, which it had not been. A budget nobody measures is not a
#: budget, and this one was measuring the wrong thing for a day.
FOAMCAD_OWNED = ("src/Mod/FoamCAD/", "corpus/")

#: Maximum core files FoamCAD may touch (3.2 patch budget).
#: Set to the FC1 actual. Raising it is a WS-A decision requiring an ADR --
#: the number exists to make growth a deliberate act rather than a drift.
CORE_PATCH_BUDGET_FILES = 2

#: Maximum changed lines in core files.
CORE_PATCH_BUDGET_LINES = 20

BASELINE_TAG = "1.1.1"


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{result.stderr.strip()}")
    return result.stdout


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _is_foamcad_owned(path: str) -> bool:
    return any(path.startswith(prefix) for prefix in FOAMCAD_OWNED)


def audit(repo: Path, baseline: str = BASELINE_TAG) -> int:
    """Inventory the downstream core patch and check it against budget (3.2)."""
    print("=" * 72)
    print(f"FoamCAD core-patch audit  (baseline {baseline})")
    print("=" * 72)

    raw = _git("diff", "--numstat", f"{baseline}...HEAD", cwd=repo)

    core: list[tuple[str, int]] = []
    owned_files = 0
    owned_lines = 0

    for line in raw.strip().splitlines():
        if not line.strip():
            continue
        added, removed, path = line.split("\t", 2)
        # Binary files report '-'; count them as touched but not as lines.
        churn = (0 if added == "-" else int(added)) + (
            0 if removed == "-" else int(removed)
        )
        if _is_foamcad_owned(path):
            owned_files += 1
            owned_lines += churn
        else:
            core.append((path, churn))

    print(f"\nFoamCAD-owned: {owned_files} files, {owned_lines} lines (unbudgeted)")
    print(f"\nCore patch: {len(core)} files, {sum(c for _, c in core)} lines")
    for path, churn in sorted(core):
        print(f"    {churn:>6}  {path}")

    core_lines = sum(c for _, c in core)
    print(f"\nBudget: {CORE_PATCH_BUDGET_FILES} files / {CORE_PATCH_BUDGET_LINES} lines")

    failed = False
    if len(core) > CORE_PATCH_BUDGET_FILES:
        print(
            f"\n[FAIL] core patch touches {len(core)} files, budget is "
            f"{CORE_PATCH_BUDGET_FILES}.\n"
            f"       3.2 requires the downstream core patch to contain only changes "
            f"that cannot reasonably live in FoamCAD modules.\n"
            f"       Move logic into src/Mod/FoamCAD, or raise the budget via a "
            f"recorded WS-A decision."
        )
        failed = True
    if core_lines > CORE_PATCH_BUDGET_LINES:
        print(f"\n[FAIL] core patch is {core_lines} lines, budget is {CORE_PATCH_BUDGET_LINES}.")
        failed = True

    if not failed:
        print(f"\n[PASS] core patch within budget ({len(core)} files, {core_lines} lines)")
    return 1 if failed else 0


def rehearse(repo: Path, ref: str) -> int:
    """Dry-run an upstream merge (3.2: rehearse before each release train).

    Uses a throwaway worktree so the rehearsal cannot touch the working copy.
    3.12's single-writer rule is about documents, but the same instinct applies
    to the repo: a rehearsal that dirties the branch is not a rehearsal.
    """
    print("=" * 72)
    print(f"FoamCAD upstream merge rehearsal: {ref}")
    print("=" * 72)

    try:
        _git("rev-parse", "--verify", f"{ref}^{{commit}}", cwd=repo)
    except RuntimeError:
        print(f"\n[FAIL] unknown ref {ref!r}. Fetch it first:  git fetch upstream")
        return 1

    ahead = _git("rev-list", "--count", f"HEAD..{ref}", cwd=repo).strip()
    behind = _git("rev-list", "--count", f"{ref}..HEAD", cwd=repo).strip()
    print(f"\nHEAD is {behind} commits ahead of, {ahead} commits behind {ref}")

    if ahead == "0":
        print(f"\n[PASS] already up to date with {ref}; nothing to rehearse")
        return 0

    # `git merge-tree --write-tree <a> <b>` computes the merge base itself and
    # exits 0 for a clean merge, 1 when there are conflicts. Passing an explicit
    # base is the older three-arg form and is rejected by modern git.
    result = subprocess.run(
        ["git", "merge-tree", "--write-tree", "--name-only", "HEAD", ref],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode > 1:
        raise RuntimeError(f"git merge-tree failed:\n{result.stderr.strip()}")

    if result.returncode == 0:
        print(f"\n[PASS] {ref} merges cleanly. Run the compatibility corpus before merging.")
        return 0

    # On conflict, stdout is:
    #     <tree oid>
    #     <conflicted path>...
    #     <blank line>
    #     <informational messages: "Auto-merging x", "CONFLICT (...) in y">
    # Only the first section lists conflicted paths. Reading past the blank
    # line counts every auto-merged file as a conflict.
    sections = result.stdout.split("\n\n", 1)
    lines = sections[0].strip().splitlines()
    conflicted = [line.strip() for line in lines[1:] if line.strip()]

    core_conflicts = [p for p in conflicted if not _is_foamcad_owned(p)]
    print(f"\n[WARN] {len(conflicted)} conflicting paths:")
    for path in conflicted:
        marker = "CORE" if not _is_foamcad_owned(path) else "ours"
        print(f"    [{marker}] {path}")

    if core_conflicts:
        print(
            f"\n{len(core_conflicts)} conflicts are in FoamCAD core files. Per 3.2, "
            f"prefer contributing generally useful fixes upstream over carrying them "
            f"downstream."
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    audit_parser = sub.add_parser("audit", help="core-patch inventory vs budget")
    audit_parser.add_argument("--baseline", default=BASELINE_TAG)

    rehearse_parser = sub.add_parser("rehearse", help="dry-run an upstream merge")
    rehearse_parser.add_argument("ref", help="e.g. upstream/releases/FoamCAD-1-1")

    args = parser.parse_args(argv)
    repo = _repo_root()

    if args.command == "audit":
        return audit(repo, args.baseline)
    return rehearse(repo, args.ref)


if __name__ == "__main__":
    sys.exit(main())
