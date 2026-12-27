# SPDX-License-Identifier: LGPL-2.1-or-later
"""B3 (SF-3, SF-5, SF-6): Boundary / Ruled / Planar / From Profile surfaces, Untrim, Delete Face,
Rebuild, To NURBS and Orient on the Surface tab.

Each tool is a ``commands_surface._SurfaceTool``: picks, one options panel with defaults, a live preview,
Esc cancels, Done / Enter commits one facade op (one undo step). ``surface_b3_params`` decides what the panel
means as op parameters; the handler behind the Facade decides what the geometry means.
"""

from __future__ import annotations

import FoamApp

try:
    from .commands_surface import _ListTool, _SurfaceTool, _picks_of, _toggle
    from . import pick_list as pl
    from .i18n import tr
    from .options_host import OptionField
    from . import surface_b3_params as p3
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from commands_surface import _ListTool, _SurfaceTool, _picks_of, _toggle  # type: ignore
    import pick_list as pl  # type: ignore
    from i18n import tr  # type: ignore[no-redef]
    from options_host import OptionField  # type: ignore
    import surface_b3_params as p3  # type: ignore


class SurfaceBoundary(_ListTool):
    """Armed (N9-14d, section 8.1): ribbon first then pick equals pick then ribbon."""

    operation_id = "CAD.SURFACE.BOUNDARY"
    menu_text = "Boundary Surface"
    tool_tip = "A patch bounded by two picked edges or a loop of three or more, each with its own G0 / G1 / G2 continuity"
    icon_key = "loft"
    pick_hint = "pick the boundary edges in order around the patch"
    instructions = ("Pick two edges, or a loop of three or more (a loop of 3 or 5+ is filled n-sided). Set each "
                    "edge to G0, G1 or G2; a G1 / G2 "
                    "edge follows the face it lies on (type Supports where more than one face contains it). "
                    "The measured gap, tangent angle and curvature are reported; a patch outside the "
                    "tolerances is refused with the edge named.")
    prompt = "Pick the boundary edges in order around the patch."  # M7 D-B040-9: the instructions are the tip

    slots = (pl.Slot("edges", "Boundary edges", ("Edge",)),)

    def seed(self, model, refs):  # pragma: no cover - reads the document
        """BUG-3875: a curve object selected in the tree is its edges, as Loft and Sew take tree picks."""
        document = FoamApp.ActiveDocument

        def shape_of(name):
            obj = document.getObject(name) if document is not None else None
            return getattr(obj, "Shape", None)

        model.seed(p3.curve_edge_refs(refs, shape_of))

    def lists(self, rows, values):
        return self.payload(_picks_of(rows, "edges"), values)

    def shown(self, rows, values):
        """Every field, with one continuity per listed edge (four before any is picked)."""
        count = len(rows.get("edges") or ()) or 4
        return {name for name in values if not (name[0] == "c" and name[1:].isdigit() and int(name[1:]) > count)}

    def fields(self, picks):
        # BUG-4751: every edge the patch takes has its box from the start; edges are picked with the panel open
        levels = [OptionField(f"c{i}", tr("Edge {i} continuity").format(i=i), "choice", "G0", p3.LEVELS,
                              help="G1: tangent to the face the edge lies on; G2: also its curvature")
                  for i in range(1, p3.MAX_BOUNDARY_EDGES + 1)]
        return tuple(levels) + (
            OptionField("scale", "Tangent scale", "number", 1.0, minimum=0.05, maximum=5.0, handle_scale=0.25,
                        help="Magnitude of the cross-boundary tangents (1 = the chord to the far side)"),
            OptionField("supports", "Supports", "text", "",
                        help="side=Obj.FaceN; ... (only where a G1 / G2 edge lies on several faces)"),
            OptionField("poles", "Poles", "int", 12, minimum=4, maximum=60, group="Fit",
                        help="Poles per direction of the fitted patch (four-sided and two-edge patches)"),
            OptionField("auto_poles", "Raise poles to fit", "bool", True, group="Fit",
                        help="If the patch misses its tolerances, retry with more poles (up to 60) instead of failing"),
            OptionField("tolerance", "Boundary tolerance", default=0.01, minimum=1e-6, group="Fit",
                        help="Largest gap between the patch and its edges"),
            OptionField("angle_tolerance", "Tangent tolerance", "angle", 1.0, minimum=0.001, maximum=45.0,
                        group="Fit", help="Largest tangent angle to a G1 / G2 support"))

    def payload(self, picks, values):
        return p3.boundary(picks, values)


