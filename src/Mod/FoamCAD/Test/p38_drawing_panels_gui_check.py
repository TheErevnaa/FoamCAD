# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, PLAN-038 lane 31, with the window in German: F-8-7 a distance in the isometric view opens on the real value and
the drawn length stays a choice; F-31-3 the Hatch panel takes the face clicked on the sheet; F-8-11 the Delete command
refuses a locked layer; F-8-3 an older drawing is reported at opening; F-8-14 the labels Name and Part.
Run: Distribution/gui_evidence.py --script Test/p38_drawing_panels_gui_check.py --json <out>
"""
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # this module runs its scenario at import: not here
try:
    import w3f_drawing_p24_gui_check as W  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402
import FoamGui  # noqa: E402
from p24_live import on_gui  # noqa: E402

NOTICES = []


def scenario(live, lane):
    from Gui import i18n
    from Gui.options_host import _set_raw
    from foamcad.drawing import dims_ext as DX

    s, mm = W.Sheet(live, lane), live.mm
    doc = App.getDocument(live.made["document"])

    def panel_open():
        return s.settle(lambda: bool(live.panel().get("fields")), 10)

    def fill(**values):
        def put():
            from Gui.options_host import OptionField
            dock = W._dock()
            kinds = {"edge": "pick", "edge2": "pick"}
            for key, value in values.items():
                kind = kinds.get(key, "choice")
                _set_raw(OptionField(key, key, kind, value, (value,) if kind == "choice" else (),
                                     **({"kinds": ("Edge",)} if kind == "pick" else {})), dock._foamcad_fields[key], value)
        on_gui(put)
        time.sleep(0.8)

    def apply():
        undo = live.undo()

        def focus():
            fields = W._dock()._foamcad_fields
            next(w for w in fields["name"] if hasattr(w, "setFocus")).setFocus()
        for _ in range(3):  # untouched values are asked once first (rule D5)
            on_gui(focus)
            live.keys("Return", wait_ms=1500)
            if s.settle(lambda: live.undo() > undo, 6):
                return True
        return False

    live.esc_to_idle()
    live.feature("Plate", lambda Part, V: Part.makeBox(100, 60, 20))
    live.ex("DRAWING.NEW_SHEET", name="Sheet1")
    live.ex("DRAWING.VIEW.BASE", sheet="Sheet1", source=["Plate"], direction="top", scale=1.0, name="Top", x=mm(90), y=mm(200))
    live.ex("DRAWING.VIEW.BASE", sheet="Sheet1", source=["Plate"], direction="iso", scale=1.0, name="Iso", x=mm(280), y=mm(200))
    lane.check(s.open_page("Sheet1"), "control: the sheet is open")
    time.sleep(1.5)
    low, high = on_gui(lambda: ["Plate.Edge%d" % i for i, e in enumerate(doc.Plate.Shape.Edges, 1)
                                if abs(e.Length - 100) < 1e-6 and abs(e.CenterOfMass.z - 20) < 1e-6])
    for view, measure, wanted in (("Top", None, "Projected"), ("Iso", None, "True"), ("Iso", "projected", "Projected")):
        before = set(s.objects("TechDraw::DrawViewDimension"))
        live.tab(live.ribbon["FoamCAD_DrawingDimension"][0])
        live.open_tool("FoamCAD_DrawingDimension")
        panel_open()
        fill(edge=[low], edge2=[high], view=view, kind="distance", **({"measure": measure} if measure else {}))
        views = on_gui(lambda: [(c.itemText(i), c.itemData(i)) for c in [W._dock()._foamcad_fields["view"][0]] for i in range(c.count())])
        filled = on_gui(lambda: {k: str(v)[:40] for k, v in W._dock()._foamcad_values().items()
                                 if k in ("edge", "edge2", "view", "kind", "measure")})
        done = apply()
        said = on_gui(lambda: W._dock()._foamcad_status.text()[:200] if W._dock() is not None else "closed")
        new = [n for n in s.objects("TechDraw::DrawViewDimension") if n not in before]
        got = on_gui(lambda: [(str(doc.getObject(n).MeasureType), round(doc.getObject(n).getRawValue(), 2)) for n in new])
        right = bool(got) and got[0][0] == wanted and (abs(got[0][1] - 60) < 0.01) == (view == "Top" or wanted == "True")
        lane.check(done and right, "F-8-7 distance of 60 in %s, Measure %s: %s" % (view, measure or "left alone", wanted), (got, filled, said, views))
        live.esc_to_idle()

    # The rest in German; the label a panel shows is read from its widgets
    on_gui(lambda: i18n.set_language("de"))
    try:
        for before_open in (True, False):
            live.esc_to_idle()
            on_gui(lambda: FoamGui.Selection.clearSelection())
            at = on_gui(lambda: DX.to_page(doc.getObject("Top"), (30, 40, 20)))
            if before_open:
                s.click(*at)
            on_gui(lambda: FoamGui.runCommand("FoamCAD_DrawingHatch"))
            panel_open()
            if not before_open:
                fill(view="Iso")
                s.click(*at)
            time.sleep(0.8)
            shown = on_gui(lambda: {k: W._dock()._foamcad_values().get(k) for k in ("view", "face")})
            want = on_gui(lambda: [list(r.SubElementNames) for r in FoamGui.Selection.getSelectionEx("", 0)])
            lane.check(shown.get("view") == "Top" and str(shown.get("face")).startswith("Face"),
                       "F-31-3 Hatch takes the face clicked %s the panel opened" % ("before" if before_open else "after"), (shown, want))
        words = on_gui(lambda: [w.text() for w in W._dock().findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel)])
        lane.check("Name" in " ".join(words) and "Benennen" not in " ".join(words), "F-8-14 the field label is Name", words[:20])
        live.shot("hatch_de")
        live.esc_to_idle()

        live.ex("DRAFT.LAYER", action="create", name="L1")
        layer = on_gui(lambda: next(o.Name for o in doc.Objects if getattr(getattr(o, "Proxy", None), "Type", "") == "Layer"))
        live.ex("DRAFT.DRAW", kind="line", points=[[mm(0), mm(100)], [mm(40), mm(100)]])
        line = on_gui(lambda: next(o.Name for o in reversed(doc.Objects) if hasattr(o, "Points")))
        live.ex("DRAFT.LAYER", action="add", layer=layer, objects=[line])
        live.ex("DRAFT.LAYER", action="lock", layer=layer)
        shown = [m for n, m in list(sys.modules.items()) if n.rpartition(".")[2] == "commands_display"]  # also the flat path
        warn = [m.user_warning for m in shown]
        for module, real in zip(shown, warn):
            module.user_warning = lambda text, real=real: (NOTICES.append(text), real(text))
        for name in (layer, line):
            del NOTICES[:]
            row = str(live.tree_select(name))[:200]
            chosen = on_gui(lambda: [r.ObjectName for r in FoamGui.Selection.getSelectionEx()])
            if chosen != [name]:  # its row is not on screen
                on_gui(lambda n=name: (FoamGui.Selection.clearSelection(), FoamGui.Selection.addSelection(doc.Name, n)))
            row = (on_gui(lambda n=name: ([r.ObjectName for r in FoamGui.Selection.getSelectionEx()],
                                          getattr(doc.getObject(n).ViewObject, "Selectable", None))), row)
            on_gui(lambda: FoamGui.runCommand("FoamCAD_Delete"))
            time.sleep(1.5)
            on_screen = on_gui(lambda: [x.text()[:90] for x in __import__("PySide6.QtWidgets", fromlist=["QLabel"]).QApplication.instance().allWidgets()
                                        if hasattr(x, "text") and callable(x.text) and x.isVisible() and "gesperrt" in str(x.text())])
            kept = on_gui(lambda n=name: doc.getObject(n) is not None)
            # what is on a locked layer leaves the selection at once (layer lock), so Delete has nothing to take
            lane.check(kept and (any("gesperrt" in t for t in NOTICES) if name == layer else not row[0][0]), "F-8-11 the locked %s is not deleted, the layer with a German text" % name, (kept, NOTICES, on_screen, chosen, row))
        live.ex("DRAFT.LAYER", action="unlock", layer=layer)
        live.tree_select(line)
        on_gui(lambda: FoamGui.runCommand("FoamCAD_Delete"))
        s.settle(lambda: on_gui(lambda: doc.getObject(line) is None), 10)
        lane.check(on_gui(lambda: doc.getObject(line) is None), "control: the line is deleted once the layer is unlocked")
        for module, real in zip(shown, warn):
            module.user_warning = real

        # F-8-3: a drawing saved without the stored place, its part moved away from the section: said at opening
        live.ex("DRAWING.VIEW.SECTION", base="Top", axis="x", name="Sec")
        folder = tempfile.mkdtemp()
        path = str(Path(folder) / "older.foamcad")

        live.ex("DRAWING.VIEW.SECTION", base="Top", axis="y", name="Sec2")
        long = on_gui(lambda: ["Plate.Edge%d" % i for i, e in enumerate(doc.Plate.Shape.Edges, 1)
                               if abs(e.Length - 100) < 1e-6 and abs(e.CenterOfMass.z - 20) < 1e-6])
        live.ex("DRAWING.DIMENSION", view="Top", edge=long[0], edge2=long[1], kind="distance", measure="true", name="Gap")

        def older():
            doc.Gap.removeProperty("FcRealDistance")
            doc.Sec2.removeProperty("FcPlace")
            doc.Sec.removeProperty("FcPlace")
            doc.Plate.Placement.Base = App.Vector(5000, 0, 0)
            doc.recompute()
            doc.saveCopy(path)
        on_gui(older)
        ready = [m for n, m in list(sys.modules.items()) if n.rpartition(".")[2] == "drawing_ready"]
        say = [m._notify for m in ready]
        del NOTICES[:]
        for module, real in zip(ready, say):
            module._notify = lambda text, *a, real=real, **k: (NOTICES.append(text), real(text, *a, **k))
        opened = on_gui(lambda: App.openDocument(path).Name)
        try:
            s.settle(lambda: any("folgen" in t for t in NOTICES), 15)
            state = on_gui(lambda: (tuple(App.getDocument(opened).Sec.SectionOrigin), tuple(doc.Sec.SectionOrigin),
                                    FoamGui.getDocument(opened).Modified))
            lane.check(any("Schnittebene" in t for t in NOTICES) and state[0] == state[1],
                       "F-8-3 an older drawing whose section misses the part is named at opening and not changed", (NOTICES, state))
            lane.check(sum("0 mm" in t for t in NOTICES) == 1, "F-8-7 its dimension is named once with the old and the new value", NOTICES)
            lane.check(sum("folgen" in t for t in NOTICES) == 1, "F-8-3 it is said once that its views follow after Refresh Drawing", NOTICES)
        finally:
            for module, real in zip(ready, say):
                module._notify = real
            on_gui(lambda: App.closeDocument(opened))
            shutil.rmtree(folder, ignore_errors=True)
    finally:
        on_gui(lambda: i18n.set_language(""))


L.run(scenario, "p38_drawing_panels", timeout=240)
