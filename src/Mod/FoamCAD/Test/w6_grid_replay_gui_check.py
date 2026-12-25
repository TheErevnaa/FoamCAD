# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6.2: grid replay, the wave 2 cell script as a standing live check (one session per tool).

On a copy of the wave 2 fixture (``bodies.foamcad``, 16 body kinds, fixtures/BODIES.md) each value tool of the
ribbon spec (``w6_rules.value_tools``) runs once per aligned body kind, as the wave 2 cell script did it through
the MCP bridge: pick (a real click on the picked face where the view shows it, else the selection is set), open
the tool from the ribbon, type a value into its value field, Done, read the inventory, undo once. Each cell is
graded by ``w6_rules.grade_cell``: PASS and REFUSED-plain pass, N/A (the kind has no such pick) is an [INFO]
line, and a FAIL names the GRID.md rows of the cell (``w6_rules.GRID_ROWS``) when it has any.

The 28 tools take about an hour, more than one session may last, so seven checks share them: this one has the first
part, w6_grid_replay_2_gui_check.py to w6_grid_replay_7_gui_check.py have the others (SHARD).
Tools: FOAMCAD_W6_TOOLS (see w6_live) chooses other ones, e.g. FOAMCAD_W6_TOOLS=FoamCAD_Pull.
Fixture: FOAMCAD_W6_FIXTURE, else Plan/artifacts/plan-026-20261123/fixtures/bodies.foamcad above the source tree.
Run: python Distribution/gui_evidence.py --timeout 900 --script Test/w6_grid_replay_gui_check.py
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w6_live as W  # noqa: E402
import w6_rules as R  # noqa: E402

SHARDS = 7
FIXTURE_REL = Path("Plan") / "artifacts" / "plan-026-20261123" / "fixtures" / "bodies.foamcad"


def fixture_path():
    wanted = os.environ.get("FOAMCAD_W6_FIXTURE")
    if wanted:
        return Path(wanted)
    here = Path(__file__).resolve()
    for parent in list(here.parents) + [Path("N:/FoamCAD"), Path("C:/N/FoamCAD")]:
        if (parent / FIXTURE_REL).is_file():
            return parent / FIXTURE_REL
    return None


def inventory(live):
    """{name: (volume, faces, (area, centre x, y, z), valid)} of every shape; not the BoundBox, which OCC keeps
    loose on curved faces and which changes when a shape is rebuilt (K05 loft y max 25.493 / 24.998 on the same
    geometry)."""
    def read():
        doc = W.session_document(live)
        out = {}
        for o in doc.Objects:
            shape = getattr(o, "Shape", None)
            if shape is None or shape.isNull():
                continue
            try:
                volume = round(shape.Volume, 4)
            except Exception:  # noqa: BLE001
                volume = 0.0
            try:
                centre = shape.CenterOfGravity if shape.ShapeType == "Compound" else shape.CenterOfMass
            except Exception:  # noqa: BLE001 - a wire or an empty compound
                centre = shape.BoundBox.Center
            out[o.Name] = (volume, len(shape.Faces), (round(shape.Area, 4),) + tuple(round(v, 4) for v in centre),
                           bool(shape.isValid()))
        return out
    return W.on_gui(read)


def picks_for(live, label, pick):
    """The selection entries for *pick* on the body labelled *label*, or None when the kind has no such pick."""
    def read():
        doc = W.session_document(live)
        objs = [o for o in doc.getObjectsByLabel(label)]
        if not objs:
            return None
        o = objs[0]
        shape = o.Shape
        if pick == "body":
            return [o.Name]
        if pick == "two_bodies":
            other = doc.getObjectsByLabel("K02_cyl" if label == "K01_box" else "K01_box")[0]
            return [o.Name, other.Name]
        if pick == "sketch":
            return [o.Name] if o.TypeId.startswith("Sketcher::") else None
        if pick in ("face", "cyl_face"):
            want = "Plane" if pick == "face" else "Cylinder"
            faces = [(f.Area, i) for i, f in enumerate(shape.Faces) if f.Surface.__class__.__name__ == want]
            return ["%s.Face%d" % (o.Name, max(faces)[1] + 1)] if faces else None
        if pick == "edge":
            if not shape.Solids:
                return None
            import Part

            def between_two_faces(e):  # not the seam of a closed face: wave 2 picked a real edge
                return len({f.hashCode() for f in shape.ancestorsOfType(e, Part.Face)}) >= 2
            edges = [(e.Length, i) for i, e in enumerate(shape.Edges)
                     if e.Curve.__class__.__name__ == "Line" and between_two_faces(e)]
            return ["%s.Edge%d" % (o.Name, max(edges)[1] + 1)] if edges else None
        return None
    return W.on_gui(read)


def click_pick(live, sub):
    """Click the face *sub* where the view shows it; True when the click selected it."""
    if "." not in sub or ".Face" not in sub:
        return False
    _pts, centre = W.element_points(live, sub)
    out, err = live.c.tool("input_probe", point=list(centre))
    view = (out or {}).get("view") or {}
    hit = view.get("hit") or {}
    name, face = sub.split(".")
    if err or not view.get("pixel") or hit.get("object") != name or hit.get("sub_element") != face:
        return False
    live.ptr(action="click", point=view["pixel"], wait_ms=600)
    sel = (live.c.tool("input_probe")[0] or {}).get("selection") or []
    return any(face in str(s) for s in sel)


