# SPDX-License-Identifier: LGPL-2.1-or-later
"""Several FoamCAD windows for the lost-file checks of PLAN-038 (``two_tabs.Tab`` with a watchdog and [PASS]/[FAIL] rows).

    with p38_windows.Windows("NAME", seconds) as w:
        a = w.start("a")
        w.check(a.ask(CODE).get("x") == 1, "label")

A window, and the check itself, ends its own process when it runs too long; nothing here ends another one.
"""
import os
import shutil
import tempfile
import threading
import traceback
from pathlib import Path

import FoamApp as App
from PySide6 import QtTest, QtWidgets

import two_tabs

CRASH = "import os, threading\nthreading.Timer(0.5, lambda: os._exit(3)).start()\n"


def settle():
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(50)


def objects(path):
    """{name: length or None} of the objects in a saved file."""
    doc = App.openDocument(str(path), True)
    try:
        return {o.Name: round(o.Length.Value) if hasattr(o, "Length") else None for o in doc.Objects}
    finally:
        App.closeDocument(doc.Name)


class Windows:
    def __init__(self, title, seconds):
        self.title, self.seconds, self.tabs, self.failed, self.passed = title, seconds, [], [], 0
        self.work = Path(tempfile.mkdtemp(prefix="p38 windows "))
        self.watchdog = threading.Timer(seconds, lambda: (print("[FAIL] WATCHDOG", flush=True), os._exit(9)))
        self.watchdog.daemon = True

    def __enter__(self):
        self.watchdog.start()
        return self

    def check(self, ok, label):
        print("[%s] %s" % ("PASS" if ok else "FAIL", str(label).replace(str(self.work), "")), flush=True)
        if ok:
            self.passed += 1
        else:
            self.failed.append(label)
        return bool(ok)

    def start(self, name, files=(), **env):
        tab = two_tabs.Tab(self.work, name, files, settle=settle, env={"FOAMCAD_DISABLE_RECOVERY_PROMPT": "1", **env})
        self.tabs.append(tab)
        ready = tab.ready() and tab.wait(lambda: len(tab.ask(two_tabs.READY).get("files", ())) >= len(files), 60)
        self.check(ready, "window %s starts" % name)
        tab.ask("import os, threading\nw = threading.Timer(%d, lambda: os._exit(9))\nw.daemon = True\nw.start()\n"
                % self.seconds, 30)
        return tab

    def ask(self, tab, code, seconds=120):
        """What *code* put into ``out``; an error in it is a FAIL row."""
        said = tab.ask(code, seconds)
        if "error" in said:
            self.check(False, "window %s: %s" % (tab.name, said["error"][-900:]))
        return said

    def crash(self, tab):
        """The window ends itself without any clean-up."""
        tab.ask(CRASH, 30)
        self.check(tab.wait(lambda: not tab.alive(), 60), "window %s ends as in a crash" % tab.name)

    def __exit__(self, kind, value, trace):
        if kind is not None:
            traceback.print_exception(kind, value, trace)
            self.check(False, "the check ran to its end")
        running = [tab.name for tab in self.tabs if tab.close() is None]
        self.check(not running, "no window is left running %s" % running)
        self.watchdog.cancel()
        shutil.rmtree(self.work, ignore_errors=True)
        print("%s: %d pass, %d fail" % (self.title, self.passed, len(self.failed)), flush=True)
        return True
