# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane W (headless): the geometry preview of a pattern and of Scale with a datum coordinate system.

BUG-3936 (replay R313): Pattern and Mirror put the source and the copies in a Pattern / Symmetry group
(App::DocumentObjectGroup). The preview took that group as the solid that represents the copies, so it dropped
the copies, and drew nothing for the group either (it has no Placement): 'No visible geometry'.

BUG-4070 (replay R316): a datum LCS (CAD.DATUM.CREATE kind lcs) owns X/Y/Z axes (infinite App::Line), planes and
an origin point. The preview tried to tessellate them and every preview failed with NCollection_List::First.

Run:  FoamCADCmd Test/p27_w_preview_group_lcs_check.py
"""
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, close, finish, mm  # noqa: E402

from foamcad.facade import Actor, Command, Source  # noqa: E402
from foamcad.facade.preview import geometry_preview  # noqa: E402


def preview(env, command_id, **params):
    return geometry_preview(env.facade, Command(
        command_id=command_id, actor=Actor.USER, source=Source.GUI, expected_revision=env.graph.head,
        idempotency_key="p27w-" + uuid4().hex, params=params))


def drawn(result):
    """Names of the objects the preview draws (not the 'unchanged' stand-ins)."""
    return [a.payload.get("object") for a in result.artifacts
            if a.kind == "geometry-preview" and not a.payload.get("unchanged")]


def volume_of(result, name):
    return next((a.payload.get("volume") for a in result.artifacts
                 if a.kind == "geometry-preview" and a.payload.get("object") == name), None)


print("[1] BUG-3936: Circular Pattern preview draws the copies (about the solid's centroid)")
env = Env("P27WPatternCircular")
box = env.box("K07", 15, 30, 20, at=(610, 0, 10))
count_before, undo_before = len(env.doc.Objects), env.doc.UndoCount
r = preview(env, "CAD.PATTERN.CIRCULAR", base=box, count=6, axis="Z", centre=[mm(617.5), mm(15), mm(20)])
names = drawn(r)
check(r.status.name == "PLANNED" and "CircularPattern" in names,
      f"the preview draws the CircularPattern copies: {r.message!r}, drawn {names}")
check(len(env.doc.Objects) == count_before and env.doc.UndoCount == undo_before, "the preview leaves the document alone")
committed = env.run("CAD.PATTERN.CIRCULAR", base=box, count=6, axis="Z", centre=[mm(617.5), mm(15), mm(20)])
made = env.doc.getObject("CircularPattern")
check(committed.succeeded and made is not None and any(o.TypeId == "App::DocumentObjectGroup" for o in made.InList),
      "the committed pattern sits in its Pattern group (the case the preview missed)")
check(made is not None and volume_of(r, "CircularPattern") is not None
      and close(volume_of(r, "CircularPattern"), made.Shape.Volume, 1e-6),
      f"the preview volume is the committed one: {volume_of(r, 'CircularPattern')} vs "
      f"{made.Shape.Volume if made is not None else None}")

print("[2] BUG-3936: the same relation group, Linear Pattern and Mirror")
env = Env("P27WPatternLinear")
box = env.box("Block", 10, 10, 10)
r = preview(env, "CAD.PATTERN.LINEAR", base=box, count=3, spacing=mm(20), axis="X")
check(r.status.name == "PLANNED" and any(n and n != box for n in drawn(r)),
      f"the linear pattern preview draws the copies: {r.message!r}, drawn {drawn(r)}")
env = Env("P27WMirror")
box = env.box("Block", 10, 10, 10, at=(5, 0, 0))
r = preview(env, "CAD.MIRROR", base=box, plane="YZ")
check(r.status.name == "PLANNED" and any(n and n != box for n in drawn(r)),
      f"the mirror preview draws the mirrored copy: {r.message!r}, drawn {drawn(r)}")

print("[3] BUG-4070: Scale preview with a datum LCS in the document")
env = Env("P27WScaleLcs")
box = env.box("K01_box", 20, 30, 10)
lcs = env.run("CAD.DATUM.CREATE", kind="lcs", position=[mm(5), mm(5), mm(5)])
check(lcs.succeeded and env.doc.getObject("DatumLcs") is not None
      and any(o.TypeId == "App::Line" for o in env.doc.Objects), "an LCS with its own axes is in the document")
for about in ("centre_of_mass", "origin", "DatumLcs"):
    try:
        r = preview(env, "CAD.SCALE", target=[box], factor=2.0, about=about)
        ok, message = r.status.name == "PLANNED" and f"{box}_Scaled" in drawn(r), r.message
    except Exception as exc:  # noqa: BLE001 - the defect: the C++ error escapes the preview
        ok, message = False, f"{type(exc).__name__}: {exc}"
    check(ok, f"Scale preview about {about} with the LCS present draws the scaled body: {message!r}")
    if ok:
        check(close(volume_of(r, f"{box}_Scaled"), 48000.0, 1e-9), "preview volume x 8 (48000)")
try:
    r = preview(env, "CAD.PATTERN.CIRCULAR", base=box, count=4, axis="Z", centre=[mm(10), mm(15), mm(5)])
    ok, message = "CircularPattern" in drawn(r), r.message
except Exception as exc:  # noqa: BLE001
    ok, message = False, f"{type(exc).__name__}: {exc}"
check(ok, f"another tool's preview (Circular Pattern) with the LCS present: {message!r}")
check(not any(n in ("X_Axis", "Y_Axis", "Z_Axis", "XY_Plane", "XZ_Plane", "YZ_Plane", "Origin", "DatumLcs")
              for n in drawn(r)) if ok else False, "the LCS furniture is not drawn as preview geometry")

finish("p27_w_preview_group_lcs_check")
