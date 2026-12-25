# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2581 / BUG-2582 native check (FoamCADCmd): display-only work on the pavilion stays under the GUI block bar.

BUG-2581: Hide (CAD.VISIBILITY.SET, run inline on the GUI thread) signed the body's geometry for the revision's
inventory, and the first hide of a never-measured 2172-face body measured its volume and box (1.2-1.9 s). A display
edit now records the body as modified and leaves its geometry and inventory entry alone. Appearance is the same path.
BUG-2582: a focus start read the topology signature (len(Faces) + Area: Area alone 1.3-1.9 s) and the hidden-only edges
(a whole-shape adjacency, 0.3-0.4 s). Checks: a first hide, show and colour change each under 500 ms and one undo step,
the inventory entry kept as it was; the focus signature under 100 ms and equal for a recompute of the same shape;
hidden_only_edges under 150 ms and equal to the whole-shape adjacency for several focus sets -- [FAIL] when
the pavilion's STEP is absent.
Run:  FoamCADCmd Test/bug2581_2582_display_cost_native_check.py
"""
import os
import random
import time

from _bugfix_env import Env, check, finish, mm  # noqa: I001  (puts the module root on sys.path)

import Part  # noqa: E402

from foamcad.cad import face_visibility as fv  # noqa: E402
from Gui.face_focus import ViewBackend  # noqa: E402

STEP = r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"
BAR_S = 0.5


def adjacency_reference(shape, hidden):
    """The pre-BUG-2582 hidden_only_edges, kept here as the reference for the same result."""
    edge_number = {edge.hashCode(): i + 1 for i, edge in enumerate(shape.Edges)}
    adjacent = {}
    for j, face in enumerate(shape.Faces):
        for edge in face.Edges:
            number = edge_number.get(edge.hashCode())
            if number is not None:
                adjacent.setdefault(number, set()).add(j + 1)
    return sorted(n for n, owners in adjacent.items() if owners <= set(hidden))


def timed(fn):
    t0 = time.perf_counter()
    value = fn()
    return value, time.perf_counter() - t0


def main():
    # small bodies first: the same edges as the reference, also with an edge on no face (the fallback path)
    fused = Part.makeBox(10, 10, 10).fuse(Part.makeCylinder(2, 20)).removeSplitter()
    count = fused.countElement("Face")
    for focus in ([1], [2, 3]):
        hidden = set(range(1, count + 1)) - set(focus)
        check(fv.hidden_only_edges(fused, hidden) == adjacency_reference(fused, hidden),
              f"fused box: hidden-only edges for focus {focus} match the whole-shape adjacency")
    loose = Part.Compound([Part.makeBox(5, 5, 5), Part.makeLine((20, 0, 0), (30, 0, 0))])
    hidden = set(range(2, loose.countElement("Face") + 1))
    check(fv.hidden_only_edges(loose, hidden) == adjacency_reference(loose, hidden),
          "box plus a free edge: hidden-only edges match the whole-shape adjacency (the free edge stays drawn)")

    if not os.path.exists(STEP):
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % STEP)
        finish("BUG2581_2582")
        return
    env = Env("Bug2581")
    body = env.doc.addObject("Part::Feature", "Pavilion")
    body.Shape = Part.read(STEP)
    env.doc.recompute()
    shape = body.Shape
    faces = shape.countElement("Face")
    print(f"  pavilion: faces {faces} edges {shape.countElement('Edge')}", flush=True)

    # BUG-2581: display edits on a body no command has measured
    inventory = dict(env.graph.get(env.graph.head).body_inventory) if env.graph.head else {}
    for label, params in (("hide", dict(objects=["Pavilion"], visible=False)),
                          ("show", dict(objects=["Pavilion"], visible=True))):
        undo = env.doc.UndoCount
        result, took = timed(lambda p=params: env.run("CAD.VISIBILITY.SET", **p))
        check(result.succeeded and took <= BAR_S,
              f"pavilion: first {label} commits in {1000 * took:.0f} ms (bar {1000 * BAR_S:.0f}): {result.status.value}")
        check(env.doc.UndoCount == undo + 1, f"pavilion: the {label} is one undo step ({undo} -> {env.doc.UndoCount})")
    result, took = timed(lambda: env.run("CAD.APPEARANCE.SET", objects=["Pavilion"], color="#3366cc"))
    check(result.succeeded and took <= BAR_S,
          f"pavilion: a colour change commits in {1000 * took:.0f} ms (bar {1000 * BAR_S:.0f}): {result.status.value}")
    after = env.graph.get(env.graph.head).body_inventory
    check(after.get("Pavilion") == inventory.get("Pavilion"),
          f"pavilion: the display edits left the inventory entry as it was ({inventory.get('Pavilion')!r})")
    made = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Signed", length=mm(10), width=mm(10), height=mm(10))
    signed = dict(env.graph.get(env.graph.head).body_inventory.get("Signed") or {})
    hidden_box = env.run("CAD.VISIBILITY.SET", objects=["Signed"], visible=False)
    kept = env.graph.get(env.graph.head).body_inventory.get("Signed")
    check(made.succeeded and hidden_box.succeeded and "volume" in signed and kept == signed
          and any(ref.identifier == "Signed" for ref in hidden_box.modified),
          f"box: a hide reports the body modified and keeps its signed inventory entry ({kept!r})")

    # BUG-2582: the focus start's signature and hidden-only edges
    backend = ViewBackend()
    signature, took = timed(lambda: backend.signature(env.doc.Name, "Pavilion"))
    check(took <= 0.1, f"pavilion: the focus signature in {1000 * took:.0f} ms (bar 100): {signature}")
    body.Shape = body.Shape.copy()
    env.doc.recompute()
    check(backend.signature(env.doc.Name, "Pavilion") == signature,
          "pavilion: the signature of a copy of the same shape is the same (focus stays)")
    random.seed(2582)
    for focus in ([1], [5, 6, 7], random.sample(range(1, faces + 1), 50)):
        hidden = set(range(1, faces + 1)) - set(focus)
        edges, took = timed(lambda h=hidden: fv.hidden_only_edges(shape, h))
        check(took <= 0.15 and edges == adjacency_reference(shape, hidden),
              f"pavilion: hidden-only edges for a {len(focus)}-face focus in {1000 * took:.0f} ms (bar 150), "
              f"{len(edges)} edges, equal to the whole-shape adjacency")
    finish("BUG2581_2582")


main()
