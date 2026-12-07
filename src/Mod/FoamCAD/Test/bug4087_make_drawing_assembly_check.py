# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4087 native check (FoamCADCmd): Make Drawing on an assembly.

DRAWING.MAKE handed the Assembly object itself to the base view as its source. TechDraw draws nothing for it, so
the view had no edges; in the GUI process that read as "GEOMETRY_PENDING ... run drawing operations through the
pool" (developer text, replay R811), headless as "no visible edges". Make Drawing now draws an assembly the way
DRAWING.VIEW.BASE with ``assembly`` does (its members), and a view that finished drawing is never called pending.
Run:  FoamCADCmd Test/bug4087_make_drawing_assembly_check.py
"""
from uuid import uuid4

import FoamApp
import Part
from _bugfix_env import check, finish  # noqa: E402,I001

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.drawing import handlers as HD  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


def main():
    doc = FoamApp.newDocument("bug4087")
    doc.UndoMode = 1
    part = doc.addObject("Part::Feature", "Plate")
    part.Shape = Part.makeBox(60, 40, 8)
    root = doc.addObject("Assembly::AssemblyObject", "A1_Assembly")
    for i, x in enumerate((0.0, 80.0)):
        link = root.newObject("App::Link", "Plate%d" % i)
        link.LinkedObject = part
        link.Placement.Base = FoamApp.Vector(x, 0, 0)
    part.Visibility = False
    doc.recompute()
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    result = facade.execute(Command(command_id="DRAWING.MAKE", actor=Actor.USER, source=Source.GUI,
                                    expected_revision=graph.head, idempotency_key=str(uuid4()),
                                    params={"source": ["A1_Assembly"], "name": "Drawing"}))
    check(result.succeeded, f"Make Drawing on the assembly commits ({result.message})")
    views = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewPart"]
    check(len(views) == 4, f"front, top, right and isometric views ({[v.Name for v in views]})")
    check(all(v.getVisibleEdges() for v in views), "every view draws edges")
    front = doc.getObject("Drawing_Front")
    check(front is not None and getattr(front, "FcAssembly", "") == "A1_Assembly",
          "the front view follows the assembly (FcAssembly)")
    check(front is not None and sorted(o.Name for o in front.Source) == ["Plate0", "Plate1"],
          f"and draws its members ({[o.Name for o in front.Source] if front else None})")

    # BUG-4262 (replaces the `synchronous` wrapper): a GUI view that finished drawing with no edges is empty, not
    # pending; one TechDraw is still drawing is pending
    gui_up = HD._gui_up
    HD._gui_up = lambda: True
    try:
        finished = type("V", (), {"Name": "V", "getVisibleEdges": lambda self: [],
                                  "waitingForResult": lambda self: False})()
        drawing = type("W", (), {"Name": "W", "getVisibleEdges": lambda self: [],
                                 "waitingForResult": lambda self: True})()
        check(HD.view_state(finished) == "empty", "a finished empty GUI view is empty, not GEOMETRY_PENDING")
        try:
            HD.await_geometry(drawing)
            outside = "returned"
        except HD.GeometryPending:
            outside = "pending"
        check(outside == "pending", "a GUI view TechDraw is still drawing is pending")
    finally:
        HD._gui_up = gui_up
    FoamApp.closeDocument(doc.Name)
    finish("BUG4087")


main()
