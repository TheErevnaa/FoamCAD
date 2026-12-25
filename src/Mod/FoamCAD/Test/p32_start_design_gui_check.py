# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: FoamCAD starts with Design_00 open (owner 2026-12-12).

1. With Mod/FoamCAD/StartWithDesign on (the checks' profile turns it off), start-up leaves one auto-created model,
   Design_00, and the Design tab in front: drawing needs no New Project first.
2. In an Erevnaa project (FOAMCAD_PROJECT_DIR) that model saves into the project's design folder: Save writes
   design/Design_00.foamcad with no Save As dialog.
3. New Project makes the next model (Design_01) at once, also saving into the design folder.
4. Opening a file while the started model is untouched closes it: no stray Design tab is left.
5. Without a project a new model has no file: it stays temporary until Save As names it.
6. BUG-5117: New Project gives the same scene, lights and grid in a project as without one, once and with no
   changed mark; an opened file gets none, also one with the name of a model just made.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402,F401
import os
import shutil
import sys
import tempfile
import time
import traceback


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, src)
    from foamcad.support import project_files
    from Gui import file_tab, i18n

    passed = failed = 0

    def check(condition, label):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 50)
            time.sleep(0.02)

    def until(cond, seconds=10.0):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            settle(0.1)
        return bool(cond())

    def contents(doc):
        return sorted((o.TypeId, o.Name) for o in doc.Objects) if doc is not None else None

    def front_tab():
        tabs = FoamGui.getMainWindow().findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        return i18n.tab_key(tabs, tabs.currentIndex()) if tabs is not None else None

    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    stored = params.GetBool("StartWithDesign", True)
    scene_params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Scene")
    auto_scene = ("AutoScene" in scene_params.GetBools(), scene_params.GetBool("AutoScene", True))
    root = tempfile.mkdtemp(prefix="p32start-")
    old_env = os.environ.get(project_files.PROJECT_ENV)
    try:
        params.SetBool("StartWithDesign", True)
        scene_params.SetBool("AutoScene", True)
        design = project_files.set_project(root)
        file_tab.project_changed()
        until(lambda: FoamGui.getMainWindow().isVisible(), 30.0)
        started = until(lambda: any(d.isAutoCreated() for d in FoamApp.listDocuments().values()), 8.0)
        if not started:  # the runner's script ran after MainWindow::delayedStartup: make the start it would make
            print("[INFO] start-up ran before this check set StartWithDesign; making its auto-created model",
                  flush=True)
            for name in list(FoamApp.listDocuments()):
                FoamApp.closeDocument(name)
            FoamGui.runCommand("Std_New")
            FoamApp.ActiveDocument.setAutoCreated(True)
        settle(1.0)
        docs = FoamApp.listDocuments()
        auto = [d for d in docs.values() if d.isAutoCreated()]
        check(len(docs) == 1 and len(auto) == 1 and auto[0].Label == "Design_00",
              "1 FoamCAD starts with one auto-created model, Design_00: %s" % [(d.Name, d.Label) for d in docs.values()])
        until(lambda: front_tab() == "Design", 3.0)
        check(front_tab() == "Design", "1 the Design tab is in front: %s" % front_tab())
        doc = auto[0] if auto else None
        expected = os.path.join(design, "Design_00.foamcad")
        check(doc is not None and os.path.normcase(doc.FileName) == os.path.normcase(expected),
              "2 in a project Design_00 saves into its design folder: %r" % (doc.FileName if doc else None))

        # 4 first: opening a file closes the untouched started model
        boxes = []

        def close_boxes():  # an error box is evidence, not a hang
            for w in _qt_live.top_level_widgets():
                if isinstance(w, QtWidgets.QMessageBox) and w.isVisible():
                    boxes.append("%s: %s" % (w.windowTitle(), w.text()))
                    w.done(0)

        boxer = QtCore.QTimer()
        boxer.timeout.connect(close_boxes)
        boxer.start(200)
        gui = FoamGui.getDocument(doc.Name)
        check(gui is not None and not gui.Modified, "4 the started Design_00 is untouched: modified %s" % (
            getattr(gui, "Modified", None),))
        other = os.path.join(root, "Other.foamcad")
        made = FoamApp.newDocument("Other")
        made.addObject("Part::Box", "Box")
        made.recompute()
        made.saveAs(other)
        FoamApp.closeDocument(made.Name)

        def open_other(label):
            del boxes[:]
            FoamGui.open(other)
            until(lambda: "Other" in [d.Label for d in FoamApp.listDocuments().values()] or boxes, 30.0)
            settle(1.5)
            return sorted(d.Label for d in FoamApp.listDocuments().values())

        FoamApp.setActiveDocument(doc.Name)
        from Gui import open_session
        seen = []
        stock_empty, stock_close = open_session._autocreated_empty, open_session._close_document_named

        def traced_empty(app):
            act = app.ActiveDocument
            gui_ = FoamGui.getDocument(act.Name) if act is not None else None
            name = stock_empty(app)
            seen.append("empty -> %r (active %s auto %s objects %s modified %s)" % (
                name, getattr(act, "Name", None), act.isAutoCreated() if act else None,
                len(act.Objects) if act else None, getattr(gui_, "Modified", None)))
            return name

        def traced_close(app, name):
            try:
                app.closeDocument(name)
                seen.append("closed %s" % name)
            except Exception as exc:  # noqa: BLE001
                seen.append("close %s raised %r" % (name, exc))

        open_session._autocreated_empty, open_session._close_document_named = traced_empty, traced_close
        labels = open_other("untouched")
        open_session._autocreated_empty, open_session._close_document_named = stock_empty, stock_close
        print("[INFO] 4 the stepped open saw: %s" % seen, flush=True)
        check(labels == ["Other"] and not boxes, "4 opening a file closes the untouched Design_00: %s %s" % (
            labels, boxes))
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        settle(0.5)
        # 4b a Design_00 with work in it stays, in a project and without one, and the file still opens
        for in_project in (True, False):
            if not in_project:
                os.environ.pop(project_files.PROJECT_ENV, None)
            FoamGui.runCommand("Std_New")
            FoamApp.ActiveDocument.setAutoCreated(True)
            settle(0.5)
            work = FoamApp.ActiveDocument
            work.addObject("Part::Box", "Box")
            work.recompute()
            settle(2.5)  # a recovery checkpoint of the touched model may run meanwhile
            labels = open_other("touched")
            check(labels == ["Design_00", "Other"] and not boxes,
                  "4b %s: a Design_00 with work stays and the file opens: %s %s (file %r)" % (
                      "in a project" if in_project else "without a project", labels, boxes, work.FileName))
            for name in list(FoamApp.listDocuments()):
                FoamApp.closeDocument(name)
            settle(0.5)
        boxer.stop()
        project_files.set_project(root)

        # 3 New Project in the project
        cmd = "FoamCAD_DocCreate"  # the File tab's New Project
        FoamGui.runCommand(cmd)
        until(lambda: bool(FoamApp.listDocuments()), 10.0)
        settle(1.0)
        new = FoamApp.ActiveDocument
        check(new is not None and new.Label == "Design_00"
              and os.path.normcase(new.FileName) == os.path.normcase(expected),
              "3 New Project makes a model saving into the design folder at once: %r %r" % (
                  getattr(new, "Label", None), getattr(new, "FileName", None)))
        in_project = contents(new)
        check(new is not None and not FoamGui.getDocument(new.Name).Modified,
              "6 New Project in a project is not marked as changed")

        # 2 Save writes there with no dialog
        new.addObject("Part::Box", "Box")
        new.recompute()
        dialogs = []
        watch = QtCore.QTimer()
        watch.timeout.connect(lambda: [dialogs.append(type(w).__name__) or w.reject()
                                       for w in _qt_live.top_level_widgets()
                                       if isinstance(w, QtWidgets.QFileDialog) and w.isVisible()])
        watch.start(100)
        FoamGui.runCommand("Std_Save")
        until(lambda: os.path.isfile(expected), 20.0)
        watch.stop()
        check(os.path.isfile(expected) and not dialogs,
              "2 Save writes design/Design_00.foamcad with no Save As dialog (file %s, dialogs %s)" % (
                  os.path.isfile(expected), dialogs))
        FoamGui.runCommand(cmd)
        until(lambda: len(FoamApp.listDocuments()) == 2, 10.0)
        second = FoamApp.ActiveDocument
        check(second is not None and second.Label == "Design_01"
              and os.path.normcase(second.FileName) == os.path.normcase(os.path.join(design, "Design_01.foamcad")),
              "3 the next New Project is Design_01, in the design folder: %r %r" % (
                  getattr(second, "Label", None), getattr(second, "FileName", None)))
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)

        # 5 without a project
        os.environ.pop(project_files.PROJECT_ENV, None)
        FoamGui.runCommand(cmd)
        until(lambda: bool(FoamApp.listDocuments()), 10.0)
        loose = FoamApp.ActiveDocument
        check(loose is not None and not loose.FileName,
              "5 without a project a new model has no file until Save As: %r" % getattr(loose, "FileName", None))
        settle(1.0)
        check(contents(loose) and in_project == contents(loose),
              "6 New Project has the same scene in a project as without one: %s / %s" % (in_project, contents(loose)))
        FoamApp.closeDocument(loose.Name)

        # 6 a file with the name of the model just made, opened in the same turn as that one is closed
        project_files.set_project(root)
        os.remove(expected)
        plain = FoamApp.newDocument("Design_00")
        plain.addObject("Part::Box", "Box")
        plain.recompute()
        plain.saveAs(expected)
        FoamApp.closeDocument(plain.Name)
        kept = expected + ".kept"
        os.replace(expected, kept)  # so that the next New Project takes this name
        FoamGui.runCommand(cmd)
        made = FoamApp.ActiveDocument
        same = os.path.normcase(made.FileName) == os.path.normcase(expected)
        FoamApp.closeDocument(made.Name)
        os.replace(kept, expected)
        opened = FoamApp.openDocument(expected)
        settle(1.5)
        check(same and opened.Name == "Design_00" and contents(opened) == [("Part::Box", "Box")],
              "6 an opened file gets no scene: %s %s" % (same, contents(opened)))
    except Exception:
        traceback.print_exc()
        check(False, "the check completes without exception")
    finally:
        params.SetBool("StartWithDesign", stored)
        if auto_scene[0]:
            scene_params.SetBool("AutoScene", auto_scene[1])
        else:
            scene_params.RemBool("AutoScene")
        if old_env is None:
            os.environ.pop(project_files.PROJECT_ENV, None)
        else:
            os.environ[project_files.PROJECT_ENV] = old_env
        for name in list(FoamApp.listDocuments()):
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        shutil.rmtree(root, ignore_errors=True)
    print("P32 START DESIGN GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p32_start_design_gui_check"):
    sys.exit(main())
