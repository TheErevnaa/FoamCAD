# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for the Named Regions GUI command family (5.4, 12.11-12.17).

Run through the GUI driver, which gives FoamCAD.exe the console its GUI
subsystem otherwise lacks:

    python Distribution/gui_evidence.py --script Test/gui_regions_evidence.py

Deliberately not named `*_check.py`: `Distribution/run_checks.py` globs that
pattern and runs the result in a headless FoamCADCmd session, where every
assertion below about registered commands and Qt docks would fail for the
uninteresting reason that there is no GUI.

What this proves, and why each part needs a real session:

  * The nine commands are **registered with FoamGui**, not merely present in
    a dict. `discover_family_commands` merges the module's `COMMANDS`, and a
    module that fails to import is reported and skipped -- so a passing unit
    test and an absent button are entirely compatible states. Only
    `listCommands()` distinguishes them.

  * Each command's **parameters match its handler**. Every `Activated` is
    modal (a picker, a confirmation), so driving the buttons themselves would
    block the event loop. Instead the same `invoke` calls the buttons make are
    made directly, against real geometry, and the results are asserted. A
    parameter name that drifted from the handler fails here rather than under
    a user's cursor.

  * The **suggestions panel is advisory in fact**, not only in its docstring:
    its accept boxes are checked for their initial state, and accepting one is
    driven end to end to confirm it creates an UNREVIEWED region through
    SEM.SURFACE.CREATE.

  * The **destructive-operation text** is generated from live region rows and
    asserted to name what will be lost.
