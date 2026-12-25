# SPDX-License-Identifier: LGPL-2.1-or-later
"""Locate source-owned evidence (the certification corpus) from any tree.

Master Plan closure program, Phase 1: "Standardize every runtime check to
locate source-owned evidence without fixed parent depths."

The corpus lives at the source repository root (`<foamcad-src>/corpus/`) and is
**not** copied into the build tree. A runtime check, however, may be executed
either from the source tree (`src/Mod/FoamCAD/Test/...`) or from the copied
build tree (`build/<cfg>/Mod/FoamCAD/Test/...`). A hard-coded `parents[n]` depth
is correct for exactly one of those and silently resolves to a non-existent
directory for the other — which reads as "the corpus is missing" rather than
"the check looked in the wrong place." Both tree layouts are nevertheless nested
under the same source root, so walking *upward* for an anchor that only the
source root carries finds the corpus from either one.

The anchor is a directory that contains both `corpus/` and `src/` — the FoamCAD
source root. `corpus/` alone is too weak (a stray sibling could match); the pair
is unique to the repository root.

Usage:

    from _evidence import find_corpus, source_root

    cases = find_corpus("prep", "diagnose")     # -> Path or None
    if cases is None:
        ...  # report the skip honestly; do not assert the corpus's fault
"""

from __future__ import annotations

from pathlib import Path

_ANCHOR_CHILDREN = ("corpus", "src")


def source_root(start: "Path | str | None" = None) -> "Path | None":
    """Walk upward from *start* for the repository root (holds corpus/ and src/).

    *start* defaults to this helper's own location, which is valid whether the
    helper is executed from the source tree or the build-tree copy.
    """
    origin = Path(start).resolve() if start is not None else Path(__file__).resolve()
    for candidate in (origin, *origin.parents):
        if all((candidate / child).is_dir() for child in _ANCHOR_CHILDREN):
            return candidate
    return None


def corpus_root(start: "Path | str | None" = None) -> "Path | None":
    """The `corpus/` directory at the source root, or None if not discoverable."""
    root = source_root(start)
    return (root / "corpus") if root is not None else None


def find_corpus(*parts: str, start: "Path | str | None" = None) -> "Path | None":
    """Resolve `corpus/<parts...>` if it exists; otherwise None.

    None means the source root or that part of the corpus is missing. Every part a check asks for is in the
    repository, so that is a [FAIL] in the check's output (BUG-4452): the callers skip the part and went on to
    end green without having measured it.
    """
    base = corpus_root(start)
    target = base.joinpath(*parts) if base is not None else None
    if target is not None and target.exists():
        return target
    print("  [FAIL] the corpus folder is there: corpus/%s is missing, nothing was measured (BUG-4452)" % "/".join(parts), flush=True)
    return None


def evidence_dir(*parts: str, start: "Path | str | None" = None) -> "Path | None":
    """Resolve a `corpus/<parts...>` path for *writing* evidence.

    Unlike find_corpus, the leaf need not exist yet (it is a regenerable output
    directory); only the source root must be discoverable. Returns None if the
    source root cannot be found.
    """
    base = corpus_root(start)
    if base is None:
        return None
    return base.joinpath(*parts)
