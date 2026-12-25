# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4906 and BUG-4930 in real use: several FoamCAD windows with one user folder.

    python Distribution/gui_evidence.py --script Test/shared_settings_windows_gui_check.py

This window starts others (FoamCAD.exe with a user folder made for the check) and drives them through files:

- two windows each change another setting in the Options dialog (OK), and are closed as a user closes them, in both
  orders and both at once: the file holds both settings;
- a third window started while the first one saves again and again opens with the settings, and nobody waits in vain
  for the file's lock;
- File > Recent: a file opened in one window stays in the list when the other one opens a file, the list keeps its
  length, a changed length stays changed, and a cleared list does not come back.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(tempfile.mkdtemp(prefix="sharedwin"))
HOME = OUT / "home"
CFG = HOME / "user.cfg"
CHILD = OUT / "shared_child.py"
CHILD.write_text('''import json, os, sys, time
import FoamApp, FoamGui
from PySide6 import QtCore, QtWidgets

sys.path.insert(0, os.environ["SHARED_CHECK_TEST"])
import _qt_live

BOX = os.environ["SHARED_CHECK_BOX"]
state = {"n": 0, "busy": False}


def options(entry, value):
    """Tools > Options: set the field of a preference and press OK."""
    seen = []

    def drive():
        dialog = next((w for w in _qt_live.top_level_widgets()
                       if w.isVisible() and w.metaObject().className().endswith("DlgPreferencesImp")), None)
        if dialog is None:
            QtCore.QTimer.singleShot(200, drive)
            return
        field = next((w for w in dialog.findChildren(QtWidgets.QWidget)
                      if bytes(w.property("prefEntry") or b"").decode() == entry), None)
        if isinstance(field, QtWidgets.QAbstractButton):
            if field.isChecked() != value:
                field.click()
        elif field is not None:
            field.setValue(value)
        seen.append(field is not None)
        dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()

    QtCore.QTimer.singleShot(500, drive)
    FoamGui.runCommand("Std_DlgPreferences")
    assert seen == [True], "no field for " + entry


def opened(path):
    """Open a file as the menu does, and wait until it is in this window's list."""
    FoamGui.open(path)
    end = time.time() + 40
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)
        if recent()[:1] == [os.path.basename(path)]:
            return
    raise RuntimeError("not in the list: %s" % recent())


def group():
    return FoamApp.ParamGet("User parameter:BaseApp/Preferences/RecentFiles")


def recent():
    return [os.path.basename(p) for p in (group().GetString("MRU%d" % i, "") for i in range(20)) if p]


def clear_recent():
    next(a for a in FoamGui.Command.get("Std_RecentFiles").getAction()
         if a.text().replace("&", "") == "Clear Recent Files").trigger()


def poll():
    step = "%s.%d" % (BOX, state["n"])
    if state["busy"] or not os.path.exists(step):
        return
    state["busy"] = True
    try:
        text = open(step, encoding="utf-8").read()
        scope = dict(globals())
        try:
            exec(text, scope)
            answer = ["ok", scope.get("result")]
        except Exception as error:
            answer = ["error", repr(error)]
        with open(step + ".tmp", "w", encoding="utf-8") as out:
            json.dump(answer, out)
        os.replace(step + ".tmp", step + ".done")
        state["n"] += 1
        if text == "quit = True":
            timer.stop()
            QtCore.QTimer.singleShot(0, FoamGui.getMainWindow().close)
    finally:
        state["busy"] = False


timer = QtCore.QTimer()
timer.timeout.connect(poll)
timer.start(30)
FoamApp._shared_check_keep = (timer, poll)
QtCore.QTimer.singleShot(1500, lambda: open(BOX + ".ready", "w").close())
''', encoding="utf-8")

passed, failed = [], []


def check(ok, label, detail=""):
    (passed if ok else failed).append(label)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""), flush=True)


def pump(seconds=0.03):
    from PySide6 import QtWidgets
    QtWidgets.QApplication.processEvents()
    time.sleep(seconds)


