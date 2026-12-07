# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 10 (live GUI): BUG-4433, typing "name." in the Python console where ``name`` is a
deleted document object.

R25 saw two "Exception ignored in PyObject_HasAttrString() ... ReferenceError: Cannot access attribute
'__fc_template__' of deleted object" tracebacks while ``input_keys target=focus`` typed a line into the Python
console. The line used ``v.X`` while an earlier console line had bound ``v`` to a drawing view that was later
deleted. A typed "." makes the console's call tips (``Gui::CallTipsList::extractTips``) evaluate the name before
it and probe ``hasAttr("__fc_template__")`` on it. On a deleted object that attribute read raises ReferenceError,
which Python 3.13's PyObject_HasAttrString reports as unraisable. ``Gui/input_tools`` was only the Python frame
on the stack while QTest delivered the key.

The check binds a console name to a document object, deletes the object, types "name." into the Python console
(QTest, as input_keys does), and records every unraisable exception. A live object typed the same way is the
control: its call-tip list still opens.

Run with ``Distribution/gui_evidence.py --script Test/p27s11c_r10_calltips_check.py``.
"""
import sys
import time


#: BUG-4444: the longest wait for the console's call-tip list to show with items.
TIPS_TIMEOUT = 10.0
FAILED = []


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % (detail,)) if detail != "" else ""), flush=True)
    if not ok:
        FAILED.append(label)
    return ok


def pump(seconds):
    from PySide6 import QtWidgets
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)


def pump_until(predicate, seconds):
    """Process events until *predicate* holds or *seconds* pass; the predicate's last value."""
    from PySide6 import QtWidgets
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def main():
    import __main__
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    mw = FoamGui.getMainWindow()
    dock = mw.findChild(QtWidgets.QDockWidget, "Python console")
    if dock is not None:
        dock.show()
    console = None
    for widget in mw.findChildren(QtWidgets.QPlainTextEdit):
        if widget.metaObject().className() == "Gui::PythonConsole":
            console = widget
            break
    if not check("the Python console widget exists", console is not None):
        return
    pump(0.5)

    doc = FoamApp.newDocument("R10CallTips")
    gone = doc.addObject("Part::Box", "Gone")
    kept = doc.addObject("Part::Box", "Kept")
    doc.recompute()
    __main__.r10_gone = gone
    __main__.r10_kept = kept
    doc.removeObject("Gone")
    pump(0.3)
    try:
        gone.Name
        deleted = False
    except ReferenceError:
        deleted = True
    check("the console name r10_gone now holds a deleted object (attribute read raises ReferenceError)", deleted)

    seen = []
    previous = sys.unraisablehook

    def hook(unraisable):
        seen.append("%s: %s (%s)" % (type(unraisable.exc_value).__name__, unraisable.exc_value,
                                     unraisable.err_msg))
    sys.unraisablehook = hook

    def tips_list():
        for widget in console.findChildren(QtWidgets.QListWidget):
            if widget.metaObject().className() == "Gui::CallTipsList":
                return widget
        return None

    def type_line(text):
        console.setFocus()
        pump(0.1)
        QtTest.QTest.keyClicks(console, text)
        # BUG-4444: wait on the popup's state (shown, with items), bounded, not a fixed time.
        pump_until(lambda: tips_list() is not None and tips_list().isVisible() and tips_list().count() > 0,
                   TIPS_TIMEOUT)
        shown = tips_list() is not None and tips_list().isVisible()
        count = tips_list().count() if tips_list() is not None else 0
        QtTest.QTest.keyClick(console, QtCore.Qt.Key.Key_Escape)
        for _ in text:
            QtTest.QTest.keyClick(console, QtCore.Qt.Key.Key_Backspace)
        pump(0.2)
        return shown, count

    try:
        shown_gone, count_gone = type_line("r10_gone.")
        shown_gone2, _count = type_line("r10_gone.Name.")
        deleted_errors = list(seen)
        del seen[:]
        shown_kept, count_kept = type_line("r10_kept.")
        kept_errors = list(seen)
    finally:
        sys.unraisablehook = previous
    print("  deleted object: tips shown %s (%d entries); live object: tips shown %s (%d entries)"
          % (shown_gone, count_gone, shown_kept, count_kept), flush=True)
    check("BUG-4433: typing 'r10_gone.' / 'r10_gone.Name.' (deleted object) raises no unraisable exception",
          not deleted_errors, deleted_errors)
    check("control: typing 'r10_kept.' (live object) raises none either", not kept_errors, kept_errors)
    check("control: the call-tip list still opens for a live document object", shown_kept and count_kept > 0,
          (shown_kept, count_kept))
    del __main__.r10_gone
    del __main__.r10_kept
    FoamApp.closeDocument(doc.Name)


if __name__ in ("__main__", "p27s11c_r10_calltips_check"):
    main()
    sys.exit(1 if FAILED else 0)  # BUG-4445: the exit code matches the [FAIL] markers
