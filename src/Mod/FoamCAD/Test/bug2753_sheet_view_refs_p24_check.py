# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2753 (High): drawing operations accept drawing-view edges and vertices (over MCP).

Baseline fault (PLAN-023 L5-018): sheet references to view edges/vertices are refused in GUI and MCP (DIMENSION,
CALLOUT, AUXILIARY, SERIES, ANNOTATE centre_line and gdt_frame): "VB.Edge0" is reported 80.2 mm away from
PartC.Edge9, "VB.Vertex0" 44.7 mm away; model-edge references are accepted.
Acceptance (PLAN-024 wave 2, lane 2-E): dimensions, callouts, auxiliary and series accept drawing-view edges and
vertices (frame and scale fixed). The GUI half (pick field, re-arm, dock close) is drawing_sheet_pick_gui_check.

Fixture as L5 mcp_l5c: PartC box 10x10x20, sheet "Sheet" (A3_Landscape_titleblock), base view VB of PartC, front.
Each operation runs in its own workflow on the same fixture through a private stdio MCP server.
Run: python Distribution/run_checks.py --filter bug2753_sheet_view_refs_p24_check
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug2753_sheet_view_refs_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-2753-")) / "bug2753"
mm = J.mm


def run(c, name, steps):
    rev = c.revision()
    put, err = c.tool("workflow_put", name=name, steps=steps, expected_revision=rev)
    if err:
        return False, put
    out, err = c.tool("workflow_run", name=name, expected_revision=rev)
    ok = bool(isinstance(out, dict) and out.get("ok") and not err)
    msg = "" if ok else ((out.get("error") or {}).get("message") if isinstance(out, dict) else str(out))
    return ok, msg


c = J.Client(OUT, checkpoints=False)
try:
    ok, msg = run(c, "fixture", [
        J.step("CAD.PRIMITIVE.CREATE", "C", kind="box", name="PartC", length=mm(10), width=mm(10), height=mm(20)),
        J.step("DRAWING.NEW_SHEET", "Sheet", name="Sheet", template="A3_Landscape_titleblock"),
        J.step("DRAWING.VIEW.BASE", "Base", sheet="Sheet", source=["PartC"], direction="front", name="VB"),
    ])
    lane.check(ok, "fixture: PartC, sheet and front base view VB commit", msg)
    cases = [
        ("Dimension", "DRAWING.DIMENSION", dict(view="VB", edge="VB.Edge0", name="D1")),
        # W2-E: a box edge is not slanted, so a chamfer callout needs its size (else the refusal is about the
        # geometry, after the view reference was resolved)
        ("Callout", "DRAWING.DIMENSION.CALLOUT", dict(view="VB", edge="VB.Edge0", kind="chamfer", size=mm(1),
                                                      x=mm(50), y=mm(50))),
        ("Auxiliary", "DRAWING.VIEW.AUXILIARY", dict(base="VB", edge="VB.Edge0")),
        ("Series", "DRAWING.DIMENSION.SERIES", dict(view="VB", points=["VB.Vertex0", "VB.Vertex1", "VB.Vertex2"])),
        ("CentreLine", "DRAWING.ANNOTATE", dict(kind="centre_line", view="VB", edge="VB.Edge0", edge2="VB.Edge2")),
        ("Gdt", "DRAWING.ANNOTATE", dict(kind="gdt_frame", view="VB", edge="VB.Edge0", characteristic="flatness",
                                         tolerance="0.1")),
    ]
    for label, op, params in cases:
        ok, msg = run(c, label, [J.step(op, label, **params)])
        if label == "CentreLine" and not ok and "not parallel" in str(msg):
            # W2-E: which drawn edge is parallel to VB.Edge0 depends on TechDraw's numbering; try the others
            for other in ("VB.Edge1", "VB.Edge3"):
                ok, msg = run(c, label + other[-1], [J.step(op, label + other[-1], **dict(params, edge2=other))])
                if ok:
                    break
        print(f"    {label}: {'committed' if ok else str(msg)[:260]}", flush=True)
        lane.check(ok, f"{op} accepts the drawing-view reference(s) {params.get('edge') or params.get('points')}",
                   msg)
    insp = c.tool("document_inspect")[0]
    d1 = next((o for o in insp.get("objects", []) if o.get("id") == "D1"), None)
    (OUT / "inspect.json").write_text(json.dumps(insp, indent=1, default=str)[:400000], encoding="utf-8")
    lane.check(d1 is not None, "dimension D1 exists after the run", "" if d1 else "no D1 in document_inspect")
finally:
    c.close()
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
