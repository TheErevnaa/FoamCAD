# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673 (frame.large): one merged draw for a large group of lightweight occurrences.

A lightweight occurrence is an ``App::Link`` to a hidden bounding-box proxy (``foamcad.cad.assembly_scale``). Each
link is its own subgraph: about 20 Coin nodes and three shapes (faces, edges, vertices) drawn on their own. On the
2,000-link Q20 fixture the render pass costs about 40 ms, so an orbit frame missed its 33 ms bar; the triangles are
not the cost (the same boxes as one merged mesh draw in about 3 ms).

For a container (an assembly) holding at least ``MIN_LINKS`` such links, this module draws all of them as one
merged block per proxy: the proxy's own display nodes (materials, draw styles, polygon offset, shape hints) are
reused as they are, and its coordinates, normals and face/edge/vertex sets are copied once per occurrence with the
occurrence's transform applied. The scene graph of the links is untouched; two nodes are added to the container's
root, around its display-mode switch: a switch holding the merged draw (gated as in ``interaction_lod``) and a
callback. In an OpenGL render pass over the whole scene, and only then, the gate shows the merged draw and the
container's display-mode switch is turned off; the callback after it puts the switch back. Every other action
(picking, pre-selection, bounding boxes, searches, primitive counts) sees the plain scene, so picks and selection
names are the ones of the links. The other children of the container (joints, exact occurrences, nested groups)
are drawn by the merged block too, from the same nodes.

A pre-selected or selected child of the container (a link, a joint) is left out of the merged block and drawn by
its own nodes, through its own path (a delayed path of the same render pass), so its highlight is the one of the
plain scene. Each proxy's links are merged in chunks of ``CHUNK_LINKS`` and only the chunks involved are rebuilt (a
whole proxy's block cost about 30 ms per click on the 2,000-link fixture, lane-K probe 18). The plain scene is drawn
while the merged block is out of date (a link, its proxy or the container changed: rebuilt in slices once the document is
quiet, and a rebuild the next change overtakes is dropped, BUG-5024), for the one frame before a changed selection is
taken out, and while the container itself, a parent of it or more than ``MAX_OWN`` children are selected. A
proxy it cannot copy exactly (texture, transparency, an unknown node) leaves the whole container on the plain scene. The settled image is the same either way (pixel diff
in the lane-K run-5 evidence).
"""

from __future__ import annotations

import time

try:
    from . import doc_scoped as _ds
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    try:
        import doc_scoped as _ds  # type: ignore[no-redef]
    except ImportError:  # loaded by file path (unit test), with the module root on sys.path
        from Gui import doc_scoped as _ds  # type: ignore[no-redef]

PROXY_PROPERTY = "FoamCADLightweightProxy"  # foamcad.cad.assembly_scale.PROXY_PROPERTY
LINK_TYPE = "App::Link"
MIN_LINKS = 200  # visible lightweight links in one container before the merged draw is used
TICK_MS = 250
SLICE_S = 0.012  # one build slice holds the event loop for at most this long
SHAPES = ("SoBrepFaceSet", "SoBrepEdgeSet", "SoBrepPointSet")
CHUNK_LINKS = 32  # links per merged chunk: a selection change rebuilds only the chunks of the links involved
MAX_OWN = 32  # selected children drawn by their own nodes beside the merged block; more: the plain scene

_STATES = _ds.KeyedStore(lambda _key, state: state.detach())  # (document name, container name) -> MergedDraw
_CHANGES: dict = {}  # document name -> change counter (any object), for rescans
_SCANNED: dict = {}  # document name -> change counter at the last rescan
_SEEN: dict = {}  # document name -> change counter at the previous tick (quiet when unchanged)
_OBSERVERS: list = []
_TIMER = [None]


# ---------------------------------------------------------------------------------------------------- pure helpers

def used(values) -> list:
    """An index field's values; empty when it holds only Coin's default ``[-1]`` (the field is not in use)."""
    values = list(values)
    return [] if all(v == -1 for v in values) else values


def offset_indices(values, count: int, stride: int) -> list:
    """*values* repeated *count* times, copy k shifted by ``k * stride``; the -1 separators stay -1."""
    out = []
    for k in range(count):
        off = k * stride
        out.extend(v + off if v >= 0 else v for v in values)
    return out


def transform_points(points, matrices) -> list:
    """Every point under every matrix, matrix-major, as Coin does (row vector times ``SbMatrix``, then / w)."""
    import numpy

    if not len(points) or not len(matrices):
        return []
    p = numpy.hstack([numpy.asarray(points, dtype=float), numpy.ones((len(points), 1))])
    out = numpy.einsum("nj,kjl->knl", p, numpy.asarray(matrices, dtype=float))
    out = out[..., :3] / out[..., 3:4]
    return [tuple(v) for v in out.reshape(-1, 3).tolist()]


def transform_normals(normals, matrices, stride: int) -> list:
    """Every normal under every matrix's 3x3 part, normalised, matrix-major, each copy padded to *stride* (normals
    indexed by the coordinate index need one slot per point; the pad is never read)."""
    import numpy

    if not len(normals) or not len(matrices):
        return []
    n = numpy.asarray(normals, dtype=float)
    out = numpy.einsum("nj,kjl->knl", n, numpy.asarray(matrices, dtype=float)[:, :3, :3])
    length = numpy.linalg.norm(out, axis=2, keepdims=True)
    out = out / numpy.where(length > 0, length, 1.0)
    if stride > len(normals):
        pad = numpy.zeros((out.shape[0], stride - len(normals), 3))
        pad[..., 2] = 1.0
        out = numpy.concatenate([out, pad], axis=1)
    return [tuple(v) for v in out.reshape(-1, 3).tolist()]


def chunks(entries, size: int = CHUNK_LINKS) -> list:
    """*entries* in consecutive runs of at most *size*, as ``(start, run)``."""
    return [(start, entries[start:start + size]) for start in range(0, len(entries), size)]


def eligible(count: int) -> bool:
    return count >= MIN_LINKS


def coin_rows(a16) -> list:
    """A document matrix (``Matrix.A``, row-major, column vectors) as Coin's rows (row vectors): its transpose."""
    return [[a16[c * 4 + r] for c in range(4)] for r in range(4)]


