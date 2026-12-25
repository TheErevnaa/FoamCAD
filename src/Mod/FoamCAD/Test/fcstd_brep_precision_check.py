# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2351, BUG-2438: a body with B-spline walls survives FCStd save and reopen bit for bit.
Run: FoamCADCmd Test/fcstd_brep_precision_check.py

The document writer's stream is fixed-point with 15 decimals; a BREP written through it lost the digits of small
doubles (knots, pcurve coordinates), so B-spline bodies reopened invalid (BUG-2351). The first fix wrote the BREP in
the general format, but OCCT sets the precision to 15 itself for vertex points, tolerances and parameter ranges, so
large coordinates lost two digits and a reopened (or replicated) body differed from its master (BUG-2438). Cases:
  synthetic  -- a prism over a B-spline patch whose knots span 1e-8, placed at coordinates near 1e4 whose doubles
                need 17 digits, built here (no model file). A double written with 17 significant digits reads back
                bit for bit, so after the save and reopen every pole, weight and knot of its B-spline surfaces, every
                vertex point, the 2D curve (pole, knot) and the parameter range of every edge on those surfaces must
                be == the original: the check counts the numbers that differ (0 with the fix, more than 0 with either
                old writer). Validity and volume (1e-12 relative) are secondary lines; both old writers' text formats
                applied to the same BREP must differ (the fixture reproduces both losses);
  replica    -- the changeset_fixtures path (BUG-2438): a document opened from a file (the master) is saved with
                saveCopy and opened again (the replica); with the prism inside a compound under a rotated, offset
                location every number above must be == between master and replica (OCCT re-derives a rotation on
                read, so locations stay at 15 decimals, which read back to the same text);
  pavilion   -- the same round trip for Pavilion_Shell_vents50.step (2172 faces) when the file is present, else [FAIL];
  old format -- an FCStd whose .brp was rewritten in the old writer's fixed format (a box: no digits to lose) still
                opens valid with the same volume.
