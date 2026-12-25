# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2559 native check (FoamCADCmd): Select Edge Loop / Edge Ring / an edge double-click build
a full-shape topology table on the GUI thread, and its per-edge linear isSame scan took minutes on the pavilion
(6508 edges). The local walk must give the same loops and rings as the linear scan, and the pavilion's loop and ring
must come back within the GUI block bar (500 ms each) -- [FAIL] when the pavilion's STEP is absent.
Run:  FoamCADCmd Test/bug2559_edge_loop_native_check.py
"""
import os
import time

from _bugfix_env import check, finish  # noqa: I001  (puts the module root on sys.path)

import FoamApp  # noqa: E402
import Part  # noqa: E402

from Gui import selection_tools as st  # noqa: E402

STEP = r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"
BAR_S = 0.5


def linear_index(items, candidate):
    for number, item in enumerate(items):
        if item.isSame(candidate):
            return number
    return -1


def linear_topology(shape):
    """The pre-BUG-2559 topology(), kept here as the reference for the same result."""
    faces, edges, verts = list(shape.Faces), list(shape.Edges), list(shape.Vertexes)
    wires = {}
    for number, face in enumerate(faces):
        wire_ids = [[i for i in (linear_index(edges, e) for e in w.Edges) if i >= 0] for w in face.Wires]
        outer_ids = [i for i in (linear_index(edges, e) for e in face.OuterWire.Edges) if i >= 0]
        wire_ids.sort(key=lambda ids: ids != outer_ids)
        wires[number] = wire_ids
    vertex_ids = {n: frozenset(i for i in (linear_index(verts, v) for v in e.Vertexes) if i >= 0)
                  for n, e in enumerate(edges)}
    return wires, vertex_ids


def same_as_linear(label, shape):
    """Every edge's loop (each face it bounds, and no face given) and ring match the linear-scan reference."""
    ref_wires, ref_verts = linear_topology(shape)
    edge_faces, face_edges = {}, {}
    for face, wires in ref_wires.items():
        for edge in {i for w in wires for i in w}:
            edge_faces.setdefault(edge, []).append(face)
        face_edges[face] = wires[0] if len(shape.Faces[face].Wires) == 1 else []
    loops = rings = 0
    for edge in range(len(shape.Edges)):
        faces = edge_faces.get(edge, [])
        for face in [None] + faces:
            want = [e + 1 for e in st.edge_loop(ref_wires, edge, face)]
            loops += st.loop_of(shape, edge, face) == want
        want = [e + 1 for e in st.edge_ring(edge, lambda e: edge_faces.get(e, []), lambda f: face_edges.get(f, []),
                                            lambda e: ref_verts[e])]
        rings += st.ring_of(shape, edge) == want
    total = sum(1 + len(edge_faces.get(e, [])) for e in range(len(shape.Edges)))
    check(loops == total, f"{label}: every edge loop matches the linear scan ({loops} of {total})")
    check(rings == len(shape.Edges), f"{label}: every edge ring matches the linear scan ({rings} of {len(shape.Edges)})")


def main():
    box = Part.makeBox(10, 20, 30)
    same_as_linear("box", box)
    check(sorted(st.loop_of(box, 0)) == sorted(set(st.loop_of(box, 0))) and len(st.loop_of(box, 0)) == 4,
          f"box: the loop through Edge1 is one face's 4 edges ({st.loop_of(box, 0)})")
    holed = Part.makeBox(40, 40, 10).cut(Part.makeCylinder(5, 10, FoamApp.Vector(20, 20, 0)))
    same_as_linear("plate with a hole", holed)
    # a fused, refined body: several faces share edges, edges are reused with both orientations
    fused = Part.makeBox(20, 20, 20).fuse(Part.makeBox(20, 20, 20, FoamApp.Vector(10, 10, 10))).removeSplitter()
    same_as_linear("fused boxes", fused)

    if not os.path.exists(STEP):
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % STEP)
        finish("BUG2559")
        return
    pav = Part.read(STEP)
    print(f"  pavilion: faces {len(pav.Faces)} edges {len(pav.Edges)} verts {len(pav.Vertexes)}", flush=True)
    t0 = time.perf_counter()
    loop = st.loop_of(pav, 0)
    t_loop = time.perf_counter() - t0
    t0 = time.perf_counter()
    ring = st.ring_of(pav, 0)
    t_ring = time.perf_counter() - t0
    check(t_loop <= BAR_S, f"pavilion: Select Edge Loop on Edge1 in {1000 * t_loop:.0f} ms (bar {1000 * BAR_S:.0f}), "
          f"{len(loop)} edges")
    check(t_ring <= BAR_S, f"pavilion: Select Edge Ring on Edge1 in {1000 * t_ring:.0f} ms (bar {1000 * BAR_S:.0f}), "
          f"{len(ring)} edges")
    check(1 in loop and 1 in ring, "pavilion: the loop and the ring hold the picked edge")
    finish("BUG2559")


main()
