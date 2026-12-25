# SPDX-License-Identifier: LGPL-2.1-or-later
"""CFD domain cuts: Symmetry Cut, Periodic Sector, Midsurface (CF-7, wave B / B7).

Select one solid (a fluid domain, or a thin-walled part for Midsurface); the options
form shows every option of the facade operation with its default, previews the
result live (dry run), Enter / OK commits one undo step, Esc cancels and commits
nothing. All three call facade operations (`CFD.SYMMETRY_CUT`, `CFD.PERIODIC_SECTOR`,
`CFD.MIDSURFACE`); no shape is edited here. Discovered by
`Gui.commands.discover_family_commands`.
"""

from __future__ import annotations

try:  # pragma: no cover - depends on how FoamCAD put us on sys.path
    from .commands import _SelectionCommand, invoke, scheduled, preview
except ImportError:  # pragma: no cover
    from commands import _SelectionCommand, invoke, scheduled, preview  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: Panel choices; the operation's own tables are the authority (the unit test pins them together).
PLANES = ("XY", "XZ", "YZ", "Custom")
KEEP = ("positive", "negative")
AXES = ("X", "Y", "Z")
_NORMAL_AXIS = {"XY": "Z", "XZ": "Y", "YZ": "X"}


def _vec(vector) -> tuple:
    return (float(vector.x), float(vector.y), float(vector.z))


def _unit(vector) -> tuple:
    length = sum(c * c for c in vector) ** 0.5
    if length < 1e-12:
        raise ValueError(tr("the picked element has no direction"))
    return tuple(c / length for c in vector)


def _geometry_kind(geometry) -> str:
    """'Plane', 'Cylinder', 'Circle', 'Line'... from a Part geometry (``Part::GeomPlane`` -> ``Plane``)."""
    return str(getattr(geometry, "TypeId", "") or type(geometry).__name__).rpartition("::")[2].replace("Geom", "", 1)


def plane_of(element) -> tuple:
    """A6-04: (unit normal, offset along it) of a picked planar face, in model coordinates."""
    surface = getattr(element, "Surface", None)
    if surface is None or _geometry_kind(surface) != "Plane":
        raise ValueError(tr("Plane from face: pick a planar face"))
    normal = _unit(_vec(surface.Axis))
    if getattr(element, "Orientation", "Forward") == "Reversed":
        normal = tuple(-c for c in normal)
    normal = tuple(c + 0.0 for c in normal)  # no -0.0
    return normal, sum(n * p for n, p in zip(normal, _vec(surface.Position)))


def axis_of(element) -> tuple:
    """A6-04: (unit direction, point) of a picked cylindrical or conical face, circular or straight edge."""
    geometry = getattr(element, "Surface", None) or getattr(element, "Curve", None)
    kind = _geometry_kind(geometry) if geometry is not None else ""
    if kind in ("Cylinder", "Cone", "Circle", "ArcOfCircle"):
        return _unit(_vec(geometry.Axis)), _vec(geometry.Center)
    if kind in ("Line", "LineSegment"):
        return _unit(_vec(geometry.Direction)), _vec(geometry.Location)
    raise ValueError(tr("Axis from pick: pick a cylindrical face, a circular edge or a straight edge"))


def symmetry_params(values, obj, element=None) -> dict:
    """The Symmetry Cut form's values as `CFD.SYMMETRY_CUT` params (every key the panel shows).

    `element`: the face picked in "Plane from face", which makes the cut a Custom plane through it.
    """
    if element is not None:
        normal, offset = plane_of(element)
        from foamcad.facade import Quantity  # noqa: PLC0415

        values = dict(values, plane="Custom", offset=Quantity(offset, "mm"),
                      normal_x=normal[0], normal_y=normal[1], normal_z=normal[2])
    return {
        "object": obj,
        "plane": values["plane"],
        "offset": values["offset"],
        "keep": values["keep"],
        "verify_symmetry": bool(values["verify_symmetry"]),
        **({"normal": [float(values[k]) for k in ("normal_x", "normal_y", "normal_z")]}
           if values["plane"] == "Custom" else {}),
        **({"name": values["name"]} if values.get("name") else {}),
        **({"region_name": values["region_name"]} if values.get("region_name") else {}),
    }


