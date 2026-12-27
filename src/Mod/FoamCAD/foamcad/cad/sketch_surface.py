# SPDX-License-Identifier: LGPL-2.1-or-later
"""Derived sketch regions used by the Draw -> Pull workflow.

This module is deliberately conservative.  It is called when native Sketcher
editing ends and must therefore be safe to call more than once for the same
sketch.  A failed rebuild must leave a prior valid derived result alone; an
invalid sketch must not quietly turn into a face made from its first wire.

The result is still a FoamCAD feature because Sketcher completion is a native
GUI lifecycle event.  It carries explicit source links and revision metadata
so the facade/MCP migration can recognise it as a derived object rather than
an unrelated static Part::Feature.
"""

from __future__ import annotations

import FoamApp

from .containers import placed


_DERIVED_KIND = "FoamCADDerivedKind"
_SOURCE = "SourceSketch"
_BASE = "Base"
_TOOL = "Tool"


def local_shape(sketch):
    """The sketch's shape in the sketch's own frame (its Shape is placed in the model)."""
    shape = sketch.Shape.copy()
    shape.Placement = sketch.Placement.inverse().multiply(shape.Placement)
    return shape


def _axis_lines(shape, closed):
    """The loose straight lines beside the loops (a revolve axis), or None.

    Every edge outside the closed loops must be a straight line that touches
    no loop and no other loose edge.  Anything else -- an open arc, a stub
    hanging off a loop, a half-drawn polyline -- is an unfinished profile.
    """
    in_loops = [edge for wire in closed for edge in (getattr(wire, "Edges", ()) or ())]
    loose = [edge for edge in (getattr(shape, "Edges", ()) or ())
             if not any(edge.isSame(other) for other in in_loops)]
    if not loose:
        return []
    import Part  # noqa: PLC0415

    loops = Part.Compound(list(closed))
    for index, edge in enumerate(loose):
        if type(getattr(edge, "Curve", None)).__name__ != "Line" or edge.isClosed():
            return None
        others = loose[:index] + loose[index + 1:]
        if edge.distToShape(loops)[0] < 1e-7 or any(
                edge.distToShape(other)[0] < 1e-7 for other in others):
            return None
    return loose


def _simple_loop(wire):
    """BUG-4694: whether a closed wire bounds one valid face. A small rectangle drawn on a corner of a larger one
    puts lines over each other; the sketch's wire then runs along both and crosses itself, and its face is invalid,
    so no surface was made ("Profile(s) ... cross themselves").

    BUG-5168: nor does one that comes to a corner twice: squares that share sides can come as one wire around all of
    them, and OCC calls its face valid."""
    import Part  # noqa: PLC0415

    corners = {tuple(round(value, 5) + 0.0 for value in vertex.Point) for vertex in wire.Vertexes}
    if len(corners) < len(wire.Edges):
        return False
    try:
        return Part.Face(wire).isValid()
    except Exception:  # noqa: BLE001 - a wire no face can be made from is not a simple loop
        return False


def _closed_wires(shape, sketch=None):
    """Return every closed wire, or none when loose lines stand among them (``_areas`` then cuts the lines at
    each other and finds the closed areas, D3).

    The one exception is a straight line standing clear of every loop, such as
    a revolve axis drawn beside the profile: it bounds no region, so it is not
    part of one, and the loops still make their regions.
    """
    wires = tuple(getattr(shape, "Wires", ()) or ())
    if not wires:
        return ()
    closed = tuple(wire for wire in wires if wire.isClosed())
    if not closed:
        return ()
    if not all(_simple_loop(wire) for wire in closed):
        return ()  # BUG-4694: a loop that runs back along lines drawn over each other; the areas are cut out instead
    # Sketch.Shape.Wires contains only connected closed loops in some FoamCAD
    # builds; loose geometry is still present in Shape.Edges.  Do not let that
    # implementation detail hide an unfinished profile.
    closed_edge_count = sum(len(getattr(wire, "Edges", ()) or ()) for wire in closed)
    if closed_edge_count != len(getattr(shape, "Edges", ()) or ()) or len(closed) != len(wires):
        axes = _axis_lines(shape, closed)
        if axes is None:
            return ()
        closed_edge_count += len(axes)
        if closed_edge_count != len(getattr(shape, "Edges", ()) or ()):
            return ()
    if sketch is not None:
        # ``Shape`` can omit a loose sketch edge altogether.  Sketcher itself
        # is the authoritative inventory, excluding construction geometry.
        try:
            non_construction = sum(
                1 for index in range(sketch.GeometryCount)
                if not sketch.getConstruction(index)
            )
        except Exception:
            non_construction = closed_edge_count
        if non_construction != closed_edge_count:
            return ()
    return closed


