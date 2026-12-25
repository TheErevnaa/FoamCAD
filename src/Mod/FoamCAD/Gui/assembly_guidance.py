# SPDX-License-Identifier: LGPL-2.1-or-later
"""Transient, unpickable assembly placement and connector guides.

These nodes live only in the active view's scene graph.  They do not create
document objects or solve constraints.  The insert pose uses exactly the local
position and source rotation passed to CAD.ASSEMBLY.INSERT.
"""

from __future__ import annotations

import FoamApp
import FoamGui

from .assembly_context import parent_assembly
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from .number_box import cell_text
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from number_box import cell_text  # type: ignore[no-redef]


def world_placement(obj):
    result = obj.Placement
    seen = {id(obj)}
    parent = parent_assembly(obj)
    while parent is not None:
        if id(parent) in seen:
            raise ValueError(tr("Cyclic assembly ownership"))
        seen.add(id(parent))
        result = parent.Placement * result
        parent = parent_assembly(parent)
    return result


def insert_world_placement(assembly, source, local_xyz):
    """Match the native insert handler's local position and source rotation."""
    rotation = (source.Placement.Rotation if hasattr(source, "Placement")
                else FoamApp.Rotation())
    local = FoamApp.Placement(FoamApp.Vector(*local_xyz), rotation)
    return world_placement(assembly) * local


def _reference_object(document, reference):
    name, _separator, sub = reference.partition(".")
    obj = document.getObject(name) if name else None
    if obj is None:
        raise ValueError(tr("Connector reference {reference!r} is not in the active document").format(
                             reference=reference))
    return obj, sub


def connector_origin(document, reference, *, joint_type="Fixed", assembly=None):
    """Return world connector frame, preferring the native Assembly helper."""
    obj, sub = _reference_object(document, reference)
    if assembly is not None:
        # The connector the facade will create: rooted at the assembly's
        # component, so a part inside a sub-assembly previews correctly.
        from foamcad.cad.assembly_operations import native_joint_reference
        native_ref = native_joint_reference(assembly, obj, sub)
        try:
            import UtilsAssembly  # type: ignore[import-not-found]
            local = UtilsAssembly.findPlacement(native_ref, joint_type == "Distance")
            frame = UtilsAssembly.getJcsGlobalPlc(local, native_ref)
            return frame.Base, frame.Rotation, True
        except ImportError:
            pass
    if sub:
        shape = getattr(obj, "Shape", None)
        if shape is None:
            raise ValueError(tr("{Name} has no shape for {sub}").format(Name=obj.Name, sub=sub))
        try:
            element = shape.getElement(sub)
            center = element.Point if element.ShapeType == "Vertex" else element.CenterOfMass  # BUG-4963
        except Exception as exc:
            raise ValueError(tr("{Name}.{sub} is not a valid connector subelement").format(
                                 Name=obj.Name, sub=sub)) from exc
        try:
            import UtilsAssembly  # type: ignore[import-not-found]
            native_ref = [obj, [sub, sub]]
            local = UtilsAssembly.findPlacement(native_ref, joint_type == "Distance")
            frame = UtilsAssembly.getJcsGlobalPlc(local, native_ref)
            return frame.Base, frame.Rotation, True
        except Exception:
            pass  # Native helper is optional in this host; show a labeled guide.
        parent = parent_assembly(obj)
        return (world_placement(parent).multVec(center) if parent is not None
                else center), world_placement(obj).Rotation, False
    placement = world_placement(obj)
    return placement.Base, placement.Rotation, False


def _quantity_value(raw, unit):
    """Parse an explicit FoamCAD quantity; bare values never imply a unit."""
    value = str(raw).strip()
    if not value:
        return 0.0
    if not any(char.isalpha() or char == "°" for char in value):
        raise ValueError(tr("Offset {value!r} needs an explicit unit, such as 2 mm or 30 deg").format(value=value))
    converted = FoamApp.Units.Quantity(cell_text(value)).getValueAs(unit)
    return float(getattr(converted, "Value", converted))