class SurfaceRuled(_SurfaceTool):
    operation_id = "CAD.SURFACE.RULED"
    menu_text = "Ruled Surface"
    tool_tip = "A ruled surface between two picked curves"
    icon_key = "boundaryboss"
    pick_hint = "pick the two curves"
    roles = (("first", "First curve", ("Edge", "Body"), 1), ("second", "Second curve", ("Edge", "Body"), 1))

    def fields(self, picks):
        return (OptionField("align", "Direction", "choice", p3.ALIGN[0], p3.ALIGN,
                            help="Auto joins the nearer ends; Keep / Reverse fix the second curve's direction",
                            remember=False),)

    def payload(self, picks, values):
        return p3.ruled(picks, values)


class SurfacePlanar(_SurfaceTool):
    operation_id = "CAD.SURFACE.PLANAR"
    menu_text = "Planar Surface"
    tool_tip = "A planar face from a closed picked boundary that lies in one plane"
    icon_key = "mergefaces"
    pick_hint = "pick the closed boundary"

    def fields(self, picks):
        return (OptionField("tolerance", "Planarity tolerance", default=0.01, minimum=1e-6,
                            help="Largest distance of the boundary from its plane"),)

    def payload(self, picks, values):
        return p3.planar(picks, values)


class SurfaceProfile(_SurfaceTool):
    operation_id = "CAD.SURFACE.PROFILE"
    menu_text = "Surface from Profile"
    tool_tip = "Extrude, revolve or sweep an open or closed profile curve into a surface"
    icon_key = "sweep"
    pick_hint = "pick the profile curve first (then the axis edge or the sweep path)"
    roles = (("profile", "Profile", ("Edge", "Body"), 1), ("path", "Axis edge or path", ("Edge", "Body"), 1))
    instructions = ("Extrude: along the profile's normal or an axis. Revolve: about X / Y / Z, or about a second "
                    "picked edge. Sweep: pick the profile, then the path.")

    def fields(self, picks):
        return (OptionField("kind", "Kind", "choice", p3.PROFILE_KINDS[0], p3.PROFILE_KINDS),
                OptionField("length", "Length", default=10.0, minimum=1e-6, help="Extrude distance"),
                OptionField("direction", "Direction", "choice", p3.EXTRUDE_DIRECTIONS[0], p3.EXTRUDE_DIRECTIONS,
                            help="Extrude direction; Normal is the profile's plane normal", remember=False),
                OptionField("axis", "Axis", "choice", "Z", ("X", "Y", "Z"),
                            help="Revolve axis when no axis edge is picked", remember=False),
                OptionField("angle", "Angle", "angle", 360.0, minimum=0.001, maximum=360.0),
                OptionField("symmetric", "Both sides (symmetric)", "bool", False),
                OptionField("frenet", "Frenet frame", "bool", False, help="Sweep: keep the Frenet frame"))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        shown = {"extrude": ("length", "direction", "symmetric"), "revolve": ("axis", "angle", "symmetric"),
                 "sweep": ("frenet",)}
        every = ("length", "direction", "axis", "angle", "symmetric", "frenet")
        _toggle(dock, "kind", lambda label: (shown[label.lower()], every))
        _length_arrow(dock, picks)
        super().opened(dock, picks)

    def payload(self, picks, values):
        return p3.profile(picks, values)


