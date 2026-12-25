# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared harness for the A7 feature-option checks (FoamCADCmd): a facade over a fresh document."""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
# Development runs import this file's own tree, not the build copy FoamCAD preloaded; the full runs
# (run_checks after a locked build) execute the same files from the build, where this is a no-op.
sys.path.insert(0, str(_HERE))
_loaded = getattr(sys.modules.get("foamcad"), "__file__", None)
if _loaded and Path(_loaded).resolve().parents[1] != _HERE:  # BUG-5013: dropping this tree's own left the tests imported before with the old modules
    for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
        del sys.modules[_name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
failures: list[str] = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        failures.append(description)
    return bool(condition)


def close(a, b, tol=1e-3):
    return abs(a - b) <= tol * max(1.0, abs(b))


def mm(v):
    return Quantity(float(v), "mm")


def deg(v):
    return Quantity(float(v), "deg")


def vec(*c):
    return tuple(mm(x) for x in c)


class Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        try:  # the direct (DIRECT.*) handlers live apart from the cad ones
            from foamcad.direct import register_all as register_direct
            register_direct(self.facade)
        except Exception:  # noqa: BLE001
            pass

    def run(self, command_id, quiet=False, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head,
            idempotency_key=f"a7-{_counter[0]}", params=params))
        if not result.succeeded and not quiet:
            print(f"    -> {command_id}: {result.message}", flush=True)
        return result

    def obj(self, ref):
        return self.doc.getObject(ref if isinstance(ref, str) else ref.identifier)

    def last(self, result):
        return self.obj(result.created[-1]) if result.created else None

    def box(self, name, l, w, h, at=(0, 0, 0)):
        r = self.run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(l), width=mm(w),
                     height=mm(h), position=tuple(mm(c) for c in at))
        return r.created[0].identifier

    def top(self, name, z=None):
        o = self.doc.getObject(name)
        z = o.Shape.BoundBox.ZMax if z is None else z
        return next(f"Face{i}" for i, f in enumerate(o.Shape.Faces, 1)
                    if abs(f.CenterOfMass.z - z) < 1e-6 and abs(f.normalAt(0, 0).z - 1) < 1e-9)


def finish(label):
    print(f"{label}: {len(failures)} failure(s)", flush=True)
    if failures:
        raise RuntimeError("; ".join(failures))
