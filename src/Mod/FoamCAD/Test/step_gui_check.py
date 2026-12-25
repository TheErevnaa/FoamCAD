# SPDX-License-Identifier: LGPL-2.1-or-later
"""G1 STEP import, through the real File > Import STEP command (IO-3, IO-4, CR-14).

A nested, repeated, coloured assembly is written to a STEP file (the same
fixture as Test/step_roundtrip_check.py), then:

- File > Import STEP with the options untouched: "Keep assembly structure" is
  ticked by default, the model tree shows the file's assemblies, the bodies
  carry the file's colours in the viewport (ViewObject), repeated parts are
  links;
- the imported assembly exported again and compared with the independent
  readers (`step_compare`) is lossless, and re-importing that file through the
  GUI shows the same names and colours;
- unticking "Keep assembly structure" gives the flat import.

The file dialog is the only thing replaced: it returns the fixture path.

Run:  python Distribution/gui_evidence.py --script Test/step_gui_check.py
"""
from job_wait import resolve  # noqa: E402
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtTest, QtWidgets

from Gui import options_host

from foamcad.cad import appearance_style, step_compare
from foamcad.prep.handlers import set_file_colours, set_file_face_names
from foamcad.publish.handlers import write_xcaf

WORK = Path(tempfile.mkdtemp(prefix="foamcad_step_gui_"))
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
# BUG-3161: the Import commands ask options_host.file_dialog for the file now; replacing only the old seam left the
# native file dialog open and the session hung until its limit
options_host.file_dialog = lambda *_args, **_kw: _Dialog.path


def rgb(colour):
    return tuple(round(v, 2) for v in tuple(colour)[:3])


def tree_labels():
    """Every label the model tree widgets show."""
    labels = set()
    for tree in Gui.getMainWindow().findChildren(QtWidgets.QTreeWidget):
        tree.expandAll()
        QtTest.QTest.qWait(150)
        stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            try:
                if item is None:
                    continue
                labels.add(item.text(0))
                stack.extend(item.child(i) for i in range(item.childCount()))
            except RuntimeError:  # the tree rebuilt this item while it was read
                continue
    return labels


def import_with_dialog(path, doc_name, structure=None):
    doc = App.newDocument(doc_name)
    _Dialog.path = str(path)
    Gui.runCommand("FoamCAD_ImportStep")
    wait(300)
    dock = options_host._find()
    if structure is not None:
        dock._foamcad_fields["structure"][0].setChecked(structure)
    default_structure = dock._foamcad_fields["structure"][0].isChecked()
    result = resolve(dock._foamcad_apply())
    wait(1000)
    return doc, result, default_structure


def find(doc, label, kind="Part::Feature"):
    return next((o for o in doc.Objects if o.Label == label and o.isDerivedFrom(kind)), None)


def faces_rgb(obj):
    view = obj.ViewObject
    colours = [rgb(c) for c in appearance_style.face_colours(view)]  # DiffuseColor or 1.1 ShapeAppearance
    return colours * len(obj.Shape.Faces) if len(colours) == 1 else colours


# ---------------------------------------------------------------- the fixture
src = App.newDocument("StepGuiSource")
plate = src.addObject("Part::Feature", "Plate")
plate.Shape = Part.makeBox(100, 50, 5)
bolt = src.addObject("Part::Feature", "Bolt")
bolt.Shape = Part.makeCylinder(3, 20)
machine = src.addObject("App::Part", "Machine")
fastener = src.addObject("App::Part", "Fastener")
fastener.Placement = App.Placement(App.Vector(20, 10, 5), App.Rotation(App.Vector(0, 0, 1), 30))
machine.addObject(plate)
machine.addObject(fastener)
fastener.addObject(bolt)
for i, (x, y) in enumerate(((60, 10), (80, 30)), 2):
    link = src.addObject("App::Link", "Fastener%d" % i)
    link.LinkedObject = fastener
    link.Placement = App.Placement(App.Vector(x, y, 5), App.Rotation(App.Vector(0, 0, 1), 90 * (i - 1)))
    machine.addObject(link)
set_file_colours(plate, [(1.0, 0.0, 0.0, 1.0)] * len(plate.Shape.Faces))
set_file_colours(bolt, [(0.0, 0.0, 1.0, 1.0)] + [(0.0, 1.0, 0.0, 1.0)] * (len(bolt.Shape.Faces) - 1))
set_file_face_names(bolt, ["shank"] + [""] * (len(bolt.Shape.Faces) - 1))
src.recompute()
fixture = WORK / "machine.step"
write_xcaf([machine], str(fixture))
App.closeDocument(src.Name)
check(fixture.exists() and fixture.stat().st_size > 0, "fixture STEP written (%d bytes)" % fixture.stat().st_size)