def periodic_params(values, obj, element=None) -> dict:
    """The Periodic Sector form's values as `CFD.PERIODIC_SECTOR` params.

    `element`: the face or edge picked in "Axis from pick"; the axis and its point come from it.
    """
    if element is not None:
        direction, point = axis_of(element)
        from foamcad.facade import Quantity  # noqa: PLC0415

        values = dict(values, axis=[c + 0.0 for c in direction],
                      base_x=Quantity(point[0], "mm"), base_y=Quantity(point[1], "mm"),
                      base_z=Quantity(point[2], "mm"))
    return {
        "object": obj,
        "axis": values["axis"],
        "angle": values["angle"],
        "start": values["start"],
        "base": [values["base_x"], values["base_y"], values["base_z"]],
        "verify_periodicity": bool(values["verify_periodicity"]),
        **({"name": values["name"]} if values.get("name") else {}),
        **({"region_name": values["region_name"]} if values.get("region_name") else {}),
    }


def midsurface_params(values, obj) -> dict:
    """The Midsurface form's values as `CFD.MIDSURFACE` params (0 mm limit = automatic)."""
    limit = values.get("max_thickness")
    return {
        "object": obj,
        **({"max_thickness": limit} if limit is not None and float(getattr(limit, "value", limit)) > 0.0 else {}),
        **({"name": values["name"]} if values.get("name") else {}),
        **({"region_name": values["region_name"]} if values.get("region_name") else {}),
    }


def _picked_element(ref):  # pragma: no cover - GUI
    """The face or edge a pick field names (``Box.Face3``), or None when nothing is picked."""
    ref = str(ref or "").strip()
    if not ref:
        return None
    import FoamApp  # noqa: PLC0415

    name, _, sub = ref.partition(".")
    document = FoamApp.ActiveDocument
    obj = document.getObject(name) if document is not None else None
    if obj is None or not sub:
        raise ValueError(tr("%s is not in the document") % ref)
    from foamcad.cad.partdesign import world_shape  # noqa: PLC0415 - planes and axes are given in the world

    return world_shape(obj).getElement(sub)


def _centre(obj, axis: str) -> float:
    try:
        from foamcad.cad.partdesign import world_shape  # noqa: PLC0415

        return float(getattr(world_shape(obj).BoundBox.Center, axis.lower()))
    except Exception:  # noqa: BLE001 - a default offset is only a start
        return 0.0


