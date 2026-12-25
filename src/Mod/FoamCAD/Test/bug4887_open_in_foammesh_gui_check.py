# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4887 (live): Publish to FoamMesh opens FoamMesh by itself, inside Erevnaa.AI and on its own.

Run with ``Distribution/gui_evidence.py --script Test/bug4887_open_in_foammesh_gui_check.py``.

Erevnaa.AI is a thread here that answers the request file (opens, refuses, says nothing). FoamMesh.exe is a copy of
Windows' whoami.exe in a temporary folder, and the Qt launcher is wrapped: it writes down its arguments and starts
nothing outside that folder, so an installed FoamMesh is never started. Every publish is a click on the ribbon button.
"""
import ctypes
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import foammesh_handover as gui, foammesh_model as model, ribbon_spec  # noqa: E402
from Gui.commands import invoke  # noqa: E402
from foamcad.publish import foammesh_handover as app  # noqa: E402

ENV = "EREVNAA_OPEN_REQUESTS"
ASK = getattr(gui, "ASK_NAME", "FoamCADFoamMeshAsk")
PICK = getattr(gui, "PICK_NAME", "FoamCADFoamMeshPick")
TMP = Path(tempfile.mkdtemp(prefix="bug4887 "))
SHOTS = Path(os.environ.get("P24_CHECK_EVIDENCE") or TMP) / "shots"
Box = QtWidgets.QMessageBox
failed, calls = [], []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(ms)


def wait(until, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if until():
            return True
        settle(50)
    return bool(until())


def shown(name, kind=QtWidgets.QDialog):
    return next((w for w in Gui.getMainWindow().findChildren(kind, name) if w.isVisible()), None)


def shot(widget, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    if widget is not None:
        settle(200)
        widget.grab().save(str(SHOTS / (name + ".png")))


class Host(threading.Thread):
    """The stand-in for Erevnaa.AI: takes every request in *folder* and answers with *answer* (None: silent)."""

    def __init__(self, folder):
        super().__init__(daemon=True)
        self.folder, self.answer, self.seen, self.stop = Path(folder), None, [], False

    def run(self):
        while not self.stop:
            for path in self.folder.glob("*.request.json"):
                if self.answer is None:
                    continue
                self.seen.append((path.name, json.loads(path.read_text(encoding="utf-8"))))
                time.sleep(0.5)
                path.unlink()
                name = path.name.replace(".request.", ".answer.")
                draft = self.folder / (path.name.split(".")[0] + ".tmp")
                draft.write_text(json.dumps(self.answer), encoding="utf-8")
                draft.replace(self.folder / name)
            time.sleep(0.05)


def button():
    label = next(tab.label for tab, _g, b in ribbon_spec.iter_buttons() if b.action == "FoamCAD_PublishToFoamMesh")
    tabs = Gui.getMainWindow().findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    tabs.setCurrentIndex([tabs.tabText(i) for i in range(tabs.count())].index(label))
    settle(300)
    return Gui.getMainWindow().findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PublishToFoamMesh")


def publish(doc):
    """Change the model, click the button, wait for an outcome (or the box that asks); (state, text)."""
    doc.Box.Length = doc.Box.Length.Value + 1
    doc.recompute()
    calls.clear()
    gui.LAST[0] = None
    QtTest.QTest.mouseClick(button(), QtCore.Qt.LeftButton)
    wait(lambda: gui.LAST[0] is not None, 90)
    settle(300)
    return gui.LAST[0] or ("", "")


def saved(doc):
    return not Gui.getDocument(doc.Name).Modified


def hosted(doc, folder, host):
    name = os.path.basename(doc.FileName)
    os.environ[ENV] = str(folder)
    host.answer = {"version": 1, "ok": True, "message": ""}
    state, text = publish(doc)
    check(state == "sent" and text == "Sent to FoamMesh: %s." % name, "hosted, taken: %s: %s" % (state, text))
    shot(shown(gui.OUTCOME_NAME), "1-hosted-sent")
    check(saved(doc), "hosted, taken: the document is saved")
    check(len(host.seen) == 1, "hosted: one request was written (%d)" % len(host.seen))
    if host.seen:
        file, body = host.seen[0]
        rid = file.split(".")[0]
        check(len(rid) == 32 and set(rid) <= set("0123456789abcdef"), "hosted: the id is 32 hex (%s)" % rid)
        check(body.get("version") == 1 and body.get("app") == "foammesh" and body.get("from") == "foamcad"
              and body.get("id") == rid and body.get("pid") == os.getpid() and os.path.samefile(body["file"], doc.FileName),
              "hosted: the request is right (%s)" % body)
    check(not list(folder.iterdir()), "hosted: the answer is read and removed")

    host.answer = {"version": 1, "ok": False, "code": "app_not_installed",
                   "message": "FoamMesh is not installed in Erevnaa.AI yet."}
    state, text = publish(doc)
    check(state == "saved" and text == host.answer["message"], "hosted, refused: %s: %s" % (state, text))
    box = shown(gui.OUTCOME_NAME)
    check(box is not None and box.text() == host.answer["message"] and not box.isModal(), "hosted, refused: its box")
    shot(box, "2-hosted-refused")

    host.answer = {"version": 1, "ok": False, "code": "failed"}
    state, text = publish(doc)
    check(state == "saved" and "failed" not in text and str(Path(doc.FileName)) in text,
          "hosted, refused with a code only: a sentence, not the code (%s)" % text)

    host.answer = None
    gaps, last = [0.0], [time.monotonic()]

    def tick():
        now = time.monotonic()
        gaps.append(now - last[0])
        last[0] = now

    timer = QtCore.QTimer()
    timer.timeout.connect(tick)
    seen = []

    def watch():  # from the moment the request is there
        if not seen and list(folder.glob("*.request.json")):
            seen.append(time.monotonic())
            last[0] = time.monotonic()
            timer.start(20)

    watcher = QtCore.QTimer()
    watcher.timeout.connect(watch)
    watcher.start(20)
    state, text = publish(doc)
    took = time.monotonic() - seen[0] if seen else 0
    timer.stop()
    watcher.stop()
    check(state == "saved" and "did not answer" in text and str(Path(doc.FileName)) in text,
          "hosted, silent: %s: %s" % (state, text))
    check(9 < took < 15, "hosted, silent: it waited about 10 s (%.1f s)" % took)
    check(bool(seen) and max(gaps) < 1.0, "hosted, silent: the window stayed free (longest gap %.2f s)" % max(gaps))
    check(bool(seen) and not list(folder.iterdir()), "hosted, silent: the request is removed")
    check(saved(doc), "hosted, silent: the document is saved")
    shot(shown(gui.OUTCOME_NAME), "3-hosted-silent")
    check(not calls and shown(ASK) is None, "hosted: no FoamMesh started here, no .exe asked for")

    start = time.monotonic()
    results = []
    invoke(model.HANDOVER, then=results.append, path=doc.FileName)
    wait(lambda: results, 10)
    payload = model.find_payload(results[0], "launched", "message") if results else {}
    check(time.monotonic() - start < 3 and (payload or {}).get("message") == "Asked Erevnaa.AI to open %s in FoamMesh."
          % name and len(list(folder.glob("*.request.json"))) == 1, "the operation alone asks and returns (%s)" % payload)
    for path in folder.iterdir():
        path.unlink()

    before = os.path.getmtime(doc.FileName)
    kept = model.publish_decision
    model.publish_decision = lambda _v: ("block", ["forced by the check"])
    try:
        state, _text = publish(doc)
    finally:
        model.publish_decision = kept
    check(state == "blocked" and not list(folder.iterdir()) and not saved(doc)
          and os.path.getmtime(doc.FileName) == before, "hosted, a blocking finding: not saved, nothing asked")


def native_dialog():
    """The visible #32770 window of this process, or None."""
    user32, found = ctypes.windll.user32, []

    def each(hwnd, _l):
        pid, name = ctypes.c_ulong(), ctypes.create_unicode_buffer(64)
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        user32.GetClassNameW(ctypes.c_void_p(hwnd), name, 64)
        if pid.value == os.getpid() and name.value == "#32770" and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            found.append(hwnd)
        return True

    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows(proto(each), None)
    return found[0] if found else None


