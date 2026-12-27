# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1: Boundary Boss, Rib, Thread, Scale, Split Line, Dome and Wrap on the Design tab.

Each tool reads what is picked, opens one options panel with defaults (and a "More" drawer for the advanced
values), previews live, and commits one facade operation on Done / Enter, so one undo step; Esc closes the panel
without touching the model. ``solid_feature_params`` decides what the panel means as parameters, the handler
behind the Facade decides what the geometry means.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error  # type: ignore[no-redef]

try:
    from .commands import _SelectionCommand, _picked_refs, invoke, preview
    from .options_host import OptionField, show_options
    from . import solid_feature_params as sp
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from commands import _SelectionCommand, _picked_refs, invoke, preview  # type: ignore
    from options_host import OptionField, show_options  # type: ignore
    import solid_feature_params as sp  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _is_profile(obj) -> bool:
    """A sketch, wire or curve: an object whose shape has edges but no solid."""
    if obj.TypeId.startswith("Sketcher::"):
        return True
    shape = getattr(obj, "Shape", None)
    return shape is not None and not shape.isNull() and not shape.Solids and not shape.Faces and bool(shape.Edges)


def _solids_and_profiles(selection):
    solids = [o for o in selection if not _is_profile(o)]
    profiles = [o for o in selection if _is_profile(o)]
    return solids, profiles


def solid_pick_name(obj) -> str:
    """BUG-3853: a picked PartDesign tip feature ("Hole004") stands for its Body ("Body001"); else the object."""
    try:
        parent = obj.getParentGeoFeatureGroup()
    except Exception:  # noqa: BLE001 - objects without a geo group
        parent = None
    if parent is not None and getattr(parent, "TypeId", "") == "PartDesign::Body" and getattr(parent, "Tip", None) is obj:
        return parent.Name
    return obj.Name


def _face_pick(command):
    """The single picked face "Obj.FaceN", or None after telling the user what to pick."""
    faces = _picked_refs("Face")
    if len(faces) != 1:
        user_error(tr("[FoamCAD] %s: pick one face (%d picked)\n") % (command.menu_text, len(faces)))
        return None
    return faces[0]


class _FeatureTool(_SelectionCommand):
    """Shared tail: the panel, its preview and its commit."""

    required_selection = None
    panel_title = ""
    prompt = ""
    instructions = ""

    def open_panel(self, fields, make_params, instructions=""):  # pragma: no cover - GUI
        def apply(values):
            return invoke(self.operation_id, **make_params(values))

        def show(values):
            return preview(self.operation_id, **make_params(values))

        return show_options(self.panel_title or self.menu_text, self.menu_text, fields, apply, preview=show,
                            instructions=instructions or tr(self.instructions),
                            prompt=tr(self.prompt))


class BoundaryBoss(_FeatureTool):
    operation_id = "CAD.BOUNDARY.BOSS"
    menu_text = "Boundary Boss"
    tool_tip = "A solid through two or more closed sections (with optional guide curves), or closed from boundary loops"
    icon_key = "boundaryboss"
    prompt = "Select the section sketches in order, then choose the result."
    instructions = ("Select the closed section sketches in order (or the boundary loops), then choose a new solid, "
                    "a boss fused into a solid, or a cut. Guides are checked against the result, not interpolated.")

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        solids, profiles = _solids_and_profiles(selection)
        sections = tuple(o.Name for o in profiles)
        target = solids[0].Name if solids else ""
        fields = (
            # A2-03: the sections (in pick order), the target and the guides are pick boxes.
            OptionField("sections", "Sections", "pick", sections, kinds=("Body",),
                        help="The closed section sketches in order, or the boundary loops"),
            OptionField("mode", "Build from", "choice", "sections", sp_modes("boundary"),
                        help="sections: loft through the closed profiles; boundaries: close a solid from loops"),
            OptionField("result", "Result", "choice", "boss" if target else "base", ("base", "boss", "cut"),
                        help="base: a new solid; boss: fuse into the solid; cut: remove from it"),
            OptionField("ruled", "Ruled", "bool", False, help="Straight segments between sections"),
            OptionField("target", "Target solid", "pick", target, kinds=("Body",), limit=1, group="More",
                        help="Needed for boss and cut: the solid to fuse into or cut from"),
            OptionField("guides", "Guide curves", "pick", (), kinds=("Body",), group="More",
                        help="Curves that should run along the result; verified, not interpolated"),
            OptionField("guide_tolerance", "Guide tolerance", default=0.01, minimum=0.0001, group="More",
                        help="Largest distance a guide may be from the result before it is refused"),
            OptionField("name", "Name", "text", "BoundaryBoss", group="More"),
        )
        self.open_panel(fields, lambda v: sp.boundary_params(v, sp._names(v.get("sections", ())), target))


