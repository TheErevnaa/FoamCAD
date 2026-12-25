# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q15 live GUI half (IO-5): the Pack and Go dialog and the Missing References panel.

Run with ``Distribution/gui_evidence.py --script Test/q15_pack_and_go_gui_check.py``.

1. File > Project has Pack and Go (with Missing References... in its menu); both commands are registered.
2. The dialog opens on the saved document and lists what will be copied before anything is written; flatten
   and a prefix change the list live; a target that would overwrite a source is refused in the panel with
   Pack disabled; Esc closes it and writes nothing.
3. Pack writes the folder and the manifest in one facade call. With an unsaved occurrence rename pending, the
   dialog offers "Save this document first", ticked (BUG-4606): cleared, the originals stay byte-identical and
   neither copy has the rename; left ticked, the top document is saved first and both it and its copy have it.
4. Missing References lists the unresolved links of a copy whose part file was lost (object, last-known name,
   expected path); Locate... re-points the selected link to a chosen file in ONE undo step, Locate Folder...
   finds the other by name; the panel then says everything resolves; Esc closes it.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended

import hashlib
import shutil
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide import QtCore, QtGui, QtWidgets
    from PySide6 import QtTest
    from Gui import pack_and_go_dialog as dialogs
    from Gui.commands import invoke

    passed = failed = 0

    def check(good, label, detail=""):
        nonlocal passed, failed
        passed += bool(good)
        failed += not bool(good)
        print("[%s] %s%s" % ("PASS" if good else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)

    def settle(seconds=0.4):
        import time
        end = time.time() + seconds
        app = QtWidgets.QApplication.instance()
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    window = FoamGui.getMainWindow()

    scope = {"w": window}

    def child(cls, name):
        return scope["w"].findChild(cls, name)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, getattr(result, "message", "no result")))
        return result

    def sha(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def holds(path, text):
        with zipfile.ZipFile(str(path)) as archive:
            return text in archive.read("Document.xml").decode("utf-8", "replace")

    root = Path(tempfile.mkdtemp(prefix="foamcad_q15_gui_"))
    (root / "src" / "parts").mkdir(parents=True)
    for label, obj, dims in (("PartA", "BoxA", (10, 10, 10)), ("PartB", "BoxB", (4, 4, 40))):
        part = FoamApp.newDocument(label)
        box = part.addObject("Part::Box", obj)
        box.Length, box.Width, box.Height = dims
        part.recompute()
        part.saveAs(str(root / "src" / "parts" / (label + ".FCStd")))
    top = FoamApp.newDocument("GuiTop")
    top.saveAs(str(root / "src" / "GuiTop.FCStd"))
    FoamApp.setActiveDocument(top.Name)
    asm = run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    occurrences = {}
    for name, source, document in (("A_1", "BoxA", "PartA"), ("A_2", "BoxA", "PartA"),
                                   ("B_1", "BoxB", "PartB"), ("B_2", "BoxB", "PartB")):
        occurrences[name] = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=source, source_document=document,
                                name=name).created[0].identifier
    top.save()
    for name in ("PartA", "PartB"):
        FoamApp.closeDocument(name)
    shutil.copytree(root / "src", root / "src_lost")
    before = {str(p): sha(p) for p in (root / "src").rglob("*.FCStd")}

    # 1. ribbon entries
    actions = [b for b in window.findChildren(QtWidgets.QToolButton) if b.objectName() == "FoamCADRibbon_FoamCAD_PackAndGo"]
    missing_actions = [a for a in window.findChildren(QtGui.QAction)
                       if a.objectName().endswith("FoamCAD_MissingReferences")]
    check(len(actions) >= 1, "Pack and Go is in the File ribbon (%d entries)" % len(actions))
    check(len(missing_actions) >= 1, "Missing References... is in its menu (%d entries)" % len(missing_actions))
    commands = FoamGui.listCommands()
    check("FoamCAD_PackAndGo" in commands and "FoamCAD_MissingReferences" in commands, "both commands are registered")

    # 2. dialog and live list
    target = root / "packed"
    dialog = dialogs.open_pack_dialog(str(target))
    scope["w"] = dialog
    settle()
    files = child(QtWidgets.QTreeWidget, "FoamCADPackFiles")
    summary = child(QtWidgets.QLabel, "FoamCADPackSummary")
    check(dialog is not None and files is not None and files.topLevelItemCount() == 3,
          "the dialog lists the 3 documents before anything is written (%s)"
          % (files.topLevelItemCount() if files else None))
    check(summary is not None and "Will copy 3 files" in summary.text(), "summary: %r" % (summary.text() if summary else None))
    check(not target.exists(), "opening the dialog writes nothing")
    rows = [[files.topLevelItem(i).text(c) for c in range(4)] for i in range(files.topLevelItemCount())]
    check(rows[0][1] == "Top document" and rows[0][3] == "GuiTop.FCStd", "the top document is first (%s)" % rows[0])
    check(any(r[3].replace("\\", "/") == "parts/PartA.FCStd" for r in rows), "the folder structure is kept by default")
    child(QtWidgets.QCheckBox, "FoamCADPackFlatten").setChecked(True)
    child(QtWidgets.QLineEdit, "FoamCADPackPrefix").setText("job_")
    settle()
    rows = [[files.topLevelItem(i).text(c) for c in range(4)] for i in range(files.topLevelItemCount())]
    check(sorted(r[3] for r in rows) == ["job_GuiTop.FCStd", "job_PartA.FCStd", "job_PartB.FCStd"],
          "flatten + prefix update the list live (%s)" % [r[3] for r in rows])
    check(all("renamed" in r[2] for r in rows), "renamed files are marked")
    child(QtWidgets.QCheckBox, "FoamCADPackFlatten").setChecked(False)
    child(QtWidgets.QLineEdit, "FoamCADPackPrefix").setText("")
    child(QtWidgets.QLineEdit, "FoamCADPackTarget").setText(str(root / "src"))
    child(QtWidgets.QCheckBox, "FoamCADPackOverwrite").setChecked(True)
    settle()
    go = child(QtWidgets.QPushButton, "FoamCADPackGo")
    check(not go.isEnabled() and "overwrite" in summary.text() and "source" in summary.text(),
          "a target that would overwrite a source is refused in the panel (%r)" % summary.text()[:120])
    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
    settle()
    check(not dialog.isVisible() and not target.exists() and
          {str(p): sha(p) for p in (root / "src").rglob("*.FCStd")} == before, "Esc closes the dialog and writes nothing")

    # 3. pack. BUG-4606: an unsaved occurrence rename makes the dialog offer "Save this document first", ticked;
    # the fixture chooses each option explicitly and checks what each one does.
    pending = "A_1_pending"
    run("CAD.ASSEMBLY.RENAME", assembly=asm, target=occurrences["A_1"], label=pending)
    undo_before = top.UndoCount
    dialog = dialogs.open_pack_dialog(str(target))
    scope["w"] = dialog
    settle()
    save_first = child(QtWidgets.QCheckBox, "FoamCADPackSaveFirst")
    check(save_first is not None and not save_first.isHidden() and save_first.isChecked(),
          "an unsaved edit offers 'Save this document first', ticked (%s)"
          % (((not save_first.isHidden(), save_first.isChecked()) if save_first else None),))
    save_first.setChecked(False)
    settle()
    child(QtWidgets.QPushButton, "FoamCADPackGo").click()
    _idle()
    settle()
    check((target / "GuiTop.FCStd").exists() and (target / "parts" / "PartA.FCStd").exists()
          and (target / "parts" / "PartB.FCStd").exists() and (target / "pack_and_go_manifest.json").exists(),
          "Pack writes the 3 documents and the manifest")
    check("Packed 3 files" in child(QtWidgets.QLabel, "FoamCADPackSummary").text(),
          "the dialog reports the result (%r)" % child(QtWidgets.QLabel, "FoamCADPackSummary").text()[:100])
    check({str(p): sha(p) for p in (root / "src").rglob("*.FCStd")} == before,
          "save first cleared: the originals are byte-identical")
    check(not holds(root / "src" / "GuiTop.FCStd", pending) and not holds(target / "GuiTop.FCStd", pending),
          "save first cleared: neither the original nor the copy has the unsaved rename")
    dialog.close()

    saved_target = root / "packed_saved"
    dialog = dialogs.open_pack_dialog(str(saved_target))
    scope["w"] = dialog
    settle()
    save_first = child(QtWidgets.QCheckBox, "FoamCADPackSaveFirst")
    check(save_first is not None and not save_first.isHidden() and save_first.isChecked(),
          "the rename is still unsaved: 'Save this document first' is offered, ticked")
    child(QtWidgets.QPushButton, "FoamCADPackGo").click()
    _idle()
    settle()
    top_source = str(root / "src" / "GuiTop.FCStd")
    after = {str(p): sha(p) for p in (root / "src").rglob("*.FCStd")}
    check((saved_target / "GuiTop.FCStd").exists() and "Packed 3 files" in child(QtWidgets.QLabel,
          "FoamCADPackSummary").text(), "save first ticked: Pack writes the 3 documents")
    check(after[top_source] != before[top_source] and all(after[k] == v for k, v in before.items() if k != top_source),
          "save first ticked: the top document is saved first; the part files are untouched")
    check(holds(top_source, pending) and holds(saved_target / "GuiTop.FCStd", pending),
          "save first ticked: both the original and the copy have the rename")
    dialog.close()

    # 4. missing references
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    (root / "src_lost" / "parts" / "PartB.FCStd").unlink()
    lost = FoamApp.openDocument(str(root / "src_lost" / "GuiTop.FCStd"))
    FoamApp.setActiveDocument(lost.Name)
    panel = dialogs.open_missing_dialog()
    _idle()
    scope["w"] = panel
    settle()
    table = child(QtWidgets.QTreeWidget, "FoamCADMissingRefsTable")
    check(table is not None and table.topLevelItemCount() == 2, "the panel lists the 2 unresolved links (%s)"
          % (table.topLevelItemCount() if table else None))
    cells = sorted([table.topLevelItem(i).text(c) for c in (0, 2)] for i in range(table.topLevelItemCount()))
    check(cells == [["B_1", "BoxB"], ["B_2", "BoxB"]], "object and last-known name are shown (%s)" % cells)
    check(all(table.topLevelItem(i).text(3).endswith("PartB.FCStd") and table.topLevelItem(i).text(4) == "File missing"
              for i in range(table.topLevelItemCount())), "the expected path and the problem are shown")
    locate = child(QtWidgets.QPushButton, "FoamCADMissingRefsLocate")
    check(not locate.isEnabled(), "Locate... needs a selected row")
    replacement = root / "found" / "deep"
    replacement.mkdir(parents=True)
    shutil.copy(root / "src" / "parts" / "PartB.FCStd", replacement / "PartB.FCStd")
    table.topLevelItem(0).setSelected(True)
    settle()
    check(locate.isEnabled(), "Locate... is enabled with a row selected")
    from Gui import options_host  # noqa: PLC0415

    real_open = QtWidgets.QFileDialog.getOpenFileName
    real_dir = QtWidgets.QFileDialog.getExistingDirectory
    real_qt_dialog = options_host._qt_file_dialog
    picks = {"open": str(replacement / "PartB.FCStd"), "folder": str(root / "found")}
    QtWidgets.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (picks["open"], ""))
    QtWidgets.QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: picks["folder"])
    # BUG-4606: with FOAMCAD_MCP_INPUT=1 (or Dialog/DontUseNativeDialog) options_host.file_dialog opens Qt's own
    # QFileDialog through _qt_file_dialog, not the static calls above; that dialog waited for a person
    options_host._qt_file_dialog = lambda _qt, mode, *_a, **_k: (picks[mode], "")
    try:
        undo_before = lost.UndoCount
        locate.click()
        _idle()
        settle()
        check(table.topLevelItemCount() == 1 and table.topLevelItem(0).text(0) == "B_2",
              "Locate... repairs the selected link (left: %s)"
              % [table.topLevelItem(i).text(0) for i in range(table.topLevelItemCount())])
        check(lost.UndoCount == undo_before + 1, "Locate is one undo step (%d -> %d)" % (undo_before, lost.UndoCount))
        child(QtWidgets.QPushButton, "FoamCADMissingRefsLocateFolder").click()
        _idle()
        settle()
    finally:
        QtWidgets.QFileDialog.getOpenFileName = real_open
        QtWidgets.QFileDialog.getExistingDirectory = real_dir
        options_host._qt_file_dialog = real_qt_dialog
    check(table.topLevelItemCount() == 0 and "resolve" in child(QtWidgets.QLabel, "FoamCADMissingRefsInfo").text(),
          "Locate Folder finds the other; the panel says everything resolves (%r)"
          % child(QtWidgets.QLabel, "FoamCADMissingRefsInfo").text())
    unresolved = [o.Name for o in lost.Objects if o.TypeId == "App::Link" and o.LinkedObject is None]
    check(not unresolved, "every occurrence is linked again (%s)" % unresolved)
    QtTest.QTest.keyClick(panel, QtCore.Qt.Key_Escape)
    settle()
    check(not panel.isVisible(), "Esc closes the panel")

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    shutil.rmtree(root, ignore_errors=True)
    print("Q15 GUI CHECK: %d passed, %d failed" % (passed, failed), flush=True)
    return failed


try:
    _failed = main()
except Exception:
    traceback.print_exc()
    _failed = 1
    print("[FAIL] check raised", flush=True)
if _failed:
    raise RuntimeError("q15 GUI check failed")
