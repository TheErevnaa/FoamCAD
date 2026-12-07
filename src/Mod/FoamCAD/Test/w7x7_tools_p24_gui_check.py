# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X7 live check: per-tool FAILs and invalid typed values, driven through the GUI.

- BUG-3363 Working Plane: with no selection the Working Plane Setup panel opens; with a planar face selected the
  plane aligns and the status line says so (normal 0, 0, 1); with a selection that defines no plane the status
  line says nothing changed;
- BUG-3317 Missing References: one Esc closes the dialog (it takes the keyboard focus from the ribbon);
- BUG-3333 Roll Back: rolled back to a feature a fillet is built from, Roll Forward is enabled and restores the
  fillet; rolled back to a feature nothing uses, the status line says Roll Forward has nothing to do;
- BUG-3318 File > Import > BREP of a text file: refused with a reason, nothing created (GUI and MCP);
- BUG-3319 Image Underlay of a text file named .png: refused before the panel, nothing created (GUI and MCP);
- BUG-3423 workflow_checkpoint with label "" is refused (MCP);
- BUG-3394 DRAWING.EXPORT.PDF to a drive that does not exist: INVALID_INPUT naming the folder (MCP).

Run: python Distribution/gui_slot.py <lane> --script Test/w7x7_tools_p24_gui_check.py --json <out>
"""

import json
import os
import string
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import FoamApp as App  # noqa: E402
import p24_live as L  # noqa: E402

FOLDER_KEYS = ("cad", "csv", "default", "document", "drawing", "dxf", "export", "ifc", "image", "macro", "pack",
               "publish", "study", "workflow")


def wait_for(cond, seconds=15.0, step=0.4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(step)
    return cond()


def dialogs(live):
    return live.ui().get("dialogs") or []


def file_dialog(live):
    return wait_for(lambda: next((d for d in dialogs(live) if d.get("class") in ("QFileDialog", "Gui::FileDialog")
                                  or "open" in str(d.get("title", "")).lower()), None))


def set_dialog_folder(folder):
    """Point every file dialog at *folder* before it opens (lane A's recipe: a typed full path is rewritten by the
    completer, and on_gui cannot run under a modal)."""
    App.ParamGet("User parameter:BaseApp/Preferences/Dialog").SetBool("DontUseNativeDialog", True)
    App.ParamGet("User parameter:BaseApp/Preferences/General").SetString("FileOpenSavePath",
                                                                          str(folder).replace("\\", "/"))
    group = App.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/DialogFolders")
    for key in FOLDER_KEYS:
        group.SetString(key, str(folder))


def fd_accept(live, path, button="Open", wait_ms=3000):
    live.keys("ctrl+a", wait_ms=300)
    live.typ(os.path.basename(str(path)), wait_ms=700)
    live.keys("Tab", wait_ms=500)
    live.ptr(action="click", item=button, wait_ms=wait_ms)
    for _ in range(2):
        if any(d.get("class") in ("QFileDialog", "Gui::FileDialog") for d in dialogs(live)):
            live.ptr(action="click", item=button, wait_ms=wait_ms)


def esc_dialogs(live, limit=4):
    for n in range(limit + 1):
        if not dialogs(live):
            return n
        if n < limit:
            live.keys("Escape", wait_ms=800)
    return None


def names(live):
    return live.gui(lambda d: sorted(o.Name for o in d.Objects))


def status(live):
    return json.dumps(live.ui().get("status_bar"), ensure_ascii=False)


def report(live, needle):
    """Whether *needle* is in the Report view's last lines (the status line shows only the newest notice)."""
    def read(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        main = FoamGui.getMainWindow()
        for w in main.findChildren(QtWidgets.QTextEdit) + main.findChildren(QtWidgets.QPlainTextEdit):
            if "report" in (w.objectName() or "").lower() or "Report" in type(w).__name__:
                if needle in w.toPlainText()[-6000:]:
                    return True
        return False
    return live.gui(read)


def seen(live, needle):
    return wait_for(lambda: needle in status(live) or report(live, needle), seconds=6)


def text(reply):
    return json.dumps(reply, ensure_ascii=False, default=str)


def working_plane(live, lane):
    def plane(_doc):
        import FoamGui
        import WorkingPlane
        wp = WorkingPlane.get_working_plane(update=False)
        return {"axis": [round(c, 4) for c in wp.axis], "position": [round(c, 3) for c in wp.position],
                "task": bool(FoamGui.Control.activeDialog()), "selection": len(FoamGui.Selection.getSelectionEx())}

    live.esc_to_idle()
    live.select()
    live.open_tool("Draft_SelectPlane", wait_ms=2000)
    state = wait_for(lambda: live.gui(plane)["task"] and live.gui(plane), seconds=6)
    lane.check(bool(state) and state["task"], "BUG-3363 Working Plane with no selection opens its setup panel",
               live.gui(plane))
    live.shot("wp_panel")
    live.esc_to_idle()
    ok, made = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="XWB", length=live.mm(10), width=live.mm(10),
                       height=live.mm(10))
    lane.check(ok, "Working Plane fixture box", text(made)[:200])
    live.select("XWB.Face6")
    live.open_tool("Draft_SelectPlane", wait_ms=2000)
    found = seen(live, "Working plane: aligned to the selection")
    state = live.gui(plane)
    lane.check(bool(found) and state["axis"] == [0.0, 0.0, 1.0] and not state["task"],
               "BUG-3363 Working Plane on a planar face aligns and says so", "%s %s" % (state, status(live)[:300]))
    live.shot("wp_aligned")
    live.select("XWB.Vertex1", "XWB.Vertex2")
    live.open_tool("Draft_SelectPlane", wait_ms=2000)
    found = seen(live, "cannot define a plane")
    state = live.gui(plane)
    lane.check(bool(found) and not state["task"],
               "BUG-3363 Working Plane on a selection that defines no plane says nothing changed",
               "%s %s" % (state, status(live)[:300]))
    live.select()
    live.esc_to_idle()