_MODES = {"boundary": ("sections", "boundaries"), "split": ("project", "intersect", "silhouette"),
          "wrap": ("emboss", "deboss", "scribe")}


def sp_modes(kind):
    return _MODES[kind]


class Rib(_FeatureTool):
    operation_id = "CAD.RIB"
    menu_text = "Rib"
    tool_tip = "Grow a web of a set thickness from an open sketch profile until it meets the solid"
    icon_key = "rib"
    pick_kinds = ("Body",)  # A2-03: armed, it waits for the solid and the profile (2B min_picks)
    min_picks = 2
    selection_hint = "the solid, then the open profile sketch"
    prompt = "Pick the solid and the open profile sketch, then set the thickness."
    instructions = ("Pick the solid and the open profile sketch, then set the web thickness. A closed outline is "
                    "not a rib: Pull its sketch region to add it as a block.")

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        solids, profiles = _solids_and_profiles(selection)
        fields = (
            OptionField("base", "Solid", "pick", solid_pick_name(solids[0]) if solids else "", kinds=("Body",), limit=1,
                        help="The solid the rib grows to"),
            OptionField("profile", "Profile", "pick", profiles[0].Name if profiles else "", kinds=("Body",),
                        limit=1, help="The open profile sketch"),
            OptionField("thickness", "Thickness", default=3.0, minimum=0.0001, help="Web thickness"),
            OptionField("direction", "Direction", "choice", "parallel", ("parallel", "normal"),
                        help="parallel: the web lies along the sketch plane; normal: thickness in the profile plane",
                        remember=False),
            OptionField("side", "Thickness side", "choice", "both", ("both", "one", "reverse"),
                        help="both: symmetric about the profile", remember=False),
            OptionField("draft", "Draft", "angle", 0.0, minimum=0.0, maximum=30.0, group="More",
                        help="Draft of each web wall, thicker toward the part (straight profiles)"),
            OptionField("extend", "Extend to part", "bool", True, group="More",
                        help="Extend the profile ends along their tangents so the rib reaches the part"),
            OptionField("flip", "Flip direction", "bool", False, group="More"),
            OptionField("name", "Name", "text", "Rib", group="More"),
        )
        self.open_panel(fields, lambda v: sp.rib_params(v, sp.picked(v.get("base"), tr("Solid"), "base"),
                                                        sp.picked(v.get("profile"), tr("Profile"), "profile")))


class Thread(_FeatureTool):
    operation_id = "CAD.THREAD"
    menu_text = "Thread"
    tool_tip = "Cut or grow a real helical thread on a picked cylinder face, or record it as a cosmetic thread"
    icon_key = "threadfeat"
    pick_kinds = ("Face",)  # A2-12: armed with nothing picked, it waits for the cylinder face
    selection_hint = "the cylinder face to thread"
    prompt = "Pick the cylinder face, then choose the thread size."
    instructions = ("Pick the cylinder face (a whole or partial one): a rod or boss gets an external thread, a "
                    "hole an internal one. Leave Size blank to take the ISO coarse thread that matches the diameter.")

    def Activated(self):  # pragma: no cover - GUI
        if not self._selected():
            return
        face = _face_pick(self)
        if face is None:
            return
        fields = (
            OptionField("size", "Size", "text", "", help="M8, M8x1.25, 1/4-20 ... blank: matched to the face"),
            OptionField("length", "Length", default=0.0, minimum=0.0, help="0: the whole face"),
            OptionField("hand", "Hand", "choice", "right", ("right", "left")),
            OptionField("cosmetic", "Cosmetic only", "bool", False,
                        help="Record the thread for drawings; the geometry is not changed"),
            OptionField("pitch", "Pitch", default=0.0, minimum=0.0, group="More",
                        help="0: the pitch of the designation (fine thread: type it)"),
            OptionField("runout", "Run-out", default=0.0, minimum=0.0,
                        help="The groove depth tapers to zero over this much of the far end; 0 cuts it square"),
            OptionField("tolerance_class", "Tolerance class", "text", "",
                        help="ISO 965 class recorded with the size: 6g for a bolt, 6H for a nut; blank: none"),
            OptionField("from_end", "Start from", "choice", "start", ("start", "end"), group="More", remember=False),
            OptionField("name", "Name", "text", "", group="More"),
        )
        self.open_panel(fields, lambda v: sp.thread_params(v, face))


#: D18: the datum coordinate systems Scale can be about (CAD.DATUM.CREATE kind lcs).
SCALE_FRAME_TYPES = ("PartDesign::CoordinateSystem", "Part::LocalCoordinateSystem", "App::LocalCoordinateSystem")
#: BUG-4090: datum geometry is never a body to scale; a coordinate system picked in the view arrives as one of these.
SCALE_DATUM_TYPES = ("App::Line", "App::Plane", "App::Point", "App::Origin", "Part::DatumLine", "Part::DatumPlane",
                     "Part::DatumPoint", "PartDesign::Line", "PartDesign::Plane", "PartDesign::Point")


