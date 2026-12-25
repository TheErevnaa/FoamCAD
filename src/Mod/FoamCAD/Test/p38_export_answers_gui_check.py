# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 21a: the answers of Export, the package and Publish to FoamMesh are readable in the window, in English
and in German, and none of them adds an Undo step.

Run: python Distribution/gui_evidence.py --script Test/p38_export_answers_gui_check.py
The model has a wall with its window, a hidden body, a body in a moved part, a Block > Fillet > Chamfer, and a linked
copy whose original is hidden. The ribbon buttons, the Export card and the package panel are used; only the answer of
the file dialog is put in. FoamMesh is not started: the launcher writes down what it is given.
"""
import faulthandler
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from job_wait import wait_idle  # noqa: E402
from Gui import commands_export, foammesh_handover as foammesh, i18n, notices, panel_publish  # noqa: E402
from Gui import preferences_page, ribbon, ribbon_spec, statusbar  # noqa: E402
from Gui.commands import session  # noqa: E402
from foamcad.facade import Actor, Command, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.publish import foammesh_handover as app  # noqa: E402

folder = Path(tempfile.mkdtemp())
SHOTS = Path(os.environ.get("P24_CHECK_EVIDENCE") or folder) / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
stacks = open(folder / "stacks.txt", "w")  # noqa: SIM115 - open as long as the watchdog runs
faulthandler.dump_traceback_later(240, exit=True, file=stacks)  # a hang ends this process, and only this one
window = Gui.getMainWindow()
failed, started = [], []

WORDS = {
    "en": {"out": "Not written: ", "why": "the hidden original of a linked copy", "hidden": "Written although hidden: Hid",
           "locked": "is read-only, so nothing was written; make it writable or choose another name",
           "nothing": "Nothing was written", "failed": "Export of locked.step failed"},
    "de": {"out": "Nicht geschrieben: ", "why": "das ausgeblendete Original einer verknüpften Kopie",
           "hidden": "Geschrieben, obwohl ausgeblendet: Hid",
           "locked": "ist schreibgeschützt, daher wurde nichts geschrieben; heben Sie den Schreibschutz auf oder "
                     "wählen Sie einen anderen Namen",
           "nothing": "nichts wurde geschrieben", "failed": "locked.step"}}


def check(label, ok, got=""):
    print("[%s] %s: %s" % ("PASS" if ok else "FAIL", label, got), flush=True)
    if not ok:
        failed.append(label)


def settle(ms=400):
    wait_idle()
    QtTest.QTest.qWait(ms)


def mm(value):
    return Quantity(float(value), "mm")


count = [0]


def run(doc, op, **params):
    """*op* through the document's own facade, as a tool of the window runs it."""
    held, count[0] = session(doc), count[0] + 1
    result = held.execute(Command(command_id=op, actor=Actor.USER, source=Source.GUI,
                                  expected_revision=held._graph.head, idempotency_key="answers-%d" % count[0],
                                  params=params))
    if not result.succeeded:
        raise RuntimeError("%s: %s" % (op, result.message))
    return doc.getObject(result.created[0].identifier) if result.created else None


def model():
    doc = App.newDocument("Answers")
    App.setActiveDocument(doc.Name)
    wall = run(doc, "CAD.BIM.WALL", start=[mm(0)] * 3, end=[mm(4000), mm(0), mm(0)])
    pane = run(doc, "CAD.BIM.OPENING", kind="window", wall=wall.Name, offset=mm(500))

    def box(name, y):
        obj = doc.addObject("Part::Box", name)
        obj.Length, obj.Width, obj.Height = 300, 200, 100
        obj.Placement.Base = App.Vector(0, y, 0)
        return obj

    hid, inner, original, block = box("Hid", 1000), box("Inner", 0), box("Original", 0), box("Block", 2000)
    held = doc.addObject("App::Part", "Held")
    held.addObject(inner)
    held.Placement = App.Placement(App.Vector(1500, 3000, 0), App.Rotation(App.Vector(0, 0, 1), 30))
    copy = doc.addObject("App::Link", "Copy")
    copy.LinkedObject, copy.Placement = original, App.Placement(App.Vector(1500, 1000, 0), App.Rotation())
    fillet = doc.addObject("Part::Fillet", "Rounded")
    fillet.Base, fillet.Edges = block, [(1, 10.0, 10.0)]
    doc.recompute()
    chamfer = doc.addObject("Part::Chamfer", "Bevelled")
    chamfer.Base, chamfer.Edges = fillet, [(8, 5.0, 5.0)]
    doc.recompute()
    for obj in (hid, original, block, fillet):
        obj.Visibility = False
    import Part  # noqa: PLC0415

    for index, obj in enumerate((wall, pane, hid, inner, copy, chamfer)):
        faces = len(Part.getShape(obj).Faces)
        run(doc, "SEM.SURFACE.CREATE", name="skin_" + obj.Name, role="wall",
            members=["%s.Face%d" % (obj.Name, n + 1) for n in range(faces)])
        run(doc, "SEM.VOLUME.CREATE", name="vol_" + obj.Name, members=[obj.Name],
            role="solid_volume" if index else "fluid_volume")
    doc.saveAs(str(folder / "Answers.foamcad"))
    settle()
    return doc


