# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038, live: Ctrl+W and Ctrl+F4 close the window in front, and only that one (run in gui_evidence.py).

Qt gives the Close entry of a sub-window's own menu Ctrl+F4 and Ctrl+W; Std_CloseActiveWindow has Ctrl+W too, so Qt
called the key ambiguous and it did nothing, or closed a window only at the second press. Each key has one owner now.
Both keys go to a model window, a drawing page and a spreadsheet, as events: a page or a sheet closes beside its model
without a question; the last window of a changed document asks first, and Cancel keeps it."""
import os
import shutil
import tempfile
import threading
import time

threading.Timer(600, lambda: os._exit(3)).start()  # a window that hangs ends itself


def main():
    import FoamApp as App
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets as W

    app, window = W.QApplication.instance(), FoamGui.getMainWindow()
    area = window.findChild(W.QMdiArea)
    ctrl = QtCore.Qt.ControlModifier
    keys = {"Ctrl+W": QtCore.Qt.Key_W, "Ctrl+F4": QtCore.Qt.Key_F4}
    folder = tempfile.mkdtemp(prefix="p38-close-")
    asked, answer = [], ["cancel"]

    def check(label, condition, detail=""):
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " | %s" % (detail,) if detail != "" else ""),
              flush=True)

    def settle(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def reply():
        box = app.activeModalWidget()
        if box is None:
            return
        text = box.text() if isinstance(box, W.QMessageBox) else " ".join(
            label.text() for label in box.findChildren(W.QLabel))
        asked.append((box.windowTitle(), text[:120]))
        button = box.findChild(W.QDialogButtonBox)
        discard = button.button(W.QDialogButtonBox.Discard) if button is not None else None
        if answer[0] == "discard" and discard is not None:
            discard.click()
        else:
            box.reject()

    timer = QtCore.QTimer()
    timer.timeout.connect(reply)
    timer.start(300)

    def windows():
        return [sub for sub in area.subWindowList() if sub.widget() is not None and sub.isVisible()]

    def close_all():
        for name in list(App.listDocuments()):
            App.closeDocument(name)
        settle(0.5)

    def new_window(make):
        """What *make* gives, and the window it opened."""
        before = windows()
        made = make()
        settle(1.0)
        new = [sub for sub in windows() if sub not in before]
        return made, new[0] if len(new) == 1 else None

    def new_document(name):
        doc = App.newDocument(name)
        doc.addObject("Part::Box", "Box")
        doc.recompute()
        return doc

    def opened(doc, model, kind):
        """The window of *kind* of *doc*."""
        if kind == "model window":
            return model
        if kind == "drawing page":
            page = doc.addObject("TechDraw::DrawPage", "Page")
            page.Template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
            page.Template.Template = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates",
                                                  "Default_Template_A4_Landscape.svg")
            item = page
        else:
            item = doc.addObject("Spreadsheet::Sheet", "Sheet")
        doc.recompute()
        return new_window(item.ViewObject.doubleClicked)[1]

    def press(sub, key):
        """*key* as an event to what has the focus in *sub*, with FoamCAD the active window for Qt."""
        area.setActiveSubWindow(sub)
        sub.widget().setFocus()
        settle(0.4)
        target = sub.widget().focusWidget() or sub.widget()
        W.QApplication.setActiveWindow(window)
        active = window.isActiveWindow()
        QtTest.QTest.keyClick(target, keys[key], ctrl)
        settle(1.2)
        return active

    def shut(sub):
        """The title of *sub* is gone from the window (its object may be deleted by then)."""
        try:
            return sub not in windows()
        except RuntimeError:
            return True

    def owners(key, sub):
        wanted, found = QtGui.QKeySequence(key), {}
        others = [action for other in area.subWindowList() if other is not sub
                  for action in other.systemMenu().actions()]
        for widget in [window] + window.findChildren(W.QWidget):
            for action in widget.actions():
                if wanted in action.shortcuts() and action not in others:
                    found[action.objectName() or "sub-window: " + action.text()] = action
        return sorted(found)

    try:
        settle(2.0)
        for number in range(3):
            new_document("Owners%d" % number)
        settle(1.0)
        listed = [action.text() for sub in area.subWindowList() for action in sub.systemMenu().actions()
                  if QtGui.QKeySequence("Ctrl+W") in action.shortcuts()]
        check("no sub-window's own menu has Ctrl+W", not listed, listed)
        for sub in windows():
            found = owners("Ctrl+W", sub)
            check("Ctrl+W has one owner, Std_CloseActiveWindow", found == ["Std_CloseActiveWindow"], found)
            found = owners("Ctrl+F4", sub)
            check("Ctrl+F4 has one owner, the sub-window's Close", found == ["sub-window: &Close"], found)
        close_all()

        for key in keys:
            for tabs in (1, 2):
                for large in (True, False):
                    names = ["Tab%d" % number for number in range(tabs)]
                    subs = [new_window(lambda name=name: new_document(name))[1] for name in names]
                    for name in names:
                        App.getDocument(name).saveAs(os.path.join(folder, name + ".foamcad"))
                    subs[-1].showMaximized() if large else subs[-1].showNormal()
                    settle(0.5)
                    del asked[:]
                    active = press(subs[-1], key)
                    check("%s, %d tab(s), %s: closes the one in front" % (key, tabs, "large" if large else "normal"),
                          active and not asked and sorted(App.listDocuments()) == names[:-1]
                          and len(windows()) == tabs - 1, (active, asked, sorted(App.listDocuments())))
                    close_all()

        for kind in ("model window", "drawing page", "spreadsheet"):
            for key in keys:
                case = "%s on a %s" % (key, kind)
                new_document("Other")
                doc, model = new_window(lambda: new_document("Target"))
                sub = opened(doc, model, kind)
                check("CONTROL %s: it is open" % case, sub is not None and len(windows()) == (2 if sub is model else 3),
                      len(windows()))
                if sub is None:
                    close_all()
                    continue
                doc.saveAs(os.path.join(folder, "Target.foamcad"))
                settle(0.5)
                if sub is not model:  # a second window of the document: no question, the model stays
                    doc.Box.Height = 20
                    doc.recompute()
                    del asked[:]
                    active, count = press(sub, key), len(windows())
                    check("CONTROL %s: FoamCAD was the active window" % case, active)
                    check("%s closes it alone, without a question" % case,
                          count == 2 and not asked and not shut(model) and "Target" in App.listDocuments(),
                          (count, asked))
                    if count != 2:
                        close_all()
                        continue
                    item = getattr(doc, "Page" if kind == "drawing page" else "Sheet")
                    sub = new_window(item.ViewObject.doubleClicked)[1]
                    model.close()
                    settle(0.6)
                doc.Box.Height = 30
                doc.recompute()
                del asked[:]
                answer[0] = "cancel"
                active = press(sub, key)
                check("CONTROL %s, changed, the last window: FoamCAD was the active window" % case, active)
                check("%s, changed, the last window: one question, and Cancel keeps it" % case,
                      len(asked) == 1 and len(windows()) == 2 and "Target" in App.listDocuments(),
                      (asked, len(windows())))
                del asked[:]
                answer[0] = "discard"
                press(sub, key)
                check("%s, changed: Discard closes that window and its document only" % case,
                      len(asked) == 1 and len(windows()) == 1 and sorted(App.listDocuments()) == ["Other"],
                      (asked, len(windows()), sorted(App.listDocuments())))
                close_all()

                new_document("Other")
                doc, model = new_window(lambda: new_document("Target"))
                sub = opened(doc, model, kind)
                if sub is not model:
                    model.close()
                    settle(0.6)
                doc.saveAs(os.path.join(folder, "Target.foamcad"))
                settle(0.5)
                del asked[:]
                press(sub, key)
                check("%s, saved, the last window: closes without a question" % case,
                      not asked and len(windows()) == 1 and sorted(App.listDocuments()) == ["Other"],
                      (asked, len(windows()), sorted(App.listDocuments())))
                close_all()
        print("SUMMARY done", flush=True)
    finally:
        timer.stop()
        close_all()
        shutil.rmtree(folder, ignore_errors=True)


main()
