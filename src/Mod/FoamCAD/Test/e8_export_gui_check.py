# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: export units, coordinate system and glTF up axis from File > Export
(BUG-1070/1071), and the IFC import colour on the view (BUG-1000).

A person exports a 30 x 20 x 10 mm box: File > Export, a .step name, then the Export options dock. The check
reads the dock's fields, picks "inch" and the coordinate system LCS (placed at (100, 0, 0), turned 90 deg about
Z) and chooses Done. The file must declare INCH and read back (the reader converts to mm) at the box's size in
the LCS frame. Esc on the dock writes nothing. A .glb export offers the up axis and writes Z when asked.
Finally an IFC with a coloured wall is imported and the imported solid shows that colour.

The OS save-file dialog cannot be driven from Qt, so the check answers it by patching
QFileDialog.getSaveFileName; everything after the path is the real command.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import resolve  # noqa: E402
import json
import os
import struct
import sys
import tempfile
import time
import traceback
from pathlib import Path

# BUG-4901: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never calls the
# static QFileDialog functions replaced below; the check then waited in that dialog. It is read at each dialog.
os.environ.pop("FOAMCAD_MCP_INPUT", None)


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def find_dock():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def open_export(path, command="FoamCAD_ExportWithOptions"):
        # A6-23: File > Export writes on Save with the last options; Export with Options... opens the dock.
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(path), ""))
        FoamGui.runCommand(command)
        settle(0.8)
        return find_dock()

    folder = Path(tempfile.mkdtemp(prefix="foamcad-e8-export-"))
    patched = QtWidgets.QFileDialog.getSaveFileName
    docs = []
    try:
        doc = FoamApp.newDocument("E8ExportGUI")
        docs.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        result = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(30), width=mm(20), height=mm(10)))
        check("fixture box created", result is not None and result.succeeded)
        lcs = doc.addObject("Part::LocalCoordinateSystem", "LCS")
        lcs.Placement = FoamApp.Placement(FoamApp.Vector(100, 0, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 90))
        doc.recompute()
        FoamGui.Selection.clearSelection()

        # --- A6-23: File > Export writes the file on Save, no dock
        quick = folder / "quick.step"
        dock = open_export(quick, "FoamCAD_Export")
        end = time.time() + 20.0
        while not quick.is_file() and time.time() < end:
            settle(0.2)
        check("File > Export writes the file on Save with no dock", dock is None and quick.is_file())

        # --- STEP: the dock offers unit and coordinate system; Esc writes nothing
        step = folder / "block.step"
        dock = open_export(step)
        check("File > Export with Options opens the Export options dock", dock is not None)
        fields = dock._foamcad_fields if dock is not None else {}
        unit, frame = fields.get("exchange_unit", (None,))[0], fields.get("frame", (None,))[0]
        units = [unit.itemText(i) for i in range(unit.count())] if unit is not None else []
        frames = [frame.itemText(i) for i in range(frame.count())] if frame is not None else []
        check("the dock offers 'Write in units' %s, default mm" % units,
              units == ["mm", "cm", "m", "inch", "ft"] and unit.currentText() == "mm")
        check("the dock offers the coordinate system LCS %s, default the document origin" % frames,
              "LCS" in frames and frame.currentText() == "Document origin")
        if unit is not None:
            unit.setFocus()
            QtTest.QTest.keyClick(unit, QtCore.Qt.Key_Escape)
            settle(0.6)
        check("Esc closes the dock and writes no file", find_dock() is None and not step.exists())

        dock = open_export(step)
        fields = dock._foamcad_fields if dock is not None else {}
        fields["exchange_unit"][0].setCurrentText("inch")
        fields["frame"][0].setCurrentText("LCS")
        settle(0.2)
        result = resolve(dock._foamcad_apply())
        settle(0.8)
        check("Done exports (%s)" % (result.message[:120] if result is not None else None),
              result is not None and result.succeeded and step.is_file())
        text = step.read_text(encoding="latin-1") if step.is_file() else ""
        check("the file declares INCH", "CONVERSION_BASED_UNIT('INCH'" in text)
        box = Part.read(str(step)).BoundBox if step.is_file() else None
        # The box spans x 0..30, y 0..20 in the model; in LCS (origin x=100, turned 90 deg) x' = y, y' = 100 - x.
        want = (0.0, 70.0, 0.0, 20.0, 100.0, 10.0)
        got = (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax) if box else None
        check("read back in mm it is the box in the LCS frame %s = %s" % (got, want),
              got is not None and all(abs(a - b) < 1e-6 for a, b in zip(got, want)))
        receipt = json.loads(Path(str(step) + ".json").read_text(encoding="utf-8")) if Path(str(step) + ".json").is_file() else {}
        check("the receipt records unit and frame (%s, %s)" % (receipt.get("unit"), receipt.get("frame")),
              "inch" in json.dumps(receipt).lower() and "LCS" in json.dumps(receipt))

        # --- glTF: the up axis is a dock choice
        glb = folder / "block.glb"
        dock = open_export(glb)
        fields = dock._foamcad_fields if dock is not None else {}
        up = fields.get("gltf_up_axis", (None,))[0]
        check("a .glb export offers the up axis, default Y",
              up is not None and up.currentText() == "Y" and "exchange_unit" not in fields)
        if up is not None:
            up.setCurrentText("Z")
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            check("Done writes the .glb", result is not None and result.succeeded and glb.is_file())
            nodes = []
            if glb.is_file():
                data = glb.read_bytes()
                length = struct.unpack_from("<I", data, 12)[0]
                nodes = json.loads(data[20:20 + length]).get("nodes", [])
            check("Z up adds the 'FoamCAD Z up' root node", any(n.get("name") == "FoamCAD Z up" for n in nodes))

        # --- IFC import: the wall's colour reaches the view
        from foamcad.publish import ifc_writer as W

        v = [(x, y, z) for x in (0.0, 1000.0) for y in (0.0, 200.0) for z in (0.0, 2700.0)]
        quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        tri = [t for a, b, c, e in quads for t in ((a, b, c), (a, c, e))]
        spec = W.ModelSpec(schema="IFC4", unit="mm", site_offset_mm=(0.0, 0.0, 0.0), offset_mode="site_placement",
                           project_guid=W.derive_guid("p"), site_guid=W.derive_guid("s"),
                           building_guid=W.derive_guid("b"),
                           storeys=[W.StoreySpec("Level 0", W.derive_guid("l0"), 0.0)])
        spec.elements.append(W.ElementSpec(W.derive_guid("w"), "Red wall", "IfcWall",
                                           W.Frame((0.0, 0.0, 0.0), (0, 0, 1), (1, 0, 0)), W.Mesh(v, tri, True),
                                           "Level 0", colour=(0.8, 0.1, 0.1), material="Brick"))
        ifc = folder / "wall.ifc"
        ifc.write_text(W.write_ifc(spec)[0], encoding="utf-8")
        target = FoamApp.newDocument("E8IfcGUI")
        docs.append(target.Name)
        FoamApp.setActiveDocument(target.Name)
        result = _settled(invoke("PUB.IFC_IMPORT", path=str(ifc)))
        settle(0.5)
        walls = [o for o in target.Objects if getattr(o, "IfcClass", "") == "IfcWall"]
        colour = tuple(round(c, 3) for c in walls[0].ViewObject.ShapeColor[:3]) if walls else None
        check("PUB.IFC_IMPORT imports the wall (%s)" % (result.message[:100] if result is not None else None),
              result is not None and result.succeeded and len(walls) == 1)
        check("the imported wall shows the file's colour %s" % (colour,),
              colour is not None and all(abs(a - b) < 0.01 for a, b in zip(colour, (0.8, 0.1, 0.1))))
        # --- BUG-591: a dimension whose vertex is lost, exported by TechDraw's own (GUI) engine
        sheetdoc = FoamApp.newDocument("E8DanglingGUI")
        docs.append(sheetdoc.Name)
        FoamApp.setActiveDocument(sheetdoc.Name)
        raw = sheetdoc.addObject("Part::Feature", "Raw")
        raw.Shape = Part.makeBox(100, 50, 20)
        sheetdoc.recompute()

        def vertex_at(at):
            return next("Vertex%d" % i for i, v in enumerate(raw.Shape.Vertexes, 1)
                        if (v.Point - FoamApp.Vector(*at)).Length < 1e-6)

        made = _settled(invoke("DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape"))
        sheet = next(a.payload["sheet"] for a in made.artifacts if a.kind == "drawing_sheet")
        _settled(invoke("DRAWING.VIEW.BASE", sheet=sheet, source="Raw", direction="front", name="Front"))
        dim = _settled(invoke("DRAWING.DIMENSION", view="Front", edge="Raw." + vertex_at((0, 0, 0)),
                     edge2="Raw." + vertex_at((100, 0, 0)), kind="horizontal", name="Hd"))
        check("tracked dimension made (%s)" % (dim.message[:80] if dim is not None else None),
              dim is not None and dim.succeeded)
        raw.Shape = Part.makeBox(100, 50, 20, FoamApp.Vector(10, 0, 0))
        sheetdoc.recompute()
        _settled(invoke("DRAWING.REFRESH", sheet=sheet))
        settle(1.0)
        svg = folder / "dangling.svg"
        result = _settled(invoke("DRAWING.EXPORT.SVG", sheet=sheet, path=str(svg)))
        engine = next((a.payload.get("engine") for a in result.artifacts if a.kind == "drawing_svg"), None) \
            if result is not None else None
        text = svg.read_text(encoding="utf-8", errors="replace") if svg.is_file() else ""
        check("the dimension is flagged dangling", sheetdoc.getObject("Hd").FcStatus == "dangling")
        check("TechDraw's own engine wrote the SVG (engine %s)" % engine, engine == "techdraw_gui")
        check("the stock engine prints DANGLING for the lost dimension", "DANGLING" in text)

        # --- A6-24: the ribbon's Exact Geometry runs the Publish panel's generator: no folder picker, no modal,
        # the panel's directory, and the written files listed in the panel
        FoamApp.setActiveDocument(doc.Name)
        faces = ["Block.Face%d" % i for i in range(1, 7)]
        made = _settled(invoke("SEM.SURFACE.CREATE", name="walls", role="wall", members=faces))
        check("A6-24 fixture: one wall region on all six faces", made is not None and (made.succeeded or made.needs_review))
        modal_seen = []
        pickers = []
        real_dir = QtWidgets.QFileDialog.getExistingDirectory
        QtWidgets.QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: pickers.append(a) or "")
        try:
            FoamGui.runCommand("FoamCAD_GenerateExact")
            for _ in range(10):
                settle(0.2)
                if app.activeModalWidget() is not None:
                    modal_seen.append(app.activeModalWidget().windowTitle())
            pdock = window.findChild(QtWidgets.QDockWidget, "FoamCADValidatePublish")
            check("A6-24 Exact Geometry opens the Validate and Publish panel", pdock is not None and pdock.isVisible())
            check("A6-24 no folder picker and no modal (%s, %s)" % (len(pickers), modal_seen),
                  not pickers and not modal_seen)
            if pdock is not None:
                pdock._foamcad_options["require_fluid"].setChecked(False)
                out = folder / "package"
                out.mkdir()
                pdock._foamcad_directory.setText(str(out))
                FoamGui.runCommand("FoamCAD_GenerateExact")
                listed = []
                for _ in range(40):
                    settle(0.25)
                    widget = pdock.findChild(QtWidgets.QListWidget, "FoamCADPublishWritten")
                    listed = [widget.item(i).text() for i in range(widget.count())] if widget is not None else []
                    if listed:
                        break
                status = pdock._foamcad_status._text if hasattr(pdock._foamcad_status, "_text") else ""
                check("A6-24 the written files are listed and on disk: %s (status %r)" % (listed, status[:160]),
                      bool(listed) and all(Path(p).is_file() for p in listed))
        finally:
            QtWidgets.QFileDialog.getExistingDirectory = real_dir

        # --- BUG-1001: the stock BIM Wall button on a selected line goes into the journal as a native checkpoint
        from Gui import bim_adapter
        from Gui.commands import session

        bimdoc = FoamApp.newDocument("E8BimGUI")
        docs.append(bimdoc.Name)
        FoamApp.setActiveDocument(bimdoc.Name)
        base = bimdoc.addObject("Part::Feature", "Baseline")
        base.Shape = Part.makeLine(FoamApp.Vector(0, 0, 0), FoamApp.Vector(4000, 0, 0))
        bimdoc.recompute()
        settle(0.3)
        missing = bim_adapter.ensure_bim_commands()
        journal_before = len(list(session(bimdoc).journal))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(base)
        FoamGui.runCommand("Arch_Wall")
        settle(1.0)
        walls = [o for o in bimdoc.Objects if getattr(getattr(o, "Proxy", None), "Type", "") == "Wall"]
        entries = list(session(bimdoc).journal)[journal_before:]
        native = [e for e in entries if e.command_id == "OBSERVER.DETECTED_CHANGE"]
        check("the stock Arch_Wall button made a wall from the selected line (missing %s)" % missing,
              not missing and len(walls) == 1)
        check("the stock edit is journaled as a native checkpoint (%s)" % [(e.command_id, e.source) for e in entries],
              any(walls[0].Name in e.modified and "Wall" in str(e.source) for e in native) if walls else False)

        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-e8-export.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        QtWidgets.QFileDialog.getSaveFileName = patched
        dock = find_dock()
        if dock is not None and hasattr(dock, "_foamcad_close"):
            dock._foamcad_close()
        for name in docs:
            try:
                if FoamApp.getDocument(name):
                    FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001 - already closed
                pass
    print("E8 EXPORT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "e8_export_gui_check"):
    sys.exit(main())
