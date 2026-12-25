# SPDX-License-Identifier: LGPL-2.1-or-later
"""The refused hand-over in the window, in English and in German (F-11-27, F-16-16).

A fillet that could not be rebuilt, then a fluid whose pipe changed after the extraction. For each: Publish to FoamMesh
says which body and why, in the language of the window, and nothing is started or saved; the package panel lists the same
finding and Publish cannot be pressed; the package inside the saved file is marked as failed and holds no geometry.
Undo of the change hands everything over again.

Run: python Distribution/gui_evidence.py --script Test/p38_refused_handover_gui_check.py
"""
import faulthandler
import json
import os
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
from Gui import foammesh_handover as foammesh, i18n, ribbon, ribbon_spec  # noqa: E402
from Gui.commands import session  # noqa: E402
from foamcad.facade import Actor, Command, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.publish import foammesh_container, foammesh_handoff  # noqa: E402

folder = Path(tempfile.mkdtemp())
SHOTS = Path(os.environ.get("P24_CHECK_EVIDENCE") or folder) / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
stacks = open(folder / "stacks.txt", "w")  # noqa: SIM115 - open as long as the watchdog runs
faulthandler.dump_traceback_later(240, exit=True, file=stacks)  # a hang ends this process, and only this one
window = Gui.getMainWindow()
failed, handed, count, TABS = [], [], [0], {}

SAID = {"failed": {"en": ["Round", "could not be rebuilt"], "de": ["Round", "neu berechnet"]},
        "stale": {"en": ["Fluid", "Pipe", "is out of date", "Next: "],
                  "de": ["Fluid", "Pipe", "ist veraltet", "Nächster Schritt: "]}}
NOT_SENT = {"en": "Not sent to FoamMesh, and not saved", "de": "Nicht an"}
CODE = {"failed": "BODY_REBUILD_FAILED", "stale": "STALE_FLUID"}


def check(label, ok, got=""):
    print("[%s] %s: %s" % ("PASS" if ok else "FAIL", label, got), flush=True)
    if not ok:
        failed.append(label)


def settle(ms=400):
    wait_idle()
    QtTest.QTest.qWait(ms)


def mm(value):
    return Quantity(float(value), "mm")


def run(doc, op, **params):
    """*op* through the document's own facade, as a tool of the window runs it."""
    held, count[0] = session(doc), count[0] + 1
    result = held.execute(Command(command_id=op, actor=Actor.USER, source=Source.GUI,
                                  expected_revision=held._graph.head, idempotency_key="refused-%d" % count[0],
                                  params=params))
    if not (result.succeeded or result.needs_review):
        raise RuntimeError("%s: %s" % (op, result.message))


def press(command):
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    if not TABS:  # their places, read in English
        TABS.update({tabs.tabText(i): i for i in range(tabs.count())})
    tabs.setCurrentIndex(TABS[next(tab.label for tab, _g, b in ribbon_spec.iter_buttons() if b.action == command)])
    QtTest.QTest.qWait(300)
    QtTest.QTest.mouseClick(window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + command), QtCore.Qt.LeftButton)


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


def model(name):
    import Part  # noqa: PLC0415

    doc = App.newDocument(name)
    App.setActiveDocument(doc.Name)
    if name == "failed":
        block = doc.addObject("Part::Box", "Block")
        block.Length = block.Width = block.Height = 20
        body = doc.addObject("Part::Fillet", "Round")
        body.Base, body.Edges = block, [(1, 2.0, 2.0)]
        doc.recompute()
        block.Visibility = False
    else:
        pipe = doc.addObject("Part::Feature", "Pipe")
        pipe.Shape = Part.makeCylinder(20, 100).cut(Part.makeCylinder(15, 100))
        doc.recompute()
        run(doc, "CFD.CAP_ALL_OPENINGS", walls=["Pipe"])
        body = doc.getObject("Fluid")
    # Cap All has named the two ends of the fluid
    run(doc, "SEM.SURFACE.CREATE", name="skin", role="wall", members=[
        "%s.Face%d" % (body.Name, n + 1) for n, face in enumerate(body.Shape.Faces)
        if name == "failed" or "Cylinder" in face.Surface.TypeId])
    if name == "failed":
        run(doc, "SEM.VOLUME.CREATE", name="inside", members=[body.Name], role="fluid_volume")
    Gui.SendMsgToActiveView("ViewFit")
    doc.saveAs(str(folder / (name + ".foamcad")))
    settle(800)
    return doc


