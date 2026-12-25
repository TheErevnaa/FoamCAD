# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-6 handlers: region names as CSV, and the reviewer's accept-all.

Kept apart from `handlers.py` (registered into its HANDLERS table) so the spreadsheet round trip and
the bulk acceptance live in one small, readable place.  Pure: no kernel import.
"""

from __future__ import annotations

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from ..semantic import csv_io
from ..semantic.names import validate_export_name
from ..semantic.region import RegionStatus, ReviewState


def _h():
    from . import handlers  # noqa: PLC0415 - handlers imports this module at the bottom

    return handlers


def export_csv(ctx: HandlerContext) -> None:
    """SEM.REGIONS.EXPORT_CSV: every region's names as CSV text (a query; nothing changes)."""
    revision = _h()._revision(ctx)
    rows = []
    for region in ctx.regions.regions.values():
        membership = ctx.regions.memberships.get((region.sem_id, revision))
        rows.append({
            "sem_id": str(region.sem_id), "display_name": region.display_name,
            "export_name": region.export_name, "role": region.role.value,
            "members": membership.member_count if membership else 0,
        })
    rows.sort(key=lambda r: (r["role"], r["display_name"]))
    ctx.artifacts.append(OperationArtifact(
        kind="regions_csv", payload={"csv": csv_io.to_csv(rows), "count": len(rows), "columns": list(csv_io.COLUMNS)},
    ))


def import_csv(ctx: HandlerContext) -> None:
    """SEM.REGIONS.IMPORT_CSV: rename regions from CSV text, by stable id, all or nothing.

    Every row is checked before anything changes: unknown or locked regions, export names that break
    the profile, and export names that would collide (with another row or an untouched region) refuse
    the whole file.  A blank cell leaves that name alone.
    """
    handlers = _h()
    command = ctx.command.command_id
    rows, problems = csv_io.parse(str(handlers._require(ctx, "csv")))
    if problems:
        raise handlers.NamingError(f"{command}: {'; '.join(problems[:5])}. Nothing was renamed.")
    plan, errors = [], []
    final_export = {sid: r.export_name for sid, r in ctx.regions.regions.items()}
    for row in rows:
        try:
            region = handlers._region(ctx, row["sem_id"])
        except handlers.NamingError as exc:
            errors.append(str(exc))
            continue
        display = row.get("display_name") or region.display_name
        export = row.get("export_name") or region.export_name
        if (display, export) == (region.display_name, region.export_name):
            continue
        try:
            handlers._locked(ctx, region)
        except handlers.NamingError as exc:
            errors.append(str(exc))
            continue
        final_export[region.sem_id] = export
        plan.append((region, display, export))
    for region, _display, export in plan:
        others = {name for sid, name in final_export.items() if sid != region.sem_id}
        if export == region.export_name:
            continue
        violations = validate_export_name(export, region.names.profile, existing=others)
        if violations:
            errors.append("%s: %s" % (region.display_name, "; ".join(v.message for v in violations)))
    if errors:
        raise handlers.NamingError(f"{command}: {'; '.join(errors[:5])}. Nothing was renamed.")

    changed = []
    for region, display, export in plan:
        was = (region.display_name, region.export_name)
        if display != region.display_name:
            region.names.rename_display(display)
        if export != region.export_name:
            region.names.rename_export(export, existing=())  # uniqueness was checked for the whole file
            if region.intent in handlers.PUBLISHED_INTENTS:
                ctx.warnings.append(
                    f"export name {was[1]!r} -> {export!r} on a published region: anything already "
                    f"consuming {was[1]!r} refers to a name that no longer exists (§12.3)."
                )
        handlers._impact(ctx, region, "modified", f"csv: {was[0]!r}/{was[1]!r} -> {display!r}/{export!r}")
        changed.append({"sem_id": str(region.sem_id), "display_name": [was[0], display],
                        "export_name": [was[1], export]})
    ctx.artifacts.append(OperationArtifact(
        kind="regions_csv_import", payload={"changed": changed, "unchanged": len(rows) - len(changed), "rows": len(rows)},
    ))


def review_accept_all(ctx: HandlerContext) -> None:
    """SEM.REVIEW.ACCEPT_ALL: the reviewer accepts every region awaiting review, in one step.

    A human decision like SEM.REVIEW.RESOLVE (automation is refused before this runs).  A region with
    no members is not accepted: accepting an empty mapping would record a review nobody could have
    done, so it stays in the queue and is named in the artifact.  `regions` limits the set.
    """
    handlers = _h()
    revision = handlers._revision(ctx)
    wanted = ctx.command.params.get("regions")
    limit = None if wanted is None else {str(handlers._sem_id(ctx, v)) for v in wanted}
    accepted, skipped = [], []
    for region in list(ctx.regions.regions.values()):
        if region.review_state not in handlers._RESOLVABLE:
            continue
        if limit is not None and str(region.sem_id) not in limit:
            continue
        membership = ctx.regions.membership(region.sem_id, revision)
        if membership.member_count == 0:
            skipped.append({"sem_id": str(region.sem_id), "display_name": region.display_name,
                            "reason": "no members to accept"})
            continue
        was = region.review_state.value
        region.review_state = ReviewState.REVIEWED_OK
        membership.status = RegionStatus.CURRENT
        handlers._impact(ctx, region, "modified", f"review {was} -> accepted (accept all)")
        accepted.append({"sem_id": str(region.sem_id), "display_name": region.display_name, "from_state": was})
    if not accepted:  # F-16-18
        ctx.no_change = "SEM.REVIEW.ACCEPT_ALL: No change: no region was accepted, so nothing was committed."
    if skipped:
        ctx.warnings.append(f"{len(skipped)} region(s) left in the queue: they have no members to accept.")
    ctx.artifacts.append(OperationArtifact(
        kind="review_accept_all",
        payload={"accepted": accepted, "skipped": skipped, "reviewer": str(ctx.command.actor.value),
                 "note": str(ctx.command.params.get("note", ""))},
    ))


HANDLERS = {
    "SEM.REGIONS.EXPORT_CSV": export_csv,
    "SEM.REGIONS.IMPORT_CSV": import_csv,
    "SEM.REVIEW.ACCEPT_ALL": review_accept_all,
}
