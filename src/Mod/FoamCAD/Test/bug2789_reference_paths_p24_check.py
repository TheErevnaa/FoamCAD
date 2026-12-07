# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-F, BUG-2789: reference_resolve addresses assembly member paths, drawing view edges and vertices.

PLAN-023 L5-001: {"body": "Asm.LA"} was "Object 'Asm.LA' does not exist", {"body": "View", "type": "edge"} was
"Object 'View' contains no valid geometry", and type "vertex" was refused by the tool schema.
Pass: a face of a part inside a sub-assembly resolves by its member path, in the assembly's frame (the +x face of LB,
placed at x=40, has its centroid at x=50); a drawing view's edge resolves in the sheet's numbering and a mate built
from the member answer commits; a vertex resolves near a point, on a body, a member path and a view.
Run: python Distribution/run_checks.py --filter bug2789_reference_paths_p24_check --no-units --no-native
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug2789_reference_paths_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-2789-")) / "bug2789"
mm, S = J.mm, J.step

FIXTURE = [
    S("CAD.PRIMITIVE.CREATE", "A", kind="box", name="PartA", length=mm(10), width=mm(10), height=mm(10)),
    S("CAD.PRIMITIVE.CREATE", "B", kind="box", name="PartB", length=mm(10), width=mm(10), height=mm(20)),
    S("CAD.ASSEMBLY.CREATE", "Asm", name="Asm"),
    S("CAD.ASSEMBLY.CREATE", "Sub2", name="Sub2", parent="Asm"),
    S("CAD.ASSEMBLY.INSERT", "LA", assembly="Asm", source="PartA", name="LA"),
    S("CAD.ASSEMBLY.INSERT", "LB", assembly="Sub2", source="PartB", name="LB"),
    S("CAD.ASSEMBLY.PLACE", "P", target="LB", position=[mm(40), mm(0), mm(0)]),
    S("DRAWING.NEW_SHEET", "Sheet", name="Sheet"),
    S("DRAWING.VIEW.BASE", "V", sheet="Sheet", source=["PartA"], direction="front", name="View", scale=1.0),
]

results = {}


def resolve(label, **query):
    value, error = c.tool("reference_resolve", **query)
    results[label] = {"query": query, "error": bool(error), "value": value}
    return (None if error else value), value


c = J.Client(OUT / "session", checkpoints=False, reply_timeout=180)
try:
    result, error = J.run_recipe(c, "fixture", FIXTURE)
    lane.check(isinstance(result, dict) and result.get("ok") and not error, "fixture commits",
               json.dumps((result or {}).get("error"))[:300])

    ok, raw = resolve("member", body="Asm.Sub2.LB", type="face", normal="+x")
    lane.check(ok is not None and ok.get("reference", "").startswith("Face"),
               "a face of a member inside a sub-assembly resolves by its path", json.dumps(raw)[:300])
    centroid = ((ok or {}).get("descriptor") or {}).get("centroid_mm") or [None]
    lane.check(centroid[0] is not None and abs(centroid[0] - 50.0) < 1e-6,
               "the member face is in the assembly's frame (x=50 after the placement)", centroid)
    member_face = ok  # the mate below moves LB, so the frame checks come first
    vertex, raw = resolve("member_vertex", body="Asm.Sub2.LB", type="vertex", near=[50, 10, 20])
    lane.check(vertex is not None and vertex.get("reference", "").startswith("Vertex"),
               "a member vertex resolves near a point in the assembly frame", json.dumps(raw)[:300])

    ok = member_face
    if ok is not None:
        mate, error = J.run_recipe(c, "mate", [S("CAD.ASSEMBLY.MATE.CREATE", "M", assembly="Asm", mate_type="Auto",
                                                 reference1="Asm.LA.Face1",
                                                 reference2="Asm.Sub2.LB." + ok["reference"])])
        results["mate"] = mate
        lane.check(isinstance(mate, dict) and mate.get("ok") and not error,
                   "a mate on the resolved member face commits", json.dumps((mate or {}).get("error"))[:300])

    ok, raw = resolve("view_edges", body="View", type="edge")
    candidates = (raw.get("details") or {}).get("candidates") if isinstance(raw, dict) else None
    refs = [cand.get("reference") for cand in candidates or []]
    lane.check(ok is None and "Edge0" in refs, "an unfiltered view edge is ambiguous and lists Edge0..", refs[:6])
    length = next((cand["length_mm"] for cand in candidates or [] if cand.get("reference") == "Edge0"), None)
    ok, raw = resolve("view_edge0", body="View", type="edge", min_length=length - 1e-3 if length else 0,
                      max_length=length + 1e-3 if length else 0)
    lane.check(ok is not None or "AMBIGUOUS" in json.dumps(raw),
               "a view edge resolves by its sheet length (or is named ambiguous with its twins)", json.dumps(raw)[:300])

    ok, raw = resolve("body_vertex", body="PartA", type="vertex", near=[10, 10, 10])
    lane.check(ok is not None and ok.get("reference", "").startswith("Vertex"), "a body vertex resolves near a point",
               json.dumps(raw)[:300])
    ok, raw = resolve("view_vertices", body="View", type="vertex")
    blob = json.dumps(raw)
    lane.check("Vertex0" in blob, "a drawing view's vertices are addressable (Vertex0..)", blob[:300])
    ok, raw = resolve("view_face", body="View", type="face")
    lane.check(ok is None and "not faces" in json.dumps(raw), "a view face is refused with the reason",
               json.dumps(raw)[:300])
    ok, raw = resolve("bad_path", body="Asm.Nope.LB", type="face")
    lane.check(ok is None and "Nope.LB" in json.dumps(raw), "a path the assembly does not hold is named missing",
               json.dumps(raw)[:300])
finally:
    c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
