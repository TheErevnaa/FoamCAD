# SPDX-License-Identifier: LGPL-2.1-or-later
"""Owner decision 2026-11-22 (live): with a tool open on a face and a typed value, a Ctrl+click that adds a second
face extends the target instead of committing the first face's form.

- Pull on the high up-facing face of a stepped block, Distance 5 typed (Tab), then Ctrl+click the low up-facing face: no undo step, the panel stays
  open, the Distance is still 5 and both faces are selected. Enter then commits one undo step.
- Control: the same with a plain click on the low face still commits the typed value on the first face (BUG-2416 /
  2B.2 next pick, one undo step).
- A Ctrl+click whose larger target the tool refuses (an edge of another body; since BUG-3951 Pull takes faces of
  several bodies): no undo step, the view shows the form's
  own target again and Enter commits it.
Run: python Distribution/gui_evidence.py --script Test/p24_ctrl_extend_gui_check.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402
import FoamApp as App  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # the 3-A check's module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run


def fx_box(doc):
    import Part
    """One stepped solid: a 10 mm block and a 5 mm block side by side, so two faces look up."""
    step = Part.makeBox(20, 20, 10, App.Vector(100, 0, 0)).fuse(Part.makeBox(20, 20, 5, App.Vector(120, 0, 0)))
    R._feature(doc, "Base", step.removeSplitter())


def fx_two(doc):
    """Two separate blocks: Pull does not take edges of two bodies at once."""
    import Part
    R._feature(doc, "Base", Part.makeBox(20, 20, 10, App.Vector(100, 0, 0)))
    R._feature(doc, "Other", Part.makeBox(20, 20, 10, App.Vector(140, 0, 0)))


def up_face(doc, z):
    """The name of the Base face that looks up at height *z*."""
    faces = doc.getObject("Base").Shape.Faces
    return next("Face%d" % i for i, f in enumerate(faces, 1)
                if f.normalAt(0, 0).z > 0.9 and abs(f.CenterOfMass.z - z) < 1e-6)


def top_edge(doc, name):
    """The name and the middle of the upper front edge (lowest y) of block *name*."""
    edges = doc.getObject(name).Shape.Edges
    index = min((i for i, e in enumerate(edges, 1) if abs(e.CenterOfMass.z - 10) < 1e-6),
                key=lambda i: edges[i - 1].CenterOfMass.y)
    return "Edge%d" % index, list(edges[index - 1].CenterOfMass)


TOP = (lambda doc: ("Base", up_face(doc, 10)))  # the high face


class Run(R.Run):
    def side_point(self):
        """The centre of the low up-facing face, checked with input_probe (the view may look straight down)."""
        doc = self.doc
        point = on_gui(lambda: [list(f.CenterOfMass) for f in App.getDocument(doc).getObject("Base").Shape.Faces
                                if f.normalAt(0, 0).z > 0.9 and abs(f.CenterOfMass.z - 5) < 1e-6][0])
        hit = (self.c.tool("input_probe", point=point)[0].get("view") or {}).get("hit") or {}
        self.lane.note("second pick probe: %s" % ({k: hit.get(k) for k in ("object", "sub_element")},))
        return point

    def picked(self):
        return on_gui(lambda: sorted("%s.%s" % (s.ObjectName, sub) for s in __import__("FoamGui").Selection
                                     .getSelectionEx() for sub in (s.SubElementNames or ("",))))

    def distance(self):
        return str((self.live.field("distance") or {}).get("value"))

    def refused(self):
        """A Ctrl+click whose larger target the tool refuses (two bodies): the form stays on its own target, the
        view shows that target again, and Enter commits it (one undo step)."""
        label = "refused extension"
        if not self.open(label, fx_two, [lambda doc: ("Base", top_edge(doc, "Base")[0])], "FoamCAD_Pull"):
            return
        self.live.set_field("distance", "2", then="Tab")
        self.settle()
        undo0 = self.undo()
        doc = self.doc
        own = on_gui(lambda: "Base." + top_edge(App.getDocument(doc), "Base")[0])
        point = on_gui(lambda: top_edge(App.getDocument(doc), "Other")[1])
        self.live.ptr(action="click", point=point, wait_ms=1500, modifiers=["ctrl"])
        time.sleep(3.0)
        self.settle()
        picked = self.picked()
        self.lane.check(self.undo() == undo0 and bool(self.live.active().get("options_tool")),
                        "%s: no undo step, the panel stays open" % label, [undo0, self.undo()])
        self.lane.check(picked == [own], "%s: the view shows the form's own target again" % label, picked)
        self.live.keys("Return", wait_ms=1500)
        undo1 = self.wait_undo(undo0)
        self.lane.check(undo1 - undo0 == 1, "%s: Enter commits on the form's target" % label,
                        {"undo": [undo0, undo1], "panel": self.panel_text()[-300:]})
        self.live.esc_to_idle()

    def case(self, label, ctrl):
        if not self.open(label, fx_box, [TOP], "FoamCAD_Pull"):
            return
        self.live.set_field("distance", "5", then="Tab")
        self.settle()
        undo0 = self.undo()
        kw = {"modifiers": ["ctrl"]} if ctrl else {}
        self.live.ptr(action="click", point=self.side_point(), wait_ms=1500, **kw)
        if ctrl:
            time.sleep(3.0)
            self.settle()
            picked, distance, active = self.picked(), self.distance(), self.live.active()
            self.live.shot("ctrl_extend")
            self.lane.check(self.undo() == undo0, "%s: no undo step" % label, [undo0, self.undo()])
            self.lane.check(bool(active.get("options_tool")) and bool(self.live.panel().get("fields")),
                            "%s: the panel stays open" % label, active)
            self.lane.check(len(picked) == 2 and all(n.startswith("Base.Face") for n in picked), "%s: both faces are the target" % label,
                            picked)
            self.lane.check(distance.startswith("5"), "%s: the typed Distance carries over" % label, distance)
            self.live.keys("Return", wait_ms=1500)
            undo1 = self.wait_undo(undo0)
            self.lane.check(undo1 - undo0 == 1, "%s: Enter then commits one undo step" % label,
                            {"undo": [undo0, undo1], "panel": self.panel_text()[-400:],
                             "said": [s for _l, s in R.SAID[-3:]], "active": self.live.active()})
        else:
            undo1 = self.wait_undo(undo0)
            self.lane.check(undo1 - undo0 == 1, "%s: the typed Distance commits on the next pick" % label,
                            [undo0, undo1])
        self.live.esc_to_idle()


def scenario(live, lane):
    R.RECORDER.install()
    on_gui(R.listen)
    run = Run(live, lane)
    try:
        for label, step in (("Ctrl+click extends", lambda: run.case("Ctrl+click extends", True)),
                            ("plain click commits", lambda: run.case("plain click commits", False)),
                            ("refused extension", run.refused)):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the other
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
    finally:
        R.RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "p24_ctrl_extend", timeout=600)
