# SPDX-License-Identifier: LGPL-2.1-or-later
"""Publish to FoamMesh from the window: the file FoamMesh opens holds what the window shows.

F-11-17: the value typed in an open Pull form is applied first, then checked, saved and sent, in one press.
F-11-21: a body with a Cell-Zone Intent on it (made with the ribbon tool) is one body.
F-11-14: a model with a rotating region is sent. F-11-18: the box names a body that has no region.
Erevnaa.AI's folder for requests stands in for FoamMesh, so nothing is started.

Run: Distribution/gui_evidence.py --script Test/p38_publish_window_gui_check.py
"""
import glob
import json
import os
import sys
import tempfile
import threading
import time
import traceback

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtTest, QtWidgets
from PySide6.QtCore import Qt

sys.path.insert(0, os.path.join(App.getHomePath(), "Mod", "FoamCAD", "Test"))
from job_wait import resolve, wait_idle  # noqa: E402

from Gui import foammesh_handover as handover, i18n, options_host  # noqa: E402
from Gui.commands import invoke  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from foamcad.publish.foammesh_container import open_document_zip  # noqa: E402
import _qt_live  # noqa: E402

FOLDER = tempfile.mkdtemp()
V = App.Vector


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)


def end_itself():
    time.sleep(300)
    print("[FAIL] ended by itself", flush=True)
    os._exit(9)


def settle(seconds=0.5):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    wait_idle()


def do(command, **params):
    result = resolve(invoke(command, **params))
    settle(0.3)
    if not result.succeeded:
        raise RuntimeError("%s: %s" % (command, result.message))
    return result


def publish(limit=60):
    """Press the button; (state, text, details) of the box, and the hand-over in the saved file."""
    handover.LAST[0] = None
    Gui.runCommand("FoamCAD_PublishToFoamMesh", 0)
    end = time.time() + limit
    while time.time() < end and not handover.LAST[0]:
        settle(0.2)
        for request in glob.glob(os.path.join(FOLDER, "*.request.json")):
            answer = request.replace(".request.json", ".answer.json")
            if not os.path.exists(answer):
                with open(request, encoding="utf-8") as f:
                    number = json.load(f)["id"]
                with open(answer, "w", encoding="utf-8") as f:
                    json.dump({"version": 1, "id": number, "ok": True, "code": "ok", "message": ""}, f)
    settle(0.5)
    details = ""
    for box in _qt_live.top_level_widgets():
        if isinstance(box, QtWidgets.QMessageBox) and box.isVisible():
            details = box.detailedText()
            box.accept()
    settle(0.3)
    with open_document_zip(App.ActiveDocument.FileName) as z:
        found = [n for n in z.namelist() if n.endswith("handoff.json")]
        data = json.loads(z.read(found[0]).decode("utf-8")) if found else {}
    return handover.LAST[0] or ("no answer", ""), details, data


def model(name):
    doc = App.newDocument(name)
    doc.addObject("Part::Feature", "Air").Shape = Part.makeBox(100, 50, 40)
    doc.recompute()
    settle()
    do("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=["Air.Face1"])
    do("SEM.SURFACE.CREATE", name="outlet", role="outlet", members=["Air.Face2"])
    do("SEM.SURFACE.CREATE", name="wall", role="wall", members=["Air.Face%d" % i for i in (3, 4, 5, 6)])
    do("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Air"])
    doc.saveAs(os.path.join(FOLDER, name + ".foamcad"))
    settle(1)
    return doc


def options():
    return next((d for d in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget, options_host.DOCK_NAME) if d.isVisible()), None)


def open_tool(doc, command, *sub):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "Air", *sub)
    settle()
    options_host.launched(True)
    Gui.runCommand(command, 0)
    settle(1.5)
    return options()


def type_in(form, field, text):
    box = form._foamcad_fields[field][0]
    box.setFocus()
    box.selectAll()
    QtTest.QTest.keyClicks(box, text)
    settle(0.8)
    return box


def end_x(data):
    return max((s["centroid"][0] for s in data.get("surfaces", ()) if s.get("centroid")), default=0) * 1000


def open_value():
    doc = model("OpenValue")
    state, _details, data = publish()
    check("control: no tool open: sent, the outlet at 100", state[0] == "sent" and abs(end_x(data) - 100) < 1e-3, (state, end_x(data)))
    form = open_tool(doc, "FoamCAD_Pull", "Face2")
    if not check_form(form, "distance"):
        return
    type_in(form, "distance", "20")
    state, _details, data = publish()
    check("F-11-17 a value typed in the open Pull form: sent", state[0] == "sent", state)
    check("F-11-17 the file sent has the outlet at 120", abs(end_x(data) - 120) < 1e-3, end_x(data))
    check("F-11-17 no form stays open and the document is saved", options() is None and not Gui.getDocument(doc.Name).Modified)
    open_tool(doc, "FoamCAD_Pull", "Face2")
    steps = doc.UndoCount
    state, _details, data = publish()
    check("control: a form with nothing typed: sent, no step more", state[0] == "sent" and doc.UndoCount == steps
          and abs(end_x(data) - 120) < 1e-3, (state, doc.UndoCount - steps, end_x(data)))


