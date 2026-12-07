# SPDX-License-Identifier: LGPL-2.1-or-later
"""Enclosure refinements (IB-13), through the facade, headless.

  * CFD.ENCLOSURE.BOX with padding= : one clearance per box face, so the two
    side faces can differ; margins and padding together are refused.
  * CFD.ENCLOSURE.CUSTOM with subtract_obstacles=True : the walls given as
    bounds or as a solid, the model cut out in the same command; a model that
    protrudes is refused and nothing is left behind (R6 D9).
  * CFD.SUBTRACT_OBSTACLE with obstacles=[...] : several bodies cut in one
    step, one fluid volume, wall faces from every obstacle; obstacles that
    overlap each other are refused before anything is built.

Run:  foamcadcmd Test/cfd_enclosure_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    ExecutionMode,
    Facade,
    Quantity,
    Source,
)
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"cfdencl{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    f = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_cfd(f)

    def run(command_id, **params):
        _n[0] += 1
        return f.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                mode=ExecutionMode.EXECUTE,
                idempotency_key=f"cfdencl-{_n[0]}",
                params=params,
            )
        )

    return doc, run


def add(doc, name, shape) -> str:
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj.Name


def mm(v):
    return Quantity(v, "mm")


def padding() -> None:
    print("\nCFD.ENCLOSURE.BOX padding=")
    doc, run = session()
    body = add(doc, "Body", Part.makeBox(100, 40, 20))
    r = run("CFD.ENCLOSURE.BOX", around=[body],
            padding={"-x": mm(50), "+x": mm(300), "-y": mm(0), "+y": mm(80), "-z": mm(0), "+z": mm(60)})
    check("succeeds", r.succeeded, r.message)
    box = doc.getObject(r.created[-1].identifier).Shape.BoundBox if r.succeeded else None
    got = box and (box.XMin, box.XMax, box.YMin, box.YMax, box.ZMin, box.ZMax)
    check("each face has its own clearance (sides differ)",
          got == (-50.0, 400.0, 0.0, 120.0, 0.0, 80.0), str(got))
    both = run("CFD.ENCLOSURE.BOX", around=[body], margins={"side": mm(10)}, padding={"+x": mm(10)})
    check("margins and padding together refused", not both.succeeded, both.message[:120])
    bad = run("CFD.ENCLOSURE.BOX", around=[body], padding={"+q": mm(10)})
    check("unknown face refused", not bad.succeeded, bad.message[:120])


def multi_subtract() -> None:
    print("\nCFD.SUBTRACT_OBSTACLE obstacles=[...]")
    doc, run = session()
    enc = add(doc, "Enclosure", Part.makeBox(200, 100, 100, V(-50, -50, -50)))
    a = add(doc, "A", Part.makeBox(20, 20, 20))
    b = add(doc, "B", Part.makeBox(20, 20, 20, V(60, 0, 0)))
    c = add(doc, "C", Part.makeCylinder(8, 20, V(110, 10, 0)))
    r = run("CFD.SUBTRACT_OBSTACLE", enclosure=enc, obstacles=[a, b, c])
    check("succeeds", r.succeeded, r.message)
    if r.succeeded:
        fluid = doc.getObject(r.created[-1].identifier).Shape
        expected = 200 * 100 * 100 - 2 * 8000 - 3.141592653589793 * 64 * 20
        check("one fluid solid", len(fluid.Solids) == 1, str(len(fluid.Solids)))
        check("volume is the enclosure minus all three", abs(fluid.Volume - expected) < 1e-3,
              f"{fluid.Volume:.3f} vs {expected:.3f}")
        prov = next((x.payload for x in r.artifacts if x.kind == "face_provenance"), {})
        check("provenance lists every obstacle", prov.get("obstacles") == [a, b, c], str(prov.get("obstacles")))
        check("wall faces from all three (6+6+3) and 6 far-field",
              len(prov["faces"]["wall"]) == 15 and len(prov["faces"]["farfield"]) == 6,
              f"{len(prov['faces']['wall'])} / {len(prov['faces']['farfield'])}")

    doc2, run2 = session()
    enc2 = add(doc2, "Enclosure", Part.makeBox(200, 100, 100, V(-50, -50, -50)))
    a2 = add(doc2, "A", Part.makeBox(20, 20, 20))
    b2 = add(doc2, "B", Part.makeBox(20, 20, 20, V(10, 0, 0)))
    before = len(doc2.Objects)
    r2 = run2("CFD.SUBTRACT_OBSTACLE", enclosure=enc2, obstacles=[a2, b2])
    check("overlapping obstacles refused", not r2.succeeded and "overlap" in r2.message, r2.message[:160])
    check("nothing built on refusal", len(doc2.Objects) == before, f"{before} -> {len(doc2.Objects)}")
    r3 = run2("CFD.SUBTRACT_OBSTACLE", enclosure=enc2, obstacle=a2, obstacles=[b2])
    check("obstacle and obstacles together refused", not r3.succeeded, r3.message[:120])


def custom_subtract() -> None:
    print("\nCFD.ENCLOSURE.CUSTOM subtract_obstacles=")
    box_volume = 100 * 40 * 20
    doc, run = session()
    body = add(doc, "Body", Part.makeBox(100, 40, 20))
    walls = {"min": (mm(-50), mm(-50), mm(-50)), "max": (mm(200), mm(100), mm(100))}
    r = run("CFD.ENCLOSURE.CUSTOM", around=[body], bounds=walls, subtract_obstacles=True)
    check("bounds + subtract succeeds", r.succeeded, r.message)
    if r.succeeded:
        check("an enclosure and a fluid volume are created", len(r.created) >= 2, str(len(r.created)))
        fluid = doc.getObject(r.created[-1].identifier).Shape
        expected = 250 * 150 * 150 - box_volume
        check("fluid volume is the enclosure minus the model", abs(abs(fluid.Volume) - expected) < 1e-3,
              f"{fluid.Volume:.3f} vs {expected:.3f}")
    plain = run("CFD.ENCLOSURE.CUSTOM", around=[body], bounds=walls, name="Plain")
    check("without the flag only the enclosure is created", plain.succeeded and len(plain.created) == 1,
          str(len(plain.created)))
    bad = run("CFD.ENCLOSURE.CUSTOM", around=[body], bounds=walls, subtract_obstacles="yes")
    check("a non-boolean flag is refused", not bad.succeeded, bad.message[:120])

    doc2, run2 = session()
    body2 = add(doc2, "Body", Part.makeBox(100, 40, 20))
    solid = add(doc2, "Tunnel", Part.makeBox(300, 200, 200, V(-100, -80, -80)))
    r2 = run2("CFD.ENCLOSURE.CUSTOM", around=[body2], shape=solid, subtract_obstacles=True)
    check("solid + subtract succeeds", r2.succeeded, r2.message)
    if r2.succeeded:
        fluid = doc2.getObject(r2.created[-1].identifier).Shape
        expected = 300 * 200 * 200 - box_volume
        check("fluid from the supplied solid", abs(abs(fluid.Volume) - expected) < 1e-3,
              f"{fluid.Volume:.3f} vs {expected:.3f}")
        check("the supplied solid is untouched", abs(abs(doc2.getObject(solid).Shape.Volume) - 300 * 200 * 200) < 1e-6)

    doc3, run3 = session()
    body3 = add(doc3, "Body", Part.makeBox(100, 40, 20))
    before = len(doc3.Objects)
    small = {"min": (mm(0), mm(0), mm(0)), "max": (mm(60), mm(40), mm(20))}
    r3 = run3("CFD.ENCLOSURE.CUSTOM", around=[body3], bounds=small, subtract_obstacles=True)
    check("too small is refused", not r3.succeeded and "protrudes" in r3.message, r3.message[:160])
    check("nothing is created on the refusal", len(doc3.Objects) == before, f"{before} -> {len(doc3.Objects)}")


def main() -> int:
    for step in (padding, custom_subtract, multi_subtract):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            check(f"{step.__name__} raised", False, repr(exc))
    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
