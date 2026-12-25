# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 N9-26 exchange and reimport journey, GUI route (Q01, Q13, Q14).

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh N9-26 gui Test/w4_n926_exchange_gui_check.py gui-1

The step under test is real GUI input: File > Export with Options (FoamCAD_ExportWithOptions options dock; plain
File > Export writes with the last-used options and opens no dock, A6-23), File > Import STEP
(FoamCAD_ImportStep options dock), Export DXF dialog (FoamCAD_ExportDxf), Import DXF panel (FoamCAD_ImportDxf),
Replace component card (FoamCAD_AssemblyReplace, committed with its Done button). A new document gets its scene
(CAD.SCENE.ENSURE, PLAN-028) one event turn after it is made, as one undo step; every document here is let settle
before its tool opens, as a person's would, and undo depths and object lists are taken after that. The OS file dialogs are replaced by stubs that return the path
(as step_gui_check / e8_export_gui_check do); everything after the path is the real command. Fixtures are built by
script (setup, declared in ORACLE.md). Read-back is in-process on the live document: the foamcad MCP server failed to
connect in this session, so NO MCP read-back is claimed. Files are judged by the independent readers
(w4_n926_reader.py: stdlib; w4_n926_occt_reader.py: separate FoamCADCmd process).
"""
from job_wait import resolve, wait_idle  # noqa: E402
import math
import os
import sys
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

for _cand in (Path(__file__).resolve().parent if "__file__" in globals() else None,
              Path(App.getHomePath()) / "Mod" / "FoamCAD" / "Test"):
    if _cand is not None and (_cand / "w4_n926_lib.py").exists():
        sys.path.insert(0, str(_cand))
        sys.path.insert(0, str(_cand.parent))
        break

import w4_n926_lib as L  # noqa: E402
from Gui import options_host  # noqa: E402

J = L.Journey("gui")


def _off_gui_thread(reader):
    """The independent readers (a python -I process, a FoamCADCmd process) run off the GUI thread while events
    are pumped, so the check itself does not block the GUI thread and leave hang dumps (the readers are unchanged)."""
    import threading

    def run(*args, **kwargs):
        box = {}

        def work():
            try:
                box["value"] = reader(*args, **kwargs)
            except BaseException as exc:  # handed back to the caller below
                box["error"] = exc
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        while worker.is_alive():
            QtWidgets.QApplication.processEvents()
            worker.join(0.02)
        if "error" in box:
            raise box["error"]
        return box["value"]
    return run


L.read_text, L.read_occt = _off_gui_thread(L.read_text), _off_gui_thread(L.read_occt)  # judge_step uses them too
WORK = L.OUT / ("work-gui-%s" % os.getpid())
WORK.mkdir(parents=True, exist_ok=True)
ROUTE = "GUI real input + in-process read-back (no MCP)"
window = Gui.getMainWindow()


def wait(ms=300):
    QtTest.QTest.qWait(ms)
    wait_idle()


def settle():
    QtWidgets.QApplication.processEvents()
    wait_idle()
    Gui.updateGui()


def new_doc(name):
    """A new active document after its scene has been made (CAD.SCENE.ENSURE runs one event turn later)."""
    doc = App.newDocument(name)
    App.setActiveDocument(doc.Name)
    wait(300)
    return doc


def objs(doc):
    return sorted((o.Name, o.TypeId) for o in doc.Objects)


def shot(name):
    try:
        window.grab().save(str(L.OUT / ("gui-%s.png" % name)))
    except Exception:  # noqa: BLE001
        pass


def option_dock():
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return dock if dock is not None and dock.isVisible() else None


# ---- OS file dialog stubs (everything after the path is the real command)
class _OpenDialog:
    path = ""

    @staticmethod
    def getOpenFileName(*_a, **_k):
        return _OpenDialog.path, ""


class _FakeGui:
    QFileDialog = _OpenDialog


for _m in list(sys.modules.values()):
    if getattr(_m, "link_merge_and_structure", None) and getattr(_m, "_qt", None):
        _real = _m._qt
        _m._qt = (lambda real=_real: (real()[0], _FakeGui))

_save_path = [""]
# BUG-4915: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never
# calls the static QFileDialog function replaced below (as BUG-4901). It is read at each dialog.
os.environ.pop("FOAMCAD_MCP_INPUT", None)
QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (_save_path[0], ""))
# the import commands ask through options_host.file_dialog (PLAN-021), which calls the static open dialog
QtWidgets.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (_OpenDialog.path, ""))


def gui_export(path, unit="mm", schema=None, verify=False):
    _save_path[0] = str(path)
    Gui.runCommand("FoamCAD_ExportWithOptions")
    wait(800)
    dock = option_dock()
    if dock is None:
        return None, None
    f = dock._foamcad_fields
    if "exchange_unit" in f:
        f["exchange_unit"][0].setCurrentText(unit)
    if schema and "schema" in f:
        f["schema"][0].setCurrentText(schema)
    if "verify_roundtrip" in f:
        f["verify_roundtrip"][0].setChecked(verify)
    result = resolve(dock._foamcad_apply())
    wait(1200)
    return dock, result


_before_import = {}  # document name -> its objects (the new-document scene) before File > Import STEP


def gui_import_step(path, doc_name, structure=None):
    doc = new_doc(doc_name)
    _before_import[doc.Name] = objs(doc)
    _OpenDialog.path = str(path)
    Gui.runCommand("FoamCAD_ImportStep")
    wait(400)
    dock = option_dock() or options_host._find()
    if dock is None:
        return doc, None
    if structure is not None and "structure" in dock._foamcad_fields:
        dock._foamcad_fields["structure"][0].setChecked(structure)
    result = resolve(dock._foamcad_apply())
    wait(1200)
    return doc, result


def payload(result, kind):
    if result is None:
        return {}
    for a in result.artifacts:
        if a.kind == kind:
            return a.payload
    return {}


# ======================================================================== 1 STEP: export through File > Export
def step1():
    step = "G1 STEP GUI export"
    doc = new_doc("W4GuiA")
    L.build_machine(doc, material=True)
    Gui.Selection.clearSelection()
    out = {}
    for unit, verify in (("inch", True), ("mm", False)):
        path = WORK / ("machine_gui_%s.step" % unit)
        dock, result = gui_export(path, unit=unit.lower() if unit != "inch" else "inch", verify=verify)
        J.check(step + " " + unit, ROUTE, "File > Export with Options opens the options dock", dock is not None)
        ok = result is not None and result.succeeded and path.is_file()
        J.check(step + " " + unit, ROUTE, "Done writes the file (%s)" % (result.message[:120] if result is not None else None), ok)
        if not ok:
            continue
        out[unit] = path
        if verify:
            rt = payload(result, "export").get("roundtrip", {})
            J.info(step, "verify verdict: ok=%s lossless=%s losses=%s warnings=%s" % (rt.get("ok"), rt.get("lossless"), rt.get("losses"), list(result.warnings)))
            said = " ".join(str(w) for w in result.warnings).lower() + " " + str(rt.get("losses", "")).lower()
            carried = [c["name"] for c in (payload(result, "export").get("user_properties") or {}).get("carried", [])]
            J.check(step + " " + unit, ROUTE, "Material custom property is carried (receipt user_properties) or named as lost "
                    "(BUG-1881: it was a loss before H-11)",
                    "Material" in carried or "custom" in said or "material" in said or "property" in said,
                    "carried=%s warnings=%s losses=%s" % (carried, list(result.warnings), rt.get("losses")))
        L.judge_step(J, step + " " + unit, ROUTE, path, unit_key=unit.upper(), expect_loss_material=(unit == "mm"))
    # plain File > Export: Save in the file dialog writes at once with the last-used options (A6-23), no dock
    quick = WORK / "machine_gui_quick.step"
    _save_path[0] = str(quick)
    Gui.runCommand("FoamCAD_Export")
    wait(2500)
    J.check(step + " quick", ROUTE, "File > Export writes the file from the file dialog without an options dock",
            quick.is_file() and option_dock() is None, "file=%s dock=%s" % (quick.is_file(), option_dock() is not None))
    shot("step-export")
    return doc, out


# ======================================================================== 2 STEP: import through File > Import STEP
def step2(src_doc, files):
    step = "G2 STEP GUI import and re-export"
    src = files.get("mm")
    if not src:
        J.check(step, ROUTE, "exported mm file exists", False)
        return
    doc, result = gui_import_step(src, "W4GuiB")
    J.check(step, ROUTE, "File > Import STEP applies (mm-written file)", result is not None and result.succeeded,
            result.message[:160] if result is not None else "no dock")
    rep = payload(result, "import_report")
    J.check(step, ROUTE, "report: structure import, file unit named mm", rep.get("import_mode") == "structure" and "mm" in str(rep.get("file_unit")).lower(),
            "mode=%s unit=%s" % (rep.get("import_mode"), rep.get("file_unit")))
    plate = next((o for o in doc.Objects if o.Label == "Plate" and o.TypeId.startswith("Part::")), None)
    bolt = next((o for o in doc.Objects if o.Label == "Bolt" and o.TypeId.startswith("Part::")), None)
    J.check(step, ROUTE, "GEOMETRY after import (mm file): plate %.1f, bolt %.4f" % (L.PLATE_V, L.BOLT_V),
            plate is not None and bolt is not None and L.close(plate.Shape.Volume, L.PLATE_V) and L.close(bolt.Shape.Volume, L.BOLT_V),
            "plate=%s bolt=%s" % (plate.Shape.Volume if plate else None, bolt.Shape.Volume if bolt else None))
    machine = next((o for o in doc.Objects if o.Label == "Machine" and o.TypeId == "App::Part"), None)
    links = [o for o in doc.Objects if o.TypeId == "App::Link"]
    J.check(step, ROUTE, "METADATA assemblies Machine/Fastener and 2 links of the repeated part", machine is not None
            and any(o.Label == "Fastener" and o.TypeId == "App::Part" for o in doc.Objects) and len(links) == 2,
            "links=%d" % len(links))
    coms = L.bolt_world_coms(doc)
    J.check(step, ROUTE, "GEOMETRY placements: the three bolt occurrences sit at %s" % L.BOLT_COMS,
            all(any(all(abs(a - b) < 1e-3 for a, b in zip(c, w)) for c in coms) for w in L.BOLT_COMS) and len(coms) == 3, "got %s" % coms)
    # viewport colours
    try:
        from foamcad.cad import appearance_style
        cols = [tuple(round(v, 2) for v in tuple(c)[:3]) for c in appearance_style.face_colours(plate.ViewObject)]
        J.check(step, ROUTE, "METADATA viewport shows the plate red", set(cols) == {(1.0, 0.0, 0.0)}, "got %s" % set(cols))
    except Exception as exc:  # noqa: BLE001
        J.check(step, ROUTE, "METADATA viewport shows the plate red", False, repr(exc))
    shot("step-import")
    # re-export the imported document through the GUI and compare with the first file
    App.setActiveDocument(doc.Name)
    again = WORK / "machine_gui_again.step"
    dock, r2 = gui_export(again, unit="mm")
    J.check(step, ROUTE, "re-export of the imported document through File > Export with Options", r2 is not None and r2.succeeded and again.is_file(),
            r2.message[:160] if r2 is not None else "no dock")
    first = files.get("mm")
    if first and again.is_file():  # (first is the file that was imported)
        t1, o1 = L.read_text("step", first), L.read_occt(first, "gfirst")
        t2, o2 = L.read_text("step", again), L.read_occt(again, "gagain")
        v1 = sorted(round(s["volume"], 3) for s in o1.get("solids", []))
        v2 = sorted(round(s["volume"], 3) for s in o2.get("solids", []))
        J.check(step, ROUTE, "GEOMETRY re-export equals first export (4 volumes)", v1 == v2 and len(v1) == 4, "%s vs %s" % (v1, v2))
        c1 = sorted(tuple(round(c, 2) for c in s["com"]) for s in o1.get("solids", []))
        c2 = sorted(tuple(round(c, 2) for c in s["com"]) for s in o2.get("solids", []))
        J.check(step, ROUTE, "GEOMETRY re-export equals first export (world centres)", c1 == c2, "%s vs %s" % (c1, c2))
        J.check(step, ROUTE, "METADATA re-export equals first export (product names, colours, face name)",
                t1.get("products") == t2.get("products") and t1.get("colours") == t2.get("colours")
                and t2.get("has_text", {}).get("shank"), "%s | %s" % (t2.get("products"), t2.get("colours")))
    App.closeDocument(doc.Name)
    # the inch-written file: volumes after import (unit conversion on the way in); structure is covered by the defect row in G1
    inch = files.get("inch")
    if inch:
        d_in, r_in = gui_import_step(inch, "W4GuiI")
        vols = sorted(round(o.Shape.Volume, 3) for o in d_in.Objects if o.TypeId.startswith("Part::") and getattr(o, "Shape", None) is not None
                      and o.Shape.Solids)
        J.check(step + " inch file", ROUTE, "File > Import STEP of the inch-written file converts to mm: volumes plate %.1f and bolt %.4f" % (L.PLATE_V, L.BOLT_V),
                r_in is not None and r_in.succeeded and any(L.close(v, L.PLATE_V) for v in vols) and any(L.close(v, L.BOLT_V) for v in vols),
                "volumes=%s unit=%s" % (vols, payload(r_in, "import_report").get("file_unit")))
        App.closeDocument(d_in.Name)
    # negative: truncated file through the GUI
    data = Path(files["mm"]).read_bytes() if files.get("mm") else b""
    cut = WORK / "truncated_gui.step"
    cut.write_bytes(data[: len(data) // 2])
    doc2, r3 = gui_import_step(cut, "W4GuiC")
    J.check(step + " negative", ROUTE, "truncated STEP through File > Import STEP is refused", r3 is not None and not r3.succeeded,
            r3.message[:200] if r3 is not None else "no result (dock missing or still open)")
    J.check(step + " negative", ROUTE, "refusal leaves the document as it was (only its new-document scene)",
            objs(doc2) == _before_import[doc2.Name], "before %s after %s" % (_before_import[doc2.Name], objs(doc2)))
    if r3 is not None and not r3.succeeded:
        J.check(step + " negative", ROUTE, "the message names the file", cut.name.lower() in r3.message.lower(), r3.message[:200])
    dock = option_dock()
    if dock is not None:
        dock._foamcad_close()
        wait(200)
    App.closeDocument(doc2.Name)


# ======================================================================== 3 DXF: export dialog, independent read, import panel
def gui_export_dxf(sketch, path, units, release):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(sketch.Document.Name, sketch.Name)
    Gui.runCommand("FoamCAD_ExportDxf")
    wait(500)
    dialog = window.findChild(QtWidgets.QDialog, "FoamCADExportDxfDialog")
    if dialog is None:
        return None, "dialog not found"
    dialog.findChild(QtWidgets.QLineEdit, "FoamCADExportDxfFile").setText(str(path))
    dialog.findChild(QtWidgets.QComboBox, "FoamCADExportDxfUnits").setCurrentText(units)
    ver = dialog.findChild(QtWidgets.QComboBox, "FoamCADExportDxfVersion")
    ver.setCurrentIndex(max(0, ver.findData(release)))
    dialog.findChild(QtWidgets.QCheckBox, "FoamCADExportDxfOverwrite").setChecked(True)
    status = dialog.findChild(QtWidgets.QLabel, "FoamCADExportDxfStatus")
    dialog.findChild(QtWidgets.QDialogButtonBox, "FoamCADExportDxfButtons").button(QtWidgets.QDialogButtonBox.Ok).click()
    wait(500)
    try:  # the dialog deletes itself on success (WA_DeleteOnClose); the label then reads as gone
        text = status.text() if status else ""
    except RuntimeError:
        text = "(dialog closed itself: accepted)"
    return dialog, text


def step3():
    step = "G3 DXF GUI"
    from Gui import dxf_import_dialog

    doc = new_doc("W4GuiD")
    sk = L.sketch_plate(doc)
    undo_sketch = doc.UndoCount
    written = {}
    for units, release, tag, ins in (("in", "R2000", "AC1015", 1), ("mm", "R12", "AC1009", 4)):
        path = WORK / ("plate_gui_%s_%s.dxf" % (release, units))
        dialog, status = gui_export_dxf(sk, path, units, release)
        J.check(step + " export " + release + units, ROUTE, "Export DXF dialog opens and Ok writes the file (%s)" % status[:100],
                dialog is not None and path.is_file(), status)
        if not path.is_file():
            continue
        written[(units, release)] = path
        d = L.read_text("dxf", path)
        scale = 25.4 if units == "in" else 1.0
        exp = L.expected_plate_dxf(scale)
        J.check(step + " export " + release + units, ROUTE, "independent reader: $ACADVER %s $INSUNITS %d" % (tag, ins),
                d.get("version") == tag and d.get("insunits") == ins, "%s/%s" % (d.get("version"), d.get("insunits")))
        J.check(step + " export " + release + units, ROUTE, "independent reader: LINE 14, CIRCLE 1, ARC 2 and extents %s" % [round(v, 4) for v in exp["extents"]],
                d.get("entities") == exp["entities"] and d.get("extents") is not None
                and all(abs(a - b) < 2e-3 / scale for a, b in zip(d["extents"], exp["extents"])), "%s %s" % (d.get("entities"), d.get("extents")))
    doc.UndoMode = 1
    J.check(step, ROUTE, "export changed nothing in the document (no undo step)", doc.UndoCount == undo_sketch,
            "UndoCount=%d (%d before the exports)" % (doc.UndoCount, undo_sketch))
    App.closeDocument(doc.Name)

    # import each through the Import DXF panel: summary, extrude, one undo step, volume
    for (units, release), path in written.items():
        d2 = new_doc("W4GuiD2")
        d2.UndoMode = 1
        undo0 = d2.UndoCount
        dock = dxf_import_dialog.open_dialog(str(path))
        settle()
        dock = dock or option_dock()
        label = "%s %s" % (release, units)
        J.check(step + " import " + label, ROUTE, "Import DXF panel opens on the exported file", dock is not None)
        if dock is None:
            continue
        summary = window.findChild(QtWidgets.QLabel, "FoamCADDxfSummary")
        text = summary.text() if summary else ""
        J.check(step + " import " + label, ROUTE, "panel summary names 2 closed regions and 3 holes", "2 closed region" in text and "3 hole" in text, repr(text))
        dock._foamcad_fields["extrude"][0].setChecked(True)
        sp = dock._foamcad_fields["distance"][0]
        unit_box = dock._foamcad_fields["distance"][1]
        if unit_box is not None and hasattr(unit_box, "setCurrentText"):
            unit_box.setCurrentText("mm")
        sp.setValue(5.0)
        settle()
        dock._foamcad_apply_button.click()
        settle()
        wait(500)
        ext = next((o for o in d2.Objects if o.TypeId == "Part::Extrusion"), None)
        want = (L.RING_AREA + L.ISLAND_AREA) * 5
        J.check(step + " import " + label, ROUTE, "extruded volume %.3f (units read from the file)" % want,
                ext is not None and L.close(ext.Shape.Volume, want, 2e-5), "got %s" % (ext.Shape.Volume if ext else None))
        J.check(step + " import " + label, ROUTE, "Done is one undo step", d2.UndoCount == undo0 + 1, "%d -> %d" % (undo0, d2.UndoCount))
        App.closeDocument(d2.Name)

    # version headers through the panel
    for version in ("AC1009", "AC1032"):
        path = WORK / ("ver_gui_%s.dxf" % version)
        path.write_text(L.plate_dxf_text(version), encoding="ascii")
        d3 = new_doc("W4GuiV")
        dock = dxf_import_dialog.open_dialog(str(path))
        settle()
        summary = window.findChild(QtWidgets.QLabel, "FoamCADDxfSummary")
        text = summary.text() if summary else ""
        J.check(step + " version " + version, ROUTE, "panel previews 1 closed region (1 hole)", "1 closed region" in text and "1 hole" in text, repr(text))
        dock = dock or option_dock()
        if dock is not None:
            dock._foamcad_close()
            wait(200)
        App.closeDocument(d3.Name)

    # a .dwg in the panel: refusal visible in the panel, nothing imported
    fake = WORK / "fake_gui.dwg"
    fake.write_bytes(b"AC1032" + b"\x00" * 300)
    d4 = new_doc("W4GuiW")
    before = objs(d4)
    try:
        dock = dxf_import_dialog.open_dialog(str(fake))
        settle()
        summary = window.findChild(QtWidgets.QLabel, "FoamCADDxfSummary")
        text = summary.text() if summary else ""
        J.check(step + " DWG", ROUTE, "Import DXF panel on a .dwg shows the refusal and the way out (convert to DXF)",
                ("dwg" in text.lower() or "converter" in text.lower()) and "dxf" in text.lower(), repr(text[:240]))
        dock = dock or option_dock()
        if dock is not None and hasattr(dock, "_foamcad_apply_button"):
            dock._foamcad_apply_button.click()
            settle()
        J.check(step + " DWG", ROUTE, "Done on the refused DWG imports nothing", objs(d4) == before, str(objs(d4)))
        dock = option_dock()
        if dock is not None:
            dock._foamcad_close()
            wait(200)
    except Exception as exc:  # noqa: BLE001
        J.check(step + " DWG", ROUTE, "Import DXF panel on a .dwg does not raise", False, repr(exc))
    App.closeDocument(d4.Name)


# ======================================================================== 4 reimport and associations through the GUI
def step4():
    import Part

    step = "G4 reimport association GUI"
    V, P = App.Vector, App.Placement
    v2 = WORK / "rb_v2_gui.step"
    split = Part.makeBox(10, 4, 10).fuse(Part.makeBox(10, 6, 10, V(0, 4, 0))).Solids[0]   # one solid; the x=0 face stays two faces
    split.exportStep(str(v2))
    doc = App.newDocument("W4GuiG")
    App.setActiveDocument(doc.Name)
    f = L.facade_for(doc)

    def run(op, **p):
        r = L.execute(f, op, **p)
        if not r.succeeded:
            raise AssertionError("%s: %s" % (op, r.message))
        return r

    for name in ("Base", "Old"):
        o = doc.addObject("Part::Box", name)
        o.Length = o.Width = o.Height = 10
    doc.recompute()
    asm = run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    run("CAD.ASSEMBLY.INSERT", assembly=asm, source="Base", name="RA")
    run("CAD.ASSEMBLY.INSERT", assembly=asm, source="Old", name="RB")
    rb = doc.getObject("RB")
    rb.Placement = P(V(40, 0, 0), App.Rotation())
    run("CAD.ASSEMBLY.GROUND", assembly=asm, target="RA")
    run("CAD.ASSEMBLY.MATE.CREATE", assembly=asm, reference1="RA.Face2", reference2="RB.Face1")
    joints = [o for o in doc.Objects if getattr(o, "JointType", None) is not None]
    J.check(step, "setup (script)", "one active mate RA.Face2 - RB.Face1", len(joints) == 1 and not getattr(joints[0], "Suppressed", False))
    # reimport v2 of the part through File > Import STEP into the same document
    _OpenDialog.path = str(v2)
    Gui.runCommand("FoamCAD_ImportStep")
    wait(400)
    dock = option_dock() or options_host._find()
    result = None
    if dock is not None:
        if "structure" in dock._foamcad_fields:
            dock._foamcad_fields["structure"][0].setChecked(False)
        result = resolve(dock._foamcad_apply())
        wait(1000)
    J.check(step, ROUTE, "File > Import STEP of the changed part (v2) applies into the document that holds the mated occurrence",
            result is not None and result.succeeded, result.message[:160] if result is not None else "no dock")
    rep = payload(result, "import_report")
    names = rep.get("objects") or []
    J.check(step, ROUTE, "REIMPORT IS A NEW OBJECT: no association was touched, no preview offered (nothing to preview yet)",
            rb.LinkedObject.Name == "Old" and not getattr(joints[0], "Suppressed", False), "objects=%s" % names)
    # Replace card
    Gui.Selection.clearSelection()
    Gui.runCommand("FoamCAD_AssemblyReplace")
    wait(600)
    card = window.findChild(QtWidgets.QDialog, "FoamCADAssemblyReplaceCard")
    J.check(step, ROUTE, "Replace component card opens", card is not None)
    if card is None:
        return
    buttons = card.findChild(QtWidgets.QDialogButtonBox) or card.findChildren(QtWidgets.QPushButton)
    labels = [b.text() for b in card.findChildren(QtWidgets.QPushButton)]
    J.info(step, "Replace card buttons: %s" % labels)
    J.check(step, ROUTE, "PREVIEW before commit: the card offers a Preview/Check button that shows the association change without applying it",
            any(w in " ".join(labels).lower() for w in ("preview", "check", "dry")), "buttons=%s" % labels)
    tgt = card.findChild(QtWidgets.QComboBox, "FoamCADReplaceTarget")
    src = card.findChild(QtWidgets.QComboBox, "FoamCADReplaceSource")
    tgt.setCurrentIndex(max(0, tgt.findText("RB")))
    want_src = names[0] if names else ""
    idx = next((i for i in range(src.count()) if want_src and src.itemText(i).startswith(want_src.split("0")[0])), -1)
    J.check(step, ROUTE, "the reimported part is offered as the replacement (%s)" % [src.itemText(i) for i in range(src.count())],
            idx >= 0, "wanted %s" % want_src)
    if idx >= 0:
        src.setCurrentIndex(idx)
        undo0 = doc.UndoCount
        # H-2 (BUG-1883): the Preview button shows the association change and applies nothing
        before = objs(doc)
        prev = card.findChild(QtWidgets.QPushButton, "FoamCADReplacePreview")
        if prev is not None:
            QtTest.QTest.mouseClick(prev, QtCore.Qt.LeftButton)
            wait(900)
        ptext = (card.findChild(QtWidgets.QLabel, "FoamCADReplaceReport") or QtWidgets.QLabel()).text()
        J.check(step, ROUTE, "Preview click lists the ambiguous mate (several faces, suspended) before commit",
                "fits several faces" in ptext and "suspended" in ptext, repr(ptext[:300]))
        J.check(step, ROUTE, "Preview changed nothing: objects, link, mate, undo depth",
                objs(doc) == before and rb.LinkedObject.Name == "Old" and doc.UndoCount == undo0
                and not any(getattr(j, "Suppressed", False) for j in joints))
        # the card's commit button reads Done (uniform response), objectName FoamCADCardOk
        ok_button = [b for b in card.findChildren(QtWidgets.QPushButton) if b.objectName() == "FoamCADCardOk"]
        J.check(step, ROUTE, "the card has its Done (commit) button", len(ok_button) == 1,
                str([b.text() for b in card.findChildren(QtWidgets.QPushButton)]))
        if ok_button:
            ok_button[0].click()
            wait(900)
        report = card.findChild(QtWidgets.QLabel, "FoamCADReplaceReport")
        text = report.text() if report else ""
        J.check(step, ROUTE, "after Replace the card reports the ambiguous face with candidates, never a guess", "fits several faces" in text and "suspended" in text, repr(text[:300]))
        J.check(step, ROUTE, "the mate is suspended, not silently re-attached", all(getattr(j, "Suppressed", False) for j in joints))
        J.check(step, ROUTE, "Replace is one undo step", doc.UndoCount == undo0 + 1, "%d -> %d" % (undo0, doc.UndoCount))
    shot("replace-card")
    card.close()
    wait(200)
    App.closeDocument(doc.Name)


def main():
    start = time.time()
    sections = (("1", step1), ("2", None), ("3", step3), ("4", step4))
    files = {}
    src_doc = None
    for key, fn in sections:
        try:
            if key == "1":
                src_doc, files = step1()
            elif key == "2":
                step2(src_doc, files)
                if src_doc is not None:
                    App.closeDocument(src_doc.Name)
            else:
                fn()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            J.check("section " + key, ROUTE, "section ran to the end without raising", False, traceback.format_exc()[-400:])
        finally:
            dock = option_dock()
            if dock is not None:
                try:
                    dock._foamcad_close()
                except Exception:  # noqa: BLE001
                    pass
        print("[INFO] section %s done at %.0f s" % (key, time.time() - start), flush=True)
    J.save()
    asserted = sum(1 for r in J.rows if r.get("result") in ("pass", "fail"))
    print("W4 N9-26 GUI: %d assertions, %d failed" % (asserted, len(J.failed)), flush=True)
    if J.failed or asserted == 0:
        raise RuntimeError("%d failed: %s" % (len(J.failed), "; ".join(J.failed[:12])))


main()
