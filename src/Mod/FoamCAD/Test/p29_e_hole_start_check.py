# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 P29-172 (upstream f394f1b669): CAD.HOLE start_offset, headless.

- PartDesign path: a 20 mm blind hole with start_offset 5 on a 40 mm block's top removes the same volume as
  without it (bore plus the default 118 deg drill point), and its cut starts 5 mm below the top face (the top face
  keeps its full area);
- Part path (body=False): the same, through the Part::Cut hole tool; start_offset -5 starts above the face, so a
  20 mm blind hole goes 15 mm into the material;
- a hole without start_offset is unchanged (R7).
Before the lead merges `param_spec_p29e` into `param_spec.SPEC` this check merges it itself and says so.

Run:  FoamCADCmd Test/p29_e_hole_start_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

from foamcad.facade import param_spec, params as facade_params  # noqa: E402
from foamcad.facade.param_spec_p29e import SPEC_P29E  # noqa: E402

if "start_offset" not in param_spec.SPEC["CAD.HOLE"]:
    print("  [INFO] param_spec_p29e not merged yet (lead hunk); merged here for this run", flush=True)
    for _op, _keys in SPEC_P29E.items():
        param_spec.SPEC[_op].update(_keys)
        facade_params.DECLARED[_op] = frozenset(param_spec.SPEC[_op])

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def mm(v):
    return Quantity(float(v), "mm")


class _Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)

    def run(self, command_id, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                             expected_revision=self.graph.head,
                                             idempotency_key=f"p29e-{_counter[0]}", params=params))
        if not result.succeeded:
            print(f"    -> {command_id}: {result.message}")
        return result


def _top(obj, z):
    return next(f"Face{i}" for i, f in enumerate(obj.Shape.Faces, 1)
                if abs(f.CenterOfMass.z - z) < 1e-6 and abs(f.normalAt(0, 0).z - 1) < 1e-9)


def _result_shape(env, result):
    for ref in reversed(result.created):
        obj = env.doc.getObject(ref.identifier)
        if obj is not None and obj.TypeId in ("PartDesign::Body", "Part::Cut"):
            return obj.Shape
    return None


def case(env, label, start, body, depth=20.0, expect_depth=20.0, expect_top_full=True, tip=0.0):
    """`tip`: the volume a PartDesign Hole's default 118 deg drill point adds to the bore."""
    name = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=mm(40), width=mm(40),
                   height=mm(40)).created[0].identifier
    block = env.doc.getObject(name)
    params = dict(base=name, face=_top(block, 40), diameter=mm(10), end_condition="blind", depth=mm(depth),
                  body=body)
    if start is not None:
        params["start_offset"] = mm(start)
    r = env.run("CAD.HOLE", **params)
    shape = _result_shape(env, r) if r.succeeded else None
    if not check(shape is not None, f"{label}: CAD.HOLE start_offset={start} body={body} succeeds"):
        return
    removed = 64000.0 - shape.Volume
    want = math.pi * 25.0 * expect_depth + tip
    check(abs(removed - want) < 1e-3 * want, f"{label}: removes {removed:.3f} mm3 (a {expect_depth:g} mm bore: "
                                            f"{want:.3f})")
    top = [f for f in shape.Faces if abs(f.CenterOfMass.z - 40) < 1e-6 and f.normalAt(0, 0).z > 0.999]
    area = sum(f.Area for f in top)
    full = 1600.0
    check(abs(area - (full if expect_top_full else full - math.pi * 25.0)) < 1e-3,
          f"{label}: top face area {area:.3f} ({'untouched' if expect_top_full else 'drilled'})")
    if start is not None and start > 0:
        zmax = max((f.BoundBox.ZMax for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"), default=None)
        check(zmax is not None and abs(zmax - (40 - start)) < 1e-6, f"{label}: the bore starts at z={zmax}")


def main():
    print("[P29-172] CAD.HOLE start_offset")
    tip = math.pi * 25.0 * (5.0 / math.tan(math.radians(59.0))) / 3.0
    case(_Env("P29E_HolePD0"), "PartDesign, no offset (unchanged)", None, True, expect_top_full=False, tip=tip)
    case(_Env("P29E_HolePD"), "PartDesign, start 5 into the material", 5.0, True, tip=tip)
    case(_Env("P29E_HolePart0"), "Part, no offset (unchanged)", None, False, expect_top_full=False)
    case(_Env("P29E_HolePart"), "Part, start 5 into the material", 5.0, False)
    case(_Env("P29E_HolePartUp"), "Part, start 5 above the face", -5.0, False, expect_depth=15.0,
         expect_top_full=False)
    print("RESULT: %s (%d failed)" % ("PASS" if not _failures else "FAIL", len(_failures)), flush=True)


main()