def same_matrix(a, b, tol: float = 1e-5) -> bool:
    """Whether two 4x4 matrices agree to Coin's float precision (relative to their largest entry)."""
    scale = max(1.0, max(abs(v) for row in a for v in row))
    return all(abs(a[i][j] - b[i][j]) <= tol * scale for i in range(4) for j in range(4))


def involved_names(entries, container: str, tops, items, limit: int = MAX_OWN):
    """The container's children (*items*) named by pre-selection/selection *entries* ``(object, subname)``.

    None when the container itself or one of its parents (*tops*) is the selected object, when a path through the
    container ends at a child it does not know, or when more than *limit* children are named: their highlight
    needs the plain scene. Entries outside the container are ignored.
    """
    names = set()
    for obj_name, sub in entries:
        if obj_name not in tops:
            continue
        path = [obj_name] + (sub.split(".")[:-1] if sub else [])
        hit = next((p for p in path if p in items), None)
        if hit is not None:
            names.add(hit)
        elif container in path or path[-1] in tops:
            return None
    return names if len(names) <= limit else None


class Unsupported(Exception):
    """A proxy or link the merged draw cannot reproduce exactly: the container keeps the plain scene."""


class _Slow(Exception):
    """The document and the scene graph do not line up for the quick collection: read every link's nodes."""


class _Changed(Exception):
    """The model changed between two slices of a build: it starts over once the document is quiet (BUG-5024)."""


# ---------------------------------------------------------------------------------------------------- scene graph

def _addr(node) -> int:
    return int(node.this)


def _tname(node) -> str:
    return node.getTypeId().getName().getString()


class _Mirror:
    """A snapshot node with its children read once (pivy calls that return a node are slow: each one casts).

    A switch's children it does not show are not read (None): the merged copy holds an empty group there. A mirror
    that outlives the call takes a reference on each of its nodes, listed in *held*.
    """

    __slots__ = ("node", "name", "kind", "which", "kids", "geometry")

    def __init__(self, coin, node, held=None):
        if held is not None:
            held.append(_ds.hold(node))
        self.node, self.name, self.which, self.kids = node, _tname(node), None, []
        if node.isOfType(coin.SoShape.getClassTypeId()):
            self.kind = "shape"
        elif node.isOfType(coin.SoCoordinate3.getClassTypeId()):
            self.kind = "coord"
        elif node.isOfType(coin.SoNormal.getClassTypeId()):
            self.kind = "normal"
        elif node.isOfType(coin.SoSwitch.getClassTypeId()):
            self.kind, self.which = "switch", node.whichChild.getValue()
        elif node.isOfType(coin.SoSeparator.getClassTypeId()):
            self.kind = "separator"
        elif node.isOfType(coin.SoGroup.getClassTypeId()):
            self.kind = "group"
        elif node.isOfType(coin.SoTransformation.getClassTypeId()):
            self.kind = "transform"
        else:
            self.kind = "state"
        if node.isOfType(coin.SoGroup.getClassTypeId()):
            self.kids = [_Mirror(coin, node.getChild(i), held) if self.which in (None, -3, i) else None
                         for i in range(node.getNumChildren())]
        self.geometry = self.kind in ("shape", "coord", "normal") or any(k.geometry for k in self.active())

    def active(self) -> list:
        """The children a traversal visits."""
        if self.which is None or self.which == -3:  # a group, or SO_SWITCH_ALL
            return self.kids
        return [self.kids[self.which]] if 0 <= self.which < len(self.kids) else []

    def walk(self):
        """This node and every node of its active branches."""
        yield self
        for kid in self.active():
            yield from kid.walk()


