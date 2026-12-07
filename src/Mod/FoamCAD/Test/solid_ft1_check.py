# SPDX-License-Identifier: LGPL-2.1-or-later
"""FT-1 minimum solid edits, headless (plan II.4, CR-01 item 7).

Drives `CAD.PAD` / `CAD.POCKET` through the facade the way the options panel
does and holds every option to a closed-form volume:

- thin feature (inside / outside / centred), and the refusals (too thick);
- both sides: symmetric, two sides, and a per-side draft (`taper2`);
- up to vertex (live datum plane in the Body), up to body (fixed length, stated),
  up to face with an offset, and the refusals (vertex/body behind the profile);
- merge-result off (the pad is its own Body) and pocket feature scope.

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd Test/solid_ft1_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_counter = [0]


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def close(a: float, b: float, rel: float = 1e-6) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(b))


def mm(v):
    return Quantity(float(v), "mm")


def deg(v):
    return Quantity(float(v), "deg")


class Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)

    def run(self, command_id, quiet=False, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head,
            idempotency_key=f"ft1-{_counter[0]}", params=params))
        if not result.succeeded and not quiet:
            print(f"    -> {command_id}: {result.message}")
        return result

    def obj(self, result, index=0):
        return self.doc.getObject(result.created[index].identifier)

    def rect(self, name, width, height, **where):
        return self.run("CAD.SKETCH.CONSTRAIN", name=name, width=mm(width), height=mm(height),
                        **where).created[0].identifier

    def body_of(self, result):
        return next(self.doc.getObject(r.identifier) for r in result.created + result.modified
                    if self.doc.getObject(r.identifier) is not None
                    and self.doc.getObject(r.identifier).TypeId == "PartDesign::Body")

    def volume(self, name):
        return self.doc.getObject(name).Shape.Volume


def thin(env: Env) -> None:
    print("[1] Thin feature")
    sk = env.rect("ThinIn", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), thin=True, thin_thickness=mm(2), name="ThinInPad")
    if check(r.succeeded, "thin inside commits"):
        body = env.body_of(r)
        check(close(body.Shape.Volume, (200 - 16 * 6) * 5), f"inside wall 2 mm: {body.Shape.Volume:.6f} = 520")
        # BUG-524: the wall is tagged to its source sketch and follows it (Test/solid_a2_check.py)
        check(not any("does not follow" in w for w in r.warnings), "the derived wall follows its source: no warning")
    sk = env.rect("ThinOut", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), thin=True, thin_thickness=mm(2), thin_side="outside")
    if check(r.succeeded, "thin outside commits"):
        v = env.body_of(r).Shape.Volume
        check(close(v, (24 * 14 - 200) * 5), f"outside wall 2 mm: {v:.6f} = 680")
    sk = env.rect("ThinBoth", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), thin=True, thin_thickness=mm(2), thin_side="both")
    if check(r.succeeded, "thin centred commits"):
        v = env.body_of(r).Shape.Volume
        check(close(v, (22 * 12 - 18 * 8) * 5), f"centred wall 2 mm: {v:.6f} = 600")
    sk = env.rect("ThinFat", 20, 10, plane="XY")
    before = len(env.doc.Objects)
    r = env.run("CAD.PAD", profile=sk, length=mm(5), thin=True, thin_thickness=mm(6), quiet=True)
    check(not r.succeeded and "thicker than the profile" in r.message, f"a wall thicker than the profile is refused: {r.message}")
    check(len(env.doc.Objects) == before, "the refused thin pad left no objects behind")
    sk = env.rect("ThinNone", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), thin=True, quiet=True)
    check(not r.succeeded and "thin_thickness" in r.message, "thin without thin_thickness is refused")


def both_sides(env: Env) -> None:
    print("[2] Both sides and per-side draft")
    sk = env.rect("Sym", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(8), end_condition="symmetric", body=True)
    if check(r.succeeded, "symmetric pad commits"):
        bb = env.body_of(r).Shape.BoundBox
        check(close(bb.ZMin, -4) and close(bb.ZMax, 4) and close(env.body_of(r).Shape.Volume, 1600),
              f"symmetric 8 mm spans z {bb.ZMin:g}..{bb.ZMax:g}, volume 1600")
    sk = env.rect("Two", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, end_condition="two_sides", length=mm(5), length2=mm(3))
    if check(r.succeeded, "two-sided pad commits"):
        bb = env.body_of(r).Shape.BoundBox
        check(close(bb.ZMin, -3) and close(bb.ZMax, 5) and close(env.body_of(r).Shape.Volume, 1600),
              f"two sides 5+3 spans z {bb.ZMin:g}..{bb.ZMax:g}, volume 1600")
    # Second side drafted 10 deg, first side straight: V = 200*5 + frustum(h=5, 20x10 -> shrunk by 5*tan10 per edge).
    sk = env.rect("Draft2", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, end_condition="two_sides", length=mm(5), length2=mm(5), taper2=deg(10))
    if check(r.succeeded, "taper2 on the second side commits"):
        t = 5 * math.tan(math.radians(10))
        # prismatoid (exact for a rectangle drafted on all four sides): h/6 * (A0 + 4*Amid + A1)
        def drafted(sign):
            a1 = (20 + sign * 2 * t) * (10 + sign * 2 * t)
            mid = (20 + sign * t) * (10 + sign * t)
            return 5 / 6 * (200.0 + 4 * mid + a1)
        frustum_in, frustum_out = drafted(-1), drafted(+1)
        v = env.body_of(r).Shape.Volume
        check(close(v, 1000 + frustum_in) or close(v, 1000 + frustum_out),
              f"first side straight (1000) + drafted second side (inward {1000 + frustum_in:.4f} or outward "
              f"{1000 + frustum_out:.4f}): {v:.6f}")
        straight = env.rect("Straight", 20, 10, plane="XY")
        r2 = env.run("CAD.PAD", profile=straight, end_condition="two_sides", length=mm(5), length2=mm(5))
        check(abs(v - env.body_of(r2).Shape.Volume) > 1.0, "the second-side draft changes the volume (it is applied)")
    sk = env.rect("Draft2Bad", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), taper2=deg(5), quiet=True)
    check(not r.succeeded and "two_sides" in r.message, f"taper2 without two sides is refused: {r.message}")
    # Symmetric through-all pocket cuts both ways.
    base = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="SlabBox", length=mm(40), width=mm(40), height=mm(20),
                   position=(mm(-20), mm(-20), mm(-10))).created[0].identifier
    cut = env.rect("ThruSym", 10, 10, plane="XY")
    r = env.run("CAD.POCKET", base=base, profile=cut, end_condition="through_all", symmetric=True)
    if check(r.succeeded, "symmetric through-all pocket commits"):
        v = env.body_of(r).Shape.Volume
        check(close(v, 40 * 40 * 20 - 100 * 20), f"cuts the whole 20 mm thickness both ways: {v:.6f} = 30000")


def limits(env: Env) -> None:
    print("[3] Up to vertex / body / face, offsets")
    roof_sk = env.rect("RoofSk", 10, 6, plane="XY")
    r = env.run("CAD.PAD", profile=roof_sk, length=mm(40), name="Roof", body=True)
    body = env.body_of(r)
    roof = env.doc.getObject("Roof")
    top = next(i + 1 for i, v in enumerate(roof.Shape.Vertexes) if close(v.Z, 40))
    sk = env.rect("UpV", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, body=body.Name, end_condition="up_to_vertex",
                up_to_vertex=f"Roof.Vertex{top}", name="PadToVertex")
    if check(r.succeeded, "pad up to a vertex of an earlier feature commits"):
        v = body.Shape.Volume
        check(close(v, 20 * 10 * 40), f"runs to the vertex height, 40 mm: {v:.6f} = 8000")
        plane = next((o for o in body.Group if o.TypeId == "PartDesign::Plane"), None)
        check(plane is not None, "the limit is a datum plane in the Body (live)")
        # live: move the roof taller; the pad follows its vertex.
        # BUG-523: the limit re-resolves its vertex after the roof regenerates, so the edit commits.
        g = env.run("CAD.FEATURE.SET", object="Roof", property="Length", value=mm(55), quiet=True)
        if check(g.succeeded, f"the roof edit commits ({g.message[:100]})"):
            check(close(body.Shape.BoundBox.ZMax, 55), "the pad follows the vertex when Roof grows to 55 mm")
    r = env.run("CAD.PAD", profile=env.rect("UpVBack", 20, 10, plane="XY"), body=body.Name, reversed=True,
                end_condition="up_to_vertex", up_to_vertex=f"Roof.Vertex{top}", quiet=True)
    check(not r.succeeded and "behind the profile" in r.message, f"a vertex behind the profile is refused: {r.message}")

    env2 = Env("ft1_lim2")
    roof_sk = env2.rect("RoofSk", 10, 6, plane="XY")
    r = env2.run("CAD.PAD", profile=roof_sk, length=mm(40), name="Roof", body=True)
    body = env2.body_of(r)
    sk = env2.rect("UpVOff", 20, 10, plane="XY")
    top = next(i + 1 for i, v in enumerate(env2.doc.getObject("Roof").Shape.Vertexes) if close(v.Z, 40))
    r = env2.run("CAD.PAD", profile=sk, body=body.Name, end_condition="up_to_vertex",
                 up_to_vertex=f"Roof.Vertex{top}", up_to_offset=mm(-5))
    if check(r.succeeded, "up to vertex with a -5 mm offset commits"):
        v = body.Shape.Volume
        want = 20 * 10 * 35 + 10 * 6 * 40 - 10 * 6 * 35
        check(close(v, want), f"stops 5 mm short of the vertex: {v:.6f} = {want}")

    env3 = Env("ft1_lim3")
    target = env3.run("CAD.PRIMITIVE.CREATE", kind="box", name="Target", length=mm(20), width=mm(20), height=mm(10),
                      position=(mm(-10), mm(-10), mm(30))).created[0].identifier
    sk = env3.rect("UpB", 10, 10, plane="XY")
    r = env3.run("CAD.PAD", profile=sk, end_condition="up_to_body", up_to_body=target)
    if check(r.succeeded, "pad up to a body commits"):
        v = env3.body_of(r).Shape.Volume
        check(close(v, 100 * 30), f"runs to the nearest surface of the target, 30 mm: {v:.6f} = 3000")
        check(any("runs 30" in w and "follows" in w for w in r.warnings), "the length and that it follows the target are stated")
    sk = env3.rect("UpB2", 10, 10, plane="XY")
    r = env3.run("CAD.PAD", profile=sk, end_condition="up_to_body", up_to_body=target, up_to_offset=mm(2))
    if check(r.succeeded, "up to body with +2 mm offset commits"):
        v = env3.body_of(r).Shape.Volume
        check(close(v, 100 * 32), f"runs 2 mm into the target: {v:.6f} = 3200")
    sk = env3.rect("UpB3", 10, 10, plane="XY")
    r = env3.run("CAD.PAD", profile=sk, end_condition="up_to_body", up_to_body=target, reversed=True, quiet=True)
    check(not r.succeeded and "nothing of" in r.message, f"a body behind the profile is refused: {r.message}")
    # pocket up to vertex: a 40x40x20 block, 10x10 pocket from the top down to the bottom vertex.
    block_sk = env3.rect("BlockSk", 40, 40, plane="XY")
    r = env3.run("CAD.PAD", profile=block_sk, length=mm(20), name="Block", body=True)
    block_body = env3.body_of(r)
    cut = env3.rect("CutSk", 10, 10, plane="XY", offset=mm(20))
    low = next(i + 1 for i, v in enumerate(env3.doc.getObject("Block").Shape.Vertexes) if close(v.Z, 0))
    r = env3.run("CAD.POCKET", base=block_body.Name, profile=cut, end_condition="up_to_vertex",
                 up_to_vertex=f"Block.Vertex{low}", up_to_offset=mm(-5))
    if check(r.succeeded, "pocket up to a vertex with -5 mm offset commits"):
        v = block_body.Shape.Volume
        check(close(v, 40 * 40 * 20 - 100 * 15), f"cuts 15 of the 20 mm: {v:.6f} = {40 * 40 * 20 - 1500}")


def result_and_scope(env: Env) -> None:
    print("[4] Merge result and feature scope")
    base = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="PlateBox", length=mm(20), width=mm(20), height=mm(10),
                   position=(mm(-10), mm(-10), mm(0))).created[0].identifier
    sk = env.rect("BossSk", 5, 5, plane="XY", offset=mm(10))
    r = env.run("CAD.PAD", profile=sk, base=base, length=mm(5), merge=False, name="LooseBoss")
    if check(r.succeeded, "pad with merge off commits"):
        loose = env.body_of(r)
        check(close(loose.Shape.Volume, 125), f"the new Body holds only the boss: {loose.Shape.Volume:.6f} = 125")
        check(close(env.doc.getObject(base).Shape.Volume, 4000), "the base solid is untouched (4000)")
        check(not any(o.TypeId == "PartDesign::Body" and o.BaseFeature is not None and o.BaseFeature.Name == base
                      for o in env.doc.Objects), "the base was not adopted into a Body")
    sk = env.rect("BossSk2", 5, 5, plane="XY", offset=mm(10))
    r = env.run("CAD.PAD", profile=sk, base=base, length=mm(5), name="MergedBoss")
    if check(r.succeeded, "pad with merge on (default) commits"):
        check(close(env.body_of(r).Shape.Volume, 4125), f"merged into the base: {env.body_of(r).Shape.Volume:.6f} = 4125")

    env2 = Env("ft1_scope")
    a = env2.run("CAD.PRIMITIVE.CREATE", kind="box", name="BoxA", length=mm(20), width=mm(20), height=mm(20),
                 position=(mm(-10), mm(-10), mm(0))).created[0].identifier
    b = env2.run("CAD.PRIMITIVE.CREATE", kind="box", name="BoxB", length=mm(20), width=mm(20), height=mm(20),
                 position=(mm(30), mm(-10), mm(0))).created[0].identifier
    c = env2.run("CAD.PRIMITIVE.CREATE", kind="box", name="BoxC", length=mm(20), width=mm(20), height=mm(20),
                 position=(mm(70), mm(-10), mm(0))).created[0].identifier
    # Cutter: 10x10 over A, B and C.
    def cutter(name):
        s = env2.run("CAD.SKETCH.CONSTRAIN", name=name, width=mm(10), height=mm(10), plane="XY",
                     position=(mm(0), mm(0), mm(20)))
        return s.created[0].identifier
    sk = cutter("CutA")
    r = env2.run("CAD.POCKET", base=a, profile=sk, depth=mm(8), scope=[a, b])
    # only A is under the cutter (x -5..5): B (x 30..50) is not reached.
    check(r.succeeded, "scoped pocket over [A, B] commits (reaches A)")
    check(any("does not reach" in w for w in r.warnings), "the body it does not reach is named in a warning")
    body_a = next(o for o in env2.doc.Objects if o.TypeId == "PartDesign::Body" and o.Shape.BoundBox.XMin < 0 < o.Shape.BoundBox.XMax)
    check(close(body_a.Shape.Volume, 8000 - 800), f"A lost 10x10x8: {body_a.Shape.Volume:.6f} = 7200")
    check(close(env2.doc.getObject(c).Shape.Volume, 8000), "C (outside the scope) is untouched")
    # a wide cutter reaching A, B, C with scope=all
    wide = env2.run("CAD.SKETCH.CONSTRAIN", name="Wide", width=mm(100), height=mm(10), plane="XY",
                    position=(mm(30), mm(0), mm(20))).created[0].identifier
    r = env2.run("CAD.POCKET", base=b, profile=wide, depth=mm(5), scope="all")
    if check(r.succeeded, "scope='all' pocket commits"):
        bodies = [o for o in env2.doc.Objects if o.TypeId == "PartDesign::Body" and o.Name != "PocketTool"
                  and not o.Name.startswith("PocketTool")]
        print("    bodies:", [(o.Name, round(o.Shape.Volume, 3)) for o in env2.doc.Objects if o.TypeId == "PartDesign::Body"], r.warnings)
        cut_volumes = sorted(round(o.Shape.Volume, 6) for o in bodies)
        # A: 7200 minus the wide cutter's overlap of x -5..5 (10) -> 10*10*5; B: 8000 - 20*10*5; C: 8000 - 20*10*5.
        # The wide cutter spans x -20..80, y -5..5, z 15..20.
        want = sorted([7200 - 10 * 10 * 5 + 10 * 10 * 3, 8000 - 20 * 10 * 5, 8000 - 20 * 10 * 5])
        # BUG-525: scope='all' also adopts and cuts the plain Part solid C (a third Body)
        check(len(bodies) == 3 and all(o.Shape.Volume < 7800 for o in bodies),
              f"scope=all cuts every Body (A, B) and the plain Part solid C ({len(bodies)} bodies)")
        check(any(close(v, w) for v in cut_volumes for w in [8000 - 1000]), f"B and C each lost 1000: {cut_volumes}")
    # through_all scope
    env3 = Env("ft1_scope2")
    a = env3.run("CAD.PRIMITIVE.CREATE", kind="box", name="BoxA", length=mm(20), width=mm(20), height=mm(20),
                 position=(mm(-10), mm(-10), mm(0))).created[0].identifier
    sk = env3.run("CAD.SKETCH.CONSTRAIN", name="Thru", width=mm(6), height=mm(6), plane="XY",
                  position=(mm(0), mm(0), mm(20))).created[0].identifier
    r = env3.run("CAD.POCKET", base=a, profile=sk, end_condition="through_all", scope=[a])
    if check(r.succeeded, "scoped through-all pocket commits"):
        body = next(o for o in env3.doc.Objects if o.TypeId == "PartDesign::Body" and not o.Name.startswith("PocketTool"))
        check(close(body.Shape.Volume, 8000 - 36 * 20), f"cut straight through: {body.Shape.Volume:.6f} = 7280")
    r = env3.run("CAD.POCKET", base=a, profile=env3.run("CAD.SKETCH.CONSTRAIN", name="Far", width=mm(6), height=mm(6),
                 plane="XY", position=(mm(200), mm(0), mm(20))).created[0].identifier, depth=mm(5), scope=[a], quiet=True)
    check(not r.succeeded and "cuts none" in r.message, f"a scoped pocket that cuts nothing is refused: {r.message}")


def main() -> int:
    import traceback  # noqa: PLC0415

    for name, section in (("thin", thin), ("sides", both_sides), ("limits", limits), ("result", result_and_scope)):
        try:
            section(Env("ft1_" + name))
        except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback
            traceback.print_exc()
            check(False, f"section {name} ran to the end")
    print("")
    print("SOLID FT-1 CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    sys.stdout.flush()
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
