# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 0-C round 3 (P24-W1D-003): input to a window another window keeps taking the activation from.

When another application is in front, the first input_keys / input_pointer call made FoamCAD Qt's active window
and delivered at once; the other window took the activation back before the events arrived, and Return was
lost (a window shortcut or FoamCAD's Enter filter needs the active window and its focus), or a button whose
press was lifted by the focus change did not click, while the report said completed. A "thief" window here
takes the activation back after each deactivation, as many times as it is told to.
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.errors import CadApiError  # noqa: E402

try:
    import PySide6  # noqa: F401
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


def _thief_class():
    class Thief(QtWidgets.QWidget):
        """A top-level window that takes the activation back *steals* times (-1: always)."""

        def __init__(self, steals):
            super().__init__()
            self.steals = steals
            self.setObjectName("P24Thief")
            self.resize(200, 100)

        def steal(self):
            QtWidgets.QApplication.setActiveWindow(self)

        def event(self, event):
            if event.type() == QtCore.QEvent.Type.WindowDeactivate and self.steals != 0:
                self.steals -= 1
                QtCore.QTimer.singleShot(0, self.steal)
            return super().event(event)
    return Thief


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class ActivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools
        cls.Thief = _thief_class()

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None, down=False)
        self.tools._LEFT.update(focus=None, lost=self.tools._ACTIVATION["lost"])
        self.windows = []
        self.main = QtWidgets.QWidget()
        self.main.setObjectName("P24Main")
        layout = QtWidgets.QVBoxLayout(self.main)
        self.field = QtWidgets.QLineEdit()
        self.field.setObjectName("P24Field")
        self.combo = QtWidgets.QComboBox()
        self.combo.setObjectName("P24Combo")
        self.combo.addItems(["Auto", "None (leave open)"])
        self.button = QtWidgets.QPushButton("Go")
        self.button.setObjectName("P24Go")
        for widget in (self.field, self.combo, self.button):
            layout.addWidget(widget)
        self.returns, self.clicks = [], []
        # Return commits through a window shortcut, as FoamCAD's panels do: it needs the active window
        shortcut = QtGui.QShortcut(QtGui.QKeySequence(QtCore.Qt.Key.Key_Return), self.field)
        shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetShortcut)
        shortcut.activated.connect(lambda: self.returns.append(1))
        self.button.clicked.connect(lambda: self.clicks.append(1))
        patcher = mock.patch.object(self.tools, "_window", return_value=self.main)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.show(self.main)

    def tearDown(self):
        popup = self.app.activePopupWidget()
        if popup is not None:
            popup.close()
        for window in self.windows:
            try:
                window.steals = 0  # a thief that keeps stealing would take the activation from later tests
                window.close()
                window.deleteLater()
            except RuntimeError:
                pass
        self.app.processEvents()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def show(self, widget):
        self.windows.append(widget)
        widget.show()
        QtWidgets.QApplication.setActiveWindow(widget)
        self.app.processEvents()
        return widget

    def thief(self, steals):
        thief = self.show(self.Thief(steals))
        self.field.setFocus()
        self.assertIs(self.app.activeWindow(), thief, "the other window is not in front")
        return thief

    def run_sequence(self, sequence, seconds=6.0):
        end = time.monotonic() + seconds
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the events were not all delivered")
        return sequence.report()

    def test_return_waits_until_the_window_is_really_active(self):
        self.thief(3)
        report = self.run_sequence(self.tools._keys(None, {"widget": "P24Field", "keys": ["Return"]}))
        self.assertEqual(self.returns, [1], "Return was lost to the activation (%s)" % report)
        self.assertTrue(report["completed"])
        self.assertTrue(report["activated_window"])

    def test_the_activation_leaves_the_focus_where_it_was(self):
        """FoamCAD's QMdiArea gives the focus to its active view when the window is activated (live round3
        after1: Return landed in the 3D view): the field focused before keeps it, for a named and a focus key."""
        view = QtWidgets.QTextEdit()
        view.setObjectName("P24View")
        self.main.layout().addWidget(view)

        class Mdi(QtCore.QObject):  # what the live QMdiArea does (offscreen it does not): the view takes focus
            def eventFilter(self, watched, event):
                if event.type() == QtCore.QEvent.Type.WindowActivate:
                    view.setFocus(QtCore.Qt.FocusReason.ActiveWindowFocusReason)
                return False
        mdi = Mdi(self.main)
        self.main.installEventFilter(mdi)
        self.app.processEvents()
        for args in ({"widget": "P24Field", "keys": ["Return"]}, {"keys": ["Return"]}):
            self.returns.clear()
            QtWidgets.QApplication.setActiveWindow(self.main)
            self.field.setFocus()
            self.app.processEvents()
            # another application in front: Qt has no active window (an in-process thief would get the keys)
            QtWidgets.QApplication.setActiveWindow(None)
            self.app.processEvents()
            self.assertIsNone(self.app.activeWindow())
            report = self.run_sequence(self.tools._keys(None, args))
            self.assertEqual(self.returns, [1], "Return went elsewhere (%s; %s)" % (args, report))
            self.assertIs(self.app.focusWidget(), self.field)

    def test_keys_for_a_named_widget_reach_it_when_the_deactivation_moved_the_focus(self):
        """Live round3 after5: FoamCAD had moved the focus to the 3D view by the time the window was inactive."""
        view = QtWidgets.QTextEdit()
        self.main.layout().addWidget(view)

        class Mdi(QtCore.QObject):
            def eventFilter(self, watched, event):
                if event.type() in (QtCore.QEvent.Type.WindowActivate, QtCore.QEvent.Type.WindowDeactivate):
                    view.setFocus(QtCore.Qt.FocusReason.ActiveWindowFocusReason)
                return False
        self.main.installEventFilter(Mdi(self.main))
        self.field.setFocus()
        self.app.processEvents()
        self.show(self.Thief(2))
        self.assertIs(self.main.focusWidget(), view)
        report = self.run_sequence(self.tools._keys(None, {"widget": "P24Field", "keys": ["Return"]}))
        self.assertEqual(self.returns, [1], report)
        self.assertEqual(report["focus_restored"]["objectName"], "P24Field")

    def test_typing_waits_until_the_window_is_really_active(self):
        self.thief(3)
        report = self.run_sequence(self.tools._keys(None, {"widget": "P24Field", "text": "12"}))
        self.assertEqual(self.field.text(), "12", report)
        self.assertTrue(report["completed"])

    def test_a_combo_click_waits_until_the_window_is_really_active(self):
        self.thief(3)
        report = self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "P24Combo"}))
        self.assertTrue(report["completed"], report)
        self.assertIs(self.app.activeWindow(), self.main)
        self.assertIsNotNone(report["popup"], "the combo list did not open (%s)" % report)

    def test_a_click_whose_press_the_activation_lifted_is_not_reported_done(self):
        thief = self.show(self.Thief(0))
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.app.processEvents()

        def steal_once():  # the other window comes to the front between press and release
            thief.steals = 1
            QtCore.QTimer.singleShot(0, thief.steal)
        self.button.pressed.connect(steal_once)
        try:
            report = self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "P24Go"}))
        except CadApiError as caught:
            self.assertTrue(caught.retryable, caught)
            self.assertEqual(self.clicks, [])
            return
        self.assertEqual(self.clicks, [1], "the click was swallowed but reported %s" % report)

    def test_a_later_call_is_delivered_after_an_earlier_one(self):
        """BUG-3072: a call answers after its wait_ms while its events may still wait for the activation; the next
        call's events were delivered first (typed text before the click that focuses the field)."""
        self.thief(3)
        first = self.tools._keys(None, {"widget": "P24Field", "text": "12"})
        second = self.tools._keys(None, {"widget": "P24Field", "text": "34"})
        self.run_sequence(first)
        self.run_sequence(second)
        self.assertEqual(self.field.text(), "1234")

    def test_typing_after_a_foreign_activation_moved_the_focus_reaches_the_field_the_click_focused(self):
        """BUG-3072, live I3 camera f3: a click focused a panel field; another application came to the front and
        went, FoamCAD gave the focus to the 3D view, and the next call's text (no widget named) was typed there."""
        view = QtWidgets.QTextEdit()
        view.setObjectName("P24View")
        self.main.layout().addWidget(view)
        self.app.processEvents()
        click = self.tools._pointer(None, {"action": "click", "widget": "P24Field"})
        self.run_sequence(click)
        self.assertIs(self.app.focusWidget(), self.field)
        self.tools._activation_changed(QtCore.Qt.ApplicationState.ApplicationInactive)
        view.setFocus(QtCore.Qt.FocusReason.ActiveWindowFocusReason)  # what FoamCAD's MDI area does
        self.app.processEvents()
        report = self.run_sequence(self.tools._keys(None, {"text": "55"}))
        self.assertEqual(self.field.text(), "55", report)
        self.assertEqual(view.toPlainText(), "")
        self.assertEqual(report["focus_restored_after_activation"]["objectName"], "P24Field")
        # once per loss: a focus moved on purpose afterwards (no activation lost since) is kept
        view.setFocus()
        self.app.processEvents()
        self.run_sequence(self.tools._keys(None, {"text": "7"}))
        self.assertEqual(view.toPlainText(), "7")

    def test_typing_reaches_the_field_when_the_activation_comes_back_after_the_call(self):
        """Live I3 camera i4: the call arrived while another application was in front; the window still held the
        field, then FoamCAD got the activation back and its MDI area gave the focus to the 3D view, where "5"
        opened the in-canvas box and set Eye X. The loss counts until FoamCAD is active again."""
        view = QtWidgets.QTextEdit()
        view.setObjectName("P24View")
        self.main.layout().addWidget(view)

        class Mdi(QtCore.QObject):  # what the live QMdiArea does on an activation
            def eventFilter(self, watched, event):
                if event.type() == QtCore.QEvent.Type.WindowActivate:
                    view.setFocus(QtCore.Qt.FocusReason.ActiveWindowFocusReason)
                return False
        self.main.installEventFilter(Mdi(self.main))
        self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "P24Field"}))
        self.assertIs(self.app.focusWidget(), self.field)
        self.tools._activation_changed(QtCore.Qt.ApplicationState.ApplicationInactive)
        QtWidgets.QApplication.setActiveWindow(None)  # another application in front
        self.app.processEvents()
        sequence = self.tools._keys(None, {"text": "5"})
        report = self.run_sequence(sequence)
        self.assertEqual((self.field.text(), view.toPlainText()), ("5", ""), report)

    def test_keys_go_where_the_call_began_when_something_else_moved_the_focus(self):
        """Live I3 camera i4: the window stayed active, but between the call and its text step the focus moved from
        the field to the 3D view; the keys still reach the field, and a Tab of the call itself moves on."""
        view = QtWidgets.QTextEdit()
        view.setObjectName("P24View")
        self.main.layout().addWidget(view)
        other = QtWidgets.QLineEdit()
        other.setObjectName("P24Other")
        self.main.layout().insertWidget(1, other)
        QtWidgets.QWidget.setTabOrder(self.field, other)
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.field.setFocus()
        self.app.processEvents()
        sequence = self.tools._keys(None, {"text": "5	6"})
        view.setFocus()  # a deferred focus change after the call was made
        report = self.run_sequence(sequence)
        self.assertEqual((self.field.text(), other.text(), view.toPlainText()), ("5", "6", ""), report)
        self.assertEqual(report["focus_kept"]["objectName"], "P24Field")

    def test_keys_follow_the_focus_an_opened_tool_took_from_the_ribbon(self):
        """BUG-5167: Fillet's form gives the keyboard to its first field, a drop-down; the digits went to the ribbon."""
        ribbon = QtWidgets.QScrollArea()
        self.main.layout().addWidget(ribbon)
        for opened in (self.combo, self.field):
            QtWidgets.QApplication.setActiveWindow(self.main)
            ribbon.setFocus()
            self.app.processEvents()
            sequence = self.tools._keys(None, {"text": "5"})
            opened.setFocus()  # the tool opens after the call was made
            report = self.run_sequence(sequence)
            self.assertIs(self.app.focusWidget(), opened)
            self.assertNotIn("focus_kept", report)

    def test_panel_fields_say_which_one_has_the_focus(self):
        """BUG-3072: a client checks the field it clicked holds the focus before it types (live I3 camera g1)."""
        self.main._foamcad_fields = {"name": self.field, "fit": self.combo}
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.combo.setFocus()
        self.app.processEvents()
        rows = {row.get("field"): row for row in self.tools._fields(self.main) if row.get("field")}
        self.assertEqual((rows["name"]["focused"], rows["fit"]["focused"]), (False, True))

    def test_a_menu_another_application_closed_is_reported(self):
        """BUG-3071/3097: Windows closes the menus of an application another one comes in front of (live I3
        probe, 3 of 20 drop-downs); the next report names the menu so the caller opens it again."""
        menu = QtWidgets.QMenu(self.main)
        menu.setObjectName("P24Menu")
        menu.addAction("Exit Focus")
        self.tools._guard_menus()
        guard = self.tools._GUARD[0]
        guard.driven.add(menu)
        menu.popup(QtCore.QPoint(10, 10))
        self.app.processEvents()

        class Inactive:
            def __getattr__(self, name):
                return getattr(QtWidgets.QApplication.instance(), name)

            def applicationState(self):  # noqa: N802
                return QtCore.Qt.ApplicationState.ApplicationInactive
        with mock.patch.object(self.tools, "_app", return_value=Inactive()):
            menu.hide()
        self.app.processEvents()
        report = self.run_sequence(self.tools._keys(None, {"widget": "P24Field", "text": "1"}))
        self.assertEqual([m["objectName"] for m in report["menus_closed_by_activation"]], ["P24Menu"])
        report = self.run_sequence(self.tools._keys(None, {"widget": "P24Field", "text": "2"}))
        self.assertEqual(report["menus_closed_by_activation"], [], "reported once")

    def test_a_press_lifted_by_a_foreign_activation_the_window_got_back_is_not_reported_done(self):
        """BUG-2750/3095: another application in front for a moment between press and release, the activation back
        before the release without the tools: the button lost its press; the click is a retryable error."""
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.app.processEvents()

        def blink():  # the window loses and gets back the activation (a session starting on the machine)
            QtWidgets.QApplication.setActiveWindow(None)
            QtWidgets.QApplication.setActiveWindow(self.main)

        def later():  # after the press, before the release step
            QtCore.QTimer.singleShot(0, blink)
        self.button.pressed.connect(later)
        with self.assertRaises(CadApiError) as caught:
            self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "P24Go"}))
        self.assertTrue(caught.exception.retryable)
        self.assertEqual(self.clicks, [])
        self.button.pressed.disconnect(later)
        report = self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "P24Go"}))
        self.assertTrue(report["completed"], report)
        self.assertEqual(self.clicks, [1], "the retried click did not click")

    def test_keys_arrive_while_another_window_keeps_taking_the_activation_back(self):
        """BUG-3267: with several live sessions on the machine, each took the activation back from the other
        within the tools' settle wait, so a call failed or its keys went elsewhere. The keys are delivered in the
        same call that activates the window, before any other window can take it back."""
        self.thief(-1)
        report = self.run_sequence(self.tools._keys(None, {"widget": "P24Field", "text": "12", "keys": ["Return"]}))
        self.assertEqual((self.field.text(), self.returns), ("12", [1]), report)
        self.assertTrue(report["completed"])
        self.assertTrue(report["activated_window"])

    def test_activation_that_cannot_be_set_is_a_retryable_error(self):
        self.thief(-1)
        sequence = self.tools._keys(None, {"widget": "P24Field", "keys": ["Return"]})
        with mock.patch.object(self.tools, "_activate", return_value=False):  # the window cannot be made active
            with self.assertRaises(CadApiError) as caught:
                self.run_sequence(sequence)
        self.assertTrue(caught.exception.retryable)
        self.assertIn("active", str(caught.exception))
        self.assertEqual(self.returns, [], "a key was delivered to an inactive window")


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class CppModalTests(unittest.TestCase):
    """P24-W1G-001: a modal dialog made in C++ (QInputDialog.getItem, History > Fix Feature) is closed by Esc
    and by a click on its Cancel button (live W1 G live-final3: Esc refused as outside the dialog, the Cancel
    click "already deleted", then the open dialog held the session until the watchdog)."""

    @classmethod
    def setUpClass(cls):
        ActivationTests.setUpClass.__func__(cls)

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None, down=False)
        self.main = QtWidgets.QMainWindow()
        self.main.setCentralWidget(QtWidgets.QTextEdit())
        self.main.show()
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.app.processEvents()
        patcher = mock.patch.object(self.tools, "_window", return_value=self.main)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.main.close()
        self.main.deleteLater()
        self.app.processEvents()

    def close_with(self, args, tool):
        outcome = {}

        def drive():
            try:
                outcome["sequence"] = tool(None, args)
            except Exception as exc:  # noqa: BLE001 - the verdict
                outcome["error"] = exc
                QtWidgets.QApplication.activeModalWidget().reject()
        QtCore.QTimer.singleShot(100, drive)
        guard = QtCore.QTimer()
        guard.setSingleShot(True)
        guard.timeout.connect(lambda: (QtWidgets.QApplication.activeModalWidget() or self.main).close())
        guard.start(4000)  # never left open if the tools cannot close it
        start = time.monotonic()
        value, accepted = QtWidgets.QInputDialog.getItem(self.main, "Fix feature", "What do you change?",
                                                         ["Value", "Reference"], 0, False)
        guard.stop()
        self.assertNotIn("error", outcome, outcome.get("error"))
        self.assertFalse(accepted)
        self.assertLess(time.monotonic() - start, 3.0, "the dialog stayed open until the guard closed it")
        sequence = outcome["sequence"]
        end = time.monotonic() + 3
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
        self.assertTrue(sequence.report()["completed"])

    def test_escape_and_cancel_close_a_dialog_made_in_cpp(self):
        for _round in range(2):  # a second dialog: nothing stale from the first
            self.main.centralWidget().setFocus()
            self.close_with({"keys": ["Escape"]}, self.tools._keys)
            self.close_with({"action": "click", "item": "Cancel"}, self.tools._pointer)


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class PumpTests(unittest.TestCase):
    """P24-W1B-001: a script on the GUI thread that waits for an MCP round trip pumps events with
    input_tools.pump, which lets other Python threads run while a nested loop made in C++ is open.

    QTest.qWait and QApplication.processEvents keep the GIL while they deliver events. When one opens a
    nested loop in C++ (here a push button's QMenu; live a C++ modal dialog), no Python runs on the GUI
    thread until it closes, so the session pipe thread that answers the MCP client never gets the GIL and
    the round trip waits forever (live W1 B, W0 C round3 w1b-sweep: the pipe thread at session.input for
    minutes while the GUI thread sat in the check's qWait)."""

    @classmethod
    def setUpClass(cls):
        ActivationTests.setUpClass.__func__(cls)

    def test_other_threads_run_while_a_cpp_menu_loop_is_open_under_the_pump(self):
        import threading

        spins, stop = [0], threading.Event()

        def spin():
            while not stop.is_set():
                spins[0] += 1
                time.sleep(0.001)
        thread = threading.Thread(target=spin, daemon=True)
        thread.start()
        self.addCleanup(stop.set)
        window = QtWidgets.QWidget()
        button = QtWidgets.QPushButton("menu", window)
        menu = QtWidgets.QMenu(button)
        menu.addAction("x")
        button.setMenu(menu)
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        self.app.processEvents()
        marks = []
        menu.aboutToShow.connect(lambda: marks.append(spins[0]))
        QtCore.QTimer.singleShot(800, lambda: (marks.append(spins[0]), menu.close()))
        centre = QtCore.QPointF(button.rect().center())
        press = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseButtonPress, centre, button.mapToGlobal(centre),
                                  QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.MouseButton.LeftButton,
                                  QtCore.Qt.KeyboardModifier.NoModifier)
        QtWidgets.QApplication.postEvent(button, press)  # delivered by Qt: the menu's loop runs in C++
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            self.tools.pump(20)
        self.assertEqual(len(marks), 2, "the menu did not open and close")
        self.assertGreater(marks[1] - marks[0], 50,
                           "another thread hardly ran while the menu's C++ loop was open (GIL held)")


if __name__ == "__main__":
    unittest.main()
