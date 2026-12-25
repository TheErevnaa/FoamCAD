# SPDX-License-Identifier: LGPL-2.1-or-later
"""Start FoamCAD.exe as Erevnaa.AI starts a tab, and ask questions inside it (BUG-4907; used by ``*_gui_check.py``).

Every copy gets the same profile, session folder and temporary folder, all of them inside the check's own folder, and
the variables of its own tab. A small module given with ``-M`` runs the Python a check sends to it, on that copy's GUI
thread, so a check sees the window as it is. Closing is the window's own close; nothing here ends a process.
"""
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import FoamApp as App

_REMOTE = '''
import json, os, traceback
from pathlib import Path
from PySide6 import QtCore
FOLDER = Path(os.environ["TWO_TABS_FOLDER"])
BUSY = [False]

def look():
    if BUSY[0]:
        return
    for path in sorted(FOLDER.glob("*.ask.py")):
        BUSY[0] = True
        try:
            out, code = {}, path.read_text(encoding="utf-8")
            path.unlink()
            try:
                exec(compile(code, path.name, "exec"), {"out": out})
            except Exception:
                out["error"] = traceback.format_exc()
            draft = FOLDER / (path.name + ".tmp")
            draft.write_text(json.dumps(out, default=str), encoding="utf-8")
            draft.replace(FOLDER / path.name.replace(".ask.py", ".said.json"))
        finally:
            BUSY[0] = False

TIMER = QtCore.QTimer()
TIMER.timeout.connect(look)
TIMER.start(50)
'''

READY = ("import FoamApp, FoamGui\n"
         "out['ready'] = bool(getattr(FoamGui, '__foamcad_shell_ready__', False)) and "
         "FoamGui.getMainWindow().isVisible()\n"
         "out['files'] = [d.FileName for d in FoamApp.listDocuments().values()]\n")


class Tab:
    """One FoamCAD.exe in *work*, started with *files*. ``env`` are the variables of its tab."""

    def __init__(self, work, name, files=(), env=None, settle=None):
        self.name, self.settle = name, settle or (lambda: time.sleep(0.05))
        self.folder = Path(work) / ("ask-" + name)
        self.folder.mkdir()
        module = Path(work) / "TwoTabsRemote"
        if not module.is_dir():
            module.mkdir()
            (module / "two_tabs_remote.py").write_text(_REMOTE, encoding="utf-8")
            (module / "Init.py").write_text("", encoding="utf-8")
            (module / "InitGui.py").write_text("import os, sys\nsys.path.insert(0, os.environ['TWO_TABS_MODULE'])\n"
                                               "import two_tabs_remote\n", encoding="utf-8")
        shared = {"FOAMCAD_USER_HOME": Path(work) / "home", "LOCALAPPDATA": Path(work) / "local",
                  "TEMP": Path(work) / "temp"}
        for path in shared.values():
            path.mkdir(exist_ok=True)
        kept = {k: v for k, v in os.environ.items()
                if not k.startswith(("FOAMCAD_GUI_", "EREVNAA_", "FOAMCAD_DISABLE_"))
                and k not in ("FOAMCAD_MCP_BIND_PID", "FOAMCAD_USER_DATA", "FOAMCAD_USER_TEMP")}
        self.env = {**kept, **{k: str(v) for k, v in shared.items()}, "TMP": str(shared["TEMP"]),
                    "TWO_TABS_FOLDER": str(self.folder), "TWO_TABS_MODULE": str(module), **(env or {})}
        self.log = open(self.folder / "output.txt", "w", encoding="utf-8")
        self.started = time.monotonic()
        self.process = subprocess.Popen(
            [os.path.join(App.getHomePath(), "bin", "FoamCAD.exe"), "-M", str(module), *map(str, files)],
            env=self.env, stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT)
        self.pid = self.process.pid

    def alive(self):
        return self.process.poll() is None

    def wait(self, until, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            value = until()
            if value:
                return value
            self.settle()
        return until()

    def ask(self, code, seconds=60):
        """Run *code* in the copy; the ``out`` it filled. ``{"error": ...}`` when it raised or gave no answer."""
        number = "%f-%s" % (time.time(), uuid.uuid4().hex[:6])
        draft = self.folder / (number + ".tmp")
        draft.write_text(code, encoding="utf-8")
        draft.replace(self.folder / (number + ".ask.py"))
        said = self.folder / (number + ".said.json")
        if not self.wait(lambda: said.is_file() or not self.alive(), seconds) or not said.is_file():
            return {"error": "no answer (running: %s)" % self.alive()}
        for _ in range(20):
            try:
                return json.loads(said.read_text(encoding="utf-8"))
            except PermissionError:  # just renamed: the system still holds it for a moment
                self.settle()
        return {"error": "the answer could not be read"}

    def ready(self, seconds=240):
        """Wait until the window can be used; whether it can."""
        return bool(self.wait(lambda: not self.alive() or self.ask(READY, 30).get("ready"), seconds)) and self.alive()

    def close(self, seconds=90):
        """Close the documents without saving, then the window; the exit code (None: still running)."""
        if self.alive():
            self.ask("import FoamApp, FoamGui\nfrom PySide6 import QtCore, QtWidgets\n"
                     "modal = QtWidgets.QApplication.activeModalWidget()\n"
                     "modal and modal.close()\n"
                     "[FoamApp.closeDocument(n) for n in list(FoamApp.listDocuments())]\n"
                     "QtCore.QTimer.singleShot(200, FoamGui.getMainWindow().close)\n")
            self.wait(lambda: not self.alive(), seconds)
        self.log.close()
        return self.process.poll()


def tab_env(work, name, **more):
    """The variables Erevnaa.AI sets for a tab, its folder made."""
    folder = Path(work) / ("tab-" + name)
    folder.mkdir(exist_ok=True)
    return {"EREVNAA_HOSTED": "Erevnaa.AI", "EREVNAA_TAB_ID": uuid.uuid4().hex, "EREVNAA_TAB_DIR": str(folder), **more}
