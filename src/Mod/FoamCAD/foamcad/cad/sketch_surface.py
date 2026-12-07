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


_DERIVED_KIND = "FoamCADDerivedKind"
_SOURCE = "SourceSketch"
_BASE = "Base"
_TOOL = "Tool"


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


def _closed_wires(shape, sketch=None):
    """Return every closed wire, refusing mixed open/closed input.

    Treating a partly-open sketch as a valid face discards the open entities
    from the user's model.  The user can still keep editing it, but Draw does
    not create a misleading pull target until all profile geometry is valid.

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


def _profile(shape, wires):
    """What to imprint: the loops alone when an axis line was set aside."""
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
        if _same_document_object(getattr(candidate, _SOURCE, None), sketch):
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
        wires = _closed_wires(shape, source) if shape is not None else ()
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
            obj.Placement = merged.Placement  # a 2D feature's Placement is not taken from its Shape here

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


def _selected_imprint_face(shape, wires, normal):
    """Return a selected sub-face only when a profile identifies it uniquely.

    The profile's area is the relevant criterion for the common rectangular
    sketch-on-face case.  Annuli and multiple islands deliberately return
    ``None``: their region semantics need an explicit region identifier rather
    than a guessed FaceN.
    """
    if len(wires) != 1:
        return None
    import Part  # noqa: PLC0415

    try:
        profile = Part.makeFace(wires, "Part::FaceMakerBullseye")
        point = profile.CenterOfMass
    except Exception:
        return None
    matches = []
    for index, face in enumerate(shape.Faces, 1):
        try:
            face_normal = face.normalAt(0, 0)
            if face_normal.dot(normal) <= 0.8:
                continue
            if face.isInside(point, 1e-7, True):
                matches.append(index)
        except Exception:
            continue
    return matches[0] if len(matches) == 1 else None


def auto_process_sketch(document, sketch_name: str):
    """Inspect a finished sketch; auto-imprint on support solid or create surface.

    Returns dict with keys 'kind', 'object', 'subelement' on success, or None.
    """
    sketch = document.getObject(sketch_name)
    if sketch is None:
        return None
    shape = getattr(sketch, "Shape", None)
    if shape is None:
        return None
    wires = _closed_wires(shape, sketch)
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

        # Select only an unambiguous face.  Centre proximity alone can choose
        # the wrong face for annuli, nested loops and nearby islands.  A simple
        # one-loop profile can identify its containing imprint region; every
        # richer contour leaves selection at object level for the later region
        # picker.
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
