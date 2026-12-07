# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1823 probe (H-8): run w4_n923_asm_gui_check with a ring of the last Qt events and optional gc off.

FOAMCAD_H8_PROBE is a comma list: ``ring`` keeps the last 80 events (type, receiver class/objectName) and
writes them with the traceback when processEvents raises; ``nogc`` disables the cyclic collector for the
session (a fault that goes away with it points at a finalizer running inside a Qt destructor).
Log: FOAMCAD_H8_LOG (default H-8/asm-probe.log).
"""
import collections
import gc
import os
import tempfile
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
LOG = os.environ.get("FOAMCAD_H8_LOG", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h8_asm_probe_gui_check-asm-probe.log"))
MODES = set(filter(None, os.environ.get("FOAMCAD_H8_PROBE", "ring").split(",")))


def _log(text):
    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write(text + "\n")


def _install():
    from PySide6 import QtCore, QtWidgets
    import w4_n923_common

    _log("probe modes=%s gc_enabled=%s" % (sorted(MODES), gc.isenabled()))
    if "nogc" in MODES:
        gc.disable()
    ring = collections.deque(maxlen=80)
    if "ring" in MODES:
        class Filter(QtCore.QObject):
            def eventFilter(self, obj, event):
                try:
                    ring.append("%s %s '%s'" % (int(event.type()), type(obj).__name__, obj.objectName()))
                except Exception:
                    ring.append("%s <gone>" % int(event.type()))
                return False

        app = QtWidgets.QApplication.instance()
        flt = Filter(app)
        app.installEventFilter(flt)
        globals()["_FILTER"] = flt
    original = w4_n923_common.Kit.pump

    def pump(self, ms=60):
        try:
            return original(self, ms)
        except BaseException as exc:
            _log("pump raised %s: %s" % (type(exc).__name__, exc))
            _log("".join(traceback.format_exc()))
            _log("last events (oldest first):\n  " + "\n  ".join(ring))
            raise

    w4_n923_common.Kit.pump = pump


_install()
globals()["__name__"] = "w4_n923_asm_gui_check"
exec(compile((HERE / "w4_n923_asm_gui_check.py").read_text(encoding="utf-8"), str(HERE / "w4_n923_asm_gui_check.py"), "exec"),
     globals())
