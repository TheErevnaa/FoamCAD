# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-8): a filled cap on the section view.

The Section panel's clip only hides the near half, so a solid looks like an
empty shell. `cap_faces` finds the planar cross-section of a solid at the clip
plane (foamcad/cad/section_cap.py, the kernel side) and `cap_node` turns it
into a Coin node that is drawn unclipped. Display only: no document object is
created and the model is untouched.
"""

from __future__ import annotations

from foamcad.cad.section_cap import cap_faces  # noqa: E402,F401 - kernel half (layering 3.5)


def cap_colour(rgb):
    """BUG-3653: the cap's colour, a shade of the body's own that stands apart from it and from the background.

    The cap took the body's ShapeColor; the default light grey is almost the light background, so the cut face
    could hardly be seen. A light colour is darkened to 60 %, a dark one lifted 40 % of the way to white.
    """
    r, g, b = (float(c) for c in tuple(rgb)[:3])
    if 0.299 * r + 0.587 * g + 0.114 * b > 0.5:
        return (0.6 * r, 0.6 * g, 0.6 * b)
    return tuple(c + 0.4 * (1.0 - c) for c in (r, g, b))


def cap_node(faces, rgb=(0.85, 0.45, 0.35)):  # pragma: no cover - needs Coin
    """A Coin separator drawing *faces* as flat filled polygons, or None."""
    from pivy import coin

    points, indices = [], []
    for face in faces:
        # BUG-2404: a deflection relative to the face (a fixed 0.05 mm meshes a large curved section very finely)
        vertices, triangles = face.tessellate(max(0.05, 1e-3 * face.BoundBox.DiagonalLength))
        base = len(points)
        points.extend((v.x, v.y, v.z) for v in vertices)
        for a, b, c in triangles:
            indices.extend((base + a, base + b, base + c, -1))
    if not indices:
        return None
    node = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor.setValue(*rgb)
    material.emissiveColor.setValue(*(0.25 * c for c in rgb))
    node.addChild(material)
    shape_hints = coin.SoShapeHints()
    shape_hints.vertexOrdering = coin.SoShapeHints.UNKNOWN_ORDERING
    shape_hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
    node.addChild(shape_hints)
    coords = coin.SoCoordinate3()
    coords.point.setValues(0, len(points), points)
    node.addChild(coords)
    mesh = coin.SoIndexedFaceSet()
    mesh.coordIndex.setValues(0, len(indices), indices)
    node.addChild(mesh)
    node.setName("FoamCADSectionCap")
    return node


__all__ = ["cap_colour", "cap_faces", "cap_node"]
