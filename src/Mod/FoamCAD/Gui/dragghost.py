# SPDX-License-Identifier: LGPL-2.1-or-later
"""Translucent drag preview for a Direct Edit Stack drag (R5 P6).

R5 promises two tiers and refuses the third. The cheap tier is here: while the
pointer is down, the faces the edit targets are drawn a second time, in a
translucent colour, translated by the distance dragged so far. The honest tier
is the recompute that `ViewProviderDirectEdit._on_drag_finished` runs when the
pointer comes up. Live regeneration *during* the drag -- re-running the solid
kernel at pointer rate -- is explicitly not promised, and nothing here pretends
otherwise: what the user sees mid-drag is a stand-in that says where the face
is going, not what the body will become.

What this file is allowed to do, under Architecture Contract 7, is read a
tessellation in order to *draw* it. It computes no model geometry: it produces
no shape, writes no property, and its output never reaches the document. The
one call into OCCT is `Face.tessellate`, which is the same call FoamCAD's own
view providers make to put a face on screen.

The pure half -- the ghost's colours, its transparency, and the translation a
given delta produces -- sits above the divider so the preview's arithmetic is
testable without a display. Everything below it needs Coin3D.
"""

from __future__ import annotations

#: How see-through the ghost is. High enough that the real body reads through
#: it (the point of a ghost is comparison), low enough to survive a light
#: background.
GHOST_TRANSPARENCY = 0.55

#: The ghost's colour, RGB in 0..1. FoamCAD's own preview/highlight family is
#: warm; a ghost that used the selection green would read as "selected", which
#: is the one thing it is not.
GHOST_COLOR = (1.0, 0.67, 0.0)

#: Tessellation deflection in millimetres. Coarse on purpose: this mesh is
#: rebuilt once per drag and thrown away, and a fine one would spend the
#: drag's whole latency budget in OCCT.
GHOST_DEFLECTION = 0.5


def ghost_translation(direction, delta) -> tuple:
    """Where the ghost sits for a drag of *delta* along *direction*.

    Pure: three multiplications, no Coin, no shape. Separated because "the
    preview and the committed edit move the same way" is a claim worth being
    able to check without a pointer -- `apply_drag` adds the same delta to the
    same property that `execute()` then extrudes along the same normal.
    """
    amount = float(delta or 0.0)
    x = float(getattr(direction, "x", 0.0))
    y = float(getattr(direction, "y", 0.0))
    z = float(getattr(direction, "z", 0.0))
    return (x * amount, y * amount, z * amount)


def ghost_faces(shape, targets):
    """The faces named by *targets*, skipping anything that is not a face.

    Returns a list, possibly empty. A target that no longer resolves is not an
    error here: the ghost is decoration, and the recompute on release is what
    reports a broken reference.
    """
    faces = []
    all_faces = list(getattr(shape, "Faces", []) or [])
    for name in targets or ():
        text = str(name)
        if not text.startswith("Face") or not text[4:].isdigit():
            continue
        index = int(text[4:]) - 1
        if 0 <= index < len(all_faces):
            faces.append(all_faces[index])
    return faces


# ---------------------------------------------------------------- runtime
#
# Below this line everything needs a live Coin3D scene graph. The imports are
# deferred inside the functions for the same reason the rest of the Gui side
# defers them: this module must stay importable in a headless check.


def build_ghost(root, base, targets, direction):  # pragma: no cover - GUI
    """Add a translucent copy of the target faces under *root*.

    Returns the node to hand back to `move_ghost` / `remove_ghost`, or None if
    there was nothing to draw. Never raises: a preview that cannot be built
    must cost the drag nothing, so every failure returns None and the drag
    proceeds with the dragger's number alone.
    """
    from pivy import coin  # noqa: PLC0415

    if root is None or base is None:
        return None
    shape = getattr(base, "Shape", None)
    if shape is None:
        return None
    faces = ghost_faces(shape, targets)
    if not faces:
        return None

    points = []
    indices = []
    for face in faces:
        try:
            vertices, triangles = face.tessellate(GHOST_DEFLECTION)
        except Exception:  # noqa: BLE001 - an untessellatable face is skipped
            continue
        offset = len(points)
        points.extend((v.x, v.y, v.z) for v in vertices)
        for triangle in triangles:
            indices.extend(index + offset for index in triangle)
            indices.append(-1)
    if not indices:
        return None

    separator = coin.SoSeparator()

    translation = coin.SoTranslation()
    translation.translation.setValue(0.0, 0.0, 0.0)
    separator.addChild(translation)

    material = coin.SoMaterial()
    material.diffuseColor.setValue(*GHOST_COLOR)
    material.transparency.setValue(GHOST_TRANSPARENCY)
    separator.addChild(material)

    coordinates = coin.SoCoordinate3()
    coordinates.point.setValues(0, len(points), points)
    separator.addChild(coordinates)

    mesh = coin.SoIndexedFaceSet()
    mesh.coordIndex.setValues(0, len(indices), indices)
    separator.addChild(mesh)

    root.addChild(separator)
    # Carried on the node rather than in module state so two edits dragged in
    # sequence cannot hand each other the wrong direction.
    separator._foamcad_direction = direction
    separator._foamcad_translation = translation
    return separator


def move_ghost(ghost, delta):  # pragma: no cover - GUI
    """Slide the ghost to where a drag of *delta* would put the faces."""
    if ghost is None:
        return None
    translation = getattr(ghost, "_foamcad_translation", None)
    if translation is None:
        return None
    x, y, z = ghost_translation(getattr(ghost, "_foamcad_direction", None), delta)
    translation.translation.setValue(x, y, z)
    return ghost


def remove_ghost(root, ghost):  # pragma: no cover - GUI
    """Take the ghost out of the scene graph. Safe to call twice."""
    if root is None or ghost is None:
        return None
    try:
        root.removeChild(ghost)
    except Exception:  # noqa: BLE001 - the view may already be gone
        pass
    return None


__all__ = [
    "GHOST_COLOR", "GHOST_DEFLECTION", "GHOST_TRANSPARENCY",
    "build_ghost", "ghost_faces", "ghost_translation", "move_ghost",
    "remove_ghost",
]
