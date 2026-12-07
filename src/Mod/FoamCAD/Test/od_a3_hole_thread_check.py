# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3293 (PLAN-024 OD-A3), headless: the PartDesign tapped hole records its cosmetic thread like the Part one.

A tapped CAD.HOLE with its thread now builds a PartDesign Hole in a Body by default (BUG-3023). It must give the
same outputs as the Part tapped hole (``body=False``): a ``CosmeticThreads`` entry ``Obj.FaceN|M6|12|right|internal``
on the result whose face is the hole's own cylinder, and a ``thread_report`` listing that face's two circle edges.
A second tapped hole in the same Body records its own face, not the first hole's; a plain or modelled hole
records nothing. Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd Test/od_a3_hole_thread_check.py   (Distribution/run_checks.py --filter od_a3_hole_thread)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from a7_env import Env, check, finish, mm, vec  # noqa: E402


def _thread(env, result, name):
    obj = env.doc.getObject(name)
    entries = list(getattr(obj, "CosmeticThreads", ())) if obj is not None else []
    report = next((a.payload for a in result.artifacts if a.kind == "thread_report"), None)
    return obj, entries, report


def _face_axis_through(obj, entry, x, y):
    face = obj.Shape.Faces[int(entry.split("|")[0].split("Face")[1]) - 1]
    if type(face.Surface).__name__ != "Cylinder":
        return False
    c = face.Surface.Center
    return abs(c.x - x) < 1e-6 and abs(c.y - y) < 1e-6


def tapped(env, body, name, x, y):
    top = env.top("Block")
    params = dict(base="Block", face=top, hole_type="tapped", thread="M6", diameter=mm(5), end_condition="blind",
                  depth=mm(12), position=vec(x, y, 20), name=name, quiet=True)
    if body is not None:
        params["body"] = body
    return env.run("CAD.HOLE", **params)


def main():
    outputs = {}
    for label, body in (("Part (body=False)", False), ("PartDesign (body left out)", None)):
        print(f"[1] {label}: a tapped M6 hole records its cosmetic thread")
        env = Env("OdA3Thread" + ("Part" if body is False else "Body"))
        env.box("Block", 60, 40, 20)
        r = tapped(env, body, "TapHole", 30, 20)
        if not check(r.succeeded, f"{label}: tapped M6 hole commits ({r.message[:140]})"):
            continue
        obj, entries, report = _thread(env, r, "TapHole")
        want = "PartDesign::Hole" if body is None else "Part::Cut"
        check(obj.TypeId == want, f"{label}: the result is a {want}: {obj.TypeId}")
        check(len(entries) == 1 and entries[0].endswith("|M6|12|right|internal"),
              f"{label}: CosmeticThreads on the result: {entries}")
        check(report is not None and len(report["edges"]) == 2,
              f"{label}: thread_report lists two circle edges: {report and report['edges']}")
        if entries and report:
            kinds = {type(obj.Shape.Edges[int(ref.split('Edge')[1]) - 1].Curve).__name__ for ref in report["edges"]}
            check(kinds == {"Circle"}, f"{label}: the reported edges are circles: {kinds}")
            check(_face_axis_through(obj, entries[0], 30, 20), f"{label}: the thread face is this hole's cylinder")
            outputs[label] = (entries[0].split("|", 1)[1],
                              {k: v for k, v in report.items() if k not in ("face", "edges")})
        if body is None:
            print("[2] PartDesign: a second tapped hole in the same Body records its own face")
            r2 = tapped(env, None, "TapHole2", 10, 10)
            if check(r2.succeeded, f"second tapped hole commits ({r2.message[:140]})"):
                obj2, entries2, report2 = _thread(env, r2, "TapHole2")
                check(obj2.TypeId == "PartDesign::Hole" and len(entries2) == 1,
                      f"second hole: one entry on {obj2.Name}: {entries2}")
                check(bool(entries2) and _face_axis_through(obj2, entries2[0], 10, 10),
                      f"second hole: the face is its own cylinder at (10, 10): {entries2}")
                check(report2 is not None and report2["face"] == entries2[0].split("|")[0] if entries2 else False,
                      f"second hole: the report names that face: {report2 and report2['face']}")
            print("[3] PartDesign: a plain hole and a modelled thread record no cosmetic thread")
            r3 = env.run("CAD.HOLE", base="Block", face=env.top("Block"), hole_type="simple", diameter=mm(5),
                         end_condition="blind", depth=mm(5), position=vec(50, 10, 20), name="PlainHole", quiet=True)
            plain = env.doc.getObject("PlainHole")
            check(r3.succeeded and plain is not None and plain.TypeId == "PartDesign::Hole"
                  and not hasattr(plain, "CosmeticThreads")
                  and not any(a.kind == "thread_report" for a in r3.artifacts), f"a plain Body hole records no thread ({r3.message[:100]})")
            r4 = env.run("CAD.HOLE", base="Block", face=env.top("Block"), size="M6", modelled_thread=True,
                         end_condition="blind", depth=mm(8), position=vec(50, 30, 20), name="ModelHole", quiet=True)
            model = env.doc.getObject("ModelHole")
            check(r4.succeeded and model is not None and not hasattr(model, "CosmeticThreads"),
                  f"a modelled thread records no cosmetic thread ({r4.message[:100]})")
    if len(outputs) == 2:
        part, body = outputs["Part (body=False)"], outputs["PartDesign (body left out)"]
        check(part == body, f"Part and PartDesign record the same entry and report: {part} vs {body}")
    else:
        check(False, f"both paths produced an entry and a report: {sorted(outputs)}")
    finish("od_a3_hole_thread")


main()