class GuideOverlay:
    def __init__(self):
        self._root = None
        self._node = None

    def clear(self):
        root, node = self._root, self._node
        self._root = self._node = None
        if root is not None and node is not None:
            try:
                root.removeChild(node)
            except Exception:
                pass  # The view may have closed while a dialog was open.

    def _begin(self, document):
        from pivy import coin
        self.clear()
        gui_doc = FoamGui.getDocument(document.Name)
        if gui_doc is None:
            raise ValueError(tr("No active 3D view for assembly preview"))
        root = gui_doc.activeView().getSceneGraph()
        node = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        node.addChild(pick)
        return coin, root, node

    def _publish(self, root, node):
        if node.getNumChildren() <= 1:
            return
        root.addChild(node)
        self._root, self._node = root, node

    def show_insert(self, assembly, sources, local_xyz):
        coin, root, node = self._begin(assembly.Document)
        poses = []
        for source in sources:
            shape = getattr(source, "Shape", None)
            if (shape is None or shape.isNull()) and source.isDerivedFrom("App::Part"):
                from foamcad.cad.group_shape import group_shape  # noqa: PLC0415

                shape = group_shape(source)  # an imported STEP group: its bodies, as one shape
            if shape is None or shape.isNull():
                raise ValueError(tr("{Name} has no previewable solid or surface").format(Name=source.Name))
            geometry = shape.copy()
            geometry.Placement = FoamApp.Placement()
            # A ghost needs no 0.3 mm chord: on a 60 m fuselage that meshed
            # for 27 s and 58 MB.  Scale the deviation to the part's size.
            raw = geometry.writeInventor(
                Deviation=max(0.3, geometry.BoundBox.DiagonalLength / 300.0))
            reader = coin.SoInput()
            reader.setBuffer(raw)
            scene = coin.SoDB.readAll(reader)
            if scene is None:
                raise ValueError(tr("Could not render {Name} for placement preview").format(Name=source.Name))
            pose = insert_world_placement(assembly, source, local_xyz)
            poses.append(pose)
            part = coin.SoSeparator()
            material = coin.SoMaterial()
            material.diffuseColor.setValue(0.15, 0.8, 1.0)
            material.transparency.setValue(0.55)
            material.setOverride(True)
            part.addChild(material)
            transform = coin.SoTransform()
            transform.translation.setValue(*tuple(pose.Base))
            transform.rotation.setValue(coin.SbRotation(*pose.Rotation.Q))
            part.addChild(transform)
            part.addChild(scene)
            node.addChild(part)
        self._publish(root, node)
        return poses

    def show_ghost(self, document, shape, placement):
        """One transparent ghost of ``shape`` at ``placement``; returns its SoTransform, which the
        caller moves (PLAN-021 A5-05: an in-view drag re-poses the ghost, it never re-meshes it)."""
        coin, root, node = self._begin(document)
        reader = coin.SoInput()  # ``shape`` is in its own frame (no placement): the transform below poses it
        text = shape.writeInventor(Deviation=max(0.3, shape.BoundBox.DiagonalLength / 300.0))
        reader.setBuffer(text)  # BUG-3850: pivy keeps a pointer into the str; it must outlive readAll
        scene = coin.SoDB.readAll(reader)
        if scene is None:
            raise ValueError(tr("Could not render the drag ghost"))
        part = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor.setValue(0.15, 0.8, 1.0)
        material.transparency.setValue(0.55)
        material.setOverride(True)
        part.addChild(material)
        transform = coin.SoTransform()
        transform.translation.setValue(*tuple(placement.Base))
        transform.rotation.setValue(coin.SbRotation(*placement.Rotation.Q))
        part.addChild(transform)
        part.addChild(scene)
        node.addChild(part)
        self._publish(root, node)
        return transform

    @staticmethod
    def ghost_text(shape):
        """The Inventor text of *shape*'s ghost (faces and edges, as ``writeInventor`` draws them), for a
        worker thread. BUG-4816: ``writeInventor`` keeps the interpreter while it meshes, 1.6 s for one face with
        400 holes; ``tessellate`` and ``discretize`` let the window have its turn."""
        deviation = max(0.3, shape.BoundBox.DiagonalLength / 300.0)
        parts = ["#Inventor V2.1 ascii\nSeparator {"]
        for face in shape.Faces:
            points, facets = face.tessellate(deviation * 10)  # the mesher's 0.1 rad step sets the finish of a curve
            parts.append("Separator { ShapeHints { creaseAngle 0.4 } Coordinate3 { point [ %s ] } "
                         "IndexedFaceSet { coordIndex [ %s ] } }" % (
                             ", ".join("%.6g %.6g %.6g" % tuple(p) for p in points),
                             ", ".join("%d, %d, %d, -1" % f for f in facets)))
        parts.append("BaseColor { rgb 0 0 0 } DrawStyle { lineWidth 2 }")
        for edge in shape.Edges:
            if not edge.Degenerated:
                points = edge.discretize(Angular=0.1, Curvature=deviation)
                parts.append("Separator { Coordinate3 { point [ %s ] } LineSet { } }"
                             % ", ".join("%.6g %.6g %.6g" % tuple(p) for p in points))
        return "\n".join(parts + ["}"])

    def show_ghosts(self, document, items, colour=(0.15, 0.8, 1.0)):
        """Transparent ghosts: ``items`` is (shape in its own frame, [placements]) per shape; each shape is meshed
        once and drawn at every placement (PLAN-021 A5-07: a component pattern's instances before Create). A shape
        may be given as its `ghost_text`."""
        coin, root, node = self._begin(document)
        for shape, placements in items:
            reader = coin.SoInput()
            text = shape if isinstance(shape, str) else shape.writeInventor(
                Deviation=max(0.3, shape.BoundBox.DiagonalLength / 300.0))
            reader.setBuffer(text)  # BUG-3850: pivy keeps a pointer into the str; it must outlive readAll
            scene = coin.SoDB.readAll(reader)
            if scene is None:
                raise ValueError(tr("Could not render the pattern preview"))
            for placement in placements:
                part = coin.SoSeparator()
                material = coin.SoMaterial()
                material.diffuseColor.setValue(*colour)
                material.transparency.setValue(0.55)
                material.setOverride(True)
                part.addChild(material)
                transform = coin.SoTransform()
                transform.translation.setValue(*tuple(placement.Base))
                transform.rotation.setValue(coin.SbRotation(*placement.Rotation.Q))
                part.addChild(transform)
                part.addChild(scene)
                node.addChild(part)
        self._publish(root, node)

    def show_joint(self, assembly, *, joint_type, reference1, reference2,
                   distance="", distance2="", angle=""):
        coin, root, node = self._begin(assembly.Document)
        if not reference1 or not reference2:
            return tr("Enter two connector references to show guide frames.")
        doc = assembly.Document
        origin1, rotation1, native1 = connector_origin(doc, reference1, joint_type=joint_type,
                                                       assembly=assembly)
        origin2, rotation2, native2 = connector_origin(doc, reference2, joint_type=joint_type,
                                                       assembly=assembly)
        # Native joint type semantics vary.  These are connector offset guides,
        # not a solved component placement or reported degree-of-freedom count.
        z_offset = _quantity_value(distance, "mm")
        y_offset = _quantity_value(distance2, "mm")
        angle_deg = _quantity_value(angle, "deg")
        origin2 = origin2 + rotation2.multVec(FoamApp.Vector(0, y_offset, z_offset))
        rotation2 = rotation2 * FoamApp.Rotation(FoamApp.Vector(0, 0, 1), angle_deg)
        for number, origin, rotation in ((1, origin1, rotation1), (2, origin2, rotation2)):
            self._frame(coin, node, number, origin, rotation)
        self._line(coin, node, origin1, origin2, (1.0, 0.8, 0.15))
        self._publish(root, node)
        frame_label = (tr("native connector frames") if native1 and native2
                       else tr("object-axis reference guides"))
        return (tr("{joint_type}: {frame_label} and typed offset guides shown. Apply creates the joint; Solve "
                   "returns a native diagnostic code. A degree-of-freedom report is unavailable.").format(
                    joint_type=joint_type, frame_label=frame_label))

    @staticmethod
    def _line(coin, parent, first, second, rgb):
        branch = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor.setValue(*rgb)
        material.emissiveColor.setValue(*(component * 0.4 for component in rgb))
        branch.addChild(material)
        style = coin.SoDrawStyle()
        style.lineWidth.setValue(3.0)
        branch.addChild(style)
        coordinates = coin.SoCoordinate3()
        coordinates.point.setValues(0, 2, [tuple(first), tuple(second)])
        branch.addChild(coordinates)
        line = coin.SoLineSet()
        line.numVertices.setValue(2)
        branch.addChild(line)
        parent.addChild(branch)

    def _frame(self, coin, parent, number, origin, rotation):
        for axis, rgb in ((FoamApp.Vector(1, 0, 0), (1.0, 0.3, 0.3)),
                          (FoamApp.Vector(0, 1, 0), (0.3, 1.0, 0.3)),
                          (FoamApp.Vector(0, 0, 1), (0.3, 0.5, 1.0))):
            self._line(coin, parent, origin, origin + rotation.multVec(axis) * 8.0, rgb)
        label = coin.SoSeparator()
        shift = coin.SoTranslation()
        shift.translation.setValue(*tuple(origin + FoamApp.Vector(2, 2, 2)))
        label.addChild(shift)
        text = coin.SoText2()
        text.string = f"Connector {number}"
        label.addChild(text)
        parent.addChild(label)
