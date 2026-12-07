# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q18 qualification (declared subset): dirty facet assembly and thin-channel shrinkwrap.

Plan III.7, Q18: "Dirty facet assembly and thin-channel shrinkwrap -> watertight oriented expected
envelope within deviation/resolution; protected passages preserved or explicit failure". CR-13:
distinguish a faceted watertight envelope from an analytic B-Rep; state resolution, deviation,
retained passages, normal orientation, manifoldness, components and the memory budget.

Declared subset (headless, PREP.WRAP.ENVELOPE through the facade):
  * a dirty facet assembly (three Mesh objects: a cube with flipped facets, a cube beside it across a
    0.3 mm gap with every facet duplicated, a post overlapping the first with a 0.5 mm crack in its top);
  * the same assembly with a 3 mm gap (wider than the gap close: two components, not one);
  * a Part solid with a through-channel wider than the resolution, the protected passage preserved;
  * the same part with a 0.8 mm channel at a 1 mm resolution: explicit failure naming the passage;
  * the 0.8 mm channel at a 0.2 mm resolution: preserved;
  * budget refusal, no-op on failure, undo, preview, STL hand-off to PREP.MESH_TO_SOLID.

Judged by [PASS]/[FAIL] lines; numbers go to q18_numbers.json (env FOAMCAD_Q18_OUT overrides the path).
"""

from __future__ import annotations

import json
import os
import tempfile
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

import FoamApp  # noqa: E402
import Mesh  # noqa: E402
import Part  # noqa: E402

import _wrap_fixtures as fx  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.facade.preview import geometry_preview  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
_failures: list = []
_n = [0]
NUMBERS: dict = {}
OUT = Path(os.environ.get("FOAMCAD_Q18_OUT") or
           os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-q18_wrap_check-q18_numbers.json"))
if OUT.is_dir():  # run_checks passes its output folder
    OUT = OUT / "q18_numbers.json"


def mm(x):
    return Quantity(float(x), "mm")


def pt(p):
    return [mm(c) for c in p]


def check(ok, description, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", description, (" -- %s" % detail) if detail else ""))
    if not ok:
        _failures.append(description)
    return ok


def session(tag):
    doc = FoamApp.newDocument("q18_%s" % tag)
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_prep(facade)

    def run(cid, **params):
        _n[0] += 1
        mode = params.pop("_mode", ExecutionMode.EXECUTE)
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, mode=mode,
                                      idempotency_key="q18-%d" % _n[0], params=params))
    run.facade = facade
    return doc, run, graph


def report_of(result):
    return next((a.payload for a in result.artifacts if a.kind == "wrap_report"), None)


def add_mesh(doc, tris, name):
    obj = doc.addObject("Mesh::Feature", name)
    obj.Mesh = Mesh.Mesh([[tuple(map(float, v)) for v in t] for t in tris])
    doc.recompute()
    return obj


def tunnel_part(doc, width, name="Part", size=(30, 20, 20)):
    lx, ly, lz = size
    block = Part.makeBox(lx, ly, lz)
    tunnel = Part.makeBox(lx + 2, width, width, V(-1, ly / 2 - width / 2, lz / 2 - width / 2))
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = block.cut(tunnel)
    doc.recompute()
    return obj


def ray_crossings(tris, origin, direction):
    """Moeller-Trumbore crossings of a ray with the triangles (parity => inside/outside)."""
    o, d = np.asarray(origin, float), np.asarray(direction, float)
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    e1, e2 = b - a, c - a
    p = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > 1e-12
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    t_vec = o - a
    u = np.einsum("ij,ij->i", t_vec, p) * inv
    q = np.cross(t_vec, e1)
    v = (q @ d) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    return int((ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9)).sum())


def envelope_triangles(obj):
    if obj.isDerivedFrom("Mesh::Feature"):
        points, facets = obj.Mesh.Topology
    else:
        points, facets = obj.Shape.tessellate(0.01)
    pts = np.array([[p.x, p.y, p.z] for p in points])
    return pts[np.array(facets)]


def scenario_dirty():
    print("[q18] A. dirty facet assembly (gap 0.3 mm, flipped, duplicated, overlapping, cracked)")
    doc, run, graph = session("dirty")
    tris, union, plug = fx.dirty_assembly(gap=0.3)
    # three objects: split the soup by construction order (A 48 flipped, B 96 duplicated, C rest)
    n_a = len(fx.box((0, 0, 0), (10, 10, 10), div=2))
    n_b = 2 * len(fx.box((10.3, 0, 0), (20.3, 10, 10), div=2))
    objs = [add_mesh(doc, tris[:n_a], "CubeA"), add_mesh(doc, tris[n_a:n_a + n_b], "CubeB"),
            add_mesh(doc, tris[n_a + n_b:], "PostC")]
    counts0 = [o.Mesh.CountFacets for o in objs]
    check(sum(counts0) == len(tris), "fixture: %d facets in 3 mesh objects" % sum(counts0), str(counts0))
    n_obj, head, undo0 = len(doc.Objects), graph.head, doc.UndoCount

    r = run("PREP.WRAP.ENVELOPE", targets=[o.Name for o in objs], resolution=mm(0.5), gap_close=mm(1.0),
            name="Envelope", representation="shell")
    rep = report_of(r)
    check(r.succeeded and rep is not None, "wrap succeeds", str(r.message)[:140])
    if not (r.succeeded and rep):
        FoamApp.closeDocument(doc.Name)
        return
    NUMBERS["dirty_gap_0.3"] = {k: v for k, v in rep.items() if k not in ("mesh", "passages")}
    NUMBERS["dirty_gap_0.3"]["mesh"] = {k: v for k, v in rep["mesh"].items() if k != "component_list"}
    env = doc.getObject(rep["object"])
    check(rep["watertight"], "watertight (0 boundary edges)", "boundary=%d" % rep["mesh"]["boundary_edges"])
    check(rep["manifold"], "manifold (no edge >2 faces, every vertex one fan)",
          "nonmanifold edges=%d bad fans=%d" % (rep["mesh"]["nonmanifold_edges"], rep["mesh"]["bad_vertex_fans"]))
    check(rep["oriented"], "consistently oriented, outward (signed volume > 0 per component)",
          "volume=%.3f" % rep["volume_mm3"])
    check(rep["components"] == 1, "one component: the 0.3 mm gap is bridged", str(rep["components"]))
    expected = union + plug
    err = abs(rep["volume_mm3"] - expected) / expected
    check(err < 0.06, "envelope volume %.1f within 6%% of expected union + bridged plug %.1f"
          % (rep["volume_mm3"], expected), "err=%.3f" % err)
    dev = rep["deviation"]
    check(dev["hausdorff_mm"] <= rep["max_deviation_ceiling_mm"],
          "sampled Hausdorff %.3f mm within the declared ceiling %.3f mm"
          % (dev["hausdorff_mm"], rep["max_deviation_ceiling_mm"]))
    check(dev["input_to_envelope_max_mm"] <= 0.5, "every input point within one resolution of the envelope",
          "%.3f" % dev["input_to_envelope_max_mm"])
    check(rep["analytic_brep"] is False and rep["result_kind"] == "tessellated_envelope" and
          getattr(env, "FoamCADTessellated", False) is True,
          "flagged tessellated, not an analytic B-Rep (object property and report)")
    check(rep["representation"] == "shell" and env.Shape.ShapeType == "Shell" and len(env.Shape.Faces) == rep["triangles"],
          "result is a shell of %d triangular faces" % rep["triangles"], env.Shape.ShapeType)
    check(rep["resolution_mm"] == 0.5 and rep["memory_budget_mb"] > 0 and rep["memory_peak_mb"] > 0
          and rep["memory_peak_mb"] <= rep["memory_budget_mb"],
          "report states resolution, memory used (%.1f MB) within the budget (%.0f MB)"
          % (rep["memory_peak_mb"], rep["memory_budget_mb"]))
    check([o.Mesh.CountFacets for o in objs] == counts0, "originals retained unchanged")
    check(doc.UndoCount == undo0 + 1, "Apply is exactly one undo step", "%d -> %d" % (undo0, doc.UndoCount))
    check(any("tessellated" in w and "B-Rep" in w for w in r.warnings), "result carries the CR-13 disclosure")
    json.loads(env.FoamCADWrapReport)
    check(True, "the report travels on the object (FoamCADWrapReport parses)")
    u = run("DOC.HISTORY.UNDO")
    check(u.succeeded and doc.getObject(rep["object"]) is None and len(doc.Objects) == n_obj,
          "Undo removes the envelope", u.message[:100])
    FoamApp.closeDocument(doc.Name)

    # DRY_RUN commits nothing
    doc, run, graph = session("dry")
    objs = [add_mesh(doc, tris, "Soup")]
    n_obj, head = len(doc.Objects), graph.head
    r = run("PREP.WRAP.ENVELOPE", targets=["Soup"], resolution=mm(1.0), gap_close=mm(1.0), _mode=ExecutionMode.DRY_RUN)
    check(len(doc.Objects) == n_obj and graph.head == head, "DRY_RUN commits nothing")
    FoamApp.closeDocument(doc.Name)


def scenario_wide_gap():
    print("[q18] B. gap wider than the gap close")
    doc, run, graph = session("wide")
    tris, _u, _p = fx.dirty_assembly(gap=3.0)
    add_mesh(doc, tris, "Soup")
    r = run("PREP.WRAP.ENVELOPE", targets=["Soup"], resolution=mm(0.5), gap_close=mm(1.0))
    rep = report_of(r)
    check(r.succeeded and rep["components"] == 2, "3 mm gap vs 1 mm gap close: two components, not one",
          str(rep and rep["components"]))
    check(rep["watertight"] and rep["manifold"] and rep["oriented"],
          "each component watertight, manifold and outward")
    NUMBERS["dirty_gap_3.0"] = {"components": rep["components"], "volume_mm3": rep["volume_mm3"],
                                "hausdorff_mm": rep["deviation"]["hausdorff_mm"]}
    FoamApp.closeDocument(doc.Name)

    # flipped facets alone change nothing
    doc, run, graph = session("flip")
    cube = fx.box((0, 0, 0), (10, 10, 10), div=2)
    add_mesh(doc, cube, "Good")
    add_mesh(doc, fx.flip(cube, every=2), "Flipped")
    ra = report_of(run("PREP.WRAP.ENVELOPE", targets=["Good"], resolution=mm(0.5)))
    rb = report_of(run("PREP.WRAP.ENVELOPE", targets=["Flipped"], resolution=mm(0.5)))
    check(abs(ra["volume_mm3"] - rb["volume_mm3"]) < 1e-9 and rb["oriented"],
          "half the facets flipped: identical envelope (%.3f vs %.3f), outward" % (ra["volume_mm3"], rb["volume_mm3"]))
    FoamApp.closeDocument(doc.Name)


def scenario_channels():
    print("[q18] C. thin channel: passage preserved, or explicit failure")
    # wide: 6 mm channel at 1 mm resolution
    doc, run, graph = session("wide_channel")
    part = tunnel_part(doc, 6.0)
    passages = [{"name": "bleed-1", "point": pt((15, 10, 10))},
                {"name": "run", "min": pt((1, 9, 9)), "max": pt((29, 11, 11))}]
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(1.0), passages=passages)
    rep = report_of(r)
    check(r.succeeded and rep["passages_all_open"], "6 mm channel at 1 mm: both passages preserved",
          str(r.message)[:120])
    if r.succeeded:
        check(all(p["open"] for p in rep["passages"]) and [p["name"] for p in rep["passages"]] == ["bleed-1", "run"],
              "report lists each passage by name as open",
              str([(p["name"], p["open"], round(p["clearance_mm"], 2)) for p in rep["passages"]]))
        check(rep["mesh"]["component_list"][0]["genus"] == 1, "the channel is a handle (genus 1)")
        env = doc.getObject(rep["object"])
        tris = envelope_triangles(env)
        cross = ray_crossings(tris, (15.137, 10.071, 10.029), (0, 1, 0))
        solid_cross = ray_crossings(tris, (15.137, 2.071, 10.029), (0, 1, 0))
        check(cross % 2 == 0 and solid_cross % 2 == 1,
              "independent ray test: channel centre outside the envelope, wall material inside",
              "crossings channel=%d wall=%d" % (cross, solid_cross))
        check(rep["watertight"] and rep["manifold"] and rep["oriented"], "channel part envelope watertight/manifold/oriented")
        exact = part.Shape.Volume
        check(abs(rep["volume_mm3"] - exact) / exact < 0.15,
              "volume %.1f vs exact %.1f within 15%%" % (rep["volume_mm3"], exact))
        NUMBERS["channel_6mm_h1"] = {"volume_mm3": rep["volume_mm3"], "exact_volume_mm3": exact,
                                     "hausdorff_mm": rep["deviation"]["hausdorff_mm"], "triangles": rep["triangles"],
                                     "memory_peak_mb": rep["memory_peak_mb"], "passages": rep["passages"]}
    FoamApp.closeDocument(doc.Name)

    # narrow: 0.8 mm channel at 1 mm resolution fails explicitly
    doc, run, graph = session("narrow_channel")
    part = tunnel_part(doc, 0.8)
    n_obj, head, undo0 = len(doc.Objects), graph.head, doc.UndoCount
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(1.0),
            passages=[{"name": "cooling-1", "point": pt((15, 10, 10))}])
    msg = str(r.message)
    check(not r.succeeded, "0.8 mm channel at 1 mm resolution: the wrap fails", msg[:140])
    check("cooling-1" in msg and "close" in msg, "the failure names the passage and says it would close", msg[:200])
    check(len(doc.Objects) == n_obj and graph.head == head and doc.UndoCount == undo0,
          "nothing was created, no revision, no undo step")
    rep = report_of(r)
    check(rep is not None and rep["passages"][0]["open"] is False and rep["passages"][0]["clearance_mm"] < 1.0,
          "the failure report carries the measured clearance",
          str(rep and round(rep["passages"][0]["clearance_mm"], 3)))
    NUMBERS["channel_0.8mm_h1_failure"] = {"message": msg[:300], "passage": rep and rep["passages"][0]}

    # the same channel, unprotected: closes, and the report states the limit (not silent: min_open_channel)
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(1.0), name="Unprotected")
    rep = report_of(r)
    check(r.succeeded and rep["mesh"]["component_list"][0]["genus"] == 0 and rep["min_open_channel_mm"] > 0.8,
          "unprotected: the channel closes, and the report states the narrowest channel kept (%.1f mm)"
          % rep["min_open_channel_mm"])
    run("DOC.HISTORY.UNDO")

    # finer resolution preserves it (a 10 x 6 x 6 part keeps the triangle count moderate)
    small = tunnel_part(doc, 0.8, name="Small", size=(10, 6, 6))
    r = run("PREP.WRAP.ENVELOPE", targets=[small.Name], resolution=mm(0.2),
            passages=[{"name": "cooling-1", "point": pt((5, 3, 3))}], name="Fine")
    rep = report_of(r)
    check(r.succeeded and rep["passages_all_open"], "0.8 mm channel at 0.2 mm resolution: preserved", str(r.message)[:120])
    if r.succeeded:
        check(rep["mesh"]["component_list"][0]["genus"] == 1 and rep["oriented"] and rep["manifold"],
              "fine wrap keeps the handle, manifold and outward", "triangles=%d" % rep["triangles"])
        check(rep["representation"] == "mesh" and doc.getObject(rep["object"]).isDerivedFrom("Mesh::Feature")
              and doc.getObject(rep["object"]).Mesh.CountFacets == rep["triangles"],
              "above 6000 triangles the result is a Mesh object (a shell would take minutes to sew)",
              "%s, %d triangles" % (rep["representation"], rep["triangles"]))
        NUMBERS["channel_0.8mm_h0.2"] = {"triangles": rep["triangles"], "memory_peak_mb": rep["memory_peak_mb"],
                                         "hausdorff_mm": rep["deviation"]["hausdorff_mm"], "seconds": rep["seconds"]}
    FoamApp.closeDocument(doc.Name)


def scenario_budget_and_handoff():
    print("[q18] D. memory budget, preview, STL hand-off")
    doc, run, graph = session("budget")
    part = tunnel_part(doc, 6.0)
    n_obj, head = len(doc.Objects), graph.head
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(0.05), memory_budget_mb=64)
    rep = report_of(r)
    check(not r.succeeded and "budget" in str(r.message), "0.05 mm grid over a 64 MB budget is refused", str(r.message)[:160])
    check(rep is not None and rep.get("suggested_resolution_mm", 0) > 0.05,
          "the refusal suggests a workable resolution (%s mm)" % (rep and rep.get("suggested_resolution_mm")))
    check(len(doc.Objects) == n_obj and graph.head == head, "refusal changes nothing")
    r = run("PREP.WRAP.ENVELOPE", targets=["NoSuchBody"], resolution=mm(1.0))
    check(not r.succeeded and "NoSuchBody" in str(r.message), "unknown target refused, named", str(r.message)[:100])
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(1.0), passages=[{"name": "bad"}])
    check(not r.succeeded and "bad" in str(r.message), "a passage with neither point nor box is refused, named",
          str(r.message)[:120])

    # preview
    cmd = Command(command_id="PREP.WRAP.ENVELOPE", actor=Actor.USER, source=Source.GUI,
                  expected_revision=graph.head, mode=ExecutionMode.EXECUTE, idempotency_key="q18-prev",
                  params={"targets": [part.Name], "resolution": mm(1.5)})
    n_obj = len(doc.Objects)
    pv = geometry_preview(run.facade, cmd)
    kinds = [a.kind for a in pv.artifacts]
    check("geometry-preview" in kinds and len(doc.Objects) == n_obj and doc.UndoCount == 0,
          "preview returns geometry and leaves the document and undo stack alone", str(kinds)[:100])

    # hand-off: export the STL, convert to a solid as a separate step
    import tempfile
    stl = Path(tempfile.mkdtemp(prefix="q18_")) / "env.stl"
    r = run("PREP.WRAP.ENVELOPE", targets=[part.Name], resolution=mm(2.0), export_path=str(stl), name="ForSolid")
    rep = report_of(r)
    check(r.succeeded and stl.exists() and stl.stat().st_size == 84 + 50 * rep["triangles"],
          "export_path writes a binary STL of %d triangles" % (rep and rep["triangles"]))
    r2 = run("PREP.MESH_TO_SOLID", path=str(stl), name="EnvelopeSolid")
    solid = doc.getObject("EnvelopeSolid")
    check(r2.succeeded and solid is not None and solid.Shape.isValid() and solid.Shape.Solids,
          "separate step: PREP.MESH_TO_SOLID turns the envelope into a valid Part solid", str(r2.message)[:140])
    if solid is not None and rep:
        check(abs(solid.Shape.Volume - rep["volume_mm3"]) / rep["volume_mm3"] < 1e-3,
              "the solid's volume matches the envelope's (%.2f vs %.2f)" % (solid.Shape.Volume, rep["volume_mm3"]))
    FoamApp.closeDocument(doc.Name)


def main():
    print("[q18] Q18 dirty facet assembly and thin-channel shrinkwrap (declared subset)")
    scenario_dirty()
    scenario_wide_gap()
    scenario_channels()
    scenario_budget_and_handoff()
    try:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(NUMBERS, indent=1, default=str), encoding="utf-8")
        print("  numbers: %s" % OUT)
    except OSError as exc:
        print("  (numbers not written: %s)" % exc)
    print("\n" + "=" * 72)
    if _failures:
        print("Q18 CHECK: FAILED (%d)" % len(_failures))
        for f in _failures:
            print("  - " + f)
        return 1
    print("Q18 CHECK: ALL CHECKS PASSED")
    return 0


def _run():
    try:
        return main()
    except Exception:
        import traceback
        traceback.print_exc()
        print("  [FAIL] check raised")
        return 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(_run())