def scale_split(selection):
    """BUG-4090: (frames, targets) of the Scale selection, object names. An axis, plane or origin point of a
    coordinate system (what a pick in the view selects) stands for that coordinate system; other datum geometry
    is left out (it was scaled as a body: OCCT failed on it, or the box was refused)."""
    frames, targets = [], []
    for obj in selection:
        if obj.TypeId in SCALE_FRAME_TYPES:
            frames.append(obj.Name)
        elif obj.TypeId in SCALE_DATUM_TYPES:
            frames.extend(o.Name for o in getattr(obj, "InList", ()) if o.TypeId in SCALE_FRAME_TYPES)
        else:
            targets.append(obj.Name)
    return list(dict.fromkeys(frames)), list(dict.fromkeys(targets))


class Scale(_FeatureTool):
    operation_id = "CAD.SCALE"
    menu_text = "Scale"
    tool_tip = "Scale selected bodies uniformly or per axis about a fixed point"
    icon_key = "scalebody"
    prompt = "Select the bodies, then set one factor, or three per axis."
    instructions = ("Select the bodies, then set one factor, or three for a per-axis scale (a per-axis scale turns curved "
                    "faces into B-splines; one factor keeps them analytic).")  # BUG-4191: says when, not a report

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        frames, targets = scale_split(selection)
        fields = (
            OptionField("factor", "Factor", "number", 2.0, minimum=0.0001, maximum=10000.0, handle_scale=0.5,
                        help="One factor on every axis (keeps analytic faces analytic)"),
            OptionField("factors", "Factors X, Y, Z", "text", "",
                        help="Blank: the uniform Factor. Three numbers, e.g. 1, 2, 3, scale per axis (faces become B-splines)"),
            # D18 (BUG-3723, SolidWorks parity): the fixed point is in view; Centroid keeps the body in place.
            OptionField("about", "Scale about", "choice", "Coordinate system" if frames else sp.SCALE_ABOUT[0],
                        sp.SCALE_ABOUT, remember=False,
                        help="The point that stays fixed: the centroid of the bodies, the centre of their bounding "
                             "box, the origin, a coordinate system (per-axis factors act along its axes) or an "
                             "anchor point"),
            OptionField("frame", "Coordinate system", "pick", frames[0] if frames else "", kinds=("Body",), limit=1,
                        takes_unarmed_pick=False, remember=False,
                        help="The datum coordinate system to scale about (pick it in the tree or the view)"),
            OptionField("anchor", "Anchor point", "pick", (0.0, 0.0, 0.0), kinds=("Point",), remember=False,
                        help="The fixed point: pick a vertex or a point, or type x, y, z in mm"),
            OptionField("copy", "Keep original", "bool", False, group="More"),
            OptionField("name", "Name", "text", "", group="More"),
        )
        dock = self.open_panel(fields, lambda v: sp.scale_params(v, targets))
        if dock is None:
            return
        about = dock._foamcad_fields["about"][0]

        def show_about(*_):
            dock._foamcad_show_field("frame", about.currentText() == "Coordinate system")
            dock._foamcad_show_field("anchor", about.currentText() == "Anchor point")

        about.currentIndexChanged.connect(show_about)
        show_about()


class SplitLine(_FeatureTool):
    operation_id = "CAD.SPLIT_LINE"
    menu_text = "Split Line"
    tool_tip = "Imprint a split or parting line on a solid's faces from a projected sketch, a plane or a silhouette"
    icon_key = "splitline"
    prompt = "Select the solid, then choose Project, Intersect or Silhouette."
    instructions = ("Select the solid; for Project also its sketch, for Intersect a face or a plane choice, for "
                    "Silhouette the view direction. The solid itself is not changed, its faces are split.")

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        solids, profiles = _solids_and_profiles(selection)
        target = solids[0].Name if solids else ""  # A2-03: else picked in the Solid box
        tool = profiles[0].Name if profiles else ""
        if not tool:
            others = [r for r in _picked_refs("Face", skip=(target,))]
            tool = others[0] if others else (solids[1].Name if len(solids) > 1 else "")
        faces = _picked_refs("Face", skip=tuple(o.Name for o in selection if o.Name != target))
        fields = (
            # A2-03: the solid, the sketch/face/body to cut with and the faces to split are pick boxes.
            OptionField("target", "Solid", "pick", target, kinds=("Body",), limit=1, help="The solid to split"),
            OptionField("tool", "Sketch, face or body", "pick", tool, kinds=("Body", "Face"), limit=1,
                        help="Project: the sketch or curve; Intersect: the face or body to cut with"),
            # 23A A4-file: the same default as CAD.SPLIT_LINE over MCP (project), whatever was picked first.
            OptionField("mode", "Method", "choice", "project", sp_modes("split")),
            OptionField("plane", "Cut with", "choice", "XY", ("XY", "XZ", "YZ", "Picked face or body"),
                        help="Intersect: a coordinate plane or the picked face or body", remember=False),
            OptionField("offset", "Plane offset", default=0.0, help="Intersect: distance of the plane from the origin"),
            OptionField("direction", "Direction", "text", "", help="X, Y, Z (signed) or x,y,z; blank: the default"),
            OptionField("through", "Both sides", "bool", False, group="More",
                        help="Project: also imprint on the faces turned away from the viewer"),
            OptionField("faces", "Only these faces", "pick", tuple(faces), kinds=("Face",), group="More",
                        help="Split only these faces of the solid; empty: every face"),
            OptionField("name", "Name", "text", "", group="More"),
        )
        self.open_panel(fields, lambda v: sp.split_params(v, sp.picked(v.get("target"), tr("Solid"), "target"),
                                                          str(v.get("tool") or "").strip(),
                                                          sp._names(v.get("faces", ()))))


