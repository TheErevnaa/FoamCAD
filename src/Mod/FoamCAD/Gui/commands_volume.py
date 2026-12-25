# SPDX-License-Identifier: LGPL-2.1-or-later
"""Volume Extract with reviewed openings, seed pick and leak list (G1, CF-4 / CR-12).

The Volume Extract panel of `commands.ExtractInternal` (cap openings first, name
caps, seed point, largest gap) plus the review half in `volume_extract_panel`:
Detect openings, per-cap accept boxes, seed pick, leak list. The operation is the
same facade op (`CFD.EXTRACT_PREPARED`); the accepted ids travel as
`caps_accepted`. Discovered by `Gui.commands.discover_family_commands`.
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

import FoamApp
import FoamGui

try:  # pragma: no cover - depends on how FoamCAD put us on sys.path
    from .commands import (_SelectionCommand, extract_leak_params, invoke, preview, repair_budget_fields,
                           repair_budget_params)
    from .volume_extract_panel import VolumePanel
except ImportError:  # pragma: no cover
    from commands import (_SelectionCommand, extract_leak_params, invoke, preview,  # type: ignore
                          repair_budget_fields, repair_budget_params)
    from volume_extract_panel import VolumePanel  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def volume_extract_fields(seed=(0.0, 0.0, 0.0), openings=()):
    """The Volume Extract form (the review list is the panel header)."""
    from .options_host import OptionField

    return (
        OptionField("cap_openings", "Cap every open loop first", "bool", False,
                    help="Caps ALL free-edge loops (PREP.CAP_OPENING). Prefer ticking caps "
                         "in the list above, which caps only what you accept."),
        OptionField("name_caps", "Name caps from openings", "bool", False),
        # PLAN-024 3-G: the end faces of a closed solid duct (TI-E-003), now editable here.
        OptionField("openings", "Duct end faces", "pick", tuple(openings), kinds=("Face",), limit=0,
                    takes_unarmed_pick=False,
                    help="Planar end faces of a closed solid duct; each face's inner loops are sealed by a "
                         "plug for the extraction. Empty for surface walls."),
        OptionField("use_seed", "Seed point inside the fluid", "bool", False,
                    group="Leak detection",
                    help="Extract the connected fluid containing this point; find leaks "
                         "by connectivity from it."),
        OptionField("seed_x", "Seed X", default=seed[0], group="Leak detection"),
        OptionField("seed_y", "Seed Y", default=seed[1], group="Leak detection"),
        OptionField("seed_z", "Seed Z", default=seed[2], group="Leak detection"),
        OptionField("seeds", "More seed points (x, y, z; ...)", "text", "", group="Leak detection",
                    help="Further points, each inside a fluid region to keep, as 'x, y, z' in mm separated "
                         "by ';'. Every connected fluid holding a seed is extracted."),
        OptionField("use_outside", "Point outside the fluid", "bool", False, group="Leak detection",
                    help="With a seed: a leak is the seed's fluid reaching this point. Off uses the far field."),
        OptionField("outside_x", "Outside X", default=seed[0], group="Leak detection"),
        OptionField("outside_y", "Outside Y", default=seed[1], group="Leak detection"),
        OptionField("outside_z", "Outside Z", default=seed[2], group="Leak detection"),
        OptionField("leak_max_gap", "Largest gap to report as a leak", default=10.0,
                    minimum=0.0, group="Leak detection"),
        OptionField("tolerance", "Sew tolerance, mm (0 = default)", default=0.0,
                    minimum=0.0,
                    help="Joins a surface wall's edges closer than this before its openings are read, "
                         "so a hairline gap does not leave an open loop that no cap can bound. "
                         "Close gaps sets it for you."),
        OptionField("contact_tolerance", "Walls closer than this touch, mm (0 = default)", default=0.0,
                    minimum=0.0, group="Leak detection",
                    help="Distance below which two walls count as touching for leak detection."),
        OptionField("name", "Fluid body name", "text", "Fluid", group="Names",
                    help="Base name of the extracted fluid; an index is appended for several cavities."),
        OptionField("region_name", "Fluid region name", "text", "Fluid", group="Names",
                    help="Display name of the fluid volume region."),
    ) + repair_budget_fields(tolerance=False) + (
        OptionField(
            "classify_fluid", "Classify result as fluid", "bool", True,
            help="CFD.EXTRACT_INTERNAL always creates governed fluid-volume intent.",
            enabled=False,
        ),
    )


def parse_seed_points(text):
    """'x, y, z; x, y, z' -> [[x, y, z], ...] (mm); a malformed point is refused at the field."""
    from foamcad.cad.number_text import read_list
    from .options_host import FieldError

    points = []
    for chunk in str(text or "").replace("\n", ";").split(";"):
        if not chunk.strip():
            continue
        try:
            point = read_list(chunk, 3)
        except ValueError:
            point = []
        if len(point) != 3:
            raise FieldError("seeds", tr("'%s' is not a point; write x, y, z separated by ';'") % chunk.strip())
        points.append(point)
    return points


def volume_base_params(values) -> dict:
    """CFD.EXTRACT_PREPARED parameters of the Volume Extract form (the review list adds caps and ports)."""
    params = {
        "cap_openings": bool(values.get("cap_openings")),
        "name_caps": bool(values.get("name_caps")),
        **extract_leak_params(values),
    }
    openings = [str(ref).strip() for ref in values.get("openings") or () if str(ref).strip()]
    if openings:
        params["openings"] = openings
    sew = values.get("tolerance")
    if sew is not None and float(getattr(sew, "value", sew)) > 0:
        params["tolerance"] = sew  # 0 keeps the policy budget; detection and extraction sew alike
    seeds = parse_seed_points(values.get("seeds"))
    if seeds:
        params["seeds"] = seeds
    if values.get("use_outside"):
        params["outside"] = [values["outside_x"], values["outside_y"], values["outside_z"]]
    for key in ("name", "region_name"):
        text = str(values.get(key) or "").strip()
        if text:
            params[key] = text
    params.update(repair_budget_params(values))
    return params


def open_volume_extract(selection):  # pragma: no cover - GUI
    """Open the review panel on `selection` (objects); returns the dock."""
    from .options_host import show_options

    walls = [o.Name for o in selection]
    # Picked end faces of a closed solid duct are its openings (TI-E-003).
    openings = [
        f"{item.Object.Name}.{sub}"
        for item in FoamGui.Selection.getSelectionEx()
        for sub in item.SubElementNames if sub.startswith("Face")
    ]
    try:
        from foamcad.cad.partdesign import world_shape  # noqa: PLC0415

        centre = world_shape(selection[0]).BoundBox.Center
        seed = (centre.x, centre.y, centre.z)
    except Exception:  # noqa: BLE001 - a default seed is only a start
        seed = (0.0, 0.0, 0.0)
    fields = volume_extract_fields(seed, openings)

    holder = {}

    def base(values=None):
        values = values if values is not None else holder["dock"]._foamcad_values()
        return volume_base_params(values)

    def _validate(values):
        if values.get("name_caps") and not values.get("cap_openings"):
            raise RuntimeError(tr("Name caps from openings requires Cap every open loop first"))

    panel = VolumePanel(walls, invoke, base_params=lambda: base(), leak_params=extract_leak_params)

    def run(values):
        _validate(values)
        return call(invoke, "CFD.EXTRACT_PREPARED", panel.show_result, walls=list(walls), **base(values),
                      **panel.review_params())

    def preview_run(values):
        _validate(values)
        return preview("CFD.EXTRACT_PREPARED", walls=list(walls), **base(values),
                       **panel.review_params())

    dock = show_options(
        "Volume Extract", "Volume Extract", fields, run, preview=preview_run,
        header=panel.header,
        instructions=(
            tr("Detect openings, tick the caps to apply (nothing is capped for you), "
            "set a seed in the fluid, then Done. Check for leaks lists where the "
            "fluid escapes. Preview shows the complete cap and extract result; "
            "Done commits it as one undo operation, Esc cancels.")
        ),
        prompt=tr("Detect openings, tick the caps, set a seed in the fluid, then Done."),
    )
    if dock is not None:
        holder["dock"] = dock
        panel.bind(dock)
    return dock


class VolumeExtract(_SelectionCommand):
    operation_id = "CFD.EXTRACT_INTERNAL"
    menu_text = "Volume Extract"
    tool_tip = (
        "Extract the fluid enclosed by the selected walls. Detect openings and accept "
        "the caps you want, pick a seed point, and see where any leak is."
    )
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if selection:
            open_volume_extract(selection)


def openings_summary(payload) -> str:
    """D-B029-4: the Inspect lines of Detect Openings: the count, then one line per opening (id, size, area, outward
    normal, and why it needs review), as the tooltip promises; they were only in the technical details."""
    from foamcad.cfd.volume_review import describe_proposal  # noqa: PLC0415

    proposals = payload.get("proposals", ())
    head = tr("{count} opening(s) proposed, {review} need review. Nothing was capped or changed.").format(
        count=len(proposals), review=payload.get("needs_review", 0))
    return "\n".join([head] + [describe_proposal(p) for p in proposals])


class DetectOpenings(_SelectionCommand):
    """CFD.DETECT_OPENINGS on its own: list the openings of the selected walls, cap nothing."""

    operation_id = "CFD.DETECT_OPENINGS"
    menu_text = "Detect Openings"
    icon_key = "detectopenings"  # M7 D-B044-5: its own icon
    tool_tip = (
        "List the openings of the selected walls (free-edge loops) as proposed inlets and outlets, "
        "with the ones that need review marked. Read-only: nothing is capped, named or changed. "
        "Volume Extract lets you accept the caps you want."
    )
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return None
        try:
            from .commands import show_result_in_inspect
        except ImportError:  # pragma: no cover
            from commands import show_result_in_inspect  # type: ignore

        def done(result):
            if result is None:
                return
            payload = next((a.payload for a in getattr(result, "artifacts", ()) or ()
                            if a.kind == "opening_proposals"), {})
            show_result_in_inspect("Detect Openings", result, openings_summary(payload))

        from .options_host import show_options

        walls = [o.Name for o in selection]
        # PLAN-024 3-G: the repair budget the walls are read with (tolerance, policy, maximum deviation).
        return show_options(
            "Detect Openings", self.menu_text, repair_budget_fields(group=""),
            lambda values: call(invoke, self.operation_id, done, walls=list(walls), **repair_budget_params(values)),
            instructions=tr("Lists the openings of the selected walls; nothing is capped or changed. "
                         "Done runs the detection."),
            prompt=tr("Done lists the openings of the selected walls; nothing changes."),
        )


#: GUI command name -> class, merged by `Gui.commands.discover_family_commands`.
COMMANDS: dict[str, type] = {
    "FoamCAD_DetectOpenings": DetectOpenings,
    "FoamCAD_VolumeExtract": VolumeExtract,
}