class _Cut:
    """D3 (BUG-4663): the closed areas of a sketch with loose or crossing lines.

    ``edges``: the pieces of its lines that bound an area (cut where they cross, loose ends dropped)."""

    def __init__(self, edges, normal):
        self.edges, self.normal = edges, normal

    def faces(self):
        """Every bounded area as its own face, largest first, facing the sketch's side."""
        import Part  # noqa: PLC0415
        import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415

        box = Part.Compound(self.edges).BoundBox
        size = 4.0 * box.DiagonalLength + 1.0
        on_plane = self.edges[0].Vertexes[0].Point
        turn = FoamApp.Rotation(FoamApp.Vector(0, 0, 1), self.normal)
        centre = box.Center - self.normal * (box.Center - on_plane).dot(self.normal)
        corner = centre - turn.multVec(FoamApp.Vector(size / 2, size / 2, 0))
        sheet = Part.makePlane(size, size, corner, self.normal)
        areas = [face for face in SplitAPI.slice(sheet, self.edges, "Standard").Faces
                 if face.BoundBox.DiagonalLength < size]  # the rest is the sheet outside every area
        areas.sort(key=lambda face: -face.Area)
        for face in areas:
            if face.normalAt(0, 0).dot(self.normal) < 0:
                face.reverse()
        return areas


def _bridges(ends):
    """The numbers of the pieces on no closed ring: a graph's bridges, loose ends among them. ``ends``: each
    piece's two node numbers."""
    touching = {}
    for number, pair in enumerate(ends):
        for node in pair:
            touching.setdefault(node, []).append(number)
    order, low, found = {}, {}, set()
    for root in touching:
        if root in order:
            continue
        order[root] = low[root] = len(order)
        walk = [(root, None, iter(touching[root]))]
        while walk:
            node, came_by, rest = walk[-1]
            number = next(rest, None)
            if number is None:
                walk.pop()
                if walk:
                    parent = walk[-1][0]
                    low[parent] = min(low[parent], low[node])
                    if low[node] > order[parent]:
                        found.add(came_by)
                continue
            if number == came_by:
                continue
            other = ends[number][1] if ends[number][0] == node else ends[number][0]
            if other in order:
                low[node] = min(low[node], order[other])
            else:
                order[other] = low[other] = len(order)
                walk.append((other, number, iter(touching[other])))
    return found


def _ring_pieces(edges):
    """The edges cut at each other, without the pieces that lie on no closed ring, and the numbers (from 1) of the
    edges no piece of which is left."""
    edges = [edge.copy() for edge in edges]  # edges that share their vertices (a sketch's) give an empty map below
    sources = [[edge] for edge in edges]
    if len(edges) > 1:
        _result, sources = edges[0].generalFuse(edges[1:])
        # BUG-5148: the map holds nothing for an edge no other one touches, as a circle that stands alone
        sources = [made or [edge] for made, edge in zip(sources, edges)]
    pieces, owners, known = [], [], {}
    for number, made in enumerate(sources, 1):
        for piece in (edge for shape in made for edge in shape.Edges):
            place = next((at for at in known.get(piece.hashCode(), ()) if pieces[at].isSame(piece)), None)
            if place is None:  # two lines drawn over each other share the piece they have in common
                place = len(pieces)
                known.setdefault(piece.hashCode(), []).append(place)
                pieces.append(piece)
                owners.append([])
            owners[place].append(number)
    nodes = {}

    def node(vertex):
        return nodes.setdefault(tuple(round(value, 5) + 0.0 for value in vertex.Point), len(nodes))

    ends = [(node(piece.Vertexes[0]), node(piece.Vertexes[-1])) for piece in pieces]
    loose = _bridges(ends)
    kept = [piece for number, piece in enumerate(pieces) if number not in loose]
    used = {owner for number, names in enumerate(owners) if number not in loose for owner in names}
    return kept, [number for number in range(1, len(edges) + 1) if number not in used]


