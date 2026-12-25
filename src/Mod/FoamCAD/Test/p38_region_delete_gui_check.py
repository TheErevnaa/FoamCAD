# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regions deleted in the panel, by a command and by the assistant, and bodies with names that go away: the saved file,
a copy and the recovery file keep the other names (F-11-22). Names that cannot be read are never written over.

Run: Distribution/gui_evidence.py --script Test/p38_region_delete_gui_check.py
"""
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
from job_wait import resolve, wait_idle  # noqa: E402
from p38_l25_env import Server  # noqa: E402

from foamcad.revision.persistence import _encode_region  # noqa: E402
from Gui import autosave, history_observer, panel  # noqa: E402
from Gui.commands import invoke, session  # noqa: E402
import _qt_live  # noqa: E402

PID = os.getpid()


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)


def end_itself():
    time.sleep(400)
    print("[FAIL] ended by itself", flush=True)
    os._exit(9)


def settle(seconds=0.6):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    wait_idle()


def do(command, **params):
    result = resolve(invoke(command, **params))
    settle(0.3)
    if not result.succeeded:
        raise RuntimeError("%s: %s" % (command, result.message))
    return result


def names(doc):
    """The names with their number of faces or bodies; what went wrong when there are none."""
    try:
        facade = session(doc)
        table, head = facade._regions, facade.head
        return {r.export_name: len(table.membership(r.sem_id, head).members) for r in list(table.regions.values())}
    except Exception as exc:  # noqa: BLE001 - what the user meets
        return "%s: %s" % (type(exc).__name__, str(exc)[:160])


def in_panel(wanted):
    """Select the rows of `wanted` in the panel and press its Delete."""
    panel.show_named_regions_panel()
    settle(1)
    dock = next(d for d in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget) if d.objectName() == "FoamCADNamedRegions")
    panel._refresh(dock)
    settle()
    for table in dock._foamcad_tables.values():
        rows = [r for r in range(table.rowCount())
                if any(table.item(r, c) and table.item(r, c).text() in wanted for c in range(table.columnCount()))]
        if rows and table is not dock._foamcad_tables["Usage"]:
            dock.findChild(QtWidgets.QTabWidget).setCurrentWidget(table)
            table.clearSelection()
            for row in rows:
                table.selectionModel().select(_qt_live.view_model(table).index(row, 0), table.selectionModel().SelectionFlag.Select
                                              | table.selectionModel().SelectionFlag.Rows)
            panel._delete_regions(dock)
            settle(1.5)


def by_command(wanted):
    table = session(App.ActiveDocument)._regions
    do("SEM.REGION.DELETE", regions=[str(table.find_by_export_name(n).sem_id) for n in wanted])


def by_assistant(wanted):
    table = session(App.ActiveDocument)._regions
    ids = [str(table.find_by_export_name(n).sem_id) for n in wanted]
    server = Server("--metadata-only", pump=QtWidgets.QApplication.processEvents, FOAMCAD_MCP_BIND_PID=str(PID))
    try:
        rows = server.tool("session_list").get("sessions", [])
        row = next(r for r in rows if App.ActiveDocument.Name in str(r))
        server.tool("session_attach", session_id=row["session_id"], pid=PID)
        answer = server.tool("session_execute", operation_id="SEM.REGION.DELETE", params={"regions": ids},
                             expected_revision=server.tool("session_status").get("revision"))
        if "FAILED" in answer:
            check("control: the assistant's delete is accepted", False, answer)
        settle(2)
    finally:
        server.end()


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


def opened(path):
    """The names in a file, read from a copy of it."""
    copy = os.path.join(tempfile.mkdtemp(), "copy.foamcad")
    shutil.copyfile(path, copy)
    doc = App.openDocument(copy)
    settle(1)
    found = names(doc)
    App.closeDocument(doc.Name)
    settle(0.3)
    return found


def operation(command, **params):
    return lambda doc: resolve(invoke(command, **params))


def cut(doc):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "Block")
    settle(0.5)
    Gui.runCommand("FoamCAD_CutToClipboard", 0)
    end = time.time() + 20
    while time.time() < end and doc.getObject("Block") is not None:
        settle(0.3)


def merged(doc):
    ids = {r.export_name: str(r.sem_id) for r in session(doc)._regions.regions.values()}
    return resolve(invoke("SEM.SURFACE.MERGE", regions=[ids["s_block"]], into=ids["s_air"]))


def cut_and_pasted():
    """The names of a cut body come back with it, the first time it is pasted into its document."""
    doc = App.newDocument("Paste")
    for i, name in enumerate(("Air", "Block")):
        doc.addObject("Part::Feature", name).Shape = Part.makeBox(20, 20, 20 + 5 * i, App.Vector(30 * i, 0, 0))
    doc.recompute()
    do("SEM.VOLUME.CREATE", name="vBlock", role="solid_volume", members=["Block"])
    do("SEM.SURFACE.CREATE", name="top", role="outlet", members=["Block.Face6"])
    do("SEM.SURFACE.CREATE", name="both", role="wall", members=["Air.Face1", "Block.Face1"])
    do("SEM.SURFACE.CREATE", name="left", role="interface_side", members=["Air.Face5"])
    do("SEM.SURFACE.CREATE", name="right", role="interface_side", members=["Block.Face5"])
    do("SEM.SURFACE.CREATE", name="sAir", role="wall", remainder_of=["Air"])
    ids = {r.export_name: str(r.sem_id) for r in session(doc)._regions.regions.values()}
    do("SEM.INTERFACE.CREATE", name="pair", kind="interface", side_a=ids["left"], side_b=ids["right"])
    do("SEM.REGION.SET_COLOR", regions=[ids["top"]], color=[0.1, 0.9, 0.3])
    do("SEM.SURFACE.SET_PATCH_TYPE", region=ids["top"], patch_type="patch")
    volume = session(doc)._regions.find_by_export_name("v_block")
    volume.axis, volume.origin = (0.0, 0.0, 1.0), (40.0, 10.0, 12.5)
    do("SEM.REGION.SET_COLOR", regions=[ids["v_block"]], color=[0.2, 0.2, 0.8])

    def rows():
        return {r.export_name: {k: v for k, v in _encode_region(r).items() if k != "remainder_of"}
                for r in session(doc)._regions.regions.values()}

    whole = rows()
    before = names(doc)
    cut(doc)
    settle(1)
    check("control: cut: its names are gone", "top" not in names(doc) and "s_air" in names(doc), names(doc))
    for turn in ("pasted", "pasted a second time"):
        count, steps, gone = len(doc.Objects), doc.UndoCount, names(doc)
        Gui.runCommand("FoamCAD_Paste", 0)
        end = time.time() + 20
        while time.time() < end and len(doc.Objects) == count:
            settle(0.3)
        settle(2.5)
        check("F-11-22 cut and %s: the names are as before" % turn, names(doc) == before,
              "%s, not %s" % (names(doc), before))
        check("F-11-22 cut and %s: ID, colour, patch type, axis and pair are as before" % turn, rows() == whole,
              [(k, rows().get(k), v) for k, v in whole.items() if rows().get(k) != v])
        check("F-11-22 cut and %s: one undo step" % turn, doc.UndoCount == steps + 1,
              doc.UndoNames[:3])
        if turn == "pasted":
            Gui.runCommand("Std_Undo", 0)
            settle(1.5)
            check("F-11-22 the paste undone: body and names are gone", len(doc.Objects) == count and names(doc) == gone,
                  (len(doc.Objects), count, names(doc), gone))
            Gui.runCommand("Std_Redo", 0)
            settle(1.5)
            check("F-11-22 the paste done again: the names are as before", names(doc) == before and rows() == whole, names(doc))
    table = session(doc)._regions
    top = table.find_by_export_name("top")
    member = next(iter(table.membership(top.sem_id, session(doc).head).members)) if top else None
    face = doc.getObject(member.object_name).getSubObject(member.subelement) if member else None
    check("F-11-22 cut and pasted: role and face", face and top.role.value == "outlet"
          and abs(face.CenterOfMass.z - 25) < 1e-6, member)
    path = os.path.join(tempfile.mkdtemp(), "pasted.foamcad")
    doc.saveAs(path)
    settle(1)
    App.closeDocument(doc.Name)
    check("F-11-22 cut and pasted: the saved file has the names", opened(path) == before, opened(path))


def pasted_at_once():
    """Ctrl+X, Ctrl+V: the Paste waits for the Cut, and is one step then too."""
    doc = App.newDocument("Fast")
    doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(20, 20, 20)
    doc.recompute()
    do("SEM.SURFACE.CREATE", name="top", role="outlet", members=["Block.Face6"])
    ids = {r.export_name: str(r.sem_id) for r in session(doc)._regions.regions.values()}
    steps = doc.UndoCount
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.getObject("Block"))
    Gui.runCommand("FoamCAD_CutToClipboard", 0)
    Gui.runCommand("FoamCAD_Paste", 0)
    settle(4)
    now = {r.export_name: str(r.sem_id) for r in session(doc)._regions.regions.values()}
    check("F-11-22 cut and pasted at once: the name is on the pasted body", now == ids and names(doc) == {"top": 1}
          and [m.object_name for m in session(doc)._regions.membership(next(iter(session(doc)._regions.regions)), session(
              doc).head).members] == [o.Name for o in doc.Objects if o.isDerivedFrom("Part::Feature")],
          (now, ids, names(doc), [o.Name for o in doc.Objects]))
    check("F-11-22 cut and pasted at once: two undo steps", doc.UndoCount == steps + 2, doc.UndoNames[:4])
    App.closeDocument(doc.Name)


def whole_body(doc):
    return resolve(invoke("CAD.DELETE", objects=["Part"]))


def split(doc):
    doc.addObject("Part::Feature", "Knife").Shape = Part.Face(Part.makePolygon(
        [App.Vector(*p) for p in ((22, -50, -50), (22, 50, -50), (22, 50, 50), (22, -50, 50), (22, -50, -50))]))
    doc.recompute()
    return resolve(invoke("DIRECT.SPLIT.BODY", base="Block", tool="Knife"))


def assembly_part(doc):
    """A named part of an assembly, deleted as an occurrence and as a body."""
    asm = resolve(invoke("CAD.ASSEMBLY.CREATE", name="Assembly")).created[0].identifier
    one = resolve(invoke("CAD.ASSEMBLY.INSERT", assembly=asm, source="Block")).created[0].identifier
    settle(1)
    do("SEM.SURFACE.CREATE", name="onPart", role="wall", members=[one + ".Face1"])
    check("control: the assembly part has a name", "on_part" in names(doc), names(doc))
    result = resolve(invoke("CAD.DELETE", objects=[one]))
    settle(1)
    check("control: the part is gone", doc.getObject(one) is None, getattr(result, "message", ""))
    return result


def configuration(doc):
    """A region deleted while a configuration without one feature is current, then the full one and this one again."""
    for command, params in (("PARAM.CONFIG.ADD", {"name": "Full"}),
                            ("PARAM.CONFIG.ADD", {"name": "Less", "suppressed": ["Knob"]}),
                            ("PARAM.CONFIG.ACTIVATE", {"name": "Less"}), ("SEM.REGION.DELETE", {"regions": [
                                str(session(doc)._regions.find_by_export_name("s_air").sem_id)]}),
                            ("PARAM.CONFIG.ACTIVATE", {"name": "Full"}), ("PARAM.CONFIG.ACTIVATE", {"name": "Less"})):
        result = resolve(invoke(command, **params))
        settle(0.5)
        check("control: %s %s" % (command, params.get("name", "")),
              str(result.status).endswith(("COMMITTED", "REQUIRES_REVIEW")), result.message)


def bodies_gone(label, how, body=False):
    """Bodies with names, one of which `how` takes away or replaces."""
    doc = App.newDocument("Bodies")
    for i, name in enumerate(("Air", "Block", "Post")):
        doc.addObject("Part::Feature", name).Shape = Part.makeBox(20, 20, 20, App.Vector(15 * i, 0, 0))
    doc.recompute()
    settle(0.3)
    for name in ("Air", "Block", "Post"):
        do("SEM.VOLUME.CREATE", name="v" + name, role="solid_volume", members=[name])
        do("SEM.SURFACE.CREATE", name="s" + name, role="wall", remainder_of=[name])
    if body:
        part = doc.addObject("PartDesign::Body", "Part")
        block = part.newObject("PartDesign::AdditiveBox", "Base")
        block.Length = block.Width = block.Height = 8
        block.Placement.Base = App.Vector(0, 60, 0)
        knob = part.newObject("PartDesign::AdditiveBox", "Knob")
        knob.Length = knob.Width = knob.Height = 4
        knob.Placement.Base = App.Vector(2, 62, 6)
        doc.recompute()
        settle(0.5)
        do("SEM.VOLUME.CREATE", name="vPart", role="solid_volume", members=["Part"])
        do("SEM.SURFACE.CREATE", name="sPart", role="wall", remainder_of=["Part"])
    before = names(doc)
    result = how(doc)
    settle(1)
    now = names(doc)
    check("control: %s: it ran, other names are there" % label,
          (now != before or how is assembly_part) and now.get("s_post") == 6, "%s, before %s; %s" % (now, before, getattr(result, "message", "")))
    table = session(doc)._regions
    check("F-11-22 %s: no row without its region" % label, not [k for k in table.memberships if k[0] not in table.regions])
    copy = recovery_copy(doc)
    check("F-11-22 %s: the recovery file has the names" % label, copy and opened(copy) == now, copy and opened(copy))
    path = os.path.join(tempfile.mkdtemp(), "bodies.foamcad")
    doc.saveAs(path)
    settle(1)
    App.closeDocument(doc.Name)
    check("F-11-22 %s: the saved file has the names" % label, opened(path) == now, "%s, not %s" % (opened(path), now))


def unreadable():
    """A file whose names this build cannot read keeps them through every command, the autosave and a save."""
    doc = App.newDocument("Unread")
    doc.addObject("Part::Feature", "Air").Shape = Part.makeBox(20, 20, 20)
    doc.recompute()
    do("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Air"])
    do("SEM.SURFACE.CREATE", name="wall", role="wall", remainder_of=["Air"])
    path = os.path.join(tempfile.mkdtemp(), "unread.foamcad")
    doc.saveAs(path)
    settle(1)
    bad = doc.FoamCADMetadata.replace('"profile_name": "openfoam"', '"profile_name": "from_elsewhere"', 1)
    doc.FoamCADMetadata = bad
    observer, persist = history_observer._INSTANCE, history_observer._INSTANCE.persist
    observer.persist = None  # so that this save writes the text as it is
    try:
        doc.save()
    finally:
        observer.persist = persist
    settle(1)
    App.closeDocument(doc.Name)
    settle(0.5)
    doc = App.openDocument(path)
    settle(1)
    check("control: its names cannot be read", "unknown exporter profile" in str(names(doc)), names(doc))
    for command, params in (("SEM.SURFACE.CREATE", {"name": "new", "role": "wall", "members": ["Air.Face1"]}),
                            ("PUB.FOAMMESH_SECTION", {"output_dir": tempfile.mkdtemp()}),
                            ("CFD.CREATE_DOMAIN", {}), ("PARAM.CONFIG.ADD", {"name": "Big"}),
                            ("CAD.PRIMITIVE.CREATE", {"kind": "box", "name": "More"})):
        try:
            resolve(invoke(command, **params))
        except Exception:  # noqa: BLE001 - refused one way or another; only what is stored counts here
            pass
        settle(0.3)
        check("F-11-22 %s leaves the unread names" % command, doc.FoamCADMetadata == bad, doc.FoamCADMetadata[:90])
    doc.addObject("Part::Feature", "More").Shape = Part.makeBox(5, 5, 5)
    doc.recompute()
    settle(0.5)
    copy = recovery_copy(doc)
    check("F-11-22 the autosave leaves them", doc.FoamCADMetadata == bad and (copy is None or stored(copy) == bad), copy)
    doc.save()
    settle(1)
    App.closeDocument(doc.Name)
    settle(0.3)
    check("F-11-22 a save keeps them in the file", stored(path) == bad, stored(path)[:90])


def stored(path):
    copy = os.path.join(tempfile.mkdtemp(), "copy.foamcad")
    shutil.copyfile(path, copy)
    doc = App.openDocument(copy)
    text = doc.FoamCADMetadata
    settle(0.3)
    App.closeDocument(doc.Name)
    return text


def one(label, gone, how, *after):
    doc = App.newDocument("Del")
    doc.addObject("Part::Feature", "Air").Shape = Part.makeBox(200, 100, 100)
    doc.recompute()
    settle(0.3)
    do("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Air"])
    do("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=["Air.Face1"])
    do("SEM.SURFACE.CREATE", name="wall", role="wall", remainder_of=["Air"])
    do("SEM.CELL_ZONE_INTENT.CREATE", name="zone_a", members=["Air"])
    before = names(doc)
    how(gone)
    wanted = {k: v for k, v in before.items() if k not in gone}
    check("control: %s: only %s went" % (label, ", ".join(gone)), names(doc) == wanted, names(doc))
    for step in after:
        getattr(doc, step)()
        settle(1)
        wanted = before if step == "undo" else {k: v for k, v in before.items() if k not in gone}
        check("control: %s: %s" % (label, step), names(doc) == wanted, names(doc))
    if gone and not after:
        copy = recovery_copy(doc)
        check("F-11-22 %s: the recovery file has the names" % label, copy and opened(copy) == wanted, copy and opened(copy))
        App.setActiveDocument(doc.Name)
    path = os.path.join(tempfile.mkdtemp(), "names.foamcad")
    doc.saveAs(path)
    settle(1)
    App.closeDocument(doc.Name)
    settle(0.5)
    doc = App.openDocument(path)
    settle(1)
    check("F-11-22 %s: the reopened file has the names" % label, names(doc) == wanted, "%s, not %s" % (names(doc), wanted))
    App.closeDocument(doc.Name)
    settle(0.3)


def nothing(_gone):
    """No delete: the control run."""


def run():
    one("no delete", [], nothing)
    one("surface in the panel", ["wall"], in_panel)
    one("volume in the panel", ["air"], in_panel)
    one("cell zone in the panel", ["zone_a"], in_panel)
    one("two in the panel", ["wall", "inlet"], in_panel)
    one("four by a command", ["wall", "inlet", "air", "zone_a"], by_command)
    one("by the assistant", ["wall"], by_assistant)
    one("deleted and undone", ["wall"], in_panel, "undo")
    one("deleted, undone, redone", ["wall"], in_panel, "undo", "redo")
    bodies_gone("a body deleted", operation("CAD.DELETE", objects=["Block"]))
    bodies_gone("a whole Body deleted", whole_body, body=True)
    bodies_gone("a body cut to the clipboard", cut)
    cut_and_pasted()
    pasted_at_once()
    bodies_gone("a body split", split)
    bodies_gone("a part of an assembly deleted", assembly_part)
    bodies_gone("another configuration", configuration, body=True)
    bodies_gone("two surfaces merged", merged)
    bodies_gone("two bodies combined (was right before)", operation("CAD.BOOLEAN.FUSE", base="Air", tool="Block"))
    bodies_gone("a body cut out (was right before)", operation("CAD.BOOLEAN.CUT", base="Air", tool="Block"))
    unreadable()


threading.Thread(target=end_itself, daemon=True).start()
try:
    run()
except Exception:  # noqa: BLE001
    check("ran to its end", False, traceback.format_exc()[-900:])
for _name in list(App.listDocuments()):
    App.closeDocument(_name)
