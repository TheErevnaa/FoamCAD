# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (textured copy of the faces, modified for FoamCAD)
"""Textures in the 3D view (PLAN-028 A4): the picture ``CAD.APPEARANCE.SET`` stored on a body, drawn on it.

The body's own face node sends no texture coordinates, so a textured copy of its faces is drawn over them: a node
added to the body's view provider, built from the very same triangles (identical vertices give identical depth, so
the copy covers the faces exactly and the edges stay on top). The coordinates are a box projection in real
millimetres (``foamcad.scene.textures.box_projection``). The copy cannot be picked: selection goes to the real
faces, and the selected / preselected faces are drawn over the picture in the selection colours.

Nothing heavy runs on the GUI thread: it copies the mesh fields (a memory copy) and hands them to a worker
(`offthread`), which reads them, projects the triangles and fills new nodes; the picture is decoded and scaled
by a worker too. The GUI thread only swaps the finished nodes in.

Textures show as soon as a document is open (``install`` is called when FoamCAD starts, from InitGui), and follow
undo/redo, mesh rebuilds (PLAN-019 background meshing) and the display mode.
"""

from __future__ import annotations

import os
import time

import FoamApp

from foamcad.scene import model as m
from foamcad.scene import textures as tx

from . import offthread

NODE_NAME = "FoamCADTexture"
SHADED_MODES = ("Flat Lines", "Shaded")
DELAY_MS = 80
MAX_IMAGE = 1024  # pixels: a larger picture is scaled down by the worker before it reaches Coin
_WATCH_KEY = "foamcad-texture"

_pending: set = set()
_textured_docs: set = set()
_loaded: dict = {}       # (document, object) -> stamp of the picture asked for
_decoded: dict = {}      # (document, object) -> stamp of the picture in the node
_face_ranges: dict = {}  # (document, object) -> (signature, first triangle of each face + total)
_preview: dict = {}      # (document, object) -> (image path or "", tile mm, rotation deg): the Appearance form's
_mode_sensors: dict = {}
_preselected = [None]
_state = {"bridge": None, "timer": None, "app": None, "selection": None, "watching": False}


def coin():
    from pivy import coin as _coin  # noqa: PLC0415 - GUI only

    return _coin


# ------------------------------------------------------------------ what to show
def _source(obj):
    """The object whose view provider draws ``obj``'s faces: a PartDesign Body draws through its Tip."""
    for _ in range(8):
        tip = getattr(obj, "Tip", None)
        if tip is None or not hasattr(tip, "ViewObject"):
            break
        obj = tip
    return obj


def _number(value, default):
    try:
        return float(getattr(value, "Value", value))
    except (TypeError, ValueError):
        return default


def wanted(obj):
    """(image path, tile mm, rotation deg) to show on ``obj``, or None: the form's preview first, then the model."""
    key = (obj.Document.Name, obj.Name)
    if key in _preview:
        path, scale, rotation = _preview[key]
        return (path, scale, rotation) if path else None
    if not tx.has_texture(obj):
        return None
    path = str(getattr(obj, m.TEXTURE_IMAGE, "") or "")
    if not path:
        return None
    return (path, max(_number(getattr(obj, m.TEXTURE_SCALE, 50.0), 50.0), 1e-6),
            _number(getattr(obj, m.TEXTURE_ROTATION, 0.0), 0.0))


def preview(obj, image_path, scale, rotation) -> None:
    """Show ``image_path`` (``""``: no texture) on ``obj`` without changing the model; `end_preview` takes it back."""
    _preview[(obj.Document.Name, obj.Name)] = (str(image_path or ""), max(float(scale), 1e-6), float(rotation))
    schedule(obj.Document, now=True)


def end_preview(objects) -> None:
    docs = set()
    for obj in objects:
        try:
            _preview.pop((obj.Document.Name, obj.Name), None)
            docs.add(obj.Document)
        except Exception:  # noqa: BLE001 - deleted meanwhile
            pass
    for doc in docs:
        schedule(doc, now=True)


# ------------------------------------------------------------------ the scene graph
def _find_type(root, type_name):
    """The first node of ``type_name`` under ``root``, the textured copy left out."""
    c = coin()
    node_type = c.SoType.fromName(type_name)
    if node_type.isBad():
        return None
    for i in range(root.getNumChildren()):
        child = root.getChild(i)
        if child.getName().getString() == NODE_NAME:
            continue
        search = c.SoSearchAction()
        search.setType(node_type)
        search.setInterest(c.SoSearchAction.FIRST)
        search.setSearchingAll(True)
        search.apply(child)
        path = search.getPath()
        if path is not None:
            return path.getTail()
    return None