def _element_names(sketch, edges):
    """What the sketch's element list calls each edge ("Edge3"): the shape holds its edges in another order."""
    import Part  # noqa: PLC0415

    inverse = sketch.Placement.inverse()
    elements = [(number, geometry.toShape()) for number, geometry in enumerate(sketch.Geometry, 1)
                if not sketch.getConstruction(number - 1)]
    found = set()
    for edge in edges:
        middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
        point = Part.Vertex(inverse.multVec(middle))
        found.update([number for number, element in elements
                      if number not in found and element.distToShape(point)[0] < 1e-6][:1])
    return [f"Edge{number}" for number in sorted(found)]


def _areas(shape, sketch, left_out=None):
    """What bounds the closed areas of a finished sketch: its closed wires, a _Cut, or None. ``left_out`` (a list)
    receives the lines ("Edge3") that bound none."""
    wires = _closed_wires(shape, sketch)
    if wires:
        if left_out is not None:
            left_out.extend(_element_names(sketch, _axis_lines(shape, wires)))
        return wires
    edges = list(getattr(shape, "Edges", ()) or ())
    if not edges:
        return None
    kept, unused = _ring_pieces(edges)
    if left_out is not None:
        left_out.extend(_element_names(sketch, [edges[number - 1] for number in unused]))
    if not kept:
        return None
    return _Cut(kept, sketch.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1)))


def _profile(shape, wires):
    """What to imprint: the loops alone when an axis line was set aside."""
    if isinstance(wires, _Cut):
        import Part  # noqa: PLC0415

        return Part.Compound(wires.edges)
    if sum(len(wire.Edges) for wire in wires) == len(getattr(shape, "Edges", ()) or ()):
        return shape
    import Part  # noqa: PLC0415

    return Part.Compound(list(wires))


def _same_document_object(left, right):
    """Compare FoamCAD objects across independently created Python wrappers."""
    return (
        left is not None
        and right is not None
        and getattr(left, "Name", None) == getattr(right, "Name", None)
        and getattr(getattr(left, "Document", None), "Name", None)
        == getattr(getattr(right, "Document", None), "Name", None)
    )


def _derived_feature(document, name, sketch, kind):
    """Return the one derived feature for ``sketch`` and ``kind``.

    Finishing an edit session can emit more than one GUI notification.  Name
    based lookup alone is not enough because a user can rename the result, so
    source-link lookup is primary.  A same-name user feature is never reused.
    """
    for candidate in getattr(document, "Objects", ()):
        if (_same_document_object(getattr(candidate, _SOURCE, None), sketch)
                and not hasattr(candidate, "UsedAreas")):  # BUG-4736: what a Pull left shows that surface's faces
            return candidate
    candidate = document.getObject(name)
    if candidate is not None and _same_document_object(getattr(candidate, _SOURCE, None), sketch):
        return candidate
    feature = document.addObject("Part::FeaturePython", name)
    feature.addProperty("App::PropertyLink", _SOURCE)
    feature.SourceSketch = sketch
    SketchDerivedFeature(feature)
    # Part::Feature does not retain every custom string property in every
    # supported FoamCAD build.  The source link is the durable identity; the
    # label is intentionally left user-editable.
    return feature


def _link(feature, name, value):
    if not hasattr(feature, name):
        feature.addProperty("App::PropertyLink", name)
    setattr(feature, name, value)


def _changed_material(before, after):
    """Use both absolute and relative thresholds for model-unit robustness."""
    tolerance = max(1e-7, abs(before) * 1e-9)
    return abs(after - before) > tolerance


def _imprint_shape(result):
    """The imprinted body as a solid, not the fragments compound.

    booleanFragments returns a compound that also carries any sketch edges
    lying off the body. Downstream Pull/Join/Cut need one solid (TI-A-01).
    """
    solids = [solid for solid in getattr(result, "Solids", ()) if abs(solid.Volume) > 1e-9]
    return solids[0] if len(solids) == 1 else result


def _loops_cross(wires):
    """True when two loops cross or touch: Bullseye only nests loops, so overlapping profiles would stay whole."""
    return any(first.distToShape(second)[0] < 1e-7
               for index, first in enumerate(wires) for second in wires[index + 1:])


def _split_regions(wires):
    """BUG-3583: every area bounded by crossing loops is its own region (a plate and a crossing circle give three),
    largest first, all facing the first loop's side. Whole overlapping faces double count the shared area."""
    import Part  # noqa: PLC0415
    import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415

    loops = [Part.Face(wire) for wire in wires]
    normal = loops[0].normalAt(0, 0)
    regions = sorted(SplitAPI.booleanFragments(loops, "Standard").Faces, key=lambda face: -face.Area)
    for region in regions:
        if region.normalAt(0, 0).dot(normal) < 0:
            region.reverse()
    return Part.Compound(regions)


