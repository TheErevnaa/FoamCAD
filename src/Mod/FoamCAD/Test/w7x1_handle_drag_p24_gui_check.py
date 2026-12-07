# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X1 (W7-E-008): an agent finds a tool's in-canvas handles over MCP and drags one with input_pointer.

    python Distribution/gui_evidence.py --script Test/w7x1_handle_drag_p24_gui_check.py --timeout 900

Wave 7 lanes E, F, J and D could not drive D9 sub-point 1 ("a drag fills the value box") on any row: ui_state and
input_probe gave no handle positions and a blind drag missed. For Pull, Fillet, Shell, Revolve and the assembly Move
card (Move Component on an inserted part), each opened from the ribbon with input_pointer, this checks:

- ui_state lists the live handles; the tool's handle names the option it drives, lies inside the view, does not
  point at the camera, and a pick test at its press point takes it (``grabbable``);
- input_probe at that pixel names the same handle;
- input_pointer drags along the row's ``drag_path`` and the panel's value box (and the handle's canvas label, where
  the tool has one) shows a larger value.

Fixture objects are made over MCP (session_execute) except the Revolve sketch, built on the GUI thread as the other
p24 checks build sketches; picks of a face or an edge are set as selection (fixture set-up, not the tool under test).
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import FoamApp as App  # noqa: E402

NAME = "w7x1_handle_drag_p24_gui_check"


def number(text):
    try:
        return float(str(text).strip().split()[0].replace(",", ""))
    except (IndexError, ValueError):
        return None


def field_value(panel, option):
    f = next((f for f in panel.get("fields") or [] if f.get("field") == option), None)
    return None if f is None else number(f.get("value"))


def revolve_sketch(doc):
    import Part
    sk = doc.addObject("Sketcher::SketchObject", "W7X1RevSk")
    sk.addGeometry(Part.Circle(App.Vector(0, 10, 0), App.Vector(0, 0, 1), 3))
    doc.recompute()
    return sk.Name


def top_face(doc, name):
    shape = doc.getObject(name).Shape
    return "Face%d" % next(i for i, f in enumerate(shape.Faces, 1) if f.normalAt(0, 0).z > .9)


def top_edge(doc, name):
    shape = doc.getObject(name).Shape
    zmax = shape.BoundBox.ZMax
    return "Edge%d" % next(i for i, e in enumerate(shape.Edges, 1)
                           if abs(e.BoundBox.ZMin - zmax) < 1e-6 and abs(e.BoundBox.ZMax - zmax) < 1e-6)


