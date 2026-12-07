# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: the shape-based pattern fallback consumes its base like the Draft array (BUG-2509).

With Draft unavailable, CAD.PATTERN.LINEAR/CIRCULAR fall back to a plain Part::Feature of fused copies. It did not
link or hide its base, so the base stayed a visible top-level leaf and the default STEP export carried it twice
(once alone, once inside the pattern). Draft is forced away here (features._draft returns None). Checks, for linear
and circular: the pattern commits with the shape-based warning; the base is hidden; the base is not a top-level leaf
while the pattern is; the link survives save/reopen.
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

from foamcad.cad import features, register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.dispatch import top_level_objects  # noqa: E402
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


def leaves(doc):
    return sorted(o.Name for o in top_level_objects(doc))


def case(kind, **params):
    doc = FoamApp.newDocument(f"Bug2509{kind}")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    count = [0]

    def run(operation, **p):
        count[0] += 1
        return facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                      expected_revision=graph.head, idempotency_key=f"b2509{kind}-{count[0]}", params=p))

    try:
        run("CAD.PRIMITIVE.CREATE", kind="box", name="B", length=mm(10), width=mm(10), height=mm(10),
            position=[mm(20), mm(0), mm(0)])
        r = run(f"CAD.PATTERN.{kind}", base="B", name="P", **params)
        warned = any("shape-based pattern" in w for w in (r.warnings or ()))
        check(f"{kind} fallback: {r.status.value}; shape-based warning {warned}; type "
              f"{getattr(doc.getObject('P'), 'TypeId', None)}", r.succeeded and warned)
        b = doc.getObject("B")
        check(f"{kind}: base hidden {b.Visibility is False}; leaves {leaves(doc)}",
              b.Visibility is False and leaves(doc) == ["P"])
        path = os.path.join(tempfile.mkdtemp(prefix="bug2509_"), "p.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        check(f"{kind}: after save/reopen leaves {leaves(doc)}; B hidden {doc.getObject('B').Visibility is False}",
              leaves(doc) == ["P"] and doc.getObject("B").Visibility is False)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    features._draft = lambda: None  # a build without Draft: the shape-based fallback
    for kind, params in (("LINEAR", {"count": 3, "spacing": mm(15)}),
                         ("CIRCULAR", {"axis": "Z", "count": 4, "centre": [mm(0), mm(0), mm(0)]})):
        try:
            case(kind, **params)
        except Exception as exc:  # noqa: BLE001 - one broken case must not hide the other's verdict
            check(f"{kind} raised {type(exc).__name__}: {exc}", False)
    print(f"bug2509_fallback_pattern_consumes_base_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
