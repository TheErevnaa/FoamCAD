# SPDX-License-Identifier: LGPL-2.1-or-later
"""Check References: review stale face references of named regions (G1 wave 2, CR-03 / Q14, BUG-651).

After an upstream edit renumbers, splits, merges or deletes faces, a region's stored face keys may point at the
wrong face. The button opens a dock listing every region member with its status, the resolver's confidence and a
candidate picker; the user accepts, rejects or keeps each stale reference dangling. The mapping preview is the
read-only facade op `SEMANTIC.REFERENCES.CHECK` (asked as a dry run: no revision, no undo step); Enter applies the
decisions with `SEMANTIC.REFERENCES.REPAIR` as one undo step, Esc changes nothing.
Discovered by `Gui.commands.discover_family_commands`.
"""

from __future__ import annotations

try:  # pragma: no cover - depends on how FoamCAD put us on sys.path
    from .commands import _FoamCADCommand, invoke, no_follow_up
    from .family_async import call
    from . import identity_panel as panel
except ImportError:  # pragma: no cover
    from commands import _FoamCADCommand, invoke, no_follow_up  # type: ignore
    from family_async import call  # type: ignore
    import identity_panel as panel  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def open_references_panel():  # pragma: no cover - GUI
    """Open the review dock; returns it."""
    from types import SimpleNamespace

    from .options_host import OptionField, show_options
    from .statusbar import user_error

    holder = {}
    fields = (
        OptionField("auto_safe", "Refresh unchanged and moved references", kind="bool", default=True,
                    help="References that are geometrically the same face (renumbered) or the same face moved "
                         "are re-pointed automatically; nothing else ever is."),
    )
    from . import surface_keys_params as kp  # BUG-2777: region (Advanced)

    fields += kp.option_fields(panel.OP_CHECK, ("auto_safe",))

    def checked(operation_id, *args, **params):  # the check reads the Advanced keys (region) of the form
        if operation_id == panel.OP_CHECK:
            params = {**kp.params(panel.OP_CHECK, holder["dock"]._foamcad_values(), ("auto_safe",)), **params}
        return invoke(operation_id, *args, **params)

    ui = panel.IdentityPanel(checked, auto_safe=lambda: bool(holder["dock"]._foamcad_values()["auto_safe"]))

    def apply(values):
        rows = ui.rows
        issues = panel.problems(rows)
        if issues:
            user_error(tr("[FoamCAD] Check References: %s\n") % "; ".join(issues))
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message="; ".join(issues),
                                   artifacts=())
        if not panel.has_work(rows, values["auto_safe"]):
            message = tr("nothing to apply: decide at least one stale reference first")
            user_error(tr("[FoamCAD] Check References: %s\n") % message)
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=message, artifacts=())
        # PLAN-019 W3: scheduled; the dock stays open until the repair is applied.
        return call(invoke, panel.OP_REPAIR, no_follow_up, auto_safe=bool(values["auto_safe"]),
                    dispositions=panel.dispositions(rows))

    dock = show_options(
        "Check References", "Check References", fields, apply, header=ui.header,
        instructions=(tr("Lists each named-region face reference and whether it still points at the same face. "
                      "Pick a candidate and a decision per stale row; undecided rows stay as they are. "
                      "Enter applies as one undo step, Esc changes nothing.")),
        prompt=tr("Pick a candidate and a decision per stale row, then Enter."),
    )
    if dock is not None:
        holder["dock"] = dock
        ui.bind(dock)
        ui.run()
    return dock


class CheckReferences(_FoamCADCommand):
    operation_id = "SEMANTIC.REFERENCES.CHECK"
    menu_text = "Check References"
    tool_tip = (
        "Compare every named-region face reference with the faces the model has now (same, moved, split, merged, "
        "reshaped, ambiguous, lost) and repair them: you choose; nothing is reassigned automatically except an "
        "unchanged or moved face"
    )
    icon_key = "refcheck"

    def Activated(self):  # pragma: no cover - GUI
        open_references_panel()


COMMANDS = {"FoamCAD_CheckReferences": CheckReferences}