class Dome(_FeatureTool):
    operation_id = "CAD.DOME"
    menu_text = "Dome"
    tool_tip = "Raise (or press in) a dome on a picked planar face"
    icon_key = "dome"
    pick_kinds = ("Face",)  # A2-12: armed with nothing picked, it waits for the planar face
    selection_hint = "the planar face to dome"
    prompt = "Pick a planar face without holes, then set the dome height."
    instructions = "Pick a planar face without holes, then set the dome height."

    def Activated(self):  # pragma: no cover - GUI
        if not self._selected():
            return
        face = _face_pick(self)
        if face is None:
            return
        fields = (
            OptionField("height", "Height", default=5.0, minimum=0.0001, help="Height above the face",
                        axis="normal"),  # BUG-5149: on the picked face, not along Z as a box's height
            OptionField("reverse", "Dent", "bool", False, help="Press the dome into the part"),
            OptionField("elliptical", "Elliptical", "bool", False, group="More",
                        help="Half-ellipsoid, tangent to the side wall, instead of a spherical cap"),
            OptionField("continuous", "Continuous", "bool", False, group="More",
                        help="Non-circular outlines: leave the outline tangent to the sides"),
            OptionField("name", "Name", "text", "", group="More"),
        )
        self.open_panel(fields, lambda v: sp.dome_params(v, face))


class Wrap(_FeatureTool):
    operation_id = "CAD.WRAP"
    menu_text = "Wrap"
    tool_tip = "Wrap a flat sketch onto a cylinder, cone or plane face as an emboss, a deboss or a scribed line"
    icon_key = "wrapsketch"
    pick_kinds = ("Face", "Body")  # A2-03: armed, it waits for the face and the sketch (2B min_picks)
    min_picks = 2
    selection_hint = "the cylinder, cone or plane face, then the flat sketch"
    prompt = "Pick the face and the flat sketch to wrap."
    instructions = ("Pick the cylinder, cone or plane face and select the flat sketch to wrap (its plane parallel to "
                    "the axis or face). Emboss raises it, deboss cuts it, scribe only splits the face.")

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        solids, profiles = _solids_and_profiles(selection)
        faces = _picked_refs("Face")
        fields = (
            OptionField("face", "Face", "pick", faces[0] if faces else "", kinds=("Face",), limit=1,
                        help="The cylinder, cone or plane face to wrap onto"),
            OptionField("sketch", "Sketch", "pick", profiles[0].Name if profiles else "", kinds=("Body",),
                        limit=1, help="The flat sketch to wrap"),
            OptionField("mode", "Mode", "choice", "emboss", sp_modes("wrap")),
            OptionField("depth", "Depth", default=1.0, minimum=0.0001, help="Emboss height or deboss depth (not scribe)"),
            OptionField("angle", "Turn about axis", "angle", 0.0, minimum=-360.0, maximum=360.0, group="More",
                        help="Cylinder and cone faces: turn the pattern about the axis"),
            OptionField("name", "Name", "text", "", group="More"),
        )
        self.open_panel(fields, lambda v: sp.wrap_params(v, sp.picked(v.get("face"), tr("Face"), "face"),
                                                         sp.picked(v.get("sketch"), tr("Sketch"), "sketch")))


COMMANDS = {
    "FoamCAD_BoundaryBoss": BoundaryBoss,
    "FoamCAD_Rib": Rib,
    "FoamCAD_Thread": Thread,
    "FoamCAD_Scale": Scale,
    "FoamCAD_SplitLine": SplitLine,
    "FoamCAD_Dome": Dome,
    "FoamCAD_Wrap": Wrap,
}