class Window:
    count = 0
    every = []

    def __init__(self):
        import FoamApp
        Window.count += 1
        Window.every.append(self)
        self.box, self.n = str(OUT / ("w%d" % Window.count)), 0
        self.log = open(self.box + ".log", "w", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("FOAMCAD_GUI_")}
        env.update(SHARED_CHECK_BOX=self.box, SHARED_CHECK_TEST=str(Path(__file__).resolve().parent),
                   FOAMCAD_USER_HOME=str(HOME))
        exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCAD.exe"
        self.started = time.time()
        self.process = subprocess.Popen([str(exe), str(CHILD)], stdin=subprocess.DEVNULL, stdout=self.log,
                                        stderr=self.log, env=env, cwd=str(OUT))

    def ready(self):
        if not os.path.exists(self.box + ".ready"):
            self.wait(self.box + ".ready", 120)
        return self

    def wait(self, name, seconds=90):
        end = time.time() + seconds
        while not os.path.exists(name):
            if self.process.poll() is not None or time.time() > end:
                raise RuntimeError("%s: %s\n%s" % (name, self.process.poll(), self.text()[-1500:]))
            pump()

    def text(self):
        return Path(self.box + ".log").read_text(encoding="utf-8", errors="replace")

    def send(self, text):
        step = "%s.%d" % (self.box, self.n)
        Path(step + ".part").write_text(text, encoding="utf-8")
        os.replace(step + ".part", step)
        self.n += 1
        return step + ".done"

    def do(self, text):
        step = self.send(text)
        self.wait(step)
        pump(0.05)
        word, result = json.loads(Path(step).read_text(encoding="utf-8"))
        if word != "ok":
            raise RuntimeError("%s -> %s" % (text, result))
        return result

    def close(self):
        """Close the main window as its X does; the program saves the settings and ends."""
        self.wait(self.send("quit = True"))
        self.closing = time.time()

    def ended(self):
        while self.process.poll() is None and time.time() < self.closing + 90:
            pump()
        check(self.process.poll() == 0, "window %s ends by itself" % Path(self.box).name,
              "exit %s after %.1f s" % (self.process.poll(), time.time() - self.closing))
        self.log.close()
        check("Failed to access file" not in self.text() and "Failed to write file" not in self.text(),
              "window %s got the settings file each time" % Path(self.box).name)


def stored(path, tag, name):
    node = ET.parse(CFG).getroot().find("FCParamGroup")
    for part in path.split("/"):
        node = next((g for g in node.findall("FCParamGroup") if g.get("Name") == part), None)
        if node is None:
            return None
    found = next((e for e in node.findall(tag) if e.get("Name") == name), None)
    return None if found is None else found.get("Value") if tag != "FCText" else (found.text or "")


def recent_on_disk():
    rows = [stored("BaseApp/Preferences/RecentFiles", "FCText", "MRU%d" % i) for i in range(20)]
    return [os.path.basename(r) for r in rows if r]


def both():
    return (stored("BaseApp/Preferences/General", "FCBool", "SubstituteDecimalSeparator"),
            stored("BaseApp/Preferences/Document", "FCInt", "CountBackupFiles"))


def seed():
    from run_checks import SEED_FILES, VERSIONED_PROFILE
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir(exist_ok=True)
    for name in SEED_FILES:
        if (Path(VERSIONED_PROFILE) / name).is_file():
            shutil.copyfile(Path(VERSIONED_PROFILE) / name, HOME / name)


def settings():
    for order in ("first", "second", "both at once"):
        seed()
        a, b = Window(), Window()
        a.ready(), b.ready()
        before = both()
        a.do("options('SubstituteDecimalSeparator', True)")
        b.do("options('CountBackupFiles', 6)")
        check(both() == ("1", "6"), "4906, %s: both settings are in the file after OK" % order, (before, both()))
        pair = (b, a) if order == "second" else (a, b)
        for window in pair:
            window.close()
            if order != "both at once":
                window.ended()
        if order == "both at once":
            a.ended(), b.ended()
        check(both() == ("1", "6"), "4906, closed %s: both settings are in the file" % order, both())