def _check_state(coin, mirror) -> None:
    """Textures and transparency draw differently when merged (sorting, one object): refuse them."""
    if mirror.name.startswith("Texture"):
        raise Unsupported("texture")
    if mirror.node.isOfType(coin.SoMaterial.getClassTypeId()) \
            and any(t > 0.0 for t in mirror.node.transparency.getValues()):
        raise Unsupported("transparent material")


def merge_snapshot(coin, snapshot, matrices, snap=None):
    """One separator drawing *snapshot* (a link's view of its proxy) once per matrix.

    The snapshot holds a coordinate node and a mode switch whose active child is the proxy's display mode (points,
    polygon offset, faces, edges for "Flat Lines"). State nodes are shared, coordinate/normal/shape nodes copied.
    *snap* is the snapshot's `_Mirror` when the caller already read it.
    """
    snap = snap or _Mirror(coin, snapshot)
    kids = snap.kids
    coord = next((k for k in kids if k.kind == "coord"), None)
    switch = next((k for k in kids if k.kind == "switch" and k.geometry), None)
    if coord is None or switch is None or kids.index(coord) > kids.index(switch):
        raise Unsupported("unexpected snapshot")
    for k in kids:
        if k is not coord and k is not switch and k.geometry:
            raise Unsupported("geometry outside the mode switch")
        if k.kind == "transform":
            raise Unsupported("transform in the snapshot")  # it would be per instance
    if not 0 <= switch.which < len(switch.kids):
        raise Unsupported("mode switch shows %d" % switch.which)
    top = switch.kids[switch.which]
    faces = []
    for m in top.walk():
        _check_state(coin, m)
        if m.name == "SoBrepFaceSet":
            faces.append(m.node)
    pts = [tuple(v.getValue()) for v in coord.node.point.getValues()]
    npts, count = len(pts), len(matrices)
    by_coord = [not used(f.normalIndex.getValues()) for f in faces]
    if len(set(by_coord)) > 1:
        raise Unsupported("mixed normal indexing")
    layout = {"by_coord": bool(by_coord) and by_coord[0], "stride": None}
    merged_pts = transform_points(pts, matrices)

    def convert(m):
        if not m.geometry:
            return m.node  # state only: shared as it is
        node, name = m.node, m.name
        if m.kind == "coord":
            raise Unsupported("nested coordinates")
        if "Annotation" in name:
            raise Unsupported("annotation")
        if m.kind == "normal":
            vecs = [tuple(v.getValue()) for v in node.vector.getValues()]
            stride = npts if layout["by_coord"] else len(vecs)
            if len(vecs) > stride:
                raise Unsupported("more normals than points")
            layout["stride"] = stride
            out = transform_normals(vecs, matrices, stride)
            fresh = coin.SoNormal()
            fresh.vector.setValues(0, len(out), out)
            return fresh
        if m.kind == "shape":
            if name not in SHAPES:
                raise Unsupported("shape %s" % name)
            if name == "SoBrepPointSet":
                start, num = node.startIndex.getValue(), node.numPoints.getValue()
                if num < 0:
                    num = npts - start
                sub = []
                for k in range(count):
                    sub.extend(merged_pts[k * npts + start:k * npts + start + num])
                group, coords, points = coin.SoGroup(), coin.SoCoordinate3(), coin.SoPointSet()
                coords.point.setValues(0, len(sub), sub)
                points.numPoints.setValue(len(sub))
                group.addChild(coords)
                group.addChild(points)
                return group
            fresh = coin.SoIndexedFaceSet() if name == "SoBrepFaceSet" else coin.SoIndexedLineSet()
            out = offset_indices(list(node.coordIndex.getValues()), count, npts)
            fresh.coordIndex.setValues(0, len(out), out)
            nidx = used(node.normalIndex.getValues())
            if nidx:
                if layout["stride"] is None:
                    raise Unsupported("normal index without normals")
                out = offset_indices(nidx, count, layout["stride"])
                fresh.normalIndex.setValues(0, len(out), out)
            midx = used(node.materialIndex.getValues())
            if midx:
                out = midx * count
                fresh.materialIndex.setValues(0, len(out), out)
            if used(node.textureCoordIndex.getValues()):
                raise Unsupported("texture coordinates")
            return fresh
        if m.kind == "switch":
            fresh = coin.SoSwitch()
            for kid in m.kids:  # the same child index shown; the others never draw in the merged block
                fresh.addChild(coin.SoGroup() if kid is None else convert(kid))
            fresh.whichChild.setValue(m.which)
            return fresh
        if m.kind == "separator":
            fresh = coin.SoSeparator()
        elif name == "Group":
            fresh = coin.SoGroup()
        else:
            raise Unsupported("group %s" % name)
        for kid in m.kids:
            fresh.addChild(convert(kid))
        return fresh

    block = coin.SoSeparator()
    for k in kids:  # the snapshot's own order, its state nodes shared
        if k is coord:
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(merged_pts), merged_pts)
            block.addChild(coords)
        elif k is switch:
            block.addChild(convert(top))
        else:
            block.addChild(k.node)
    return block


