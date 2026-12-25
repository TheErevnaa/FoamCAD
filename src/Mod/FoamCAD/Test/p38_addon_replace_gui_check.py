# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-19-1, F-19-2, F-19-4: replacing an add-on in Preferences > Add-ons, over three starts of FoamCAD on one profile.

    python Distribution/gui_evidence.py --script Test/p38_addon_replace_gui_check.py

Approve is for the files the add-on has: other files of the same version put "(unverified)" back on the tab at once. An
update of files in use says so and is in place at the next start. Enter in the questions replaces and removes nothing.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_windows  # noqa: E402
from foamcad import addons  # noqa: E402

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "sample_addon"
EXT = "sample.blocks"
BASE = """
import time
import FoamApp, FoamGui
from PySide import QtCore, QtWidgets
from PySide6 import QtTest
from Gui import addons_page
def settle(seconds=1.5):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)
def look():
    settle()
    page.refresh()
    page.select('sample.blocks')
    tabs = FoamGui.getMainWindow().findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    state = page.selected()
    out['tab'] = [tabs.tabText(i) for i in range(tabs.count()) if 'Sample Blocks' in tabs.tabText(i)]
    out['trust'], out['version'] = state.trust, state.version
    out['status'] = addons_page.status_text(state)
out['profile'] = FoamApp.getUserAppDataDir()
page = addons_page.AddonsPage()
"""
APPROVE = BASE + "page.refresh()\npage.select('sample.blocks')\npage.approve_selected()\nlook()\n"
REPLACE = BASE + "out['kept'] = page.install_path(%r, replace=True).kept\nlook()\n"
ENTER = BASE + """
page.refresh()
page.select('sample.blocks')
out['asked'] = []
def enter():
    box = QtWidgets.QApplication.activeModalWidget()
    if isinstance(box, QtWidgets.QMessageBox):
        out['asked'].append(box.text())
        QtTest.QTest.keyClick(box, QtCore.Qt.Key_Return)
    elif box is not None:
        box.reject()
timer = QtCore.QTimer()
timer.timeout.connect(enter)
timer.start(400)
kept = QtWidgets.QFileDialog.getOpenFileName
QtWidgets.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (%r, ''))
try:
    page._install_clicked()
    page._remove_clicked()
finally:
    QtWidgets.QFileDialog.getOpenFileName = kept
    timer.stop()
look()
"""


def package(work, name, version, extra=""):
    folder = work / name
    shutil.copytree(SAMPLE, folder, ignore=shutil.ignore_patterns("__pycache__"))
    for path in folder.iterdir():
        path.write_text(path.read_text(encoding="utf-8").replace("0.1.0", version), encoding="utf-8")
    with open(folder / "InitGui.py", "a", encoding="utf-8") as handle:
        handle.write(extra)
    addons.pack(folder, work / (name + ".zip"))
    return str(work / (name + ".zip"))


with p38_windows.Windows("P38 ADD-ON REPLACE", 500) as w:
    first, other = package(w.work, "first", "0.1.0"), package(w.work, "other", "0.1.0", "# other files\n")
    newer = package(w.work, "newer", "0.2.0")
    a = w.start("a")
    profile = Path(w.ask(a, BASE).get("profile", ""))
    if w.check(w.work in profile.parents, "fixture: the windows have a profile of their own"):
        a.close()
        mod = profile / "Mod"
        addons.install(first, mod)
        (mod / EXT / "licence.key").write_text("key", encoding="utf-8")
        b = w.start("b")
        said = w.ask(b, APPROVE)
        w.check((said.get("tab"), said.get("trust")) == (["Sample Blocks"], "approved"),
                "control: approved, the tab has no addition (%s)" % said)
        said = w.ask(b, ENTER % newer)
        w.check(len(said.get("asked", ())) == 4 and said.get("version") == "0.1.0",
                "Enter in the questions replaces and removes nothing (%s)" % said)
        said = w.ask(b, REPLACE % other)
        w.check((said.get("tab"), said.get("trust")) == (["Sample Blocks (unverified)"], "unverified"),
                "other files of the same version are unverified at once (%s)" % said)
        w.check(said.get("kept") == "" and (mod / EXT / "licence.key").is_file(), "the licence key went along")
        with open(mod / EXT / "InitGui.py", "rb"):
            said = w.ask(b, REPLACE % newer)
        w.check((said.get("version"), said.get("status")) == ("0.1.0", "Updated to 0.2.0 at the next start"),
                "an update of files in use waits, and the row says so (%s)" % said)
        b.close()
        c = w.start("c")
        said = w.ask(c, BASE + "look()\n")
        w.check((said.get("version"), said.get("status"), said.get("tab"))
                == ("0.2.0", "", ["Sample Blocks (unverified)"]), "it is in place and loaded at the next start (%s)" % said)
        w.check((mod / EXT / "licence.key").is_file(), "the licence key went along again")
        w.check(not [p.name for p in profile.iterdir() if p.name.startswith("Addon")], "nothing is left beside Mod")
