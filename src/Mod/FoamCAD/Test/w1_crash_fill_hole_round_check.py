# SPDX-License-Identifier: LGPL-2.1-or-later
"""W1 N9-06a: crash and degenerate-input reproducers for Fill, Hole and Round (native, crash-isolated).

PLAN-015 N9-06.  Every historical native crash in these ops, plus the degenerate inputs next to it, is one
CASE.  The parent (this file run by FoamCADCmd with no FOAMCAD_W1_CASE) starts one fresh FoamCADCmd per case,
so a native fault (0xC0000005 access violation, 0xC0000374 heap corruption, a hang) is *recorded* as a failed
case with its exit code instead of killing the run.  The child (FOAMCAD_W1_CASE set) builds the fixture, runs
the facade op and checks the oracle:

- the process survived and reported (exit 0, a CASE_RESULT line);
- success only with a validated output: not null, valid, exactly one solid (a surface fill: one valid face),
  positive volume, bounding box inside the base's;
- refusal leaves the model as it was: no new object, base volume unchanged, a non-empty message;
- the document recomputes clean and a follow-up command still works (the application stays usable).

Cases and the register rows they come from are in CASES.  ``expect`` is "refuse", "commit" or "either"
(either is acceptable when the oracle holds; the outcome is printed).

Run:  FoamCADCmd Test/w1_crash_fill_hole_round_check.py   (run_checks.py --filter w1_crash)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
CASE_ENV = "FOAMCAD_W1_CASE"
CASE_TIMEOUT_S = 240

# (name, group, register row, expect)
CASES = [
    ("fill_round_plain_cylinder", "fill", "BUG-338", "refuse"),
    ("fill_hole_plain_cylinder", "fill", "BUG-338", "refuse"),
    ("fill_face_set_plain_cylinder", "fill", "BUG-338", "refuse"),
    ("fill_round_sphere", "fill", "BUG-338/345 class", "refuse"),
    ("fill_round_cone_side", "fill", "BUG-338/345 class", "refuse"),
    ("fill_round_planar_seed", "fill", "BUG-338/345 class", "refuse"),
    ("fill_face_set_every_face", "fill", "BUG-338/345 class", "refuse"),
    ("fill_hole_planar_face", "fill", "BUG-338/345 class", "refuse"),
    ("fill_hole_two_cylinders_one_disc", "fill", "BUG-338/345 class", "either"),
    ("fill_hole_real_bore_control", "fill", "control", "commit"),
    ("fill_round_real_fillet_control", "fill", "control", "commit"),
    ("surface_fill_single_edge", "fill", "BUG-173/183 class", "refuse"),
    ("surface_fill_open_chain", "fill", "BUG-173/183 class", "refuse"),
    ("surface_fill_duplicate_edges", "fill", "BUG-173/183 class", "either"),
    ("surface_fill_missing_edge", "fill", "BUG-173/183 class", "refuse"),
    ("surface_fill_square_control", "fill", "control", "commit"),
    ("hole_zero_diameter", "hole", "degenerate", "refuse"),
    ("hole_negative_depth", "hole", "degenerate", "refuse"),
    ("hole_wider_than_face", "hole", "degenerate", "either"),
    ("hole_breaks_side_wall", "hole", "degenerate", "either"),
    ("hole_on_cylinder_side", "hole", "degenerate", "either"),
    ("hole_on_sphere", "hole", "degenerate", "either"),
    ("hole_depth_beyond_body", "hole", "degenerate", "either"),
    ("hole_extreme_tip_angle", "hole", "degenerate", "either"),
    ("hole_tiny_diameter", "hole", "degenerate", "either"),
    ("hole_huge_diameter", "hole", "degenerate", "either"),
    ("hole_coincident_positions", "hole", "degenerate", "either"),
    ("hole_slot_zero_length", "hole", "degenerate", "refuse"),
    ("hole_through_thin_plate", "hole", "degenerate", "commit"),
    ("hole_counterbore_control", "hole", "control", "commit"),
    ("round_zero_radius", "round", "degenerate", "refuse"),
    ("round_negative_radius", "round", "degenerate", "refuse"),
    ("round_radius_beyond_face", "round", "degenerate", "refuse"),
    ("round_all_edges_large", "round", "degenerate", "either"),
    ("round_missing_edge", "round", "degenerate", "refuse"),
    ("round_empty_edges", "round", "degenerate", "refuse"),
    ("round_circle_edge_radius_over_cylinder", "round", "degenerate", "either"),
    ("round_cone_apex_edge", "round", "degenerate", "either"),
    ("round_refillet_bigger", "round", "degenerate", "either"),
    ("round_full_round_not_between_sides", "round", "degenerate", "either"),
    ("round_rows_huge_radius", "round", "degenerate", "either"),
    ("round_conic_rho_edges", "round", "degenerate", "either"),
    ("round_variable_huge_radius", "round", "degenerate", "either"),
    ("round_variable_decreasing_stations", "round", "degenerate", "refuse"),
    ("round_variable_equal_ends", "round", "degenerate", "refuse"),
    ("round_rolling_ball_convex_edges", "round", "degenerate", "refuse"),
    ("round_rolling_ball_huge_radius", "round", "degenerate", "refuse"),
    ("round_rolling_ball_tiny_radius", "round", "degenerate", "refuse"),
    ("round_rolling_ball_boss_control", "round", "control", "commit"),
    ("round_constant_control", "round", "control", "commit"),
    ("round_variable_control", "round", "control", "commit"),
]


# ------------------------------------------------------------------------------------------ child side
def _child(case: str) -> dict:
    sys.path.insert(0, str(HERE))
    for name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
        del sys.modules[name]
    sys.path.insert(0, str(HERE / "Test"))
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415
    from a7_env import Env, mm, vec  # noqa: PLC0415

    V = FoamApp.Vector
    expect = next(c[3] for c in CASES if c[0] == case)
    out = {"case": case, "expect": expect, "checks": [], "outcome": None, "message": "", "error_code": None}

    def check(label, ok):
        out["checks"].append([label, bool(ok)])
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}", flush=True)

    env = Env("W1_" + case)
    doc = env.doc

    def feature(name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        doc.recompute()
        return obj

    def box(name="Block", l=40, w=40, h=20):
        return feature(name, Part.makeBox(l, w, h))

    def faces_of(obj, kind):
        return [i for i, f in enumerate(obj.Shape.Faces, 1) if type(f.Surface).__name__ == kind]

    def top_face(obj):
        z = obj.Shape.BoundBox.ZMax
        return next(f"Face{i}" for i, f in enumerate(obj.Shape.Faces, 1)
                    if abs(f.CenterOfMass.z - z) < 1e-6 and abs(f.normalAt(0, 0).z - 1) < 1e-9)

    def bored(through=True):
        b = Part.makeBox(40, 40, 20)
        b = b.cut(Part.makeCylinder(5, 20 if through else 10, V(20, 20, 0 if through else 10)))
        return feature("Block", b)

    def rounded_box(r=4):
        b = Part.makeBox(40, 40, 20)
        edge = next(e for e in b.Edges if all(abs(v.Point.x - 40) < 1e-6 and abs(v.Point.y) < 1e-6 for v in e.Vertexes))
        return feature("Block", b.makeFillet(r, [edge]))

    def vertical_edges(obj):
        return [i for i, e in enumerate(obj.Shape.Edges, 1)
                if abs(e.Vertexes[0].Point.x - e.Vertexes[1].Point.x) < 1e-6
                and abs(e.Vertexes[0].Point.y - e.Vertexes[1].Point.y) < 1e-6]

    base = None
    command, params, kind = None, {}, "solid"
    prepared = None  # a callable for cases that do not go through the facade

    # ---- fill
    if case == "fill_round_plain_cylinder":
        c = doc.addObject("Part::Cylinder", "Block"); c.Radius, c.Height = 5, 20; doc.recompute(); base = c
        command, params = "DIRECT.FILL.ROUND", dict(base="Block", seed=1, intent="tangent_chain")
    elif case == "fill_hole_plain_cylinder":
        c = doc.addObject("Part::Cylinder", "Block"); c.Radius, c.Height = 5, 20; doc.recompute(); base = c
        command, params = "DIRECT.FILL.HOLE", dict(base="Block", faces=[1])
    elif case == "fill_face_set_plain_cylinder":
        c = doc.addObject("Part::Cylinder", "Block"); c.Radius, c.Height = 5, 20; doc.recompute(); base = c
        command, params = "DIRECT.FILL.FACE_SET", dict(base="Block", faces=[1])
    elif case == "fill_round_sphere":
        s = doc.addObject("Part::Sphere", "Block"); s.Radius = 10; doc.recompute(); base = s
        command, params = "DIRECT.FILL.ROUND", dict(base="Block", seed=1, intent="tangent_chain")
    elif case == "fill_round_cone_side":
        c = doc.addObject("Part::Cone", "Block"); c.Radius1, c.Radius2, c.Height = 10, 0, 20; doc.recompute(); base = c
        command, params = "DIRECT.FILL.ROUND", dict(base="Block", seed=faces_of(c, "Cone")[0], intent="tangent_chain")
    elif case == "fill_round_planar_seed":
        base = box()
        command, params = "DIRECT.FILL.ROUND", dict(base="Block", seed=1, intent="tangent_chain")
    elif case == "fill_face_set_every_face":
        base = box()
        command, params = "DIRECT.FILL.FACE_SET", dict(base="Block", faces=[1, 2, 3, 4, 5, 6])
    elif case == "fill_hole_planar_face":
        base = box()
        command, params = "DIRECT.FILL.HOLE", dict(base="Block", faces=[1])
    elif case == "fill_hole_two_cylinders_one_disc":
        b = Part.makeBox(40, 40, 20)
        b = b.cut(Part.makeCylinder(5, 20, V(10, 20, 0))).cut(Part.makeCylinder(5, 20, V(30, 20, 0)))
        base = feature("Block", b)
        command, params = "DIRECT.FILL.HOLE", dict(base="Block", faces=[faces_of(base, "Cylinder")[0]])
    elif case == "fill_hole_real_bore_control":
        base = bored()
        command, params = "DIRECT.FILL.HOLE", dict(base="Block", faces=faces_of(base, "Cylinder"))
    elif case == "fill_round_real_fillet_control":
        base = rounded_box()
        command, params = "DIRECT.FILL.ROUND", dict(base="Block", seed=faces_of(base, "Cylinder")[0], intent="tangent_chain")
    elif case.startswith("surface_fill_"):
        kind = "face"
        for n, (a, b2) in {"E1": ((0, 0, 0), (10, 0, 0)), "E2": ((10, 0, 0), (10, 10, 0)),
                           "E3": ((10, 10, 0), (0, 10, 0)), "E4": ((0, 10, 0), (0, 0, 0))}.items():
            feature(n, Part.makeLine(V(*a), V(*b2)))
        loop = ["E1.Edge1", "E2.Edge1", "E3.Edge1", "E4.Edge1"]
        base = doc.getObject("E1")
        command = "CAD.SURFACE.FILL"
        if case == "surface_fill_single_edge":
            params = dict(method="filling", name="F", boundaries=["E1.Edge1"])
        elif case == "surface_fill_open_chain":
            params = dict(method="filling", name="F", boundaries=loop[:3])
        elif case == "surface_fill_duplicate_edges":
            params = dict(method="filling", name="F", boundaries=loop + ["E1.Edge1"])
        elif case == "surface_fill_missing_edge":
            params = dict(method="filling", name="F", boundaries=loop[:3] + ["E4.Edge9"])
        else:
            params = dict(method="filling", name="F", boundaries=loop)
    # ---- hole
    elif case.startswith("hole_"):
        base = box()
        top = top_face(base)
        command = "CAD.HOLE"
        params = dict(base="Block", face=top, diameter=mm(6), position=vec(20, 20, 20))
        if case == "hole_zero_diameter":
            params["diameter"] = mm(0)
        elif case == "hole_negative_depth":
            params.update(end_condition="blind", depth=mm(-5))
        elif case == "hole_wider_than_face":
            params["diameter"] = mm(100)
        elif case == "hole_breaks_side_wall":
            params.update(position=vec(1, 20, 20), diameter=mm(6))
        elif case == "hole_on_cylinder_side":
            doc.removeObject("Block")
            c = doc.addObject("Part::Cylinder", "Block"); c.Radius, c.Height = 15, 30; doc.recompute(); base = c
            params = dict(base="Block", face=f"Face{faces_of(c, 'Cylinder')[0]}", diameter=mm(6),
                          position=vec(15, 0, 15))
        elif case == "hole_on_sphere":
            doc.removeObject("Block")
            s = doc.addObject("Part::Sphere", "Block"); s.Radius = 15; doc.recompute(); base = s
            params = dict(base="Block", face="Face1", diameter=mm(6), position=vec(0, 0, 15))
        elif case == "hole_depth_beyond_body":
            params.update(end_condition="blind", depth=mm(500))
        elif case == "hole_extreme_tip_angle":
            params.update(end_condition="blind", depth=mm(10), tip_angle=deg_q(179.9))
        elif case == "hole_tiny_diameter":
            params["diameter"] = mm(1e-6)
        elif case == "hole_huge_diameter":
            params["diameter"] = mm(1e6)
        elif case == "hole_coincident_positions":
            params["positions"] = [vec(20, 20, 20), vec(20, 20, 20)]
            params.pop("position")
        elif case == "hole_slot_zero_length":
            params.update(hole_type="slot", slot_length=mm(0), end_condition="blind", depth=mm(5))
        elif case == "hole_through_thin_plate":
            doc.removeObject("Block")
            base = box("Block", 40, 40, 0.1)
            params = dict(base="Block", face=top_face(base), diameter=mm(6), position=vec(20, 20, 0.1))
        elif case == "hole_counterbore_control":
            params.update(hole_type="counterbore", diameter=mm(5), cbore_diameter=mm(9), cbore_depth=mm(4),
                          end_condition="blind", depth=mm(12))
    # ---- round
    elif case.startswith("round_"):
        base = box()
        command = "CAD.FILLET"
        params = dict(base="Block", edges=[1], radius=mm(2))
        if case == "round_zero_radius":
            params["radius"] = mm(0)
        elif case == "round_negative_radius":
            params["radius"] = mm(-3)
        elif case == "round_radius_beyond_face":
            params["radius"] = mm(1000)
        elif case == "round_all_edges_large":
            params.update(edges=list(range(1, 13)), radius=mm(10))
        elif case == "round_missing_edge":
            params["edges"] = [999]
        elif case == "round_empty_edges":
            params["edges"] = []
        elif case == "round_circle_edge_radius_over_cylinder":
            doc.removeObject("Block")
            c = doc.addObject("Part::Cylinder", "Block"); c.Radius, c.Height = 5, 20; doc.recompute(); base = c
            circ = [i for i, e in enumerate(c.Shape.Edges, 1) if type(e.Curve).__name__ == "Circle"]
            params = dict(base="Block", edges=circ[:1], radius=mm(8))
        elif case == "round_cone_apex_edge":
            doc.removeObject("Block")
            c = doc.addObject("Part::Cone", "Block"); c.Radius1, c.Radius2, c.Height = 10, 0, 20; doc.recompute(); base = c
            params = dict(base="Block", edges=list(range(1, len(c.Shape.Edges) + 1)), radius=mm(1))
        elif case == "round_refillet_bigger":
            doc.removeObject("Block")
            base = rounded_box(4)
            seam = [i for i, e in enumerate(base.Shape.Edges, 1) if type(e.Curve).__name__ == "Line"
                    and abs(e.Vertexes[0].Point.z - e.Vertexes[1].Point.z) < 1e-6][:1]
            params = dict(base="Block", edges=seam, radius=mm(12))
        elif case == "round_full_round_not_between_sides":
            params = dict(base="Block", full_round={"face": 1, "sides": [1, 2]})
        elif case == "round_rows_huge_radius":
            params = dict(base="Block", rows=[{"edges": [1], "radius": mm(500)}, {"edges": [3], "radius": mm(1)}])
        elif case == "round_conic_rho_edges":
            params = dict(base="Block", rows=[{"edges": [1], "radius": mm(3), "rho": 0.9999}])
        elif case == "round_variable_huge_radius":
            command = "CAD.FILLET.VARIABLE"
            params = dict(base="Block", edges=[1], radius_start=mm(1), radius_end=mm(500))
        elif case == "round_variable_decreasing_stations":
            command = "CAD.FILLET.VARIABLE"
            params = dict(base="Block", edges=[1], radius_start=mm(1), radius_end=mm(3),
                          stations=[{"at": 0.7, "radius": mm(2)}, {"at": 0.3, "radius": mm(2)}])
        elif case == "round_variable_equal_ends":
            command = "CAD.FILLET.VARIABLE"
            params = dict(base="Block", edges=[1], radius_start=mm(2), radius_end=mm(2))
        elif case.startswith("round_rolling_ball_"):
            command = None
            if case != "round_rolling_ball_convex_edges":  # a boss on a plate: one closed concave loop
                plate = Part.makeBox(40, 40, 10).fuse(Part.makeCylinder(5, 20, V(20, 20, 0))).removeSplitter()
                doc.removeObject("Block")
                base = feature("Block", plate)
            radius = {"round_rolling_ball_convex_edges": 2.0, "round_rolling_ball_huge_radius": 1e6,
                      "round_rolling_ball_tiny_radius": 1e-4, "round_rolling_ball_boss_control": 1.0}[case]

            def prepared():
                from foamcad.cad import rolling_fillet  # noqa: PLC0415
                shape = base.Shape
                if case == "round_rolling_ball_convex_edges":
                    edges = list(shape.Edges)
                else:
                    edges = [e for e in shape.Edges if rolling_fillet.concave(shape, e)]
                    check(f"fixture has a concave loop ({len(edges)} edges)", bool(edges))
                try:
                    solid = rolling_fillet.rolling_ball_fillet(shape, edges, radius)
                except rolling_fillet.RollingBallError as exc:
                    return False, f"RollingBallError: {exc}", None
                return True, "committed", solid
        elif case == "round_constant_control":
            params["edges"] = vertical_edges(base)
            params["radius"] = mm(3)
        elif case == "round_variable_control":
            command = "CAD.FILLET.VARIABLE"
            params = dict(base="Block", edges=[vertical_edges(base)[0]], radius_start=mm(1), radius_end=mm(4))
    if base is None:
        raise SystemExit(f"unknown case {case}")

    before_names = sorted(o.Name for o in doc.Objects)
    base_volume = base.Shape.Volume if base.Shape.Solids else None
    bbox = base.Shape.optimalBoundingBox(True, False)
    created = []
    if prepared is not None:
        ok, message, prepared_shape = prepared()
        out["outcome"] = "committed" if ok else "refused"
        out["message"] = message
    else:
        print(f"[run] {command} {params}", flush=True)
        r = env.run(command, quiet=True, **params)
        out["outcome"] = "committed" if r.succeeded else "refused"
        out["message"] = (r.message or "")[:300]
        out["error_code"] = getattr(r, "error_code", None)
        created = [o for o in (doc.getObject(c.identifier) for c in (r.created or ())) if o is not None]
    print(f"[outcome] {out['outcome']} {out['error_code']} | {out['message'][:200]}", flush=True)

    if expect != "either":
        check(f"outcome is {'a refusal' if expect == 'refuse' else 'a commit'} ({out['outcome']})",
              out["outcome"] == ("committed" if expect == "commit" else "refused"))
    if out["outcome"] == "refused":
        check("refusal carries a message", bool(out["message"].strip()))
        # error_code is recorded, not required: params.classify_failure leaves a kernel refusal untyped on purpose.
        check("refusal leaves no object behind", sorted(o.Name for o in doc.Objects) == before_names)
        if base_volume is not None:
            check("base volume unchanged", abs(base.Shape.Volume - base_volume) < 1e-9 * max(1.0, base_volume))
    else:
        result = created[-1] if created else None
        if prepared is None:
            check("a result object was created", result is not None)
        shape = prepared_shape if prepared is not None else (result.Shape if result is not None else None)
        if shape is not None:
            check("output is not null", not shape.isNull())
            check("output is valid", shape.isValid())
            if kind == "face":
                check("output is one valid face", len(shape.Faces) == 1 and shape.Faces[0].isValid())
            else:
                check("output has exactly one solid", len(shape.Solids) == 1)
                check("output volume is positive", shape.Volume > 0.0)
                bb = shape.optimalBoundingBox(True, False)  # BoundBox of curved shapes is padded by OCCT
                tol = 1e-6 + 1e-9 * max(bbox.DiagonalLength, 1.0)
                over = max(bbox.XMin - bb.XMin, bb.XMax - bbox.XMax, bbox.YMin - bb.YMin, bb.YMax - bbox.YMax,
                           bbox.ZMin - bb.ZMin, bb.ZMax - bbox.ZMax)
                check(f"output lies inside the base's bounding box (overshoot {over:.3g} mm)", over <= tol)

    doc.recompute()
    bad = [o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State]
    check(f"document recomputes clean (bad: {bad})", not bad)
    follow = env.run("CAD.PRIMITIVE.CREATE", quiet=True, kind="box", name="After", length=mm(5), width=mm(5),
                     height=mm(5), position=(mm(100), mm(100), mm(100)))
    check("the application stays usable: a follow-up command commits", follow.succeeded)
    out["passed"] = all(ok for _, ok in out["checks"])
    return out


def deg_q(v):
    from foamcad.facade import Quantity  # noqa: PLC0415
    return Quantity(float(v), "deg")


# ----------------------------------------------------------------------------------------- parent side
def _find_foamcadcmd():
    import FoamApp  # noqa: PLC0415
    exe = Path(sys.executable)
    if exe.name.lower().startswith("foamcadcmd"):
        return exe
    home = FoamApp.getHomePath()
    for name in ("FoamCADCmd.exe", "foamcadcmd"):
        p = Path(home) / "bin" / name
        if p.is_file():
            return p
    return None


def _parent():
    binary = _find_foamcadcmd()
    here = Path(os.environ.get("FOAMCAD_CHECK_TARGET") or __file__).resolve()  # run_checks wraps the file
    only = [c for c in os.environ.get("FOAMCAD_W1_ONLY", "").split(",") if c]
    passed = failed = 0
    records = []
    if binary is None:
        print("[FAIL] FoamCADCmd binary not found")
        raise SystemExit(1)
    print(f"[info] child binary {binary}; {len(CASES)} cases, one FoamCADCmd each, timeout {CASE_TIMEOUT_S} s", flush=True)
    for name, group, row, expect in CASES:
        if only and name not in only:
            continue
        env = dict(os.environ, **{CASE_ENV: name})
        with tempfile.TemporaryDirectory() as tmp:
            macro = Path(tmp) / "w1_case.FCMacro"
            macro.write_text(f"__file__ = r'{here}'\n"
                             "exec(compile(open(__file__, encoding='utf-8').read(), __file__, 'exec'))\n",
                             encoding="utf-8")
            try:
                proc = subprocess.run([str(binary), str(macro)], env=env, capture_output=True, text=True,
                                      timeout=CASE_TIMEOUT_S, errors="replace")
                rc, text, timed_out = proc.returncode, (proc.stdout or "") + (proc.stderr or ""), False
            except subprocess.TimeoutExpired as exc:
                rc, timed_out = None, True
                text = ((exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else exc.stdout or "")
        line = next((l for l in text.splitlines() if l.startswith("CASE_RESULT ")), None)
        if timed_out:
            ok, detail = False, f"HANG: no result in {CASE_TIMEOUT_S} s"
        elif line is None:
            ok, detail = False, f"CRASH/NO RESULT: exit code {rc & 0xFFFFFFFF:#x}" if rc is not None else "NO RESULT"
        else:
            rec = json.loads(line[len("CASE_RESULT "):])
            records.append(rec)
            ok = bool(rec["passed"])
            detail = f"{rec['outcome']} (expect {expect}): " + (rec["message"][:110] or "ok")
            if not ok:
                detail += " | failed: " + "; ".join(l for l, good in rec["checks"] if not good)
        if not ok and line is None:
            records.append({"case": name, "passed": False, "detail": detail})
            print(text[-1500:], flush=True)
        passed += int(ok)
        failed += int(not ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {group}/{name} [{row}] {detail}", flush=True)
    summary = os.environ.get("FOAMCAD_W1_JSON")
    if summary:
        Path(summary).write_text(json.dumps({"passed": passed, "failed": failed, "cases": records}, indent=1),
                                 encoding="utf-8")
    print(f"RESULT {passed} passed, {failed} failed", flush=True)
    if failed:
        raise SystemExit(1)


_case = os.environ.get(CASE_ENV)
if _case:
    _res = _child(_case)
    print("CASE_RESULT " + json.dumps(_res), flush=True)
else:
    _parent()