def focus_state(_doc):
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance()
    name = lambda w: None if w is None else "%s/%s" % (type(w).__name__, w.objectName())  # noqa: E731
    return {"active": name(app.activeWindow()), "focus": name(app.focusWidget()),
            "state": str(app.applicationState())}


def missing_references(live, lane):
    path = os.path.join(str(live.folder), "w7x7_saved.foamcad")
    if os.path.exists(path):
        os.remove(path)
    ok, saved = live.ex("DOC.SAVE_AS", path=path)
    lane.check(ok, "Missing References fixture: the document is saved", text(saved)[:200])
    live.esc_to_idle()
    live.open_tool("FoamCAD_MissingReferences", wait_ms=2000)
    opened = wait_for(lambda: any(d.get("objectName") == "FoamCADMissingRefsDialog" for d in dialogs(live)), 8)
    lane.check(bool(opened), "Missing References opens its dialog")
    live.shot("missing_refs")
    lane.note("before Esc: %s" % live.gui(focus_state))
    live.keys("Escape", wait_ms=900)
    gone = wait_for(lambda: not any(d.get("objectName") == "FoamCADMissingRefsDialog" for d in dialogs(live)), 4)
    lane.check(bool(gone), "BUG-3317 one Esc closes Missing References",
               str([d.get("objectName") for d in dialogs(live)]))
    if not gone:
        lane.note("after Esc: %s" % live.gui(focus_state))
        esc_dialogs(live)


def roll_back(live, lane):
    def forward_enabled(_doc):
        import FoamGui
        return bool(FoamGui.Command.get("FoamCAD_RollForward").isActive())

    live.esc_to_idle()
    ok1, _ = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="RBase", length=live.mm(40), width=live.mm(20),
                     height=live.mm(10))
    ok2, made = live.ex("CAD.FILLET", base="RBase", edges=[1, 3], radius=live.mm(2), name="RRound")
    ok3, _ = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="RLone", length=live.mm(5), width=live.mm(5),
                     height=live.mm(5))
    lane.check(ok1 and ok2 and ok3, "Roll Back fixture: a fillet on RBase and a lone box", text(made)[:200])
    live.select("RBase")
    live.open_tool("FoamCAD_RollbackTo", wait_ms=2000)
    enabled = wait_for(lambda: live.gui(forward_enabled), 8)
    lane.check(bool(enabled), "BUG-3333 rolled back to RBase (the fillet is built on it): Roll Forward is enabled",
               status(live)[:300])
    live.shot("rolled_back")
    live.select()
    live.open_tool("FoamCAD_RollForward", wait_ms=2000)
    restored = wait_for(lambda: not live.gui(forward_enabled), 8)
    valid = live.gui(lambda d: d.getObject("RRound").Shape.isValid() and d.getObject("RRound").Shape.Volume > 0)
    lane.check(bool(restored) and valid, "BUG-3333 Roll Forward restores the fillet and greys out again",
               status(live)[:300])
    live.select("RLone")
    live.open_tool("FoamCAD_RollbackTo", wait_ms=2000)
    found = seen(live, "Roll Forward has nothing to do")
    lane.check(bool(found) and "rolled back to RLone" not in status(live),
               "BUG-3333 rolled back to a feature nothing uses: the status line says so", status(live)[:300])
    live.shot("rolled_back_nothing")
    live.select()
    live.esc_to_idle()