def _link_parts(coin, root):
    """``(transform, mode switch, snapshot)`` of a link's root node, or Unsupported.

    A link view provider's root holds its pick style, transform, display-mode switch (child 0 the link's own
    root holding the shared snapshot of the linked object) and separators (the placement indicator).
    """
    if root.getNumChildren() < 3:
        raise Unsupported("link root")
    xform, mode = root.getChild(1), root.getChild(2)
    if not root.getChild(0).isOfType(coin.SoPickStyle.getClassTypeId()) or "Transform" not in _tname(xform) \
            or not mode.isOfType(coin.SoSwitch.getClassTypeId()):
        raise Unsupported("link root layout")
    for i in range(3, root.getNumChildren()):
        if not root.getChild(i).isOfType(coin.SoSeparator.getClassTypeId()):
            raise Unsupported("link root extra node")
    if mode.getNumChildren() < 1:
        raise Unsupported("link mode switch")
    own = mode.getChild(0)
    if own.getNumChildren() != 1:
        raise Unsupported("link own root")
    snapshot = own.getChild(0)
    if not snapshot.getName().getString().endswith("(0)"):
        raise Unsupported("link snapshot")
    return xform, mode, snapshot


class MergedDraw:
    """The merged draw of one container's lightweight links."""

    def __init__(self, document_name, container_name):
        self.document_name, self.container_name = document_name, container_name
        self.version = 0  # bumped by every relevant change
        self.ready_for = None  # the version the merged block was built for
        self.building = None
        self.build_for = None
        self.watch = set()  # names whose changes make the merged block stale
        self.tops = set()  # names a selection or pre-selection of something in the container starts with
        self.root = self.mode = self.outer = self.gate = self.on_cb = None
        self.shown_child = None  # the mode switch's child the merged block was built from
        self.saved = None  # the mode switch's value while a render pass draws merged
        self.merged_now = False  # the choice of the last whole-scene render pass (path renders follow it)
        self.reason = "not built"  # why the merged draw is not in use ("" when it is)
        self.passes = 0  # render passes drawn merged (for the checks)
        self.links = 0
        self.build_ms = 0.0  # time spent in the last build's slices (for the checks)
        self.path = ""  # how the last build collected the links: "fast", or "slow: <why>"
        self.merged = None  # the merged block (gate child 1)
        self.items = {}  # container child name -> its index in the container's node (links and other children)
        self.sources = {}  # (proxy name, chunk start) -> [snapshot, its _Mirror, [(link name, matrix)], index in merged]
        self.others = {}  # other child name -> [its node, index in the merged block]
        self.held = []  # the scene nodes `sources` and `others` name, each with a reference of ours (BUG-5024)
        self.owner = {}  # link name -> its (proxy name, chunk start)
        self.own = frozenset()  # children left out of the merged block, drawn by their own nodes (delayed paths)
        self.syncing = False  # a selection sync is queued

    # -------------------------------------------------------------------------------------------- attach
    def attach(self, container) -> bool:
        from pivy import coin

        root = container.ViewObject.RootNode
        mode = next((root.getChild(i) for i in range(root.getNumChildren())
                     if root.getChild(i).isOfType(coin.SoSwitch.getClassTypeId())
                     and root.getChild(i).getName().getString() == "ModeSwitch"), None)
        if mode is None:
            return False
        self.root, self.mode = _ds.hold(root), _ds.hold(mode)
        # As in interaction_lod: the gate follows SoSwitchElement, an explicit outer switch sets it to 0 (the empty
        # child) for every action, and only the callback in front of the gate picks child 1 (the merged block), in
        # OpenGL render passes. Path renders (delayed annotations, sorted transparency) visit the callback too, so
        # a path recorded through the merged block is drawn again in them.
        self.gate = coin.SoSwitch()
        self.gate.setName("FoamCADLightweightDraw")
        self.gate.whichChild = coin.SO_SWITCH_INHERIT
        self.gate.addChild(coin.SoGroup())
        self.gate.addChild(coin.SoGroup())
        callback = coin.SoCallback()
        callback.setCallback(self._before)
        inner = coin.SoGroup()
        inner.addChild(callback)
        inner.addChild(self.gate)
        self.outer = coin.SoSwitch()
        self.outer.setName("FoamCADLightweightDrawOuter")
        self.outer.whichChild = 0
        self.outer.addChild(inner)
        self.on_cb = coin.SoCallback()
        self.on_cb.setCallback(self._after)
        at = root.findChild(mode)
        root.insertChild(self.outer, at)
        root.insertChild(self.on_cb, at + 2)
        return True

    def detach(self) -> None:
        self._restore()
        try:
            if self.root is not None:
                for node in (self.outer, self.on_cb):
                    if node is not None and self.root.findChild(node) >= 0:
                        self.root.removeChild(node)
        except Exception:  # noqa: BLE001 - the view provider went first
            pass
        _ds.release(self.root, self.mode, *self.held)
        self.root = self.mode = self.outer = self.gate = self.on_cb = self.merged = None
        self.building, self.held, self.sources, self.others = None, [], {}, {}

    # -------------------------------------------------------------------------------------------- render pass
    def current(self) -> bool:
        return self.ready_for is not None and self.ready_for == self.version and self.building is None

    def _wanted(self) -> bool:
        if not self.current():
            self.reason = "out of date" if self.ready_for is not None or self.building is not None else self.reason
            return False
        if self.mode.whichChild.getValue() != self.shown_child:
            self.reason = "display mode changed"
            return False
        involved = self._involved()
        if involved is None:
            self.reason = "selection"
            return False
        if involved != self.own:  # taken out (or put back) outside the render pass
            self.reason = "selection changing"
            self._queue_sync()
            return False
        self.reason = ""
        return True

    def _before(self, _data, action) -> None:
        from pivy import coin

        try:
            if not action.isOfType(coin.SoGLRenderAction.getClassTypeId()):
                self._restore()  # a render pass that never reached its end
                return
            if action.getCurPathCode() in (coin.SoAction.NO_PATH, coin.SoAction.BELOW_PATH):
                self._restore()
                self.merged_now = self._wanted()
                if self.merged_now and self.own and action.getCurPathCode() != coin.SoAction.NO_PATH:
                    self.merged_now = False  # no delayed paths queued from inside a path render
                if self.merged_now:
                    field = self.mode.whichChild
                    self.saved = field.getValue()
                    field.enableNotify(False)  # no redraw request, no cache invalidation: undone after the pass
                    field.setValue(coin.SO_SWITCH_NONE)
                    self.passes += 1
                    if self.own:
                        self._delay_own(coin, action)
            coin.SoSwitchElement.set(action.getState(), 1 if self.merged_now else 0)
        except Exception:  # noqa: BLE001 - never break a render
            self.merged_now = False
            self._restore()

    def _after(self, _data, action) -> None:
        from pivy import coin

        try:
            if action.isOfType(coin.SoGLRenderAction.getClassTypeId()):
                self._restore()
        except Exception:  # noqa: BLE001
            pass

    def _restore(self) -> None:
        if self.saved is None:
            return
        saved, self.saved = self.saved, None
        try:
            field = self.mode.whichChild
            field.setValue(saved)
            field.enableNotify(True)
        except Exception:  # noqa: BLE001
            pass

    def _delay_own(self, coin, action) -> None:
        """Queue the paths of the children left out of the merged block: container root, mode switch, its shown
        child, the child. Drawn later in this render pass, through the same selection roots as in the plain scene,
        so their pre-selection and selection highlight is the plain one. The other children (joints, markers drawn
        over the links) go the same way, after the links before them, so the drawing order is the plain one."""
        render = action if hasattr(action, "addDelayedPath") else coin.cast(action, "SoGLRenderAction")
        current = action.getCurPath()  # ... container root, outer switch, inner group, this callback
        length = current.getLength()
        if length < 4:
            return
        head = current.copy(0, length - 3)
        head.ref()
        try:
            if _addr(head.getTail()) != _addr(self.root):
                return
            at = self.root.findChild(self.mode)
            for name in sorted(self.own | set(self.others), key=self.items.__getitem__):  # the plain order
                path = head.copy()  # unreferenced: the action's list owns it and drops it after the pass
                path.append(at)
                path.append(self.shown_child)
                path.append(self.items[name])
                render.addDelayedPath(path)
        finally:
            head.unref()

    def _involved(self):
        """The container's children pre-selected or selected (a set), or None when their highlight needs the
        plain scene (see `involved_names`)."""
        import FoamGui

        selection = FoamGui.Selection
        entries = []
        pre = selection.getPreselection()
        if getattr(pre, "DocumentName", "") == self.document_name and getattr(pre, "ObjectName", "") in self.tops:
            entries.extend((pre.ObjectName, sub) for sub in (pre.SubElementNames or ("",)))
        if selection.hasSelection(self.document_name):
            for s in selection.getSelectionEx(self.document_name, 0):
                if s.ObjectName in self.tops:
                    entries.extend((s.ObjectName, sub) for sub in (s.SubElementNames or ("",)))
        if not entries:
            return frozenset()
        names = involved_names(entries, self.container_name, self.tops, self.items)
        return None if names is None else frozenset(names)

    def _queue_sync(self) -> None:
        if self.syncing:
            return
        from PySide import QtCore

        self.syncing = True
        QtCore.QTimer.singleShot(0, self._sync)

    def _sync(self) -> None:
        """Take the selected children out of the merged block and put the others back (only the chunks involved are
        rebuilt)."""
        from pivy import coin

        self.syncing = False
        try:
            if not self.current() or self.merged is None:
                return
            involved = self._involved()
            if involved is None or involved == self.own:
                return
            changed = involved ^ self.own
            others_out = bool(self.own)
            self.own = involved
            for key in {self.owner[n] for n in changed if n in self.owner}:
                snapshot, mirror, entries, at = self.sources[key]
                matrices = [m for n, m in entries if n not in involved]
                block = merge_snapshot(coin, snapshot, matrices, mirror) if matrices else coin.SoGroup()
                self.merged.replaceChild(at, block)
            if others_out != bool(involved):  # while children are drawn by their own paths, so are the others
                for node, at in self.others.values():
                    self.merged.replaceChild(at, coin.SoGroup() if involved else node)
        except Exception as exc:  # noqa: BLE001 - leave the plain scene in charge
            self.reason = "selection sync failed: %s" % exc
            self.ready_for = None

    # -------------------------------------------------------------------------------------------- building
    def stale(self) -> None:
        self.version += 1

    def start_build(self) -> None:
        self.build_for = self.version
        self.build_ms = 0.0
        self.building = self._build()

    def step(self) -> bool:
        """One slice of the build; True while more remains."""
        if self.building is None:
            return False
        t0 = time.perf_counter()
        try:
            next(self.building)
            return True
        except StopIteration:
            self.building = None
            return False
        except _Changed:
            self.reason = "out of date"
        except Unsupported as exc:
            self.reason = "unsupported: %s" % exc
        except Exception as exc:  # noqa: BLE001 - leave the plain scene in charge
            self.reason = "build failed: %s" % exc
        finally:
            self.build_ms += (time.perf_counter() - t0) * 1000.0
        self.building = None
        self.ready_for = None
        return False

    def _build(self):
        """The slices of one build. A scene node has no reference of its own in Python, and between two slices a part or
        a joint can be deleted: every node kept over a slice is held, and a changed model ends the build (BUG-5024)."""
        held = []
        try:
            for _slice in self._slices(held):
                yield
                if self.version != self.build_for:
                    raise _Changed
        except BaseException:  # dropped half way too (GeneratorExit)
            _ds.release(*held)
            raise
        before, self.held = self.held, held
        _ds.release(*before)

    def _slices(self, held):
        import FoamApp
        from pivy import coin

        document = FoamApp.getDocument(self.document_name)
        container = document.getObject(self.container_name)
        shown_child = self.mode.whichChild.getValue()
        if not 0 <= shown_child < self.mode.getNumChildren():
            raise Unsupported("the container is hidden")
        holder = self.mode.getChild(shown_child)
        links, others = [], []
        for obj in container.Group:
            proxy = obj.LinkedObject if obj.TypeId == LINK_TYPE else None
            if proxy is not None and getattr(proxy, PROXY_PROPERTY, None) is not None:
                links.append(obj)
            else:
                others.append(obj)
        watch, tops = {container.Name}, {container.Name}
        tops.update(o.Name for o in container.InListRecursive)
        for link in links:
            watch.update((link.Name, link.LinkedObject.Name))
            tops.add(link.Name)
        tops.update(o.Name for o in others)
        self.watch, self.tops = watch, tops  # from the first slice on: a change of one of these ends the build
        try:
            sources, passthrough, items = self._collect_fast(coin, holder, links)
            self.path = "fast"  # i18n-ok: diagnostic state read by the checks, never shown
        except _Slow as exc:
            self.path = "slow: %s" % exc  # i18n-ok: diagnostic state read by the checks, never shown
            sources, passthrough, items = yield from self._collect_slow(coin, holder, links, held)
        named = {}  # holder index -> name of the other children (joints, exact occurrences, groups)
        for obj in others:
            at = holder.findChild(obj.ViewObject.RootNode)
            if at >= 0:
                named[at] = obj.Name
                items[obj.Name] = at
        held.extend(_ds.hold(child) for _at, child in passthrough)
        held.extend(_ds.hold(snapshot) for snapshot, _entries in sources.values())
        yield
        shown = sum(len(e[1]) for e in sources.values())
        if not eligible(shown):
            raise Unsupported("%d lightweight links shown" % shown)
        merged = coin.SoSeparator()
        unpickable = coin.SoPickStyle()
        unpickable.style = coin.SoPickStyle.UNPICKABLE  # never in a pick anyway (gated off outside the render)
        merged.addChild(unpickable)
        kept, owner, kept_others = {}, {}, {}
        deadline = time.perf_counter() + SLICE_S
        for proxy, (snapshot, entries) in sources.items():
            mirror = _Mirror(coin, snapshot, held) if entries else None
            for start, part in chunks(entries):
                key = (proxy, start)
                kept[key] = [snapshot, mirror, part, merged.getNumChildren()]
                owner.update((n, key) for n, _m in part)
                merged.addChild(merge_snapshot(coin, snapshot, [m for _n, m in part], mirror))
                if time.perf_counter() > deadline:
                    yield
                    deadline = time.perf_counter() + SLICE_S
        for at, child in passthrough:  # joints, exact occurrences, groups: drawn from their own nodes
            if not child.isOfType(coin.SoSeparator.getClassTypeId()):
                raise Unsupported("state node %s in the container" % _tname(child))
            name = named.get(at, "#%d" % at)  # '#': never an object name
            items.setdefault(name, at)
            kept_others[name] = [child, merged.getNumChildren()]
            merged.addChild(child)
        self.gate.replaceChild(1, merged)
        self.merged, self.items, self.sources, self.others, self.owner = merged, items, kept, kept_others, owner
        self.own = frozenset()
        self.shown_child = shown_child
        self.links = shown
        self.ready_for = self.build_for
        self.reason = ""

    def _collect_fast(self, coin, holder, links):
        """``({proxy: [snapshot, [(link name, matrix)]]}, [(index, other node)], {link name: index})`` with few node
        reads (each one is slow in pivy); indices are in the container's node.

        Matrices come from the links' placements. Each proxy's snapshot, and the check that its first link's
        transform node holds that placement, come from its first link; the other links' nodes are only found in
        the container's node (an index, no node read). The container's remaining children are the other nodes.
        """
        action = coin.SoGetMatrixAction(coin.SbViewportRegion())
        sources, modes, taken = {}, set(), {}
        for link in links:
            vobj = link.ViewObject
            if vobj.OverrideMaterial:
                raise Unsupported("%s overrides its material" % link.Name)
            root = vobj.RootNode
            at = holder.findChild(root)
            if at < 0:
                raise Unsupported("%s is not drawn by the container" % link.Name)
            taken[link.Name] = at
            modes.add(vobj.DisplayMode)
            scale = getattr(link, "ScaleVector", None)
            if scale is not None and max(abs(scale.x - 1.0), abs(scale.y - 1.0), abs(scale.z - 1.0)) > 1e-12:
                raise _Slow("%s is scaled" % link.Name)
            if not link.Visibility:
                continue
            matrix = coin_rows(link.Placement.toMatrix().A)
            name = link.LinkedObject.Name
            entry = sources.get(name)
            if entry is None:
                xform, mode, snapshot = _link_parts(coin, root)
                if mode.whichChild.getValue() != 0:
                    raise _Slow("%s shows display mode %d" % (link.Name, mode.whichChild.getValue()))
                action.apply(xform)
                if not same_matrix(action.getMatrix().getValue(), matrix):
                    raise _Slow("%s: placement and transform node differ" % link.Name)
                entry = sources[name] = [snapshot, []]
            entry[1].append((link.Name, matrix))
        if len(modes) > 1:
            raise _Slow("display modes differ")
        used_at = set(taken.values())
        others = [(i, holder.getChild(i)) for i in range(holder.getNumChildren()) if i not in used_at]
        return sources, others, taken

    def _collect_slow(self, coin, holder, links, held):
        """As `_collect_fast`, reading every link's nodes (sliced; what it keeps goes into *held*)."""
        deadline = time.perf_counter() + SLICE_S
        kids = [holder.getChild(i) for i in range(holder.getNumChildren())]
        held.extend(map(_ds.hold, kids))
        in_holder = {_addr(k): i for i, k in enumerate(kids)}
        taken, sources = {}, {}
        action = coin.SoGetMatrixAction(coin.SbViewportRegion())
        for link in links:
            vobj = link.ViewObject
            if vobj.OverrideMaterial:
                raise Unsupported("%s overrides its material" % link.Name)
            root = vobj.RootNode
            if _addr(root) not in in_holder:
                raise Unsupported("%s is not drawn by the container" % link.Name)
            xform, mode, snapshot = _link_parts(coin, root)
            taken[link.Name] = in_holder[_addr(root)]
            entry = sources.get(_addr(snapshot))
            if entry is None:
                held.append(_ds.hold(snapshot))
                entry = sources[_addr(snapshot)] = [snapshot, []]
            which = mode.whichChild.getValue()
            if which == 0:
                action.apply(xform)
                entry[1].append((link.Name, action.getMatrix().getValue()))  # copied: the action owns its matrix
            elif which != coin.SO_SWITCH_NONE:
                raise Unsupported("%s shows display mode %d" % (link.Name, which))
            if time.perf_counter() > deadline:
                yield
                deadline = time.perf_counter() + SLICE_S
        used_at = set(taken.values())
        return sources, [(i, k) for i, k in enumerate(kids) if i not in used_at], taken


