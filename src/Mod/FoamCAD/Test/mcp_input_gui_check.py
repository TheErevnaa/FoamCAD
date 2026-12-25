# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-023A verify: the GUI input MCP tools over the real stdio MCP, attached live.

Run with ``Distribution/gui_evidence.py --script Test/mcp_input_gui_check.py --timeout 900``.

This window and an MCP server process both get FOAMCAD_MCP_INPUT=1 (the
opt-in); the server attaches to a throwaway document with a box and drives it
with input_pointer / input_keys / input_probe / ui_state only: a click selects
the top face, a middle drag rotates the camera, the wheel zooms, the probe
names the face under the pixel, keys type into Pull's Distance field and Esc
cancels Pull (one form layer per Esc: typed text first, then the tool), a right
click on the model tree opens its context menu, ui_state lists the entries and
input_pointer item= clicks one (Toggle Visibility), a window screenshot is
written (FOAMCAD_INPUT_CHECK_DIR keeps them), and the Agent
Proposals panel is refused. Then with the opt-in off in the window, and in a
second server started without it, every tool is refused.

PLAN-024 0-C adds one case per input-tool row of the PLAN-023A audit, on
fixtures in a dock of this window and a mirror document opened first with an
object of the same name (BUG-2921: item= picks the session document's row;
BUG-2922: view_capture target=window keeps the active document; BUG-2925: a
splash is not painted into a window screenshot; BUG-2924: a click on the
Spreadsheet grid takes the focus from the edited cell field; BUG-2918/2920: a
click that opens a QInputDialog (like Select Sketch, deleted when it closes)
leaves it drivable, OK included; BUG-2919: item='Open' finds the dialog button
while a completer list is open; BUG-2923: a native dialog is reported, not
typed into; BUG-2917: text with line breaks, a tab and non-ASCII characters is
typed, last, since on the baseline it aborts FoamCAD).
The MCP server imports foamcad from the application under test
(App.getHomePath()), so a run on a runtime or the baseline tests that tree.
"""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

import FoamApp as App
from PySide6 import QtWidgets

MODULE = Path(App.getHomePath()) / 'Mod' / 'FoamCAD'  # the tree under test, not the script's (PLAN-024 0-C)
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter  # noqa: E402

ENV = 'FOAMCAD_MCP_INPUT'
failed = []
passed = [0]
jobs = queue.Queue()
records = []
FOLDER = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    records.append({'check': label, 'pass': bool(ok)})
    if FOLDER:  # kept after every check: a crash (BUG-2917 on the baseline) still leaves the verdicts so far
        (FOLDER[0] / 'results.partial.json').write_text(json.dumps(records, indent=1), encoding='utf-8')
    if ok:
        passed[0] += 1
    else:
        failed.append(label)


def on_gui(callback):
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=600)
    if not ok:
        raise value
    return value


def foamcad_bin():
    home = Path(App.getHomePath())
    for candidate in (home / 'bin', home):
        if any(candidate.glob('FoamApp.pyd')) or any(candidate.glob('FoamApp.so')):
            return str(candidate.resolve())
    return str(home / 'bin')


class Client:
    def __init__(self, folder, tag, opt_in):
        bootstrap = (f"import sys; sys.path.insert(0,{foamcad_bin()!r}); import runpy,FoamApp; "
                     f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        environment = dict(os.environ)
        if opt_in:
            environment[ENV] = '1'
        else:
            environment.pop(ENV, None)
        self.folder, self.tag = folder, tag
        self.log = (folder / f'server-{tag}.log').open('w', encoding='utf-8')
        self.process = subprocess.Popen([python_interpreter(), '-c', bootstrap, '--checkpoints',
                                         str(folder / f'mcp-checkpoints-{tag}')], env=environment,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True,
                                        # no console window: one would take the foreground from FoamCAD windows
                                        # (this and concurrent sessions) and close their open menus (diag7)
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript = []
        self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                'clientInfo': {'name': 'input tools', 'version': '1'}})

    def rpc(self, method, params):
        request = {'jsonrpc': '2.0', 'id': len(self.transcript) + 1, 'method': method, 'params': params}
        self.process.stdin.write(json.dumps(request) + '\n')
        self.process.stdin.flush()
        reply = json.loads(self.replies.get(timeout=600))
        self.transcript.append({'request': request, 'response': reply})
        return reply

    def tool(self, tool_name, /, **arguments):
        reply = self.rpc('tools/call', {'name': tool_name, 'arguments': arguments})
        if 'error' in reply:
            return reply['error'], True
        return reply['result']['structuredContent'], reply['result'].get('isError', False)

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=60)  # session3a (three sessions at once): 20 s was not always enough
        except subprocess.TimeoutExpired:
            print('[INFO] observation: the %s MCP server did not exit within 60 s of stdin closing; terminating'
                  % self.tag, flush=True)
            self.process.terminate()
            self.process.wait(timeout=60)
        self.log.close()
        (self.folder / f'transcript-{self.tag}.json').write_text(json.dumps(self.transcript, indent=1),
                                                                  encoding='utf-8')


def short(value):
    return json.dumps(value, default=str)[:300]


def refused(value, error, reason):
    return bool(error) and (value.get('details') or {}).get('reason') == reason


#: The PLAN-024 0-C fixtures (made on the GUI thread) and what their dialogs returned.
FIX = {}
MIRROR = 'LiveInputMirror'


def make_fixtures():
    """A dock in the main window with a text box and buttons that open the dialogs of the audit evidence."""
    import FoamGui
    from PySide6 import QtCore
    main = FoamGui.getMainWindow()
    dock = QtWidgets.QDockWidget('P24 input fixtures', main)
    dock.setObjectName('P24InputDock')
    body = QtWidgets.QWidget(dock)
    layout = QtWidgets.QVBoxLayout(body)
    text = QtWidgets.QPlainTextEdit(body)
    text.setObjectName('P24Text')
    layout.addWidget(text)

    def button(name, slot):
        widget = QtWidgets.QPushButton(name, body)
        widget.setObjectName(name)
        widget.clicked.connect(slot)
        layout.addWidget(widget)

    def select_sketch():  # like Select Sketch: a QInputDialog deleted when it closes (A4-sketchdraft-001)
        dialog = QtWidgets.QInputDialog(main)
        dialog.setWindowTitle('Select Sketch')
        dialog.setLabelText('Sketch')
        dialog.setComboBoxItems(['SketchA', 'SketchB'])
        dialog.setComboBoxEditable(False)
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(lambda result: FIX.__setitem__('picked', (dialog.textValue(), result)))
        QtCore.QTimer.singleShot(25000, dialog, dialog.reject)  # never left open if the tools cannot close it
        dialog.exec()

    def save_as():  # like the Save As file name field: a line edit with a completer list (T7b)
        dialog = QtWidgets.QDialog(main)
        dialog.setWindowTitle('Save As (completer)')
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        lay = QtWidgets.QVBoxLayout(dialog)
        line = QtWidgets.QLineEdit(dialog)
        line.setObjectName('P24CompleterLine')
        line.setCompleter(QtWidgets.QCompleter(['alpha.FCStd', 'alpine.FCStd'], line))
        lay.addWidget(line)
        for label, slot in (('&Open', dialog.accept), ('Cancel', dialog.reject)):
            widget = QtWidgets.QPushButton(label, dialog)
            widget.clicked.connect(slot)
            lay.addWidget(widget)
        dialog.finished.connect(lambda result: FIX.__setitem__('completer', (result, line.text())))
        QtCore.QTimer.singleShot(25000, dialog, dialog.reject)
        dialog.exec()

    def native():  # what QDialog does for a native dialog: a hidden modal QDialog (WA_DontShowOnScreen)
        dialog = QtWidgets.QDialog(main)
        dialog.setWindowTitle('Save As (native)')
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen)
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(lambda result: FIX.__setitem__('native', result))
        QtCore.QTimer.singleShot(12000, dialog, dialog.reject)
        dialog.exec()

    button('P24SelectSketch', select_sketch)
    button('P24SaveAs', save_as)
    button('P24Native', native)

    # P24-W1D-003: a panel field whose Return commits only when it is the application's focus in the active
    # window, the condition FoamCAD's Enter filter (toolmode, QApplication.focusWidget()) and window shortcuts
    # route on (a QShortcut on the field never fires live: FoamCAD's key dispatch takes Return first, control
    # in round3 after3), and a combo
    class Field(QtWidgets.QLineEdit):
        def keyPressEvent(self, event):
            if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
                app = QtWidgets.QApplication
                FIX['returns' if app.focusWidget() is self and app.activeWindow() is self.window()
                    else 'lost'] += 1
            super().keyPressEvent(event)
    field = Field(body)
    field.setObjectName('P24Field')
    layout.addWidget(field)
    FIX['returns'] = FIX['lost'] = 0  # lost: a Return that reached the field but would not commit
    combo = QtWidgets.QComboBox(body)
    combo.setObjectName('P24Combo')
    combo.addItems(['Auto', 'None (leave open)'])
    layout.addWidget(combo)

    class Thief(QtWidgets.QWidget):
        """Another top-level window in front, taking the activation back *steals* times (-1: always)."""
        steals = 0

        def steal(self):
            if self.isVisible():
                QtWidgets.QApplication.setActiveWindow(self)

        def event(self, event):
            if event.type() == QtCore.QEvent.Type.WindowDeactivate and self.steals != 0:
                self.steals -= 1
                QtCore.QTimer.singleShot(0, self.steal)
            return super().event(event)
    thief = Thief()
    thief.setObjectName('P24Thief')
    thief.setWindowTitle('P24 other window')
    thief.resize(240, 120)
    FIX['thief'] = thief
    dock.setWidget(body)
    main.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
    dock.show()
    dock.raise_()
    FIX['dock'] = dock


def magenta_share(path):
    """The share of sampled pixels of a PNG that are the splash fixture's magenta."""
    from PySide6 import QtGui
    image = QtGui.QImage(str(path))
    hits = total = 0
    for y in range(0, image.height(), 4):
        for x in range(0, image.width(), 4):
            colour = image.pixelColor(x, y)
            total += 1
            hits += colour.red() > 240 and colour.green() < 15 and colour.blue() > 240
    return hits / max(total, 1)