def done_only():
    """A tool that only Done applies: nothing is sent, and its panel stays."""
    doc = model("DoneOnly")
    form = open_tool(doc, "FoamCAD_Shell", "Face2")
    if not check_form(form, "thickness"):
        return
    type_in(form, "thickness", "3")
    state, _details, _data = publish()
    check("F-11-17 a value that only Done applies: nothing sent, and the box says it",
          state[0] == "refused" and "Done" in state[1], state)
    check("F-11-17 its panel stays open, the model is as it was", options() is not None
          and abs(doc.getObject("Air").Shape.Volume - 200000) < 1e-3)


def check_form(form, field):
    ok = form is not None and field in getattr(form, "_foamcad_fields", {})
    if not ok:
        check("the form with the field %s is open" % field, False)
    return ok


def intent():
    doc = model("Intent")
    form = open_tool(doc, "FoamCAD_CellZoneIntent")
    if not check_form(form, "name"):
        return
    box = type_in(form, "name", "zone_a")
    QtTest.QTest.keyClick(box, Qt.Key_Return)
    settle(2)
    doc.addObject("Part::Feature", "Rib").Shape = Part.makeBox(10, 10, 10, V(300, 0, 0))
    doc.recompute()
    settle()
    state, details, data = publish()
    bodies = [(b["name"], len(b["boundarySurfaces"])) for b in data.get("bodies", ())]
    check("F-11-21 Cell-Zone Intent on the volume: one body with its surfaces", state[0] == "sent" and bodies == [("air", 3)], (state, bodies))
    check("F-11-21 the box says what became of the second name", "zone_a" in details and "air" in details, details)
    check("F-11-18 the box names the body without a region", "Rib" in details, details)


def rotating():
    doc = model("Rotating")
    do("CFD.ROTATING_REGION", fluid="Air", radius=Quantity(10.0, "mm"), height=Quantity(20.0, "mm"),
       base=[Quantity(v, "mm") for v in (50.0, 25.0, 10.0)], axis=[0, 0, 1])
    settle(1)
    state, details, data = publish()
    check("F-11-14 a model with a rotating region is sent", state[0] == "sent" and sorted(b["role"] for b in data.get("bodies", ()))
          == ["rotating", "stationary"], (state, details, [(b["name"], b["role"]) for b in data.get("bodies", ())]))
    check("F-11-14 the package has the sliding pair", len(data.get("pairs", ())) == 1, data.get("pairs"))


def contact():
    """CHT Contact from the ribbon on two touching bodies; before it, the box warns, in German too."""
    doc = App.newDocument("Contact")
    doc.addObject("Part::Feature", "Air").Shape = Part.makeBox(100, 50, 40)
    doc.addObject("Part::Feature", "Plate").Shape = Part.makeBox(100, 50, 10, V(0, 0, -10))
    doc.recompute()
    settle()
    do("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Air"])
    do("SEM.VOLUME.CREATE", name="plate", role="solid_volume", members=["Plate"])
    do("SEM.SURFACE.CREATE", name="air_wall", role="wall", remainder_of=["Air"])
    do("SEM.SURFACE.CREATE", name="plate_wall", role="wall", remainder_of=["Plate"])
    doc.saveAs(os.path.join(FOLDER, "Contact.foamcad"))
    settle(1)
    i18n.set_language("de")
    settle(1)
    state, details, data = publish()
    i18n.set_language("")
    settle(1)
    check("F-11-19 bodies that only touch: sent without a pair, with a warning in German",
          state[0] == "sent" and not data.get("pairs") and "CHT" in details and "touch" not in details, (state, details))
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "Air")
    Gui.Selection.addSelection(doc.Name, "Plate")
    settle()
    options_host.launched(True)
    Gui.runCommand("FoamCAD_ChtSplit", 0)
    settle(1.5)
    form = options()
    if not check_form(form, "tolerance"):
        return
    for _press in range(2):  # nothing was typed: the first Enter asks, the second applies
        if options() is not None:
            QtTest.QTest.keyClick(form._foamcad_fields["tolerance"][0], Qt.Key_Return)
            settle(2)
    state, details, data = publish()
    pairs = data.get("pairs", ())
    names = {b["id"]: b["name"] for b in data.get("bodies", ())}
    check("F-11-19 after CHT Contact: sent with the pair of air and plate, no warning", state[0] == "sent" and len(pairs) == 1
          and {names.get(pairs[0]["regionA"]), names.get(pairs[0]["regionB"])} == {"air", "plate"} and not details,
          (state, details, pairs))


threading.Thread(target=end_itself, daemon=True).start()
before = os.environ.get("EREVNAA_OPEN_REQUESTS")
os.environ["EREVNAA_OPEN_REQUESTS"] = FOLDER
try:
    for part in (open_value, done_only, intent, rotating, contact):
        try:
            part()
        except Exception:  # noqa: BLE001 - one broken part must not hide the others
            check(part.__name__ + " ran to its end", False, traceback.format_exc()[-900:])
finally:
    if before is None:
        os.environ.pop("EREVNAA_OPEN_REQUESTS")
    else:
        os.environ["EREVNAA_OPEN_REQUESTS"] = before
    for doc_name in list(App.listDocuments()):
        App.closeDocument(doc_name)
