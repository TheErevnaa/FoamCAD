# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify document/revision operations against corpus/{doc,revision}.

  corpus/doc       -> DOC.CREATE
  corpus/revision  -> DOC.REVISION.CREATE / DOC.REVISION.COMPARE

Behavioural truth (creating a document; a labelled revision; a read-only
comparison) is fixed by construction, not read from the operations.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/doc_corpus_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

INFO = "     ->"
_failures = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _fixture():
    doc = FoamApp.newDocument(f"doc_{_counter[0]}")
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
    doc.recompute()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_prep(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"doc-{_counter[0]}", params=params))
    return doc, graph, run


def sc_create_doc(run, graph, doc):
    r = run("DOC.CREATE", name=doc.Label)  # BUG-2969: DOC.CREATE records its document, never renames it
    return {"created": r.status is LifecycleState.COMMITTED}


def sc_create_revision(run, graph, doc):
    r = run("DOC.REVISION.CREATE", label="baseline")
    return {"created": r.status is LifecycleState.COMMITTED}


def sc_compare_revisions(run, graph, doc):
    run("DOC.REVISION.CREATE", label="baseline")
    objects_before = len(doc.Objects)
    r = run("DOC.REVISION.COMPARE")
    # Read-only: comparing reports a diff without adding or removing document
    # objects (it may still journal a revision entry).
    return {"read_only": len(doc.Objects) == objects_before,
            "compared": bool(r.artifacts)}


SCENARIOS = {"create_doc": sc_create_doc, "create_revision": sc_create_revision,
             "compare_revisions": sc_compare_revisions}


def certify_path(path):
    corpus = find_corpus(path)
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 1, f"corpus/{path} present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        fn = SCENARIOS.get(truth["scenario"])
        if not check(fn is not None, f"{path}/{case.name}: scenario {truth['scenario']} known"):
            continue
        doc, graph, run = _fixture()
        try:
            observed = fn(run, graph, doc)
        finally:
            FoamApp.closeDocument(doc.Name)
        for key, want in truth["expect"].items():
            got = observed.get(key)
            check(got == want, f"{path}/{case.name}: {key} == {want!r} (got {got!r})")


def _section(label, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    A KeyError from corpus schema drift used to escape `main()`. Because
    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing the traceback, every later section silently stopped running while
    the runner still graded the check PASS on its partial [PASS] count.

    A section that cannot run is a failure of that section, and must not take
    the others down with it -- the same rule 10.3 states for batch defeaturing.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD document/revision corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    for path in ("doc", "revision"):
        _section(f"[{path}] corpus/{path}", certify_path, path)

    print("\n" + "=" * 72)
    if _failures:
        print(f"DOC/REVISION CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("DOC/REVISION CORPUS CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