class Seen(QtCore.QTimer):
    """What the prompt zone of the status bar shows, how long, and whether the whole of it is drawn."""

    def __init__(self):
        super().__init__()
        self.lines = []
        self.timeout.connect(self.look)
        self.start(40)

    def look(self):
        label = statusbar._BODY[0]._foamcad_prompt
        text = label.text()
        need = label.fontMetrics().horizontalAdvance(text)
        whole = need <= label.contentsRect().width()
        if not self.lines or self.lines[-1][0] != text:
            self.lines.append([text, time.monotonic(), 0.0, whole, need, label.contentsRect().width(), label.toolTip()])
        line = self.lines[-1]
        line[2], line[3], line[5], line[6] = time.monotonic() - line[1], whole, label.contentsRect().width(), label.toolTip()

    def report(self):
        self.stop()
        for text, _at, long, whole, need, room, _tip in self.lines:
            print("    status bar %.1f s, %s (%d in %d px): %s" % (long, "whole" if whole else "CUT", need, room, text),
                  flush=True)
        return self.lines


TABS = {}


def press(command):
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    if not TABS:  # their places, read in English
        TABS.update({tabs.tabText(i): i for i in range(tabs.count())})
    tabs.setCurrentIndex(TABS[next(tab.label for tab, _g, b in ribbon_spec.iter_buttons() if b.action == command)])
    QtTest.QTest.qWait(300)
    QtTest.QTest.mouseClick(window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + command), QtCore.Qt.LeftButton)


def shot(name, widget=None):
    QtTest.QTest.qWait(150)
    (widget or window).grab().save(str(SHOTS / (name + ".png")))


def steps(doc):
    return doc.UndoCount, list(doc.UndoNames)


def told(code, label, words, lines, before):
    """Each of *words* reached the user: in the Notices list, and a status line that names it or leads to it."""
    new = [n.text for n in notices.NOTICES.items[before:]]
    for text in new:
        print("    notice: %s" % text, flush=True)
    for word in words:
        check("%s %s: the Notices say '%s'" % (code, label, word), any(word in text for text in new))
        check("%s %s: the status bar shows '%s', whole or whole in its tooltip, for 3 s" % (code, label, word),
              any(word in text and long > 3 or word in tip and long > 3
                  for text, _a, long, _w, _n, _r, tip in lines))


def export(code, doc, name, words, card=False):
    commands_export.inject_path(str(folder / name))
    before, had, seen = steps(doc), len(notices.NOTICES.items), Seen()
    if card:
        Gui.runCommand("FoamCAD_ExportWithOptions")
        settle()
        dock = next(d for d in window.findChildren(QtWidgets.QDockWidget)
                    if getattr(d, "_foamcad_apply_button", None) and d.isVisible())
        shot("%s-%s-card" % (code, name))
        QtTest.QTest.mouseClick(dock._foamcad_apply_button, QtCore.Qt.LeftButton)
    else:
        press("FoamCAD_Export")
    settle(4000)
    shot("%s-%s" % (code, name))
    told(code, name, words, seen.report(), had)
    check("%s %s: Undo is as it was" % (code, name), steps(doc) == before, (before, steps(doc)))


def exports(code, doc):
    words = WORDS[code]
    left = [words["out"] + "Original (" + words["why"], words["hidden"]]
    export(code, doc, code + ".step", left)
    check("%s: the STEP file is there" % code, (folder / (code + ".step")).exists())
    export(code, doc, code + ".stl", left, card=True)
    check("%s: the STL file is there" % code, (folder / (code + ".stl")).exists())
    locked = folder / "locked.step"
    if not locked.exists():
        locked.write_text("mine")
        os.chmod(locked, stat.S_IREAD)
    export(code, doc, "locked.step", [words["locked"], words["failed"]], card=True)
    check("%s: the read-only file is as it was" % code, locked.read_text() == "mine")