def no_dialog(client, seconds=30):
    """Wait (on the scenario thread) until no dialog is open; True when none is."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not client.tool('ui_state')[0].get('dialogs'):
            return True
        time.sleep(0.3)
    return False


def hardening(client, folder, name):
    """PLAN-024 0-C: one case per input-tool row (BUG-2917..2925). While a fixture dialog is open run()'s loop
    is held by its exec(), so only the MCP client is used until it closes (on_gui would wait)."""
    import FoamGui
    on_gui(make_fixtures)

    # BUG-2921: item= picks the session document's row; the mirror document (opened first) has an InputBox too
    on_gui(FoamGui.Selection.clearSelection)

    def tree_selected():
        return on_gui(lambda: [i.text(0) for t in QtWidgets.QApplication.instance().allWidgets()
                               if t.metaObject().className() == 'Gui::TreeWidget' and t.isVisible()
                               for i in t.selectedItems()])
    # the tree follows a cleared selection on a later timer turn; a click on a row it still shows selected
    # changes nothing and the late sync then clears it (seen live under load): wait, bounded, for the tree
    end, stale = time.monotonic() + 2.0, tree_selected()
    still = stale
    while still and time.monotonic() < end:
        time.sleep(0.1)
        still = tree_selected()
    for tree in ('Model', 'FoamCADStructure'):
        value, error = client.tool('input_pointer', action='click', widget=tree, item='InputBox')
        if not (error and value.get('code') == 'MISSING_REFERENCE'):
            break
    def selected():
        return on_gui(lambda: [(s.DocumentName, s.ObjectName) for s in FoamGui.Selection.getSelectionEx('*')])
    # the tree hands its selection to the document selection on a later event-loop turn; under load (three
    # sessions at once) that turn can come after the click returns: poll, bounded
    end, polls = time.monotonic() + 2.0, 1
    picked = selected()
    while not picked and time.monotonic() < end:
        time.sleep(0.1)
        picked, polls = selected(), polls + 1
    check(not error and picked == [(name, 'InputBox')],
          'BUG-2921: item=InputBox in %s selects the session document\'s row, not %s\'s (%s after %d reads; '
          'tree rows selected after the clear %s, at the click %s; %s)'
          % (tree, MIRROR, picked, polls, stale, still, short(value)))
    on_gui(FoamGui.Selection.clearSelection)

    # BUG-2922: view_capture target=window keeps the GUI's active document and window
    def activate(document):
        area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        label = App.getDocument(document).Label
        for sub in area.subWindowList():
            if sub.windowTitle().startswith(label + ' :'):
                area.setActiveSubWindow(sub)
        FoamGui.setActiveDocument(document)
        App.setActiveDocument(document)

    def active():
        area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        current = area.currentSubWindow()
        return (App.ActiveDocument.Name if App.ActiveDocument else None,
                FoamGui.ActiveDocument.Document.Name if FoamGui.ActiveDocument else None,
                current.windowTitle() if current is not None else None)

    on_gui(lambda: activate(MIRROR))
    before = on_gui(active)
    shot = folder / 'capture_window.png'
    value, error = client.tool('view_capture', target='window', path=str(shot))
    after = on_gui(active)
    check(not error and before[:2] == (MIRROR, MIRROR) and after == before,
          'BUG-2922: view_capture target=window keeps the active document and window (%s -> %s; %s)'
          % (before, after, short(value)))
    on_gui(lambda: activate(name))

    # BUG-2925: a splash over the window is not painted into a window screenshot
    def splash():
        from PySide6 import QtGui
        pixmap = QtGui.QPixmap(320, 200)
        pixmap.fill(QtGui.QColor(255, 0, 255))
        screen = QtWidgets.QSplashScreen(pixmap)
        main = FoamGui.getMainWindow()
        screen.move(main.geometry().center() - screen.rect().center())
        screen.show()
        QtWidgets.QApplication.processEvents()
        FIX['splash'] = screen
    on_gui(splash)
    shot = folder / 'window_with_splash.png'
    value, error = client.tool('ui_state', screenshot=str(shot))
    on_gui(lambda: (FIX['splash'].close(), FIX['splash'].deleteLater()))
    share = on_gui(lambda: magenta_share(shot)) if shot.exists() else None
    check(not error and share is not None and share < 0.001,
          'BUG-2925: the window screenshot does not show the splash (magenta share %s; %s)' % (share, short(value)))

    # BUG-2924: a click on the Spreadsheet grid takes the focus from the edited cell field
    def sheet():
        document = App.getDocument(name)
        table = document.addObject('Spreadsheet::Sheet', 'P24Sheet')
        table.set('A1', '12')
        document.recompute()
        table.ViewObject.doubleClicked()
        QtWidgets.QApplication.processEvents()
    on_gui(sheet)
    # a cell first: the cell field is disabled until a cell is current. The precondition (the cell field holds
    # the focus) is retried, bounded, and recorded: under load (three sessions) one try left it on the sheet
    attempts = []
    for attempt in range(4):
        value, error = client.tool('input_pointer', action='click', widget='cells', point=[100, 45], wait_ms=400)
        value, error = client.tool('input_pointer', action='click', widget='cellContent', wait_ms=400)
        time.sleep(0.2 * attempt)
        field = client.tool('ui_state')[0].get('focus') or {}
        attempts.append(field.get('objectName'))
        if field.get('objectName') == 'cellContent':
            break
    value, error2 = client.tool('input_pointer', action='click', widget='cells', point=[100, 45], wait_ms=400)
    grid = client.tool('ui_state')[0].get('focus') or {}

    def scene_state():  # what Qt holds after the grid click, for a failure under load
        app = QtWidgets.QApplication.instance()
        views = [v for v in app.allWidgets() if v.metaObject().className() == 'ZoomableView' and v.isVisible()]
        return [{'view_focus': v.hasFocus(), 'scene_active': v.scene().isActive(),
                 'focus_item': v.scene().focusItem() is not None,
                 'app_focus': app.focusWidget().metaObject().className() if app.focusWidget() else None,
                 'active_window': app.activeWindow().objectName() if app.activeWindow() else None} for v in views]
    state = on_gui(scene_state)
    check(not error and not error2 and field.get('objectName') == 'cellContent' and grid.get('objectName') == 'cells',
          'BUG-2924: a grid click after the cell field moves the focus to the sheet (%s -> %s; cell field '
          'attempts %s; Qt %s; %s)' % (field, grid, attempts, state, short(value)))
    on_gui(lambda: [sub.close() for sub in FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).subWindowList()
                    if 'P24Sheet' in sub.windowTitle()])
    on_gui(lambda: activate(name))

    # BUG-2918 / BUG-2920: a click that opens a modal QInputDialog leaves it drivable; OK closes it and the
    # dialog, deleted on close, does not break the next calls
    FIX.pop('picked', None)
    # a button clicks on its release only while still down; another window taking the foreground between press
    # and release (three sessions at once, live-final-3) lifts it, as for a person. Retried, bounded, recorded.
    attempts = []
    for _attempt in range(4):
        opened, error = client.tool('input_pointer', action='click', widget='P24SelectSketch', wait_ms=600)
        attempts.append(opened.get('modal'))
        if error or opened.get('modal') == 'Select Sketch' or client.tool('ui_state')[0].get('dialogs'):
            break
    keys, keys_error = client.tool('input_keys', keys=['Down'])
    ok, ok_error = client.tool('input_pointer', action='click', item='OK', wait_ms=600)
    closed = no_dialog(client)
    picked = on_gui(lambda: FIX.get('picked'))
    later, later_error = client.tool('ui_state')
    check(not error and opened.get('modal') == 'Select Sketch' and not keys_error and not ok_error and closed
          and picked is not None and picked[1] == 1 and not later_error,
          'BUG-2918/2920: Select Sketch opened by a click takes Down and OK and closes (picked %s; click attempts '
          '%s; click %s; keys %s; OK %s; after %s)'
          % (picked, attempts, short(opened), short(keys), short(ok), short(later)[:120]))

    # BUG-2919: item='Open' finds the dialog's button while the completer list is open
    FIX.pop('completer', None)
    opened, error = client.tool('input_pointer', action='click', widget='P24SaveAs', wait_ms=600)
    line, line_error = client.tool('input_pointer', action='click', widget='P24CompleterLine')
    # a Qt popup closes when another window takes the foreground (diag7; three sessions at once): type until the
    # list is open, bounded, and record the attempts. The click's closed_popups shows it was still open then.
    attempts = []
    for attempt in range(6):
        if attempt:
            client.tool('input_keys', keys=['Ctrl+A'])
            client.tool('input_keys', keys=['Backspace'])
            time.sleep(0.2)
        typed, typed_error = client.tool('input_keys', text='al')
        popup = typed.get('popup') if not typed_error else None
        attempts.append(bool(popup))
        if popup:
            break
    value, error2 = client.tool('input_pointer', action='click', item='Open', wait_ms=600)
    closed = no_dialog(client)
    result = on_gui(lambda: FIX.get('completer'))
    if len(attempts) > 1:
        print('[INFO] observation: BUG-2919 completer list open per typing attempt: %s' % attempts, flush=True)
    check(not error and not line_error and not typed_error and popup and not error2 and closed
          and result == (1, 'al'),
          'BUG-2919: with the completer list open (%s; attempts %s; closed at the click %s), item=Open accepts the '
          'dialog (%s; click %s; line %s)' % (short(popup)[:120], attempts, (value or {}).get('closed_popups'),
                                              result, short(value), short(line)[:120]))

    # BUG-2923: a native dialog is reported as such, not typed into
    FIX.pop('native', None)
    opened, error = client.tool('input_pointer', action='click', widget='P24Native', wait_ms=600)
    value, keys_error = client.tool('input_keys', text='x')
    dialogs = client.tool('ui_state')[0].get('dialogs') or []
    closed = no_dialog(client)
    check(not error and keys_error and (value.get('details') or {}).get('reason') == 'native_dialog'
          and any(d.get('native') for d in dialogs) and closed,
          'BUG-2923: input_keys into a native dialog is refused as native_dialog and ui_state marks it (%s; %s)'
          % (short(value), short(dialogs)[:160]))

    # BUG-2917 (and P24-W0C-001): line breaks, a tab and non-ASCII characters in text= are typed (last: on the
    # baseline this aborts FoamCAD)
    client.tool('input_pointer', action='click', widget='P24Text')
    wanted = 'line1\nline2\tend \u00e9\u20ac'
    value, error = client.tool('input_keys', text=wanted)
    got = on_gui(lambda: FIX['dock'].findChild(QtWidgets.QPlainTextEdit, 'P24Text').toPlainText())
    check(not error and got == wanted, 'BUG-2917: input_keys typed %r as %r (%s)' % (wanted, got, short(value)))

    stolen(client)
    on_gui(lambda: (FIX['dock'].close(), FIX['dock'].deleteLater()))


def stolen(client):
    """P24-W1D-003: another window in front that takes the activation back a few times (W1 C/D d-after3..5: a
    lost Return commit, a lost combo click), then one that never gives it up."""
    from PySide6 import QtCore

    def in_front(steals):
        def put():
            thief = FIX['thief']
            thief.steals = 0
            FIX['dock'].findChild(QtWidgets.QLineEdit, 'P24Field').setFocus()
            thief.show()
            QtWidgets.QApplication.setActiveWindow(thief)
            QtWidgets.QApplication.processEvents()
            thief.steals = steals
            active = QtWidgets.QApplication.activeWindow()
            return active.objectName() if active is not None else None
        return on_gui(put)

    def away():
        thief = FIX['thief']
        thief.steals = 0
        thief.hide()

    try:
        # control: the fixture commits on Return with FoamCAD in front
        on_gui(lambda: FIX['dock'].findChild(QtWidgets.QLineEdit, 'P24Field').setFocus())
        before = on_gui(lambda: (FIX['returns'], FIX['lost']))
        value, error = client.tool('input_keys', widget='P24Field', keys=['Return'])
        after = on_gui(lambda: (FIX['returns'], FIX['lost']))
        check(not error and after[0] - before[0] == 1,
              'P24-W1D-003 control: with FoamCAD in front, Return to the panel field commits once (commits %d, '
              'lost %d; %s)' % (after[0] - before[0], after[1] - before[1], short(value)))

        # a Return to a panel field
        front = in_front(3)
        before = on_gui(lambda: FIX['returns'])
        value, error = client.tool('input_keys', widget='P24Field', keys=['Return'])
        returns = on_gui(lambda: FIX['returns']) - before
        check(front == 'P24Thief' and not error and value.get('completed') and returns == 1,
              'P24-W1D-003: with another window in front, Return to a panel field commits once (front %s; '
              'commits %d; %s)' % (front, returns, short(value)))

        # a click on a combo opens its list
        front = in_front(3)
        value, error = client.tool('input_pointer', action='click', widget='P24Combo')
        popup = (value or {}).get('popup') or {}
        check(front == 'P24Thief' and not error and value.get('completed') and popup.get('class') == 'QComboBoxPrivateContainer',
              'P24-W1D-003: with another window in front, a click on a combo opens its list (front %s; %s)'
              % (front, short(value)))
        client.tool('input_keys', keys=['Escape'])

        # a window that never gives the activation back: keys arrive in the same call that takes it (BUG-3267); a
        # click waits for a settled activation: a retryable error before its first mouse event
        front = in_front(-1)
        before = on_gui(lambda: FIX['returns'])
        value, error = client.tool('input_keys', widget='P24Field', keys=['Return'])
        returns = on_gui(lambda: FIX['returns']) - before
        check(front == 'P24Thief' and not error and returns == 1,
              'BUG-3267: with a window that always takes the activation back, Return to a panel field still commits '
              'once (commits %d; %s)' % (returns, short(value)))
        front = in_front(-1)
        value, error = client.tool('input_pointer', action='click', widget='P24Combo')
        opened = on_gui(lambda: FIX['dock'].findChild(QtWidgets.QComboBox, 'P24Combo').view().isVisible())
        details = (value or {}).get('details') or {}
        check(front == 'P24Thief' and error and value.get('retryable') is True
              and details.get('reason') == 'window_not_active' and details.get('step') == 'move' and not opened,
              'P24-W1D-003: when the window cannot be made active a click fails retryable and delivers nothing '
              '(list open %s; %s)' % (opened, short(value)))
    finally:
        on_gui(away)
        on_gui(lambda: QtCore.QTimer.singleShot(0, lambda: QtWidgets.QApplication.setActiveWindow(FIX['dock'].window())))


#: One call of each tool, for the refusal checks.
EACH = [('input_pointer', {'action': 'click', 'point': [10, 10]}), ('input_keys', {'keys': ['Escape']}),
        ('input_probe', {'point': [10, 10]}), ('ui_state', {})]


def scenario(folder):
    from foamcad.agent.codec import encode
    from foamcad.facade import Quantity
    client = Client(folder, 'on', opt_in=True)
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    try:
        created, error = client.tool('document_create', name='LiveInput', pid=os.getpid())
        check(not error and created.get('session_id'), 'document_create returns a live session (%s)' % short(created))
        name = created['document']
        session_id = created['session_id']
        client.tool('session_attach', session_id=session_id)
        caps = client.tool('capabilities')[0].get('input_tools', {})
        check(caps.get('enabled') is True and caps.get('server') and caps.get('window'),
              'capabilities: input tools enabled in server and window (%s)' % short(caps))

        revision = client.tool('session_status')[0]['revision']
        value, error = client.tool('session_execute', operation_id='CAD.PRIMITIVE.CREATE', expected_revision=revision,
                                   params=encode({'kind': 'box', 'name': 'InputBox', 'length': mm(40),
                                                  'width': mm(20), 'height': mm(10)}))
        check(not error and value.get('ok'), 'CAD.PRIMITIVE.CREATE commits (%s)' % short(value))
        client.tool('view_set', camera='iso', fit='all')

        def box():
            return App.getDocument(name).getObject('InputBox')

        top, centre = on_gui(lambda: next((i, list(f.CenterOfMass)) for i, f in enumerate(box().Shape.Faces, 1)
                                          if f.normalAt(0, 0).z > 0.9))
        face = 'Face%d' % top

        def selection():
            import FoamGui
            return on_gui(lambda: [(s.ObjectName, list(s.SubElementNames))
                                   for s in FoamGui.Selection.getSelectionEx('*')])

        def clear():
            import FoamGui
            on_gui(FoamGui.Selection.clearSelection)

        # 1. probe and click on the top face (a model point projected to the view)
        probe, error = client.tool('input_probe', point=centre)
        hit = (probe.get('view') or {}).get('hit') or {}
        check(not error and hit.get('object') == 'InputBox' and hit.get('sub_element') == face,
              'input_probe names %s under the top face centre (%s)' % (face, short(probe)))
        clear()
        value, error = client.tool('input_pointer', action='click', point=centre)
        check(not error and value.get('completed'), 'input_pointer click completes (%s)' % short(value))
        check(('InputBox', [face]) in selection(), 'the click selected InputBox.%s (%s)' % (face, selection()))
        client.tool('ui_state', screenshot=str(folder / 'face_click.png'))
        clear()

        # 2. a middle-button drag rotates (FoamCAD's Blender navigation), the wheel zooms
        state = client.tool('ui_state')[0]
        view = state.get('view') or {}
        width, height = view.get('width', 400), view.get('height', 300)
        before = view.get('orientation')
        value, error = client.tool('input_pointer', action='drag', button='middle', steps=12,
                                   path=[[width / 2 - 80, height / 2], [width / 2 + 80, height / 2 + 30]])
        after = (client.tool('ui_state')[0].get('view') or {}).get('orientation')
        check(not error and value.get('completed') and before and after and before != after,
              'a middle drag rotates the camera (%s -> %s; %s)' % (before, after, short(value)))
        zoom0 = (client.tool('ui_state')[0].get('view') or {}).get('height_or_focal')
        value, error = client.tool('input_pointer', action='scroll', point=[width / 2, height / 2], delta=3)
        zoom1 = (client.tool('ui_state')[0].get('view') or {}).get('height_or_focal')
        check(not error and value.get('completed') and zoom0 and zoom1 and zoom0 != zoom1,
              'the wheel zooms (%s -> %s; %s)' % (zoom0, zoom1, short(value)))
        client.tool('view_set', camera='iso', fit='all')

        # 3. Pull from the ribbon, pick the top face, type into Distance, Esc cancels
        undo0 = on_gui(lambda: App.getDocument(name).UndoCount)
        z0 = on_gui(lambda: box().Shape.BoundBox.ZMax)
        value, error = client.tool('input_pointer', action='click', widget='FoamCADRibbon_FoamCAD_Pull')
        check(not error, 'input_pointer clicks the ribbon Pull button (%s)' % short(value))
        value, error = client.tool('input_pointer', action='click', point=centre)
        state = client.tool('ui_state')[0]
        panel = state.get('panel') or {}
        fields = panel.get('fields') or []
        distance = next((f for f in fields if f.get('field') == 'distance'), None)
        check(state.get('active_tool', {}).get('options_tool') and distance is not None,
              'ui_state lists the Pull panel fields (%s; %d fields: %s)'
              % (state.get('active_tool'), len(fields), [f.get('field') or f.get('label') for f in fields][:12]))
        if distance is not None:
            x, y, w, h = distance['rect']
            client.tool('input_pointer', action='click', widget=panel['objectName'], point=[x + w / 2, y + h / 2])
            value, error = client.tool('input_keys', keys=['Ctrl+A'])
            value, error = client.tool('input_keys', text='7')
            state = client.tool('ui_state')[0]
            typed = next((f for f in (state.get('panel') or {}).get('fields', []) if f.get('field') == 'distance'),
                         {})
            check(not error and str(typed.get('value', '')).strip().startswith('7'),
                  'input_keys typed 7 into the Distance field (%s; %s)' % (typed.get('value'), short(value)))
        # BUG-3219, D9 cell C10 (INTERACTION-CONTRACT.md): Esc closes the tool in one press with 0 undo steps; the
        # typed value is part of what it discards. (PLAN-021 2B.3's one-layer-per-press Esc is superseded.)
        # Up to 4 presses are still sent and recorded, so a regression shows how many it took.
        layers = []
        for _press in range(4):
            value, error = client.tool('input_keys', keys=['Escape'])
            state = client.tool('ui_state')[0]
            tool = state['active_tool']
            field = next((f for f in (state.get('panel') or {}).get('fields', []) if f.get('field') == 'distance'),
                         {})
            layers.append({'error': bool(error), 'armed': (tool.get('armed') or {}).get('tool_id'),
                           'options_tool': tool.get('options_tool'), 'distance': field.get('value')})
            if not tool.get('armed') and not tool.get('options_tool'):
                break
        print('[INFO] observation: Esc presses in the Pull form, state after each: %s' % json.dumps(layers),
              flush=True)
        first = layers[0]
        check(not first['error'] and not first['armed'] and not first['options_tool'],
              'the first Esc closes Pull with the typed Distance discarded (D9 C10: one press): %s' % first)
        check(not any(layer['error'] for layer in layers) and not layers[-1]['armed']
              and not layers[-1]['options_tool'] and len(layers) == 1,
              'Esc cancels Pull after %d press(es) (%s)' % (len(layers), layers[-1]))
        check(on_gui(lambda: App.getDocument(name).UndoCount) == undo0
              and abs(on_gui(lambda: box().Shape.BoundBox.ZMax) - z0) < 1e-6,
              'the cancelled Pull left the model and the undo history alone')

        # 4. right click on the model tree row opens its context menu; ui_state lists it; an entry is clicked;
        # Esc closes it. A Qt popup closes when another window takes the foreground (diag7: the person's browser,
        # another session's window; real clicks no longer reach a menu the tools opened); the menu is then
        # opened again. A short wait_ms keeps the right click from waiting on the menu's exec().
        # on_gui waits for this script's own loop, which an open menu's exec() holds: read before the menu opens
        visible = on_gui(lambda: box().ViewObject.Visibility)
        for tree in ('Model', 'FoamCADStructure'):  # the native tree dock, else FoamCAD's Structure dock
            value, error = client.tool('input_pointer', action='click', button='right', widget=tree, item='InputBox',
                                       wait_ms=300)
            if not (error and value.get('code') == 'MISSING_REFERENCE'):
                break
        print('tree target: %s' % tree, flush=True)

        def wait_out(attempt):
            """BUG-3219 (W6-C bug3219_r2): another session's window held the foreground through every quick
            reopening (18 menus closed, 3 rows failed). Wait longer before each new try (1, 2, ... 6 s; about 45 s in
            all), as a person waits for the other window to settle, instead of giving up within seconds."""
            if attempt:
                time.sleep(min(attempt, 6))

        def open_menu(first=False):
            for attempt in range(10):
                wait_out(attempt)
                if attempt or not first:
                    client.tool('input_pointer', action='click', button='right', widget=tree, item='InputBox',
                                wait_ms=300)
                menus = client.tool('ui_state')[0].get('menus') or []
                if menus:
                    return menus
                print('[INFO] observation: the context menu closed before it was read (another window took the '
                      'foreground); opening it again', flush=True)
            return []

        menus = open_menu(first=True)
        entries = [e['text'] for m in menus for e in m.get('entries', [])]
        check(not error and entries,
              'a right click on the tree row opens a context menu and ui_state lists %d entries (%s; %s)'
              % (len(entries), entries[:10], short(value)))
        if menus:
            client.tool('ui_state', screenshot=str(folder / 'context_menu.png'))

        for _attempt in range(10):
            value, error = client.tool('input_pointer', action='click', item='Toggle Visibility')
            if not (error and value.get('code') == 'MISSING_REFERENCE') and value.get('triggered') is not False:
                break
            print('[INFO] observation: the context menu closed before or during the entry click (%s); opening it '
                  'again' % ('MISSING_REFERENCE' if error else 'triggered: false'), flush=True)
            if not open_menu():
                break
        after = on_gui(lambda: box().ViewObject.Visibility)
        check(not error and value.get('completed') and value.get('triggered') and after != visible
              and not client.tool('ui_state')[0].get('menus'),
              'input_pointer item="Toggle Visibility" clicks the menu entry: InputBox visibility %s -> %s (%s)'
              % (visible, after, short(value)))
        on_gui(lambda: setattr(box().ViewObject, 'Visibility', visible))
        reopened = bool(open_menu())
        client.tool('input_keys', keys=['Escape'])
        check(reopened and not client.tool('ui_state')[0].get('menus'),
              'the menu opens again and Esc closes it (open before Esc: %s)' % reopened)

        # 5. screenshot of the whole window
        shot = folder / 'window.png'
        value, error = client.tool('ui_state', screenshot=str(shot))
        check(not error and shot.exists() and shot.stat().st_size > 1000,
              'ui_state writes a window screenshot (%s)' % short(value.get('screenshot')))

        # 6. a target where a person decides is refused
        for tool, args in (('input_pointer', {'action': 'click', 'widget': 'FoamCADAgentProposals'}),
                           ('input_keys', {'keys': ['Enter'], 'widget': 'FoamCADAgentProposals'})):
            value, error = client.tool(tool, **args)
            check(refused(value, error, 'blocked_target'),
                  '%s at the Agent Proposals panel is refused (%s)' % (tool, short(value)))

        # 7. every call was an INPUT session event; none moved the revision
        def events():
            from Gui import agent_session
            return on_gui(lambda: [e for e in agent_session._LIVE[name].service.get_events()
                                   if e['event_type'] == 'INPUT'])
        check(len(events()) >= 15, '%d INPUT session events recorded' % len(events()))

        # PLAN-024 0-C: BUG-2917..2925
        hardening(client, folder, name)

        # 8. opt-in off in the window: everything refused
        from Gui import agent_session
        on_gui(lambda: setattr(agent_session._LIVE[name].service, 'input_enabled', False))
        for tool, args in EACH:
            value, error = client.tool(tool, **args)
            check(refused(value, error, 'input_disabled'),
                  'window opt-in off: %s is refused (%s)' % (tool, short(value)))
        on_gui(lambda: setattr(agent_session._LIVE[name].service, 'input_enabled', True))
        client.tool('session_detach')
    finally:
        client.close()

    # 9. a server started without the opt-in refuses everything, even attached to an enabled window
    plain = Client(folder, 'off', opt_in=False)
    try:
        plain.tool('session_attach', session_id=session_id)
        caps = plain.tool('capabilities')[0].get('input_tools', {})
        check(caps.get('enabled') is False and caps.get('server') is False,
              'server opt-in off: capabilities say input is off (%s)' % short(caps))
        for tool, args in EACH:
            value, error = plain.tool(tool, **args)
            check(refused(value, error, 'input_disabled') and 'MCP server' in json.dumps(value),
                  'server opt-in off: %s is refused (%s)' % (tool, short(value)))
        plain.tool('session_detach')
    finally:
        plain.close()


def run():
    import FoamGui as Gui
    from Gui import agent_session
    from Gui.input_tools import pump
    previous = os.environ.get(ENV)
    os.environ[ENV] = '1'  # read when the document's session starts
    Gui.activateWorkbench('FoamCADModel')
    import Part  # noqa: F401 - Part::Box for the mirror document
    # BUG-2921: a document opened first with an object of the same name as the session document's box
    mirror = App.newDocument(MIRROR)
    mirror.addObject('Part::Box', 'InputBox')
    mirror.recompute()
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    # FOAMCAD_INPUT_CHECK_DIR: keep the screenshots and transcripts there (one new subfolder per run)
    folder = Path(tempfile.mkdtemp(prefix='input-tools-', dir=os.environ.get('FOAMCAD_INPUT_CHECK_DIR') or None))
    print('FOLDER: ' + str(folder), flush=True)
    FOLDER.append(folder)
    errors = []
    worker = threading.Thread(target=lambda: _guard(errors, scenario, folder), daemon=True)
    worker.start()
    deadline = time.monotonic() + 800
    try:
        while worker.is_alive() and time.monotonic() < deadline:
            try:
                callback, done = jobs.get_nowait()
                try:
                    done.put((True, callback()))
                except Exception as exc:
                    done.put((False, exc))
            except queue.Empty:
                pass
            pump(20)  # P24-W1B-001: qWait kept the GIL while a C++ nested loop ran in it
    finally:
        if previous is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = previous
    check(not worker.is_alive(), 'the scenario finished within 800 s')
    for error in errors:
        check(False, 'the scenario raised %r' % error)
    for leftover in [d for d in App.listDocuments() if d.startswith('LiveInput')]:  # the mirror too
        App.closeDocument(leftover)
    (folder / 'results.json').write_text(json.dumps({'passed': passed[0], 'failed': len(failed), 'checks': records},
                                                    indent=1), encoding='utf-8')
    print('SUMMARY: %d passed, %d failed' % (passed[0], len(failed)), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


def _guard(errors, function, *args):
    try:
        function(*args)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        errors.append(exc)


run()
