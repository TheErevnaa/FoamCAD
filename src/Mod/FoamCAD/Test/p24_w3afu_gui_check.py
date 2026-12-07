# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-A FU (live): Pull Sketch Region, Conical Pull, Revolve Pull and Move with Relations options and
D9 cells, Patch Loop's method fields (BUG-3191), Replace on leaving (BUG-3192) and Fill Round after a kept-open
Fill Holes (BUG-3193).

Driven only by the MCP input tools; fixtures are Part features / a sketch built on the GUI thread. The route_diff,
D9 and refusal steps reuse lane 3-A's ``Run`` (Test/p24_w3a_route_gui_check.py, imported without running it).
- keys: Pull Sketch Region shows Second side length and Name (BUG-3195); Conical / Revolve show Grow selection, Seed
  face and Name (T071/T072); Move with Relations shows Name (T075).
- route_diff GUI vs MCP: Sketch Region two-sided + named, Conical named, Revolve named, Move with Relations named.
- D9 on each of the four and on Replace: Tab only accepts, Esc closes in one press with no undo step, Enter commits
  one undo step, a click on empty canvas commits the typed value (one undo step, tool still open).
- refused with the reason and no undo step: Second side length with Both sides; Patch Loop Filling with no
  boundaries on an open shell.
- BUG-3191: Patch Loop shows only the fields of its Method (Free-edge: Wire; Filling: the Filling settings).
- BUG-3192: Replace's typed Offset commits on a click on empty canvas and on the next pick.
- BUG-3193: Fill Holes (Keep tool open) Done, then at once a new document, a round picked and Fill Round: the panel
  opens on the pick, not armed with nothing selected (three times, no Esc between).
One session holds at most 900 s, so the cases run in three parts chosen by P24_AFU_PART (a: keys and route_diff,
b: D9 cells, c: Replace next pick, refusals, Patch Loop fields, BUG-3193); evidence goes to p24_w3afu_<part>.
Run: set P24_AFU_PART=a, then
     python <gui_slot.py> p24-w3-afu --runtime f --script Test/p24_w3afu_gui_check.py --timeout 900 --json <out>
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import w3a_live as W  # noqa: E402
from p24_live import on_gui  # noqa: E402
import FoamApp as App  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # the 3-A check's module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run


def fx_sketch(doc):
    """A closed 20 x 10 rectangle sketch (four lines, no constraints) on XY."""
    import Part
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    pts = [App.Vector(0, 0, 0), App.Vector(20, 0, 0), App.Vector(20, 10, 0), App.Vector(0, 10, 0)]
    for a, b in zip(pts, pts[1:] + pts[:1]):
        sketch.addGeometry(Part.LineSegment(a, b))


def fx_box(doc):
    import Part
    R._feature(doc, "Base", Part.makeBox(20, 20, 10, App.Vector(100, 0, 0)))


BASE_TOP = ("Base", "Face6")  # makeBox: +Z face
SKETCH = ("Sketch", "")


