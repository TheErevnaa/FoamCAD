# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 R3-D BUG-1611: dress-up edges are found again by identity on PARAM.REGENERATE.

Oracle: Plan/artifacts/plan015-W4-20261024/R3-D/ORACLE.md section 2 (declared before the first run).
Route: headless facade / FoamCADCmd. Unit cases U1..U5 resolve remembered edge rows against a rebuilt Part shape;
the integration cases edit a bound sketch dimension on a plate with a hole and read the filleted body back.

Run:  foamcadcmd Test/w4_r3d_refind_check.py
"""
import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
import FoamApp  # noqa: E402
import Part  # noqa: E402
from foamcad.cad import edge_refind, register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures = []
_n = [0]
V = FoamApp.Vector


def check(condition, text):
    print(f"  [{'PASS' if condition else 'FAIL'}] {text}", flush=True)
    if not condition:
        _failures.append(text)
    return bool(condition)


def near(a, b, tol):
    return abs(a - b) <= tol


def mm(v):
    return Quantity(float(v), "mm")


# ------------------------------------------------------------------ resolver cases (Part shapes only)


def edge_at(shape, mid, length, tol=1e-6):
    for i, e in enumerate(shape.Edges, 1):
        c = e.CenterOfMass
        if abs(e.Length - length) < 1e-4 and (c - V(*mid)).Length < tol + 1e-6:
            return f"Edge{i}"
    raise LookupError(f"no edge of length {length} at {mid}")


print("--- U1 equal-length parallel edges: 60x40x10 -> 90x40x10", flush=True)
old = Part.makeBox(60, 40, 10)
new = Part.makeBox(90, 40, 10)
rows = edge_refind.describe(old, [edge_at(old, (30, 40, 10), 60)])
got = edge_refind.resolve(rows, new)
want = edge_at(new, (45, 40, 10), 90)
check(got.chosen == [want], f"U1 the remembered top y=40 edge is {want} (not the y=0 one): {got.chosen} / {[o.reason for o in got.outcomes]}")

print("--- U2 edge moved and resized with a dimension: 60x40x10 -> 90x30x10", flush=True)
new = Part.makeBox(90, 30, 10)
got = edge_refind.resolve(rows, new)
want = edge_at(new, (45, 30, 10), 90)
check(got.chosen == [want], f"U2 the top edge follows to {want}: {got.chosen} / {[o.reason for o in got.outcomes]}")

print("--- U3 split edge: the edge moved and a hole cut it in two", flush=True)
plate_shape = Part.makeBox(60, 40, 10, V(-30, -20, 0))
old_rows = edge_refind.describe(plate_shape, [edge_at(plate_shape, (0, 20, 10), 60)])
after = Part.makeBox(60, 32, 10, V(-30, -16, 0)).cut(Part.makeCylinder(4, 10, V(0, 13, 0)))
got = edge_refind.resolve(old_rows, after)
half = math.sqrt(16 - 9)
piece = (60 - 2 * half) / 2
pieces = sorted(edge_at(after, (m, 16, 10), piece) for m in (-30 + piece / 2, 30 - piece / 2))
check(got.chosen is not None and sorted(got.chosen) == pieces,
      f"U3 both pieces ({piece:.3f} mm each) are taken: {got.chosen} vs {pieces} / {[o.reason for o in got.outcomes]}")
check(bool(got.outcomes) and got.outcomes[0].change == "split", f"U3 reported as a split ({got.outcomes[0].change})")

print("--- U3b the pieces become one edge again", flush=True)
piece_rows = edge_refind.describe(after, pieces)
whole = Part.makeBox(60, 40, 10, V(-30, -20, 0)).cut(Part.makeCylinder(4, 10, V(0, 13, 0)))
back = edge_refind.resolve(piece_rows, whole)
top = edge_at(whole, (0, 20, 10), 60)
check(back.chosen == [top], f"U3b the two remembered pieces resolve to the whole edge {top} once: {back.chosen} / "
      f"{[(o.change, o.reason) for o in back.outcomes]}")

print("--- U4 truly ambiguous: two look-alikes, equally far, equally placed", flush=True)
a = Part.makeBox(10, 10, 10)
rows_a = edge_refind.describe(a, [edge_at(a, (5, 10, 10), 10)])
two = Part.makeCompound([Part.makeBox(10, 10, 10, V(-20, 0, 0)), Part.makeBox(10, 10, 10, V(20, 0, 0))])
amb = edge_refind.resolve(rows_a, two)
o = amb.outcomes[0]
check(amb.chosen is None and o.outcome == "ambiguous", f"U4 refused as ambiguous ({o.outcome}: {o.reason})")
check(len(o.candidates) >= 2, f"U4 names the candidate edges ({[c['edge'] for c in o.candidates]})")
text = edge_refind.explain(amb, "F", "Base")
check("CAD.FEATURE.EDIT" in text and all(c["edge"] in text for c in o.candidates),
      f"U4 the message names every candidate and the way out: {text[:200]}")

print("--- U5 lost: nothing compatible", flush=True)
cyl = Part.makeCylinder(5, 10)
circ = next(f"Edge{i}" for i, e in enumerate(cyl.Edges, 1) if type(e.Curve).__name__ == "Circle")
lost = edge_refind.resolve(edge_refind.describe(cyl, [circ]), Part.makeBox(20, 20, 20))
check(lost.chosen is None and lost.outcomes[0].outcome == "lost" and not lost.outcomes[0].candidates,
      f"U5 lost with no candidate ({lost.outcomes[0].outcome}, {lost.outcomes[0].candidates})")


# ------------------------------------------------------------------ integration: PARAM.REGENERATE on a Body


class Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        register_param(self.facade)

    def run(self, command_id, **params):
        _n[0] += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head, idempotency_key=f"r3d-{_n[0]}",
                                           params=params))


def plate(both):
    env = Env("R3DRefind%d" % _n[0])
    r = env.run("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(60), height=mm(40), plane="XY")
    sk = env.doc.getObject(r.created[0].identifier)
    env.run("CAD.SKETCH.CONSTRAINT.REMOVE", sketch=sk.Name, constraint_index=8)
    env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="distance_x", geometry=0, point=1,
            other_geometry=0, other_point=2, value=mm(60), name="Width")
    dy = [i for i, c in enumerate(sk.Constraints) if c.Type == "DistanceY"][0]
    c = sk.Constraints[dy]
    env.run("CAD.SKETCH.CONSTRAINT.REMOVE", sketch=sk.Name, constraint_index=dy)
    env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="distance_y", geometry=c.First, point=c.FirstPos,
            other_geometry=c.Second, other_point=c.SecondPos, value=mm(40), name="Height")
    r = env.run("CAD.PAD", profile=sk.Name, length=mm(10), name="PlatePad", body=True)
    body = next(env.doc.getObject(x.identifier) for x in r.created + r.modified
                if env.doc.getObject(x.identifier) is not None and env.doc.getObject(x.identifier).TypeId == "PartDesign::Body")
    face = next(f"Face{i}" for i, f in enumerate(body.Shape.Faces, 1)
                if abs(f.BoundBox.ZMin - 10) < 1e-6 and abs(f.BoundBox.ZMax - 10) < 1e-6)
    env.run("CAD.HOLE", base=body.Name, face=face, diameter=mm(8), end_condition="through_all",
            position=(mm(0), mm(13), mm(10)), body=body.Name, name="Hole0")
    edges = [i for i, e in enumerate(body.Shape.Edges, 1)
             if type(e.Curve).__name__ == "Line" and abs(e.BoundBox.ZMin - 10) < 1e-6 and abs(e.BoundBox.ZMax - 10) < 1e-6
             and e.BoundBox.YLength < 1e-6 and abs(e.BoundBox.XLength - 60) < 1e-6 and (both or e.BoundBox.YMin > 0)]
    r = env.run("CAD.FILLET", base=body.Name, edges=edges, radius=mm(1.0), name="F")
    env.run("PARAM.REGISTER", name="Plate height", value=mm(40))
    env.run("PARAM.BIND.SKETCH", parameter="plate_height", object=sk.Name, constraint="Height")
    return env, body, len(edges), r.succeeded


K = 1 - math.pi / 4
SEG = 16 * math.acos(0.75) - 3 * math.sqrt(7)
HOLE_IN_32 = math.pi * 16 - SEG  # hole area inside a 32 mm tall plate (the hole reaches y = 17, the edge is y = 16)
PIECES = 60 - 2 * math.sqrt(7)
W32 = 60 * 32 * 10 - HOLE_IN_32 * 10
W40 = 60 * 40 * 10 - math.pi * 16 * 10


def regenerate(env, height):
    return env.run("PARAM.REGENERATE", values={"plate_height": mm(height)})


def built(env):
    f = env.doc.getObject("F")
    return (f, len(f.Base[1]), f.Shape.Volume, getattr(f, "Suppressed", None))


for label, both, want32_removal, edges_at_32, edges_at_40 in (
        ("one edge", False, K * PIECES, 2, 1), ("both top long edges", True, K * (60 + PIECES), 3, 2)):
    print(f"--- integration: {label}, hole breaks the +y top edge at height 32", flush=True)
    env, body, n_edges, ok = plate(both)
    check(ok and n_edges == (2 if both else 1), f"{label}: fillet F made on {n_edges} edge(s)")
    r = regenerate(env, 32)
    f, n, vol, suppressed = built(env)
    check(r.succeeded and not suppressed, f"{label}: F is not suppressed after height 40 -> 32 "
          f"({'; '.join(w[:200] for w in r.warnings)})")
    check(n == edges_at_32, f"{label}: F is on {n} edges (the two pieces of the cut edge{' + the whole one' if both else ''})")
    want = W32 - want32_removal
    check(near(vol, want, 0.5 if both else 0.35),
          f"{label}: volume {vol:.3f} == {want:.3f} (plate with hole {W32:.3f} minus fillet {want32_removal:.3f})")
    check(any("found again" in w or "re-attached" in w for w in r.warnings),
          f"{label}: the result says the edges were re-attached ({'; '.join(w[:140] for w in r.warnings)})")
    r = regenerate(env, 40)
    f, n, vol, suppressed = built(env)
    want = W40 - K * (120 if both else 60)
    check(r.succeeded and not suppressed and n == edges_at_40,
          f"{label}: back to 40 the pieces are one edge again, F on {n} edge(s) and not suppressed "
          f"({'; '.join(w[:200] for w in r.warnings)})")
    check(near(vol, want, 0.35), f"{label}: volume {vol:.3f} == {want:.3f}")

if _failures:
    raise RuntimeError(f"{len(_failures)} failure(s): " + "; ".join(_failures))
print("w4_r3d_refind_check: all passed", flush=True)
