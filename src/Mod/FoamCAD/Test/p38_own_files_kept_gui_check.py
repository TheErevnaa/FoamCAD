# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-26-1 / F-26-2 / F-1-5 in a window: a chosen folder keeps the user's files, and a package holds the open changes.

    python Distribution/gui_evidence.py --script Test/p38_own_files_kept_gui_check.py

1. An MCP client attached to this window runs PUB.FOAMMESH_SECTION with an output_dir that holds files of the user in
   ``surfaces`` and ``features``: they stay. (No button passes a folder: Publish to FoamMesh runs the check only.)
2. File > Pack and Go, "Replace files that already exist", one file of the earlier package in use: it fails, says so,
   and every file of the earlier package is as it was. Control: the same with nothing in use.
3. Pack and Go of an assembly whose linked part has unsaved changes: the dialog offers to save first, and the package
   holds the change. Control: the part saved before.

Everything lies in a temporary folder.
"""
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import FoamApp as App  # noqa: E402
import FoamGui as Gui  # noqa: E402

NAME = "p38_own_files_kept"
TIMEOUT_S = 900


def tree(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in Path(folder).rglob("*") if p.is_file()}


def section(live, lane, root):
    def run(operation, **params):
        revision = live.c.tool("session_status")[0].get("revision", "")
        reply, _err = live.c.tool("session_execute", operation_id=operation, expected_revision=revision,
                                  params=live._encode(params))
        return str(reply.get("status")).upper() == "COMMITTED", str(reply.get("message", reply))[:200]

    ok, said = run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length="10 mm", width="10 mm", height="10 mm")
    lane.check(ok, "fixture: a box", said)
    box = L.on_gui(lambda: next(o.Name for o in App.ActiveDocument.Objects if o.isDerivedFrom("Part::Feature")))
    ok, said = run("SEM.SURFACE.CREATE", name="walls", role="wall", members=["%s.Face%d" % (box, i) for i in range(1, 7)])
    lane.check(ok, "fixture: its faces are named", said)
    out, own = root / "chosen", {}
    for name in ("surfaces/my_scan.stl", "features/notes.txt", "readme.txt"):
        own[name] = ("the user's own " + name).encode()
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(own[name])
    ok, said = run("PUB.FOAMMESH_SECTION", output_dir=str(out))
    now = tree(out)
    lane.check(ok and "surfaces/walls.stl" in now, "control: the section is written", said)
    left = sorted(name for name in own if now.get(name) == own[name])
    lane.check(left == sorted(own), "section: the user's own files stay", "left: %s" % left)


def assembly(root):
    """(folder, part, top): Asm.foamcad links the box of Part.foamcad; both open and saved."""
    folder = Path(tempfile.mkdtemp(dir=root))
    part = App.newDocument("Part")
    part.addObject("Part::Box", "Box").Length = 7
    part.recompute()
    part.saveAs(str(folder / "Part.foamcad"))
    top = App.newDocument("Asm")
    top.saveAs(str(folder / "Asm.foamcad"))
    top.addObject("App::Link", "L").LinkedObject = part.Box
    top.recompute()
    top.save()
    return folder, part, top


def settle(until, seconds):
    from Gui.input_tools import pump

    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        pump(50)
    return until()


def pack(top, target, overwrite=False):
    """Run the dialog for *top*: (its summary, its offer to save first or "")."""
    from PySide6 import QtWidgets

    App.setActiveDocument(top.Name)
    settle(lambda: False, 1)

    def dialogs():
        return [w for w in Gui.getMainWindow().findChildren(QtWidgets.QDialog, "FoamCADPackAndGoDialog")
                if w.isVisible()]
    for old in dialogs():
        old.close()
        old.deleteLater()
    Gui.runCommand("FoamCAD_PackAndGo")
    settle(dialogs, 10)
    dialog = dialogs()[-1]
    dialog.findChild(QtWidgets.QLineEdit, "FoamCADPackTarget").setText(str(target))
    dialog.findChild(QtWidgets.QCheckBox, "FoamCADPackOverwrite").setChecked(overwrite)
    tick = dialog.findChild(QtWidgets.QCheckBox, "FoamCADPackSaveFirst")
    offered = tick.text() if tick.isVisible() else ""
    summary = dialog.findChild(QtWidgets.QLabel, "FoamCADPackSummary")
    before = summary.text()
    dialog.findChild(QtWidgets.QPushButton, "FoamCADPackGo").click()
    settle(lambda: summary.text() != before, 60)
    settle(lambda: False, 0.5)
    text = summary.text()
    dialog.close()
    dialog.deleteLater()
    return text, offered


def packed_length(target):
    doc = App.openDocument(str(next(Path(target).rglob("Part.foamcad"))), True)
    try:
        return doc.Box.Length.Value
    finally:
        App.closeDocument(doc.Name)


def close(*docs):
    for doc in docs:
        App.closeDocument(doc.Name)


def over_an_earlier_package(lane, root):
    folder, part, top = assembly(root)
    out = folder / "packed"
    said, _offered = pack(top, out)
    lane.check({"Asm.foamcad", "Part.foamcad"} <= {Path(n).name for n in tree(out)}, "fixture: the first package",
               said.replace(str(root), ""))
    before = tree(out)
    part.Box.Length = 8
    part.recompute()
    part.save()
    with open(next(out.rglob("Part.foamcad")), "rb"):
        said, _offered = pack(top, out, overwrite=True)
        after = tree(out)
    lane.check("Packed" not in said, "control: a file in use, the dialog says that it failed", said.replace(str(root), ""))
    lane.check(after == before, "every file of the earlier package is as it was",
               "gone: %s" % sorted(set(before) - set(after)))
    pack(top, out, overwrite=True)
    lane.check(packed_length(out) == 8, "control: nothing in use, the package is replaced")
    close(top, part)


def unsaved_part(lane, root):
    for saved in (True, False):
        folder, part, top = assembly(root)
        part.Box.Length = 99
        part.recompute()
        if saved:
            part.save()
        settle(lambda: False, 1)
        said, offered = pack(top, folder / "packed")
        length = packed_length(folder / "packed")
        if saved:
            lane.check(length == 99, "control: the part saved before, the package holds the change", length)
        else:
            lane.check("Part" in offered, "a linked part with unsaved changes: the dialog offers to save it, by name",
                       offered)
            lane.check(length == 99, "and the package holds the change", "%s; %s" % (length, said.replace(str(root), "")))
        close(top, part)


def pack_over_mcp(live, lane, root):
    """What a client gets for a linked part with unsaved changes (reported, not judged)."""
    folder, part, top = L.on_gui(lambda: assembly(root))
    L.on_gui(lambda: close(top, part))
    for name in ("Part", "Asm"):
        made, err = live.c.tool("document_open", path=str(folder / (name + ".foamcad")), pid=os.getpid())
        if err:
            lane.note("DOC.PACK_AND_GO over MCP not run: %s" % made)
            return

    def edit():
        part = next(d for d in App.listDocuments().values() if d.FileName.endswith("Part.foamcad"))
        part.Box.Length = 99
        part.recompute()
    L.on_gui(edit)
    live.c.tool("session_attach", session_id=made["session_id"])
    revision = live.c.tool("session_status")[0].get("revision", "")
    reply, _err = live.c.tool("session_execute", operation_id="DOC.PACK_AND_GO", expected_revision=revision,
                              params=live._encode({"target": str(folder / "packed")}))
    text = str(reply)
    lane.note("DOC.PACK_AND_GO over MCP: %s, packed length %s, the word unsaved in the reply: %s" % (
        reply.get("status"), L.on_gui(lambda: packed_length(folder / "packed")), "unsaved" in text.lower()))
    L.on_gui(lambda: close(*App.listDocuments().values()))


def scenario(live, lane):
    watchdog = threading.Timer(500, lambda: (print("[FAIL] WATCHDOG", flush=True), os._exit(9)))
    watchdog.daemon = True
    watchdog.start()
    root = Path(tempfile.mkdtemp(prefix="own files "))
    try:
        section(live, lane, root)
        L.on_gui(lambda: over_an_earlier_package(lane, root), 300)
        L.on_gui(lambda: unsaved_part(lane, root), 300)
        pack_over_mcp(live, lane, root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        watchdog.cancel()


L.run(scenario, NAME)