"""
import os
import re
import shutil
import tempfile
import zipfile

import FoamApp
import Part

STEP = r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"
TMP = tempfile.mkdtemp(prefix="brepprec_")
failures = []


def check(label, ok, detail=""):
    if not ok:
        failures.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def old_format(text):
    """`text` with every real number re-printed as the old writer did (std::fixed, 15 decimals)."""
    return re.sub(r"(?<![\w.])-?(?:(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?|\d+[eE][-+]?\d+)", lambda m: "%.15f" % float(m.group()),
                  text)


def first_writer_format(text):
    """`text` with every real number re-printed at 15 significant digits, the precision at which the first BUG-2351
    fix let OCCT print vertex points, tolerances and ranges."""
    return re.sub(r"(?<![\w.])-?(?:(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?|\d+[eE][-+]?\d+)", lambda m: "%.15g" % float(m.group()),
                  text)


#: ArchDetail.FCStd Face005 coordinates (BUG-2438): 9712.142578124998 prints as 9712.142578125 at 15 digits
OFFSET = (5694.288319240909, 9712.142578124998, 0.30000000000000004)


def tiny_knot_prism():
    """A 100 x 100 mm prism over a bicubic B-spline patch whose knots run 0 .. 1e-8 (non-uniform; 1e-9 is below
    the kernel's parametric resolution and gives an invalid solid), its poles moved by OFFSET."""
    poles = [[FoamApp.Vector(OFFSET[0] + 25.0 * i, OFFSET[1] + 25.0 * j, OFFSET[2] + 3.0 * ((i * 7 + j * 3) % 5))
              for j in range(5)] for i in range(5)]
    knots = [0.0, 1e-8 / 3.0, 1e-8]
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(poles, [4, 1, 4], [4, 1, 4], knots, knots, False, False, 3, 3)
    return Part.Face(surface).extrude(FoamApp.Vector(0, 0, 40))


def flat(value):
    """The numbers in `value` (nested lists of floats, ints, Vector or Vector2d) in order."""
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from flat(item)
    elif isinstance(value, (int, float)):
        yield float(value)
    elif hasattr(value, "z"):
        yield from (value.x, value.y, value.z)
    else:
        yield from (value.x, value.y)


def geometry_numbers(geom):
    """The defining numbers of a curve or surface: poles, weights, knots and multiplicities of a B-spline; the
    location and direction of a line."""
    numbers = []
    for name in ("getPoles", "getWeights", "getKnots", "getMultiplicities", "getUKnots", "getVKnots",
                 "getUMultiplicities", "getVMultiplicities"):
        if hasattr(geom, name):
            numbers.extend(flat(getattr(geom, name)()))
    for name in ("Location", "Direction"):
        if not hasattr(geom, "getPoles") and hasattr(geom, name):
            numbers.extend(flat(getattr(geom, name)))
    return numbers


def bspline_numbers(shape):
    """(exact, ranges): every number the BUG-2351 writer could lose, in a fixed order. *exact*: per B-spline face
    its surface and the 2D curve of each of its edges, then every vertex point; *ranges*: each such 2D curve's
    parameter range."""
    numbers, ranges = [], []
    for face in shape.Faces:
        if face.Surface.TypeId != "Part::GeomBSplineSurface":
            continue
        numbers.extend(geometry_numbers(face.Surface))
        for edge in face.Edges:
            curve, first, last = face.curveOnSurface(edge)
            numbers.extend(geometry_numbers(curve))
            ranges.extend([first, last])
    for vertex in shape.Vertexes:
        numbers.extend(flat(vertex.Point))
    return numbers, ranges


def differing(before, after):
    """How many numbers differ bit for bit (`==`); a length change counts every missing number."""
    return sum(1 for a, b in zip(before, after) if a != b) + abs(len(before) - len(after))


def round_trip(label, shape, exact=False):
    volume = abs(shape.Volume)
    doc = FoamApp.newDocument("BrepPrecision")
    obj = doc.addObject("Part::Feature", "Body")
    obj.Shape = shape
    doc.recompute()
    path = os.path.join(TMP, "%s.FCStd" % label)
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    again = doc.getObject("Body").Shape
    valid = again.isValid()
    error = abs(abs(again.Volume) - volume) / volume
    if exact:
        (numbers, ranges), (numbers2, ranges2) = bspline_numbers(shape), bspline_numbers(again)
        count = differing(numbers, numbers2)
        check("%s reopens with every B-spline pole, knot, weight and vertex exact (%d of %d differ)"
              % (label, count, len(numbers)), count == 0)
        count = differing(ranges, ranges2)
        check("%s reopens with every pcurve range exact (%d of %d differ)" % (label, count, len(ranges)), count == 0)
    check("%s reopens valid" % label, valid, "(%d faces)" % len(again.Faces))
    check("%s reopens with the same volume (relative error %.3g)" % (label, error), error <= 1e-12)
    FoamApp.closeDocument(doc.Name)
    return path


# synthetic: the fixture must reproduce the bug through the old writer's number format
prism = tiny_knot_prism()
check("synthetic prism is a valid solid", prism.isValid() and len(prism.Solids) == 1,
      "(%d faces, volume %.6f)" % (len(prism.Faces), abs(prism.Volume)))
check("synthetic prism has B-spline faces", any(f.Surface.TypeId == "Part::GeomBSplineSurface" for f in prism.Faces))
damaged = Part.Shape()
damaged.importBrepFromString(old_format(prism.exportBrepToString()))
lost = differing(bspline_numbers(prism)[0], bspline_numbers(damaged)[0])
check("synthetic fixture reproduces BUG-2351: its old-format BREP reads back with %d of %d exact-compared numbers "
      "changed" % (lost, len(bspline_numbers(prism)[0])), lost > 0)
damaged = Part.Shape()
damaged.importBrepFromString(first_writer_format(prism.exportBrepToString()))
before, after = bspline_numbers(prism), bspline_numbers(damaged)
lost = differing(before[0] + before[1], after[0] + after[1])
check("synthetic fixture reproduces BUG-2438: its 15-digit BREP reads back with %d of %d exact-compared numbers "
      "changed" % (lost, len(before[0] + before[1])), lost > 0)
round_trip("synthetic", prism, exact=True)

# replica: master opened from a file, replica opened from the master's saveCopy
located = prism.copy()
located.Placement = FoamApp.Placement(FoamApp.Vector(3.3333333333333335, -1e-20, 1234.5678901234567),
                                      FoamApp.Rotation(FoamApp.Vector(1, 2, 3), 30.0))
first = round_trip("located", Part.Compound([located]))
master = FoamApp.openDocument(first)
copy = os.path.join(TMP, "located_replica.FCStd")
master.saveCopy(copy)
replica = FoamApp.openDocument(copy)
a, b = master.getObject("Body").Shape, replica.getObject("Body").Shape
before, after = bspline_numbers(a), bspline_numbers(b)
count = differing(before[0] + before[1], after[0] + after[1])
check("replica of an opened master has every pole, knot, weight, vertex and range == the master (%d of %d differ)"
      % (count, len(before[0] + before[1])), count == 0)
FoamApp.closeDocument(replica.Name)
FoamApp.closeDocument(master.Name)

# pavilion
if os.path.exists(STEP):
    pavilion = Part.read(STEP)
    round_trip("pavilion", pavilion.Solids[0] if len(pavilion.Solids) == 1 else pavilion, exact=True)
else:
    check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % STEP, False)

# old format: a document whose BREP was written fixed-point still opens
box = Part.makeBox(100, 80, 60)
path = round_trip("box", box)
legacy = os.path.join(TMP, "legacy.FCStd")
with zipfile.ZipFile(path) as source, zipfile.ZipFile(legacy, "w", zipfile.ZIP_DEFLATED) as target:
    rewritten = 0
    for item in source.infolist():
        data = source.read(item.filename)
        if item.filename.endswith(".brp"):
            data = old_format(data.decode("ascii")).encode("ascii")
            rewritten += 1
        target.writestr(item, data)
check("old-format fixture has its BREP rewritten fixed-point", rewritten >= 1, "(%d .brp)" % rewritten)
doc = FoamApp.openDocument(legacy)
shape = doc.getObject("Body").Shape
check("old-format FCStd opens valid with the same volume", shape.isValid() and
      abs(abs(shape.Volume) - abs(box.Volume)) <= 1e-12 * abs(box.Volume), "(volume %.6f)" % abs(shape.Volume))
FoamApp.closeDocument(doc.Name)

shutil.rmtree(TMP, ignore_errors=True)
print("RESULT: %s (%d failure(s))" % ("OK" if not failures else "FAILED", len(failures)), flush=True)
raise SystemExit(1 if failures else 0)
