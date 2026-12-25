# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2373: locations and Placements survive save and load bit for bit.
Run: FoamCADCmd Test/exact_location_roundtrip_check.py

OCCT's BREP readers, text and binary, rebuild every location through gp_Trsf::SetValues (re-orthogonalised, form
lost), and PropertyPlacement saved 16 digits and restored the rotation from its axis and angle, so a body saved and
reopened sat an ulp off the one in memory; BUG-2438 only made the text settle after one reopen. The writers now add
the exact locations after the shape record and the Placement's bits in an "Exact" attribute, and the readers put
them back. Every number below is compared bit for bit (struct-packed doubles), never with a tolerance:
  shape      -- a box moved three times (a composite location of three items) inside a placed
                compound, through exportBrepToString / importBrepFromString, exportBinary / importBinary and
                exportBrep / importBrep (file): every sub-shape's Matrix and every vertex point == the original, and
                a second write of the reopened shape gives the same bytes;
  document   -- the same shape in a Part::Feature with an awkward Placement: after saveAs and reopen the Placement
                (position, quaternion, raw axis and angle) and the shape's matrices and points == those in memory
                before the save; a saveCopy of the reopened document reopens == again;
  pavilion   -- PavilionShell of Pavilion_Shell.FCStd (a copy) saved and reopened == as opened, when the file is
                present, else [FAIL];
  legacy     -- a document whose BREP has no trailer and whose Placement has no Exact attribute (older builds) opens
                with the same volume and Placement to 1e-9.
"""
import os
import re
import shutil
import struct
import tempfile
import zipfile

import FoamApp
import Part

PAVILION = r"N:\FoamCAD\Pavilion_Shell.FCStd"
TMP = tempfile.mkdtemp(prefix="exactloc_")
failures = []


def check(label, ok, detail=""):
    if not ok:
        failures.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def bits(values):
    return [struct.pack("<d", float(v)) for v in values]


def matrix_values(m):
    return [m.A11, m.A12, m.A13, m.A14, m.A21, m.A22, m.A23, m.A24, m.A31, m.A32, m.A33, m.A34]


def shape_bits(shape):
    """Every sub-shape's cumulative Matrix and every vertex point, as bits, in explorer order."""
    values = matrix_values(shape.Matrix)
    for group in (shape.Solids, shape.Faces, shape.Edges, shape.Vertexes):
        for sub in group:
            values.extend(matrix_values(sub.Matrix))
    for vertex in shape.Vertexes:
        values.extend((vertex.Point.x, vertex.Point.y, vertex.Point.z))
    return bits(values)


def placement_bits(placement):
    rot = placement.Rotation
    return bits([placement.Base.x, placement.Base.y, placement.Base.z, *rot.Q, rot.Axis.x, rot.Axis.y, rot.Axis.z,
                 rot.Angle])


def differing(a, b):
    return sum(1 for x, y in zip(a, b) if x != y) + abs(len(a) - len(b))


def chained():
    """A box moved three times (P1, P2, P1: a composite location of three items) in a compound placed off the
    origin."""
    p1 = FoamApp.Placement(FoamApp.Vector(3.3333333333333335, -1e-20, 1234.5678901234567),
                           FoamApp.Rotation(FoamApp.Vector(1, 2, 3), 30.0))
    p2 = FoamApp.Placement(FoamApp.Vector(5694.288319240909, 0.1, -7.0),
                           FoamApp.Rotation(FoamApp.Vector(0.3, -1, 0.2), 40.10703045))
    box = Part.makeBox(100, 80, 60, FoamApp.Vector(5694.288319240909, 9712.142578124998, 0.30000000000000004))
    moved = box.copy()
    for step in (p1, p2, p1):
        moved.transformShape(step.toMatrix(), False, True)  # a location item per call (a new datum each)
    compound = Part.Compound([box.copy(), moved])
    compound.transformShape(FoamApp.Placement(FoamApp.Vector(1e5 / 3.0, -2.0 / 7.0, 1e-9), FoamApp.Rotation()).toMatrix(),
                            False, True)
    return compound


# shape
source = chained()
want = shape_bits(source)
text = source.exportBrepToString()
back = Part.Shape()
back.importBrepFromString(text)
count = differing(want, shape_bits(back))
check("text: every matrix and vertex point == the original (%d of %d differ)" % (count, len(want)), count == 0)
check("text: the reopened shape writes the same bytes", back.exportBrepToString() == text)
check("text: the exact locations are in the record", "FoamCADExactLocations" in text)

path = os.path.join(TMP, "shape.bin")
source.exportBinary(path)
back = Part.Shape()
back.importBinary(path)
count = differing(want, shape_bits(back))
check("binary: every matrix and vertex point == the original (%d of %d differ)" % (count, len(want)), count == 0)
again = os.path.join(TMP, "again.bin")
back.exportBinary(again)
with open(path, "rb") as a, open(again, "rb") as b:
    check("binary: the reopened shape writes the same bytes", a.read() == b.read())