def _same(a, b) -> bool:
    """Two pivy wrappers of the same Coin node (a wrapper is made per access, so ``is`` never holds)."""
    try:
        return a is not None and b is not None and int(a.this) == int(b.this)
    except Exception:  # noqa: BLE001 - not a SWIG wrapper
        return a is b


def _child(group, name):
    for i in range(group.getNumChildren()):
        child = group.getChild(i)
        if child.getName().getString() == name:
            return child
    return None


def _part(root, suffix):
    c = coin()
    search = c.SoSearchAction()
    search.setName(c.SbName(NODE_NAME + suffix))
    search.setInterest(c.SoSearchAction.FIRST)
    search.setSearchingAll(True)
    search.apply(root)
    path = search.getPath()
    return path.getTail() if path is not None else None


def _face_nodes(root):
    """(coordinates, normals, face set) the view provider draws its faces from, or None."""
    faces = _find_type(root, "SoBrepFaceSet")
    coords = _find_type(root, "SoCoordinate3")
    if faces is None or coords is None:
        return None
    return coords, _find_type(root, "SoNormal"), faces


def _named(node, suffix):
    node.setName(NODE_NAME + suffix)
    return node


def _build():
    c = coin()
    root = _named(c.SoSeparator(), "")
    root.addChild(_named(c.SoInfo(), "Info"))
    switch = _named(c.SoSwitch(), "Switch")
    switch.whichChild = c.SO_SWITCH_NONE  # shown once the geometry and the picture have arrived
    root.addChild(switch)
    body = c.SoSeparator()
    switch.addChild(body)
    pick = c.SoPickStyle()
    pick.style = c.SoPickStyle.UNPICKABLE  # selection goes to the real faces
    body.addChild(pick)
    offset = _named(c.SoPolygonOffset(), "Offset")
    offset.factor, offset.units = -1.0, -1.0  # pulls the copy forward ("Shaded"; see _show)
    body.addChild(offset)
    hints = c.SoShapeHints()
    hints.vertexOrdering = c.SoShapeHints.COUNTERCLOCKWISE
    hints.shapeType = c.SoShapeHints.UNKNOWN_SHAPE_TYPE  # lit on both sides
    body.addChild(hints)
    style = c.SoDrawStyle()
    style.style = c.SoDrawStyle.FILLED
    body.addChild(style)
    material = _named(c.SoMaterial(), "Material")
    material.diffuseColor = (1, 1, 1)  # the picture gives the colour
    material.ambientColor = (0.25, 0.25, 0.25)
    material.specularColor = (0.08, 0.08, 0.08)
    body.addChild(material)
    binding = c.SoMaterialBinding()
    binding.value = c.SoMaterialBinding.OVERALL
    body.addChild(binding)
    body.addChild(_named(c.SoCoordinate3(), "Points"))
    body.addChild(_named(c.SoNormal(), "Normals"))
    normal_binding = c.SoNormalBinding()
    normal_binding.value = c.SoNormalBinding.PER_VERTEX
    body.addChild(normal_binding)
    textured = c.SoSeparator()
    body.addChild(textured)
    textured.addChild(_named(c.SoTexture2Transform(), "Transform"))
    texture = _named(c.SoTexture2(), "Image")
    texture.model = c.SoTexture2.MODULATE
    textured.addChild(texture)
    textured.addChild(_named(c.SoTextureCoordinate2(), "UV"))
    uv_binding = c.SoTextureCoordinateBinding()
    uv_binding.value = c.SoTextureCoordinateBinding.PER_VERTEX
    textured.addChild(uv_binding)
    textured.addChild(_named(c.SoFaceSet(), "Faces"))
    # Selected and preselected faces over the picture, in the selection colours: runs of the same triangles.
    for suffix in ("Selected", "Preselected"):  # the hovered face is drawn last
        highlight = c.SoSeparator()
        unlit = c.SoLightModel()  # BUG-4642: the selection colour exactly, whatever the lights are (owner)
        unlit.model = c.SoLightModel.BASE_COLOR
        highlight.addChild(unlit)
        highlight.addChild(_named(c.SoMaterial(), suffix + "Color"))
        highlight.addChild(_named(c.SoGroup(), suffix))
        body.addChild(highlight)
    return root


