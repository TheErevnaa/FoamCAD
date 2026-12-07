# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P8-WD (test only): a real GUI-thread block of ~7 s under gui_evidence.py.

Run: python Distribution/gui_evidence.py --script Test/p8_wd_hang_dump_gui_check.py

Expected: the product watchdog (Gui/stall_monitor.start_watchdog -> Gui/native_stacks.py --watch) writes exactly one
``hang-<pid>-<time>.dmp`` (+ ``.txt``) into the Diagnostics folder for this process, and shows NO message box in an
evidence run (``--quiet``). The block is a deliberate ``time.sleep`` on the GUI thread, which the product forbids.
"""
import ctypes
import os
import threading
import time


def main():
    import glob

    from Gui import stall_monitor

    results = []

    def check(label, ok, detail=""):
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
        results.append(ok)

    pid = os.getpid()
    diag = stall_monitor.diagnostics_dir()
    before = set(glob.glob(os.path.join(diag, "hang-%d-*.dmp" % pid)))
    shared = stall_monitor._SHARED
    check("watchdog watcher process is running", shared["proc"] is not None and shared["proc"].poll() is None,
          "beat=%s" % shared["beat"])
    check("the watcher was started by InitGui (start_watchdog), not by the evidence monitor", shared["owner"] is None)
    check("this is an evidence context", stall_monitor.evidence_context())
    check("opt-out env not set", stall_monitor.native_enabled())

    # a few seconds of normal beating first, so the episode starts from a healthy beat
    from PySide6 import QtTest
    QtTest.QTest.qWait(2500)

    seen_box = []
    stop = threading.Event()

    def look():
        user32 = ctypes.windll.user32
        while not stop.is_set():
            if user32.FindWindowW(None, "FoamCAD is not responding"):
                seen_box.append(time.time())
            time.sleep(0.2)

    thread = threading.Thread(target=look, daemon=True)
    thread.start()
    started = time.time()
    time.sleep(7.5)  # blocks the GUI thread: no event loop, no heartbeat
    print("blocked the GUI thread for %.1f s" % (time.time() - started), flush=True)
    QtTest.QTest.qWait(1500)
    deadline = time.time() + 15
    new = []
    while time.time() < deadline and not new:
        new = sorted(set(glob.glob(os.path.join(diag, "hang-%d-*.dmp" % pid))) - before)
        QtTest.QTest.qWait(300)
    stop.set()
    check("exactly one hang dump appeared for this pid", len(new) == 1, str(new))
    if new:
        with open(new[0], "rb") as handle:
            head = handle.read(4)
        check("the dump is a minidump", head == b"MDMP", "size=%d bytes" % os.path.getsize(new[0]))
        stacks = new[0][:-4] + ".txt"
        text = open(stacks, encoding="utf-8").read() if os.path.isfile(stacks) else ""
        check("native stacks file written beside it", "native stacks of pid %d" % pid in text, stacks)
    check("no message box was shown (evidence run)", not seen_box, "seen %d times" % len(seen_box))
    check("GUI thread resumed", True)
    assert all(results), "hang dump check failed"


if __name__ in ("__main__", "p8_wd_hang_dump_gui_check"):
    main()