def change(doc):
    doc.openTransaction("Change")
    if doc.getObject("Round"):
        doc.Round.Edges = [(1, 30.0, 30.0)]
    else:
        import Part  # noqa: PLC0415

        doc.Pipe.Shape = Part.makeCylinder(20, 100).cut(Part.makeCylinder(12, 100))
    doc.commitTransaction()
    doc.recompute()
    settle()


def hand_over():
    foammesh.LAST[0] = None
    handed.clear()
    press("FoamCAD_PublishToFoamMesh")
    end = time.monotonic() + 40
    while foammesh.LAST[0] is None and time.monotonic() < end:
        settle(100)
    settle()
    box = next((b for b in window.findChildren(QtWidgets.QMessageBox, foammesh.OUTCOME_NAME) if b.isVisible()), None)
    return (*(foammesh.LAST[0] or ("", "")), box)


def refused(kind, code, doc):
    label = "%s %s" % (code, kind)
    stamp = os.stat(doc.FileName).st_mtime_ns
    state, text, box = hand_over()
    told = box.informativeText() if box else ""
    print("    FoamMesh: %s: %s\n      %s" % (state, text, told), flush=True)
    check(label + ": Publish to FoamMesh is refused, nothing is handed over", state == "blocked" and not handed, state)
    check(label + ": the file is as it was", os.stat(doc.FileName).st_mtime_ns == stamp)
    check(label + ": the box speaks the language", NOT_SENT[code] in text, text)
    check(label + ": it names the body and the reason", all(word in told for word in SAID[kind][code]), told)
    check(label + ": the box is whole", box is not None and not cut_labels(box), box and cut_labels(box))
    if box is not None:
        QtTest.QTest.qWait(150)
        box.grab().save(str(SHOTS / ("%s-%s-foammesh.png" % (code, kind))))
        box.close()
    press("FoamCAD_PublishPackage")
    settle(1200)
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADValidatePublish")
    table = dock._foamcad_findings
    rows = [[table.item(r, c).text() if table.item(r, c) else "" for c in range(table.columnCount())]
            for r in range(table.rowCount())]
    for row in rows:
        print("    panel: %s" % " | ".join(row), flush=True)
    print("    gate: %s | %s" % (dock._foamcad_gate.text(), dock._foamcad_status.text()), flush=True)
    window.grab().save(str(SHOTS / ("%s-%s-panel.png" % (code, kind))))
    check(label + ": the panel lists it, in the language", any(
        all(word in " ".join(row) for word in SAID[kind][code]) for row in rows), rows)
    check(label + ": Publish cannot be pressed", not dock._foamcad_publish.isEnabled())
    check(label + ": the panel's texts are whole", not cut_labels(dock), cut_labels(dock))
    dock.close()


def saved(doc):
    """What the saved file carries for FoamMesh: (status, codes, files)."""
    Gui.runCommand("Std_Save")
    settle(1500)
    with foammesh_container.open_document_zip(doc.FileName) as archive:
        names = [n for n in archive.namelist() if n.startswith("FoamMesh/") and not n.endswith("/")]
        record = json.loads(archive.read(next(n for n in names if n.endswith(foammesh_handoff.HANDOFF_FILE))))
    found = record["validation"]
    return found["status"], [f["code"] for f in found["findings"]], names


def main():
    real = foammesh._handover
    foammesh._handover = lambda path, _w: (handed.append(path), foammesh._finish("sent", "info", "intercepted"))
    try:
        window.resize(1280, 800)
        Gui.activateWorkbench("FoamCADModel")
        settle(1000)
        for kind in ("failed", "stale"):
            try:
                doc = model(kind)
                before = saved(doc)
                check(kind + ": before, the file carries geometry", before[0] != "failed" and len(before[2]) > 1, before)
                change(doc)
                for code in ("en", "de"):
                    i18n.set_language("" if code == "en" else code)
                    ribbon.retranslate()
                    settle()
                    refused(kind, code, doc)
                i18n.set_language("")
                ribbon.retranslate()
                after = saved(doc)
                check(kind + ": the saved file's package is failed, without geometry",
                      after[0] == "failed" and CODE[kind] in after[1] and len(after[2]) == 1, after)
                doc.undo()
                doc.recompute()
                settle()
                state, text, box = hand_over()
                check(kind + ": undone, it is handed over", state == "sent" and bool(handed),
                      (state, text, box and box.informativeText()))
                if box is not None:
                    box.close()
            except Exception:  # noqa: BLE001 - the next part still runs
                check(kind + " ran to its end", False, traceback.format_exc())
    finally:
        i18n.set_language("")
        foammesh._handover = real
    faulthandler.cancel_dump_traceback_later()
    print("P38 REFUSED HANDOVER: %d failed" % len(failed), flush=True)
    if failed:
        raise RuntimeError("; ".join(failed))


main()
