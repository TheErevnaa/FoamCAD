# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared by the PLAN-038 checks of links that go stale (p38_*_native_check.py): a7_env with every command family."""
import traceback

from a7_env import Env, check, deg, mm

import FoamApp
from foamcad.agent.discovery import register_families
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Facade
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.semantic import RegionTable


class Session(Env):
    def __init__(self, name="Stale"):
        for doc in list(FoamApp.listDocuments()):  # two open documents make some references ambiguous
            FoamApp.closeDocument(doc)
        super().__init__(name)
        self.doc.UndoMode = 1
        register_families(self.facade)

    def must(self, command_id, **params):
        result = self.run(command_id, quiet=True, **params)
        if not result.succeeded:
            raise RuntimeError(f"{command_id}: {result.message}")
        self.doc.recompute()
        return result


class Opened(Session):
    """The same on a document that was opened from a file."""

    def __init__(self, doc):
        self.doc, self.graph = doc, RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=doc)
        doc.UndoMode = 1
        register_families(self.facade)


def payload(result, kind):
    return next((a.payload for a in reversed(result.artifacts) if a.kind == kind), {})


def flat(obj, axis, at):
    """The number of the largest plane face of `obj` square to `axis` at `at`."""
    found = [(f.Area, i) for i, f in enumerate(obj.Shape.Faces, 1) if abs(getattr(f.CenterOfMass, axis) - at) < 1e-6
             and getattr(f.BoundBox, axis.upper() + "Length") < 1e-6]
    return max(found)[1]


# The commands that put a feature on the body "Plate" (100 x 50 x 20 at the origin) and replace it by their result.
def hole(doc, **more):
    at = doc.Plate.Shape.BoundBox  # a joint may have moved the plate
    return dict(base="Plate", face="Face%d" % flat(doc.Plate, "z", at.ZMax), position=[mm(50), mm(25), mm(at.ZMax)],
                diameter=mm(10), end_condition="through_all", **more)


def end_face(doc):
    return [flat(doc.Plate, "x", 100)]


FILLET = ("CAD.FILLET", lambda doc: dict(base="Plate", edges=[1], radius=mm(4)), "Fillet")
PULL = ("DIRECT.PULL.PLANAR", lambda doc: dict(base="Plate", faces=end_face(doc), distance=mm(30)), "Pull")
HOLE = ("CAD.HOLE", hole, "Body")
DRAFT = ("CAD.DRAFT", lambda doc: dict(base="Plate", faces=end_face(doc), neutral_face=flat(doc.Plate, "z", 0),
                                       angle=deg(5)), "Draft")
SCALE = ("CAD.SCALE", lambda doc: dict(target="Plate", factor=2.0), "Plate_Scaled")
#: title: (command, parameters, name of the result)
REPLACES = {
    "Fillet": FILLET,
    "Fillet with a name": ("CAD.FILLET", lambda doc: dict(base="Plate", edges=[1], radius=mm(4), name="Round"), "Round"),
    "Chamfer": ("CAD.CHAMFER", lambda doc: dict(base="Plate", edges=[1], distance=mm(4)), "Chamfer"),
    "Shell": ("CAD.SHELL", lambda doc: dict(base="Plate", faces=end_face(doc), thickness=mm(3)), "Shell"),
    "Hole": HOLE,
    "Pull": PULL,
    "Combine": ("DIRECT.COMBINE.SUBTRACT", lambda doc: dict(base="Plate", tool="Tool"), "Cut"),
    "Draft": DRAFT,
    "Scale": SCALE,
}


def stale(doc):
    return [o.Name for o in doc.Objects if "Touched" in o.State or "Invalid" in o.State]


def section(label, run, *args):
    """One case: what breaks in it is a failed row, and the cases after it still run."""
    print(f"[{label}]", flush=True)
    try:
        run(*args)
    except Exception:  # noqa: BLE001
        check(False, f"{label}: the case ran to its end\n{traceback.format_exc()[-900:]}")