"""

from __future__ import annotations

import FoamApp
import FoamGui
from job_wait import resolve as _settled, wait_idle  # noqa: E402 - BUG-2421: settle routed results
from PySide6 import QtCore, QtWidgets

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures = []


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def _face_refs(obj, *indices):
    return ["%s.Face%d" % (obj.Name, index) for index in indices]


def main():
    print("=" * 72)
    print("FoamCAD Named Regions command family -- live GUI evidence")
    print("=" * 72)
    check(bool(FoamApp.GuiUp), "a real GUI session is active")

    import Gui.commands as commands
    import Gui.commands_regions as family
    import Gui.panel_regions as panels

    # -- registration ---------------------------------------------------
    registered = set(FoamGui.listCommands())
    missing = sorted(set(family.COMMANDS) - registered)
    check(
        not missing,
        f"all {len(family.COMMANDS)} Named Regions family commands are "
        f"registered with FoamGui (missing: {missing})",
    )
    check(
        not (set(family.COMMANDS) & set(commands.COMMANDS)),
        "the family shadows no curated command name",
    )
    merged = commands.discover_family_commands()
    check(
        set(family.COMMANDS) <= set(merged),
        "discover_family_commands() picks the family up by itself",
    )

    # -- capability gating (3.10) ---------------------------------------
    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    check(registry is not None, "the capability registry is on FoamCAD")
    document = FoamApp.newDocument("RegionsEvidence")
    for name, cls in sorted(family.COMMANDS.items()):
        instance = cls()
        resources = instance.GetResources()
        ok = bool(resources.get("MenuText")) and bool(resources.get("ToolTip"))
        check(ok, f"{name} exposes MenuText and ToolTip from the registry")
        if registry is not None and instance.operation_id in registry:
            capability = registry.get(instance.operation_id)
            if not capability.is_certified:
                check(
                    capability.disclosure() in resources["ToolTip"],
                    f"{name} discloses that {instance.operation_id} is uncertified",
                )
            check(
                instance.IsActive() == capability.is_available_in_gui,
                f"{name} availability follows the matrix, not a hardcoded rule",
            )

    # -- the toolbar the workspace actually builds -----------------------
    #
    # Asked of the workbench object FoamCAD actually registered, not of a
    # freshly imported InitGui. Two things make the obvious spellings wrong:
    # this driver installs its own InitGui.py to bootstrap the session, so
    # `import InitGui` returns the driver's module; and re-executing FoamCAD's
    # InitGui.py by path re-runs `addWorkbench` and raises "already exists".
    # The registered object is also better evidence -- it is the one whose
    # toolbar the user sees.
    try:
        workbench = FoamGui.getWorkbench("FoamCADNamedRegions")
        toolbar = tuple(workbench.toolbar_commands)
        absent = sorted(set(family.REGIONS_SEMANTIC_TOOLBAR) - set(toolbar))
        check(
            not absent,
            f"the Named Regions workspace toolbar carries the family "
            f"(absent: {absent})",
        )
        check(
            all(name in set(FoamGui.listCommands()) for name in toolbar),
            "every command that toolbar names is registered, so no button is "
            "advertised that cannot be built (3.10)",
        )
    except Exception as exc:
        check(False, f"the Named Regions workspace toolbar builds: {exc}")

    # -- real geometry to name ------------------------------------------
    box = document.addObject("Part::Box", "EvidenceBox")
    box.Length, box.Width, box.Height = 40, 30, 20
    document.recompute()
    QtWidgets.QApplication.processEvents()

    facade = commands.session(document)
    FoamGui.ActiveDocument = FoamGui.getDocument(document.Name)
    FoamApp.setActiveDocument(document.Name)

    def rows():
        return {row["display_name"]: row for row in facade.named_regions()}

    created = _settled(commands.invoke(
        "SEM.SURFACE.CREATE",
        name="wall block",
        role="wall",
        members=_face_refs(box, 1, 2, 3, 4),
    ))
    check(
        created is not None and (created.succeeded or created.needs_review),
        "a four-face region exists to operate on",
    )

    # -- SEM.SURFACE.SPLIT ----------------------------------------------
    source = rows()["wall block"]["sem_id"]
    split = _settled(commands.invoke(
        "SEM.SURFACE.SPLIT",
        region=source,
        members=_face_refs(box, 3, 4),
        name="wall block side",
    ))
    check(
        split is not None and (split.succeeded or split.needs_review),
        f"SplitRegion's parameters reach the handler ({getattr(split, 'message', '?')})",
    )
    after_split = rows()
    check(
        after_split.get("wall block", {}).get("member_count") == 2
        and after_split.get("wall block side", {}).get("member_count") == 2,
        f"the split moved two faces and left two "
        f"({[(k, v['member_count']) for k, v in sorted(after_split.items())]})",
    )
    check(
        after_split["wall block"]["sem_id"] == source,
        "the source region kept its stable ID across the split (12.14)",
    )

    # -- the merge confirmation text, from live rows ---------------------
    into_row = after_split["wall block"]
    source_rows = [after_split["wall block side"]]
    summary = panels.merge_summary(into_row, source_rows)
    check("DELETED" in summary, "the merge confirmation says the sources are deleted")
    check(
        source_rows[0]["export_name"] in summary,
        "the merge confirmation names the export name that will cease to exist",
    )
    check(
        "cannot be undone" in summary,
        "the merge confirmation does not imply a merge is reversible",
    )

    # -- SEM.SURFACE.MERGE ----------------------------------------------
    merged_result = _settled(commands.invoke(
        "SEM.SURFACE.MERGE",
        into=into_row["sem_id"],
        regions=[source_rows[0]["sem_id"]],
    ))
    check(
        merged_result is not None
        and (merged_result.succeeded or merged_result.needs_review),
        f"MergeRegions' parameters reach the handler "
        f"({getattr(merged_result, 'message', '?')})",
    )
    after_merge = rows()
    check(
        "wall block side" not in after_merge,
        "the merged source region is gone, not merely emptied",
    )
    check(
        after_merge["wall block"]["member_count"] == 4,
        f"every face the source held moved into the destination "
        f"({after_merge['wall block']['member_count']} of 4) -- the silent "
        f"data-loss case",
    )

    # -- SEM.RENAME.EXPORT -----------------------------------------------
    renamed = _settled(commands.invoke(
        "SEM.RENAME.EXPORT",
        region=after_merge["wall block"]["sem_id"],
        name="wall_block_exported",
    ))
    check(
        renamed is not None and (renamed.succeeded or renamed.needs_review),
        "RenameExport's parameters reach the handler",
    )
    check(
        any("12.3" in warning for warning in (renamed.warnings if renamed else [])),
        f"renaming a published export name warns about downstream consumers "
        f"({renamed.warnings if renamed else []})",
    )

    # -- SEM.BULK_RENAME --------------------------------------------------
    bulk = _settled(commands.invoke(
        "SEM.BULK_RENAME",
        regions=[rows()["wall block"]["sem_id"]],
        operation="prefix_suffix",
        prefix="cfd_",
        suffix="",
    ))
    check(
        bulk is not None and (bulk.succeeded or bulk.needs_review),
        f"BulkRename's parameters reach the handler "
        f"({getattr(bulk, 'message', '?')})",
    )
    plan = next((a.payload for a in bulk.artifacts if a.kind == "bulk_rename"), None)
    check(plan is not None, "bulk rename reports its plan as an artifact (12.12)")
    if plan:
        entry = (plan.get("renamed") or [{}])[0]
        check(
            {"sem_id", "field", "from", "to"} <= set(entry),
            f"the plan entries carry the keys the command renders ({sorted(entry)})",
        )

    # -- SEM.INTERFACE.CREATE ---------------------------------------------
    side_a = _settled(commands.invoke(
        "SEM.SURFACE.CREATE", name="iface a", role="wall", members=_face_refs(box, 5)
    ))
    side_b = _settled(commands.invoke(
        "SEM.SURFACE.CREATE", name="iface b", role="wall", members=_face_refs(box, 6)
    ))
    check(
        side_a is not None and side_b is not None,
        "two single-face regions exist to pair",
    )
    current = rows()
    for kind in family.CreateInterface.KINDS:
        check(
            isinstance(kind, str) and kind,
            f"the interface dialog offers the committed pair kind {kind!r}",
        )
    interface = _settled(commands.invoke(
        "SEM.INTERFACE.CREATE",
        side_a=current["iface a"]["sem_id"],
        side_b=current["iface b"]["sem_id"],
        name="iface pair",
        kind="interface",
    ))
    check(
        interface is not None and (interface.succeeded or interface.needs_review),
        f"CreateInterface's parameters reach the handler "
        f"({getattr(interface, 'message', '?')})",
    )
    # The plausibility check is the handler's, and it must actually refuse.
    same = _settled(commands.invoke(
        "SEM.INTERFACE.CREATE",
        side_a=current["iface a"]["sem_id"],
        side_b=current["iface a"]["sem_id"],
        name="iface degenerate",
        kind="interface",
    ))
    check(
        same is not None and not same.succeeded,
        "pairing a region with itself is refused by the handler, not the GUI",
    )

    # -- SEM.BULK_RENAME / interface_pairs, and its picker (12.6) ---------
    #
    # This operation was filtered out of the Bulk Rename dialog with the reason
    # stated -- it takes `pairs=[{region_a, region_b, side_a, side_b}, ...]`
    # and no picker built one. The picker exists now, so the honest omission
    # would become a false claim if it stayed; the checks below are what
    # replaces it.
    from foamcad.semantic.bulk import BULK_OPERATIONS  # noqa: PLC0415

    offered = set(BULK_OPERATIONS) - set(family.BulkRename._NOT_DRIVEN)
    check(
        "interface_pairs" in offered and not family.BulkRename._NOT_DRIVEN,
        f"Bulk Rename offers every 12.12 operation, interface_pairs included "
        f"({len(offered)}/{len(BULK_OPERATIONS)})",
    )
    check(
        hasattr(panels, "pick_interface_pairs")
        and hasattr(family.BulkRename, "_interface_pairs"),
        "the picker and the command branch that drives it both exist",
    )

    paired = rows()
    id_a = paired["iface a"]["sem_id"]
    id_b = paired["iface b"]["sem_id"]

    described = panels.describe_interface_pair(
        {"region_a": id_a, "region_b": id_b, "side_a": "rotor", "side_b": "stator"},
        {row["sem_id"]: row for row in facade.named_regions()},
    )
    check(
        "iface a" in described and "iface b" in described and "rotor" in described,
        f"an assembled pair is described by role AND by region ({described})",
    )

    # The two refusals, each measured through a real dry run rather than
    # asserted. 12.6's sides are two, and they are not interchangeable.
    head_before_preview = facade.head
    for label, pairs, expected in (
        (
            "a region paired with itself",
            [{"region_a": id_a, "region_b": id_a, "side_a": "rotor",
              "side_b": "stator"}],
            "cannot be both sides",
        ),
        (
            "one role word given to both sides",
            [{"region_a": id_a, "region_b": id_b, "side_a": "rotor",
              "side_b": "rotor"}],
            "two different volumes",
        ),
    ):
        proposed = commands.preview(
            "SEM.BULK_RENAME",
            regions=sorted({p[k] for p in pairs for k in ("region_a", "region_b")}),
            operation="interface_pairs",
            pairs=pairs,
        )
        payload = next(
            (a.payload for a in (proposed.artifacts if proposed else ())
             if a.kind == "bulk_rename"),
            None,
        )
        summary = panels.interface_plan_summary(
            payload, getattr(proposed, "warnings", ()) or ()
        )
        check(
            expected in summary and "REFUSED" in summary,
            f"{label}: the plan refuses it in the engine's own words "
            f"({expected!r} present: {expected in summary})",
        )
        changed = [
            p
            for p in ((payload or {}).get("plans") or [{}])[0].get("proposals", ())
            if p.get("status") == "changed"
        ]
        check(
            not changed,
            f"{label}: and proposes no name at all ({len(changed)} proposed)",
        )

    # A legitimate pair, previewed. 15.2: the names are generated from a
    # template, so asking is the only way to know what they will be.
    good = [
        {"region_a": id_a, "region_b": id_b, "side_a": "rotor", "side_b": "stator"}
    ]
    proposed = commands.preview(
        "SEM.BULK_RENAME",
        regions=sorted({id_a, id_b}),
        operation="interface_pairs",
        pairs=good,
    )
    payload = next(
        (a.payload for a in (proposed.artifacts if proposed else ())
         if a.kind == "bulk_rename"),
        None,
    )
    summary = panels.interface_plan_summary(payload)
    check(
        "interface_rotor_to_stator" in summary
        and "interface_stator_to_rotor" in summary,
        "a legitimate pair previews both generated names, one per side (12.6)",
    )
    check(
        "REFUSED" not in summary,
        "and nothing in it is refused",
    )
    check(
        facade.head == head_before_preview,
        f"three dry runs advanced no revision ({head_before_preview} -> "
        f"{facade.head})",
    )

    applied = _settled(commands.invoke(
        "SEM.BULK_RENAME",
        regions=sorted({id_a, id_b}),
        operation="interface_pairs",
        pairs=good,
    ))
    check(
        applied is not None and (applied.succeeded or applied.needs_review),
        f"and applying it commits ({getattr(applied, 'message', '?')})",
    )
    named = {row["sem_id"]: row for row in facade.named_regions()}
    check(
        named.get(id_a, {}).get("export_name") == "interface_rotor_to_stator"
        and named.get(id_b, {}).get("export_name") == "interface_stator_to_rotor",
        f"both sides carry the paired export name the preview showed "
        f"({named.get(id_a, {}).get('export_name')} / "
        f"{named.get(id_b, {}).get('export_name')})",
    )

    # -- SEM.SELECTION.SAVE ------------------------------------------------
    saved = _settled(commands.invoke(
        "SEM.SELECTION.SAVE", name="evidence group", members=_face_refs(box, 1, 2)
    ))
    payload = (
        next((a.payload for a in saved.artifacts if a.kind == "named_selection"), None)
        if saved
        else None
    )
    check(
        payload is not None and payload["member_count"] == 2,
        "SaveSelection's parameters reach the handler and persist two members",
    )
    if payload:
        check(
            bool(payload["selection_id"]),
            "the saved selection carries a stable ID (12.7)",
        )

    # -- SEM.RULE.EVALUATE --------------------------------------------------
    from foamcad.semantic.rules import registered_predicates

    template = panels.predicate_template("surface_type")
    check(
        "surface_type" in registered_predicates(),
        "the rule dialog's predicate list comes from the build's own registry",
    )
    check(
        len(template) > 1,
        f"the rule dialog can offer real parameter names for a predicate "
        f"({sorted(template)})",
    )
    rule = {
        "predicate": {"predicate": "surface_type", "surface_type": "plane"},
        "entity_kind": "face",
        "name": "planar faces",
    }
    evaluated = _settled(commands.invoke(
        "SEM.RULE.EVALUATE", rule=rule, target=box.Name, explain=True
    ))
    match = (
        next((a.payload for a in evaluated.artifacts if a.kind == "rule_match"), None)
        if evaluated
        else None
    )
    check(
        match is not None and match["count"] == 6,
        f"EvaluateRule previews the rule against real geometry "
        f"({match['count'] if match else '?'} of 6 planar faces)",
    )
    if match:
        text = panels.rule_summary(match)
        check(
            "Nothing was named" in text,
            "the rule preview says out loud that it named nothing (12.8)",
        )

    # -- SEM.SUGGEST_NAMES and the advisory panel (12.11) -------------------
    suggested = _settled(commands.invoke("SEM.SUGGEST_NAMES", target=box.Name, limit=50))
    suggestions = (
        next(
            (a.payload for a in suggested.artifacts if a.kind == "name_suggestions"),
            None,
        )
        if suggested
        else None
    )
    check(suggestions is not None, "SuggestNames reaches the handler")
    if suggestions:
        check(
            suggestions.get("advisory") is True
            and suggestions.get("applied") is False,
            "the suggestion artifact declares itself advisory and unapplied",
        )
        for item in suggestions["suggestions"]:
            if not check(
                "confidence" in item and "reason" in item,
                "every suggestion carries a confidence and a reason (12.11)",
            ):
                break

        dock = panels.show_suggestions_panel(suggestions)
        QtWidgets.QApplication.processEvents()
        check(dock is not None, "the advisory suggestions panel creates a Qt dock")
        if dock is not None:
            labels = " ".join(
                lbl.text() for lbl in dock.findChildren(QtWidgets.QLabel)
            )
            check(
                "Advisory" in labels and "12.11" in labels,
                "the panel discloses that its contents are advisory",
            )
            table = dock._foamcad_table
            headers = [
                table.horizontalHeaderItem(i).text()
                for i in range(table.columnCount())
            ]
            check(
                "Confidence" in headers and "Why" in headers,
                f"confidence and reason are columns, not a tooltip ({headers})",
            )
            accept_column = headers.index("Accept")
            unchecked = all(
                table.item(r, accept_column).checkState() == QtCore.Qt.Unchecked
                for r in range(table.rowCount())
            )
            check(
                table.rowCount() > 0 and unchecked,
                f"all {table.rowCount()} accept boxes start unchecked -- a "
                f"pre-ticked box is an advisory guess presented as a decision",
            )

            # Accepting is a deliberate act, and what it produces is unreviewed.
            before = len(facade.named_regions())
            table.item(0, accept_column).setCheckState(QtCore.Qt.Checked)
            table.item(0, 1).setText("accepted suggestion")
            panels._accept_suggestions(dock)
            QtWidgets.QApplication.processEvents()
            wait_idle()  # PLAN-019 W3: accepting is scheduled; the rows are marked 'created' on completion
            accepted_count = sum(
                1 for r in range(table.rowCount())
                if table.item(r, accept_column).text() == "created"
            )
            check(
                accepted_count == 1
                and len(facade.named_regions()) == before + 1,
                f"ticking one suggestion creates exactly one region "
                f"({accepted_count} accepted)",
            )
            new_row = next(
                (
                    row
                    for row in facade.named_regions()
                    if row["display_name"] == "accepted suggestion"
                ),
                None,
            )
            check(
                new_row is not None and new_row["review_state"] == "unreviewed",
                f"a region created from a suggestion is UNREVIEWED -- the GUI "
                f"does not review it on the user's behalf (12.15) "
                f"({new_row['review_state'] if new_row else 'absent'})",
            )
            status = dock._foamcad_status.text()
            check(
                "UNREVIEWED" in status,
                f"the panel says so afterwards, in the panel ({status!r})",
            )
            dock.close()
            dock.deleteLater()

    # -- SEM.REMAP ----------------------------------------------------------
    from foamcad.facade.dispatch import document_signatures

    revisions = panels.revision_rows()
    check(
        len(revisions) >= 2,
        f"the remap dialog can offer this session's revisions with the "
        f"command that produced each ({len(revisions)} found)",
    )
    check(
        all(row["revision"] and row["command_id"] for row in revisions),
        "every offered revision names the command behind it",
    )
    signatures = document_signatures(document)
    check(
        bool(signatures),
        f"the GUI reconciles against the shared signature implementation "
        f"({len(signatures or {})} faces)",
    )
    if revisions and signatures:
        remapped = _settled(commands.invoke(
            "SEM.REMAP", from_revision=revisions[-1]["revision"], after=signatures
        ))
        check(
            remapped is not None and (remapped.succeeded or remapped.needs_review),
            f"RemapNames' parameters reach the handler "
            f"({getattr(remapped, 'message', '?')})",
        )
        report = (
            next(
                (
                    a.payload
                    for a in remapped.artifacts
                    if a.kind == "reconciliation_report"
                ),
                None,
            )
            if remapped
            else None
        )
        check(report is not None, "remap produces a reconciliation report (12.15)")
        if report:
            text = panels.remap_summary(report)
            check(
                "Accepted automatically" in text and "Sent to review" in text,
                "the report separates accepted from review-required outcomes",
            )
            check(
                report.get("blocks_publication") is not None,
                "the report states whether publication is blocked",
            )
            # The modal's headline renders counts, not the raw dict the
            # reconciler hands back. A dict on screen is a report nobody reads.
            headline = panels.remap_headline(report)
            check(
                isinstance(headline, str) and "accepted automatically" in headline,
                f"the remap modal's headline is a sentence, not a dict "
                f"({headline!r})",
            )

    # `force=` must be refused by the engine, not merely omitted by the GUI.
    forced = _settled(commands.invoke(
        "SEM.REMAP", from_revision=facade.head, after=signatures or {}, force=True
    ))
    check(
        forced is not None and not forced.succeeded,
        "force= is refused by the handler; the GUI never offers it (12.15, 20.5)",
    )

    # -- 12.16 surfacing ------------------------------------------------------
    unresolved = panels.unresolved_rows()
    check(
        isinstance(unresolved, list),
        f"the family can enumerate what 12.16 would block publication on "
        f"({len(unresolved)} region(s))",
    )
    check(
        panels.report_review_state("SEM.EVIDENCE") == unresolved,
        "the post-mutation review report agrees with that enumeration",
    )

    FoamApp.closeDocument(document.Name)

    print("-" * 72)
    if _failures:
        print(f"{len(_failures)} failure(s):")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("all Named Regions family GUI evidence checks passed")
    return 0


# The driver executes this file with `__name__` set to its own stem (see
# `Distribution/gui_evidence.py::_run_one`), so the entry point has to be
# reachable under that name as well as under `__main__`. Without this guard the
# file's definitions run and `main()` never does -- a record of 0 pass / 0 fail
# and no error, which is the one outcome the harness exists to make impossible.
if __name__ == "__main__" or globals().get("__spec__") is None:
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