def _region_faces(wires, facemaker="Part::FaceMakerBullseye"):
    """Every closed region of a free sketch, outermost ring first.

    Bullseye alternates material by nesting depth, so the disk inside a hole
    is dropped (TI-C-006).  Each hole is filled back in as its own region,
    minus whatever Bullseye already placed inside it (islands).
    """
    import Part  # noqa: PLC0415

    if isinstance(wires, _Cut):
        return Part.Compound(wires.faces())
    if _loops_cross(wires):
        return _split_regions(wires)
    face = Part.makeFace(wires, facemaker)
    faces = list(face.Faces)
    if not faces:
        return face
    normal = faces[0].normalAt(0, 0)
    extra = []
    for hole in (wire for region in faces for wire in region.Wires[1:]):
        for region in Part.makeFace([hole], facemaker).cut(face).Faces:
            if region.normalAt(0, 0).dot(normal) < 0:
                region.reverse()
            extra.append(region)
    return Part.Compound(faces + extra) if extra else face


class SketchDerivedFeature:
    """Recompute a derived sketch surface when the source sketch changes."""

    def __init__(self, obj):
        obj.Proxy = self

    def execute(self, obj):
        source = getattr(obj, _SOURCE, None)
        if source is None:
            return
        shape = getattr(source, "Shape", None)
        wires = _areas(shape, source) if shape is not None else None
        if not wires:
            # An author can temporarily open a loop during edit. Keep the last
            # valid result rather than replacing it with guessed geometry.
            return
        if getattr(obj, _BASE, None) is not None:
            import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415
            try:
                result = SplitAPI.booleanFragments([obj.Base.Shape, _profile(source.Shape, wires)],
                                                   "Standard")
                solids = [solid for solid in result.Solids if abs(solid.Volume) > 1e-9]
                if solids and not _changed_material(obj.Base.Shape.Volume, sum(solid.Volume for solid in solids)):
                    imprinted = _imprint_shape(result)
                    if not imprinted.isValid():
                        # A tangent or degenerate edit; keep the last valid imprint.
                        FoamApp.Console.PrintWarning(
                            f"[FoamCAD] {obj.Label}: the edited sketch does not imprint cleanly "
                            "(touching or tangent edges); the previous imprint is kept.\n")
                        return
                    obj.Shape = imprinted
            except Exception:
                return
            return
        try:
            obj.Shape = _region_faces(wires)
        except Exception:
            return

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


_MERGED_SOURCE = "MergedSource"


def loops_overlap(shape) -> bool:
    """BUG-4035: whether a wire profile's closed loops cross or touch, so its Bullseye faces overlap."""
    if shape is None or getattr(shape, "Faces", None):
        return False
    wires = [wire for wire in getattr(shape, "Wires", None) or () if wire.isClosed()]
    return len(wires) > 1 and _loops_cross(wires)


def merged_faces(shape):
    """BUG-4035: the union of a wire profile's Bullseye faces (the Body path fuses its prisms the same way), in the
    profile's own placement so a Part::Extrusion's Normal mode reads the profile's normal."""
    import Part  # noqa: PLC0415

    place = shape.Placement
    local = shape.copy()
    local.Placement = FoamApp.Placement()
    faces = Part.makeFace([wire for wire in local.Wires if wire.isClosed()], "Part::FaceMakerBullseye").Faces
    merged = faces[0].fuse(faces[1:]).removeSplitter() if len(faces) > 1 else Part.Compound(faces)
    merged.Placement = place
    return merged


