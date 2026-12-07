# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3 lane L2: inline vs routed parity for the DIRECT / PREP ops no certification check routes.

Nine ops are not issued by any existing corpus check, so `p3l2_routed_replay_check.py` never routes them:
DIRECT.PULL.UP_TO, DIRECT.REPLACE_FACE.NURBS, PREP.FIX_INEXACT_EDGES, PREP.MESH_TO_SOLID, PREP.REMOVE_DUPLICATES,
PREP.REMOVE_EXTRA_EDGES, PREP.SHARE_TOPOLOGY, PREP.SIMPLIFY, PREP.WRAP.ENVELOPE.

Each case builds the same real fixture in two documents. One runs the command with `Facade.execute`; the other goes
through `Facade.submit` on a `Scheduler` with a `LoopbackExecutor` (the handler runs on a replica and its change set is
adopted). The result status, the created objects and their geometry (volume, solid / face / edge counts, validity) must
match. The two L0/P2 defects found by the replay harness (BUG-2213/2214/2215: adopted Python proxies not executing, a
reopened snapshot closing itself) are worked around the same way the harness does, because without them a routed run
fails for reasons that are not this family's: set P3L2_NOFIX=1 to run without the workarounds.

Second section: measured inline time (median of 15 fresh runs) for the five ops with no instant-ops.json entry.