path = os.path.join(TMP, "shape.brep")
source.exportBrep(path)
back = Part.Shape()
back.importBrep(path)
count = differing(want, shape_bits(back))
check("file: every matrix and vertex point == the original (%d of %d differ)" % (count, len(want)), count == 0)

# document
doc = FoamApp.newDocument("ExactLocation")
obj = doc.addObject("Part::Feature", "Body")
obj.Shape = chained()
obj.Placement = FoamApp.Placement(FoamApp.Vector(-41.234567890123456, 1e-17, 98765.43210987654),
                                  FoamApp.Rotation(FoamApp.Vector(-0.2, 0.7, 0.9), 123.45678901234567))
doc.recompute()
placed, shaped = placement_bits(obj.Placement), shape_bits(obj.Shape)
path = os.path.join(TMP, "doc.FCStd")
doc.saveAs(path)
FoamApp.closeDocument(doc.Name)
with zipfile.ZipFile(path) as archive:
    check("document: the Placement is saved with its Exact attribute",
          re.search(rb'<PropertyPlacement [^>]*Exact="[0-9a-f]{176}"', archive.read("Document.xml")) is not None)
doc = FoamApp.openDocument(path)
obj = doc.getObject("Body")
count = differing(placed, placement_bits(obj.Placement))
check("document: the Placement reopens == (%d of %d differ)" % (count, len(placed)), count == 0)
count = differing(shaped, shape_bits(obj.Shape))
check("document: every matrix and vertex point reopens == (%d of %d differ)" % (count, len(shaped)), count == 0)
copy = os.path.join(TMP, "doc_copy.FCStd")
doc.saveCopy(copy)
FoamApp.closeDocument(doc.Name)
doc = FoamApp.openDocument(copy)
obj = doc.getObject("Body")
count = differing(placed, placement_bits(obj.Placement)) + differing(shaped, shape_bits(obj.Shape))
check("document: a saveCopy of the reopened document reopens == (%d differ)" % count, count == 0)
FoamApp.closeDocument(doc.Name)

# pavilion
if os.path.exists(PAVILION):
    path = os.path.join(TMP, "pavilion.FCStd")
    shutil.copy2(PAVILION, path)
    doc = FoamApp.openDocument(path)
    body = doc.getObject("PavilionShell")
    placed, shaped = placement_bits(body.Placement), shape_bits(body.Shape)
    saved = os.path.join(TMP, "pavilion_saved.FCStd")
    doc.saveAs(saved)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(saved)
    body = doc.getObject("PavilionShell")
    count = differing(placed, placement_bits(body.Placement)) + differing(shaped, shape_bits(body.Shape))
    check("pavilion: PavilionShell saved and reopened == as opened (%d of %d differ, %d faces)"
          % (count, len(placed) + len(shaped), len(body.Shape.Faces)), count == 0)
    FoamApp.closeDocument(doc.Name)
else:
    check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % PAVILION, False)

# legacy: no trailer, no Exact attribute
doc = FoamApp.newDocument("ExactLegacy")
obj = doc.addObject("Part::Feature", "Body")
obj.Shape = chained()
obj.Placement = FoamApp.Placement(FoamApp.Vector(10, 20, 30), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 33.0))
doc.recompute()
volume, placement = abs(obj.Shape.Volume), obj.Placement
path = os.path.join(TMP, "legacy_src.FCStd")
doc.saveAs(path)
FoamApp.closeDocument(doc.Name)
legacy = os.path.join(TMP, "legacy.FCStd")
stripped = 0
with zipfile.ZipFile(path) as source_zip, zipfile.ZipFile(legacy, "w", zipfile.ZIP_DEFLATED) as target:
    for item in source_zip.infolist():
        data = source_zip.read(item.filename)
        if item.filename.endswith(".brp") and b"\nFoamCADExactLocations " in data:
            data = data[:data.rindex(b"\nFoamCADExactLocations ")] + b"\n"
            stripped += 1
        if item.filename == "Document.xml":
            data, n = re.subn(rb' Exact="[0-9a-f]+"', b"", data)
            stripped += n
        target.writestr(item, data)
check("legacy: the fixture has its trailer and Exact attribute removed", stripped >= 2, "(%d removed)" % stripped)
doc = FoamApp.openDocument(legacy)
obj = doc.getObject("Body")
check("legacy: opens with the same volume (relative error %.3g)" % (abs(abs(obj.Shape.Volume) - volume) / volume),
      abs(abs(obj.Shape.Volume) - volume) <= 1e-12 * volume)
check("legacy: opens with the same Placement to 1e-9", obj.Placement.isSame(placement, 1e-9))
FoamApp.closeDocument(doc.Name)

shutil.rmtree(TMP, ignore_errors=True)
print("RESULT: %s (%d failure(s))" % ("OK" if not failures else "FAILED", len(failures)), flush=True)
raise SystemExit(1 if failures else 0)