class MergedProfile:
    """BUG-4035: a stand-alone Pad's or Revolve's profile whose overlapping loops are merged into one region."""

    def __init__(self, obj):
        obj.Proxy = self

    def execute(self, obj):
        source = getattr(obj, _MERGED_SOURCE, None)
        if source is None:
            return
        try:
            merged = merged_faces(source.Shape)
        except Exception:  # noqa: BLE001 - an edit that cannot be merged keeps the last valid region
            return
        if merged.Faces:
            obj.Shape = merged
            obj.Placement = placed(obj, merged.Placement)  # a 2D feature's Placement is not taken from its Shape here

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def merged_profile(document, sketch):
    """BUG-4035: a hidden 2D feature that follows `sketch` and holds the union of its overlapping regions."""
    feature = document.addObject("Part::Part2DObjectPython", f"{sketch.Name}Merged")
    feature.addProperty("App::PropertyLink", _MERGED_SOURCE)
    setattr(feature, _MERGED_SOURCE, sketch)
    MergedProfile(feature)
    if getattr(feature, "ViewObject", None) is not None:
        feature.ViewObject.Proxy = 0
    feature.Visibility = False
    feature.recompute()
    return feature


def _points_inside(face):
    """Points on ``face`` away from its border: its centre when that lies on it (not a ring's), then a grid."""
    centre = face.CenterOfMass
    if face.isInside(centre, 1e-7, False):
        yield centre
    first_u, last_u, first_v, last_v = face.ParameterRange
    for steps in (4, 16):
        for i in range(1, steps):
            for j in range(1, steps):
                point = face.valueAt(first_u + (last_u - first_u) * i / steps,
                                     first_v + (last_v - first_v) * j / steps)
                if face.isInside(point, 1e-7, False):
                    yield point


_REGION_SOURCE = "RegionSource"


def _outline_ids(sketch, faces):
    """For each face (in the sketch's frame) the ids of the sketch lines its outer outline runs along. A line keeps
    its id when it is dragged, dimensioned or renumbered."""
    import Part  # noqa: PLC0415

    lines = []
    for index, geometry in enumerate(sketch.Geometry):
        if sketch.getConstruction(index):
            continue
        shape = geometry.toShape()
        box = shape.BoundBox
        lines.append((box.XMin - 1e-5, box.XMax + 1e-5, box.YMin - 1e-5, box.YMax + 1e-5,
                      sketch.getGeometryId(index), shape))
    found = []
    for face in faces:
        ids = set()
        for edge in face.OuterWire.Edges:
            middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
            for x0, x1, y0, y1, number, shape in lines:
                if (x0 <= middle.x <= x1 and y0 <= middle.y <= y1 and number not in ids
                        and shape.distToShape(Part.Vertex(middle))[0] < 1e-5):
                    ids.add(number)
        found.append(ids)
    return found


def match_regions(wanted, regions, distance):
    """{wanted number: region number} by the outline ids both have (sets), the most alike first; ``distance(w, r)``
    decides between equals. A wanted region that shares no line with any region is left out."""
    users = {}
    for number, ids in enumerate(regions):
        for name in ids:
            users.setdefault(name, set()).add(number)
    pairs = []
    for w, ids in enumerate(wanted):
        for r in set().union(*(users.get(name, ()) for name in ids)):
            pairs.append((-len(ids & regions[r]) / len(ids | regions[r]), distance(w, r), w, r))
    result, taken = {}, set()
    for _score, _gap, w, r in sorted(pairs):
        if w not in result and r not in taken:
            result[w] = r
            taken.add(r)
    return result