Run:  FoamCADCmd Test/p3l2_uncovered_ops_check.py      Judged by [PASS]/[FAIL] lines.
"""
from __future__ import annotations

import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

for _n in tuple(sys.modules):  # the build's copy of foamcad would shadow src/
    if _n == "foamcad" or _n.startswith("foamcad."):
        del sys.modules[_n]

import FoamApp  # noqa: E402
import Mesh  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.sched import adopt as _adopt  # noqa: E402
from foamcad.sched import state_mirror  # noqa: E402
from foamcad.sched.executors import LoopbackExecutor  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
failures: list = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    if not condition:
        failures.append(description)
    return condition


def mm(value):
    return Quantity(float(value), "mm")


if not os.environ.get("P3L2_NOFIX"):
    def _rebind(facade, child, result):          # BUG-2213 workaround: re-attach adopted Python proxies
        doc = facade._document
        for ref in (*result.created, *result.modified):
            obj = doc.getObject(ref.identifier) if ref.kind == "object" else None
            proxy = getattr(obj, "Proxy", None) if obj is not None else None
            if proxy is not None:
                obj.Proxy = proxy

    _adopt.POST_APPLY.append(_rebind)

    from foamcad.replica import worker as _worker   # BUG-2214 workaround: close the old replica document first

    def _snapshot(self, msg):
        if _worker._file_sha(msg.path) != msg.sha256:
            raise _worker.PayloadCorrupt("snapshot sha256 mismatch")
        old, self.doc = self.doc, None
        if old is not None:
            self.api.close(old)
        self.doc = self.api.open_snapshot(msg.path, self.name)
        self.api.adopt_seq(self.doc, msg.seq)
        self.snapshots += 1
        self.log.append(("snapshot", str(msg.seq)))
        return self._ack()

    _worker.ReplicaWorker._snapshot = _snapshot

_counter = [0]


class Session:
    def __init__(self, label, routed):
        _counter[0] += 1
        self.doc = FoamApp.newDocument("p3l2_%s_%d" % (label, _counter[0]))
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        for family in state_mirror.families():
            family.register_all(self.facade)
        self.routed = routed
        if routed:
            Scheduler(self.facade, LoopbackExecutor(FoamAppApi(FoamApp), workers=1, verify=True))

    def add(self, name, shape=None, type_id="Part::Feature"):
        obj = self.doc.addObject(type_id, name)
        if shape is not None:
            obj.Shape = shape
        self.doc.recompute()
        return obj

    def mesh(self, name, mesh):
        obj = self.doc.addObject("Mesh::Feature", name)
        obj.Mesh = mesh
        self.doc.recompute()
        return obj

    def run(self, op, **params):
        _counter[0] += 1
        command = Command(op, Actor.USER, Source.GUI, self.graph.head, "p3l2-%s" % uuid4().hex, params)
        if not self.routed:
            return self.facade.execute(command), "inline"
        receipt = self.facade.submit(command)
        assert receipt.done, "loopback receipt not done"
        return receipt.result, receipt.outcome

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def signature(session, result):
    """Status, and per created object: type, volume, solid / face / edge counts, validity."""
    rows = []
    for ref in result.created:
        obj = session.doc.getObject(ref.identifier)
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            rows.append((ref.identifier, getattr(obj, "TypeId", None), None))
            continue
        rows.append((ref.identifier, obj.TypeId, round(shape.Volume, 6), len(shape.Solids), len(shape.Faces),
                     len(shape.Edges), bool(shape.isValid())))
    return result.status.value, len(result.modified), rows


# ---------------------------------------------------------------- fixtures: (session) -> (op, params)

def top_face(shape, z):
    return next(i for i, f in enumerate(shape.Faces, 1)
                if type(f.Surface).__name__ in ("Plane", "BSplineSurface") and abs(f.CenterOfMass.z - z) < 1e-7)


def fx_up_to(s):
    base = s.add("PullBase", Part.makeBox(10, 10, 10))
    s.add("PullLimit", Part.makePlane(10, 10, V(0, 0, 15), V(0, 0, 1)))
    return "DIRECT.PULL.UP_TO", dict(base=base.Name, faces=[top_face(base.Shape, 10)], target="PullLimit",
                                     target_face=1)


def fx_nurbs(s):
    base = s.add("NurbsBase", Part.makeBox(10, 20, 30).toNurbs())
    face = top_face(base.Shape, 30)
    s.add("CopyFace", base.Shape.Faces[face - 1].copy())
    return "DIRECT.REPLACE_FACE.NURBS", dict(base=base.Name, face=face, replacement="CopyFace", replacement_face=1,
                                             boundary_tolerance=mm(0.001), max_deviation=mm(0.001))


def fx_inexact(s):
    top = Part.makeBox(10, 10, 10).Faces[5]
    wire = top.OuterWire.copy()
    wire.translate(V(0, 0, 5e-4))
    base = s.add("InexactSubject", Part.Face(Part.Plane(top.CenterOfMass, V(0, 0, 1)), wire))
    return "PREP.FIX_INEXACT_EDGES", dict(target=base.Name)


def fx_mesh_to_solid(s):
    path = os.path.join(tempfile.mkdtemp(prefix="p3l2_"), "sphere.stl")
    Mesh.createSphere(10.0, 30).write(path)
    return "PREP.MESH_TO_SOLID", dict(path=path)


def fx_duplicates(s):
    box = Part.makeBox(30, 20, 40)
    base = s.add("Dup", Part.makeCompound([box, box.copy()]))
    return "PREP.REMOVE_DUPLICATES", dict(target=base.Name)


def fx_extra_edges(s):
    fused = Part.makeBox(20, 20, 20).fuse(Part.makeBox(20, 20, 20, V(20, 0, 0)))
    base = s.add("Fused", fused)
    return "PREP.REMOVE_EXTRA_EDGES", dict(target=base.Name)


def fx_share(s):
    a = s.add("A", Part.makeBox(10, 10, 10))
    b = s.add("B", Part.makeBox(10, 10, 10, V(10, 0, 0)))
    c = s.add("C", Part.makeBox(4, 4, 4, V(3, 3, 10)))
    return "PREP.SHARE_TOPOLOGY", dict(bodies=[a.Name, b.Name, c.Name])


def fx_simplify(s):
    base = s.add("Seam", Part.makeBox(5, 10, 10).fuse(Part.makeBox(5, 10, 10, V(5, 0, 0))))
    return "PREP.SIMPLIFY", dict(target=base.Name)


def fx_wrap(s):
    verts, facets = Part.makeBox(10, 10, 10).tessellate(1.0)
    tris = [[tuple(float(c) for c in verts[i]) for i in tri] for tri in facets]
    s.mesh("Soup", Mesh.Mesh(tris))
    return "PREP.WRAP.ENVELOPE", dict(targets=["Soup"], resolution=mm(1.0), gap_close=mm(1.0), name="Envelope")


def fx_section(s):  # a census-gap op, covered by direct_structure_corpus_check; here only timed
    base = s.add("SecBase", Part.makeBox(10, 10, 10))
    return "DIRECT.SECTION_EDIT", dict(base=base.Name, offset=mm(5), axis="Z")


CASES = (fx_up_to, fx_nurbs, fx_inexact, fx_mesh_to_solid, fx_duplicates, fx_extra_edges, fx_share, fx_simplify,
         fx_wrap)
CENSUS_GAP = (fx_up_to, fx_section, fx_inexact, fx_extra_edges, fx_simplify)


def parity():
    for fixture in CASES:
        label = fixture.__name__[3:]
        inline, routed = Session(label + "_i", False), Session(label + "_r", True)
        try:
            op, params = fixture(inline)
            _op2, params2 = fixture(routed)
            ri, _ = inline.run(op, **params)
            rr, outcome = routed.run(op, **params2)
            print("%s: inline %s | routed %s (%s)" % (op, ri.status.value, rr.status.value if rr else None, outcome),
                  flush=True)
            if not check(ri.succeeded, "%s: inline run commits (%s)" % (op, (ri.message or "")[:100])):
                continue
            if not check(rr is not None, "%s: routed run produced a result (%s)" % (op, outcome)):
                continue
            si, sr = signature(inline, ri), signature(routed, rr)
            check(si[0] == sr[0], "%s: same status %s" % (op, si[0]))
            check(len(si[2]) == len(sr[2]) and len(si[2]) >= 1, "%s: same number of created objects (%d)"
                  % (op, len(si[2])))
            check(si == sr, "%s: same volume / solids / faces / edges / validity: %s" % (op, si[2]))
            check(routed.doc.UndoCount == inline.doc.UndoCount,
                  "%s: same undo depth (%d)" % (op, inline.doc.UndoCount))
        except BaseException as exc:  # noqa: BLE001 - one case must not stop the next
            import traceback
            traceback.print_exc(file=sys.stdout)
            check(False, "%s raised %r" % (label, exc))
        finally:
            inline.close()
            routed.close()


def timing(reps=15):
    print("\nMeasured inline ms for the ops with no instant-ops.json entry (median / max of %d fresh runs)" % reps,
          flush=True)
    for fixture in CENSUS_GAP:
        times = []
        op = None
        for _ in range(reps):
            session = Session("t", False)
            try:
                op, params = fixture(session)
                started = time.perf_counter()
                result, _ = session.run(op, **params)
                times.append((time.perf_counter() - started) * 1000.0)
                if not result.succeeded:
                    print("  note: %s did not commit: %s" % (op, (result.message or "")[:80]))
            finally:
                session.close()
        print("  CENSUS %-28s p50 %8.2f ms  max %8.2f ms  n=%d" % (op, statistics.median(times), max(times),
                                                                    len(times)), flush=True)


def main():
    print("PLAN-019 P3-L2 uncovered ops: inline vs routed parity", flush=True)
    parity()
    timing()
    print("\n[%s] p3l2 uncovered ops: %d failure(s)" % ("PASS" if not failures else "FAIL", len(failures)))
    return 1 if failures else 0


# FoamCADCmd names the module after the file; run_checks runs it through runpy (no __spec__).
if __name__ in ("__main__", Path(__file__).stem) or globals().get("__spec__") is None:
    sys.exit(main())