def _length_arrow(dock, picks):  # pragma: no cover - GUI
    """BUG-5192: the Length arrow runs the way the extrude grows (`CAD.SURFACE.PROFILE`), from the profile to the
    surface's far edge; before, it took the pick's normal and lay flat on a surface going up."""
    from foamcad.cad.surface_create import AXES, curve_of, plane_normal  # noqa: PLC0415

    def frame(_handle, name):
        try:
            values = dock._foamcad_values()
            if name != "length" or str(values["kind"]).lower() != "extrude":
                return None
            ref = str(values.get("profile") or "")
            obj_name, _, sub = ref.partition(".")
            obj = FoamApp.ActiveDocument.getObject(obj_name)
            wire = curve_of([(obj, [sub])], True)
            direction = str(values["direction"])
            unit = plane_normal(wire) if direction == "Normal" else tuple(float(a == direction) for a in AXES)
            start = wire.Edges[0].valueAt(sum(wire.Edges[0].ParameterRange) / 2.0)
            unit = FoamApp.Vector(*unit)
            if values.get("symmetric"):  # half the length each way: the arrow's tip stays on the far edge
                start -= unit * (float(p3.mm(values["length"]).value) / 2.0)
            return tuple(start), tuple(unit)
        except Exception:  # noqa: BLE001 - no profile yet, or one with no normal: the preview says so
            return None

    dock._foamcad_frame = frame

    def moved(*_args):
        handle = getattr(dock, "_foamcad_handle", None)
        if handle is not None:
            handle.rebuild()

    for name, signal in (("kind", "currentIndexChanged"), ("symmetric", "toggled"), ("profile", "textChanged")):
        getattr(dock._foamcad_fields[name][0], signal).connect(moved)
    moved()


class SurfaceUntrim(_SurfaceTool):
    operation_id = "CAD.SURFACE.UNTRIM"
    menu_text = "Untrim"
    tool_tip = "Restore a trimmed face to its natural surface, or remove its holes or one hole"
    icon_key = "removeholes"
    pick_hint = "pick the face (and, for one hole, an edge of it)"

    def fields(self, picks):
        default = p3.UNTRIM_MODES[0]
        try:  # a plane, cylinder... has no finite natural boundary: its holes are what Untrim removes
            name, _, sub = f"{picks[0][0]}.{picks[0][1]}".partition(".")
            shape = FoamApp.ActiveDocument.getObject(name).Shape
            surface = (shape.getElement(sub) if sub else shape.Faces[0]).Surface
            if any(abs(x) > 1e7 for x in surface.bounds()):
                default = p3.UNTRIM_MODES[1]
        except Exception:  # noqa: BLE001 - not a face: the default stands
            pass
        return (OptionField("mode", "Remove", "choice", default, p3.UNTRIM_MODES),
                OptionField("margin", "Reach beyond face", default=0.0, minimum=0.0,
                            help="All, on an unbounded surface (plane, cylinder, cone): mm of natural surface kept "
                                 "around the face; 0 is a tenth of its diagonal"))

    def payload(self, picks, values):
        return p3.untrim(picks, values)


class SurfaceDeleteFace(_SurfaceTool):
    operation_id = "CAD.SURFACE.DELETE_FACE"
    menu_text = "Delete Face and Patch"
    tool_tip = "Delete faces of a surface body and patch the opening"
    icon_key = "cap"
    pick_hint = "pick the faces of the surface body to delete"
    instructions = ("Auto patches a four-edge opening tangent to its neighbours (G1) and any other opening with a "
                    "plate fill; the gap to the neighbours is reported.")

    def fields(self, picks):
        return (OptionField("patch", "Patch", "choice", p3.PATCH_MODES[0], p3.PATCH_MODES),
                OptionField("continuity", "Continuity", "choice", "G1", ("G0", "G1"),
                            help="With the neighbouring faces, for a boundary patch"),
                OptionField("poles", "Poles", "int", 12, minimum=4, maximum=60, group="Fit"),
                OptionField("tolerance", "Tolerance", default=0.01, minimum=1e-6, group="Fit"))

    def payload(self, picks, values):
        return p3.delete_face(picks, values)