def _still_on(obj, root) -> bool:
    """Whether ``obj`` still shows the copy ``root``; False once it, its texture's owner or its document was deleted
    while a worker ran (BUG-5119)."""
    try:
        _owner_of(obj).Name
        return _same(_part(obj.ViewObject.RootNode, ""), root)
    except (AttributeError, ReferenceError, RuntimeError):
        return False


def _signature(nodes) -> str:
    coords, normals, faces = nodes
    return "%d|%d|%d" % (coords.getNodeId(), faces.getNodeId(), normals.getNodeId() if normals is not None else 0)


def _geometry_job(obj, root, nodes, signature) -> None:
    """Copy the mesh fields (GUI thread, a memory copy); project and fill new nodes on a worker."""
    c = coin()
    coords, normals, faces = nodes
    points = c.SoMFVec3f()
    points.copyFrom(coords.point)
    index = c.SoMFInt32()
    index.copyFrom(faces.coordIndex)
    vectors = None
    if normals is not None and normals.vector.getNum() == coords.point.getNum():
        vectors = c.SoMFVec3f()
        vectors.copyFrom(normals.vector)
    parts = c.SoMFInt32()
    field = faces.getField("partIndex")
    if field is not None:
        parts.copyFrom(c.cast(field, "SoMFInt32"))
    targets = (_named(c.SoCoordinate3(), "Points"), _named(c.SoNormal(), "Normals"),
               _named(c.SoTextureCoordinate2(), "UV"), _named(c.SoFaceSet(), "Faces"))
    for node in targets:
        node.ref()  # held until the GUI thread puts them in the graph (or drops the job)
    key = ("geometry", obj.Document.Name, obj.Name)
    label = obj.Label

    def work():
        pts = [p.getValue() for p in points.getValues(0)]
        normal_list = [n.getValue() for n in vectors.getValues(0)] if vectors is not None else None
        out_points, out_normals, out_uv, count = tx.box_projection(pts, index.getValues(0), normal_list,
                                                                    pause=lambda: time.sleep(0.001))
        # (a real sleep: sleep(0) gives the GIL back before the waiting GUI thread wakes, so it still waited 5 ms)
        point_node, normal_node, uv_node, face_node = targets
        if count:
            point_node.point.setValues(0, len(out_points), out_points)
            normal_node.vector.setValues(0, len(out_normals), out_normals)
            uv_node.point.setValues(0, len(out_uv), out_uv)
            face_node.numVertices.setValues(0, count, [3] * count)
        starts = [0]
        for number in parts.getValues(0):
            starts.append(starts[-1] + number)
        return starts

    def done(starts):
        try:
            if not _still_on(obj, root):
                return
            for node in targets:
                old = _part(root, node.getName().getString()[len(NODE_NAME):])
                parent = _parent(root, old)
                if parent is not None:
                    parent.replaceChild(old, node)
            _child(root, NODE_NAME + "Info").string = signature
            _face_ranges[(obj.Document.Name, obj.Name)] = (signature, starts)
            _show(obj, root)
            refresh_selection(obj.Document)
        finally:
            for node in targets:
                node.unref()

    def failed(error):
        for node in targets:
            node.unref()
        FoamApp.Console.PrintWarning("[FoamCAD] texture on %s could not be laid: %s\n" % (label, error))

    offthread.submit(key, work, done, failed)


def _parent(root, node):
    if node is None:
        return None
    c = coin()
    search = c.SoSearchAction()
    search.setNode(node)
    search.setInterest(c.SoSearchAction.FIRST)
    search.setSearchingAll(True)
    search.apply(root)
    path = search.getPath()
    return path.getNodeFromTail(1) if path is not None and path.getLength() > 1 else None


