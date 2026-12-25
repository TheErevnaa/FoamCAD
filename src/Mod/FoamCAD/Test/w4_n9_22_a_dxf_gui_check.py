# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-22 part A (Q01): DXF with nested loops, bulges and units -> sketch -> pad -> hole, in the live GUI.

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh N9-22 gui Test/w4_n9_22_a_dxf_gui_check.py a_dxf
Oracle: Plan/artifacts/plan015-W4-20261024/N9-22/ORACLE.md part A (closed forms, inch plate 3 x 2 in).
"""
import math
import tempfile
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtTest, QtWidgets

import dxf_corpus as C
import w4_n9_22_lib as L
from w4_n9_22_lib import Invalid, Q, close, record, run_step, wait, wait_for

GUI = "GUI real input (typed fields, Done click, ribbon click; file path handed to the panel) + document read-back"
IN2MM2 = 25.4 * 25.4
RING = (6.0 - (0.8 * 0.3 + math.pi * 0.15 ** 2) - 2 * math.pi * 0.125 ** 2) * IN2MM2   # 3607.179 mm^2
ISLAND = 0.3 * 0.1 * IN2MM2                                                              # 19.355 mm^2
T = 6.0


def plate_entities(scale=1.0, island=True):
    s = scale
    ents = [C.rect("0", -1.5 * s, -1.0 * s, 1.5 * s, 1.0 * s),
            C.lwpoly("0", [(-0.4 * s, -0.15 * s, 0), (0.4 * s, -0.15 * s, 1), (0.4 * s, 0.15 * s, 0),
                           (-0.4 * s, 0.15 * s, 1)]),
            C.circle("0", 1.1 * s, 0.0, 0.125 * s), C.circle("0", -1.1 * s, 0.0, 0.125 * s)]
    if island:
        ents.append(C.rect("0", -0.15 * s, -0.05 * s, 0.15 * s, 0.05 * s))
    return ents


def write(folder, name, text):
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def label(name):
    return L.window.findChild(QtWidgets.QLabel, name)


def summary():
    lab = label("FoamCADDxfSummary")
    return lab.text() if lab is not None else ""


def open_dxf(path):
    from Gui import dxf_import_dialog
    dock = dxf_import_dialog.open_dialog(path)
    wait(400)
    dock = dock or L.options_dock()
    if dock is None:
        raise Invalid("Import DXF panel did not open")
    return dock


def model_count(doc):
    """The objects of the model; the scene (lights, grid) joins a new document on its own (PLAN-028 SC19)."""
    from foamcad.scene.model import is_scene_object
    return len([o for o in doc.Objects if not is_scene_object(o)])


def extrusion_volume(doc):
    return sum(o.Shape.Volume for o in doc.Objects if o.TypeId == "Part::Extrusion")


def main():
    folder = Path(tempfile.mkdtemp(prefix="w4n922a_"))
    files = {
        "inch": write(folder, "plate_inch.dxf", C.dxf(plate_entities(1.0), insunits=1)),
        "mm": write(folder, "plate_mm.dxf", C.dxf(plate_entities(25.4), insunits=4)),
        "noisland": write(folder, "plate_noisland.dxf", C.dxf(plate_entities(1.0, island=False), insunits=1)),
        "unitless": write(folder, "plate_unitless.dxf", C.dxf(plate_entities(1.0), insunits=0)),
        "gap": write(folder, "gap.dxf", C.case_gap()[0]),
    }
    L.info("fixtures in %s" % folder)
    doc = L.new_doc("W4N922A")
    ctx = {}

    # A1/A2/A3: nested loops, bulges, inch units, extrude, one undo, ribbon undo
    def a1():
        n_obj, undo0 = model_count(doc), doc.UndoCount
        dock = open_dxf(files["inch"])
        text = summary()
        regions = L.window.findChild(QtWidgets.QListWidget, "FoamCADDxfRegions")
        record("A1 inch DXF preview", GUI, '"2 closed regions, 0 open chains (3 holes)", 2 listed regions',
               text == "2 closed regions, 0 open chains (3 holes)" and regions is not None and regions.count() == 2,
               "summary %r, region rows %s, objects/undo unchanged %s" % (
                   text, regions.count() if regions else None, model_count(doc) == n_obj and doc.UndoCount == undo0))
        L.tick(L.field(dock, "extrude"), True)
        L.type_number(L.field(dock, "distance"), T)
        n = L.commit(doc)
        vol = extrusion_volume(doc)
        want = (RING + ISLAND) * T
        sk = [o for o in doc.Objects if o.TypeId == "Sketcher::SketchObject"]
        record("A2 extrude both regions 6 mm", GUI, "volume %.3f mm^3 (ring + island), 1 undo step" % want,
               close(vol, want, 1e-5) and n == 1 and len(sk) == 1,
               "volume %.6f, undo steps %d, sketches %d, extrusions %d" % (
                   vol, n, len(sk), len([o for o in doc.Objects if o.TypeId == "Part::Extrusion"])))
        L.close_tool()
        QtTest_click_undo()
        record("A3 ribbon Undo removes the import", GUI + " (Std_Undo ribbon button)",
               "object count back to %d" % n_obj, model_count(doc) == n_obj,
               "objects %d (was %d)" % (model_count(doc), n_obj))

    run_step("A1-A3", a1)

    def a4():
        n_obj = model_count(doc)
        dock = open_dxf(files["mm"])
        text = summary()
        L.tick(L.field(dock, "extrude"), True)
        L.type_number(L.field(dock, "distance"), T)
        n = L.commit(doc)
        vol = extrusion_volume(doc)
        want = (RING + ISLAND) * T
        record("A4 the same part drawn in mm", GUI, "identical regions and volume %.3f (rel 1e-6)" % want,
               close(vol, want, 1e-6) and text == "2 closed regions, 0 open chains (3 holes)" and n == 1,
               "summary %r, volume %.6f, undo steps %d" % (text, vol, n))
        L.close_tool()
        QtTest_click_undo()

    run_step("A4", a4)

    def a5():
        n_obj, undo0 = model_count(doc), doc.UndoCount
        dock = open_dxf(files["unitless"])
        text = summary()
        L.tick(L.field(dock, "extrude"), True)
        L.click_done(dock)
        wait(500)
        changed = model_count(doc) != n_obj or doc.UndoCount != undo0
        record("A5a unitless file, units auto", GUI, "summary asks for a unit; Done changes nothing",
               ("unit" in text.lower()) and not changed, "summary %r, document changed %s" % (text[:100], changed))
        dock = L.options_dock() or dock
        L.pick_combo(L.field(dock, "units"), "in")
        wait_for(lambda: "closed region" in summary(), 4.0)
        text2 = summary()
        record("A5b choose inch by keyboard", GUI, "preview reads the regions", "closed region" in text2,
               "summary %r" % text2)

    run_step("A5", a5)

    def a6():
        n_obj = model_count(doc)
        dock = open_dxf(files["gap"])
        before = summary()
        for group in (getattr(dock, "_foamcad_groups", {}) or {}).values():
            toggle = group[0] if isinstance(group, tuple) else group
            if hasattr(toggle, "isChecked") and not toggle.isChecked():
                QtTest.QTest.mouseClick(toggle, Q.LeftButton, Q.NoModifier, toggle.rect().center())
        L.pump(10)
        wait(300)
        tol = L.field(dock, "tolerance")
        units = dock._foamcad_fields["tolerance"][1]
        if units is not None:
            L.pick_combo(units, "mm")
        L.type_number(tol, 1.5)
        dock._foamcad_preview()
        wait(500)
        after = summary()
        record("A6 1 mm gap: default tolerance, then 1.5 mm", GUI,
               "before 0 closed regions / 1 open chain; after 1 closed region and a healed gap",
               before.startswith("0 closed regions, 1 open chain") and after.startswith("1 closed region")
               and "gap" in after, "before %r, after %r" % (before, after))

    run_step("A6", a6)

    # A7: DXF -> sketch only -> Pad -> Hole
    def a7():
        doc2 = L.new_doc("W4N922A7")
        dock = open_dxf(files["noisland"])
        L.tick(L.field(dock, "extrude"), False)
        n = L.commit(doc2)
        sks = [o for o in doc2.Objects if o.TypeId == "Sketcher::SketchObject"]
        solids = [o for o in doc2.Objects if hasattr(o, "Shape") and o.Shape.Solids]
        record("A7a DXF to sketch only", GUI, "1 sketch, no solid, 1 undo step",
               len(sks) == 1 and not solids and n == 1, "sketches %d, solids %d, undo steps %d" % (
                   len(sks), len(solids), n))
        if len(sks) != 1:
            raise L.Fallback()
        L.close_tool()
        L.select(doc2, sks[0].Name)
        pad = L.open_tool("FoamCAD_Pad")
        L.type_number(L.field(pad, "length"), T)
        n = L.commit(doc2)
        body = L.bodies(doc2)[-1] if L.bodies(doc2) else None
        v = body.Shape.Volume if body is not None else -1
        want = RING * T
        record("A7b Pad the imported sketch 6 mm", GUI, "volume %.3f mm^3, 1 undo step" % want,
               close(v, want, 1e-5) and n == 1, "volume %.6f, undo steps %d" % (v, n))
        if body is None:
            raise L.Fallback()
        L.close_tool()
        top = L.face_at_z(body.Shape, T)
        L.select(doc2, (body.Name, "Face%d" % top, (30.0, 15.0, T)))
        hole = L.open_tool("FoamCAD_Hole")
        L.type_number(L.field(hole, "diameter"), 5.0)
        n = L.commit(doc2)
        v2 = L.bodies(doc2)[-1].Shape.Volume
        want2 = want - math.pi * 2.5 ** 2 * T
        record("A7c Hole d5 through on the padded DXF part", GUI, "volume %.3f mm^3, 1 undo step" % want2,
               close(v2, want2, 1e-5) and n == 1, "volume %.6f, undo steps %d" % (v2, n))

    run_step("A7", a7)

    def a8():
        doc3 = L.new_doc("W4N922A8")
        dock = open_dxf(files["inch"])
        L.tick(L.field(dock, "extrude"), False)
        L.commit(doc3)
        L.close_tool()
        sk = [o for o in doc3.Objects if o.TypeId == "Sketcher::SketchObject"]
        if not sk:
            raise Invalid("no sketch from the island file")
        L.select(doc3, sk[0].Name)
        pad = L.open_tool("FoamCAD_Pad")
        L.type_number(L.field(pad, "length"), T)
        undo0 = doc3.UndoCount
        n = L.commit(doc3)
        said = L.status_text()
        bodies = L.bodies(doc3)
        v = bodies[-1].Shape.Volume if bodies else 0.0
        solids = len(bodies[-1].Shape.Solids) if bodies else 0
        want = (RING + ISLAND) * T
        ok = (close(v, want, 1e-5) and solids == 2) or (v == 0.0 and n == 0 and bool(said))
        record("A8 Pad a sketch with a disjoint island", GUI,
               "volume %.3f in 2 solids, or an explained refusal; never a silently lost island" % want, ok,
               "volume %.6f, solids %d, undo steps %d, panel says %r" % (v, solids, n, said[:160]))

    run_step("A8", a8)


def QtTest_click_undo():
    from PySide6 import QtTest
    QtTest.QTest.mouseClick(L.ribbon_button("Std_Undo"), Q.LeftButton)
    wait(600)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    L.check("journey A ran to the end", False)
finally:
    L.finish("w4_n9_22_a_dxf")
