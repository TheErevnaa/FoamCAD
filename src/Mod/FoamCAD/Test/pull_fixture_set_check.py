# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2A.1: the planar-pull fixture set, through the facade, headless. Run: FoamCADCmd Test/pull_fixture_set_check.py

Each fixture is `DIRECT.PULL.PLANAR` on one face of a real body; the expected volume change is distance x face
area. Two verdicts per fixture:
  safe   -- never a wrong commit: either COMMITTED with the right volume, or refused with the base visibility unchanged, no
            object left behind and a reason that is not empty (PLAN-021 2A.0; BUG-2345 committed the slab alone);
  commit -- COMMITTED with |dV - d*A| <= 5 % of d*A (+1e-9 of the body for volume integration), one undo-able
            node (PLAN-021 2A.3). Not asked of the fixtures read from Pavilion_Shell.FCStd: that file was saved
            by the fixed-point writer (BUG-2351) and its bodies lost digits, so the kernel's Boolean on them is
            wrong (2A/pull_spike.log); they must only be safe. The same faces read from the STEP exports must
            commit (2A/pull_spike_step.log: Booleans of 2-3 s with the right volume).
The door jamb also runs through the offload service (the worker's compute run in this process, as
`offload_pull_planar_native_check` does): it must end in the worker, never in the in-process fallback (BUG-2346).
A fixture whose model file is missing prints [SKIP] with the path; it is never a pass, and a run in which no
fixture ran at all fails.
Env: PULL_FIXTURES  comma-separated fixture names to run (default: all).
"""
import os
import queue
import shutil
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.facade.envelope import ExecutionMode, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.offload.service import OffloadService  # noqa: E402
from test_offload_service_native import InProcessLauncher  # noqa: E402

ROOT = r"N:\FoamCAD"
PAVILION_FCSTD = os.path.join(ROOT, "Pavilion_Shell.FCStd")
PAVILION_STEP = os.path.join(ROOT, "Pavilion_Handoff", "Pavilion_Shell.step")
VENTS50_STEP = os.path.join(ROOT, "Pavilion_Handoff", "Pavilion_Shell_vents50.step")
VENTS300_STEP = os.path.join(ROOT, "Pavilion_Handoff", "Pavilion_Shell_vents300.step")

failures = []
TMP = tempfile.mkdtemp(prefix="pullfix_")


def check(label, ok, detail=""):
    if not ok:
        failures.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def skip(label, why):
    print("[SKIP] %s: %s" % (label, why), flush=True)


def fcstd_body(name):
    """The object `name` of a fresh copy of the pavilion FCStd."""
    def load():
        copy = os.path.join(TMP, "%s_%s.FCStd" % (name, uuid4().hex[:6]))
        shutil.copy2(PAVILION_FCSTD, copy)
        doc = FoamApp.openDocument(copy)
        return doc, doc.getObject(name)
    return PAVILION_FCSTD, load


def step_body(path):
    def load():
        shape = Part.read(path)
        doc = FoamApp.newDocument("PullFixture")
        obj = doc.addObject("Part::Feature", "Body")
        obj.Shape = shape.Solids[0] if len(shape.Solids) == 1 else shape
        doc.recompute()
        return doc, obj
    return path, load


def built_body(make):
    def load():
        doc = FoamApp.newDocument("PullFixture")
        obj = doc.addObject("Part::Feature", "Body")
        obj.Shape = make()
        doc.recompute()
        return doc, obj
    return None, load


def plate():
    holes = Part.makeCompound([Part.makeCylinder(4, 40, FoamApp.Vector(20 + 38 * i, 20 + 38 * j, -10))
                               for i in range(30) for j in range(30)])
    return Part.makeBox(1200, 1200, 20).cut(holes)


def top_face(shape):
    """1-based index of the face with the highest centre on +Z."""
    return max(range(len(shape.Faces)), key=lambda k: shape.Faces[k].CenterOfMass.z) + 1


# (name, (path or None, loader), face index or picker, distances, expected face area mm2 or None, routes,
#  commit expected)
FIXTURES = [
    ("box", built_body(lambda: Part.makeBox(100, 80, 60)), top_face, (5.0, -5.0), 8000.0, ("inline",), True),
    ("plate906", built_body(plate), top_face, (5.0,), None, ("inline",), True),
    ("slot_wall_1303_step", step_body(PAVILION_STEP), 1303, (20.0, 5.0, -20.0), 29377.0, ("inline",), True),
    ("door_jamb_1647_step", step_body(VENTS50_STEP), 1647, (437.2,), 212939.0, ("inline", "worker"), True),
    ("vents50_step_65", step_body(VENTS50_STEP), 65, (20.0,), None, ("inline",), True),
    # the largest planar face (2D.5 live pick on the FCStd body: refused "the pulled result is invalid")
    ("floor_1558_step", step_body(PAVILION_STEP), 1558, (5.0,), 1475557.7, ("preview", "inline"), True),
    ("vents300_step_905", step_body(VENTS300_STEP), 905, (621.5,), None, ("inline",), True),
    # BUG-2351-damaged bodies (fixed-point FCStd). BUG-2536: dispatch heals them first; on build 6 the slot wall
    # committed +20, +5 and -20 mm with the right volume against the healed body, so it is expected to commit
    ("slot_wall_1303", fcstd_body("PavilionShell"), 1303, (20.0, 5.0, -20.0), 29377.0, ("inline",), True),
    # BUG-2535 (FeaturePartFuse.cpp, build 7): MultiFuse refine no longer damages the shared edges, so it commits
    ("floor_1558", fcstd_body("PavilionShell"), 1558, (5.0,), 1475557.7, ("preview", "inline"), True),
    ("door_jamb_1647", fcstd_body("Pavilion_Shell_vents50"), 1647, (437.2,), 212939.0, ("inline", "worker"), False),
]


def facade_for(doc):
    facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_all(facade)
    register_direct(facade)
    return facade


def through_worker(facade, command):
    """The offload service's outcome for `command`, the worker's compute run in this process."""
    posts = queue.Queue()
    root = tempfile.mkdtemp(prefix="pullfix_worker_", dir=TMP)
    job = OffloadService(facade, InProcessLauncher(root), posts.put).submit(command)
    while not job.done.is_set():
        try:
            posts.get(timeout=0.05)()
        except queue.Empty:
            pass
    outcome = job.outcome.value if hasattr(job.outcome, "value") else str(job.outcome)
    # FELL_BACK: the worker's result was set aside and the pull recomputed in-process (BUG-2346)
    return ("COMMITTED" if outcome == "committed" else outcome.upper()), job.detail or ""


def run(name, doc, body, index, distance, route, commit_expected):
    label = "%s %+g mm %s" % (name, distance, route)
    shape = body.Shape
    face = shape.Faces[index - 1]
    volume, faces_before = abs(shape.Volume), len(shape.Faces)
    expected = distance * face.Area
    names, visible = [o.Name for o in doc.Objects], body.Visibility
    facade = facade_for(doc)
    command = Command(command_id="DIRECT.PULL.PLANAR", actor=Actor.USER, source=Source.GUI,
                      expected_revision=facade.head, idempotency_key=uuid4().hex,
                      params={"base": body.Name, "faces": [index], "distance": Quantity(distance, "mm")},
                      **({"mode": ExecutionMode.PREVIEW_ONLY} if route == "preview" else {}))
    began, result = time.perf_counter(), None
    try:
        if route == "worker":
            status, message = through_worker(facade, command)
        else:
            result = facade.execute(command)
            status, message = result.status.value, result.message or ""
    except Exception as exc:  # noqa: BLE001 - reported as the outcome
        status, message = "RAISED", "%s: %s" % (type(exc).__name__, exc)
    elapsed = time.perf_counter() - began
    added = [o for o in doc.Objects if o.Name not in names]
    print("  %s: %s in %.1f s; %s" % (label, status, elapsed, message[:400]), flush=True)
    if route == "preview":
        # the Pull panel's preview runs this command on a clone: a sound body previews, a damaged one is refused
        # with the soundness text (2D.5 live saw "the pulled result is invalid" from the old build)
        if commit_expected:
            # a preview is CANCELLED with a preview_metrics artifact (facade/preview.py), never PREVIEWED
            metrics = next((a.payload for a in getattr(result, "artifacts", ()) if a.kind == "preview_metrics"), {})
            for obj in metrics.get("objects", ()):
                if obj.get("deviation"):
                    print("    deviation %s: %s" % (obj["object"], obj["deviation"]), flush=True)
            check("%s previews: CANCELLED, would succeed (%s)" % (label, status),
                  status == "CANCELLED" and metrics.get("would_succeed") is True)
        else:
            check("%s refused with the soundness text" % label, "inside/outside test fails" in message,
                  "(%s)" % status)
        check("%s leaves the document unchanged" % label,
              [o.Name for o in doc.Objects] == names and body.Visibility == visible)
        return
    if status == "COMMITTED":
        node = added[-1] if added else None
        # BUG-2536: dispatch heals an inherited-tolerance body inside the edit (`_heal_inherited` installs the healed
        # shape on the base, same undo step) and the pull computes on that body: it is the baseline, not the body as
        # loaded (PavilionShell: the heal moves -347,894 mm3, the slot wall's +20 mm pull read ratio 0.3849).
        if body.Shape.Volume != shape.Volume:
            print("    baseline: the body dispatch healed, %.0f mm3 (as loaded %.0f mm3)" % (
                abs(body.Shape.Volume), volume), flush=True)
        shape = body.Shape
        volume = abs(shape.Volume)
        grown = abs(node.Shape.Volume) - volume if node is not None else 0.0
        right = node is not None and abs(grown - expected) <= 0.05 * abs(expected) + 1e-9 * volume
        print("    dV %.0f mm3, expected d*A %.0f mm3 (ratio %.4f), faces %d -> %d, valid %s" % (
            grown, expected, grown / expected if expected else 0.0, faces_before,
            len(node.Shape.Faces) if node else -1, node.Shape.isValid() if node else None), flush=True)
        check("%s safe: committed with the right volume" % label, right)
        if commit_expected:
            check("%s commit" % label, right)
        if node is not None:
            # PLAN-021 2A worker attest gate: the worker route commits the inline result, and the material numbers
            # the commit compared (the worker's, when attested) equal a fresh host measurement to 1e-12
            from foamcad.direct import stack as direct_stack

            after, faces_after = abs(node.Shape.Volume), len(node.Shape.Faces)
            used_after, used_before = direct_stack.material_volume(node.Shape), direct_stack.material_volume(shape)
            check("%s compared material equals the host's to 1e-12" % label,
                  abs(used_after - after) <= 1e-12 * after and abs(used_before - volume) <= 1e-12 * volume,
                  "(after %r vs %r, before %r vs %r)" % (used_after, after, used_before, volume))
            twin = ROUTES.setdefault((name, distance), {})
            twin[route] = (faces_after, after)
            if "inline" in twin and "worker" in twin:
                (fi, vi), (fw, vw) = twin["inline"], twin["worker"]
                check("%s %+g mm: worker and inline commit the same body" % (name, distance),
                      fi == fw and abs(vi - vw) <= 1e-9 * vi, "(faces %d vs %d, volume %r vs %r)" % (fi, fw, vi, vw))
        for obj in reversed(added):  # back to the fixture for the next distance
            doc.removeObject(obj.Name)
        body.Visibility = visible
        doc.recompute()
    else:
        kept = not added and body.Visibility == visible and len(body.Shape.Faces) == faces_before
        check("%s safe: refused, base visibility and shape unchanged, nothing left behind" % label,
              kept and bool(message.strip()), "(objects added: %s)" % [o.Name for o in added])
        if commit_expected:
            check("%s commit" % label, False, "(%s)" % status)
        for obj in reversed(added):
            doc.removeObject(obj.Name)
        body.Visibility = visible


ROUTES = {}  # (fixture, distance) -> {route: (faces, |volume|)} of the committed node
selected = [s for s in os.environ.get("PULL_FIXTURES", "").split(",") if s]
ran = []
for name, (path, load), pick, distances, area, routes, commit_expected in FIXTURES:
    if selected and name not in selected:
        continue
    if path is not None and not os.path.exists(path):
        skip(name, "model file missing: %s" % path)
        continue
    began = time.perf_counter()
    doc, body = load()
    shape = body.Shape
    index = pick(shape) if callable(pick) else pick
    print("%s: %s %s, %d faces, %d solids, loaded in %.1f s; Face%d %s %.0f mm2" % (
        name, body.Name, body.TypeId, len(shape.Faces), len(shape.Solids), time.perf_counter() - began, index,
        type(shape.Faces[index - 1].Surface).__name__ if index <= len(shape.Faces) else "?",
        shape.Faces[index - 1].Area if index <= len(shape.Faces) else 0.0), flush=True)
    if index > len(shape.Faces) or (area is not None and abs(shape.Faces[index - 1].Area - area) > 0.01 * area):
        skip(name, "Face%d is not the registered face (area %s mm2 expected)" % (index, area))
        FoamApp.closeDocument(doc.Name)
        continue
    for distance in distances:
        for route in routes:
            run(name, doc, body, index, distance, route, commit_expected)
    ran.append(name)
    FoamApp.closeDocument(doc.Name)

check("at least one fixture ran", bool(ran), "(%d: %s)" % (len(ran), ", ".join(ran) or "none"))

shutil.rmtree(TMP, ignore_errors=True)
print("RESULT: %s (%d failure(s))" % ("OK" if not failures else "FAILED", len(failures)), flush=True)
raise SystemExit(1 if failures else 0)
