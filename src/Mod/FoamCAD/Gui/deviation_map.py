# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deviation colour map on the checked faces (PLAN-021 A4-07). A view effect only.

`foamcad.cad.deviation_map` gives each vertex its band colour from a CAD.SURFACE.DEVIATION report; this
module draws a copy of Part's own triangles of the checked faces right after the object's face set,
coloured per vertex, as the curvature map does (`curvature_map`). It is unpickable, adds no geometry and
nothing in the document changes; `clear` restores the view exactly.
"""

from __future__ import annotations

try:
    from foamcad.cad import deviation_map as data
    from . import curvature_map as cm
    from . import doc_scoped as _ds
    from . import follow_model
except ImportError:  # pragma: no cover - flat import path
    import foamcad.cad.deviation_map as data  # type: ignore[no-redef]
    import curvature_map as cm  # type: ignore[no-redef]
    import doc_scoped as _ds  # type: ignore[no-redef]
    import follow_model  # type: ignore[no-redef]

NODE_NAME = "FoamCADDeviationMap"


def _take_out(nodes):
    for parent, node in nodes or ():
        at = parent.findChild(node)
        if at >= 0:
            parent.removeChild(at)
        _ds.release(parent)


#: Document name -> [(parent, node)] of the map on show; dropped when the document closes (BUG-2576). The parent
#: is a path node, held while the map points at it.
_SHOWN = _ds.KeyedStore(lambda _name, nodes: _take_out(nodes))


def target_of(report):
    """(object name, face offset, only face or None) from the report's ``target`` ("Obj" or "Obj.FaceN")."""
    name, _, sub = str(report.get("target") or "").partition(".")
    if sub.startswith("Face") and sub[4:].isdigit():
        return name, int(sub[4:]) - 1, int(sub[4:])
    return name, 0, None


def show(document, report) -> bool:  # pragma: no cover - GUI
    """Draw the map of *report* on its target in *document*; False when there is nothing to draw on."""
    clear(document.Name)
    name, offset, only = target_of(report)
    obj = document.getObject(name)
    root = getattr(getattr(obj, "ViewObject", None), "RootNode", None)
    if obj is None or root is None or data.evidence(report) == "not measured":
        return False
    parent, face_set, coords = cm._face_site(root)
    if parent is None or coords is None:
        return False
    placement = obj.getGlobalPlacement() if hasattr(obj, "getGlobalPlacement") else obj.Placement
    points = coords.point.getValues()
    faces = cm.face_vertices(face_set)
    if only is not None:
        faces = {only: faces.get(only, [])}
    import FoamApp  # noqa: PLC0415

    where = {f: [tuple(placement.multVec(FoamApp.Vector(*points[k]))) for k in ks] for f, ks in faces.items()}
    colours = data.vertex_colours(report, where, offset)
    if not any(f in colours for f in faces):
        return False
    node = _node(face_set, len(points), faces, colours)
    parent.insertChild(node, parent.findChild(face_set) + 1)
    _SHOWN[document.Name] = [(_ds.hold(parent), node)]
    return True


def _node(face_set, count, faces, colours):  # pragma: no cover - GUI
    from pivy import coin  # noqa: PLC0415

    per_vertex = [data.NO_VALUE] * count
    for face, ks in faces.items():
        for k, rgb in zip(ks, colours.get(face, ())):
            per_vertex[k] = rgb
    index = list(face_set.coordIndex.getValues())
    kept, triangle = [], 0
    for face, n in enumerate(face_set.partIndex.getValues(), 1):
        if face in faces:
            kept += index[4 * triangle:4 * (triangle + n)]
        triangle += n
    node = coin.SoSeparator()
    node.setName(NODE_NAME)
    style = coin.SoPickStyle()
    style.style = coin.SoPickStyle.UNPICKABLE
    depth = coin.SoDepthBuffer()
    depth.function = coin.SoDepthBuffer.LEQUAL
    offset = coin.SoPolygonOffset()  # drawn a little towards the eye, never hidden by its own surface
    offset.factor = -1.0
    offset.units = -1.0
    offset.styles = coin.SoPolygonOffset.FILLED
    material = coin.SoMaterial()
    material.diffuseColor.setValues(0, count, [coin.SbColor(*c) for c in per_vertex])
    binding = coin.SoMaterialBinding()
    binding.value = coin.SoMaterialBinding.PER_VERTEX_INDEXED
    triangles = coin.SoIndexedFaceSet()
    triangles.coordIndex.setValues(0, len(kept), kept)
    for child in (style, depth, offset, material, binding, triangles):
        node.addChild(child)
    return node


def shown(document_name: str) -> bool:
    return bool(_SHOWN.get(document_name))


def clear(document_name: str) -> bool:
    follow_model.unwatch(("deviation_map", document_name))  # also a repeat that has not drawn yet
    nodes = _SHOWN.pop(document_name, None)
    _take_out(nodes)
    return bool(nodes)
