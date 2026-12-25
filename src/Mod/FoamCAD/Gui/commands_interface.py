# SPDX-License-Identifier: LGPL-2.1-or-later
"""Interface Report: how selected bodies meet (G1 wave 2, CF-6 / CR-12; Q11).

Select two or more solid bodies (fluid and solids of a CHT model, or parts of an
assembly); the panel lists every pair as overlapping, conformal, non-conformal,
edge contact, gapped or separate, with the paired and unpaired contact faces.
The operation is the read-only facade op `CFD.INTERFACE_REPORT`; nothing is
imprinted, merged, cut or named. Discovered by `Gui.commands.discover_family_commands`.
"""

from __future__ import annotations

import FoamGui

try:  # pragma: no cover - depends on how FoamCAD put us on sys.path
    from .commands import _SelectionCommand, invoke
    from .interface_report_panel import InterfacePanel
    from .statusbar import user_error
except ImportError:  # pragma: no cover
    from commands import _SelectionCommand, invoke  # type: ignore
    from interface_report_panel import InterfacePanel  # type: ignore
    from statusbar import user_error  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def open_interface_report(selection):  # pragma: no cover - GUI
    """Open the report panel on `selection` (objects); returns the dock."""
    from .options_host import OptionField, show_options

    bodies = [o.Name for o in selection]
    fields = (
        OptionField("tolerance", "Touching tolerance", default=0.001, minimum=0.0,
                    help="Bodies closer than this are touching; the same assembly classifies "
                         "differently at a different tolerance."),
        OptionField("max_gap", "Largest gap to report", default=10.0, minimum=0.0,
                    help="Nearest distances up to this are reported as a gap; farther pairs "
                         "are separate."),
    )

    def params(values=None):
        values = values if values is not None else holder["dock"]._foamcad_values()
        return {"tolerance": values["tolerance"], "max_gap": values["max_gap"]}

    holder = {}
    panel = InterfacePanel(bodies, invoke, params=lambda: params())

    def run(values):
        # Records the report; the document is not changed.
        return invoke("CFD.INTERFACE_REPORT", bodies=list(bodies), **params(values))

    dock = show_options(
        "Interface Report", "Interface Report", fields, run, header=panel.header,
        instructions=(tr("Report lists how each pair of bodies meets. It never imprints, merges "
                      "or names anything; Share Topology and CHT Contact act on what it shows. "
                      "Done or Esc closes it; the model is not changed.")),  # M7 D-B030-8
        prompt=tr("Review how the bodies meet; Done closes the report and changes nothing."),
    )
    if dock is not None:
        holder["dock"] = dock
        panel.bind(dock)
        panel.run()
    return dock


class InterfaceReport(_SelectionCommand):
    operation_id = "CFD.INTERFACE_REPORT"
    menu_text = "Interface Report"
    tool_tip = (
        "Classify how the selected bodies meet: overlapping, conformal, non-conformal, "
        "gapped (select two or more bodies). The report is read-only; Create Pair in its panel makes interface "
        "pairs, one undo step"
    )
    required_selection = None

    def Activated(self):  # pragma: no cover - GUI
        selection = self._selected()
        if not selection:
            return
        if len(selection) < 2:
            user_error(tr("[FoamCAD] Interface Report: select two or more bodies\n"))
            return
        open_interface_report(selection)


COMMANDS = {"FoamCAD_InterfaceReport": InterfaceReport}
