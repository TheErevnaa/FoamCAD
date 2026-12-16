# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 D3 (P29-171): the link-array tools of the Pattern group.

* **Link Linear Array** (``CAD.PATTERN.LINK_LINEAR``), **Link Circular Array** (``LINK_CIRCULAR``), **Link Path
  Array** (``LINK_PATH``), **Link Point Array** (``LINK_POINT``): repeat the selected solid as link instances (one
  shape, shown N times). The options panel holds every key of the operation; spacing, angle and the centre are on-view
  handles (the options host's parameter handles), the preview updates live, Esc cancels and Done commits one undo
  step, as Linear / Circular Pattern.
* **Suppress Instances** (``LINK_SUPPRESS``): select instances of a link array in the view (or type their numbers)
  and suppress them, or switch them back on.
* **Edit Link Array** (``LINK_EDIT``): change the counts, spacing, angle or alignment of the selected link array;
  suppressed instances keep their place.

Found by the ``commands_*`` family discovery. Its operations are in the capability matrix, the facade spec and the
CAD handler table, and its entries sit in the Pattern split-button menu (lane-D port note, PLAN-029).
"""

from __future__ import annotations

import FoamApp
import FoamGui
from foamcad.cad import link_array

try:  # pragma: no cover - whichever layout the runtime uses
    from .commands import (CIRCULAR_WORLD_AXES, LateCentroid, _SelectionCommand, _named, _picked_refs,
                           circular_axis_refs, circular_centre_param, invoke, preview, straight_refs)
    from .statusbar import user_error
except ImportError:  # pragma: no cover
    from commands import (CIRCULAR_WORLD_AXES, LateCentroid, _SelectionCommand, _named,  # type: ignore[no-redef]
                          _picked_refs, circular_axis_refs, circular_centre_param, invoke, preview, straight_refs)
    from statusbar import user_error  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _blank_skip(values):
    values = _named(values)
    if not str(values.get("skip", "")).strip():
        values.pop("skip", None)
    return values


def linear_params(values) -> dict:
    """The Link Linear Array form's values as CAD.PATTERN.LINK_LINEAR keys (pure apart from tr)."""
    values = _blank_skip(values)
    if values.get("axis2") == "None":
        for key in ("axis2", "count2", "spacing2"):
            values.pop(key, None)
    return values


def _base_of(selection):
    base = selection[0]
    if link_array.kind_of(base):
        user_error(tr("[FoamCAD] %s is already a link array; use Edit Link Array\n") % base.Label)
        return None
    return base


def _open(tool, title, operation, fields, params, base, preview_params=None, prompt="",
          late=None):  # pragma: no cover - GUI
    from .options_host import show_options

    def apply(values):
        start = lambda: invoke(operation, base=base, **params(values))  # noqa: E731
        return late.commit(operation, start) if late is not None else start()  # BUG-2349: never waits here

    return show_options(
        "Pattern", title, fields, apply,
        preview=lambda values: preview(operation, base=base, **(preview_params or params)(values)),
        prompt=prompt,
    )


class LinkLinearArray(_SelectionCommand):
    operation_id = "CAD.PATTERN.LINK_LINEAR"
    menu_text = "Link Linear Array"
    tool_tip = "Repeat the selected solid as link instances along an axis (and a second one): one shape, N views"
    icon_key = "dfarray"  # stock Draft array icon (icon_map)
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection or (base := _base_of(selection)) is None:
            return
        from .options_host import OptionField

        edges = straight_refs(_picked_refs("Edge"))
        size = base.Shape.BoundBox
        fields = (
            OptionField("count", "Count", "int", 3, minimum=1, maximum=link_array.MAX_INSTANCES, remember=False),
            OptionField("spacing", "Spacing", default=round(max(size.XLength, 1.0) * 1.5, 3), remember=False),
            OptionField("axis", "Axis", "choice", edges[0] if edges else "X", edges + ("X", "Y", "Z"),
                        help="X/Y/Z, or a straight edge picked with the solid", remember=False),
            OptionField("axis2", "Second direction", "choice", "None", edges + ("None", "X", "Y", "Z"),
                        group="Second direction", help="A second direction makes a grid", remember=False),
            OptionField("count2", "Count 2", "int", 2, minimum=1, maximum=link_array.MAX_INSTANCES,
                        group="Second direction", remember=False),
            OptionField("spacing2", "Spacing 2", default=round(max(size.YLength, 1.0) * 1.5, 3),
                        group="Second direction", remember=False),
            OptionField("skip", "Suppressed instances", "text", "", group="Instances",
                        help="Instance numbers to create suppressed, counted row by row from the seed (0), "
                             "e.g. 2, 5-7"),
            OptionField("expand", "Show instances in the tree", "bool", False, group="Instances"),
            OptionField("name", "Name", "text", ""),
        )
        _open(self, "Link Linear Array", self.operation_id, fields, linear_params, base.Name,  # i18n-ok: translated title (show_options)
              prompt=tr("Set the axis, count and spacing."))


class LinkCircularArray(_SelectionCommand):
    operation_id = "CAD.PATTERN.LINK_CIRCULAR"
    menu_text = "Link Circular Array"
    tool_tip = "Repeat the selected solid as link instances about an axis: one shape, N views"
    icon_key = "dfpolararray"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection or (base := _base_of(selection)) is None:
            return
        from .options_host import OptionField

        axes = circular_axis_refs(_picked_refs("Edge") + _picked_refs("Face", skip=(base.Name,)), base.Name, False)
        late = LateCentroid([base.Shape])  # BUG-4475: the centroid lands after the card opens
        centre = late.first
        fields = (
            OptionField("count", "Count", "int", 6, minimum=2, maximum=link_array.MAX_INSTANCES, remember=False),
            OptionField("angle", "Total angle", "angle", 360.0, minimum=-360.0, maximum=360.0, remember=False),
            OptionField("axis", "Axis", "choice", axes[0] if axes else "Z", axes + tuple(CIRCULAR_WORLD_AXES),
                        help="X/Y/Z through the Centre, or a straight or circular edge or a cylindrical face "
                             "picked with the solid", remember=False),
            OptionField("centre_x", "Centre X", "length", centre[0], remember=False),
            OptionField("centre_y", "Centre Y", "length", centre[1], remember=False),
            OptionField("centre_z", "Centre Z", "length", centre[2], remember=False),
            OptionField("skip", "Suppressed instances", "text", "", group="Instances",
                        help="Instance numbers to create suppressed, counted from the seed (0), e.g. 2, 4"),
            OptionField("expand", "Show instances in the tree", "bool", False, group="Instances"),
            OptionField("name", "Name", "text", ""),
        )

        def params(values, wait=True):
            return circular_centre_param(late.settle(_blank_skip(values)) if wait else _blank_skip(values), False)

        shown = lambda values: params(values, wait=False)  # noqa: E731 - the preview never waits (BUG-4475)
        dock = _open(self, "Link Circular Array", self.operation_id, fields, params, base.Name, shown,  # i18n-ok: translated title (show_options)
                     prompt=tr("Choose the axis, then set the count and angle."), late=late)
        if dock is not None:
            axis_box = dock._foamcad_fields["axis"][0]

            def show_centre(*_):
                for name in ("centre_x", "centre_y", "centre_z"):
                    dock._foamcad_show_field(name, axis_box.currentText() in CIRCULAR_WORLD_AXES)

            axis_box.currentIndexChanged.connect(show_centre)
            show_centre()
            late.fill(dock, dock.request_preview)


def _two_picks(command, what):  # pragma: no cover - GUI
    """(base, reference) from the selection: the solid first, then the curve or point source."""
    selection = command._selected()
    if not selection:
        return None, None
    if len(selection) < 2:
        user_error(tr("[FoamCAD] %s: select the solid, then %s\n") % (tr(command.menu_text), tr(what)))
        return None, None
    base = _base_of(selection)
    return base, selection[1]


class LinkPathArray(_SelectionCommand):
    operation_id = "CAD.PATTERN.LINK_PATH"
    menu_text = "Link Path Array"
    tool_tip = "Repeat the selected solid as link instances along the second pick (a curve or one of its edges)"
    icon_key = "dfpatharray"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        base, path = _two_picks(self, "the path")
        if base is None:
            return
        from .options_host import OptionField

        edges = tuple(ref for ref in _picked_refs("Edge") if ref.partition(".")[0] == path.Name)
        fields = (
            OptionField("count", "Count", "int", 4, minimum=2, maximum=link_array.MAX_INSTANCES, remember=False),
            OptionField("reference", "Path", "choice", edges[0] if len(edges) == 1 else path.Name,
                        (path.Name,) + edges, help="The whole object, or one picked edge of it", remember=False),
            OptionField("align", "Follow the path tangent", "bool", False, remember=False),
            OptionField("skip", "Suppressed instances", "text", "", group="Instances",
                        help="Instance numbers to create suppressed, in path order from 0, e.g. 0, 3"),
            OptionField("expand", "Show instances in the tree", "bool", False, group="Instances"),
            OptionField("name", "Name", "text", ""),
        )
        _open(self, "Link Path Array", self.operation_id, fields, _blank_skip, base.Name,  # i18n-ok: translated title (show_options)
              prompt=tr("Set the count of instances along the path."))


class LinkPointArray(_SelectionCommand):
    operation_id = "CAD.PATTERN.LINK_POINT"
    menu_text = "Link Point Array"
    tool_tip = "Put a link instance of the selected solid at each point of the second pick (a sketch, wire or points)"
    icon_key = "dfpointarray"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        base, points = _two_picks(self, "the points")
        if base is None:
            return
        from .options_host import OptionField

        fields = (
            OptionField("reference", "Points", "choice", points.Name, (points.Name,), remember=False),
            OptionField("skip", "Suppressed instances", "text", "", group="Instances",
                        help="Instance numbers to create suppressed, in point order from 0, e.g. 0, 3"),
            OptionField("expand", "Show instances in the tree", "bool", False, group="Instances"),
            OptionField("name", "Name", "text", ""),
        )
        _open(self, "Link Point Array", self.operation_id, fields, _blank_skip, base.Name,  # i18n-ok: translated title (show_options)
              prompt=tr("One instance is placed at each point."))


def array_in_selection(entries):
    """(array, its sub-element names) from unresolved selection entries, else (None, []).

    The default, resolved selection names the source object when an instance is picked ("2.Face1" of the
    array becomes "Face1" of the seed), so the sub-name path is walked here up to the first link array.
    """
    for entry in entries:
        found, rest = None, []
        for sub in list(entry.SubElementNames) or [""]:
            obj, parts = entry.Object, sub.split(".")
            while parts and not link_array.kind_of(obj):
                obj = obj.Document.getObject(parts.pop(0)) if len(parts) > 1 else None
                if obj is None:
                    break
            if obj is None or not link_array.kind_of(obj) or (found is not None and obj != found):
                continue
            found = obj
            if ".".join(parts):
                rest.append(".".join(parts))
        if found is not None:
            return found, rest
    return None, []


def _selected_array(command):  # pragma: no cover - GUI
    obj, subs = array_in_selection(FoamGui.Selection.getSelectionEx("", 0))
    if obj is not None:
        return obj, subs
    user_error(tr("[FoamCAD] %s: select a link array, or instances of one in the view\n") % tr(command.menu_text))
    return None, []


class LinkArraySuppress(_SelectionCommand):
    operation_id = "CAD.PATTERN.LINK_SUPPRESS"
    menu_text = "Suppress Instances"
    tool_tip = "Suppress the picked instances of a link array (or switch them back on): they leave the view and the shape"
    icon_key = "togglevisibility"
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        obj, subs = _selected_array(self)
        if obj is None:
            return
        from .options_host import OptionField, show_options

        kind = link_array.kind_of(obj)
        count, count2 = link_array.counts_of(obj, kind)
        picked = link_array.instances_from_subelements(subs, kind, count, count2)
        current = link_array.suppressed_of(obj)
        restore = bool(picked) and set(picked) <= set(current)
        fields = (
            OptionField("instances", "Instances", "text", ", ".join(str(n) for n in picked),
                        help="Instance numbers, e.g. 2, 5-7; picking instances in the view fills it",
                        remember=False),
            OptionField("suppressed", "Suppress (off: switch back on)", "bool", not restore, remember=False),
        )
        show_options(
            "Pattern", tr("Suppress Instances of %s") % obj.Label, fields,
            lambda values: invoke(self.operation_id, array=obj.Name, **values),
            instructions=tr("Suppressed now: %s") % (", ".join(str(n) for n in current) or tr("none")),
            prompt=tr("Type the instance numbers, or pick instances in the view."),
        )


class LinkArrayEdit(_SelectionCommand):
    operation_id = "CAD.PATTERN.LINK_EDIT"
    menu_text = "Edit Link Array"
    tool_tip = "Change the counts, spacing, angle or alignment of the selected link array"
    icon_key = "pastelinked"  # stock Link icon
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        obj, _subs = _selected_array(self)
        if obj is not None:
            open_link_array_edit(obj)


def open_link_array_edit(obj, _stored=None):  # pragma: no cover - GUI
    """The Edit Link Array form on ``obj`` (the command, and a double-click on the array: BUG-4038)."""
    from .options_host import OptionField, show_options

    operation = LinkArrayEdit.operation_id
    kind = link_array.kind_of(obj)
    count, count2 = link_array.counts_of(obj, kind)
    fields = edit_fields(OptionField, obj, kind, count, count2)

    def params(values):
        return {key: value for key, value in values.items() if key in link_array.EDIT_KEYS[kind] + ("expand",)}

    return show_options(
        "Pattern", tr("Edit %s") % obj.Label, fields,
        lambda values: invoke(operation, array=obj.Name, **params(values)),
        preview=lambda values: preview(operation, array=obj.Name, **params(values)),
        prompt=tr("Change the counts, spacing, angle or alignment."),
    )


def edit_fields(OptionField, obj, kind, count, count2):  # noqa: N803 - the options host's class
    """The Edit Link Array form for ``kind``, opened at the array's current values."""
    expand = OptionField("expand", "Show instances in the tree", "bool", bool(obj.ExpandArray), remember=False)
    if kind == "linear":
        return (
            OptionField("count", "Count", "int", count, minimum=1, maximum=link_array.MAX_INSTANCES, remember=False),
            OptionField("spacing", "Spacing", default=round(obj.IntervalX.Length, 6), remember=False),
            OptionField("count2", "Count 2", "int", count2, minimum=1, maximum=link_array.MAX_INSTANCES,
                        remember=False),
            OptionField("spacing2", "Spacing 2", default=round(obj.IntervalY.Length, 6), remember=False),
            expand,
        )
    if kind == "circular":
        return (
            OptionField("count", "Count", "int", count, minimum=2, maximum=link_array.MAX_INSTANCES, remember=False),
            OptionField("angle", "Total angle", "angle", float(obj.Angle), minimum=-360.0, maximum=360.0,
                        remember=False),
            expand,
        )
    if kind == "path":
        return (
            OptionField("count", "Count", "int", count, minimum=2, maximum=link_array.MAX_INSTANCES, remember=False),
            OptionField("align", "Follow the path tangent", "bool", bool(obj.Align), remember=False),
            expand,
        )
    return (expand,)


COMMANDS: dict[str, type] = {
    "FoamCAD_LinkLinearArray": LinkLinearArray,
    "FoamCAD_LinkCircularArray": LinkCircularArray,
    "FoamCAD_LinkPathArray": LinkPathArray,
    "FoamCAD_LinkPointArray": LinkPointArray,
    "FoamCAD_LinkArraySuppress": LinkArraySuppress,
    "FoamCAD_LinkArrayEdit": LinkArrayEdit,
}


def is_link_array(obj) -> bool:
    return bool(link_array.kind_of(obj))


def _register_link_array_editor():  # BUG-4038: a double-click on a link array opens Edit Link Array
    try:
        from .feature_edit import register_editor
    except ImportError:  # pragma: no cover - standalone adapter audits
        return
    register_editor(LinkArrayEdit.operation_id, (), panel=open_link_array_edit, matches=is_link_array)


_register_link_array_editor()
