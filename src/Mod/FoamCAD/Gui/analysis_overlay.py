# SPDX-License-Identifier: LGPL-2.1-or-later
"""Viewport colour overlays for the analysis and compare tools (FT-17, FT-18, CF-10). A view effect only.

Shares its technique with the curvature map (`curvature_map`): a copy of Part's own triangles
(a chosen subset of faces) put right after the face set, coloured per vertex, drawn at the same
depth and pulled slightly towards the eye so it never hides behind the surface it paints. Nothing in
the document changes; picking still reaches the body underneath (every node is unpickable); removing
an overlay restores the scene exactly.

One overlay per (document, channel): ``draft`` (draft/undercut analysis), ``compare`` (part
compare) and ``revision`` (revision compare). Showing a channel again replaces it.

* ``paint_faces(obj, {face index: (r, g, b)})`` paints only the listed faces; the rest of the
  body keeps its own look.
* ``add_edges(obj, [Edge...], rgb)`` draws shape edges (the parting line) on top of the object.
* ``add_boxes(boxes, rgb)`` draws dashed world boxes in the scene (ghosts of removed or moved bodies).
"""

from __future__ import annotations

try:
    from . import curvature_map as _cm
except ImportError:  # pragma: no cover - FoamCAD flat import path
    import curvature_map as _cm  # type: ignore[no-redef]

try:
    from . import face_hide as _fh
    from . import doc_scoped as _ds
    from . import follow_model
except ImportError:  # pragma: no cover - FoamCAD flat import path
    import face_hide as _fh  # type: ignore[no-redef]
    import doc_scoped as _ds  # type: ignore[no-redef]
    import follow_model  # type: ignore[no-redef]

#: Parting-line colour: magenta stands off every class colour (the curvature comb uses it too).
PARTING_COLOUR = (0.85, 0.0, 0.85)
GHOST_REMOVED = (0.9, 0.1, 0.1)
GHOST_MOVED = (0.95, 0.65, 0.1)

def _dropped(key, overlay):
    """The document closed or was replaced (BUG-2576): take the overlay out of the scene."""
    _fh.unwatch_mesh(("analysis_overlay",) + key)
    follow_model.unwatch(("analysis_overlay",) + key)
    overlay.remove()


#: (document name, channel) -> its overlay; dropped when the document closes (BUG-2576).
_ACTIVE = _ds.KeyedStore(_dropped)


def _coin():
    from pivy import coin  # noqa: PLC0415

    return coin


def _unpickable(coin):
    style = coin.SoPickStyle()
    style.style = coin.SoPickStyle.UNPICKABLE
    return style