def choose(path):
    """Press Choose in the box and give *path* in Qt's file dialog."""
    ask = shown(ASK)
    if not check(ask is not None, "the box asks for FoamMesh.exe"):
        return
    next(b for b in ask.buttons() if "Choose" in b.text()).click()
    wait(lambda: shown(PICK), 10)
    pick = shown(PICK)
    if not check(pick is not None, "the file dialog opens"):
        return
    gui.LAST[0] = None
    edit = pick.findChild(QtWidgets.QLineEdit, "fileNameEdit")
    edit.setText(str(path))
    settle(300)
    shot(pick, "5-file-dialog")
    QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
    wait(lambda: gui.LAST[0] is not None, 15)
    settle(300)


def started(doc, exe):
    return (len(calls) == 1 and os.path.normcase(calls[0][0]) == os.path.normcase(str(exe))
            and calls[0][1:] == ["--import", os.path.abspath(doc.FileName)])


def alone(doc, exe):
    name = os.path.basename(doc.FileName)
    os.environ.pop(ENV, None)
    os.environ["EREVNAA_HOSTED"] = "1"  # an Erevnaa.AI that does not take requests yet
    state, text = publish(doc)
    ask = shown(ASK, Box)
    check(ask is not None and not ask.isModal() and QtWidgets.QApplication.activeModalWidget() is None,
          "EREVNAA_HOSTED alone, none found: a box asks, not modal (%s: %s)" % (state, text))
    if ask is not None:
        check("not found" in ask.text() and saved(doc), "it says FoamMesh was not found; the file is saved")
        shot(ask, "4-ask")
        ask.button(Box.Cancel).click()
        settle(300)
    box = shown(gui.OUTCOME_NAME, Box)
    check(ask is not None and box is not None and "Import" in box.text() and name in box.text() and not calls,
          "Cancel: the File > Import message (%s)" % (box.text() if box else None))
    shot(box, "6-cancelled")

    os.environ[ENV] = str(TMP / "no such folder")
    publish(doc)
    wrong = exe.with_name("Other.exe")
    shutil.copy(exe, wrong)
    choose(wrong)
    ask = shown(ASK, Box)
    check(ask is not None and "Other.exe is not FoamMesh.exe" in ask.text() and not calls,
          "a requests folder that does not exist: asked; another program is refused (%s)" % (ask.text() if ask else None))
    shot(ask, "7-refused-exe")
    choose(exe)
    check(started(doc, exe), "the chosen FoamMesh.exe opens the saved file at once (%s)" % calls)
    check((gui.LAST[0] or ("",))[0] == "sent", "and it says so (%s)" % (gui.LAST[0],))
    shot(shown(gui.OUTCOME_NAME), "8-opened")

    os.environ.pop(ENV, None)
    os.environ.pop("EREVNAA_HOSTED", None)
    other = TMP / "installed" / "FoamMesh.exe"
    other.parent.mkdir()
    shutil.copy(exe, other)
    app._registry_candidates = lambda: [str(other)]
    state, _text = publish(doc)
    check(state == "sent" and started(doc, exe) and shown(ASK) is None,
          "next time the choice opens by itself, before the installed one (%s, %s)" % (state, calls))
    exe.unlink()
    state, _text = publish(doc)
    check(state == "sent" and started(doc, other) and shown(ASK) is None,
          "the choice is gone: the installed one opens by itself (%s, %s)" % (state, calls))
    key = App.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetString("FoamMeshExe", "")
    check(not key, "and the choice is forgotten (%r)" % key)

    # Windows' own file dialog, which people get
    app._registry_candidates = lambda: []
    App.ParamGet("User parameter:BaseApp/Preferences/Dialog").SetBool("DontUseNativeDialog", False)
    os.environ.pop("FOAMCAD_MCP_INPUT", None)  # the harness sets it, and it asks for Qt's dialog
    publish(doc)
    ask = shown(ASK, Box)
    if not check(ask is not None, "nothing left: asked again"):
        return
    gui.LAST[0] = None
    next(b for b in ask.buttons() if "Choose" in b.text()).click()
    wait(native_dialog, 15)
    hwnd = native_dialog()
    if check(bool(hwnd), "Windows' file dialog opens and the window stays free"):
        settle(1500)
        user32 = ctypes.windll.user32
        user32.SendDlgItemMessageW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p,
                                               ctypes.c_wchar_p]
        user32.SendDlgItemMessageW(hwnd, 1148, 0x000C, None, str(other))  # WM_SETTEXT to its file name box
        settle(300)
        user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0111, ctypes.c_void_p(1), None)  # WM_COMMAND, IDOK
        wait(lambda: gui.LAST[0] is not None, 15)
        check(started(doc, other), "the file picked in it opens (%s)" % calls)
        if native_dialog():
            user32.PostMessageW(ctypes.c_void_p(native_dialog()), 0x0010, None, None)

    app.remember_exe(None)
    publish(doc)
    ask = shown(ASK, Box)
    if ask is not None:
        QtTest.QTest.keyClick(ask, QtCore.Qt.Key_Escape)
        settle(300)
    check(ask is not None and shown(ASK) is None and (gui.LAST[0] or ("",))[0] == "saved" and not calls,
          "Esc in the box is Cancel (%s)" % (gui.LAST[0],))


