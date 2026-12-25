# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5020: a joint the solver turned round is repaired with the right part.

The solver wants a face before an edge and turns the connectors round when they were picked the other way. What is kept
of the two connectors for Repair (``FoamCADConnector1/2``) and for edits of the parts (``FoamCADMate``) belongs to the
connectors as they are now, also in files where it was left the other way round.

    python Distribution/run_checks.py --filter assembly_joint_repair_turned_native_check --no-units
"""

from __future__ import annotations

import json
import sys
import tempfile
import traceback
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
from FoamApp import Placement, Rotation, Vector  # noqa: E402

from foamcad.cad import assembly_joint_repair, assembly_operations, register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

RESULTS, FAILED = [], []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if ok:
        print("[PASS] BUG-5020 " + label, flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] BUG-5020 {label}  ({detail})")


class Bench:
    """Boxes A (fixed), B and C in an assembly, and a Distance joint of 5 mm between them."""

    def __init__(self, first="B.Edge1", second="A.Face6", fixed=True):
        self.doc = FoamApp.newDocument("Turned")
        asm = self.doc.addObject("Assembly::AssemblyObject", "Asm")
        asm.newObject("Assembly::JointGroup", "Joints")
        for name, size, place in (("A", 10, (0, 0, 0)), ("B", 7, (14, 3, 13)), ("C", 12, (-40, 0, 0))):
            source = self.doc.addObject("Part::Box", "Src" + name)
            source.Length = source.Width = source.Height = size
            link = asm.newObject("App::Link", name)
            link.LinkedObject = source
            link.Placement = Placement(Vector(*place), Rotation())
        self.doc.recompute()
        self.start()
        if fixed:
            self.fix()
        self.create = self.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Distance", reference1=first,
                               reference2=second, distance=Quantity(5.0, "mm"), name="Gap")
        self.joint = next(o for o in self.doc.Objects if hasattr(o, "Reference1"))

    def fix(self):
        native, _utils = assembly_operations._native_joint_modules()
        for name in "AC":
            native.GroundedJoint(self.doc.Joints.newObject("App::FeaturePython", "Ground"), self.doc.getObject(name))

    def start(self):
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), journal=OperationJournal(),
                             capabilities=CapabilityRegistry.from_csv(), document=self.doc)
        register_all(self.facade)
        self.count = 0

    def run(self, operation, **params):
        self.count += 1
        return self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                           idempotency_key=f"k{self.count}", expected_revision=self.graph.head, params=params))

    def parts(self):
        refs = [getattr(self.joint, f"Reference{n}") for n in (1, 2)]
        return "".join(ref[0].Name if ref and ref[0] else "-" for ref in refs)

    def kept(self):
        return "".join((assembly_joint_repair.saved_identity(self.joint, n) or {"object": "-"})["object"] for n in (1, 2))

    def solve(self):
        return self.doc.Asm.solve()

    def as_left_by_old_versions(self):
        """What is kept of the connectors, the other way round, and the file opened again."""
        joint = self.joint
        for prop in ("FoamCADConnector1", "FoamCADConnector2"):
            if json.loads(getattr(joint, prop))["object"] != getattr(joint, "Reference" + prop[-1])[0].Name:
                break
        else:
            joint.FoamCADConnector1, joint.FoamCADConnector2 = joint.FoamCADConnector2, joint.FoamCADConnector1
        path = str(Path(tempfile.mkdtemp(prefix="turned")) / "turned.foamcad")
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        self.doc = FoamApp.openDocument(path)
        self.joint = next(o for o in self.doc.Objects if hasattr(o, "Reference1"))
        self.start()

    def gap(self):
        """How far the joint is from holding (its connectors as the native joint sees them)."""
        errors = getattr(assembly_operations, "relation_errors", lambda assembly: {})  # not in versions before 1.1.7
        return errors(self.doc.Asm).get(self.joint.Name)


def told(result):
    return f"{result.succeeded} {result.message[:220]} {list(result.warnings)}"


def cases(old):
    what = "a file of an earlier version, " if old else ""

    def bench(**how):
        made = Bench(**how)
        made.solve()
        made.doc.recompute()
        if old:
            made.as_left_by_old_versions()
        return made

    b = bench()
    check(what + "the connectors were turned round", b.parts() == "AB", b.parts())
    check(what + "what is kept for a repair is on the same sides", b.kept() == "AB", b.kept())
    result = b.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=b.joint.Name, distance=Quantity(6.0, "mm"))
    check(what + "a later edit keeps the joint", result.succeeded and not b.joint.Suppressed and not result.warnings
          and b.solve() == 0 and not b.gap(), f"{told(result)}, suppressed {b.joint.Suppressed}, off by {b.gap()}")

    b = bench()
    result = b.run("CAD.ASSEMBLY.JOINT.REPAIR", assembly="Asm", joint=b.joint.Name, reference1="C.Face6")
    check(what + "connector 1 (A) moved to C: the joint is between C and B", result.succeeded and b.parts() == "CB"
          and b.kept() == "CB" and not b.gap(), f"{b.parts()}, kept {b.kept()}, {told(result)}, off by {b.gap()}")

    b = bench()
    b.doc.removeObject("A")
    b.doc.recompute()
    result = b.run("CAD.ASSEMBLY.JOINT.REPAIR", assembly="Asm", joint=b.joint.Name, reference1="C.Face6")
    check(what + "part A deleted, connector 1 moved to C: the joint is between C and B", result.succeeded
          and b.parts() == "CB" and not b.gap(), f"{b.parts()}, {told(result)}, off by {b.gap()}")

    b = bench(first="A.Edge1", second="B.Vertex1") if hasattr(assembly_joint_repair, "turned_round") else None
    if b is not None:  # earlier versions make no joint on a vertex
        before = b.parts()
        result = b.run("CAD.ASSEMBLY.JOINT.REPAIR", assembly="Asm", joint=b.joint.Name, reference2="B.Face1")
        check(what + "a repair that itself turns the joint", before == "AB" and result.succeeded
              and b.parts() == b.kept() == "BA" and not b.gap(), f"{before} to {b.parts()}, kept {b.kept()}, {told(result)}")
        result = b.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=b.joint.Name, distance=Quantity(6.0, "mm"))
        check(what + "and an edit after it", result.succeeded and not b.joint.Suppressed and not result.warnings and not b.gap(),
              f"{told(result)}, suppressed {b.joint.Suppressed}, off by {b.gap()}")


def loose_case():
    """Made before a part is fixed, so the joint is turned long after."""
    b = Bench(fixed=False)
    b.fix()
    b.solve()
    b.doc.recompute()
    result = b.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=b.joint.Name, distance=Quantity(6.0, "mm"))
    check("made before a part is fixed, then edited: the joint stays", b.parts() == "AB" and result.succeeded
          and not b.joint.Suppressed and not result.warnings and not b.gap(),
          f"{b.parts()}, suppressed {b.joint.Suppressed}, {told(result)}, off by {b.gap()}")


def main():
    for name, job in (("this version", lambda: cases(False)), ("old files", lambda: cases(True)), ("loose", loose_case)):
        try:
            job()
        except Exception:  # noqa: BLE001
            check(name + " ran to the end", False, traceback.format_exc()[-600:])
        for doc in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(doc)
    print("\n".join(FAILED))
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] the check ran to the end")
sys.stdout.flush()