# ---------------------------------------------------------------------------------------------------- application

def _containers(document) -> dict:
    """{container name: visible lightweight links} for the containers holding at least ``MIN_LINKS`` of them."""
    counts, proxies = {}, {}
    for obj in document.Objects:
        if obj.TypeId != LINK_TYPE or not obj.Visibility:
            continue
        proxy = obj.LinkedObject
        if proxy is None:
            continue
        light = proxies.get(proxy.Name)
        if light is None:
            light = proxies[proxy.Name] = getattr(proxy, PROXY_PROPERTY, None) is not None
        if not light:
            continue
        parent = obj.getParentGeoFeatureGroup()
        if parent is not None:
            counts[parent.Name] = counts.get(parent.Name, 0) + 1
    return {name: n for name, n in counts.items() if eligible(n)}


class _AppObserver:
    def _changed(self, obj, *_rest):
        try:
            name, document = obj.Name, obj.Document.Name
        except Exception:  # noqa: BLE001 - being torn down
            return
        _CHANGES[document] = _CHANGES.get(document, 0) + 1
        for key in _STATES.keys():
            state = _STATES.get(key)
            if key[0] == document and state is not None and (name in state.watch or not state.watch):
                state.stale()

    slotChangedObject = slotDeletedObject = _changed  # noqa: N815 - FoamCAD API

    def slotCreatedObject(self, obj, *_rest):  # noqa: N802 - a new link shows up in its container's Group change
        try:
            document = obj.Document.Name
        except Exception:  # noqa: BLE001
            return
        _CHANGES[document] = _CHANGES.get(document, 0) + 1

    def slotCreatedDocument(self, document):  # noqa: N802 - scanned once its restore has finished
        _CHANGES[document.Name] = _CHANGES.get(document.Name, 0) + 1

    def slotDeletedDocument(self, document):  # noqa: N802
        for store in (_CHANGES, _SCANNED, _SEEN):
            store.pop(document.Name, None)