class Run(R.Run):
    def contract(self, label, fixture, picks, action, setup=(), canvas=("name", "afu_canvas")):
        """D9 cells with *setup* fields typed first (a tool whose default commits nothing needs a value)."""
        live = self.live
        if self.open(label + " Tab/Esc", fixture, picks, action):
            undo0 = self.undo()
            typed = not live.set_field("name", "afu_tab", then="Tab")[1]
            time.sleep(1.0)
            self.lane.check(typed and self.undo() == undo0 and bool(live.active().get("options_tool")),
                            "%s: Tab only accepts the Name (no commit, panel open)" % label,
                            {"typed": typed, "undo": [undo0, self.undo()]})
            presses = live.esc_to_idle()
            self.lane.check(presses == 1 and self.undo() == undo0, "%s: Esc closes in one press, no undo step" % label,
                            {"presses": presses, "undo": [undo0, self.undo()]})
        if self.open(label + " Enter", fixture, picks, action):
            self.setup_fields(label, setup)
            self.settle()
            undo0 = self.undo()
            live.keys("Return", wait_ms=1500)
            undo1 = self.wait_undo(undo0)
            self.lane.check(undo1 - undo0 == 1, "%s: Enter commits one undo step" % label, [undo0, undo1])
        if self.open(label + " canvas", fixture, picks, action):
            self.setup_fields(label, setup)
            live.set_field(canvas[0], canvas[1], then="Tab")
            self.settle()
            undo0 = self.undo()
            point = self.empty_point()
            if point:
                live.ptr(action="click", point=point, wait_ms=1500)
            undo1 = self.wait_undo(undo0)
            time.sleep(1.0)
            self.lane.check(point is not None and undo1 - undo0 == 1,
                            "%s: a click on empty canvas commits the typed %s (one undo step)" % (label, canvas[0]),
                            {"point": point, "undo": [undo0, undo1], "active": live.active()})
        live.esc_to_idle()

    def refusal(self, label, fixture, picks, action, setup, reason):
        """*setup* typed, then Enter: no undo step, the panel stays open and the reason is said."""
        live = self.live
        if not self.open(label, fixture, picks, action):
            return
        self.setup_fields(label, setup)
        self.settle()
        undo0, said0 = self.undo(), len(R.SAID)
        live.keys("Return", wait_ms=2500)
        time.sleep(2.5)
        live.shot(label.replace(" ", "_") + "-refused")
        said = [t for _l, t in R.SAID[said0:]] + [self.panel_text()]
        self.lane.check(self.undo() == undo0 and any(reason in t for t in said)
                        and bool(live.active().get("options_tool")),
                        "%s: refused with the reason, no undo step, panel open" % label,
                        {"undo": [undo0, self.undo()], "said": [t[-500:] for t in said[-3:]]})
        live.esc_to_idle()

    def keys(self, label, fixture, picks, action, keys):
        if not self.open(label + " keys", fixture, picks, action):
            return
        panel = self.live.panel()
        self.live.shot(label.replace(" ", "_") + "-panel")
        self.lane.note("%s: fields %s" % (label, sorted(self.live.field_keys(panel))))
        for key in keys:
            self.lane.check(self.live.has_key(key, panel), "%s: the panel has a control for '%s'" % (label, key))
        self.live.esc_to_idle()

    def hidden(self):
        """{field: explicitly hidden} of the open options dock (read only)."""
        def read():
            import FoamGui
            from PySide6 import QtWidgets
            dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            fields = getattr(dock, "_foamcad_fields", None) or {}
            # a collapsed group hides its content widget: only what lies between the field and that content counts
            stops = {id(g[1]) for g in (getattr(dock, "_foamcad_groups", None) or {}).values()} | {id(dock)}

            def hidden(widget):
                while widget is not None and id(widget) not in stops:
                    if widget.isHidden():
                        return True
                    widget = widget.parentWidget()
                return False
            return {k: hidden(v[0]) for k, v in fields.items()}
        return on_gui(read)

    def loop_fields(self):
        """BUG-3191: Patch Loop shows Wire under Free-edge loop and the Filling settings only under Filling."""
        label = "Patch Loop method fields"
        if not self.open(label, R.fx_open, [("Open", "")], "FoamCAD_DirectFillLoopPatch"):
            return
        free = self.hidden()
        self.lane.check(not free.get("wire") and free.get("degree") and free.get("boundaries")
                        and free.get("anisotropy"), "%s: Free-edge loop shows Wire, hides the Filling settings" % label,
                        free)
        self.live.shot("Patch_Loop-free_edge")
        chose = self.choose("method", "Filling")
        filling = self.hidden()
        self.lane.check(chose and filling.get("wire") and not filling.get("degree")
                        and not filling.get("boundaries"),
                        "%s: Filling shows its settings and hides Wire" % label, filling)
        self.live.shot("Patch_Loop-filling")
        chose = self.choose("method", "Constrained (3-4 edges)")
        constrained = self.hidden()
        self.lane.check(chose and constrained.get("degree") and not constrained.get("max_degree")
                        and not constrained.get("boundaries"),
                        "%s: Constrained shows only its settings" % label, constrained)
        self.live.esc_to_idle()

    def replace_next_pick(self):
        """BUG-3192: Replace's typed Offset commits when the next face is picked (one undo step)."""
        label = "Replace next pick"
        if not self.open(label, fx_box, [BASE_TOP], "FoamCAD_DirectReplaceFace"):
            return
        self.live.set_field("offset", "2", then="Tab")
        self.settle()
        undo0 = self.undo()
        side = on_gui(lambda: [list(f.CenterOfMass) for f in App.getDocument(self.doc).getObject("Base").Shape.Faces
                               if f.normalAt(0, 0).x < -0.9][0])
        hit = (self.c.tool("input_probe", point=side)[0].get("view") or {}).get("hit") or {}
        self.live.ptr(action="click", point=side, wait_ms=1500)
        undo1 = self.wait_undo(undo0)
        self.lane.check(undo1 - undo0 == 1, "%s: the typed Offset commits on the next pick (one undo step)" % label,
                        {"undo": [undo0, undo1], "hit": hit, "active": self.live.active()})
        self.live.esc_to_idle()

    def round_after_kept_fill(self):
        """BUG-3193: Fill Holes Done (Keep tool open), then a new document, a round picked and Fill Round.

        "now": a new document at once, no Esc (the kept-open tool's re-find may still be running). "route": the
        sequence of lane 3-A's try1-route where it was seen: Fill Holes through ``route`` (Done, the MCP replay in a
        second document), then Esc to idle, a new document, the round picked, Fill Round (three times)."""
        hole, rnd = R.block_face(W.hole), R.block_face(W.round_face)
        for n, how in enumerate(("now", "route", "route", "route"), 1):
            label = "Fill Round after kept Fill Holes %d (%s)" % (n, how)
            if how == "now":
                if not self.open(label + " (Fill Holes)", R.fx_block, [hole], "FoamCAD_FillHole"):
                    continue
                undo0 = self.undo()
                self.live.commit("Done", wait_ms=2500)
                self.lane.check(self.wait_undo(undo0, seconds=10) - undo0 == 1, "%s: Fill Holes commits" % label)
            else:
                self.route(label + " (Fill Holes)", R.fx_block, [hole], "FoamCAD_FillHole", (), None)
                self.live.esc_to_idle()
            self.fresh("R", R.fx_block)
            self.select([rnd])
            self.live.open_tool("FoamCAD_FillRound", wait_ms=2000)
            end = time.monotonic() + 8.0
            while not self.live.panel().get("fields") and time.monotonic() < end:
                time.sleep(0.4)
            active = self.live.active()
            picked = on_gui(lambda: [(s.ObjectName, list(s.SubElementNames))
                                     for s in __import__("FoamGui").Selection.getSelectionEx()])
            self.live.shot("Fill_Round_after_kept_%d" % n)
            self.lane.check(bool(self.live.panel().get("fields")) and not active.get("armed"),
                            "%s: Fill Round opens its panel on the picked round" % label,
                            {"active": active, "selection": picked})
            self.live.esc_to_idle()