def run():
    Gui.activateWorkbench("FoamCADModel")
    exe = TMP / "FoamMesh für mich" / "FoamMesh.exe"
    exe.parent.mkdir()
    shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", exe)
    folder = TMP / "requests"
    folder.mkdir()
    launcher = gui.start_detached

    def record(args, cwd):
        calls.append([str(a) for a in args])
        if TMP in Path(args[0]).parents:
            launcher(args, cwd)

    dialogs = App.ParamGet("User parameter:BaseApp/Preferences/Dialog")
    kept = {key: os.environ.get(key) for key in (ENV, "EREVNAA_HOSTED", "FOAMCAD_MCP_INPUT")}
    native = dialogs.GetBool("DontUseNativeDialog", False)
    decision, candidates, folders = model.publish_decision, app._registry_candidates, app.known_dirs
    model.publish_decision = lambda _v: ("send", [])  # the fixture's own findings are not the subject
    gui.start_detached = record  # a workbench that starts registers the launcher again: it gets this one too
    app.LAUNCHER, app._registry_candidates, app.known_dirs = record, lambda: [], lambda *_a: []
    dialogs.SetBool("DontUseNativeDialog", True)
    host = Host(folder)
    host.start()
    doc = App.newDocument("Bug4887")
    try:
        doc.addObject("Part::Box", "Box")
        doc.recompute()
        doc.saveAs(str(TMP / "Lüfter 1 Übergabe 羽根.foamcad"))
        settle(500)
        for part, args in ((hosted, (folder, host)), (alone, (exe,))):
            try:
                part(doc, *args)
            except Exception as exc:  # noqa: BLE001 - the next part still runs
                import traceback
                traceback.print_exc()
                check(False, "%s raised %r" % (part.__name__, exc))
    finally:
        host.stop = True
        model.publish_decision = decision
        gui.start_detached = app.LAUNCHER = launcher
        app._registry_candidates, app.known_dirs = candidates, folders
        dialogs.SetBool("DontUseNativeDialog", native)
        for key, value in kept.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value
        for name in (ASK, PICK, gui.OUTCOME_NAME):
            if shown(name) is not None:
                shown(name).close()
        App.closeDocument(doc.Name)
        shutil.rmtree(TMP, ignore_errors=True)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, "check raised %r" % exc)
print("BUG-4887 OPEN IN FOAMMESH GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