class SurfaceRebuild(_SurfaceTool):
    operation_id = "CAD.SURFACE.REBUILD"
    menu_text = "Rebuild Surface"
    tool_tip = "Re-fit a face to a chosen pole count and degree, with the deviation measured"
    icon_key = "simplify"
    pick_hint = "pick the untrimmed face to rebuild"

    def fields(self, picks):
        poles, degree = (6, 6), (3, 3)
        try:
            name, _, sub = f"{picks[0][0]}.{picks[0][1]}".partition(".")
            shape = FoamApp.ActiveDocument.getObject(name).Shape
            surface = (shape.getElement(sub) if sub else shape.Faces[0]).Surface
            poles = (surface.NbUPoles, surface.NbVPoles)
            degree = (surface.UDegree, surface.VDegree)
        except Exception:  # noqa: BLE001 - not a B-spline: the defaults stand
            pass
        return (OptionField("u_poles", "u poles", "int", poles[0], minimum=2, maximum=60),
                OptionField("v_poles", "v poles", "int", poles[1], minimum=2, maximum=60),
                OptionField("u_degree", "u degree", "int", degree[0], minimum=1, maximum=9),
                OptionField("v_degree", "v degree", "int", degree[1], minimum=1, maximum=9),
                OptionField("tolerance", "Max deviation", default=0.0, minimum=0.0,
                            help="Refuse a rebuild deviating more than this (mm); 0 accepts any and reports it"),
                *(OptionField("lock_" + side, label, "choice", "none", ("none", "G0", "G1", "G2"),
                              group="Keep continuity",
                              help="BUG-932: this side keeps G0 / G1 / G2 with the face it shared it with "
                                   "(the boundary pole rows are solved first; refused when the poles cannot)")
                  for side, label in (("u0", "u start"), ("u1", "u end"), ("v0", "v start"), ("v1", "v end"))))

    def payload(self, picks, values):
        return p3.rebuild(picks, values)


class SurfaceToNurbs(_SurfaceTool):
    operation_id = "CAD.SURFACE.TO_NURBS"
    menu_text = "Convert to NURBS"
    tool_tip = "Convert the picked faces to B-spline surfaces (the shape is unchanged)"
    icon_key = "skinterp"
    pick_hint = "pick faces or surface bodies"

    def payload(self, picks, values):
        return p3.to_nurbs(picks, values)


class SurfaceOrient(_SurfaceTool):
    operation_id = "CAD.SURFACE.ORIENT"
    menu_text = "Flip / Unify Normals"
    tool_tip = "Flip the normals of the picked faces, or unify a connected surface to its first face"
    icon_key = "orientfix"
    pick_hint = "pick faces or surface bodies"

    def fields(self, picks):
        return (OptionField("action", "Action", "choice", p3.ORIENT_ACTIONS[0], p3.ORIENT_ACTIONS),)

    def payload(self, picks, values):
        return p3.orient(picks, values)


COMMANDS = {
    "FoamCAD_SurfaceBoundary": SurfaceBoundary,
    "FoamCAD_SurfaceRuled": SurfaceRuled,
    "FoamCAD_SurfacePlanar": SurfacePlanar,
    "FoamCAD_SurfaceProfile": SurfaceProfile,
    "FoamCAD_SurfaceUntrim": SurfaceUntrim,
    "FoamCAD_SurfaceDeleteFace": SurfaceDeleteFace,
    "FoamCAD_SurfaceRebuild": SurfaceRebuild,
    "FoamCAD_SurfaceToNurbs": SurfaceToNurbs,
    "FoamCAD_SurfaceOrient": SurfaceOrient,
}