class SymmetryCut(_SelectionCommand):
    operation_id = "CFD.SYMMETRY_CUT"
    menu_text = "Symmetry Cut"
    tool_tip = (
        "Keep one side of an XY / XZ / YZ plane, or any plane (Custom: give its normal), of the "
        "selected fluid domain and tag the cut face as a symmetry patch. Refuses a domain that is "
        "not mirror-symmetric."
    )

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        obj = selection[0].Name
        fields = (
            OptionField("plane", "Plane", "choice", "XZ", PLANES,
                        help="The cut plane: XZ has normal Y, XY has normal Z, YZ has normal X; "
                             "Custom uses the normal below.", remember=False),
            # A6-04: the plane from a picked planar face instead of typed numbers.
            OptionField("plane_from", "Plane from face", "pick", "", kinds=("Face",), limit=1,
                        help="Pick a planar face: the cut runs through it (a Custom plane with its normal "
                             "and offset). Empty uses the plane and offset here."),
            OptionField("normal_x", "Custom normal X", "number", 1.0,
                        help="Plane Custom: X of the plane normal (any length).", group="Custom plane"),
            OptionField("normal_y", "Custom normal Y", "number", 1.0,
                        help="Plane Custom: Y of the plane normal (any length).", group="Custom plane"),
            OptionField("normal_z", "Custom normal Z", "number", 0.0,
                        help="Plane Custom: Z of the plane normal (any length).", group="Custom plane"),
            OptionField("offset", "Offset", default=_centre(selection[0], "Y"),
                        help="Position of the plane along its normal, mm (default: the body's "
                             "centre on the chosen plane's normal). Custom: the plane's distance "
                             "from the origin along the unit normal."),
            OptionField("keep", "Keep side", "choice", "positive", KEEP,
                        help="Positive keeps the side the plane normal points to.", remember=False),
            OptionField("region_name", "Symmetry patch name", "text", "Symmetry",
                        help="Name of the symmetry surface region on the cut face."),
            OptionField("name", "Result name", "text", "SymmetryHalf", group="Advanced"),
            OptionField("verify_symmetry", "Verify the domain is symmetric", "bool", True,
                        group="Advanced",
                        help="Refuse a domain that is not its own mirror image about the plane. "
                             "Off asserts the symmetry without checking."),
        )

        def params(values):
            return symmetry_params(values, obj, _picked_element(values.get("plane_from")))

        dock = show_options(
            "Symmetry Cut", "Symmetry Cut", fields,
            lambda values: scheduled(invoke, self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=(tr("Domain: %s. Cut twice (two planes) for a quarter; the second cut takes "
                          "the half-domain result. Drag the arrow to slide the plane.") % obj),
            prompt=tr("Choose the plane and the side to keep; drag the arrow to slide it."),
        )
        if dock is not None:
            offset_frame(dock, selection[0])
            offset_follows_plane(dock, selection[0])


def offset_follows_plane(dock, obj):  # pragma: no cover - GUI
    """BUG-4819: an Offset nobody typed or dragged goes to the body's centre on the newly chosen plane's normal."""
    plane, offset = dock._foamcad_fields["plane"][0], dock._foamcad_fields["offset"][0]
    placed = [offset.value()]

    def follow(*_):
        axis = _NORMAL_AXIS.get(plane.currentText())
        if axis is not None and offset.value() == placed[0]:
            offset.setValue(_centre(obj, axis))
            placed[0] = offset.value()

    plane.currentIndexChanged.connect(follow)


def offset_frame(dock, obj):  # pragma: no cover - GUI
    """D7 (BUG-970): the Offset handle rides ON the cut plane and runs along the plane's own normal.

    The stock Offset handle starts at the pick and, for XZ, runs along the datum convention -Y, against the
    +Y this cut measures its offset on. The frame gives the point on the plane (the body centre moved to
    the offset) and the +axis, and the handle follows the Plane choice.
    """
    try:
        from foamcad.cad.partdesign import world_shape  # noqa: PLC0415

        centre = world_shape(obj).BoundBox.Center
    except Exception:  # noqa: BLE001 - no shape: the stock handle stays
        return
    centre = [centre.x, centre.y, centre.z]
    index = {"X": 0, "Y": 1, "Z": 2}

    def frame(handle, name):
        if name != "offset":
            return None
        fields = dock._foamcad_fields
        if fields["plane"][0].currentText() == "Custom":
            # BUG-970: the handle runs along the custom normal, from the body centre's foot on the plane
            # through the origin's (offset 0), so the dragged length is the offset.
            n = [float(fields[k][0].value()) for k in ("normal_x", "normal_y", "normal_z")]
            length = sum(c * c for c in n) ** 0.5
            if length < 1e-12:
                return None
            n = [c / length for c in n]
            along = sum(c * m for c, m in zip(centre, n))
            return tuple(c - along * m for c, m in zip(centre, n)), tuple(n)
        axis = _NORMAL_AXIS.get(fields["plane"][0].currentText(), "Z")
        start = list(centre)
        start[index[axis]] = 0.0
        direction = [0.0, 0.0, 0.0]
        direction[index[axis]] = 1.0
        return tuple(start), tuple(direction)

    dock._foamcad_frame = frame
    handle = getattr(dock, "_foamcad_handle", None)
    if handle is not None:
        handle.rebuild()


class PeriodicSector(_SelectionCommand):
    operation_id = "CFD.PERIODIC_SECTOR"
    menu_text = "Periodic Sector"
    tool_tip = (
        "Keep one 360/n degree wedge of the selected fluid domain about an axis, tag its two "
        "cut faces as periodic sides and pair them with the recovered rotation."
    )

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        obj = selection[0].Name
        fields = (
            OptionField("axis", "Axis", "choice", "Z", AXES, help="Rotation axis of the sector.", remember=False),
            # A6-04: the axis from a picked bore, rim or straight edge instead of typed numbers.
            OptionField("axis_from", "Axis from pick", "pick", "", kinds=("Face", "Edge"), limit=1,
                        help="Pick a cylindrical face, a circular edge or a straight edge: the axis and its "
                             "point come from it. Empty uses the axis and the axis point here."),
            OptionField("angle", "Sector angle", "angle", 90.0, minimum=0.001, maximum=180.0,
                        help="360 divided by it must be a whole number (180, 120, 90, 60 ...). 180 needs a "
                             "hole on the axis (a ring); a solid half model is a Symmetry Cut (D-B031-2)."),
            OptionField("start", "Start angle", "angle", 0.0, minimum=-360.0, maximum=360.0,
                        help="Angle of the first cut plane about the axis (for Z: from +X)."),
            OptionField("region_name", "Periodic side name", "text", "Periodic",
                        help="Base name of the two sides ('Periodic A', 'Periodic B')."),
            OptionField("base_x", "Axis point X", default=0.0, group="Advanced"),
            OptionField("base_y", "Axis point Y", default=0.0, group="Advanced"),
            OptionField("base_z", "Axis point Z", default=0.0, group="Advanced"),
            OptionField("name", "Result name", "text", "PeriodicSector", group="Advanced"),
            OptionField("verify_periodicity", "Verify the domain is periodic", "bool", True,
                        group="Advanced",
                        help="Refuse a domain that does not map onto itself under a turn by the "
                             "sector angle. Off asserts the periodicity without checking."),
        )

        def params(values):
            return periodic_params(values, obj, _picked_element(values.get("axis_from")))

        show_options(
            "Periodic Sector", "Periodic Sector", fields,
            # Routed: a worker run gives the in-process sector and periodic pair (2D.4, changeset_gaps_check).
            lambda values: invoke(self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=tr("Domain: %s. The coupling itself is the solver's; FoamCAD pairs the faces.") % obj,
            prompt=tr("Set the axis and the sector angle, preview, then Done."),
        )


class Midsurface(_SelectionCommand):
    operation_id = "CFD.MIDSURFACE"
    menu_text = "Midsurface"
    tool_tip = (
        "Extract mid-plane surface patches from the selected thin-walled solid (planar parallel "
        "walls only; curved walls are refused). The solid is not changed."
    )

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        obj = selection[0].Name
        fields = (
            OptionField("max_thickness", "Largest thin wall", default=0.0, minimum=0.0,
                        help="Walls up to this thickness are thin; 0 decides per wall (thickness "
                             "at most a quarter of its patch's size)."),
            OptionField("region_name", "Surface name", "text", "Midsurface",
                        help="Name of the thin_wall surface region over the patches."),
            OptionField("name", "Result name", "text", "Midsurface", group="Advanced"),
        )

        def params(values):
            return midsurface_params(values, obj)

        show_options(
            "Midsurface", "Midsurface", fields,
            lambda values: scheduled(invoke, self.operation_id, **params(values)),
            preview=lambda values: preview(self.operation_id, **params(values)),
            instructions=(tr("Solid: %s. Patches do not close at junctions; the result reports the "
                          "uncovered skin area and tags the surface thin_wall for review.") % obj),
            prompt=tr("Set the options, preview, then Done."),
        )


COMMANDS = {
    "FoamCAD_SymmetryCut": SymmetryCut,
    "FoamCAD_PeriodicSector": PeriodicSector,
    "FoamCAD_Midsurface": Midsurface,
}
