# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI commands for the eleven §15.9 query read models.

The Capability Assurance Matrix declares `gui=required` for every `QUERY.*`
row and the GUI had no way to ask any of them. This file closes that, and the
shape it takes is decided by what a query *is*.

A query changes nothing. So a command that ran one and printed it to the report
view would technically satisfy the matrix and be worth almost nothing: the
value of a read model is in seeing the answer, not in having caused it. Each
command here therefore opens the Inspect dock (`panel_query.py`) focused on its
own query. Eleven commands, one panel -- the commands are what the matrix rows
require and what a toolbar can carry; the panel is where the answer is legible.

**The read path is the QueryFacade, not `invoke`.** `commands.invoke` builds a
`Command` and calls `Facade.execute`, which is the one *mutation* path. Reads
have their own dispatcher for a stated reason (`query/dispatch.py`): "a query
facade that could reach `execute` would be one refactor away from a query with
a side effect". `ask` below is the read-side twin of `invoke` -- same job, same
actor and source, same single entry point -- and it routes every button in this
file and every refresh in the panel. Nothing here reads the document directly.

**Selection is the one thing the GUI supplies.** `QUERY.CURRENT_SELECTION`
reports the state of a live GUI session, so its `headless` column is `n/a`; the
person and an agent attached to the session may read it (BUG-2825). Contract 7
forbids `foamcad/` from importing the GUI, so the selection arrives through the
provider seam the read side already defines, filled in by `_GuiSelection`
below. In a session with no GUI no provider is bound, the dispatcher refuses
with NO_PROVIDER, and the panel shows the refusal -- which is the honest
answer. Reporting an empty selection instead would claim that nothing is
selected, which is a different and false thing to say.
"""

from __future__ import annotations

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error, user_message
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message  # type: ignore[no-redef]

try:  # FoamCAD imports this package as `Gui.` or flat, depending on the path
    from .commands import _FoamCADCommand, session
except ImportError:  # pragma: no cover - flat import path
    from commands import _FoamCADCommand, session

from foamcad.facade import Actor, Source
from foamcad.query import query_facade
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


class _GuiSelection:
    """The live 3D selection, as the query provider seam expects it.

    One entry per picked subelement, not one per selected object. FoamCAD's
    `getSelectionEx` groups every picked face of one object into a single
    record, and `read_models._selection_reference` reads only the first of
    them -- so a user who picked six faces of a manifold would see one. The
    expansion is presentation-shaped adaptation, which is the GUI's job; what
    the references mean is still resolved behind the query facade.

    Read-only by construction: it calls a getter and builds dicts.
    """

    def selection(self):
        entries = []
        for picked in FoamGui.Selection.getSelectionEx():
            document = getattr(picked, "DocumentName", "") or ""
            obj = getattr(picked, "ObjectName", "") or ""
            subs = [s for s in (getattr(picked, "SubElementNames", None) or ()) if s]
            if not subs:
                entries.append({"document": document, "object": obj, "subelement": ""})
                continue
            for sub in subs:
                entries.append(
                    {"document": document, "object": obj, "subelement": str(sub)}
                )
        return entries


def _providers():
    """The out-of-App services this runtime can honestly supply.

    Only `selection`, and only when a GUI is actually up. The other three --
    publications, downstream, jobs -- are services FoamCAD does not run here,
    and binding a stub for them would turn "nothing has reported using this
    region" into "nothing uses it", which is the claim §15.9's downstream model
    is careful never to make.
    """
    if not getattr(FoamApp, "GuiUp", False):
        return None
    return {"selection": _GuiSelection()}


def ask(query_id: str, *, quiet: bool = False, measurements=None, followed: bool = False, **params):
    """Run one §15.9 read model against the active document.

    The single read entry point, mirroring `commands.invoke` field for field:
    the actor is USER and the source is GUI, so the dispatcher's permission
    decision is made from data rather than from which code path was taken.

    The query facade is built per call rather than cached. It holds no mutable
    state beyond its registry (`query/dispatch.py` says so explicitly), and a
    cached one would hold a snapshot of which operations the Facade had
    registered at the moment the panel first opened -- which is exactly the
    fact `QUERY.CAPABILITIES` exists to report accurately.
    """
    doc = FoamApp.ActiveDocument
    if doc is None:
        user_error(tr("[FoamCAD] no active document\n"))
        return None

    # BUG-2653: `measurements` answers large shapes from the Inspect dock's worker lane (`query_jobs`).
    queries = query_facade(session(doc), providers=_providers(), measurements=measurements)
    result = queries.ask(query_id, actor=Actor.USER, source=Source.GUI, **params)
    # BUG-4107: an ask the Inspect dock made on its own (Follow the selection) answers in the dock only; a
    # refusal there is not echoed as a warning notifier on every pick.
    if not getattr(measurements, "missing", None) and not followed:  # a collecting pass is never shown
        _report(result, quiet=quiet)
    return result


def _report(result, quiet: bool = False) -> None:
    """Echo the outcome to the report view.

    A one-line echo, not a rendering: the panel is where the answer is read.
    A refusal is printed with its remedy because a refusal a user cannot act on
    is indistinguishable from a bug.

    ``quiet`` suppresses the success echo only, and exists for callers that poll.
    The status bar asks `QUERY.PUBLICATION_STATUS` every 1.5 seconds; echoing
    each answer made 597 of 932 lines in a session log -- 64% -- one repeated
    sentence, and the report view showed nothing else. A message a user did not
    ask for, repeated 40 times a minute, does not inform them; it hides the
    lines that would have.

    Refusals and errors are still printed when quiet. Those are not noise, and a
    poll that has started refusing is exactly the thing worth knowing about.
    """
    if result.answered and quiet:
        return
    if result.answered:
        FoamApp.Console.PrintMessage(
            "[FoamCAD] %s: answered (%s v%d)\n"
            % (result.query_id, result.model, result.model_version)
        )
    elif result.refused:
        FoamApp.Console.PrintWarning(
            "[FoamCAD] %s: refused (%s) — %s\n"
            % (result.query_id, result.refusal.reason.value, result.refusal.message)
        )
        if result.refusal.remedy:
            FoamApp.Console.PrintWarning("[FoamCAD]   remedy: %s\n" % result.refusal.remedy)
    else:
        user_error(
            tr("[FoamCAD] %s: failed — %s\n") % (result.query_id, result.message)
        )
    for warning in result.warnings:
        FoamApp.Console.PrintWarning("[FoamCAD]   %s\n" % warning)


def selection_targets() -> list:
    """Picked references as `Object` / `Object.FaceN`, for the target field.

    Used by the panel to fill `QUERY.GEOMETRY_PROPERTIES`'s target from the 3D
    view. It formats a reference; it resolves nothing.
    """
    targets = []
    for entry in _GuiSelection().selection():
        obj = entry["object"]
        if not obj:
            continue
        sub = entry["subelement"]
        targets.append("%s.%s" % (obj, sub) if sub else obj)
    return targets


class _QueryCommand(_FoamCADCommand):
    """A toolbar button that opens the Inspect dock on one read model.

    Availability, certification disclosure, and the document check all come
    from `_FoamCADCommand`, so a query row is governed exactly like a command
    row. What is added here is the matrix's `known_limitations` text: two of
    these eleven rows carry one, and a limitation recorded in Artifact 1 but
    never shown to the user is a §3.10 problem whichever column it sits in.
    """

    def GetResources(self):
        resources = super().GetResources()
        registry = getattr(FoamApp, "__foamcad_capabilities__", None)
        if registry is not None and self.operation_id in registry:
            limitation = registry.get(self.operation_id).known_limitations
            if limitation:
                resources["ToolTip"] = "%s\n\nKnown limitation: %s" % (
                    resources["ToolTip"],
                    limitation,
                )
        return resources

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .panel_query import show_query_panel  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat import path
            from panel_query import show_query_panel  # noqa: PLC0415

        if show_query_panel(self.operation_id) is not None:
            # W7-R-H-001: a read changes nothing in the model, so say where its answer is.
            user_message(query_notice(self.menu_text))


def query_notice(menu_text: str) -> str:
    """The status-bar line a query button leaves: which inspection ran and where its answer is."""
    return tr("[FoamCAD] %s: answered in the Inspect panel") % tr(menu_text) + "\n"


class QueryDocumentInventory(_QueryCommand):
    operation_id = "QUERY.DOCUMENT_INVENTORY"
    menu_text = "Document Inventory"
    tool_tip = (
        "Everything in the document, with its shape measurements, its state, "
        "and the named regions that claim it"
    )


class QueryGeometryProperties(_QueryCommand):
    operation_id = "QUERY.GEOMETRY_PROPERTIES"
    menu_text = "Mass Properties"
    tool_tip = (
        "Measured properties of one object or face. Fill the target from the "
        "3D selection, or type a reference such as Block.Face3."
    )


class QueryCurrentSelection(_QueryCommand):
    operation_id = "QUERY.CURRENT_SELECTION"
    menu_text = "Current Selection"
    tool_tip = (
        "What you have selected, resolved against the document and the named "
        "regions. This one reports your live GUI session: it has no "
        "headless equivalent; an agent attached to the session may read it."
    )


class QuerySemanticRegions(_QueryCommand):
    operation_id = "QUERY.SEMANTIC_REGIONS"
    menu_text = "Semantic Regions"
    tool_tip = (
        "Named regions and the faces that implement them in one revision, "
        "with review state and membership health"
    )


class QueryDependencies(_QueryCommand):
    operation_id = "QUERY.DEPENDENCIES"
    menu_text = "Dependencies"
    tool_tip = (
        "The artifact chain, what in it is stale, and the evidence behind "
        "each verdict"
    )


class QueryValidation(_QueryCommand):
    operation_id = "QUERY.VALIDATION"
    menu_text = "Validation"
    tool_tip = (
        "The publication gates for one revision, with every finding and the "
        "gates that were not run"
    )


class QueryCapabilities(_QueryCommand):
    operation_id = "QUERY.CAPABILITIES"
    menu_text = "Capabilities"
    tool_tip = (
        "What this runtime exposes and on what terms: release class, "
        "certification, and whether the operation is bound here at all"
    )


class QueryRevisionComparison(_QueryCommand):
    operation_id = "QUERY.REVISION_COMPARISON"
    menu_text = "Revision Summary"
    tool_tip = (
        "Parameter, operation, region, and membership delta between two "
        "revisions, with their common ancestor"
    )


class QueryPublicationStatus(_QueryCommand):
    operation_id = "QUERY.PUBLICATION_STATUS"
    menu_text = "Publication Status"
    tool_tip = "What has been published, and whether the head could be"


class QueryJobStatus(_QueryCommand):
    operation_id = "QUERY.JOB_STATUS"
    menu_text = "Job Status"
    tool_tip = "Unattended job outcomes and the operation journal behind them"


#: GUI command name -> class, merged into the curated set by
#: `commands.discover_family_commands`. One command per `QUERY.*` matrix row,
#: because the row is what declares `gui=required`.
COMMANDS: dict[str, type] = {
    "FoamCAD_QueryDocumentInventory": QueryDocumentInventory,
    "FoamCAD_QueryGeometryProperties": QueryGeometryProperties,
    "FoamCAD_QueryCurrentSelection": QueryCurrentSelection,
    "FoamCAD_QuerySemanticRegions": QuerySemanticRegions,
    "FoamCAD_QueryDependencies": QueryDependencies,
    "FoamCAD_QueryValidation": QueryValidation,
    "FoamCAD_QueryCapabilities": QueryCapabilities,
    "FoamCAD_QueryRevisionComparison": QueryRevisionComparison,
    "FoamCAD_QueryPublicationStatus": QueryPublicationStatus,
    "FoamCAD_QueryJobStatus": QueryJobStatus,
}

#: The Inspect toolbar, in §15.9's own order rather than alphabetically: the
#: list runs from what is in the document, through what it means, to what has
#: been done with it, which is the order a user asks the questions in.
QUERY_TOOLBAR = (
    "FoamCAD_QueryDocumentInventory",
    "FoamCAD_QueryGeometryProperties",
    "FoamCAD_QueryCurrentSelection",
    "FoamCAD_QuerySemanticRegions",
    "FoamCAD_QueryDependencies",
    "FoamCAD_QueryValidation",
    "FoamCAD_QueryCapabilities",
    "FoamCAD_QueryRevisionComparison",
    "FoamCAD_QueryPublicationStatus",
    "FoamCAD_QueryJobStatus",
)