def scenario(live, lane):
    def box(name):
        ok, reply = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=live.mm(40), width=live.mm(20),
                            height=live.mm(10))
        lane.check(ok, "fixture %s is made over MCP" % name, "" if ok else str(reply)[:300])
        return name

    def created_id(reply):
        """The first object the reply's ``created`` lists (as the wave 7 lane F fixtures read it)."""
        found = []

        def walk(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    if k == "created" and isinstance(v, list):
                        found.extend(e.get("identifier") if isinstance(e, dict) else e for e in v)
                    else:
                        walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(reply)
        return found[0] if found else None

    def assembly():
        made_ids = {}
        for key, op, params in (
                ("A", "CAD.PRIMITIVE.CREATE", dict(kind="box", name="W7X1PartA", length=live.mm(10),
                                                    width=live.mm(10), height=live.mm(10))),
                ("B", "CAD.PRIMITIVE.CREATE", dict(kind="box", name="W7X1PartB", length=live.mm(10),
                                                    width=live.mm(10), height=live.mm(10))),
                ("asm", "CAD.ASSEMBLY.CREATE", dict(name="W7X1Asm"))):
            ok, reply = live.ex(op, **params)
            made_ids[key] = created_id(reply) if ok else None
            lane.check(ok and made_ids[key], "assembly fixture: %s %s" % (op, key), "" if ok else str(reply)[:300])
        for key, source in (("LA", "A"), ("LB", "B")):
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly=made_ids["asm"], source=made_ids[source],
                                name="W7X1" + key)
            made_ids[key] = created_id(reply) if ok else None
            lane.check(ok and made_ids[key], "assembly fixture: insert %s" % key, "" if ok else str(reply)[:300])
        ok, reply = live.ex("CAD.ASSEMBLY.PLACE", target=made_ids["LB"], position=[live.mm(37), live.mm(12),
                                                                                   live.mm(4)])
        lane.check(ok, "assembly fixture: place LB", "" if ok else str(reply)[:300])
        return made_ids["LB"]

    def clear_previous():
        def drop(doc):
            for obj in list(doc.Objects):
                try:
                    doc.removeObject(obj.Name)
                except Exception:  # noqa: BLE001 - already removed with its owner
                    pass
            doc.recompute()
        live.esc_to_idle()
        live.gui(drop)

    def fit():
        live.c.tool("view_set", camera="iso", fit="all")

    rows = (
        ("Pull", "FoamCAD_Pull", "distance",
         lambda: (box("W7X1Pull"), fit(), live.select("W7X1Pull." + live.gui(lambda d: top_face(d, "W7X1Pull"))))),
        ("Fillet", "FoamCAD_Fillet", "radius",
         lambda: (box("W7X1Fil"), fit(), live.select("W7X1Fil." + live.gui(lambda d: top_edge(d, "W7X1Fil"))))),
        ("Shell", "FoamCAD_Shell", "thickness",
         lambda: (box("W7X1Shell"), fit(), live.select("W7X1Shell." + live.gui(lambda d: top_face(d, "W7X1Shell"))))),
        ("Revolve", "FoamCAD_Revolve", "angle",
         lambda: (live.gui(revolve_sketch), fit(), live.select("W7X1RevSk"))),
        ("Assembly Move Component", "FoamCAD_DirectMoveComponent", "position_x",
         lambda: (lambda lb: (fit(), live.select(lb)))(assembly())),
    )
    for label, action, option, build in rows:
        try:
            clear_previous()
            build()
            out, err = live.open_tool(action, wait_ms=2500)
            time.sleep(1.0)
            state = live.ui()
            panel = state.get("panel") or {}
            tool = (state.get("active_tool") or {}).get("options_tool")
            if not lane.check(tool and panel.get("fields"), "%s: the ribbon opens the tool's panel" % label,
                              "tool=%s open=%s" % (tool, str(out)[:200])):
                continue
            handles = state.get("handles")
            live.shot("%s-open" % label.replace(" ", "_"))
            lane.note("%s handles: %s" % (label, json.dumps(handles)[:1500]))
            row = next((h for h in handles or [] if h.get("option") == option), None)
            if not lane.check(row is not None, "%s: ui_state lists a handle for '%s'" % (label, option),
                              "handles=%s" % json.dumps(handles)[:400]):
                live.esc_to_idle()
                continue
            lane.check(row.get("inside") and not row.get("edge_on") and row.get("grabbable") is True,
                       "%s: the '%s' handle is inside the view, not edge-on, and a press at its pixel takes it"
                       % (label, row["id"]), {k: row.get(k) for k in ("pixel", "inside", "edge_on", "grabbable")})
            probe, perr = live.c.tool("input_probe", point=row["pixel"])
            lane.check(not perr and (probe.get("view") or {}).get("handle") == row["id"],
                       "%s: input_probe at the handle pixel names handle '%s'" % (label, row["id"]),
                       (probe.get("view") or {}) if not perr else probe)
            before = field_value(panel, option)
            undo0 = (state.get("document") or {}).get("undo")
            reply, derr = live.ptr(action="drag", path=row["drag_path"], steps=12, wait_ms=4000)
            time.sleep(1.0)
            after_state = live.ui()
            after = field_value(after_state.get("panel") or {}, option)
            live.shot("%s-dragged" % label.replace(" ", "_"))
            lane.check(not derr and before is not None and after is not None and after > before + 1e-6,
                       "%s: the drag fills the value box (%s: %s -> %s)" % (label, option, before, after),
                       "" if not derr else str(reply)[:300])
            if row.get("canvas_label"):
                canvas = live.ui(panel=row["canvas_label"]).get("panel") or {}
                shown = next((number(f.get("value")) for f in canvas.get("fields") or [] if f.get("kind") == "text"),
                             None)
                lane.check(shown is not None and after is not None and abs(shown - after) < max(1e-3, abs(after) * 1e-3),
                           "%s: the handle's canvas label shows the dragged value (%s)" % (label, shown))
            lane.note("%s: undo %s -> %s after the drag release (the release applies for apply-on-leave tools)"
                      % (label, undo0, (after_state.get("document") or {}).get("undo")))
            presses = live.esc_to_idle()
            lane.check(presses is not None, "%s: Esc leaves the tool (%s presses)" % (label, presses))
        except Exception as exc:  # noqa: BLE001 - one row failing must not hide the others
            import traceback
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
            try:
                live.esc_to_idle()
            except Exception:  # noqa: BLE001
                pass
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, NAME, timeout=840)