def cut_labels(root):
    """Labels of *root* whose text needs more room than they have."""
    out = []
    for w in root.findChildren(QtWidgets.QLabel):
        if w.isVisible() and w.text():
            need, room = ((w.heightForWidth(w.width()), w.height()) if w.wordWrap()
                          else (w.fontMetrics().horizontalAdvance(w.text()), w.width()))
            if need > room + 1:
                out.append((w.text()[:80], need, room))
    return out


def package(code, doc):
    words = WORDS[code]
    before = steps(doc)
    press("FoamCAD_PublishPackage")
    settle()
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADValidatePublish")
    for label, broken in (("package-half-way", True), ("package", False)):
        target = folder / (code + "-" + label)
        target.mkdir()
        dock._foamcad_directory.setText(str(target))
        validate = next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text().replace("&", "") in (
            "Validate", i18n.tr("Validate")))
        QtTest.QTest.mouseClick(validate, QtCore.Qt.LeftButton)
        settle()
        print("    gate: %s | %s" % (dock._foamcad_gate.text(), dock._foamcad_status.text()), flush=True)
        table = dock._foamcad_findings
        rows = [table.item(r, c).text() for r in range(table.rowCount()) for c in (2, 3)]
        print("    findings: %s" % rows, flush=True)
        check("%s %s: the gate and its findings speak the language" % (code, label), code == "en" or not re.search(
            r"\b(information|warning|the|is|of|name)\b", " ".join([dock._foamcad_gate.text(), *rows])))
        check("%s %s: Publish can be pressed" % (code, label), dock._foamcad_publish.isEnabled())
        if broken:  # the third file of the package cannot take its place
            locked = target / "manifest.json"
            locked.write_text("mine")
            os.chmod(locked, stat.S_IREAD)
        seen = Seen()
        QtTest.QTest.mouseClick(dock._foamcad_publish, QtCore.Qt.LeftButton)
        settle(3500)
        lines = seen.report()
        text = dock._foamcad_status.text()
        line = dock.findChild(QtWidgets.QLabel, "FoamCADStateText")
        scroll = dock.findChild(QtWidgets.QScrollArea, "FoamCADValidatePublishScroll")
        shot("%s-%s" % (code, label))
        print("    panel: %s" % text, flush=True)
        check("%s %s: the panel's texts are whole" % (code, label), not cut_labels(dock), cut_labels(dock))
        place = line.mapTo(scroll.viewport(), QtCore.QPoint(0, 0)).y()
        check("%s %s: the answer is in sight" % (code, label),
              0 <= place and place + line.height() <= scroll.viewport().height(),
              (place, line.height(), scroll.viewport().height()))
        if broken:
            check("%s %s: the reason is in the panel" % (code, label),
                  words["locked"].split(";")[0] in text and words["nothing"].lower() in text.lower() and "PUB." not in text,
                  text)
            check("%s %s: it does not speak of 0 findings" % (code, label), " 0 " not in " " + text, text)
            check("%s %s: it looks like a refusal" % (code, label), line.parent().toolTip() == i18n.tr(
                "The last action was refused; nothing changed."), line.parent().toolTip())
            check("%s %s: the folder is as it was" % (code, label), [p.name for p in target.iterdir()] == [locked.name]
                  and locked.read_text() == "mine", list(target.iterdir()))
        else:
            check("%s %s: the package is there" % (code, label), (target / "package.json").exists(),
                  [p.name for p in target.iterdir()])
            check("%s %s: the status bar says so" % (code, label), any(str(target) in tip for *_x, tip in lines))
    dock.close()
    check("%s package: Undo is as it was" % code, steps(doc) == before, (before, steps(doc)))


