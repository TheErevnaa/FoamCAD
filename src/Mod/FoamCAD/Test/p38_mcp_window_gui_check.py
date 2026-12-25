# SPDX-License-Identifier: LGPL-2.1-or-later
"""The MCP server on a FoamCAD window (PLAN-038).

- F-15-2: document_save and DOC.SAVE_AS onto the file of another document of the window are refused; both keep their work.
- F-15-1: a path beyond ASCII sent as UTF-8.
- F-15-4: a point far outside the view is not reported as a pixel inside it.
- F-15-5: a picture into a folder that does not exist is refused as a wrong argument that names the folder.
Run: Distribution/gui_evidence.py --script Test/p38_mcp_window_gui_check.py
"""
import os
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from p38_l25_env import Server, check, holds  # noqa: E402

PID = os.getpid()


def end_itself():
    time.sleep(175)
    print("[FAIL] ended by itself", flush=True)
    os._exit(9)


def execute(server, operation, params):
    return server.tool("session_execute", operation_id=operation, params=params,
                       expected_revision=server.tool("session_status").get("revision"))


def new(server, name, body):
    row = server.tool("document_create", name=name, pid=PID)
    server.tool("session_attach", session_id=row["session_id"], pid=PID)
    size = {k: {"$type": "quantity", "value": 20, "unit": "mm"} for k in ("length", "width", "height")}
    execute(server, "CAD.PRIMITIVE.CREATE", {"$type": "mapping", "items": {"kind": "box", "name": body, **size}})
    return row["document"]


def saves(server, root):
    for way in ("document_save", "DOC.SAVE_AS"):
        path = root / (way[:4] + ".foamcad")
        a = new(server, "A", "BoxA")
        answer = server.tool("document_save", path=str(path), document=a)
        check("control: %s: A on a free name" % way, holds(path) == ["BoxA"], answer.get("FAILED"))
        b = new(server, "B", "BoxB")
        answer = (server.tool("document_save", path=str(path), document=b) if way == "document_save"
                  else execute(server, way, {"path": str(path), "overwrite": True}))
        check("F-15-2 %s of B over the file of A is refused, the file keeps A" % way,
              "FAILED" in answer and holds(path) == ["BoxA"], (answer.get("FAILED"), holds(path)))
        on_it = [d.Label for d in App.listDocuments().values() if d.FileName and Path(d.FileName) == path]
        check("F-15-2 %s: one document is open on the file" % way, len(on_it) == 1, on_it)
        server.tool("document_close", document=a, discard_unsaved=True)
        answer = server.tool("document_save", path=str(path), document=b)
        check("control: %s: after A is closed B may take the file" % way, holds(path) == ["BoxB"], answer.get("FAILED"))
        if way == "document_save":
            server.tool("document_save", path=str(root / "Gehäuse.foamcad"), document=b)
            check("F-15-1 a UTF-8 path in the window", (root / "Gehäuse.foamcad").is_file(), sorted(p.name for p in root.iterdir()))
        server.tool("document_close", document=b, discard_unsaved=True)


def pictures(server, root):
    new(server, "Pic", "Box")
    for folder in (root, root / "none"):
        for tool, args in (("ui_state", {"screenshot": str(folder / "a.png")}),
                           ("view_capture", {"path": str(folder / "b.png")}),
                           ("view_capture", {"path": str(folder / "c.png"), "target": "window"})):
            answer = server.tool(tool, **args)
            label = tool + (" of the window" if "target" in args else "")
            if folder == root:
                check("control: %s into a folder that is there" % label, Path(list(args.values())[0]).is_file(), answer.get("FAILED"))
            else:
                check("F-15-5 %s into a missing folder: a wrong argument that names the folder" % label,
                      answer.get("code") == "INVALID_INPUT" and str(folder) in str(answer.get("FAILED")).replace("\\\\", "\\"),
                      (answer.get("code"), str(answer.get("FAILED")).replace(str(root), "<folder>")))


def far_points():
    doc = App.newDocument("Far")
    doc.addObject("Part::Feature", "Box").Shape = Part.makeBox(10, 10, 10)
    doc.recompute()
    view = Gui.activeDocument().activeView()
    view.viewTop()
    view.setCameraType("Orthographic")
    view.fitAll()
    QtWidgets.QApplication.processEvents()
    width = view.getSize()[0]
    zero = view.getPointOnScreen(App.Vector(0, 0, 0))[0]
    one = (view.getPointOnScreen(App.Vector(10, 0, 0))[0] - zero) / 10
    check("control: a near point", abs(view.getPointOnScreen(App.Vector(5, 0, 0))[0] - zero - 5 * one) <= 1)
    wrong = []
    for pixels in (40000, 65536 + width / 2, 2 * 65536 + width / 2, -65536 + width / 2, 5e7):
        got = view.getPointOnScreen(App.Vector((pixels - zero) / one, 0, 0))[0]
        if 0 <= got < width or (got < 0) != (pixels < 0):
            wrong.append("%d reported as %d" % (pixels, got))
    check("F-15-4 a point far outside is on its own side of the view, not inside", not wrong, wrong)
    App.closeDocument(doc.Name)


def main():
    threading.Thread(target=end_itself, daemon=True).start()
    root = Path(tempfile.mkdtemp())
    far_points()
    server = Server("--metadata-only", pump=QtWidgets.QApplication.processEvents, FOAMCAD_MCP_BIND_PID=str(PID),
                    FOAMCAD_MCP_INPUT="1")
    try:
        for part in (saves, pictures):
            try:
                part(server, root)
            except Exception:  # noqa: BLE001
                check(part.__name__ + " ran to its end", False, traceback.format_exc()[-700:])
    finally:
        server.end()
        for name in list(App.listDocuments()):
            App.closeDocument(name)


main()
