# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: four forms that must do what they show (PLAN-037 d2).

BUG-4758: Repair Layout Link, Locate, then the second candidate chosen in the list: the link follows that file.
BUG-4761: Export with Options in metres, then the plain Export: metres again; back to mm: mm again.
BUG-4793: with View 1 of three deleted, Save View suggests a free name; a name in use is asked about first.
BUG-4798: Import STL with Convert to solid: "Prepare after import" is grey, for it is not applied.
Run: Distribution/gui_evidence.py --script Test/bug4758_forms_gui_check.py --json <out>
"""
import re
import shutil
import sys
import tempfile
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

OPTIONS = "FoamCADOptions"


def widest(path):
    """The largest X among the vertices of an ASCII STL."""
    return max(float(x) for x in re.findall(r"vertex\s+(\S+)", path.read_text(encoding="latin-1")))


def scenario(live, lane):
    run = R.Run(live, lane)
    folder = Path(tempfile.mkdtemp(prefix="bug4758_"))
    opened = []

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def wait(fn, seconds=15):
        end = time.monotonic() + seconds
        value = fn()
        while not value and time.monotonic() < end:
            time.sleep(0.3)
            value = fn()
        return value

    def case(label, fn):
        try:
            live.esc_to_idle()
            fn()
        except Exception as exc:  # noqa: BLE001 - one case must not hide the next
            lane.check(False, "%s ran" % label, repr(exc)[:400])
        live.shot(label)

    def block(doc):
        obj = doc.addObject("Part::Box", "Block")
        obj.Length = obj.Width = obj.Height = 20

    def repair():
        names = ("one", "two")
        master_path = folder / "LayMaster.FCStd"
        run.fresh("Part", lambda doc: None)
        part_name = run.doc

        def master():
            doc = App.newDocument("LayMaster")
            opened.append(doc.Name)
            plane = doc.addObject("Part::DatumPlane", "MidPlane")
            plane.Placement.Base = App.Vector(0, 0, 50)
            doc.recompute()
            App.setActiveDocument(doc.Name)
            doc.saveAs(str(master_path))
            return doc.Name
        name = L.on_gui(master)

        def publish():
            from Gui import commands
            return commands.invoke("CAD.LAYOUT.PUBLISH", name="Mid", kind="datum_plane", source="MidPlane")
        L.on_gui(publish)
        time.sleep(2)

        def close_master():
            App.getDocument(name).save()
            App.closeDocument(name)
            opened.remove(name)
            App.setActiveDocument(part_name)
            App.getDocument(part_name).saveAs(str(folder / "Part.FCStd"))
        L.on_gui(close_master)

        def consume():
            from Gui import commands
            return commands.invoke("CAD.LAYOUT.CONSUME", interface="Mid", source=str(master_path), mode="manual")
        L.on_gui(consume)
        lane.check(wait(lambda: ask(lambda doc: doc.getObject("Mid") is not None)), "fixture: the link is made")
        for sub in names:
            (folder / sub).mkdir()
            shutil.copy(str(master_path), str(folder / sub / "LayMaster.FCStd"))
        master_path.unlink()

        def form():
            from Gui import panel_layout
            panel_layout.show_layout_panel()
            panel_layout.repair(action="locate", search=[str(folder / sub) for sub in names])
        L.on_gui(form)
        time.sleep(0.8)

        def state():
            import FoamGui
            from PySide6 import QtWidgets
            window = FoamGui.getMainWindow()
            box = next((b for b in window.findChildren(QtWidgets.QComboBox, "FoamCADLayoutRepair_source")
                        if b.isVisible()), None)
            return [box.itemData(i) for i in range(box.count())] if box is not None else []

        def click_ok():
            import FoamGui
            from PySide6 import QtWidgets
            box = next(b for b in FoamGui.getMainWindow().findChildren(QtWidgets.QComboBox, "FoamCADLayoutRepair_source")
                       if b.isVisible())
            box.window().findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
        L.on_gui(click_ok)
        found = wait(lambda: L.on_gui(state))
        if not lane.check(len(found) == 2, "BUG-4758: Locate lists both files", found):
            return
        live.shot("repair-list")
        live.ptr(action="click", widget="FoamCADLayoutRepair_source", point=[60, 8], wait_ms=300)
        live.keys("Down", widget="FoamCADLayoutRepair_source", wait_ms=400)

        def text():
            import FoamGui
            from PySide6 import QtWidgets
            return next(b.currentText() for b in FoamGui.getMainWindow().findChildren(
                QtWidgets.QComboBox, "FoamCADLayoutRepair_source") if b.isVisible())
        shown = L.on_gui(text)
        lane.check(Path(found[1]).parent.name in shown, "BUG-4758: the second file is chosen", shown)
        undo0 = run.undo()
        L.on_gui(click_ok)
        undo1 = run.wait_undo(undo0)

        def follows(doc):
            """The link records: every text property that names the master file."""
            return " | ".join(str(getattr(obj, p)) for obj in doc.Objects for p in obj.PropertiesList
                              if obj.getTypeIdOfProperty(p) == "App::PropertyString" and "LayMaster" in getattr(obj, p))
        record = ask(follows)
        folder_name = Path(found[1]).parent.name
        lane.check(undo1 == undo0 + 1 and re.search(r"[\\/]%s[\\/]" % folder_name, record) and "[same" not in record,
                   "BUG-4758: the link follows the chosen file", {"undo": [undo0, undo1], "record": record[-600:]})

    def export(path, unit=None):
        def path_answer():
            import sys as _sys
            for module in {id(m): m for n, m in _sys.modules.items() if n.endswith("commands_export")}.values():
                module.inject_path(str(path))
        L.on_gui(path_answer)
        live.tree_select("Block")
        live.open_tool("FoamCAD_ExportWithOptions" if unit else "FoamCAD_Export")
        if unit:
            if not lane.check(run.choose("mesh_units", unit), "BUG-4761: units %s chosen" % unit):
                return None
            live.commit()
        return round(widest(path), 6) if wait(path.is_file) and not time.sleep(1) else None

    def exports():
        run.fresh("Export", block)
        first = export(folder / "a.stl")
        lane.check(first == 20, "BUG-4761: the plain Export writes mm at first", first)
        got = export(folder / "b.stl", "m"), export(folder / "c.stl")
        lane.check(got == (0.02, 0.02), "BUG-4761: Export with Options in m, then the plain Export: metres", got)
        got = export(folder / "d.stl", "mm"), export(folder / "e.stl")
        lane.check(got == (20, 20), "BUG-4761: back to mm, then the plain Export: mm", got)

    def views():
        run.fresh("Views", block)

        def names():
            def read(doc):
                from Gui.commands_views import view_names
                return view_names(doc)
            return ask(read)

        def stored():
            def read(doc):
                from foamcad.cad import camera_ops
                return {k: str(v) for k, v in camera_ops.load_store(doc).items()}
            return ask(read)

        def dialogs():
            return str(live.ui().get("dialogs"))

        for _number in range(3):
            live.open_tool("FoamCAD_SaveNamedView", wait_ms=1000)
            live.keys("Return", wait_ms=1200)
        lane.check(names() == ["View 1", "View 2", "View 3"], "fixture: three views", names())
        live.ex("CAD.CAMERA.DELETE", name="View 1")
        wait(lambda: "View 1" not in names())
        live.open_tool("FoamCAD_Top" if "FoamCAD_Top" in live.ribbon else "Std_ViewFitAll")
        before = stored()
        live.open_tool("FoamCAD_SaveNamedView", wait_ms=1000)
        live.keys("Return", wait_ms=1200)
        after = stored()
        lane.check(len(before) == 2 and len(after) == 3 and all(after.get(k) == v for k, v in before.items()),
                   "BUG-4793: Save View with its suggested name replaces nothing", sorted(after))
        def turn(_doc):
            import FoamGui
            FoamGui.ActiveDocument.ActiveView.viewIsometric()
        ask(turn)
        time.sleep(1)
        for answer, wanted in (("Escape", 0), ("Yes", 1)):
            undo0, before = run.undo(), stored()
            live.open_tool("FoamCAD_SaveNamedView", wait_ms=1000)
            live.keys("ctrl+a", wait_ms=200)
            live.typ("view 3", wait_ms=200)
            live.keys("Return", wait_ms=1000)
            lane.check("already" in dialogs() or "Replace" in dialogs() or "QMessageBox" in dialogs(),
                       "BUG-4793: a name in use is asked about", dialogs()[:300])
            live.shot("views-ask-%s" % wanted)
            if answer == "Yes":
                live.ptr(action="click", item="Yes", wait_ms=1500)
            else:
                live.keys(answer, wait_ms=1500)
            changed = [k for k, v in stored().items() if before.get(k) != v]
            lane.check(run.undo() == undo0 + wanted and len(names()) == 3 and changed == ["View 3"] * wanted,
                       "BUG-4793: %s %s" % (answer, "replaces it in one step" if wanted else "keeps the old one"),
                       [names(), undo0, run.undo()])

    def stl():
        source = folder / "in.stl"
        run.fresh("Stl", block)

        def write(doc):
            import Mesh
            Mesh.Mesh(doc.Block.Shape.tessellate(0.1)).write(str(source))

            from Gui import options_host
            old = options_host.file_dialog
            options_host.file_dialog = lambda *a, **k: str(source)
            return old
        old = ask(write)
        try:
            live.open_tool("FoamCAD_ImportStl", wait_ms=1500)
        finally:
            L.on_gui(lambda: setattr(sys.modules["Gui.options_host"], "file_dialog", old))

        def box():
            import FoamGui
            from PySide6 import QtWidgets
            dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, OPTIONS)
            fields = getattr(dock, "_foamcad_fields", {})
            return [(fields[k][0].isEnabled(), fields[k][0].isChecked()) for k in ("to_solid", "prepare")]
        lane.check(L.on_gui(box)[1][0] is True, "BUG-4798: Prepare after import is offered for the plain import")
        live.tick("prepare", True)
        live.tick("to_solid", True)
        lane.check(L.on_gui(box) == [(True, True), (False, True)],
                   "BUG-4798: with Convert to solid it is grey", L.on_gui(box))
        live.shot("stl-solid")
        live.tick("to_solid", False)
        lane.check(L.on_gui(box) == [(True, False), (True, True)],
                   "BUG-4798: without it the box is back as it was", L.on_gui(box))
        live.keys("Escape", wait_ms=600)

    try:
        for label, fn in (("repair", repair), ("exports", exports), ("views", views), ("stl", stl)):
            case(label, fn)
    finally:
        try:
            live.esc_to_idle()
            run.close_doc()
            L.on_gui(lambda: [App.closeDocument(n) for n in opened if n in App.listDocuments()])
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug4758_forms_gui_check", timeout=500)