def hand_over(code, doc):
    for label in ("sent", "blocked"):
        decide = foammesh.model.publish_decision
        if label == "blocked":
            foammesh.model.publish_decision = lambda _v: decide({"findings": [dict(
                severity="blocking", message="region 'air': no point inside it could be proven")]})
        before, foammesh.LAST[0] = steps(doc), None
        started.clear()
        press("FoamCAD_PublishToFoamMesh")
        end = time.monotonic() + 40
        while foammesh.LAST[0] is None and time.monotonic() < end:
            settle(100)
        settle()
        foammesh.model.publish_decision = decide
        state, text = foammesh.LAST[0] or ("", "")
        box = next((b for b in window.findChildren(QtWidgets.QMessageBox, foammesh.OUTCOME_NAME) if b.isVisible()), None)
        print("    FoamMesh: %s: %s | %s" % (state, text, box and box.informativeText()), flush=True)
        check("%s FoamMesh %s: the answer" % (code, label), state == label, (state, started))
        check("%s FoamMesh %s: it speaks the language" % (code, label), {
            "en": {"sent": "Opening ", "blocked": "Not sent"}, "de": {"sent": "wird in", "blocked": "Nicht an"}
            }[code][label] in text, text)
        if label == "blocked":
            check("%s FoamMesh: the finding speaks the language" % code, box is not None and {
                "en": "Region 'air': no point", "de": "Bereich 'air': Es konnte kein Punkt"}[code] in box.text()
                + box.informativeText(), box and box.text() + box.informativeText())
        check("%s FoamMesh %s: its box is whole" % (code, label), box is not None and not cut_labels(box),
              box and cut_labels(box))
        if box is not None:
            shot("%s-foammesh-%s" % (code, label), box)
            box.close()
        check("%s FoamMesh %s: Undo is as it was" % (code, label), steps(doc) == before, (before, steps(doc)))


def words_of(dock):
    """What the package panel says beside names and paths; its choice combos hold the English word and draw another."""
    out = [dock.windowTitle()]
    for w in dock.findChildren(QtWidgets.QWidget):
        for read in ("text", "title", "placeholderText", "toolTip", "specialValueText"):
            if hasattr(w, read) and not isinstance(w, QtWidgets.QAbstractSpinBox) or read == "toolTip":
                out.append(getattr(w, read)())
        if isinstance(w, QtWidgets.QTableWidget):
            out += [w.horizontalHeaderItem(n).text() for n in range(w.columnCount())]
            out += [w.item(r, c).text() for r in range(w.rowCount()) for c in range(w.columnCount()) if w.item(r, c)]
    return {text for text in out if isinstance(text, str) and len(re.findall("[A-Za-z]{3,}", text)) and str(folder) not in text}


def language(code):
    """The interface language is changed in the preferences while the package panel is open."""
    params, had = App.ParamGet(i18n.PREF), i18n.preference_value()
    if code == "en":
        check("the window speaks en", i18n.set_language(""))
        ribbon.retranslate()
        return
    dock = panel_publish.show_publish_panel()
    dock._foamcad_options["project_id"].setText("kept")
    settle()
    english = words_of(dock)
    params.SetString(i18n.PREF_KEY, code)
    try:
        preferences_page._apply(App.ParamGet(preferences_page.ROOT).GetString("OperatingMode", "standard"))
    finally:
        params.SetString(i18n.PREF_KEY, had)
    settle()
    docks = window.findChildren(QtWidgets.QDockWidget, "FoamCADValidatePublish")
    check("the window speaks %s" % code, i18n.current_language() == code)
    check("%s: one package panel, in sight, with what was typed" % code, len(docks) == 1 and docks[0].isVisible()
          and docks[0]._foamcad_options["project_id"].text() == "kept", len(docks))
    same = sorted(english & words_of(docks[0]) - {"foamcad", "kept", "Manifest"})
    check("%s: no English is left in the package panel" % code, not same, same)
    shot("%s-panel-after-the-change" % code, docks[0])
    docks[0]._foamcad_options["project_id"].setText("")
    docks[0].close()


def main():
    launcher, find = foammesh.start_detached, app.find_foammesh
    fake = folder / "FoamMesh.exe"
    shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", fake)

    def record(args, _cwd=None):
        started.append([str(a) for a in args])

    foammesh.start_detached = app.LAUNCHER = record
    app.find_foammesh = lambda *_a, **_k: str(fake)
    try:
        window.resize(1280, 800)
        Gui.activateWorkbench("FoamCADModel")
        settle(1000)
        doc = model()
        for code in ("en", "de"):
            language(code)
            settle()
            for part in (exports, package, hand_over):
                try:
                    part(code, doc)
                except Exception:  # noqa: BLE001 - the next part still runs
                    check("%s %s ran to its end" % (code, part.__name__), False, traceback.format_exc())
    except Exception:  # noqa: BLE001
        check("the check ran to its end", False, traceback.format_exc())
    finally:
        i18n.set_language("")
        foammesh.start_detached = app.LAUNCHER = launcher
        app.find_foammesh = find
    faulthandler.cancel_dump_traceback_later()
    print("P38 EXPORT ANSWERS: %d failed" % len(failed), flush=True)
    if failed:
        raise RuntimeError("; ".join(failed))


main()
