# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISSUE-22 carry-over, through the real Import and Pull commands in the GUI.

- Import STEP: "Merge into one body" disables "Keep assembly structure" and
  says why in its tooltip.
- Import STEP (structured and flat): the file's edge colours reach the view
  (`LineColorArray`); a repeated part imports as App::Link occurrences, and
  an occurrence colour given to the import's colour pass shows on that link
  only (`getElementColors`).
- Import IGES: a nested group file keeps its group names.
- Pull on a face of a feature inside a PartDesign Body (picked as a 3D click
  gives it, Body + "Box.FaceN"): the result is the Body's Tip, a valid solid.

The file dialog is the only thing replaced: it returns the fixture path.

Run:  python Distribution/gui_evidence.py --script Test/import_carryover_gui_check.py
"""
from job_wait import resolve  # noqa: E402
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtTest

from Gui import options_host

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from import_edge_colours_step import write as write_fixture  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="foamcad_carry_gui_"))
FIXTURE = write_fixture(WORK)
failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def wait(ms=300):
    QtTest.QTest.qWait(ms)


class _Dialog:
    path = ""

    @staticmethod
    def getOpenFileName(*_args, **_kw):
        return _Dialog.path, ""


class _FakeGui:
    QFileDialog = _Dialog


for module in list(sys.modules.values()):
    if getattr(module, "link_merge_and_structure", None) and getattr(module, "_qt", None):
        real = module._qt
        module._qt = (lambda real=real: (real()[0], _FakeGui))
# BUG-3159: the Import commands ask options_host.file_dialog for the file now; replacing only the old seam left the
# native file dialog open and the session hung until its limit
options_host.file_dialog = lambda *_args, **_kw: _Dialog.path


def open_import(command, path, doc_name):
    doc = App.newDocument(doc_name)
    _Dialog.path = str(path)
    Gui.runCommand(command)
    wait(300)
    return doc, options_host._find()


def rgb(colour):
    return tuple(round(v, 3) for v in tuple(colour)[:3])


def import_report(result):
    return next(a.payload for a in result.artifacts if a.kind == "import_report")


# ------------------------------------------------ merge disables structure
doc, dock = open_import("FoamCAD_ImportStep", FIXTURE, "CarryMerge")
fields = dock._foamcad_fields
merge, structure = fields["merge"][0], fields["structure"][0]
check(structure.isEnabled(), "structure is enabled while merge is off")
merge.setChecked(True)
wait(100)
check(not structure.isEnabled(), "Merge into one body disables Keep assembly structure")
check("Merge" in structure.toolTip(), "the disabled option says why: " + structure.toolTip())
merge.setChecked(False)
wait(100)
check(structure.isEnabled(), "turning merge off enables structure again")
dock._foamcad_close_button.click() if hasattr(dock, "_foamcad_close_button") else dock.hide()
wait(100)
App.closeDocument(doc.Name)

# ------------------------------------------------ edge colours (both reads)
for structured in (True, False):
    tag = "structured" if structured else "flat"
    doc, dock = open_import("FoamCAD_ImportStep", FIXTURE, "CarryEdges" + tag.title())
    dock._foamcad_fields["structure"][0].setChecked(structured)
    result = resolve(dock._foamcad_apply())
    wait(800)
    check(result is not None and result.succeeded, tag + ": Import STEP applied")
    report = import_report(result) if result is not None else {}
    edges = report.get("edge_colours", {})
    check(len(edges) == 2, "%s: two bodies have file edge colours (%s)" % (tag, sorted(edges)))
    for name in edges:
        obj = doc.getObject(name)
        shown = [rgb(c) for c in obj.ViewObject.LineColorArray]
        check(len(shown) == len(obj.Shape.Edges),
              "%s: %s shows one colour per edge (%d)" % (tag, obj.Label, len(shown)))
        # A flat read labels both by the file name; the Plate has 12 edges, the Pin 3.
        if len(obj.Shape.Edges) == 12:
            check(shown.count((1.0, 0.0, 0.0)) == 4, "%s: Plate shows 4 red edges" % tag)
        else:
            check(set(shown) == {(0.0, 1.0, 0.0)}, "%s: Pin shows green edges %s" % (tag, set(shown)))
    Gui.activeDocument().activeView().viewAxonometric()
    Gui.SendMsgToActiveView("ViewFit")
    wait(300)
    Gui.getMainWindow().grab().save(str(WORK / ("edges-%s.png" % tag)))
    App.closeDocument(doc.Name)

# ------------------------------------------------ link occurrence colours
src = App.newDocument("CarryLinkSource")
asm = src.addObject("App::Part", "Asm")
bolt = src.addObject("Part::Feature", "Bolt")
bolt.Shape = Part.makeBox(5, 5, 20)
asm.addObject(bolt)
for i in (1, 2):
    link = src.addObject("App::Link", "Bolt%d" % i)
    link.LinkedObject = bolt
    link.Placement.Base = App.Vector(20 * i, 0, 0)
    asm.addObject(link)
src.recompute()
bolt.ViewObject.ShapeAppearance = [App.Material(DiffuseColor=(0.8, 0.2, 0.1))]
wait(100)
repeated = WORK / "repeated.step"
import ImportGui  # noqa: E402

ImportGui.export([asm], str(repeated))
App.closeDocument(src.Name)
doc, dock = open_import("FoamCAD_ImportStep", repeated, "CarryLinks")
# BUG-3159: Import remembers its options (2C.5); the flat read above left Keep assembly structure off, so this
# read asks for the structure it checks
dock._foamcad_fields["structure"][0].setChecked(True)
result = resolve(dock._foamcad_apply())
wait(800)
check(result is not None and result.succeeded, "links: Import STEP applied")
links = [o for o in doc.Objects if o.isDerivedFrom("App::Link")]
check(len(links) >= 2, "links: repeated parts are App::Links (%d)" % len(links))
report_colours = import_report(result).get("colours", {}) if result is not None else {}
check(not any(report_colours.get(link.Name) for link in links)
      and not any(link.ViewObject.getElementColors() for link in links),
      "links: occurrences without their own file colour show their part's")
# No writer at hand (FoamCAD's or OCCT's) puts an occurrence colour the reader
# returns per instance, so the colour an instance-coloured file would report
# is handed to the command's own colour pass for one link of this import.
if len(links) >= 2:
    from Gui.commands_document import apply_structure_colours

    own, other = links[0], links[1]
    apply_structure_colours(doc, {own.Name: [(0.0, 0.0, 1.0)]})
    wait(300)
    shown = own.ViewObject.getElementColors()
    check(shown and all(rgb(c) == (0.0, 0.0, 1.0) for c in shown.values()),
          "links: %s shows its own colour (%s)" % (own.Label, shown))
    check(not other.ViewObject.getElementColors(),
          "links: %s keeps its part's colour" % other.Label)
Gui.SendMsgToActiveView("ViewFit")
wait(300)
Gui.getMainWindow().grab().save(str(WORK / "links.png"))
App.closeDocument(doc.Name)

# ------------------------------------------------ nested IGES
from import_carryover_check import nest_iges  # noqa: E402  (main() does not run on import)

flat = WORK / "flat.igs"
Part.makeCompound([Part.makeBox(10, 10, 10, App.Vector(x, 0, 0)) for x in (0, 20, 50)]).exportIges(str(flat))
nested = WORK / "nested.igs"
nested.write_text(nest_iges(flat.read_text(), "Frame", ["Rib", "Spar", "Hub"], [0, 1], "Wing", "Empty"))
doc, dock = open_import("FoamCAD_ImportIges", nested, "CarryIges")
# BUG-3159: Import remembers its options (2C.5); the flat read above left Keep assembly structure off, so this
# read asks for the structure it checks
dock._foamcad_fields["structure"][0].setChecked(True)
result = resolve(dock._foamcad_apply())
wait(800)
check(result is not None and result.succeeded, "IGES: nested Import IGES applied")
labels = {o.Label for o in doc.Objects}
check({"FRAME", "WING", "RIB", "SPAR", "HUB"} <= labels and "EMPTY" not in labels,
      "IGES: group and body names kept (%s)" % sorted(labels))
wing = next((o for o in doc.Objects if o.Label == "WING"), None)
check(wing is not None and sorted(o.Label for o in wing.Group) == ["RIB", "SPAR"],
      "IGES: WING holds RIB and SPAR")
App.closeDocument(doc.Name)

# ------------------------------------------------ Pull inside a Body
doc = App.newDocument("CarryBody")
body = doc.addObject("PartDesign::Body", "Body")
box = doc.addObject("PartDesign::AdditiveBox", "Box")
body.addObject(box)
body.Placement.Base = App.Vector(100, 0, 0)
doc.recompute()
box_faces = box.Shape.Faces
top = 1 + max(range(len(box_faces)), key=lambda i: box_faces[i].CenterOfMass.z)
Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, body.Name, "%s.Face%d" % (box.Name, top))
print("[INFO] selection: %s" % [(s.Object.Name, s.SubElementNames) for s in Gui.Selection.getSelectionEx("", 0)], flush=True)
Gui.runCommand("FoamCAD_Pull")
wait(300)
dock = options_host._find()
check(dock is not None, "Body: Pull opened its options")
if dock is not None:
    dock._foamcad_fields["distance"][0].setValue(5.0)
    wait(300)
    undo_before = len(doc.UndoNames)
    result = resolve(dock._foamcad_apply())
    wait(500)
    check(result is not None and result.succeeded, "Body: Pull applied")
    # BUG-3680/3919: a face edit on a Body's tip is made on the Body, in its placement: a Direct Edit node outside
    # it that hides the Body; the Body keeps its features and Tip (import_carryover_check.py)
    edit = doc.getObject(result.created[0].identifier) if result.created else None
    check(edit is not None and edit.TypeId == "Part::FeaturePython" and getattr(edit, "Base", None) == body,
          "Body: the Pull is a Direct Edit node on the Body (%s %s)" % (edit and edit.Name, edit and edit.TypeId))
    check(edit not in body.Group and body.Tip == box and not body.Visibility and edit.Visibility,
          "Body: the Body keeps its features and Tip; the Pull is shown in its place (%s)" % body.Tip.Name)
    shape = edit.Shape if edit is not None else body.Shape
    check(shape.isValid() and len(shape.Solids) == 1 and abs(shape.Volume - 1500) < 1e-6,
          "Body: one valid solid of 10x10x15 (%.3f)" % shape.Volume)
    check(abs(shape.BoundBox.XMin - 100) < 1e-6 and abs(shape.BoundBox.ZMax - 15) < 1e-6,
          "Body: grew in place (%s)" % shape.BoundBox)
    check(len(doc.UndoNames) == undo_before + 1, "Body: one undo step")
    Gui.SendMsgToActiveView("ViewFit")
    wait(300)
    Gui.getMainWindow().grab().save(str(WORK / "body-pull.png"))
    doc.undo()
    wait(200)
    check(body.Tip == box and abs(body.Shape.Volume - 1000) < 1e-6,
          "Body: undo restores the box as Tip (%s)" % body.Tip.Name)
App.closeDocument(doc.Name)

print("[INFO] screenshots: %s" % WORK, flush=True)
print("IMPORT CARRYOVER GUI: %s failures" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