class Overlay:
    """The nodes one analysis put into the scene; `remove` takes them all out."""

    def __init__(self):
        self._nodes = []  # (parent, node)
        self.painted = {}  # object name -> {face index: rgb}
        self._painted_nodes = {}  # object name -> [(parent, node)] of its paint_faces nodes
        self._face_counts = {}  # object name -> faces of the mesh the paint was made for
        self._styles = []  # (view provider root, its selectionStyle before the paint)

    # ------------------------------------------------------------ faces
    def paint_faces(self, obj, colours) -> bool:
        """Paint the listed faces of *obj*; False when the object has no face set to copy."""
        coin = _coin()
        root = getattr(getattr(obj, "ViewObject", None), "RootNode", None)
        if root is None or not colours:
            return False
        parent, face_set, coords = _cm._face_site(root)
        if parent is None or coords is None:
            return False
        count = coords.point.getNum()
        index = list(face_set.coordIndex.getValues())
        parts = list(face_set.partIndex.getValues())
        by_vertex = _cm.face_vertices(face_set)
        shades = [coin.SbColor(0.75, 0.75, 0.75)] * count
        keep, triangle = [], 0
        for face, tris in enumerate(parts, 1):
            start, triangle = triangle, triangle + tris
            rgb = colours.get(face)
            if rgb is None:
                continue
            for t in range(start, triangle):
                keep.extend(index[4 * t:4 * t + 4])
            for k in by_vertex.get(face, ()):
                shades[k] = coin.SbColor(*rgb)
        if not keep:
            return False
        node = coin.SoSeparator()
        node.setName("FoamCADAnalysisOverlay")
        depth = coin.SoDepthBuffer()
        depth.function = coin.SoDepthBuffer.LEQUAL
        offset = coin.SoPolygonOffset()
        offset.factor = -1.0
        offset.units = -1.0
        offset.styles = coin.SoPolygonOffset.FILLED
        offset.on = True
        material = coin.SoMaterial()
        material.diffuseColor.setValues(0, count, shades)
        material.transparency = 0.0
        binding = coin.SoMaterialBinding()
        binding.value = coin.SoMaterialBinding.PER_VERTEX_INDEXED
        faces = coin.SoIndexedFaceSet()
        faces.coordIndex.setValues(0, len(keep), keep)
        for child in (_unpickable(coin), depth, offset, material, binding, faces):
            node.addChild(child)
        parent.insertChild(node, parent.findChild(face_set) + 1)
        self._box_selection(root)
        _ds.hold(parent)  # BUG-2576: a path node carries no reference of its own; `remove` lets go
        self._nodes.append((parent, node))
        self._painted_nodes.setdefault(obj.Name, []).append((parent, node))
        self._face_counts[obj.Name] = len(parts)
        self.painted[obj.Name] = dict(colours)
        return True

    def mesh_rebuilt(self, obj) -> bool:
        """The view provider swapped in a new mesh for *obj* (PLAN-019 P4): paint it again.

        The paint is a copy of the old mesh's triangles and per-vertex colours, so it is wrong for the new one. It
        is made again when the faces are the same ones; a body whose face count changed is no longer what the
        analysis was run on, so its paint is dropped.
        """
        colours = self.painted.get(obj.Name)
        if colours is None or _fh.mesh_stale(getattr(obj, "ViewObject", None)):
            return False
        for parent, node in self._painted_nodes.pop(obj.Name, []):
            at = parent.findChild(node)
            if at >= 0:
                parent.removeChild(at)
            if (parent, node) in self._nodes:
                self._nodes.remove((parent, node))
                _ds.release(parent)
        count = self._face_counts.pop(obj.Name, None)
        self.painted.pop(obj.Name, None)
        root = getattr(getattr(obj, "ViewObject", None), "RootNode", None)
        _parent, face_set, _coords = _cm._face_site(root) if root is not None else (None, None, None)
        if face_set is None or face_set.partIndex.getNum() != count:
            return False
        return self.paint_faces(obj, colours)

    # ------------------------------------------------------------ lines
    def add_edges(self, obj, edges, rgb=PARTING_COLOUR, width=3.0) -> bool:
        """Draw *edges* (shapes at identity placement, in the object's own coordinates) on top of *obj*."""
        coin = _coin()
        root = getattr(getattr(obj, "ViewObject", None), "RootNode", None)
        if root is None or not edges:
            return False
        points, counts = [], []
        for edge in edges:
            try:
                row = edge.discretize(Deflection=0.05)
            except Exception:  # noqa: BLE001 - a degenerate edge has no curve
                continue
            points.extend(row)
            counts.append(len(row))
        if not counts:
            return False
        self._lines(root, points, counts, rgb, width)
        return True

    def _lines(self, root, points, counts, rgb, width, dashed=False):
        coin = _coin()
        node = coin.SoAnnotation()
        node.setName("FoamCADAnalysisLines")
        light = coin.SoLightModel()
        light.model = coin.SoLightModel.BASE_COLOR
        colour = coin.SoBaseColor()
        colour.rgb = coin.SbColor(*rgb)
        line = coin.SoDrawStyle()
        line.lineWidth = width
        if dashed:
            line.linePattern = 0xF0F0
        binding = coin.SoMaterialBinding()
        binding.value = coin.SoMaterialBinding.OVERALL
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), [coin.SbVec3f(p.x, p.y, p.z) for p in points])
        lines = coin.SoLineSet()
        lines.numVertices.setValues(0, len(counts), counts)
        for child in (_unpickable(coin), light, colour, line, binding, coords, lines):
            node.addChild(child)
        root.addChild(node)
        self._nodes.append((_ds.hold(root), node))

    def add_boxes(self, document_name, boxes, rgb=GHOST_REMOVED) -> bool:
        """Dashed world boxes ([xmin, ymin, zmin, xmax, ymax, zmax]) in the document's active view."""
        import FoamGui  # noqa: PLC0415

        gui = FoamGui.getDocument(document_name)
        view = getattr(gui, "ActiveView", None) if gui is not None else None
        if view is None or not hasattr(view, "getSceneGraph") or not boxes:
            return False
        import FoamApp  # noqa: PLC0415

        V = FoamApp.Vector
        points, counts = [], []
        for x0, y0, z0, x1, y1, z1 in boxes:
            c = [V(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
            # bottom ring, top ring, four risers
            for ring in ((0, 1, 3, 2, 0), (4, 5, 7, 6, 4), (0, 4), (1, 5), (3, 7), (2, 6)):
                points.extend(c[i] for i in ring)
                counts.append(len(ring))
        self._lines(view.getSceneGraph(), points, counts, rgb, 2.0, dashed=True)
        return True

    def add_segment(self, document_name, start, end, rgb=GHOST_MOVED, width=2.0) -> bool:
        """BUG-2480: one dashed world line (a tool's axis) in the document's active view, unpickable."""
        import FoamGui  # noqa: PLC0415

        gui = FoamGui.getDocument(document_name)
        view = getattr(gui, "ActiveView", None) if gui is not None else None
        if view is None or not hasattr(view, "getSceneGraph"):
            return False
        self._lines(view.getSceneGraph(), [start, end], [2], rgb, width, dashed=True)
        return True

    # ------------------------------------------------------------ lifetime
    def _box_selection(self, root):
        """M7 D-B043-2: a painted body still selected (a tool's picks stay in the view) is highlighted by its box,
        not by colouring every face over the analysis colours. The scene node's own style is set, not the view
        object's SelectionStyle property, so the document is not modified; `remove` puts it back."""
        from .scene_fx.nodes import field_text, node_address  # noqa: PLC0415

        field = root.getField("selectionStyle") if hasattr(root, "getField") else None
        if field is None or any(node_address(r) == node_address(root) for r, _old in self._styles):
            return
        old = field_text(root, "selectionStyle")
        field.set("Box")
        self._styles.append((root, old))  # F-13-6: the root, which this reference keeps, not its field

    def remove(self):
        for root, old in self._styles:
            root.getField("selectionStyle").set(old)
        self._styles = []
        for parent, node in self._nodes:
            at = parent.findChild(node)
            if at >= 0:
                parent.removeChild(at)
            _ds.release(parent)
        self._nodes = []
        self.painted = {}
        self._painted_nodes = {}
        self._face_counts = {}

    @property
    def empty(self) -> bool:
        return not self._nodes


def start(document_name: str, channel: str) -> Overlay:
    """A fresh overlay for (document, channel); the previous one is removed first."""
    clear(document_name, channel)
    overlay = Overlay()
    _ACTIVE[(document_name, channel)] = overlay
    _fh.watch_mesh_objects(("analysis_overlay", document_name, channel), document_name, overlay.mesh_rebuilt)
    return overlay


def kept(document_name: str, channel: str):
    return _ACTIVE.get((document_name, channel))


def clear(document_name: str, channel: str | None = None) -> bool:
    """Remove one channel's overlay (or every channel of the document); True when anything was shown."""
    keys = [k for k in _ACTIVE.keys() if k[0] == document_name and (channel is None or k[1] == channel)]
    for key in keys:
        _fh.unwatch_mesh(("analysis_overlay",) + key)
        _ACTIVE.pop(key).remove()
    for key in [(document_name, channel)] if channel else keys:  # also a repeat that has not drawn yet
        follow_model.unwatch(("analysis_overlay",) + key)
    return bool(keys)


def follow(document_name, channel, title, objects, again=None, since=None) -> None:
    """F-10-14: the drawing of this channel shows values of *objects*; `follow_model.follow`."""
    names = [obj.Name for obj in objects if obj is not None]
    follow_model.follow(("analysis_overlay", document_name, channel), title, document_name, names,
                        lambda: clear(document_name, channel), again, since)


# ---------------------------------------------------------------- views of results


def face_index(ref: str) -> int:
    """1-based index of 'FaceN'."""
    return int(str(ref)[4:])


def show_draft(document, obj, payload, parting=True, hidden_classes=()) -> Overlay:
    """Colour *obj*'s faces by the draft-analysis class; magenta parting edges on top."""
    from foamcad.cad import analysis_math as am  # noqa: PLC0415

    overlay = start(document.Name, "draft")
    colours = {face_index(row["face"]): am.DRAFT_COLOURS[row["class"]]
               for row in payload["faces"] if row["class"] not in hidden_classes}
    overlay.paint_faces(obj, colours)
    if parting and payload.get("parting_edges"):
        shape = _cm._local_shape(obj)
        edges = [shape.Edges[int(p["edge"][4:]) - 1] for p in payload["parting_edges"]]
        overlay.add_edges(obj, edges)
    return overlay


#: Part compare: face status -> colour (unchanged faces are left unpainted).
COMPARE_COLOURS = {"added": (0.15, 0.70, 0.30), "removed": (0.90, 0.15, 0.15), "changed": (0.95, 0.75, 0.10)}


def show_compare(document, target, reference, payload) -> Overlay:
    """Paint the target's added/changed faces and the reference's removed/changed faces."""
    overlay = start(document.Name, "compare")
    for obj, rows in ((target, payload["target_faces"]), (reference, payload["reference_faces"])):
        colours = {face_index(r["face"]): COMPARE_COLOURS[r["status"]]
                   for r in rows if r["status"] in COMPARE_COLOURS}
        overlay.paint_faces(obj, colours)
    return overlay


#: Revision compare: body status -> colour.
REVISION_COLOURS = {"added": COMPARE_COLOURS["added"], "changed": COMPARE_COLOURS["changed"]}


def _box(entry):
    box = (entry or {}).get("bbox")
    return list(box) if box and len(box) == 6 else None


def show_revision(document, inventory, face_diff=None) -> tuple[Overlay, dict]:
    """Colour the current bodies named in a revision diff's `body_inventory` block.

    Added bodies green, changed bodies amber. A body with a `face_diff` row (BUG-963: a changed
    body, or an added feature diffed against the body it was made from) whose face count still
    matches is coloured per face: changed faces amber, new surface green, unchanged faces grey.
    A body that was removed has no
    shape in the document, so its recorded bounding box is drawn as a dashed red ghost; a changed
    body's *previous* box is drawn as a dashed amber ghost. Returns (overlay, counts).
    """
    overlay = start(document.Name, "revision")
    counts = {"added": 0, "changed": 0, "removed": 0, "ghosts": 0, "per_face": 0}
    ghosts_removed, ghosts_moved = [], []
    for status in ("added", "changed"):
        names = list((inventory.get("added") or {}) if status == "added"
                     else [c["name"] for c in inventory.get("changed") or []])
        for name in names:
            obj = document.getObject(name)
            faces = getattr(getattr(obj, "Shape", None), "Faces", None) if obj is not None else None
            colours = {i: REVISION_COLOURS[status] for i in range(1, len(faces or ()) + 1)}
            row = (face_diff or {}).get(name)
            per_face = bool(faces and row and row.get("face_count") == len(faces))
            if per_face:
                colours = {i: REVISION_COLOURS.get(s, (0.75, 0.75, 0.75))
                           for i, s in enumerate(row["faces"], 1)}
            if faces and overlay.paint_faces(obj, colours):
                counts[status] += 1
                counts["per_face"] += int(per_face)
    for change in inventory.get("changed") or []:
        before = _box(change.get("before"))
        if before is not None and _box(change.get("after")) != before:
            ghosts_moved.append(before)
    for entry in (inventory.get("removed") or {}).values():
        box = _box(entry)
        if box is not None:
            ghosts_removed.append(box)
    counts["removed"] = len(inventory.get("removed") or {})
    if ghosts_removed:
        overlay.add_boxes(document.Name, ghosts_removed, GHOST_REMOVED)
    if ghosts_moved:
        overlay.add_boxes(document.Name, ghosts_moved, GHOST_MOVED)
    counts["ghosts"] = len(ghosts_removed) + len(ghosts_moved)
    follow(document.Name, "revision", "Revision Comparison", [document.getObject(name) for name in overlay.painted])
    return overlay, counts
