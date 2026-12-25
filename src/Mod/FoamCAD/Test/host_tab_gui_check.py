# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4907 parts 3 and 4 (live): a FoamCAD tab opens what Erevnaa.AI asks for and keeps state.json right.

Run with ``Distribution/gui_evidence.py --script Test/host_tab_gui_check.py``. This window stands in for Erevnaa.AI.
"""
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import FoamApp as App
from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

TIMEOUT_S = 1500
WORK = Path(tempfile.mkdtemp(prefix="host tab "))
SHOTS = Path(os.environ.get("P24_CHECK_EVIDENCE") or WORK) / "shots"
failed, tabs = [], []
SEEN = []  # every different state.json, with the time it was seen


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def model(name, *shapes, path=None):
    doc = App.newDocument(name)
    for shape in shapes:
        doc.addObject("Part::" + shape, shape)
    doc.recompute()
    path = path or WORK / (name + ".foamcad")
    doc.saveAs(str(path))
    App.closeDocument(doc.Name)
    return path


class Side:
    """One tab and Erevnaa.AI's side of its folder."""

    def __init__(self, name, file, env):
        self.folder = Path(env["EREVNAA_TAB_DIR"])
        self.id = env.get("EREVNAA_TAB_ID")
        self.tab = two_tabs.Tab(WORK, name, [file], env, self.settle)
        tabs.append(self.tab)

    def settle(self):
        QtWidgets.QApplication.processEvents()
        QtTest.QTest.qWait(50)
        state = self.state()
        if state and not any(state == row for _when, row in SEEN[-3:]):
            SEEN.append((state["read_at"], state))

    def state(self):
        try:
            path = self.folder / "state.json"
            return {**json.loads(path.read_text(encoding="utf-8")), "read_at": path.stat().st_mtime}
        except (OSError, ValueError):
            return {}

    def until(self, test, seconds=15):
        def look():
            try:
                return bool(test(self.state()))
            except (KeyError, TypeError):
                return False
        return self.tab.wait(look, seconds)

    def request(self, file, action="open"):
        """The answer (None: none within 10 s) and how long it took."""
        name, folder = uuid.uuid4().hex, self.folder / "open"
        body = {"version": 1, "id": name, "action": action, "file": str(file),
                "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        (folder / (name + ".tmp")).write_text(json.dumps(body), encoding="utf-8")
        (folder / (name + ".tmp")).replace(folder / (name + ".request.json"))
        start, path = time.monotonic(), folder / (name + ".answer.json")
        if not self.tab.wait(path.is_file, 10):
            return None, 10.0
        took = time.monotonic() - start
        answer = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
        check(answer.get("id") == name and answer.get("version") == 1 and not list(folder.iterdir()),
              "the answer has the request's id and nothing is left in the folder")
        return answer, took

    def shot(self, name):
        SHOTS.mkdir(parents=True, exist_ok=True)
        self.tab.ask("import FoamGui\nfrom PySide6 import QtWidgets\n"
                     "(QtWidgets.QApplication.activeModalWidget() or FoamGui.getMainWindow()).grab().save(%r)"
                     % str(SHOTS / (name + ".png")))


def lengths(side):
    return side.tab.ask("import FoamApp\nout['docs'] = {d.Name: [o.Name for o in d.Objects if o.Name in ('Box', "
                        "'Cylinder')] + [d.Box.Length.Value] for d in FoamApp.listDocuments().values() "
                        "if d.getObject('Box')}\nout['active'] = FoamApp.ActiveDocument.Name")


PLATE = r'''
import FoamApp, Part
from FoamApp import Vector
doc = FoamApp.newDocument("Plate")
n = 25
plate = Part.makeBox(8 * n, 8 * n, 5).cut(Part.makeCompound([Part.makeCylinder(2, 5, Vector(8 * i + 4, 8 * j + 4, 0))
                                                            for i in range(n) for j in range(n)]))
body = doc.addObject("Part::Feature", "Body")
body.Shape = plate
doc.recompute()
'''
FILLET = r'''
import FoamApp
from foamcad.facade import Quantity
from Gui.commands import invoke
FoamApp.setActiveDocument("Plate")
edges = [i + 1 for i, e in enumerate(FoamApp.ActiveDocument.Body.Shape.Edges)
         if len(e.Vertexes) == 1 and e.BoundBox.ZMin > 4.9][:%d]
import builtins
builtins.two_tabs_said = []
invoke("CAD.FILLET", base="Body", edges=edges, radius=Quantity(%s, "mm"),
       then=lambda r: builtins.two_tabs_said.append([str(getattr(r, "status", r)), str(getattr(r, "message", ""))[:200]]))
out["edges"] = len(edges)
'''


def run_of(side, count, radius=0.3):
    """Start a fillet on every hole; what ``work`` said while it ran and after, and what the operation said."""
    began = len(SEEN)
    print("      fillet %s: %s" % (count, side.tab.ask(FILLET % (count, radius))), flush=True)
    ran = side.until(lambda s: s["work"]["state"] == "running", 20)
    opened = side.request(three) if ran and count < 600 else None
    said = side.tab.wait(lambda: side.tab.ask("import builtins\nout['said'] = builtins.two_tabs_said").get("said"), 300)
    side.until(lambda s: s["work"]["state"] not in ("running",), 15)
    return ran, [row for _when, row in SEEN[began:]], said, opened


def run():
    global three
    one, two, three = model("Fan One", "Box"), model("Duct Two", "Box"), model("Rotor Three", "Box")
    a = Side("a", one, two_tabs.tab_env(WORK, "a"))
    if not check(a.tab.ready(), "the window starts"):
        return
    check(a.until(lambda s: s["file"] == str(one)), "state.json names the open file (%s)" % a.state())
    s = a.state()
    check(s.get("version") == 1 and s.get("app") == "foamcad" and s.get("pid") == a.tab.pid and s.get("tab") == a.id
          and s.get("files") == [str(one)] and s.get("title") == "Fan One" and s.get("unsaved") is False
          and "read_at" in s and s.get("work", {}).get("state") == "idle", "and the rest is right after the open")
    check((a.folder / "open").is_dir(), "the window made the open folder")

    edited = a.tab.ask("import FoamApp, FoamGui\nd = FoamApp.ActiveDocument\nd.openTransaction('Length')\n"
                       "d.Box.Length = 77\nd.commitTransaction()\nd.recompute()\n"
                       "out['now'] = [d.Name, d.Box.Length.Value, FoamGui.getDocument(d.Name).Modified]")
    print("      edited", edited, flush=True)
    check(a.until(lambda s: s["unsaved"] is True), "an edit: unsaved")
    answer, took = a.request(two)
    check(bool(answer) and answer["ok"] is True, "open, with unsaved work in the window: taken in %.1f s (%s)"
          % (took, answer))
    check(a.until(lambda s: s["file"] == str(two) and sorted(s["files"]) == sorted([str(one), str(two)]) and s["unsaved"]),
          "it opens beside the other and is active; the unsaved one is still counted (%s)" % a.state())
    a.shot("1-beside")

    newer = model("Newer", "Box", "Cylinder")
    shutil.copy(newer, one)
    answer, _took = a.request(one)
    check(bool(answer) and answer["ok"] and a.until(lambda s: s["file"] == str(one)), "open again: it comes to the front")
    a.tab.wait(lambda: False, 3)
    now = lengths(a)
    check(now.get("docs", {}).get("Fan_One") == ["Box", 77.0], "with unsaved changes it is not read again (%s)" % now)

    # as Ctrl+S; the file was replaced meanwhile, so FoamCAD asks first (PLAN-038 F-1-4): Overwrite
    a.tab.ask("from PySide6 import QtCore, QtWidgets\nfrom Gui.native_tasks import run_command\n"
              "def press():\n"
              "    box = QtWidgets.QApplication.activeModalWidget()\n"
              "    for button in box.buttons() if isinstance(box, QtWidgets.QMessageBox) else ():\n"
              "        if button.text().replace('&', '') == 'Overwrite':\n"
              "            button.click()\n"
              "QtCore.QTimer.singleShot(1500, press)\nrun_command('Std_Save')")
    check(a.until(lambda s: s["unsaved"] is False), "saved: no unsaved work (%s)" % a.tab.ask(
        "import FoamApp, FoamGui\nout['m'] = {n: FoamGui.getDocument(n).Modified for n in FoamApp.listDocuments()}"))
    a.tab.wait(lambda: False, 5)
    a.request(two)
    a.until(lambda s: s["file"] == str(two))
    a.request(one)
    a.until(lambda s: s["file"] == str(one))
    a.tab.wait(lambda: False, 3)
    check(lengths(a).get("docs", {}).get("Fan_One") == ["Box", 77.0], "its own save is not taken for a change")
    shutil.copy(newer, one)
    answer, _took = a.request(one)
    a.tab.wait(lambda: "Cylinder" in lengths(a).get("docs", {}).get("Fan_One", []), 20)
    now = lengths(a)
    check("Cylinder" in now.get("docs", {}).get("Fan_One", []) and a.until(lambda s: s["unsaved"] is False),
          "changed on disk and nothing unsaved: the newest version is shown (%s)" % now)

    mesh = WORK / "x.foammesh"
    mesh.write_bytes(b"x")
    for file, action, word in ((one, "import", "import"), (mesh, "open", "x.foammesh"),
                               (WORK / "gone.foamcad", "open", "gone.foamcad")):
        answer, _took = a.request(file, action)
        check(bool(answer) and answer["ok"] is False and answer["code"] == "file_refused" and word in answer["message"],
              "%s %s: refused (%s)" % (action, Path(file).name, answer))
    broken = WORK / "broken.foamcad"
    broken.write_bytes(b"not a model")
    answer, _took = a.request(broken)
    box = a.tab.wait(lambda: a.tab.ask(
        "import FoamGui\nfrom PySide6 import QtWidgets\n"
        "b = FoamGui.getMainWindow().findChild(QtWidgets.QMessageBox, 'FoamCADHostOpenFailed')\n"
        "out['box'] = [b.text(), b.isModal()] if b else None\nb and b.close()").get("box"), 20)
    check(bool(answer) and answer["ok"] and bool(box) and "broken.foamcad" in box[0] and not box[1]
          and len(a.state()["files"]) == 2, "a file that turns out broken: said in the window (%s)" % (box,))

    a.tab.ask("import FoamGui\nfrom PySide6 import QtCore, QtWidgets\n"
              "QtCore.QTimer.singleShot(0, lambda: QtWidgets.QMessageBox.question(FoamGui.getMainWindow(), 'A question', "
              "'Yes?'))")
    check(a.until(lambda s: s["work"]["state"] == "waiting" and s["work"]["label"] == "A question"),
          "a question on screen: waiting (%s)" % a.state().get("work"))
    answer, _took = a.request(three)
    check(bool(answer) and answer.get("code") == "busy" and answer["message"], "open during it: busy (%s)" % answer)
    a.tab.ask("from PySide6 import QtWidgets\nQtWidgets.QApplication.activeModalWidget().close()")
    check(a.until(lambda s: s["work"]["state"] == "idle"), "answered: idle")

    b = Side("b", three, two_tabs.tab_env(WORK, "b"))
    b.tab.ready()
    b.until(lambda s: s["file"] == str(three))
    answer, _took = a.request(three)
    check(bool(answer) and answer["ok"] is False and answer["code"] == "failed" and "Rotor Three.foamcad is already open"
          in answer["message"], "a file open in another tab: %s" % answer)
    check(b.tab.close() == 0 and b.state().get("file") == str(three) or b.state().get("files") == [],
          "the other tab closes and leaves its state.json")

    print("     ", a.tab.ask(PLATE), flush=True)
    ran, rows, said, opened = run_of(a, 150)
    works = [r["work"] for r in rows if r["work"]["state"] == "running"]
    check(ran and bool(works), "a long fillet: running (%s)" % (works[:1],))
    if works:
        check(all(w["percent"] is None and w["cores"] >= 1 and w["kind"] == "other" and w["started"] for w in works),
              "percent unknown, cores and start given")
    check(bool(opened) and bool(opened[0]) and opened[0]["ok"] is True and a.until(lambda s: str(three) in s["files"]),
          "open during it: taken, the run goes on (%s)" % (opened,))
    print("      it said", said, flush=True)
    print("      history", a.tab.ask("from Gui import job_host\nout['h'] = [(r.command_id, r.outcome, r.detail[:80], "
                                    "round(r.finished - r.submitted, 1)) for e in job_host._HOST[0].entries.values() "
                                    "for r in e.scheduler.history]"), flush=True)
    good = "committed" in str(said).lower()
    end = next((r["work"]["state"] for r in rows[::-1]), None)
    check(good, "the fillet itself committed")
    check(end == ("finished" if good else "failed"), "and the end is told (%s)" % end)
    a.shot("2-after-run")
    ran, rows, said, _opened = run_of(a, 150, 2.5)  # the fillets of neighbouring holes run into each other
    print("      it said", said, flush=True)
    check("committed" not in str(said).lower() and rows and rows[-1]["work"]["state"] == "failed",
          "a run that fails is failed (%s)" % (rows[-1]["work"] if rows else None))
    mine = [(when, r) for when, r in SEEN if r["pid"] == a.tab.pid]
    beats = [when for when, r in mine if r["work"]["state"] == "running"]
    gaps = [y - x for (x, _r), (y, _s) in zip(mine, mine[1:])]
    check(len(beats) > 2 and max(y - x for x, y in zip(beats, beats[1:]) if y - x < 60) <= 10,
          "updated goes on at least every 10 s during a run")
    check(not gaps or min(gaps) > 1.0, "never written more often than every 2 s (shortest gap %.1f s, %d while running)"
          % (min(gaps, default=0), len(beats)))
    a.tab.ask("import FoamApp\nFoamApp.closeDocument('Duct_Two')")
    check(a.until(lambda s: str(two) not in s["files"]), "a closed document is no longer listed")
    code = a.tab.close()
    check(code == 0 and (a.folder / "state.json").is_file(), "the window closes with 0 and leaves state.json (%s)" % code)

    c = Side("c", one, {k: v for k, v in two_tabs.tab_env(WORK, "c").items() if k != "EREVNAA_TAB_DIR"}
             | {"EREVNAA_TAB_DIR": str(WORK / "not there")})
    c.tab.ready()
    c.tab.wait(lambda: False, 5)
    check(not (WORK / "not there").exists(), "a folder that does not exist: nothing is written")
    c.tab.close()
    from Gui import host_tab
    check(host_tab._TAB[0] is None, "without the variables (this window) nothing runs")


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
            print("--- output of", tab.name, (tab.folder / "output.txt").read_text(encoding="utf-8", errors="replace")[-2500:])
    shutil.rmtree(WORK, ignore_errors=True)
print("BUG-4907 HOST TAB GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