class _GuiObserver:
    """A view property of a link, a proxy or the container (display mode, colour, visibility) changed."""

    def slotChangedObject(self, vobj, _prop):  # noqa: N802 - FoamCAD API
        try:
            obj = vobj.Object
        except Exception:  # noqa: BLE001
            return
        _AppObserver._changed(None, obj)


class _SelectionObserver:
    """Take a newly (pre-)selected child out of the merged block before the next frame, not one frame late."""

    def _changed(self, document_name="", *_rest):
        for key in _STATES.keys():
            state = _STATES.get(key)
            if state is not None and (not document_name or key[0] == document_name):
                state._sync()

    addSelection = removeSelection = setSelection = clearSelection = _changed  # noqa: N815 - FoamCAD API
    setPreselection = removePreselection = _changed  # noqa: N815


def _tick() -> None:
    import FoamApp

    for name, document in FoamApp.listDocuments().items():
        if getattr(document, "Restoring", False):
            continue
        now = _CHANGES.get(name, 0)
        quiet = _SEEN.get(name) == now
        _SEEN[name] = now
        if quiet and _SCANNED.get(name) != now:
            _SCANNED[name] = now
            _rescan(document)
        for key in _STATES.keys():
            state = _STATES.get(key)
            if key[0] == name and state is not None and quiet and state.building is None \
                    and state.ready_for != state.version and state.build_for != state.version:
                state.start_build()
                _pump(state)


