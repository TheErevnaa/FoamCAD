# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1750/1761 diagnostic helper: a Qt image-reader mutex canary (PLAN-015 W4 H-8).

The GUI evidence runner swaps ``sys.stdout`` for a buffer that is only written once a script ends, so
a hang loses every step label. ``install(path)`` therefore

* tees ``print`` output to ``path`` (flushed per line) so the last step reached survives a hang, and
* starts a daemon thread that every 0.5 s probes the two Qt image-factory entry points the BUG-1750
  hangs were blocked on (``QImageReader.supportedImageFormats`` and ``QImageReader(buffer).format``)
  from a short-lived worker thread. A probe that does not finish within 2 s means the factory mutex
  is locked and nobody is releasing it: the canary then logs ``LEAKED`` with the last printed step,
  so the first step after which the lock is gone is known.

Plain Python plus PySide6; no FoamCAD API; used by ``w4_h8_*_gui_check.py``.
"""
from __future__ import annotations

import builtins
import threading
import time

_STATE = {"last": "", "leaked_at": None}


def install(path: str, probe_s: float = 0.5, timeout_s: float = 2.0):
    from PySide6 import QtCore, QtGui

    log = open(path, "a", encoding="utf-8", buffering=1)
    t0 = time.time()

    def emit(text):
        log.write("%7.1f %s\n" % (time.time() - t0, text))
        log.flush()

    real_print = builtins.print

    def tee_print(*args, **kwargs):
        text = " ".join(str(a) for a in args)
        _STATE["last"] = text[:160]
        emit("STEP " + text[:200])
        return real_print(*args, **kwargs)

    builtins.print = tee_print

    # an in-memory PNG, made once on the GUI thread, so the probe needs no file
    image = QtGui.QImage(8, 8, QtGui.QImage.Format_RGB32)
    image.fill(0xFF336699)
    data = QtCore.QByteArray()
    buf = QtCore.QBuffer(data)
    buf.open(QtCore.QIODevice.WriteOnly)
    image.save(buf, "PNG")
    buf.close()
    raw = bytes(data)

    def probe_once(done):
        try:
            QtGui.QImageReader.supportedImageFormats()
            b = QtCore.QBuffer()
            b.setData(raw)
            b.open(QtCore.QIODevice.ReadOnly)
            QtGui.QImageReader(b).format()
        finally:
            done.set()

    def loop():
        emit("canary started")
        while True:
            time.sleep(probe_s)
            done = threading.Event()
            worker = threading.Thread(target=probe_once, args=(done,), daemon=True)
            worker.start()
            if not done.wait(timeout_s):
                if _STATE["leaked_at"] is None:
                    _STATE["leaked_at"] = time.time() - t0
                    emit("LEAKED: image-factory probe blocked > %.1f s; last step: %s" % (timeout_s, _STATE["last"]))
                done.wait(30)

    threading.Thread(target=loop, name="w4-h8-canary", daemon=True).start()
    return emit
