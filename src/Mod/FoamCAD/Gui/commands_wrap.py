# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wrap Envelope (CF-5 / CR-13): the Prepare-tab route to PREP.WRAP.ENVELOPE.

Stops at ``commands.invoke``: selection and the option form live here; the voxel wrap, the
passage test, the deviation and the memory budget stay behind the facade. The result is a
tessellated envelope, never an analytic B-Rep, and the panel says so.
"""

from __future__ import annotations

import FoamGui
from foamcad.facade import Quantity

try:
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error  # type: ignore[no-redef]

try:
    from .commands import _FoamCADCommand, invoke, preview, show_result_in_inspect
    from .options_host import OptionField, show_options
    from .panel_wrap import WrapPanel, passage_params, report_from
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from commands import _FoamCADCommand, invoke, preview, show_result_in_inspect  # type: ignore
    from options_host import OptionField, show_options  # type: ignore
    from panel_wrap import WrapPanel, passage_params, report_from  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def invoke_then(command_id, then, **params):
    """`invoke` with the follow-up in `then(result)`, run once the command committed (PLAN-019 P3).

    Goes through `family_async.call` with this module's own `invoke`, so a test that replaces it still takes effect.
    """
    try:
        from .family_async import call
    except ImportError:  # pragma: no cover - flat import path
        from family_async import call  # type: ignore[no-redef]
    return call(invoke, command_id, then, **params)



def _targets():
    """Selected bodies and meshes (anything with a shape or a mesh)."""
    found = []
    for selected in FoamGui.Selection.getSelectionEx():
        obj = selected.Object
        if obj.Name not in [o.Name for o in found] and (
                obj.isDerivedFrom("Mesh::Feature") or obj.isDerivedFrom("Part::Feature")):
            found.append(obj)
    return found


def default_resolution(objects) -> float:
    """A first-run resolution: about 1/80 of the selection's bounding diagonal, rounded."""
    diag = 0.0
    for obj in objects:
        box = obj.Mesh.BoundBox if obj.isDerivedFrom("Mesh::Feature") else obj.Shape.BoundBox
        diag = max(diag, box.DiagonalLength)
    return float("%.1g" % max(diag / 80.0, 1e-3))


def wrap_params(values, targets, entries) -> dict:
    """PREP.WRAP.ENVELOPE parameters from the form. Zero advanced values mean "the default"."""
    params = {
        "targets": list(targets),
        "resolution": Quantity(float(values["resolution"]), "mm"),
        "gap_close": Quantity(float(values.get("gap_close") or 0.0), "mm"),
    }
    if entries:
        params["passages"] = passage_params(entries)
    budget = float(values.get("memory_budget_mb") or 0.0)
    if budget > 0:
        params["memory_budget_mb"] = int(round(budget))  # an int: a bare float fails Contract A.3
    deviation = float(values.get("max_deviation") or 0.0)
    if deviation > 0:
        params["max_deviation"] = Quantity(deviation, "mm")
    # PLAN-024 3-G: result name, representation and the STL hand-off file.
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    representation = str(values.get("representation") or "auto")
    if representation != "auto":
        params["representation"] = representation
    path = str(values.get("export_path") or "").strip()
    if path:
        params["export_path"] = path
        params["overwrite"] = bool(values.get("overwrite", False))
    return params


#: PREP.WRAP.ENVELOPE `representation` values (prep.wrap.REPRESENTATIONS).
WRAP_REPRESENTATIONS = ("auto", "shell", "mesh")


def wrap_output_fields():
    """The envelope's name, representation and optional STL file (Advanced)."""
    return (
        OptionField("name", "Envelope name", "text", "Envelope", group="Advanced"),
        OptionField("representation", "Representation", "choice", "auto", WRAP_REPRESENTATIONS, group="Advanced",
                    help="auto: a shell of triangles up to 6000 triangles, a mesh object above; shell or mesh "
                         "forces one."),
        OptionField("export_path", "Also write STL", "path", "", path_mode="save", filters="STL (*.stl)",
                    folder_key="wrap", group="Advanced",
                    help="Writes the envelope as a binary STL here on Enter (never by the preview). "
                         "Empty writes no file."),
        OptionField("overwrite", "Replace existing file", "bool", False, group="Advanced"),
    )


class PrepWrap(_FoamCADCommand):
    operation_id = "PREP.WRAP.ENVELOPE"
    icon_key = "wrapenv"
    menu_text = "Wrap Envelope"
    tool_tip = (
        "Wrap the selected bodies or meshes into one watertight, outward-oriented faceted envelope: "
        "gaps are bridged, overlaps merged, facet orientation ignored. Protected passages must stay "
        "open or the wrap fails naming them. The result is tessellated, not an analytic B-Rep."
    )

    def Activated(self):  # pragma: no cover - GUI
        objects = _targets()
        if not objects:
            user_error(tr("[FoamCAD] select the bodies or meshes to wrap\n"))
            return None
        names = [o.Name for o in objects]
        state = {"panel": None, "dock": None}

        def request():
            dock = state["dock"]
            if dock is not None:
                dock._foamcad_request_preview()

        def header(body):
            state["panel"] = WrapPanel(body, request)
            return state["panel"].widget

        def params(values):
            return wrap_params(dict(values), names, state["panel"].passage_entries())

        def check(values):
            result = preview(self.operation_id, **params(values))
            if result is not None and report_from(result) is not None:
                state["panel"].show_report(result)
            return result

        def apply(values):
            def done(result):
                if result is not None and report_from(result) is not None:
                    state["panel"].show_report(result)
                    show_result_in_inspect("Wrap Envelope", result)

            return invoke_then(self.operation_id, done, **params(values))

        fields = (
            OptionField("resolution", "Resolution (mm)", "number", default_resolution(objects), minimum=1e-4,
                        help="Voxel size: the finest feature the envelope resolves. Channels narrower than "
                        "about four resolutions close."),
            OptionField("gap_close", "Gap close (mm)", "number", 0.0, minimum=0.0,
                        help="Gaps between facets up to this size are bridged (never less than two resolutions)."),
            OptionField("memory_budget_mb", "Memory budget (MB)", "number", 1024.0, minimum=16.0, group="Advanced",
                        help="A grid that would exceed it is refused with a workable resolution suggested."),
            OptionField("max_deviation", "Maximum deviation, mm (0 = the closing bound)", "number", 0.0,
                        minimum=0.0, group="Advanced"),
        ) + wrap_output_fields()
        dock = show_options(
            "WrapEnvelope", self.menu_text, fields, apply, preview=check, header=header,
            instructions=tr("Add the passages that must stay open (a cooling channel, a port), then press "
            "Enter. Enter commits one undo step and keeps the originals; Esc cancels. The envelope is "
            "tessellated: converting it to a solid is a separate step."),
            prompt=tr("Add the passages that must stay open, then press Enter."),
        )
        state["dock"] = dock
        if dock is not None:
            dock._foamcad_preview_done = lambda outcome: (
                report_from(outcome) is not None and state["panel"].show_report(outcome))
        return dock


COMMANDS = {
    "FoamCAD_PrepWrap": PrepWrap,
}

PREPARE_WRAP_TOOLBAR = ("FoamCAD_PrepWrap",)