def _rescan(document) -> None:
    wanted = _containers(document)
    for key in _STATES.keys():
        if key[0] == document.Name and key[1] not in wanted:
            _STATES.pop(key).detach()
    for container_name in wanted:
        key = (document.Name, container_name)
        if key in _STATES:
            continue
        state = MergedDraw(document.Name, container_name)
        try:
            if not state.attach(document.getObject(container_name)):
                continue
        except Exception:  # noqa: BLE001 - an unexpected scene graph: leave the container alone
            state.detach()
            continue
        _STATES[key] = state


def _pump(state) -> None:
    from PySide import QtCore

    def run():
        if state.step():
            QtCore.QTimer.singleShot(0, run)

    QtCore.QTimer.singleShot(0, run)


def states() -> list:
    """Every live merged draw (for the checks)."""
    return [s for s in (_STATES.get(k) for k in _STATES.keys()) if s is not None]


def install() -> None:  # pragma: no cover - application integration
    if _TIMER[0] is not None:
        return
    import FoamApp
    import FoamGui
    from PySide import QtCore

    _OBSERVERS[:] = [_AppObserver(), _GuiObserver(), _SelectionObserver()]
    FoamApp.addDocumentObserver(_OBSERVERS[0])
    FoamGui.addDocumentObserver(_OBSERVERS[1])
    FoamGui.Selection.addObserver(_OBSERVERS[2])
    timer = QtCore.QTimer()
    timer.setInterval(TICK_MS)
    timer.timeout.connect(_guarded_tick)
    timer.start()
    _TIMER[0] = timer


def _guarded_tick() -> None:  # pragma: no cover - application integration
    try:
        _tick()
    except Exception:  # noqa: BLE001 - a periodic helper must never raise into Qt
        pass