class ChosenRegions:
    """BUG-4847: some closed regions of a sketch (or all of them, when outlines overlap), following its edits.

    ``RegionOutlines`` holds one text per region: the ids of its outer lines, then a point on it ("3 4 5 6@10.0,5.0");
    empty means every region. A region is found again by those lines; when they are all new (Update from File), by
    the area it had."""

    def __init__(self, obj):
        obj.Proxy = self

    def execute(self, obj):
        sketch = getattr(obj, _REGION_SOURCE, None)
        if sketch is None:
            return
        try:
            faces = self._faces(obj, sketch)
        except Exception as exc:  # noqa: BLE001 - an outline that cannot be read keeps the last valid regions
            faces, why = None, str(exc)
        else:
            why = "a chosen outline is open or gone"
        if not faces:
            FoamApp.Console.PrintWarning(f"[FoamCAD] {obj.Label}: the regions of {sketch.Label} were not found again "
                                         f"({why}); the last ones are kept.\n")
            return
        self._show(obj, sketch, faces)

    @staticmethod
    def _show(obj, sketch, faces):
        import Part  # noqa: PLC0415

        shape = Part.Compound(faces)
        shape.Placement = sketch.Placement
        obj.Shape = shape
        obj.Placement = sketch.Placement

    @staticmethod
    def _entry(face, ids):
        point = next(_points_inside(face), face.CenterOfMass)
        return "%s@%r,%r" % (" ".join(str(number) for number in sorted(ids)), point.x, point.y)

    def _faces(self, obj, sketch):
        """The chosen faces in the sketch's frame, or None when one of them is open or not a region any more."""
        from .dxf_import import sketch_regions  # noqa: PLC0415

        faces = [region["face"] for region in sketch_regions(sketch, obj.RegionTolerance)]
        entries = list(obj.RegionOutlines)
        if not entries:
            return faces
        wanted, points = [], []
        for entry in entries:
            ids, _, at = entry.partition("@")
            wanted.append({int(number) for number in ids.split()})
            points.append(FoamApp.Vector(*(float(value) for value in at.split(",")), 0))
        outlines = _outline_ids(sketch, faces)

        def distance(w, r):
            on_face = faces[r].isInside(points[w], 1e-7, True)  # isInside-ok: a face, not a solid
            return 0.0 if on_face else faces[r].CenterOfMass.distanceToPoint(points[w])

        found = match_regions(wanted, outlines, distance)
        present = {sketch.getGeometryId(index) for index in range(sketch.GeometryCount)}
        before = obj.Shape.copy()
        before.Placement = FoamApp.Placement()
        for w, ids in enumerate(wanted):
            if w in found:
                continue
            if ids & present:
                return None
            had = next((face for face in before.Faces if face.isInside(points[w], 1e-6, True)), None)
            shared = [(face.common(had).Area, r) for r, face in enumerate(faces)
                      if had is not None and r not in found.values()]
            area, r = max(shared, default=(0.0, None))
            if area > 1e-9:
                found[w] = r
        kept = [self._entry(faces[found[w]], outlines[found[w]]) if w in found else entries[w]
                for w in range(len(entries))]
        if kept != entries:
            obj.RegionOutlines = kept
        return [faces[found[w]] for w in sorted(found)]

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def left_behind(sketch):
    """What to say about the chosen regions of *sketch* that Update from File did not find again: those whose
    outer lines are all gone (a region found again has the new ones)."""
    present = {sketch.getGeometryId(index) for index in range(sketch.GeometryCount)}
    said = []
    for feature in sketch.InList:
        if not isinstance(getattr(feature, "Proxy", None), ChosenRegions):
            continue
        entries = [entry.partition("@") for entry in feature.RegionOutlines]
        gone = ["(" + ", ".join("%g" % round(float(value), 3) for value in at.split(",")) + ")"
                for ids, _, at in entries if not {int(number) for number in ids.split()} & present]
        if not gone:
            continue
        users = ", ".join(user.Label for user in feature.InList) or feature.Label
        end = (f"{users} keeps its old shape" if len(gone) == len(entries) else f"left out of {users}")
        said.append(f"{len(gone)} of the {len(entries)} chosen regions, at {', '.join(gone)} in the sketch, not found "
                    f"in the changed file (gone, or moved clear of the old place): {end}; import the file again to "
                    f"choose the regions")
    return said


def chosen_regions(document, sketch, faces, tolerance, every=False):
    """BUG-4847: a hidden feature holding ``faces`` (regions in the sketch's frame) that follows the sketch;
    ``every``: all its regions, whatever they become."""
    feature = document.addObject("Part::FeaturePython", f"{sketch.Name}_Regions")
    feature.addProperty("App::PropertyLink", _REGION_SOURCE, "Profile")
    feature.addProperty("App::PropertyStringList", "RegionOutlines", "Profile", "", 0, False, True)
    feature.addProperty("App::PropertyFloat", "RegionTolerance", "Profile", "", 0, False, True)
    setattr(feature, _REGION_SOURCE, sketch)
    feature.RegionTolerance = tolerance
    ChosenRegions(feature)
    if not every:
        feature.RegionOutlines = [ChosenRegions._entry(face, ids)
                                  for face, ids in zip(faces, _outline_ids(sketch, faces))]
    ChosenRegions._show(feature, sketch, faces)
    if getattr(feature, "ViewObject", None) is not None:
        feature.ViewObject.Proxy = 0
    feature.Visibility = False
    return feature


