# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1570: ribbon Export / Done followed by a real Ctrl+Z.

Setup is an API-created box and facade move. Export and undo use QTest input;
only the OS file chooser returns an injected path. Read-back is in-process.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
from pathlib import Path
import sys
import tempfile
import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets
sys.path.insert(0, str(Path(__file__).resolve().parent))
import w4_n9_22_lib as L
from Gui import commands
from foamcad.facade import Quantity

passed = failed = 0
def check(label, ok):
    global passed, failed
    passed += int(bool(ok))
    failed += int(not ok)
    print('[%s] %s' % ('PASS' if ok else 'FAIL', label), flush=True)

root = Path(os.environ.get('FOAMCAD_EXPORT_UNDO_GUI_OUT', tempfile.mkdtemp(prefix='export-undo-gui-')))
root.mkdir(parents=True, exist_ok=True)
path = root / 'gui-export.step'
doc = App.newDocument('ExportUndoGui')
doc.UndoMode = 1
obj = doc.addObject('Part::Feature', 'Box')
obj.Shape = Part.makeBox(7, 8, 9)
doc.recompute()
Gui.activeDocument().activeView().fitAll()
old_save = QtWidgets.QFileDialog.getSaveFileName
# BUG-4915: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never
# calls the static QFileDialog function replaced below (as BUG-4901). It is read at each dialog.
os.environ.pop("FOAMCAD_MCP_INPUT", None)
QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(path), ''))
try:
    session = commands.session(doc)
    result = _settled(commands.invoke('DIRECT.MOVE.BODY', base='Box',
                             position=[Quantity(3, 'mm'), Quantity(0, 'mm'), Quantity(0, 'mm')]))
    check('API fixture move commits at x=3', result.succeeded and abs(obj.Shape.BoundBox.XMin - 3) < 1e-8)
    head, undo = str(session.head), doc.UndoCount
    window = Gui.getMainWindow()
    window.raise_()
    window.activateWindow()
    button = L.ribbon_button('FoamCAD_Export')
    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, QtCore.QPoint(5, button.height() // 2))
    # BUG-4915: since PLAN-021 A6-23 Save in the file dialog writes at once; Export with Options... has the panel
    check('real ribbon click writes STEP and receipt', L.wait_for(lambda: path.is_file() and Path(str(path) + '.json').is_file(), 10))
    check('GUI export adds no invisible undo step', doc.UndoCount == undo)
    check('GUI export keeps the authoring revision', str(session.head) == head)
    check('Export opens no options panel', L.options_dock() is None)
    receipt = json.loads(Path(str(path) + '.json').read_text(encoding='utf-8'))
    check('GUI export receipt names the retained revision', receipt['revision'] == head)
    L.close_tool()
    window.setFocus()
    QtTest.QTest.keyClick(window, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
    check('one real Ctrl+Z after export reverses the move', L.wait_for(lambda: abs(obj.Shape.BoundBox.XMin) < 1e-8, 5))
    exported = Part.read(str(path))
    check('Ctrl+Z preserves the exchange file, volume and exported position', path.is_file()
          and abs(exported.Volume - 504) < 1e-6 and abs(exported.BoundBox.XMin - 3) < 1e-6)
finally:
    QtWidgets.QFileDialog.getSaveFileName = old_save
    App.closeDocument(doc.Name)
print('export undo GUI: %d pass / %d fail' % (passed, failed), flush=True)
if failed:
    raise RuntimeError('export undo GUI assertions failed')
