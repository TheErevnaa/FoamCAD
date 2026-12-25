# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2A (audit A2-06): Split Body / Split Face / Imprint with a face or plane cutter, through the facade.

Run under FoamCADCmd (Distribution/run_checks.py). Checks:
- parity: Split Body with a body cutter gives exactly what BOPTools gives directly (solids, faces, volume 1e-9 rel);
- Split Face / Imprint with a body cutter keep the one solid and its volume (PLAN-038 F-2-8);
- a datum plane too small to cut is refused as today, and cuts with extend=True;
- an origin plane (App::Plane, no face of its own) cuts;
- tool_face: a planar face of another body cuts; keep first/second take the side away from / along its normal;
- a curved face cuts only when extended; keep picks inside/outside of the cylinder;
- Split Face / Imprint with a face cutter keep one solid with the same volume and more faces/edges;
- a cutter that misses is refused with "the cutter does not pass through <base>; extend it or pick another";
- every commit is one undo step.
"""
import math
import sys
from pathlib import Path
from uuid import uuid4

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402

V = FoamApp.Vector
failures = []


def check(label, ok, detail=""):
    if not ok:
        failures.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def close(a, b, rel=1e-9):
    return abs(a - b) <= rel * max(abs(a), abs(b), 1.0)


doc = FoamApp.newDocument("SplitCutter")
doc.UndoMode = 1
facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv(), document=doc)
register_all(facade)
register_direct(facade)


def feature(name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


base = feature("Base", Part.makeBox(100, 50, 20))
BASE_VOLUME = 100 * 50 * 20
tool_body = feature("ToolBody", Part.makeBox(40, 80, 40, V(60, -10, -10)))
slab = feature("Slab", Part.makeBox(10, 200, 200, V(70, -50, -50)))  # Face1 is the plane x = 70, normal -X
small_plane = feature("SmallPlane", Part.makePlane(10, 10, V(50, 60, 0), V(1, 0, 0)))  # beside the body
far = feature("Far", Part.makeBox(10, 10, 10, V(500, 500, 500)))
drum = feature("Drum", Part.makeCylinder(10, 5, V(50, 25, 5)))  # lateral Face1, z 5..10 only
doc.recompute()


def run(op, label, expect_commit=True, text=None, **params):
    names = {o.Name for o in doc.Objects}
    undo = doc.UndoCount
    result = facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.GUI,
                                    expected_revision=facade.head, idempotency_key=uuid4().hex,
                                    params={"base": "Base", **params}))
    status, message = result.status.value, result.message or ""
    added = [o for o in doc.Objects if o.Name not in names]
    print("  %s %s: %s; %s" % (op, label, status, message[:300]), flush=True)
    if not expect_commit:
        check("%s %s is refused" % (op, label), status != "COMMITTED" and not added, status)
        if text is not None:
            check("%s %s refusal text" % (op, label), text in message, repr(message[:200]))
        return None
    check("%s %s commits" % (op, label), status == "COMMITTED", status)
    check("%s %s is one undo step" % (op, label), doc.UndoCount == undo + 1, "%d -> %d" % (undo, doc.UndoCount))
    base.Visibility = True
    if op == "DIRECT.SPLIT.BODY" and len(added) > 1:  # one body per region (BUG-3946)
        return Part.Compound([o.Shape for o in added])
    return added[0].Shape if added else None


def same(label, got, want):
    check(label + ": solids", len(got.Solids) == len(want.Solids), "%d vs %d" % (len(got.Solids), len(want.Solids)))
    check(label + ": faces", len(got.Faces) == len(want.Faces), "%d vs %d" % (len(got.Faces), len(want.Faces)))
    gv, wv = sum(abs(s.Volume) for s in got.Solids), sum(abs(s.Volume) for s in want.Solids)
    check(label + ": volume 1e-9", close(gv, wv), "%.9f vs %.9f" % (gv, wv))


import BOPTools.SplitAPI as SplitAPI  # noqa: E402

# Parity: today's body cutter.
got = run("DIRECT.SPLIT.BODY", "body tool (parity)", tool="ToolBody")
same("SPLIT.BODY parity", got, SplitAPI.slice(base.Shape, [tool_body.Shape], "Split"))
for op in ("DIRECT.SPLIT.FACE", "DIRECT.IMPRINT"):  # the tool ends at x = 100 with the base: a line round it at x = 60
    got = run(op, "body tool", tool="ToolBody")
    if got is not None:
        check(op + " body tool: one solid, 10 faces, volume kept", len(got.Solids) == 1 and len(got.Faces) == 10
              and close(got.Volume, BASE_VOLUME), "%d, %d, %.6f" % (len(got.Solids), len(got.Faces), got.Volume))

# A datum plane beside the body: refused as today; extended, it cuts at x = 50.
run("DIRECT.SPLIT.BODY", "small plane", expect_commit=False, text="the tool did not divide Base", tool="SmallPlane")
got = run("DIRECT.SPLIT.BODY", "small plane extended", tool="SmallPlane", extend=True)
if got is not None:
    check("extended plane: two halves", sorted(round(abs(s.Volume)) for s in got.Solids) == [50000, 50000],
          str([round(abs(s.Volume)) for s in got.Solids]))

# An origin plane (no face of its own): the YZ plane moved to x = 25.
try:
    origin = doc.addObject("App::Plane", "YZ_Cut")
    origin.Placement = FoamApp.Placement(V(25, 0, 0), FoamApp.Rotation(V(0, 1, 0), 90))
    doc.recompute()
except Exception as exc:  # noqa: BLE001
    origin = None
    print("[SKIP] origin plane: App::Plane cannot be added here (%s)" % exc, flush=True)
if origin is not None:
    got = run("DIRECT.SPLIT.BODY", "origin plane", tool="YZ_Cut")
    if got is not None:
        check("origin plane: 25/75", sorted(round(abs(s.Volume)) for s in got.Solids) == [25000, 75000],
              str([round(abs(s.Volume)) for s in got.Solids]))

# tool_face: Slab.Face1 is x = 70, normal -X. first = away from the normal = x > 70; second = x < 70.
got = run("DIRECT.SPLIT.BODY", "planar tool_face", tool="Slab", tool_face="Face1")
if got is not None:
    check("planar face: 70/30", sorted(round(abs(s.Volume)) for s in got.Solids) == [30000, 70000])
got = run("DIRECT.SPLIT.BODY", "planar tool_face keep first", tool="Slab", tool_face="Face1", keep="first")
if got is not None:
    check("keep first: the x > 70 piece", len(got.Solids) == 1 and round(abs(got.Volume)) == 30000
          and got.BoundBox.XMin > 69.9, "%.3f mm3" % abs(got.Volume))
got = run("DIRECT.SPLIT.BODY", "planar tool_face keep second", tool="Slab", tool_face="Face1", keep="second")
if got is not None:
    check("keep second: the x < 70 piece", len(got.Solids) == 1 and round(abs(got.Volume)) == 70000
          and got.BoundBox.XMax < 70.1, "%.3f mm3" % abs(got.Volume))

# A curved face: the drum's side covers z 5..10 only, so it cuts only when extended.
run("DIRECT.SPLIT.BODY", "curved face, not extended", expect_commit=False,
    text="the cutter does not pass through Base; extend it or pick another", tool="Drum", tool_face="Face1")
core = math.pi * 10 ** 2 * 20
got = run("DIRECT.SPLIT.BODY", "curved face extended keep first", tool="Drum", tool_face="Face1", extend=True,
          keep="first")
if got is not None:
    check("keep first: inside the cylinder", close(abs(got.Volume), core, 1e-6), "%.6f vs %.6f" % (abs(got.Volume), core))
got = run("DIRECT.SPLIT.BODY", "curved face extended keep second", tool="Drum", tool_face="Face1", extend=True,
          keep="second")
if got is not None:
    check("keep second: outside the cylinder", close(abs(got.Volume), BASE_VOLUME - core, 1e-6))

# Split Face / Imprint with a face cutter: one solid, same material, more faces / edges.
for op, grows in (("DIRECT.SPLIT.FACE", "Faces"), ("DIRECT.IMPRINT", "Edges")):
    got = run(op, "planar tool_face", tool="Slab", tool_face="Face1")
    if got is not None:
        check(op + " face cutter: one solid", len(got.Solids) == 1, str(len(got.Solids)))
        check(op + " face cutter: volume kept", close(abs(got.Volume), BASE_VOLUME), "%.9f" % abs(got.Volume))
        check(op + " face cutter: more " + grows,
              len(getattr(got, grows)) > len(getattr(base.Shape, grows)),
              "%d -> %d" % (len(getattr(base.Shape, grows)), len(getattr(got, grows))))
    got = run(op, "curved face extended", tool="Drum", tool_face="Face1", extend=True)
    if got is not None:
        check(op + " curved cutter: one solid, volume kept", len(got.Solids) == 1
              and close(abs(got.Volume), BASE_VOLUME), "%.9f" % abs(got.Volume))

# Misses.
for op in ("DIRECT.SPLIT.BODY", "DIRECT.SPLIT.FACE", "DIRECT.IMPRINT"):
    run(op, "far face", expect_commit=False, text="the cutter does not pass through Base; extend it or pick another",
        tool="Far", tool_face="Face1")
run("DIRECT.SPLIT.BODY", "extend on a body", expect_commit=False, text="pick one of its faces in Cutter face (optional)",
    tool="ToolBody", extend=True)

FoamApp.closeDocument(doc.Name)
print("RESULT: %s (%d failure(s))" % ("OK" if not failures else "FAILED", len(failures)), flush=True)
