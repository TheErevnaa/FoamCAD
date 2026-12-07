# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-244: PARAM.REGENERATE rebuilds only what the design point moved.

`_apply` wrote every bound parameter on every design point, and a write
touches its object even when the value is the one already there. Every point
therefore rebuilt every bound object and all their dependents: on the airliner
(ET-31) 184 of 216 objects, about 300 CPU-seconds per edit, whatever the edit
changed.

The fixture is two independent chains, Box_A -> Common_A and Box_B -> Common_B,
with one parameter bound to each box. Moving `a_length` must rebuild Box_A and
Common_A only, write Box_A only, and give the volume the formula gives. It must
stay that way over many edits: the objects rebuilt per edit are counted for
every edit, so a cost that grows with the number of edits shows up here as a
count, not a timing (timings are printed for information; a shared machine
makes them noisy).

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/param_regenerate_scope_check.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

EDITS = 60
_failures = []


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


class _Recomputed:
    def __init__(self):
        self.names = []

    def slotRecomputedObject(self, obj):
        self.names.append(obj.Name)


def main():
    print("=" * 72)
    print("PARAM.REGENERATE SCOPE CHECK (BUG-244)")
    doc = FoamApp.newDocument("bug244_scope")
    for side in "AB":
        box = doc.addObject("Part::Box", f"Box_{side}")
        box.Length = box.Width = box.Height = 10.0
        cyl = doc.addObject("Part::Cylinder", f"Cyl_{side}")
        cyl.Radius, cyl.Height = 4.0, 10.0
        common = doc.addObject("Part::Common", f"Common_{side}")
        common.Base, common.Tool = box, cyl
    doc.recompute()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_param(facade)
    keys = [0]

    def run(cid, **params):
        keys[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.API,
                                      expected_revision=graph.head,
                                      idempotency_key=f"bug244-{keys[0]}", params=params))

    for side in "AB":
        check(run("PARAM.REGISTER", name=f"{side} length", value=Quantity(10.0, "mm"),
                  maximum=Quantity(100.0, "mm")).succeeded, f"{side.lower()}_length registered")
        check(run("PARAM.BIND.PROPERTY", parameter=f"{side.lower()}_length", object=f"Box_{side}",
                  property="Length").succeeded, f"{side.lower()}_length bound to Box_{side}.Length")

    observer = _Recomputed()
    FoamApp.addDocumentObserver(observer)
    try:
        counts, written, wrong, times = [], [], [], []
        for i in range(EDITS):
            value = 6.0 if i % 2 == 0 else 3.0  # Box_A spans x in [0, value]; Cyl_A sits at the origin
            observer.names.clear()
            t0 = time.perf_counter()
            r = run("PARAM.REGENERATE", values={"a_length": Quantity(value, "mm")})
            times.append(time.perf_counter() - t0)
            if not r.succeeded:
                wrong.append(f"edit {i}: {r.message}")
                continue
            counts.append(sorted(set(observer.names)))
            point = next((a.payload for a in r.artifacts if a.kind == "design_point"), {})
            written.append(point.get("objects_touched"))
            # Cylinder r=4 at the origin, box [0,value]x[0,10]x[0,10]: the common
            # is the quarter cylinder clipped at x = value.
            expected = doc.getObject("Box_A").Shape.common(doc.getObject("Cyl_A").Shape).Volume
            got = doc.getObject("Common_A").Shape.Volume
            if abs(got - expected) > 1e-9 * expected:
                wrong.append(f"edit {i}: Common_A volume {got} vs {expected}")
        check(not wrong, f"{EDITS} edits committed with Common_A matching a fresh common" + (f": {wrong[:3]}" if wrong else ""))
        check(all(c == ["Box_A", "Common_A"] for c in counts),
              f"every edit rebuilt Box_A and Common_A only (first {counts[:1]}, distinct {sorted({tuple(c) for c in counts})})")
        check(all(w == ["Box_A"] for w in written), f"every edit wrote Box_A only (distinct {sorted({tuple(w or ()) for w in written})})")
        check(doc.getObject("Common_B").Shape.Volume > 0 and "Touched" not in doc.getObject("Box_B").State,
              "chain B was left alone")
        observer.names.clear()
        r = run("PARAM.REGENERATE", values={"b_length": Quantity(5.0, "mm")})
        check(r.succeeded and sorted(set(observer.names)) == ["Box_B", "Common_B"],
              f"moving b_length rebuilt chain B only ({sorted(set(observer.names))})")
        # BUG-2277: binding a parameter to a second target used to replace the first silently (the mug moved only
        # its cavity). A second bind adds the target, and one design point drives both.
        r = run("PARAM.BIND.PROPERTY", parameter="b_length", object="Cyl_B", property="Height")
        check(r.succeeded and not any("replac" in str(w) for w in r.warnings),
              f"BUG-2277: b_length bound to a second target, Cyl_B.Height, without replacing Box_B ({r.message})")
        r = run("PARAM.REGENERATE", values={"b_length": Quantity(7.0, "mm")})
        lengths = (doc.getObject("Box_B").Length.Value, doc.getObject("Cyl_B").Height.Value)
        check(r.succeeded and lengths == (7.0, 7.0), f"BUG-2277: one design point drives both targets {lengths}")
        # BUG-2304: on a polyline (Part::Polygon, points in `Nodes`) the documented `Points[i].z` was refused with a
        # garbled hint. It reaches Nodes and drives that node.
        poly = doc.addObject("Part::Polygon", "Prof")
        poly.Nodes = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(10, 0, 0), FoamApp.Vector(10, 10, 0)]
        doc.recompute()
        run("PARAM.REGISTER", name="Prof z", value=Quantity(0.0, "mm"), maximum=Quantity(100.0, "mm"))
        r = run("PARAM.BIND.PROPERTY", parameter="prof_z", object="Prof", property="Points[1].z")
        check(r.succeeded, f"BUG-2304: Points[1].z binds on a polyline ({r.message})")
        r = run("PARAM.REGENERATE", values={"prof_z": Quantity(4.0, "mm")})
        z = doc.getObject("Prof").Nodes[1].z
        check(r.succeeded and abs(z - 4.0) < 1e-9, f"BUG-2304: the design point moves node 1 to z = 4 ({z})")
        observer.names.clear()
        r = run("PARAM.REGENERATE", values={})
        check(r.succeeded and observer.names == [], f"an empty design point rebuilt nothing ({observer.names})")
        first, last = sorted(times[:10])[5], sorted(times[-10:])[5]
        print(f"     -> median ms per edit: first 10 {1000 * first:.1f}, last 10 {1000 * last:.1f} (information only)")
    finally:
        FoamApp.removeDocumentObserver(observer)
        FoamApp.closeDocument(doc.Name)

    print("=" * 72)
    if _failures:
        print(f"PARAM REGENERATE SCOPE CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("PARAM REGENERATE SCOPE CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0


# See param_corpus_check.py: the release runner executes this file under its
# module stem, not __main__.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