# --------------------------------------------- File > Import STEP, defaults
doc, result, default_structure = import_with_dialog(fixture, "StepGuiDefault")
check(default_structure, "Import STEP: 'Keep assembly structure' is ticked by default")
check(result is not None and result.succeeded, "Import STEP applied (%s)" % getattr(result, "message", None))
report = next((a.payload for a in result.artifacts if a.kind == "import_report"), {}) if result else {}
check(report.get("import_mode") == "structure", "report says import_mode=structure (%s)" % report.get("import_mode"))
check(report.get("file_unit") == "mm", "report names the file unit (%s)" % report.get("file_unit"))
machine2, fastener2 = find(doc, "Machine", "App::Part"), find(doc, "Fastener", "App::Part")
check(machine2 is not None and fastener2 is not None, "the file's two assemblies are App::Parts")
links = [o for o in doc.Objects if o.isDerivedFrom("App::Link")]
check(len(links) == 2, "the repeated fastener comes in as two App::Links (%d)" % len(links))
wait(1500)  # the stock tree fills its object items on a timer
for tree in Gui.getMainWindow().findChildren(QtWidgets.QTreeWidget):
    for i in range(tree.topLevelItemCount()):
        if tree.topLevelItem(i).text(0) == doc.Name:
            top = tree.topLevelItem(i)
            print("[INFO] tree doc item has %d children: %s" % (
                top.childCount(), [top.child(k).text(0) for k in range(top.childCount())]), flush=True)
labels = tree_labels()
wait(500)
labels |= tree_labels()   # expandAll creates the lazy children; the second pass reads them
check({"Machine", "Fastener", "Plate", "Bolt"} <= labels,
      "the model tree shows the structure: %s" % sorted(l for l in labels if l in
                                                         {"StepGuiDefault", "Machine", "Fastener", "Plate", "Bolt", "Fastener001", "Fastener002"}))
plate2, bolt2 = find(doc, "Plate"), find(doc, "Bolt")
check(plate2 is not None and set(faces_rgb(plate2)) == {(1.0, 0.0, 0.0)},
      "the viewport shows the plate red (%s)" % (set(faces_rgb(plate2)) if plate2 else None))
cols = faces_rgb(bolt2) if bolt2 else []
check(len(cols) == len(bolt2.Shape.Faces) and cols.count((0.0, 0.0, 1.0)) == 1
      and cols.count((0.0, 1.0, 0.0)) == len(cols) - 1,
      "the viewport shows the bolt's per-face colours (%s)" % cols)
check(bolt2 is not None and "FileColours" in bolt2.PropertiesList and "FileFaceNames" in bolt2.PropertiesList
      and list(bolt2.FileFaceNames)[:1] == ["shank"],
      "colours and face names are stored in the model, not only the view")
Gui.activeDocument().activeView().viewAxonometric()
Gui.SendMsgToActiveView("ViewFit")
wait(400)
Gui.getMainWindow().grab().save(str(WORK / "import-structure.png"))

# ------------------------------------- export -> reimport through the GUI path
report2 = step_compare.compare_roundtrip([machine2], str(WORK / "again.step"))
check(report2["ok"] and report2["lossless"],
      "exported again: XDE and independent readers find no mismatch and no loss "
      "(%s)" % (report2["xde"]["mismatches"][:2] + report2["independent"]["mismatches"][:2]))
check(report2["xde"]["matched"] == 4 and report2["independent"]["matched"] == 4,
      "four occurrences matched by both readers")
doc3, result3, _ = import_with_dialog(WORK / "again.step", "StepGuiBack")
plate3, bolt3 = find(doc3, "Plate"), find(doc3, "Bolt")
check(plate3 is not None and bolt3 is not None and find(doc3, "Machine", "App::Part") is not None,
      "reimport keeps the names and the assembly")
check(plate3 is not None and set(faces_rgb(plate3)) == {(1.0, 0.0, 0.0)}
      and bolt3 is not None and faces_rgb(bolt3) == cols,
      "reimport shows the same colours")
check(bolt3 is not None and list(bolt3.FileFaceNames)[:1] == ["shank"], "reimport keeps the face name")
Gui.SendMsgToActiveView("ViewFit")
wait(300)
Gui.getMainWindow().grab().save(str(WORK / "reimport.png"))
App.closeDocument(doc3.Name)
App.closeDocument(doc.Name)

# --------------------------------------------------- flat is still selectable
doc4, result4, _ = import_with_dialog(fixture, "StepGuiFlat", structure=False)
flat = next((a.payload for a in result4.artifacts if a.kind == "import_report"), {}) if result4 else {}
check(flat.get("import_mode") == "flat" and not any(o.isDerivedFrom("App::Part") for o in doc4.Objects),
      "untick the option: flat import, no assemblies (%s)" % flat.get("import_mode"))
App.closeDocument(doc4.Name)

print("[INFO] screenshots: %s" % WORK, flush=True)
print("STEP GUI: %s failures" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