def third():
    a = Window().ready()
    c = Window()
    saves, longest = 0, 0.0
    while not os.path.exists(c.box + ".ready"):
        if c.process.poll() is not None or time.time() > c.started + 120:
            raise RuntimeError("the third window did not start: " + c.text()[-1500:])
        took = a.do("import time; FoamApp.ParamGet('User parameter:SharedCheck').SetInt('N', %d); "
                    "t = time.perf_counter(); FoamApp.saveParameter(); result = time.perf_counter() - t" % saves)
        saves, longest = saves + 1, max(longest, took)
    check(saves > 5 and longest < 2, "4906: the first window saves while the third one starts",
          "%d saves, the longest %.0f ms, start %.1f s" % (saves, longest * 1000, time.time() - c.started))
    got = c.do("p = 'User parameter:BaseApp/Preferences/'\n"
               "result = [FoamApp.ParamGet(p + 'General').GetBool('SubstituteDecimalSeparator', False), "
               "FoamApp.ParamGet(p + 'Document').GetInt('CountBackupFiles', 0)]")
    check(got == [True, 6], "4906: the third window has the settings", got)
    c.close()
    c.ended()
    check(both() == ("1", "6") and stored("SharedCheck", "FCInt", "N") == str(saves - 1),
          "4906: and its close undoes nothing", both())
    a.close()
    a.ended()


def models():
    import FoamApp
    import Part
    paths = {}
    for name in "PQRSTUVW":
        doc = FoamApp.newDocument("Recent" + name)
        doc.addObject("Part::Feature", "Box").Shape = Part.makeBox(5, 5, 5)
        doc.recompute()
        paths[name] = str(OUT / (name + ".FCStd"))
        doc.saveAs(paths[name])
        FoamApp.closeDocument(doc.Name)
    return paths


def recent_files():
    paths = models()

    def names(text):
        return [n + ".FCStd" for n in text]

    seed()  # its list holds 4 files
    a, b = Window().ready(), Window().ready()
    a.do("opened(%r)" % paths["P"])
    b.do("opened(%r)" % paths["Q"])
    check(recent_on_disk() == names("QP"), "4930: the other window's file stays in the list", recent_on_disk())
    a.do("opened(%r)" % paths["R"])
    check(recent_on_disk() == names("RQP") and a.do("result = recent()") == names("RQP"),
          "4930: this window takes over the other one's file", (recent_on_disk(), a.do("result = recent()")))
    b.do("opened(%r)" % paths["S"])
    a.do("opened(%r)" % paths["T"])
    check(recent_on_disk() == names("TSRQ"), "4930: a full list keeps its length and the newest", recent_on_disk())
    a.do("options('RecentFiles', 6)")
    b.do("opened(%r)" % paths["U"])
    a.do("opened(%r)" % paths["V"])
    check(recent_on_disk() == names("VUTSRQ"), "4930: the length changed in one window holds in the other",
          (recent_on_disk(), stored("BaseApp/Preferences/RecentFiles", "FCInt", "RecentFiles")))
    b.close()
    b.ended()
    check(recent_on_disk() == names("VUTSRQ"), "4930: closing the other window leaves the list", recent_on_disk())
    b = Window().ready()
    check(b.do("result = recent()") == names("VUTSRQ"), "4930: a new window shows the list")
    a.do("clear_recent()")
    b.do("opened(%r)" % paths["W"])
    check(recent_on_disk() == names("W"), "4930: a list cleared in one window does not come back", recent_on_disk())
    a.close()
    b.close()
    a.ended()
    b.ended()
    check(recent_on_disk() == names("W"), "4930: the list after both are closed", recent_on_disk())


def main():
    import FoamApp
    dist = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD" / "Distribution"
    for folder in (dist, Path(__file__).resolve().parents[1] / "Distribution"):
        if (folder / "run_checks.py").is_file():
            sys.path.insert(0, str(folder))
            break
    for part in (settings, third, recent_files):
        try:
            part()
        except Exception as error:  # noqa: BLE001 - the other parts still run
            traceback.print_exc()
            check(False, "%s runs to its end" % part.__name__, error)
            for window in Window.every:  # no window stays open
                if window.process.poll() is None and not hasattr(window, "closing"):
                    window.send("quit = True")
                    window.closing = time.time()
                    window.ended()
    print("SHARED SETTINGS WINDOWS: %d pass, %d fail" % (len(passed), len(failed)), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "shared_settings_windows_gui_check"):
    sys.exit(main())
