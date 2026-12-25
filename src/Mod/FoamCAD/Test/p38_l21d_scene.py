# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 21d: what its three checks share (a document with a facade, the count of right and wrong lines)."""
from __future__ import annotations

import faulthandler
import sys
import tempfile
import traceback
from pathlib import Path

for _folder in (Path(__file__).resolve().parents[1], Path.cwd()):
    if (_folder / "foamcad").is_dir():
        sys.path.insert(0, str(_folder))
        break

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

faulthandler.dump_traceback_later(170, exit=True)  # a hang ends this process, and only this one
V = FoamApp.Vector
folder = Path(tempfile.mkdtemp())
count = {"pass": 0, "fail": 0}
lines = []  # printed at the end: into a file, the C++ side writes over what Python printed in between


def check(label, ok, got=""):
    count["pass" if ok else "fail"] += 1
    lines.append("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (got,)))


def mm(value):
    return Quantity(float(value), "mm")


def point(*values):
    return [mm(v) for v in values]


def box_of(shape):
    b = shape.BoundBox
    return [round(v, 2) + 0.0 for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]


class Scene:
    def __init__(self, document=None):
        self.doc = document or FoamApp.newDocument("Scene")
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)
        self.count = 0

    def run(self, operation, must=False, **params):
        self.count += 1
        result = self.facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="%s-%d" % (self.doc.Name, self.count), params=params))
        if must and not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, result.message))
        return result

    def made(self, operation, **params):
        return self.doc.getObject(self.run(operation, must=True, **params).created[0].identifier)

    def bodies(self):
        return [o for o in self.doc.Objects if o.TypeId == "Part::Feature" and not o.Shape.isNull()]


def said(result):
    """All the user is told: the message and the warnings."""
    return " | ".join([result.message or "", *map(str, result.warnings)])


def run_scenes(name, scenes) -> int:
    for scene in scenes:
        lines.append("== %s" % scene.__name__)
        try:
            scene()
        except Exception:  # noqa: BLE001 - the other scenes still run
            check("%s broke off" % scene.__name__, False, traceback.format_exc())
        for document in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(document)
    print("\n".join(["", *lines]), flush=True)
    print("%s: %d pass, %d fail" % (name, count["pass"], count["fail"]), flush=True)
    faulthandler.cancel_dump_traceback_later()
    return 1 if count["fail"] else 0
