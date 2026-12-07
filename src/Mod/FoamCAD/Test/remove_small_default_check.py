# SPDX-License-Identifier: LGPL-2.1-or-later
"""PREP.REMOVE_SMALL's default min_area is model-relative (BUG-357).

The default used to be the absolute 1e-6 mm^2, which no real model has a face
under, so the tool refused every model it was asked to simplify.  The default is
now RELATIVE_SHORT_EDGE x diagonal x diagonal: the area of a face as long as the
model and as thin as the short-edge threshold.  Explicit values are honoured.

Run:  foamcadcmd src/Mod/FoamCAD/Test/remove_small_default_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _setup():
    doc = FoamApp.newDocument("remove_small_default")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_prep(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                                      idempotency_key=f"rs-{_counter[0]}", params=params))
    return doc, run


def _object(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def main():
    doc, run = _setup()

    # A 100 x 100 x 50 block with a 0.01 mm slab fused flush on top: its four side
    # faces are slivers (1 mm^2) coplanar with the walls they sit on.
    block = Part.makeBox(100, 100, 50).fuse(Part.makeBox(100, 100, 0.01, FoamApp.Vector(0, 0, 50)))
    slab = _object(doc, "Slab", block)
    golden = 100 * 100 * 50.01
    check(min(f.Area for f in slab.Shape.Faces) < 1.5, "fixture has a sliver face under 1.5 mm^2")

    r = run("PREP.REMOVE_SMALL", target=slab.Name, name="Default")
    check(r.succeeded, "default min_area: PREP.REMOVE_SMALL ran on a real-sized block (%s)" % r.message[:90])
    if r.succeeded:
        shape = doc.getObject(r.created[0].identifier).Shape
        check(len(shape.Faces) == 6, "slivers merged: %d faces (expect 6)" % len(shape.Faces))
        check(abs(shape.Volume - golden) <= 1e-6 * golden, "no material moved: V=%.4f golden %.4f" % (shape.Volume, golden))

    # Explicit values are honoured: the old absolute threshold still refuses this block.
    r = run("PREP.REMOVE_SMALL", target=slab.Name, name="Explicit", min_area=Quantity(1e-6, ""))
    check((not r.succeeded) and "no faces smaller than" in r.message,
          "explicit min_area=1e-6 is honoured and refuses (%s)" % r.message[:80])

    # The corpus sliver_plate recipe (10000:1 aspect, 141 mm diagonal): its edge faces
    # are 1 mm^2.  The default must find them (any outcome but "none smaller").
    plate = _object(doc, "Plate", Part.makeBox(100, 100, 0.01))
    r = run("PREP.REMOVE_SMALL", target=plate.Name, name="PlateOut")
    check("no faces smaller than" not in r.message,
          "sliver_plate: the default finds its sliver faces (%s)" % r.message[:100])

    FoamApp.closeDocument(doc.Name)
    print("RESULT: %s" % ("PASS" if not _failures else "FAIL %d" % len(_failures)))


main()