def _selected_imprint_face(shape, wires, normal):
    """The number of the new face to hand to the next tool: the sketch's outermost area that lies on the body
    (BUG-4662: with several areas the whole body stayed selected, as if nothing had been split)."""
    facing = []
    for index, face in enumerate(shape.Faces, 1):
        try:
            if face.normalAt(0, 0).dot(normal) > 0.8:
                facing.append((index, face))
        except Exception:  # noqa: BLE001 - a face without a normal there is no pick
            continue
    try:
        regions = _region_faces(wires).Faces
    except Exception:  # noqa: BLE001 - no area to look for: the body is selected
        return None
    for region in regions:
        for point in _points_inside(region):
            for index, face in facing:
                if face.isInside(point, 1e-7, True):
                    return index
    return None


def auto_process_sketch(document, sketch_name: str, left_out=None):
    """Inspect a finished sketch; auto-imprint on support solid or create surface.

    ``left_out`` (a list) receives the lines that bound no closed area (D3, BUG-4663). Returns dict with keys 'kind', 'object', 'subelement' on success, or None.
    """
    sketch = document.getObject(sketch_name)
    if sketch is None:
        return None
    shape = getattr(sketch, "Shape", None)
    if shape is None:
        return None
    wires = _areas(shape, sketch, left_out)
    if not wires:
        return None

    # Check for support solid
    support = getattr(sketch, "AttachmentSupport", None)
    support_obj = None
    if support and len(support) > 0:
        candidate = support[0][0]
        if hasattr(candidate, "Shape") and len(getattr(candidate.Shape, "Solids", [])) > 0:
            support_obj = candidate
    if support_obj is None and getattr(sketch, "Support", None) is not None:
        supp = sketch.Support
        if isinstance(supp, (list, tuple)) and len(supp) > 0:
            candidate = supp[0] if not isinstance(supp[0], (list, tuple)) else supp[0][0]
        else:
            candidate = supp
        if hasattr(candidate, "Shape") and len(getattr(candidate.Shape, "Solids", [])) > 0:
            support_obj = candidate

    if support_obj is not None:
        import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415

        try:
            result = SplitAPI.booleanFragments([support_obj.Shape, _profile(sketch.Shape, wires)],
                                               "Standard")
        except Exception as exc:
            FoamApp.Console.PrintWarning(f"[FoamCAD] Auto-imprint failed: {exc}\n")
            return None

        imprinted_solids = [s for s in getattr(result, "Solids", []) if abs(s.Volume) > 1e-9]
        if not imprinted_solids or len(result.Edges) <= len(support_obj.Shape.Edges):
            return None

        # Material preservation check: volume must match base solid
        vol_before = getattr(support_obj.Shape, "Volume", 0.0)
        vol_after = sum(s.Volume for s in imprinted_solids)
        if _changed_material(vol_before, vol_after):
            FoamApp.Console.PrintWarning(
                f"[FoamCAD] Auto-imprint rejected: material was not preserved "
                f"({vol_before:.6f} -> {vol_after:.6f})\n"
            )
            return None

        if not _imprint_shape(result).isValid():
            FoamApp.Console.PrintWarning(
                "[FoamCAD] Auto-imprint rejected: the sketch touches itself or the "
                "body edges tangentially, which gives an invalid solid\n")
            return None

        imprint_name = f"{support_obj.Name}_Imprint"
        imprint_obj = _derived_feature(document, imprint_name, sketch, "imprint")
        imprint_obj.Shape = _imprint_shape(result)
        _link(imprint_obj, _BASE, support_obj)
        _link(imprint_obj, _TOOL, sketch)
        try:
            support_obj.Visibility = False
            sketch.Visibility = False
        except Exception:
            pass
        document.recompute()

        sketch_normal = sketch.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        selected_face_idx = _selected_imprint_face(imprint_obj.Shape, wires, sketch_normal)

        return {
            "kind": "imprint",
            "object": imprint_obj,
            "subelement": f"Face{selected_face_idx}" if selected_face_idx else None,
        }

    # Standalone planar surface
    face_shape = None
    try:
        face_shape = _region_faces(wires)
    except Exception:
        try:
            face_shape = _region_faces(wires, "Part::FaceMakerCheese")
        except Exception as exc:
            FoamApp.Console.PrintWarning(f"[FoamCAD] Auto-surface failed: {exc}\n")
            return None

    surf_name = f"{sketch.Name}_Surface"
    surf_obj = _derived_feature(document, surf_name, sketch, "surface")
    surf_obj.Shape = face_shape
    try:
        sketch.Visibility = False
    except Exception:
        pass
    document.recompute()

    return {
        "kind": "surface",
        "object": surf_obj,
        "subelement": "Face1",
    }