def scenario(live, lane):
    R.RECORDER.install()
    on_gui(R.listen)
    run = Run(live, lane)
    hole = R.block_face(W.hole)
    steps = [
        lambda: run.keys("Pull Sketch Region", fx_sketch, [SKETCH], "FoamCAD_DirectPullSketchRegion",
                         ("length2", "name")),
        lambda: run.keys("Conical Pull", fx_box, [BASE_TOP], "FoamCAD_DirectPullConical", ("intent", "seed", "name")),
        lambda: run.keys("Revolve Pull", fx_box, [BASE_TOP], "FoamCAD_DirectPullRevolve", ("intent", "seed", "name")),
        lambda: run.keys("Move with Relations", R.fx_block, [hole], "FoamCAD_DirectEditRelations", ("name",)),
        lambda: run.route("Pull Sketch Region two-sided", fx_sketch, [SKETCH], "FoamCAD_DirectPullSketchRegion",
                          (("distance", "10"), ("length2", "4"), ("name", "Lug")),
                          lambda p: p.get("end_condition") == "two_sides" and p.get("name") == "Lug"
                          and p.get("length2")),
        lambda: run.route("Pull Sketch Region named", fx_sketch, [SKETCH], "FoamCAD_DirectPullSketchRegion",
                          (("distance", "6"), ("name", "Slab")), lambda p: p.get("name") == "Slab"),
        lambda: run.route("Conical Pull", fx_box, [BASE_TOP], "FoamCAD_DirectPullConical",
                          (("distance", "3"), ("name", "Tapered")), lambda p: p.get("name") == "Tapered"),
        lambda: run.route("Revolve Pull", fx_box, [BASE_TOP], "FoamCAD_DirectPullRevolve",
                          (("angle", "30"), ("name", "Spun")), lambda p: p.get("name") == "Spun"),
        lambda: run.route("Move with Relations", R.fx_block, [hole], "FoamCAD_DirectEditRelations",
                          (("move_x", "2"), ("name", "Shifted")), lambda p: p.get("name") == "Shifted"),
    ]
    contracts = [
        # Pull opens at Distance 0 ("At starting face - no change"), so Enter is tried on a typed Distance
        lambda: run.contract("Pull Sketch Region", fx_sketch, [SKETCH], "FoamCAD_DirectPullSketchRegion",
                             (("distance", "8"),), canvas=("distance", "7")),
        lambda: run.contract("Conical Pull", fx_box, [BASE_TOP], "FoamCAD_DirectPullConical",
                             canvas=("distance", "4")),
        lambda: run.contract("Revolve Pull", fx_box, [BASE_TOP], "FoamCAD_DirectPullRevolve", (("angle", "30"),),
                             canvas=("angle", "45")),
        lambda: run.contract("Move with Relations", R.fx_block, [hole], "FoamCAD_DirectEditRelations",
                             (("move_x", "2"),), canvas=("move_x", "3")),
        lambda: run.contract("Replace", fx_box, [BASE_TOP], "FoamCAD_DirectReplaceFace", (("offset", "1"),),
                             canvas=("offset", "2")),
    ]
    others = [
        lambda: run.replace_next_pick(),
        lambda: run.refusal("Second side with Both sides", fx_sketch, [SKETCH], "FoamCAD_DirectPullSketchRegion",
                            (("length2", "4"), ("symmetric", True)), "Second side length"),
        lambda: run.refusal("Patch Loop Filling without boundaries", R.fx_open, [("Open", "")],
                            "FoamCAD_DirectFillLoopPatch", (("method", "Filling"),), "boundaries"),
        lambda: run.loop_fields(),
        lambda: run.round_after_kept_fill(),
    ]
    steps = {"a": steps, "b": contracts, "c": others}[PART]
    try:
        for i, step in enumerate(steps):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "step %d ran to its end" % i, "%s: %s" % (type(exc).__name__, exc))
    finally:
        R.RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")
        seen = live.__dict__.get("retries") or []
        lane.note("input retries: %d %s" % (len(seen), seen[:10]))


PART = (os.environ.get("P24_AFU_PART") or "a").strip().lower()
L.run(scenario, "p24_w3afu_" + PART, timeout=860)
