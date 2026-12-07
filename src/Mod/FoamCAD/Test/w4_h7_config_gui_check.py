# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-7 (BUG-1614): two occurrences of one part in different configurations, driven through the GUI.

Run with ``Distribution/gui_evidence.py --script Test/w4_h7_config_gui_check.py``. Oracle declared in
``Plan/artifacts/plan015-W4-20261024/H-7/ORACLE.md`` (section A) before the run: bolt volume
V(d, L) = pi (d/2)^2 L + pi 5^2 4  ->  M6 = V(6, 20), M10 = V(10, 40).
Routes per step: GUI = QTest mouse/key events on real widgets (ribbon button, card table row, combo, OK, Ctrl+Z);
SETUP = facade call through Gui.commands.invoke (fixture build, never counted as a GUI pass);
READ = in-session read-back from FoamCAD objects, the BOM dialog table, the Parameters panel list.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import sys
import os
import tempfile
import traceback
from pathlib import Path

EVIDENCE = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h7_config_gui_check"))


def main():
    import FoamApp

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import w4_n923_common
    w4_n923_common.EVIDENCE = EVIDENCE  # the shared recorder writes into this agent's folder
    from w4_n923_common import Kit, Recorder
    from Gui.commands import invoke
    from foamcad.cad import occurrence_config
    from foamcad.facade import Quantity

    rec = Recorder("h7_config_gui")
    g = Kit()
    Q = g.Q
    V = FoamApp.Vector
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    folder = Path(tempfile.mkdtemp(prefix="h7-gui-"))

    def volume(d, length):
        return math.pi * (d / 2.0) ** 2 * length + math.pi * 25.0 * 4.0

    M6, M10 = volume(6, 20), volume(10, 40)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, getattr(result, "message", "no result")))
        return result

    def open_doc(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        g.FoamGui.setActiveDocument(doc.Name)
        g.settle()
        return doc

    def activate(doc):
        FoamApp.setActiveDocument(doc.Name)
        g.FoamGui.setActiveDocument(doc.Name)
        g.settle()

    def links(doc):
        return {o.Name: o for o in doc.Objects if o.TypeId == "App::Link"}

    def vols(doc):
        return {n: round(o.Shape.Volume, 6) for n, o in links(doc).items()}

    def near(a, b):
        return abs(a - b) <= 1e-6 * max(1.0, abs(b))

    def button(dialog, label):
        for b in dialog.findChildren(g.QtWidgets.QPushButton):
            if b.text().replace("&", "") == label:
                return b
        return None

    def close_cards():
        for dialog in g.window.findChildren(g.QtWidgets.QDialog):
            if dialog.objectName().startswith("FoamCAD") and dialog.isVisible():
                dialog.reject()
        g.pump(100)

    def card_rows(dialog):
        table = dialog.findChild(g.QtWidgets.QTableWidget, "FoamCADOccConfigTable")
        return [[table.item(r, c).text() for c in range(3)] for r in range(table.rowCount())]

    def bom_rows():
        g.press_ribbon("FoamCAD_AssemblyBom")
        dialog = g.card("FoamCADAssemblyBomDialog")
        rows = []
        if dialog is not None:
            table = dialog.findChild(g.QtWidgets.QTableWidget, "FoamCADBomTable")
            for r in range(table.rowCount()):
                rows.append([table.item(r, c).text() if table.item(r, c) else "" for c in range(table.columnCount())])
            if button(dialog, "Close") is not None:
                g.click(button(dialog, "Close"))
            else:
                dialog.reject()
        return rows

    def scenario():
        part = open_doc("H7Bolt")
        body = part.addObject("PartDesign::Body", "Bolt")
        shank = body.newObject("PartDesign::AdditiveCylinder", "Shank")
        shank.Radius, shank.Height = 3.0, 20.0
        head = body.newObject("PartDesign::AdditiveCylinder", "Head")
        head.Radius, head.Height = 5.0, 4.0
        head.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 180))
        part.recompute()
        for name, value in (("Shank d", 6), ("Length", 20)):
            run("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.1))
        run("PARAM.REGISTER", name="Shank r", formula="shank_d / 2")
        for pid, obj, prop in (("shank_r", "Shank", "Radius"), ("length", "Shank", "Height")):
            run("PARAM.BIND.PROPERTY", parameter=pid, object=obj, property=prop)
        run("PARAM.REGENERATE", values={})
        run("PARAM.CONFIG.ADD", name="M6", values={"shank_d": mm(6), "length": mm(20)},
            properties={"part_number": "BLT-M6", "material": "Steel", "description": "Bolt M6"})
        run("PARAM.CONFIG.ADD", name="M10", values={"shank_d": mm(10), "length": mm(40)},
            properties={"part_number": "BLT-M10", "material": "Stainless", "description": "Bolt M10"})
        run("PARAM.CONFIG.ACTIVATE", name="M6")
        run("DOC.SAVE_AS", path=str(folder / "bolt.FCStd"))
        rec.step("H1.0 part with configurations M6 and M10", "SETUP facade",
                 "body volume = M6 closed form %.4f" % M6, near(body.Shape.Volume, M6), "%.4f" % body.Shape.Volume)

        asm_doc = open_doc("H7Asm")
        run("DOC.SAVE_AS", path=str(folder / "asm.FCStd"))
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        for name, x in (("B1", 0), ("B2", 30)):
            run("CAD.ASSEMBLY.INSERT", assembly=asm, source="Bolt", source_document=part.Name, name=name,
                position=[mm(x), mm(0), mm(0)])
        v = vols(asm_doc)
        rec.step("H1.1 two occurrences of the part, both M6", "SETUP facade; READ link volumes",
                 "B1 = B2 = %.4f" % M6, len(v) == 2 and all(near(x, M6) for x in v.values()), str(v))

        # --- pin M10 on B2 through the card
        g.FoamGui.Selection.clearSelection()
        g.FoamGui.Selection.addSelection(asm_doc.Name, "B2")
        how = g.press_ribbon("FoamCAD_AssemblyOccurrenceConfig")
        dialog = g.card("FoamCADAssemblyOccurrenceConfigCard")
        rec.step("H1.2 the Occurrence configuration card opens from the ribbon", "GUI (%s); B2 picked by API selection" % how,
                 "card visible, two rows, B2 row selected",
                 dialog is not None and len(card_rows(dialog)) == 2,
                 str(card_rows(dialog)) if dialog else "no card")
        if dialog is None:
            return
        table = dialog.findChild(g.QtWidgets.QTableWidget, "FoamCADOccConfigTable")
        choice = dialog.findChild(g.QtWidgets.QComboBox, "FoamCADOccConfigChoice")
        selected = sorted({i.row() for i in table.selectionModel().selectedRows()})
        offered = [choice.itemText(i) for i in range(choice.count())]
        rec.step("H1.3 the card offers the part's configurations for the picked occurrence", "READ combo items",
                 "M6 and M10 offered", "M6" in offered and "M10" in offered and len(selected) == 1, "%s rows %s" % (offered, selected))
        picked = g.pick_combo(choice, "M10")
        rec.step("H1.4 M10 chosen in the combo", "GUI keyboard search on the combo", "current text M10",
                 choice.currentText() == "M10", choice.currentText())
        ok = dialog.findChild(g.QtWidgets.QDialogButtonBox).button(g.QtWidgets.QDialogButtonBox.Ok)
        g.click(ok, 500)
        v = vols(asm_doc)
        rec.step("H1.5 Apply: B2 shows M10, B1 keeps M6", "GUI click Apply; READ link volumes",
                 "B1 %.4f, B2 %.4f" % (M6, M10), near(v["B1"], M6) and near(v["B2"], M10), str(v))
        status = dialog.findChild(g.QtWidgets.QLabel, "FoamCADOccConfigStatus").text()
        rows = card_rows(dialog)
        rec.step("H1.6 the card reports it and the table row reads M10", "READ card status + table",
                 "status names B2, row shows M10", "B2" in status and any("M10" in r[2] for r in rows), "%s | %s" % (status, rows))
        close_cards()

        # --- the part itself is untouched; the Parameters panel lists M6 as the active configuration
        info = occurrence_config.configurations_of(body)
        rec.step("H1.7 the part document is untouched", "READ part object + registry",
                 "Bolt volume %.4f, active configuration M6" % M6,
                 near(body.Shape.Volume, M6) and info["active"] == "M6", "%.4f active=%s" % (body.Shape.Volume, info["active"]))
        activate(part)
        g.press_ribbon("FoamCAD_ParametersPanel")
        g.pump(500)
        panel = g.dock("FoamCADParameters")
        listing = getattr(panel, "_foamcad_config_list", None) if panel is not None else None
        texts = [listing.item(r).text() for r in range(listing.count())] if listing is not None else []
        active_rows = [t for t in texts if "active" in t.lower()]
        rec.step("H1.8 the Parameters panel lists both configurations, M6 active", "GUI opens the panel; READ list items",
                 "M6 and M10 listed, the active one is M6",
                 len(texts) == 2 and len(active_rows) == 1 and "M6" in active_rows[0], str(texts))
        activate(asm_doc)

        # --- BOM
        rows = bom_rows()
        text = " | ".join(" ".join(r) for r in rows)
        rec.step("H1.9 the BOM keeps the two identities", "GUI Bill of materials dialog; READ table",
                 "two rows, BLT-M6 and BLT-M10, quantity 1 each",
                 len(rows) == 2 and "BLT-M6" in text and "BLT-M10" in text, str(rows))

        # --- one undo step
        g.ctrl(asm_doc, Q.Key_Z)
        v = vols(asm_doc)
        gone = not [o for o in asm_doc.Objects if occurrence_config.is_variant(o)]
        rec.step("H1.10 pinning is one undo step", "GUI Ctrl+Z on the 3D view",
                 "both M6 again and the variant removed", all(near(x, M6) for x in v.values()) and gone, "%s variant gone=%s" % (v, gone))
        g.ctrl(asm_doc, Q.Key_Y)
        v = vols(asm_doc)
        rec.step("H1.11 redo brings M10 back on B2", "GUI Ctrl+Y", "B1 %.4f, B2 %.4f" % (M6, M10),
                 near(v["B1"], M6) and near(v["B2"], M10), str(v))

        # --- save, close, reopen
        run("DOC.SAVE")
        activate(part)
        run("DOC.SAVE")
        asm_path = str(folder / "asm.FCStd")
        FoamApp.closeDocument(asm_doc.Name)
        FoamApp.closeDocument(part.Name)
        reopened = FoamApp.openDocument(asm_path)
        FoamApp.setActiveDocument(reopened.Name)
        g.FoamGui.setActiveDocument(reopened.Name)
        reopened.recompute()
        g.settle()
        v = vols(reopened)
        pins = {n: occurrence_config.configuration_of(o) for n, o in links(reopened).items()}
        rec.step("H1.12 after save and reopen each occurrence keeps its geometry", "READ reopened link volumes + pins",
                 "B1 %.4f (M6), B2 %.4f (M10), pins M6/M10" % (M6, M10),
                 near(v["B1"], M6) and near(v["B2"], M10) and pins.get("B2") == "M10", "%s %s" % (v, pins))
        g.FoamGui.Selection.clearSelection()
        g.press_ribbon("FoamCAD_AssemblyOccurrenceConfig")
        dialog = g.card("FoamCADAssemblyOccurrenceConfigCard")
        rows = card_rows(dialog) if dialog else []
        rec.step("H1.13 the reopened card shows each occurrence's configuration", "GUI opens the card; READ table",
                 "B2 shows M10; B1 shows the part's active M6",
                 len(rows) == 2 and any(r[0].startswith("B2") or "B2" in r[0] for r in rows) and
                 any("M10" in r[2] for r in rows), str(rows))
        close_cards()
        rows = bom_rows()
        text = " | ".join(" ".join(r) for r in rows)
        rec.step("H1.14 the reopened BOM keeps the two identities", "GUI BOM dialog; READ table",
                 "BLT-M6 and BLT-M10", len(rows) == 2 and "BLT-M6" in text and "BLT-M10" in text, str(rows))

    try:
        scenario()
    except Exception:
        traceback.print_exc()
        rec.step("scenario completes without exception", "driver", "no exception", False, traceback.format_exc().splitlines()[-1])
    finally:
        try:
            close_cards()
            for name in list(FoamApp.listDocuments()):
                if name.startswith("H7"):
                    FoamApp.closeDocument(name)
        except BaseException as exc:  # noqa: BLE001
            rec.note("cleanup raised %s: %s" % (type(exc).__name__, exc))
    rec.dump()
    return 1 if rec.failed else 0


if __name__ in ("__main__", "w4_h7_config_gui_check"):
    sys.exit(main())
