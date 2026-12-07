# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX shell, headless (parity completion wave D, D8).

Real shapes through the real facade:

- UX-2: edge loop / ring and select-by-size / colour on a box and on a tube;
- UX-4: CAD.APPEARANCE.SET per-face colour, stock material, edge colour and width,
  and the refusals that go with them.

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd Test/d8_ux_check.py   (Distribution/run_checks.py --filter d8_ux)
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "Gui"))

import FoamApp  # noqa: E402
import Part  # noqa: E402

_spec = importlib.util.spec_from_file_location("solid_ft1_check_for_d8", str(Path(__file__).with_name("solid_ft1_check.py")))
_ft1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ft1)

Env = _ft1.Env
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return bool(condition)


def part(env, name, shape):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = shape
    env.doc.recompute()
    return obj


def _topology(tools, shape):
    # BUG-2559 replaced the full-shape topology() table with the local adapter; same four accessors (0-based)
    topo = tools._LocalTopology(shape)

    class _Wires:
        def __getitem__(self, face):
            return topo.wires(face)

    return topo.faces_of, topo.edges_of, topo.verts_of, _Wires()


def selection(env) -> None:
    import selection_tools as tools

    print("[1] Edge loop, ring and select similar on real shapes")
    box = part(env, "Box", Part.makeBox(10, 20, 30))
    shape = box.Shape
    # an edge shared by two faces; take its loop on each face
    faces_of, edges_of, verts_of, wires = _topology(tools, shape)
    edge = 0
    owners = faces_of(edge)
    check(len(owners) == 2, "a box edge borders two faces (faces %s)" % (owners,))
    loops = [tools.loop_of(shape, edge, face) for face in owners]
    check(all(len(loop) == 4 for loop in loops), "each face's loop of that edge is 4 edges: %s" % (loops,))
    check(set(loops[0]) != set(loops[1]), "the two faces give different loops")
    ring = tools.ring_of(shape, edge)
    lengths = {round(shape.Edges[n - 1].Length, 6) for n in ring}
    check(len(ring) == 4 and len(lengths) == 1, "the ring of a box edge is its 4 parallel edges (%s, lengths %s)" % (ring, lengths))
    same_area = tools.similar_faces(box, [1], "Area", 0.0)
    areas = sorted(round(f.Area, 6) for f in shape.Faces)
    check(len(same_area) == 2, "two faces share Face1's area (%s of %s)" % (same_area, areas))
    close_enough = tools.similar_faces(box, [1], "Area", 200.0)
    check(len(close_enough) == 6, "a 200 percent tolerance takes every face (%d)" % len(close_enough))
    long_edges = tools.similar_edges(box, [1], 0.0)
    check(len(long_edges) == 4, "four edges share Edge1's length (%s)" % (long_edges,))
    check(tools.similar_faces(box, [1], "Colour") == list(range(1, 7)), "with no colour set, every face matches by colour")

    tube = part(env, "Tube", Part.makeCylinder(10, 30).cut(Part.makeCylinder(4, 30)))
    tfaces, tedges, tverts, twires = _topology(tools, tube.Shape)
    annulus = next(n for n, f in enumerate(tube.Shape.Faces) if len(f.Wires) == 2)
    check(len(twires[annulus]) == 2, "the annular end face has an outer and an inner wire")
    seam_free = [e for e in twires[annulus][0]]
    loop = tools.loop_of(tube.Shape, seam_free[0], annulus)
    check(set(loop) == {e + 1 for e in twires[annulus][0]}, "a loop on the annulus follows its outer wire only: %s" % (loop,))


def appearance(env) -> None:
    import selection_tools as tools
    from foamcad.cad import appearance_style as style

    print("[2] CAD.APPEARANCE.SET per-face colour, material and edge style")
    a = part(env, "BodyA", Part.makeBox(10, 20, 30))
    b = part(env, "BodyB", Part.makeBox(5, 5, 5))
    r = env.run("CAD.APPEARANCE.SET", objects=[a.Name], color="#ff0000", faces=[1, 3])
    check(r.succeeded, "faces [1, 3] red commits (%s)" % r.message[:100])
    check(list(a.FoamCADFaceColors) == ["1:#FF0000", "3:#FF0000"], "the store holds N:#RRGGBB for those faces: %s" % list(a.FoamCADFaceColors))
    red = tools.similar_faces(a, [1], "Colour")
    check(red == [1, 3], "select by colour from Face1 finds exactly faces 1 and 3: %s" % red)
    r = env.run("CAD.APPEARANCE.SET", objects=[a.Name], color="#00ff00", faces=[3])
    check(r.succeeded and list(a.FoamCADFaceColors) == ["1:#FF0000", "3:#00FF00"], "repainting face 3 keeps face 1: %s" % list(a.FoamCADFaceColors))
    r = env.run("CAD.APPEARANCE.SET", objects=[a.Name], color="#0000ff")
    check(r.succeeded and not list(a.FoamCADFaceColors), "a whole-body colour replaces the face colours")
    for label, params in (("a face past the count", dict(color="#ff0000", faces=[7])),
                          ("faces with no colour", dict(faces=[1])),
                          ("faces on two bodies", dict(objects=[a.Name, b.Name], color="#ff0000", faces=[1])),
                          ("a line width of 0", dict(line_width=0)),
                          ("a line width of 11", dict(line_width=11)),
                          ("an unknown material", dict(material="Unobtainium"))):
        full = dict(objects=[a.Name]) | params
        r = env.run("CAD.APPEARANCE.SET", quiet=True, **full)
        check(not r.succeeded, "%s is refused: %s" % (label, r.message[:110]))
    library = style.stock_library()
    check(len(library) > 10, "the stock Materials library is readable (%d materials with a colour)" % len(library))
    name = next((n for n in ("Aluminum", "Copper", "Gold", "Brass") if n in library), sorted(library)[0])
    r = env.run("CAD.APPEARANCE.SET", objects=[b.Name], material=name)
    want = tuple(library[name][0])
    got = tuple(b.FoamCADColor)[:3]
    check(r.succeeded and all(abs(x - y) < 1.0 / 255 for x, y in zip(want, got)),
          "material %r sets its library colour %s (got %s)" % (name, tuple(round(c, 3) for c in want), tuple(round(c, 3) for c in got)))
    r = env.run("CAD.APPEARANCE.SET", objects=[b.Name], material=name, color="#123456")
    check(r.succeeded and abs(b.FoamCADColor[0] - 0x12 / 255) < 1 / 255, "a colour given with the material wins over the library")
    r = env.run("CAD.APPEARANCE.SET", objects=[a.Name], edge_color="#102030", line_width=2.5)
    check(r.succeeded and abs(a.FoamCADLineWidth - 2.5) < 1e-9 and abs(a.FoamCADEdgeColor[0] - 0x10 / 255) < 1 / 255,
          "edge colour and line width are stored: %s %s" % (tuple(a.FoamCADEdgeColor), a.FoamCADLineWidth))
    r = env.run("CAD.APPEARANCE.SET", quiet=True, objects=[a.Name])
    check(not r.succeeded and "material, edge_color, line_width" in r.message, "an empty call names every accepted key: %s" % r.message[:120])


def main() -> int:
    import traceback  # noqa: PLC0415

    for name, section in (("selection", selection), ("appearance", appearance)):
        try:
            section(Env("d8_" + name))
        except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback
            traceback.print_exc()
            check(False, f"section {name} ran to the end")
    print("")
    print("D8 UX CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    sys.stdout.flush()
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