def junk(live, name):
    path = os.path.join(str(live.folder), name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("this is not CAD data or a picture\n" * 20)
    return path


def import_brep(live, lane):
    bad = junk(live, "w7x7_bad.brep")
    live.esc_to_idle()
    before = names(live)
    set_dialog_folder(os.path.dirname(bad))
    live.open_tool("FoamCAD_ImportBrep", wait_ms=2500)
    lane.check(bool(file_dialog(live)), "Import BREP opens a file dialog")
    fd_accept(live, bad)
    time.sleep(1.5)
    if live.active().get("options_tool"):
        live.commit("Done", wait_ms=5000)
        time.sleep(2)
    found = seen(live, "holds no readable geometry")
    live.shot("import_brep_bad")
    lane.check(bool(found) and names(live) == before,
               "BUG-3318 Import BREP of a text file is refused with a reason, nothing created",
               "%s new=%s" % (status(live)[:300], sorted(set(names(live)) - set(before))))
    esc_dialogs(live)
    live.esc_to_idle()
    ok, reply = live.ex("DOC.IMPORT.BREP", path=bad)
    lane.check(not ok and "holds no readable geometry" in text(reply) and names(live) == before,
               "BUG-3318 MCP DOC.IMPORT.BREP of a text file is refused, nothing created", text(reply)[:300])


def underlay(live, lane):
    bad = junk(live, "w7x7_notes.png")
    live.esc_to_idle()
    before = names(live)
    set_dialog_folder(os.path.dirname(bad))
    live.open_tool("FoamCAD_ReferenceImage", wait_ms=2500)
    lane.check(bool(file_dialog(live)), "Image Underlay opens a file dialog")
    fd_accept(live, bad)
    time.sleep(1.5)
    found = seen(live, "is not a picture file")
    panel_open = bool(live.active().get("options_tool"))
    live.shot("underlay_bad")
    lane.check(bool(found) and not panel_open and names(live) == before,
               "BUG-3319 Image Underlay of a text .png is refused before the panel, nothing created",
               "%s panel=%s new=%s" % (status(live)[:300], panel_open, sorted(set(names(live)) - set(before))))
    esc_dialogs(live)
    live.esc_to_idle()
    ok, reply = live.ex("CAD.REFERENCE.IMAGE", file=bad)
    lane.check(not ok and "is not a picture file" in text(reply) and names(live) == before,
               "BUG-3319 MCP CAD.REFERENCE.IMAGE of a text .png is refused, nothing created", text(reply)[:300])


def checkpoint(live, lane):
    for label in ("", "   "):
        reply, err = live.c.tool("workflow_checkpoint", label=label)
        lane.check(bool(err) and "label must name the checkpoint" in text(reply),
                   "BUG-3423 workflow_checkpoint label=%r is refused" % label, text(reply)[:300])


def export_bad_drive(live, lane):
    free = next((c for c in reversed(string.ascii_uppercase) if not os.path.exists(c + ":\\")), None)
    if free is None:
        lane.note("BUG-3394 not run: every drive letter is in use")
        return
    ok, made = live.ex("DRAWING.NEW_SHEET", name="XSheet", template="A3_Landscape_titleblock")
    lane.check(ok, "export fixture: a drawing sheet", text(made)[:200])
    ok, reply = live.ex("DRAWING.EXPORT.PDF", sheet="XSheet", path=free + r":\nonexistent\x.pdf")
    body = text(reply)
    lane.check(not ok and "INVALID_INPUT" in body and "cannot be made" in body and "WinError" not in body,
               "BUG-3394 DRAWING.EXPORT.PDF to drive %s: is an INVALID_INPUT path refusal" % free, body[:300])


def scenario(live, lane):
    for step in (working_plane, missing_references, roll_back, import_brep, underlay, checkpoint, export_bad_drive):
        try:
            step(live, lane)
        except Exception as exc:  # noqa: BLE001 - a crash in one step is a failure, the others still run
            import traceback
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % step.__name__, "%s: %s" % (type(exc).__name__, exc))
            try:
                esc_dialogs(live)
                live.esc_to_idle()
            except Exception:  # noqa: BLE001
                pass
    retries = live.__dict__.get("retries") or []
    lane.note("input retries: %d" % len(retries))


L.run(scenario, "w7x7_tools", timeout=880)
