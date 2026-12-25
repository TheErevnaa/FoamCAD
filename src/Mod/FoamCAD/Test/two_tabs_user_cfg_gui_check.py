# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4906 (live): settings changed in two FoamCAD windows at once are all kept in the shared user.cfg.

Run with ``Distribution/gui_evidence.py --script Test/two_tabs_user_cfg_gui_check.py``. Two tabs of
Erevnaa.AI, closed in both orders, and two ordinary windows, which share the file just the same. Each window changes a
setting of its own, deletes one and changes a shared one; the one that closes last must not undo the first one's.
"""
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

TIMEOUT_S = 1200
WORK = Path(tempfile.mkdtemp(prefix="two cfg "))
failed, tabs = [], []
GROUP = "FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD/TwoTabsCheck')"


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle():
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(50)


def start(work, name, hosted):
    tab = two_tabs.Tab(work, name, env=two_tabs.tab_env(work, name) if hosted else None, settle=settle)
    tabs.append(tab)
    return tab


def saved(work):
    """The settings in user.cfg, or None when it is not a whole file."""
    files = list((work / "home").rglob("user.cfg"))
    try:
        root = ElementTree.parse(files[0]).getroot()
    except (IndexError, ElementTree.ParseError):
        return None
    group = next((g for g in root.iter("FCParamGroup") if g.get("Name") == "TwoTabsCheck"), None)
    return {} if group is None else {t.get("Name"): t.text for t in group.iter("FCText")}


def run(title, hosted, order):
    """Windows a and b change settings of their own; they are closed in *order*."""
    print("-- " + title, flush=True)
    work = WORK / title.replace(" ", "-").replace(",", "")
    work.mkdir()
    seed = start(work, "seed", hosted)
    if not check(seed.ready(), "a first window writes the settings both start with"):
        return
    names = ("gone_a", "gone_b", "shared", "kept")
    seed.ask("import FoamApp\ng = %s\n[g.SetString(k, 'old') for k in %r]\n" % (GROUP, names))
    seed.close()
    check(saved(work) == dict.fromkeys(names, "old"), "they are saved (%s)" % saved(work))
    pair = {name: start(work, name, hosted) for name in "ab"}
    if not check(all([tab.ready() for tab in pair.values()]), "two windows started together"):
        return
    for name, tab in pair.items():
        said = tab.ask("import FoamApp, os\ng = %s\ng.SetString('from_%s', 'set')\ng.RemString('gone_%s')\n"
                       "g.SetString('shared', '%s')\nout['tab'] = os.environ.get('EREVNAA_TAB_ID')"
                       % (GROUP, name, name, name))
        check("error" not in said and bool(said.get("tab")) == hosted,
              "window %s changes its settings (%s)" % (name, said))
    first, last = order
    check(pair[first].close() == 0, "window %s closes first" % first)
    after = saved(work) or {}
    check(after.get("from_" + first) == "set" and "gone_" + first not in after,
          "its settings are saved when it closes (%s)" % after)
    check(pair[last].close() == 0, "window %s closes last" % last)
    both = saved(work)
    check(both is not None, "user.cfg is a whole file")
    both = both or {}
    check(both.get("from_" + first) == "set", "the setting changed in the first window is kept (%s)" % both)
    check("gone_" + first not in both, "the setting deleted in the first window stays deleted")
    check(both.get("from_" + last) == "set" and "gone_" + last not in both, "the last window's changes are saved")
    check(both.get("shared") == last, "changed in both: the window that closes last counts")
    check(both.get("kept") == "old", "a setting nobody changed is kept")


try:
    run("hosted, a closes first", True, "ab")
    run("hosted, b closes first", True, "ba")
    run("on their own, a closes first", False, "ab")
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, "check raised %r" % exc)
finally:
    left = [t.pid for t in tabs if t.close() is None]
    if left:
        check(False, "still running: %s" % left)
    shutil.rmtree(WORK, ignore_errors=True)
print("BUG-4906 TWO WINDOWS USER.CFG: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
