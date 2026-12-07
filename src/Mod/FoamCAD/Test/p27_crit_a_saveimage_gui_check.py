# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3911 replay: a view method that fails must raise in Python, not leave a stale native error.

``view.saveImage`` on a path QFile cannot open (here an existing folder named ``*.png``) throws
Base::FileException in SoFCOffscreenRenderer. Before the fix, View3DInventorPy's method handler rethrew it
as a C++ exception through the interpreter: this script never got the exception, Qt's notify() swallowed
it, and the next Python call (the application event filter's ``event.type()``) failed with SystemError
caused by ``RuntimeError: Unknown file exception happened`` (on b5cdb8ae99 the event-filter guard prints
"stale native error was cleared" instead of crashing). After the fix it raises (OSError since BUG-4011, RuntimeError before)
"Cannot open file '...' for writing." here and the script passes.

Run: python Distribution/gui_evidence.py --script Test/p27_crit_a_saveimage_gui_check.py
"""
import os
import sys
import tempfile

import FoamApp
import FoamGui

FoamApp.newDocument("CritA3911")
FoamGui.updateGui()
folder = os.path.join(tempfile.mkdtemp(prefix="crit-a-3911-"), "folder.png")
os.mkdir(folder)
view = FoamGui.ActiveDocument.ActiveView
try:
    from Gui.commands_views import ensure_safe_save_picture
    ensure_safe_save_picture()  # as the MCP capture does (BUG-1471)
except Exception as exc:  # noqa: BLE001 - the renderer choice is not under test
    print("ensure_safe_save_picture: %r" % (exc,))
message = None
try:
    view.saveImage(folder, 64, 64, "Current")
except (RuntimeError, OSError) as exc:  # OSError since BUG-4011 maps Base::FileException
    message = str(exc)
print("saveImage raised: %r" % (message,))
ok = message is not None and "Cannot open file" in message
print("[%s] BUG-3911 saveImage raises in Python" % ("PASS" if ok else "FAIL"))  # the harness counts [PASS]/[FAIL]
sys.exit(0 if ok else 1)