def decode_image(path: str, limit: int = MAX_IMAGE):
    """(width, height, RGBA bytes bottom row first) of the picture at ``path``, at most ``limit`` pixels a side.

    Runs on a worker thread (QImage is reentrant); None if Qt cannot read it."""
    try:
        from PySide6 import QtCore, QtGui
    except ImportError:  # pragma: no cover
        from PySide import QtCore, QtGui  # type: ignore[no-redef]
    image = QtGui.QImage(path)
    if image.isNull():
        return None
    if max(image.width(), image.height()) > limit:
        image = image.scaled(limit, limit, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    image = image.convertToFormat(QtGui.QImage.Format_RGBA8888).mirrored(False, True)  # GL rows start at the bottom
    width, height = image.width(), image.height()
    stride = image.bytesPerLine()
    data = bytes(image.constBits())[:stride * height]
    if stride != width * 4:
        data = b"".join(data[r * stride:r * stride + width * 4] for r in range(height))
    return width, height, data


def _stamp(path):
    try:
        st = os.stat(path)
        return path, st.st_size, st.st_mtime_ns
    except OSError:
        return path, 0, 0


def gallery_of(owner, path):
    """PLAN-028 PI: the gallery picture shown on ``owner``, or None. The model's texture first: the document's copy
    keeps the file name of the first picture it held and is rewritten on each change, so its name says nothing
    then. Only the Appearance form's preview file (no model texture behind it) is told by its name."""
    if (owner.Document.Name, owner.Name) not in _preview and tx.has_texture(owner):
        return tx.gallery_name(tx.source_name(owner))
    base = os.path.basename(str(path or ""))
    if base.startswith(tx.GALLERY_PREFIX):
        return tx.gallery_name(base[len(tx.GALLERY_PREFIX):].rsplit(".", 1)[0])
    return None


def _sheen(root, gallery) -> None:
    """The material's specular colour and shininess from the gallery picture's roughness (Coin shades with one
    shininess a material: the roughness map's mean stands for it; a user picture keeps the plain look)."""
    material = _part(root, "Material")
    if gallery is None:
        material.specularColor, material.shininess = (0.08, 0.08, 0.08), 0.2
        return
    gloss = 1.0 - tx.gallery_roughness(gallery)
    level = 0.08 + 0.5 * gloss * gloss
    material.specularColor = (level, level, level)
    material.shininess = max(0.05, gloss)


def _image_job(obj, root, path, gallery=None) -> None:
    key = (obj.Document.Name, obj.Name)
    stamp = _stamp(path) + (gallery,)
    if _loaded.get(key) == stamp:
        return
    _loaded[key] = stamp

    # PLAN-028 PI: no SoBumpMap -- it drew the normal map as the colour on the reference machine; the gallery
    # pictures carry their relief baked in (texture_gen._relief), the roughness sets the sheen.
    def done(decoded):
        if not _still_on(obj, root):
            return
        _sheen(root, gallery)
        image = _part(root, "Image")
        if decoded is None:
            FoamApp.Console.PrintWarning("[FoamCAD] the picture %s could not be read\n" % path)
            image.image.setValue(coin().SbVec2s(0, 0), 4, b"")
        else:
            width, height, data = decoded
            image.image.setValue(coin().SbVec2s(width, height), 4, data)
        _decoded[key] = stamp
        _show(obj, root)

    offthread.submit(("image",) + key, lambda: decode_image(path), done)


def _ready(obj, root) -> bool:
    signature = _child(root, NODE_NAME + "Info").string.getValue().getString()
    key = (obj.Document.Name, obj.Name)
    return bool(signature) and _face_ranges.get(key, ("",))[0] == signature and key in _decoded


def _show(obj, root) -> None:
    """Tile, rotation, depth and the switch: cheap, always on the GUI thread."""
    c = coin()
    vobj = obj.ViewObject
    look = wanted(_owner_of(obj))
    if look is None:
        return
    _path, scale, rotation = look
    transform = _part(root, "Transform")
    if abs(transform.scaleFactor.getValue()[0] - 1.0 / scale) > 1e-12:
        transform.scaleFactor = (1.0 / scale, 1.0 / scale)
    angle = rotation * 0.017453292519943295
    if abs(transform.rotation.getValue() - angle) > 1e-9:
        transform.rotation = angle
    _watch_mode(obj, vobj)
    mode = str(getattr(vobj, "DisplayMode", "Flat Lines"))
    # The copy is drawn after the body's faces and the view's depth test is GL_LESS, so at the faces' own depth it
    # never shows (lane R). "Flat Lines" pushes the faces back (SoPolygonOffset 1, 1) to let the edges through: the
    # copy keeps the true depth, in front of the faces and level with the edges, which are drawn first and keep
    # their pixels. "Shaded" draws the faces at the true depth: the copy is pulled forward by the same offset.
    offset = _part(root, "Offset")
    if bool(offset.on.getValue()) != (mode != "Flat Lines"):
        offset.on = mode != "Flat Lines"
    nodes = _face_nodes(vobj.RootNode)
    current = nodes is not None and _child(root, NODE_NAME + "Info").string.getValue().getString() == _signature(nodes)
    show = bool(vobj.Visibility) and mode in SHADED_MODES and current and _ready(obj, root)
    switch = _child(root, NODE_NAME + "Switch")
    wanted_child = c.SO_SWITCH_ALL if show else c.SO_SWITCH_NONE
    if switch.whichChild.getValue() != wanted_child:
        switch.whichChild = wanted_child


_OWNERS: dict = {}  # (document, drawing object) -> the object that holds the texture


def _owner_of(source):
    key = (source.Document.Name, source.Name)
    owner = _OWNERS.get(key)
    return owner if owner is not None else source


def _update(source, owner) -> None:
    """Make the copy on ``source``'s view provider show ``owner``'s texture (geometry and picture by workers)."""
    vobj = source.ViewObject
    vp_root = vobj.RootNode
    nodes = _face_nodes(vp_root)
    root = _child(vp_root, NODE_NAME)
    if nodes is None:
        if root is not None:
            vp_root.removeChild(root)
        return
    if root is None:
        root = _build()
        vp_root.addChild(root)
    _OWNERS[(source.Document.Name, source.Name)] = owner
    signature = _signature(nodes)
    info = _child(root, NODE_NAME + "Info")
    if info.string.getValue().getString() != signature and not _geometry_pending(source, signature):
        _PENDING_GEOMETRY[(source.Document.Name, source.Name)] = signature
        _geometry_job(source, root, nodes, signature)
    path = wanted(owner)[0]
    _image_job(source, root, path, gallery_of(owner, path))
    _show(source, root)


_PENDING_GEOMETRY: dict = {}


def _geometry_pending(source, signature) -> bool:
    return _PENDING_GEOMETRY.get((source.Document.Name, source.Name)) == signature


def _remove(obj) -> None:
    try:
        vp_root = obj.ViewObject.RootNode
    except Exception:  # noqa: BLE001 - no view provider
        return
    stale = _child(vp_root, NODE_NAME)
    if stale is not None:
        vp_root.removeChild(stale)
    key = (obj.Document.Name, obj.Name)
    for table in (_loaded, _decoded, _face_ranges, _OWNERS, _PENDING_GEOMETRY):
        table.pop(key, None)
    _forget_mode(obj)


def sync_document(doc) -> None:
    """Bring the textured copies of ``doc`` in line with its texture properties (and any preview)."""
    try:
        objects = list(doc.Objects)
    except ReferenceError:
        return
    shown = {}
    for obj in objects:
        try:
            if wanted(obj) is not None:
                source = _source(obj)
                shown.setdefault(source.Name, (source, obj))
        except Exception:  # noqa: BLE001 - deleted meanwhile
            continue
    if shown:
        _textured_docs.add(doc.Name)
    else:
        _textured_docs.discard(doc.Name)
    _watch_meshes()
    for obj in objects:
        if getattr(obj, "ViewObject", None) is None:
            continue
        if obj.Name in shown:
            try:
                _update(*shown[obj.Name])
            except Exception as error:  # noqa: BLE001 - one object must not stop the others
                FoamApp.Console.PrintWarning("[FoamCAD] texture on %s failed: %s\n" % (obj.Label, error))
        elif _child(obj.ViewObject.RootNode, NODE_NAME) is not None:
            _remove(obj)
    if shown:
        refresh_selection(doc)


def state(obj) -> dict:
    """What the view shows for ``obj`` (GUI checks and the MCP state)."""
    source = _source(obj)
    try:
        root = _child(source.ViewObject.RootNode, NODE_NAME)
    except Exception:  # noqa: BLE001
        root = None
    if root is None:
        return {"node": False, "shown": False, "triangles": 0}
    switch = _child(root, NODE_NAME + "Switch")
    return {"node": True, "shown": switch.whichChild.getValue() == coin().SO_SWITCH_ALL,
            "triangles": _part(root, "Faces").numVertices.getNum(),
            "scale": 1.0 / max(_part(root, "Transform").scaleFactor.getValue()[0], 1e-12)}


# ------------------------------------------------------------------ highlight
def _color(parameter, default):
    packed = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetUnsigned(parameter, default)
    return ((packed >> 24) & 255) / 255.0, ((packed >> 16) & 255) / 255.0, ((packed >> 8) & 255) / 255.0


def _show_faces(obj, suffix, subnames, color) -> None:
    """Highlight the faces ``subnames`` ('Face3', ...; '' = all) of ``obj``; None clears."""
    try:
        root = _child(obj.ViewObject.RootNode, NODE_NAME)
    except Exception:  # noqa: BLE001
        return
    if root is None:
        return
    group = _part(root, suffix)
    runs = []
    starts = _face_ranges.get((obj.Document.Name, obj.Name), ("", [0]))[1]
    total = _part(root, "Faces").numVertices.getNum()
    for sub in subnames or ():
        if sub == "":
            runs = [(0, total)]
            break
        if not sub.startswith("Face") or not sub[4:].isdigit():
            continue
        face = int(sub[4:])
        if 1 <= face < len(starts):
            first = min(starts[face - 1], total)
            count = min(starts[face], total) - first
            if count > 0:
                runs.append((first, count))
    current = [(group.getChild(i).startIndex.getValue() // 3, group.getChild(i).numVertices.getNum())
               for i in range(group.getNumChildren())]
    if current == runs:
        return
    group.removeAllChildren()
    if runs:
        material = _part(root, suffix + "Color")
        material.diffuseColor = color
        material.emissiveColor = tuple(0.35 * c for c in color)
    for first, count in runs:
        faces = coin().SoFaceSet()
        faces.startIndex = 3 * first
        faces.numVertices.setValues(0, count, [3] * count)
        group.addChild(faces)


def refresh_selection(doc) -> None:
    """Show the selected faces of the textured objects of ``doc``."""
    import FoamGui  # noqa: PLC0415

    try:
        selected = {}
        for item in FoamGui.Selection.getSelectionEx(doc.Name):
            names = list(item.SubElementNames) or [""]
            selected.setdefault(item.ObjectName, []).extend(names)
        color = _color("SelectionColor", 0x1CAD1C00)
        for key in [k for k in _face_ranges if k[0] == doc.Name]:
            obj = doc.getObject(key[1])
            if obj is not None:
                _show_faces(obj, "Selected", selected.get(obj.Name), color)
    except Exception as error:  # noqa: BLE001 - a highlight is not worth a failure
        FoamApp.Console.PrintLog("[FoamCAD] texture selection highlight skipped: %s\n" % error)


def _textured(doc_name, obj_name):
    doc = FoamApp.listDocuments().get(doc_name)
    obj = doc.getObject(obj_name) if doc is not None else None
    if obj is None or (doc_name, obj_name) not in _face_ranges:
        return None
    return obj


class _SelectionObserver:
    """Mirrors the face highlighting on the textured copies."""

    def setPreselection(self, doc, obj, sub):  # noqa: N802 - FoamCAD API
        self.removePreselection(doc, obj, sub)
        target = _textured(doc, obj) if doc in _textured_docs else None
        if target is not None:
            _show_faces(target, "Preselected", [sub], _color("HighlightColor", 0xE1E11400))
            _preselected[0] = (doc, obj)

    def removePreselection(self, doc, obj, sub):  # noqa: N802
        if _preselected[0] is not None:
            target = _textured(*_preselected[0])
            _preselected[0] = None
            if target is not None:
                _show_faces(target, "Preselected", None, None)

    def _changed(self, doc_name):
        if doc_name in _textured_docs:
            doc = FoamApp.listDocuments().get(doc_name)
            if doc is not None:
                refresh_selection(doc)

    def addSelection(self, doc, obj, sub, pos):  # noqa: N802
        self._changed(doc)

    def removeSelection(self, doc, obj, sub):  # noqa: N802
        self._changed(doc)

    def setSelection(self, doc):  # noqa: N802
        self._changed(doc)

    def clearSelection(self, doc):  # noqa: N802
        for name in ([doc] if doc else list(_textured_docs)):
            self._changed(name)


# ------------------------------------------------------------------ hooks
def _run_pending() -> None:
    names = list(_pending)
    _pending.clear()
    documents = FoamApp.listDocuments()
    for name in names:
        doc = documents.get(name)
        if doc is not None:
            sync_document(doc)


def schedule(doc, now: bool = False) -> None:
    """Sync ``doc`` shortly (many calls in a row cost one sync); safe from any thread."""
    if doc is None:
        return
    try:
        _pending.add(doc.Name)
    except ReferenceError:
        return
    if _state["bridge"] is None:
        import FoamGui  # noqa: PLC0415

        try:
            from PySide import QtCore
        except ImportError:  # pragma: no cover
            from PySide6 import QtCore  # type: ignore[no-redef]

        class Bridge(QtCore.QObject):
            wake = QtCore.Signal(int)

        bridge = Bridge(FoamGui.getMainWindow())
        timer = QtCore.QTimer(bridge)
        timer.setSingleShot(True)
        timer.timeout.connect(_run_pending)
        bridge.wake.connect(lambda delay: timer.start(delay))  # queued when told from a recompute thread
        _state["bridge"], _state["timer"] = bridge, timer
    _state["bridge"].wake.emit(0 if now else DELAY_MS)


def _watch_meshes() -> None:
    """Follow mesh swaps (PLAN-019 background meshing) only while some document shows a texture (BUG-3053)."""
    try:
        from .. import face_hide  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat import path
        import face_hide  # type: ignore[no-redef]
    want = bool(_textured_docs)
    if want == _state["watching"]:
        return
    _state["watching"] = want
    if want:
        face_hide.watch_mesh(_WATCH_KEY, lambda doc_name, _obj: schedule(FoamApp.listDocuments().get(doc_name)))
    else:
        face_hide.unwatch_mesh(_WATCH_KEY)


class _AppObserver:
    def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD API
        try:
            if prop in m.TEXTURE_FIELDS:
                schedule(obj.Document)
            elif prop in ("Shape", "Tip", "Visibility") and obj.Document.Name in _textured_docs:
                schedule(obj.Document)
        except Exception:  # noqa: BLE001 - deleted meanwhile
            pass

    def slotCreatedObject(self, obj):  # noqa: N802
        try:
            if obj.Document.Name in _textured_docs:
                schedule(obj.Document)
        except Exception:  # noqa: BLE001
            pass

    def slotUndoDocument(self, doc):  # noqa: N802
        schedule(doc)

    def slotRedoDocument(self, doc):  # noqa: N802
        schedule(doc)

    def slotCreatedDocument(self, doc):  # noqa: N802 - BUG-4050: no restore-finished slot reaches Python
        from PySide import QtCore

        from . import nodes

        name = doc.Name
        QtCore.QTimer.singleShot(0, lambda: nodes.when_read(name, schedule))

    def slotDeletedDocument(self, doc):  # noqa: N802
        try:
            _textured_docs.discard(doc.Name)
            for table in (_loaded, _decoded, _face_ranges, _OWNERS, _PENDING_GEOMETRY, _preview):
                for key in [k for k in table if k[0] == doc.Name]:
                    table.pop(key, None)
            for key in [k for k in _mode_sensors if k[0] == doc.Name]:
                _mode_sensors.pop(key)[1].detach()
            _watch_meshes()
        except Exception:  # noqa: BLE001
            pass


# No Gui document observer: its slotChangedObject runs while a view provider is still being built and gives it the
# generic Python wrapper for good (BUG-3053). The display mode is followed with a sensor on the mode switch.
def _watch_mode(source, vobj) -> None:
    key = (source.Document.Name, source.Name)
    try:
        switch = vobj.SwitchNode
    except Exception:  # noqa: BLE001
        return
    current = _mode_sensors.get(key)
    if current is not None and _same(current[0], switch):
        return
    doc_name = source.Document.Name

    def changed(*_):
        schedule(FoamApp.listDocuments().get(doc_name))

    sensor = coin().SoFieldSensor(changed, None)
    sensor.attach(switch.whichChild)
    _mode_sensors[key] = (switch, sensor, changed)


def _forget_mode(source) -> None:
    try:
        entry = _mode_sensors.pop((source.Document.Name, source.Name), None)
    except Exception:  # noqa: BLE001
        return
    if entry is not None:
        try:
            entry[1].detach()
        except Exception:  # noqa: BLE001
            pass


def install() -> None:
    """Watch the documents from start-up, so a saved texture shows on open without opening any panel."""
    if _state["app"] is not None:
        return
    import FoamGui  # noqa: PLC0415

    _state["app"] = _AppObserver()
    FoamApp.addDocumentObserver(_state["app"])
    try:
        _state["selection"] = _SelectionObserver()
        FoamGui.Selection.addObserver(_state["selection"])
    except Exception:  # noqa: BLE001
        _state["selection"] = None
    for doc in FoamApp.listDocuments().values():
        schedule(doc)