def cell(live, lane, action, label, pick, kind, base_undo, base_inv):
    tool = "%s (%s)" % (label, action)
    live.esc_to_idle()
    W.undo_to(live, base_undo)
    subs = picks_for(live, kind, pick)
    if subs is None:
        lane.note("[G] %s %s: N/A (no %s on this kind)" % (tool, kind, pick))
        return "N/A"
    obj = subs[0].split(".")[0]
    W.fit(live, obj)
    clicked = len(subs) == 1 and click_pick(live, subs[0])
    if not clicked:
        W.select(live, *subs)
    live.open_tool(action)
    time.sleep(0.5)
    st = live.ui()
    texts = R.status_texts(st)
    dialogs = st.get("dialogs") or []
    refusal = " | ".join(str(d.get("text") or d.get("title") or "") for d in dialogs)
    internal = R.internal_text(refusal) or next((R.internal_text(t) for t in texts if R.internal_text(t)), None)
    opened = bool((st.get("active_tool") or {}).get("options_tool")) and bool((st.get("panel") or {}).get("fields"))
    committed = changed = undo_exact = False
    if dialogs:
        live.keys("Escape", wait_ms=500)
    elif opened:
        keys = list(R.handle_options(st.get("handles")))
        if not keys:
            keys = [f["field"] for f in (st.get("panel") or {}).get("fields") or []
                    if f.get("field") and f.get("kind") == "spin" and R.number(f.get("value")) is not None][:1]
        if keys:
            h = R.handle_options(st.get("handles")).get(keys[0]) or {}
            field = R.field_by_key(st["panel"]["fields"], keys[0]) or {}
            live.set_field(keys[0], "%g" % R.test_value(field.get("value"),
                                                         "angle" if h.get("role") == "angle" else "length"))
        undo0 = live.undo() or 0
        st2, texts2 = W.commit(live, undo0)
        dialogs2 = st2.get("dialogs") or []
        internal = internal or R.internal_text(" | ".join(str(d.get("text")) for d in dialogs2)) or next(
            (R.internal_text(t) for t in texts2 if R.internal_text(t)), None)
        if dialogs2:
            refusal = " | ".join(str(d.get("text") or d.get("title") or "") for d in dialogs2)
            live.keys("Escape", wait_ms=500)
        committed = (live.undo() or 0) == undo0 + 1
        live.esc_to_idle()
        after = inventory(live)
        changed = bool(R.inventory_diff(base_inv, after, tol=1e-5))
        if not committed and not refusal:
            new = [t for t in texts2 if t and t not in texts and not t.startswith("Working in the background")]
            refusal = next((t for t in new if "not applied" in t.lower()), next(iter(new), ""))
        if committed:
            W.undo_to(live, undo0)
            left = R.inventory_diff(base_inv, inventory(live), tol=1e-5)
            undo_exact = not left
            if left:
                lane.note("[G] %s %s: after one undo: %s" % (tool, kind, sorted(left.items())[:3]))
    else:
        refusal = refusal or next(iter(texts), "")
    grade = R.grade_cell(opened=opened, refusal=refusal, committed=committed, changed=changed,
                         undo_exact=undo_exact, internal=internal or "")
    detail = "%s%s%s" % ("clicked" if clicked else "selected", "; said %r" % refusal[:160] if refusal else "",
                         "" if grade != "PASS" else "")
    if grade.startswith("FAIL"):
        lane.check(False, R.fail_label("G", "%s %s" % (tool, kind), "%s (%s)" % (grade, detail),
                                       R.grid_rows(action, kind)))
    else:
        lane.check(True, "[G] %s %s: %s (%s)" % (tool, kind, grade, detail))
    if refusal:  # standing text rules on every refusal the grid meets
        kernel = R.kernel_text(refusal)
        lane.check(not kernel, R.fail_label("G", "%s %s" % (tool, kind), "kernel text %r in the refusal %r" % (
            kernel, refusal[:160]) if kernel else "refusal has no kernel text", ("BUG-4543",) if kernel else ()))
        wording = R.intersect_wording_problem(action, refusal)
        if action == "FoamCAD_DirectCombineIntersect":
            lane.check(not wording, R.fail_label("G", "%s %s" % (tool, kind), wording or
                                                 "Intersect refusal in Subtract's words", ("BUG-4544",) if wording
                                                 else ()))
    live.esc_to_idle()
    return grade


def scenario(live, lane):
    tools, _uncovered = W.tools_wanted("%d/%d" % (globals().get("SHARD", 1), SHARDS))
    tools = [t for t in tools if t[3] != "none"]
    lane.note("tools (%d): %s; kinds: %s" % (len(tools), [t[0] for t in tools], list(R.KINDS)))
    W.on_gui(lambda: W.session_document(live).recompute())  # a saved fixture opens with touched objects
    base_undo = live.undo() or 0
    base_inv = inventory(live)
    lane.check(len(base_inv) >= 16, "fixture loaded (%d shapes)" % len(base_inv))
    for action, label, _facade, pick in tools:
        grades = {}
        for kind in R.KINDS:
            try:
                grades[kind] = cell(live, lane, action, label, pick, kind, base_undo, base_inv)
            except Exception as exc:  # noqa: BLE001 - one cell's harness error does not end the row
                lane.check(False, "HARNESS [G] %s %s: %s: %s" % (action, kind, type(exc).__name__, str(exc)[:300]))
                try:
                    live.esc_to_idle()
                except Exception:  # noqa: BLE001
                    pass
        lane.note("row %s: %s" % (action, grades))


if __name__ in ("__main__", "w6_grid_replay_gui_check"):
    path = fixture_path()
    if path is None or not path.is_file():
        print("[FAIL] grid fixture bodies.foamcad not found (set FOAMCAD_W6_FIXTURE)", flush=True)
    else:
        W.run(scenario, "w6_grid_replay", timeout=850, open_path=str(path))
