# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4907 part 1 (live): two FoamCAD.exe started within a second work as if each were alone.

Run with ``Distribution/gui_evidence.py --script Test/two_tabs_side_by_side_gui_check.py``. This window only watches.
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import FoamApp as App
from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

TIMEOUT_S = 1500
WORK = Path(tempfile.mkdtemp(prefix="two tabs "))
SHOTS = Path(os.environ.get("P24_CHECK_EVIDENCE") or WORK) / "shots"
failed, tabs = [], []

STATE = r'''
import os, FoamApp, FoamGui
from PySide6 import QtWidgets
from Gui.job_host import host
out["documents"] = [{"name": d.Name, "file": d.FileName, "objects": len(d.Objects), "folder": d.TransientDir}
                    for d in FoamApp.listDocuments().values()]
out["cache"], out["pool"] = FoamApp.getUserCachePath(), str(host().pool.root) if host().pool else ""
out["home"] = FoamApp.getUserAppDataDir()
modal = QtWidgets.QApplication.activeModalWidget()
out["modal"] = [modal.windowTitle(), getattr(modal, "text", lambda: "")()] if modal else None
out["boxes"] = [w.objectName() or w.windowTitle() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog)
                if w.isVisible()]
from Gui.recovery_dialog import _store
out["offered"] = [r.document for r in _store().pending().records]
'''


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle():
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(50)


def start(name, *files):
    tab = two_tabs.Tab(WORK, name, files, two_tabs.tab_env(WORK, name), settle)
    tabs.append(tab)
    return tab


def shot(tab, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    tab.ask("import FoamGui\nfrom PySide6 import QtWidgets\n"
            "(QtWidgets.QApplication.activeModalWidget() or FoamGui.getMainWindow()).grab().save(%r)"
            % str(SHOTS / (name + ".png")))


def same(a, b):
    return bool(a) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(str(b)))


def holds(state, *files):
    named = [d["file"] for d in state.get("documents", []) if d["file"]]
    return len(named) == len(files) and all(any(same(n, f) for n in named) for f in files)


def endpoints():
    folder = WORK / "local" / "FoamCAD" / "sessions" / "app"
    return {json.loads(p.read_text(encoding="utf-8")).get("pid"): p for p in folder.glob("*.json")}


def model(name):
    doc = App.newDocument(name)
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    path = WORK / (name + ".foamcad")
    doc.saveAs(str(path))
    App.closeDocument(doc.Name)
    return path


def run():
    one, two = model("Fan One"), model("Duct Two")
    a = start("a", one)
    b = start("b", two)
    check(b.started - a.started < 1.0, "two starts within a second (%.2f s)" % (b.started - a.started))
    ready = [a.ready(), b.ready()]
    if not check(all(ready), "both windows appear and neither process exits (%s, exit codes %s)"
                 % (ready, [a.process.poll(), b.process.poll()])):
        return
    a.wait(lambda: holds(a.ask(STATE), one), 60)
    b.wait(lambda: holds(b.ask(STATE), two), 60)
    sa, sb = a.ask(STATE), b.ask(STATE)
    check(holds(sa, one) and holds(sb, two), "each window has its own file only (%s | %s)"
          % (sa.get("documents") or sa, sb.get("documents") or sb))
    check(sa["home"] == sb["home"], "they share one profile, as two tabs do")
    folders = [d["folder"] for s in (sa, sb) for d in s["documents"]]
    check(len(set(folders)) == len(folders) and all(os.path.isdir(f) for f in folders),
          "separate folders for the open documents (%s)" % [os.path.basename(f) for f in folders])
    check(sa["pool"] and sb["pool"] and sa["pool"] != sb["pool"] and str(a.pid) in sa["pool"]
          and str(b.pid) in sb["pool"], "separate worker folders (%s, %s)"
          % (os.path.basename(sa["pool"]), os.path.basename(sb["pool"])))
    found = endpoints()
    check(set(found) == {a.pid, b.pid}, "an endpoint file for each process (%s)" % sorted(p.name for p in found.values()))
    check(not sa["boxes"] and not sb["boxes"] and not sa["modal"] and not sb["modal"],
          "neither asks anything (%s, %s)" % (sa["boxes"], sb["boxes"]))
    shot(a, "1-first")
    shot(b, "2-second")

    # the first has unsaved work and a checkpoint of it; the second closes and another starts
    said = a.ask("import FoamApp\nfrom Gui.recovery_dialog import _store\nd = FoamApp.ActiveDocument\n"
                 "d.Box.Length = 77\nd.recompute()\nout['file'] = str(_store().checkpoint(d, reason='check').file)\n")
    check("error" not in said, "a recovery checkpoint in the first (%s)" % said)
    code = b.close()
    check(code == 0, "the second closes with exit code 0 (%s)" % code)
    after = a.ask(STATE)
    check(holds(after, one) and all(os.path.isdir(d["folder"]) for d in after["documents"])
          and os.path.isdir(after["pool"]) and set(endpoints()) == {a.pid},
          "the first is untouched by it: file, folders, workers, endpoint")

    c = start("c", one)  # the same file as the first
    if not check(c.ready(), "a third start works beside the first"):
        return
    c.wait(lambda: c.ask(STATE).get("modal") or holds(c.ask(STATE), one), 30)
    sc = c.ask(STATE)
    check(not any(same(d["file"], one) for d in sc["documents"]), "the file open in the first is not opened again (%s)"
          % sc["documents"])
    check(bool(sc["modal"]) and one.name in sc["modal"][1] and "already open" in sc["modal"][1],
          "it says so, with the file's name (%s)" % sc["modal"])
    shot(c, "3-already-open")
    c.ask("from PySide6 import QtWidgets\nm = QtWidgets.QApplication.activeModalWidget()\nm and m.close()")
    c.wait(lambda: False, 6)  # the recovery look comes 2.5 s after the start and later
    sc = c.ask(STATE)
    check(not sc["offered"] and not [b for b in sc["boxes"] if "ecover" in b],
          "it does not offer the first's checkpoint (%s, %s)" % (sc["offered"], sc["boxes"]))
    after = a.ask(STATE)
    check(all(os.path.isdir(d["folder"]) for d in after["documents"]) and os.path.isdir(after["pool"]),
          "its start cleaned nothing of the first's")
    refused = c.ask("from Gui.agent_session import _GuiAppHost\ntry:\n    x = _GuiAppHost().begin_open(%r)\n"
                    "    out['said'] = 'opened'\nexcept Exception as e:\n    out['said'] = str(e)\n" % str(one))
    check("already open" in str(refused.get("said")), "an agent's open is refused too (%s)" % refused)
    c.wait(lambda: False, 2)

    a.ask("import FoamApp\nd = FoamApp.ActiveDocument\nd.save()\nFoamApp.closeDocument(d.Name)")
    c.wait(lambda: False, 1)
    c.ask("from Gui.open_router import open_paths\nopen_paths([%r])" % str(one))
    check(c.wait(lambda: holds(c.ask(STATE), one), 30), "closed in the first, it opens in the other")
    check([a.close(), c.close()] == [0, 0], "both close with exit code 0")


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, "check raised %r" % exc)
finally:
    left = [t.pid for t in tabs if t.close() is None]
    if left:
        check(False, "still running: %s" % left)
    if failed:
        for tab in tabs:
            print("--- output of", tab.name, (tab.folder / "output.txt").read_text(encoding="utf-8", errors="replace")[-1500:])
    shutil.rmtree(WORK, ignore_errors=True)
print("BUG-4907 TWO TABS GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
