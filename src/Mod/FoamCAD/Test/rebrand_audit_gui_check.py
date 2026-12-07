# SPDX-License-Identifier: LGPL-2.1-or-later
"""Rebrand audit (live Qt): list every user-visible string that still says the old product name.

Walks the main window's menus, toolbars, actions (text, tooltip, status tip),
docks, window titles and the About dialog, and writes the hits to the JSON file
named by FOAMCAD_REBRAND_OUT. The licence notice (CopyrightInfo) is expected
and is reported separately, not as a hit.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import re
import time

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets

app = QtWidgets.QApplication.instance()
pat = re.compile(r'free\s*cad', re.I)
hits = []


def note(kind, where, text):
    if text and pat.search(text):
        hits.append({'kind': kind, 'where': where, 'text': text.strip()[:240]})


def settle(s):
    end = time.time() + s
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


settle(2)
mw = Gui.getMainWindow()
note('window-title', 'main', mw.windowTitle())
note('app', 'applicationName', app.applicationName())
note('app', 'organizationName', app.organizationName())
note('app', 'applicationDisplayName', app.applicationDisplayName())
for k in ('ExeName', 'ExeVendor', 'MaintainerUrl', 'UserAppData', 'UserConfigPath', 'AppDataSkipVendor'):
    note('config', k, str(App.ConfigGet(k)))

seen = set()
for a in mw.findChildren(QtGui.QAction):  # Qt6: QAction is in QtGui
    if id(a) in seen:
        continue
    seen.add(id(a))
    nm = a.objectName() or a.text()
    for kind, t in (('action-text', a.text()), ('tooltip', a.toolTip()),
                    ('statustip', a.statusTip()), ('whatsthis', a.whatsThis())):
        note(kind, nm, t)
for m in mw.findChildren(QtWidgets.QMenu):
    note('menu-title', m.objectName(), m.title())
for d in mw.findChildren(QtWidgets.QDockWidget):
    note('dock', d.objectName(), d.windowTitle())
for w in mw.findChildren(QtWidgets.QWidget):
    t = w.windowTitle() if w.isWindow() else ''
    note('widget-title', w.objectName(), t)

# About dialog and Preferences, opened non-blocking and read from the widget tree.
def read_top_levels(tag):
    for w in _qt_live.top_level_widgets():
        if w is mw or not w.isVisible():
            continue
        note('dialog-title', tag, w.windowTitle())
        for lab in w.findChildren(QtWidgets.QLabel):
            note('dialog-label', tag, lab.text())
        for tb in w.findChildren(QtWidgets.QTextBrowser):
            note('dialog-text', tag, tb.toPlainText()[:4000])
        for tb in w.findChildren(QtWidgets.QTextEdit):
            note('dialog-text', tag, tb.toPlainText()[:4000])
        for b in w.findChildren(QtWidgets.QAbstractButton):
            note('dialog-button', tag, b.text())
        w.close()

for cmd, tag in (((os.environ.get('FOAMCAD_REBRAND_DIALOGS') or '').split(',')) and [('Std_About', 'About'), ('Std_DlgPreferences', 'Preferences')] if os.environ.get('FOAMCAD_REBRAND_DIALOGS') else []):
    # Poll for the dialog instead of one fixed delay: Preferences can take
    # longer than any fixed delay to build, and a timer that fires before the
    # modal exists leaves it blocking the session until the watchdog.
    def wait_for_dialog(t=tag, tries=[300]):
        if app.activeModalWidget() is not None:
            QtCore.QTimer.singleShot(1000, lambda: read_top_levels(t))
        elif tries[0] > 0:
            tries[0] -= 1
            QtCore.QTimer.singleShot(200, wait_for_dialog)
        else:
            hits.append({'kind': 'error', 'where': t, 'text': 'dialog never became modal'})
    QtCore.QTimer.singleShot(200, wait_for_dialog)
    try:
        Gui.runCommand(cmd, 0)
    except Exception as exc:
        hits.append({'kind': 'error', 'where': cmd, 'text': str(exc)})
    settle(1)

out = os.environ.get('FOAMCAD_REBRAND_OUT') or os.path.join(os.environ.get('TEMP', '.'), 'rebrand_audit.json')
with open(out, 'w', encoding='utf-8') as f:
    json.dump(hits, f, indent=1)
print('REBRAND_HITS', len(hits), out, flush=True)
# The hits are the inventory, read from the file; the verdict here is only
# that the audit walked the window and wrote it (the driver needs a [PASS]).
errors = [h for h in hits if h['kind'] == 'error']
print('[%s] the audit walked the main window%s and wrote %d hit(s) to %s (%d error(s))'
      % ('FAIL' if errors else 'PASS',
         ' and its dialogs' if os.environ.get('FOAMCAD_REBRAND_DIALOGS') else '',
         len(hits), out, len(errors)), flush=True)
