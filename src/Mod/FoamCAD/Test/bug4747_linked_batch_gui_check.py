# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a Fillet over two bodies also rounds the mirror copy of one of them (BUG-4747), and a two-direction
Pattern of an assembly component puts every copy in the assembly under the typed name (BUG-4748, BUG-4763).
A mirror image (BUG-4883) and a pattern on a table of offsets (BUG-4884) of a component go into the assembly too.

Each tool is left once with Esc (nothing changed) and committed once with Enter (one undo step, one Undo).
Run: Distribution/gui_evidence.py --script Test/bug4747_linked_batch_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # that module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402

V = App.Vector


def two_boxes(doc):
    for name, x in (("S", 10), ("T", 60)):
        box = doc.addObject("Part::Box", name)
        box.Length = box.Width = box.Height = 20
        box.Placement.Base = V(x, 0, 0)


def component(doc):
    part = doc.addObject("Part::Box", "Def")
    part.Length = part.Width = part.Height = 10
    part.Placement.Base = V(0, -60, 0)
    asm = doc.addObject("Assembly::AssemblyObject", "Asm")
    link = asm.newObject("App::Link", "Comp")
    link.LinkedObject = part
    link.Placement.Base = V(100, 0, 0)


def scenario(live, lane):
    run = R.Run(live, lane)

    def on_doc(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def solids():
        """{which box: faces} of every shown solid; the copy of S stands at negative X."""
        def read(doc):
            found = {}
            for obj in doc.Objects:
                shape = getattr(obj, "Shape", None)
                if shape is not None and shape.Solids and obj.ViewObject.Visibility and not hasattr(obj, "Group"):
                    x = shape.BoundBox.Center.x
                    found["copy" if x < 0 else "S" if x < 50 else "T"] = len(shape.Faces)
            return found
        return on_doc(read)

    def tree():
        def read(doc):
            asm = doc.getObject("Asm")
            links = [o for o in asm.Group if o.TypeId == "App::Link"]
            return {"places": sorted((round(o.Placement.Base.x), round(o.Placement.Base.y)) for o in links),
                    "labels": sorted(o.Label for o in asm.Group),
                    "loose": [o.Name for o in doc.Objects if not o.getParentGroup() and o.Name not in ("Asm", "Def")
                              and any(kind in o.Name + o.TypeId for kind in ("Pattern", "Symmetry", "Mirror"))]}
        return on_doc(read)

    def tool(label, picks, action, fields, state):
        """Esc leaves the model as it was; Enter makes one undo step and is checked by the caller."""
        before = state()
        for key in ("Escape", "Return"):
            undo0 = run.undo()
            live.esc_to_idle()
            run.select(picks)
            live.open_tool(action, wait_ms=1500)
            run.setup_fields(label, fields)
            if key == "Escape":
                live.shot("%s-panel" % label)
                live.esc_to_idle()
                time.sleep(1)
                lane.check(run.undo() == undo0 and state() == before, "%s: Esc changes nothing" % label, state())
            else:
                live.keys("Return", target="view", wait_ms=1500)
                if run.wait_undo(undo0, seconds=4) == undo0:  # D5: a first Enter asks once about untouched values
                    live.keys("Return", target="view", wait_ms=1500)
                undo1 = run.wait_undo(undo0)
                lane.note("%s: panel after Enter: %s" % (label, str(run.panel_text())[-300:]))
                live.esc_to_idle()
                lane.check(undo1 - undo0 == 1, "%s: Enter makes one undo step" % label, [undo0, undo1])
        live.shot("%s-done" % label)
        return before, state()

    def box_views():
        """The value box of a tool sits on, and hears the keys of, its own view, whichever view is active."""
        import types
        import FoamGui
        from Gui.manipulator import FloatingDimensionPill
        found = {}
        for name in App.listDocuments():
            view = FoamGui.getDocument(name).ActiveView
            if not hasattr(view, "graphicsView"):
                continue
            canvas = view.graphicsView().viewport()
            pill = FloatingDimensionPill(types.SimpleNamespace(dock=None, view=view))
            found[name] = [pill.widget.parentWidget() == canvas, canvas in (pill._viewport_widget or ())]
            pill.close()
        return found

    def back(label, before, state):
        live.keys("ctrl+z", target="view", wait_ms=1500)
        time.sleep(1)
        lane.check(state() == before, "%s: one Undo gives the model back" % label, state())

    try:
        run.fresh("Batch", two_boxes)
        views = L.on_gui(box_views)
        lane.check(len(views) > 1 and all(all(pair) for pair in views.values()),
                   "the value box belongs to its own view and hears its Enter", views)
        ok, reply = live.ex("CAD.MIRROR", base="S", plane="YZ", name="Mir")
        lane.check(ok, "S is mirrored", reply if not ok else "")
        before, after = tool("fillet", [("S", "Edge1"), ("T", "Edge1")], "FoamCAD_Fillet", [("radius", "3")], solids)
        lane.check(after == {"S": 7, "T": 7, "copy": 7}, "4747 both bodies and the mirror copy are rounded", after)
        back("fillet", before, solids)

        run.fresh("Grid", component)
        before, after = tool("pattern", [("Asm", "Comp.")], "FoamCAD_PatternLinear",
                             [("count", "2"), ("spacing", "30"), ("axis2", "Y"), ("count2", "2"), ("spacing2", "40"),
                              ("name", "MyPattern")], tree)
        lane.check(after["places"] == [(100, 0), (100, 40), (130, 0), (130, 40)] and not after["loose"],
                   "4748 the 2 x 2 copies are all in the assembly", after)
        lane.check(any("MyPattern" in label for label in after["labels"]), "4763 the typed name is in the tree", after)
        back("pattern", before, tree)

        run.fresh("Mirrored", component)
        before, after = tool("mirror", [("Asm", "Comp.")], "FoamCAD_Mirror",
                             [("plane", "YZ"), ("pivot", "50"), ("name", "MyMirror")], tree)
        lane.check(after["places"] == [(0, 0), (100, 0)] and not after["loose"] and "MyMirror" in after["labels"],
                   "4883 the mirror image about the plane through the point is in the assembly", after)
        back("mirror", before, tree)

        run.fresh("Driven", component)
        before, after = tool("driven", [("Asm", "Comp.")], "FoamCAD_PatternDriven",
                             [("driver", "Table of offsets"), ("table", "0,30,0; 40,0,0"), ("name", "MyDriven")], tree)
        lane.check(after["places"] == [(100, 0), (100, 30), (140, 0)] and not after["loose"],
                   "4884 the copies at the offsets are in the assembly", after)
        lane.check(any("MyDriven" in label for label in after["labels"]), "4884 the typed name is in the tree", after)
        back("driven", before, tree)
    finally:
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug4747_linked_batch_gui_check", timeout=600)
