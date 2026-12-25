# SPDX-License-Identifier: LGPL-2.1-or-later
"""Files FoamCAD 1.1.6 wrote after a region or a named body was deleted give their names back (F-11-22).

fixtures/p38_names_116: a duct and a block with seven regions; in 1.1.6 the region `spare` (region*) or the body Block
(body*) was deleted and the file saved; *_recovery is the autosave's copy, *_again was opened (no names), given another
body and saved once more. state.json holds names, faces and FoamMesh package 1.1.6 had before and after the delete.
Run: Distribution/gui_evidence.py --script Test/p38_names_lost_116_gui_check.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtWidgets

sys.path.insert(0, os.path.join(App.getHomePath(), "Mod", "FoamCAD", "Test"))
from job_wait import resolve  # noqa: E402

from Gui import autosave, panel  # noqa: E402
from Gui.commands import invoke, session  # noqa: E402


def settle(seconds=0.6):
    app = QtWidgets.QApplication.instance()
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def do(command, **params):
    result = resolve(invoke(command, **params))
    settle(0.4)
    return result


def state(doc):
    """The names with their identity, role and faces, and what FoamMesh gets."""
    facade = session(doc)
    table, names = facade._regions, {}
    for region in list(table.regions.values()):
        faces = []
        for member in table.membership(region.sem_id, facade.head).members:
            obj = doc.getObject(member.object_name)
            shape = obj.getSubObject(member.subelement) if member.subelement else obj.Shape
            centre = shape.CenterOfGravity
            faces.append([str(member).split("#")[-1]] + [round(v, 4) for v in (*centre, shape.Area)])
        names[region.export_name] = [str(region.sem_id), region.role.value, sorted(faces)]
    folder = tempfile.mkdtemp()
    result = do("PUB.FOAMMESH_SECTION", output_dir=folder)
    found = next((a for a in result.artifacts if a.kind == "foammesh_section"), None)
    if found is None:  # refused (faces without a name): what it says without files
        found = next((a for a in do("PUB.FOAMMESH_SECTION").artifacts if a.kind == "foammesh_section"), None)
    if found is None:
        return {"names": names, "package": "%s: %s" % (result.status, result.message)}
    section = found.payload["handoff"]
    return {"names": names, "package": {
        "surfaces": sorted([s["name"], s.get("surfaceRole"), s.get("faceCount"), round(s.get("area") or 0, 6)]
                           for s in section["surfaces"]),
        "bodies": sorted([b["name"], b.get("type") or b.get("regionType")] for b in section["bodies"]),
        "pairs": sorted(str(p.get("name")) for p in section["pairs"]),
        "findings": sorted(f["code"] for f in section["validation"]["findings"]
                           if f["code"] != "BODIES_LEFT_OUT"),  # said since the truth file was written
        "files": sorted(p.relative_to(folder).as_posix() for p in Path(folder).rglob("*") if p.is_file())}}


def recovery_copy(doc):
    """The file one turn of the autosave writes."""
    root = Path(App.getUserAppDataDir()) / "Recovery"
    old = set(root.rglob("*.foamcad")) if root.is_dir() else set()
    App.setActiveDocument(doc.Name)
    autosave._LAST.clear()
    autosave.checkpoint_modified_documents()
    end = time.time() + 25
    new = set()
    while time.time() < end and not new:
        settle(0.5)
        new = (set(root.rglob("*.foamcad")) if root.is_dir() else set()) - old
    settle(1)
    return sorted(new)[-1] if new else None
FILES = Path(__file__).resolve().parent / "fixtures" / "p38_names_116"
failed = 0


def check(label, ok, detail=""):
    global failed
    failed += not ok
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)


def end_itself():
    time.sleep(800)
    print("[FAIL] ended by its own watchdog", flush=True)
    os._exit(1)


def names_in(path):
    """The names in a file, read from a copy of it."""
    copy = os.path.join(tempfile.mkdtemp(), "copy.foamcad")
    shutil.copyfile(path, copy)
    doc = App.openDocument(copy)
    settle(1)
    try:
        found = state(doc)["names"]
    except Exception as exc:  # noqa: BLE001 - what the user meets
        found = "%s: %s" % (type(exc).__name__, str(exc)[:160])
    App.closeDocument(doc.Name)
    settle(0.3)
    return found


def listed():
    """The names the Regions panel shows."""
    panel.show_named_regions_panel()
    settle(1)
    dock = next(d for d in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget) if d.objectName() == "FoamCADNamedRegions")
    panel._refresh(dock)
    settle()
    return {table.item(r, c).text() for table in dock._foamcad_tables.values() for r in range(table.rowCount())
            for c in range(table.columnCount()) if table.item(r, c)}


def one(name, truth):
    case = name.split("_")[0]
    before, after = truth["before " + case], truth["after " + case]
    path = os.path.join(tempfile.mkdtemp(), name + ".foamcad")
    shutil.copyfile(FILES / (name + ".foamcad"), path)
    doc = App.openDocument(path)
    settle(1.5)
    try:
        now = state(doc)
    except Exception as exc:  # noqa: BLE001
        now = {"names": "%s: %s" % (type(exc).__name__, str(exc)[:160]), "package": None}
    check("F-11-22 %s: names, ids, roles and faces are those before saving" % name, now["names"] == after["names"], now["names"])
    kept = {k: v for k, v in before["names"].items() if k in after["names"]}
    check("F-11-22 %s: they are those before the delete" % name, now["names"] == kept, now["names"])
    shown = listed()
    check("F-11-22 %s: the panel lists them" % name, set(after["names"]) <= shown, shown)
    check("F-11-22 %s: the FoamMesh package is that before saving" % name, now["package"] == after["package"], now["package"])
    if case == "region":  # the face of the deleted region gets its name again: all of the package can be compared
        do("SEM.SURFACE.CREATE", name="spare", role="wall", members=[before["names"]["spare"][2][0][0]])
        package = state(doc)["package"]
        check("F-11-22 %s: named again, the package is that before the delete" % name, package == before["package"], package)
    doc.addObject("Part::Feature", "More").Shape = Part.makeBox(5, 5, 5, App.Vector(0, 500, 0))
    doc.recompute()
    settle(1)
    wanted = state(doc)["names"]
    copy = recovery_copy(doc)
    check("F-11-22 %s: the recovery file written now has the names" % name,
          copy and len(wanted) >= len(after["names"]) and names_in(copy) == wanted, copy and names_in(copy))
    App.setActiveDocument(doc.Name)
    doc.save()
    settle(1.5)
    App.closeDocument(doc.Name)
    settle(0.5)
    check("F-11-22 %s: saved and opened again, the names are there" % name, names_in(path) == wanted, names_in(path))


def run():
    truth = json.loads((FILES / "state.json").read_text(encoding="utf-8"))
    for name in ("region", "region_recovery", "region_again", "region_again_recovery", "body", "body_recovery"):
        one(name, truth)


threading.Thread(target=end_itself, daemon=True).start()
try:
    run()
except BaseException:
    failed += 1
    print("[FAIL] ran to its end: " + traceback.format_exc()[-900:], flush=True)
print("p38_names_lost_116_gui_check:", "FAIL" if failed else "PASS", failed, flush=True)
