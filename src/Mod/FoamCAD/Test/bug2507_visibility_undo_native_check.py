# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.VISIBILITY.SET adds one undo step that restores visibility (BUG-2507).

The capability matrix lists CAD.VISIBILITY.SET with undo_rollback=required, and every committed command is one undo
step. Visibility carries NoModify, so a command that only changed it opened no document transaction: no undo step, and
Ctrl+Z undid the command before it. Checks: hiding adds exactly one undo step; undo shows the body again and leaves the
body before it; redo hides it again; showing again is its own step; a saved hide stays hidden after reopen.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def main():
    doc = FoamApp.newDocument("Bug2507")
    doc.UndoMode = 1
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    count = [0]

    def run(operation, **params):
        count[0] += 1
        return facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                      expected_revision=graph.head, idempotency_key=f"b2507-{count[0]}", params=params))

    try:
        made = [run("CAD.PRIMITIVE.CREATE", kind="box", name=n, length=mm(10), width=mm(10), height=mm(10))
                for n in ("A", "B")]
        check("fixture: two boxes", all(r.succeeded for r in made) and doc.getObject("B") is not None)
        before = doc.UndoCount
        r = run("CAD.VISIBILITY.SET", objects=["A"], visible=False)
        a = doc.getObject("A")
        check(f"hide A: {r.status.value}; A visible {a.Visibility}; undo steps {before} -> {doc.UndoCount} "
              f"({doc.UndoNames[:1]})", r.succeeded and a.Visibility is False and doc.UndoCount == before + 1)
        doc.undo()
        check(f"undo shows A again and keeps B: A visible {a.Visibility}; B present {doc.getObject('B') is not None}",
              a.Visibility is True and doc.getObject("B") is not None)
        doc.redo()
        check(f"redo hides A again: A visible {a.Visibility}", a.Visibility is False)
        steps = doc.UndoCount
        r = run("CAD.VISIBILITY.SET", objects=["A"], visible=True)
        check(f"show A is its own step: {r.status.value}; undo steps {steps} -> {doc.UndoCount}",
              r.succeeded and a.Visibility is True and doc.UndoCount == steps + 1)
        run("CAD.VISIBILITY.SET", objects=["A"], visible=False)
        path = os.path.join(tempfile.mkdtemp(prefix="bug2507_"), "vis.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        check(f"after save/reopen A stays hidden: {doc.getObject('A').Visibility}",
              doc.getObject("A").Visibility is False)
    except Exception as exc:  # noqa: BLE001 - report, do not hide the count line
        check(f"raised {type(exc).__name__}: {exc}", False)
    finally:
        FoamApp.closeDocument(doc.Name)
    print(f"bug2507_visibility_undo_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
