# SPDX-License-Identifier: LGPL-2.1-or-later
"""Publication operations (Master Plan FC9, §16.4, §17, Contracts E and F).

The `PUB.*` rows of artifact 1. Contract E.4 states the rule these all
serve:

    The Publication Service refuses unless the validation report is
    publishable.

So every path here runs §12.16's gates first and stops. That is not defensive
programming -- it is the whole reason the service exists. A package that
leaves with an unnamed boundary or a duplicate export name produces a mesh
that is confidently wrong, and by then the geometry is far from the person who
could have fixed it.

An adapter: exporting exact geometry and tessellating are kernel calls.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shutil
import uuid
from dataclasses import replace
from typing import Any

from ..cad.occt_threads import iges_guard
from ..cad.partdesign import member_frames
from ..cad.units import Quantity, UnitError, to_deg, to_mm
from ..facade.dispatch import Facade, HandlerContext
from ..facade.envelope import OperationArtifact
from ..facade.history import outside_undo
from ..facade.params import input_error
from ..publication.manifest import (
    PACKAGE_VERSION,
    SCHEMA_VERSION,
    ManifestViolation,
    SoftwareVersions,
    UnitsAndFrame,
    build_manifest,
)
from ..replica.header import document_label, document_name
from ..semantic.ids import SemanticId, new_revision_id
from .patches import (
    DEFAULT_DEVIATION_MM,
    distinct_patch_names,
    model_diagonal_mm,
    patch_name,
    suggested_deviation_mm,
    write_edges_obj,
    write_obj,
    write_stl,
    write_stl_binary,
)
from ..semantic.validate import Finding, Severity, validate_publication
from .cfd_geometry import cfd_geometry
from .ifc_classify import ifc_classify
from .ifc_export import ifc_export
from .ifc_import import ifc_import
from .model_bodies import (
    Survey, bodies as model_bodies, elements, export_shape, failed_rebuilds, failed_text, has_faces, is_container,
    left_out, model_objects, moved, moves_members, outermost, say_left_out, source_key as _source_key)
from .reimport import HANDLERS as REIMPORT_HANDLERS


class PublishError(RuntimeError):
    """A package could not be produced.

    Raised rather than returned. Contract E.4 makes refusal the default, and a
    handler that returned a partial package would leave the caller deciding
    whether to trust it -- which is the decision this service exists to make.
    """


# The five required rows in the GP6 publication gate.  These identifiers are
# part of the Facade payload; the GUI renders them but never re-classifies a
# finding or decides that a check ran.  Keeping the labels here is deliberate:
# only the validator knows which checks it actually executed.
REQUIRED_VALIDATION_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("geometry", "Geometry"),
    ("domain", "Domain"),
    ("naming", "Naming"),
    ("interfaces", "Interfaces"),
    ("units", "Units & CS"),
)


# Exhaustive classification of every finding currently emitted by the
# publication validator and the kernel diagnostics it composes.  There is no
# "else Geometry" fallback: a new finding must be deliberately classified or
# validation refuses to claim that all required categories were checked.
VALIDATION_FINDING_CATEGORIES: dict[str, str] = {
    # Geometry diagnostics (prep.diagnose).
    "GEOM.INVALID_SHAPE": "geometry",
    "GEOM.REBUILD_FAILED": "geometry",
    "GEOM.EMPTY": "geometry",
    "GEOM.FREE_EDGES": "geometry",
    "GEOM.NO_SOLID": "geometry",
    "GEOM.OPEN_SHELL": "geometry",
    "GEOM.ZERO_VOLUME": "geometry",
    "GEOM.SLIVER_FACES": "geometry",
    "GEOM.SHORT_EDGES": "geometry",
    "GEOM.MULTIPLE_SOLIDS": "geometry",
    "GEOM.NON_MANIFOLD": "geometry",
    # IB-06: interference findings. Keys agreed for prep.diagnose (A2); until
    # it emits them they simply never occur, but a publish gate that did not
    # know them would refuse the first model that has one as unclassified.
    "GEOM.SELF_INTERSECT": "geometry",
    "GEOM.OVERLAP": "geometry",
    "GEOM.OVERLAP_UNCHECKED": "geometry",
    "GEOM.THIN_GAP": "geometry",
    # CFD domain/partition gates.
    "VOLUME.NO_FLUID_VOLUME": "domain",
    "CFD.STALE_FLUID": "domain",
    "CFD.STALE_ZONE": "domain",
    "CFD.STALE_BODY": "domain",
    "PARTITION.OVERLAP": "domain",
    "PARTITION.UNASSIGNED_FACE": "domain",
    "PARTITION.UNREVIEWED_DEFAULT_WALL": "domain",
    # Naming completeness and persistence.
    "NAME.DUPLICATE_EXPORT": "naming",
    "NAME.EMPTY": "naming",
    "NAME.MUST_START_WITH_LETTER": "naming",
    "NAME.ILLEGAL_CHARACTERS": "naming",
    "NAME.TOO_LONG": "naming",
    "NAME.RESERVED": "naming",
    "NAME.CASE_CONVENTION": "naming",
    "NAME.EMPTY_REGION": "naming",
    "MEMBER.MISSING": "naming",
    "SEMANTIC.UNRESOLVED_REVIEW": "naming",
    "SEMANTIC.CRITICAL_UNREVIEWED": "naming",
    # Pairing and explicit internal-surface interpretation.
    "INTERFACE.NO_SIDES": "interfaces",
    "INTERFACE.SAME_SIDE": "interfaces",
    "INTERFACE.MISSING_SIDE": "interfaces",
    "INTERFACE.SIDE_ROLE": "interfaces",
    "INTERFACE.EMPTY_SIDE": "interfaces",
    "INTERFACE.SHARED_FACE": "interfaces",
    "INTERFACE.PARENT_UNVERIFIED": "interfaces",
    "INTERFACE.WRONG_PARENT": "interfaces",
    "INTERFACE.PLAUSIBILITY_UNVERIFIED": "interfaces",
    "INTERFACE.DEGENERATE_PAIR": "interfaces",
    "INTERFACE.AREA_MISMATCH": "interfaces",
    "INTERFACE.PAIR_CHECK_STALE": "interfaces",
    "INTERFACE.PERIODIC_NO_TRANSFORM": "interfaces",
    "INTERFACE.PERIODIC_TRANSFORM": "interfaces",
    "THIN.NO_INTERPRETATION": "interfaces",
    "THIN.UNKNOWN_INTERPRETATION": "interfaces",
    # Unit/scale diagnostics.
    "SCALE.SUSPICIOUSLY_SMALL": "units",
    "SCALE.SUSPICIOUSLY_LARGE": "units",
    "UNITS.INVALID_FRAME": "units",
}


_CATEGORY_CHECKS: dict[str, tuple[str, ...]] = {
    "geometry": (
        "kernel shape validity",
        "every published body could be rebuilt",
        "non-empty exact shape",
        "closed solid and non-zero volume",
        "free, short and sliver topology diagnostics",
        "self-intersection, body overlap and thin gaps (when diagnosed)",
    ),
    "domain": (
        "fluid volume exists",
        "boundary partition is complete and exclusive",
        "default-wall review is explicit",
    ),
    "naming": (
        "export names are valid and unique",
        "published regions and members are complete",
        "topology reconciliation reviews are resolved",
    ),
    "interfaces": (
        "two distinct, non-empty sides",
        "parent volumes and pair geometry are plausible",
        "thin surfaces have an explicit interpretation",
    ),
    "units": (
        "package units and coordinate frame are explicit",
        "model scale sanity was evaluated in millimetres",
    ),
}


def finding_category(finding_id: str) -> str:
    """Return the required GP6 category for a known validator finding.

    Unknown IDs are an unchecked validator evolution, not Geometry by
    default.  Refusing here prevents a future finding from making the wrong
    row red while four unrelated rows turn green.
    """
    try:
        return VALIDATION_FINDING_CATEGORIES[str(finding_id)]
    except KeyError:
        raise PublishError(
            "publication validator emitted unclassified finding %r; add it "
            "to VALIDATION_FINDING_CATEGORIES before claiming category evidence"
            % finding_id
        ) from None


def _foamcad():
    try:
        import FoamApp  # noqa: PLC0415

        return FoamApp
    except ImportError as exc:  # pragma: no cover - only outside FoamCAD
        raise PublishError(
            "publication requires a FoamCAD runtime; foamcad.publish.handlers "
            "cannot export geometry outside one"
        ) from exc


def _require(ctx: HandlerContext, name: str) -> Any:
    try:
        return ctx.command.params[name]
    except KeyError:
        raise input_error(PublishError(
            f"{ctx.command.command_id} requires parameter {name!r}; given: "
            f"{sorted(ctx.command.params)}"
        )) from None


def _out_dir(ctx: HandlerContext) -> str:
    path = str(_require(ctx, "output_dir"))
    os.makedirs(path, exist_ok=True)
    return path


@contextlib.contextmanager
def all_or_nothing(ctx: HandlerContext, out: str):
    """A folder to write several files into; they reach *out* together at the end, or none does (F-16-17).

    The artifacts recorded meanwhile are given the paths in *out*."""
    out, first = str(out), len(ctx.artifacts)
    made = not os.path.isdir(out)
    os.makedirs(out, exist_ok=True)
    staging = os.path.join(out, ".foamcad-" + uuid.uuid4().hex[:8])
    os.mkdir(staging)

    def placed(value):
        if isinstance(value, str):
            return value.replace(staging, out)
        if isinstance(value, dict):
            return {key: placed(item) for key, item in value.items()}
        return type(value)(placed(item) for item in value) if type(value) in (list, tuple) else value

    done = False
    try:
        yield staging
        files = {}
        for folder, _folders, names in os.walk(staging):
            os.makedirs(placed(folder), exist_ok=True)
            files.update({os.path.join(placed(folder), name): os.path.join(folder, name) for name in names})
        put_in_place(files)
        done = True
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if made and not done and not os.listdir(out):
            os.rmdir(out)
    ctx.artifacts[first:] = [replace(a, path=placed(a.path), payload=placed(a.payload))
                             for a in ctx.artifacts[first:]]


def _external_faces(ctx: HandlerContext):
    from ..naming.handlers import _external_faces as faces  # noqa: PLC0415

    return faces(ctx)


def _published_volume_objects(ctx: HandlerContext) -> set[str]:
    """Object names that a published volume requires to be solid."""
    required: set[str] = set()
    revision = ctx.revision.rev_id
    for region in ctx.regions.published_regions(revision):
        if region.sem_id.kind.value != "volreg":
            continue
        membership = ctx.regions.memberships.get((region.sem_id, revision))
        if membership is not None:
            required.update(ref.object_name for ref in membership.members)
    return required


#: Interference findings that always block a publication (IB-06).
_INTERFERENCE_BLOCKS = frozenset({"GEOM.SELF_INTERSECT", "GEOM.OVERLAP"})


def _kernel_findings(ctx: HandlerContext, faces) -> tuple[list[Finding], bool, bool, list[str]]:
    """Run read-only geometry and scale checks over the included model.

    The booleans independently report whether the Geometry and Units rows were
    actually checked. A missing kernel method is not converted into a pass;
    its short reason is carried as evidence and both dependent rows remain
    NOT CHECKED.
    """
    reasons: list[str] = []
    if ctx.document is None or not faces:
        return [], False, False, ["no readable included geometry"]

    names = sorted({ref.object_name for ref in faces})
    objects = [ctx.document.getObject(name) for name in names]
    objects = [obj for obj in objects if obj is not None]
    if len(objects) != len(names):
        missing = sorted(set(names) - {obj.Name for obj in objects})
        return [], False, False, ["missing geometry object(s): " + ", ".join(missing)]

    from ..cad import loft_precheck  # noqa: PLC0415
    from ..cad.partdesign import world_shape  # noqa: PLC0415
    from ..prep import diagnose  # noqa: PLC0415 - kernel adapter is lazy

    findings: list[Finding] = []
    # BUG-2722: a loft OCC built wrong from degenerate sections passes the kernel's validity check
    loft_faults = loft_precheck.faults(loft_precheck.features(ctx.document))
    geometry_checked = True
    units_checked = True
    required_solids = _published_volume_objects(ctx)
    # where the model shows them: bodies of two moved components must not meet at their own origins (F-11-3)
    shapes = {obj.Name: world_shape(obj) if hasattr(obj, "Shape") else None for obj in objects}
    for obj in objects:
        shape = shapes[obj.Name]
        if shape is None or getattr(shape, "isNull", lambda: True)():
            geometry_checked = False
            units_checked = False
            reasons.append("%s has no readable exact shape" % obj.Name)
            continue
        try:
            diagnosis = diagnose.analyze(shape, obj.Name)
        except Exception as exc:  # noqa: BLE001 - inability to inspect is evidence
            geometry_checked = False
            units_checked = False
            reasons.append(
                "%s kernel diagnostics unavailable (%s)"
                % (obj.Name, type(exc).__name__)
            )
            continue

        for finding in diagnosis.findings:
            # A generic imported surface is a warning during preparation. A
            # body explicitly published as a volume is required to be solid.
            if finding.finding_id == "GEOM.NO_SOLID" and obj.Name in required_solids:
                finding = replace(
                    finding,
                    severity=Severity.BLOCKING,
                    explanation=(
                        finding.explanation
                        + "; this object is referenced by a published volume region"
                    ),
                )
            # IB-06: a self-intersecting face or two bodies sharing volume
            # meshes as garbage, so publication blocks whatever severity the
            # diagnosis gave it. A thin gap may be intended; it keeps its own.
            if finding.finding_id in _INTERFERENCE_BLOCKS and finding.severity is not Severity.BLOCKING:
                finding = replace(finding, severity=Severity.BLOCKING)
            findings.append(finding)

        wrong = loft_precheck.blamed(obj, loft_faults)
        if wrong is not None:
            explanation = (f"loft {wrong[0]} is wrong for its sections although the kernel reports it valid: "
                           f"{wrong[1]['message']}")
            suggested_action = wrong[1]["hint"] or "fix the loft's sections"
            if wrong[1]["code"] in (loft_precheck.NO_VOLUME, loft_precheck.SWEEP_FOLDS):
                explanation = f"{wrong[0]} is wrong although the kernel reports it valid: {wrong[1]['message']}"
                suggested_action = wrong[1]["hint"] or "change its sections or its path"
            findings.append(Finding(
                finding_id="GEOM.INVALID_SHAPE", severity=Severity.BLOCKING, entity=obj.Name, explanation=explanation,
                evidence={"loft": wrong[0], "code": wrong[1]["code"], "station": wrong[1]["station"]},
                suggested_action=suggested_action, auto_repair_available=False))

        try:
            findings.extend(diagnose.scale_sanity(shape, obj.Name))
        except Exception as exc:  # noqa: BLE001 - scale was not checked
            units_checked = False
            reasons.append(
                "%s scale diagnostics unavailable (%s)"
                % (obj.Name, type(exc).__name__)
            )

    # IB-06: overlap, self-intersection and thin gaps across every included
    # solid, so two published bodies sharing volume cannot reach a mesher.
    bodies = [
        ("%s.Solid%d" % (obj.Name, index), solid)
        for obj in objects
        for index, solid in enumerate(getattr(shapes[obj.Name], "Solids", []) or [], start=1)
    ]
    if bodies:
        try:
            for finding in diagnose.interference_findings(bodies):
                if finding.finding_id in _INTERFERENCE_BLOCKS and finding.severity is not Severity.BLOCKING:
                    finding = replace(finding, severity=Severity.BLOCKING)
                findings.append(finding)
        except Exception as exc:  # noqa: BLE001 - interference was not checked
            geometry_checked = False
            reasons.append("interference diagnostics unavailable (%s)" % type(exc).__name__)

    # This is the exact frame generate_manifest writes. Assert it here so the
    # Units row is evidence about the publication contract, not a GUI label.
    frame = UnitsAndFrame()
    expected_frame = {
        "length_unit": "mm",
        "angle_unit": "deg",
        "coordinate_system": "global",
        "handedness": "right",
        "up_axis": "Z",
    }
    if frame.to_dict() != expected_frame:
        findings.append(
            Finding(
                finding_id="UNITS.INVALID_FRAME",
                severity=Severity.BLOCKING,
                entity=str(ctx.revision.rev_id),
                explanation="the publication unit/coordinate frame is not the canonical contract",
                evidence={"expected": expected_frame, "actual": frame.to_dict()},
                suggested_action="restore the explicit publication frame contract",
                auto_repair_available=False,
            )
        )

    return findings, geometry_checked, units_checked, reasons


def _category_evidence(
    findings: list[Finding],
    *,
    partition_checked: bool,
    geometry_checked: bool,
    units_checked: bool,
    unchecked_reasons: list[str],
) -> list[dict[str, Any]]:
    """Per-category proof consumed by the GP6 panel through the Facade."""
    checked = {
        "geometry": geometry_checked,
        # These families include geometry-dependent gates (partition
        # completeness and member existence), so an empty enumeration is not
        # a complete check.
        "domain": partition_checked,
        "naming": partition_checked,
        "interfaces": True,
        "units": units_checked,
    }
    by_category: dict[str, list[Finding]] = {
        category_id: [] for category_id, _label in REQUIRED_VALIDATION_CATEGORIES
    }
    for finding in findings:
        by_category[finding_category(finding.finding_id)].append(finding)

    evidence = []
    for category_id, label in REQUIRED_VALIDATION_CATEGORIES:
        category_findings = by_category[category_id]
        blocking = [item for item in category_findings if item.severity is Severity.BLOCKING]
        was_checked = bool(checked[category_id])
        evidence.append(
            {
                "id": category_id,
                "label": label,
                "checked": was_checked,
                "passed": was_checked and not blocking,
                "blocking": len(blocking),
                "warnings": sum(
                    item.severity in (Severity.WARNING, Severity.RECOMMENDATION)
                    for item in category_findings
                ),
                "finding_ids": [item.finding_id for item in category_findings],
                "checks": list(_CATEGORY_CHECKS[category_id]),
                "unchecked_reasons": list(unchecked_reasons) if not was_checked else [],
            }
        )
    return evidence


def _stale_dependency_findings(ctx: HandlerContext, faces) -> list[Finding]:
    """A fluid or zone that no longer matches its walls blocks the export (N9-18b).

    Blocking when the stale object is part of what would be written (it holds a published
    face, or it is a published volume); a warning when it is only lying in the document.
    The explanation names the object, why it is stale and the next action.
    """
    if ctx.document is None:
        return []
    from ..cfd.handlers import stale_derived_objects, stale_text  # noqa: PLC0415

    included = {ref.object_name for ref in faces} | _published_volume_objects(ctx)
    findings = []
    for item in stale_derived_objects(ctx.document):
        used = item["object"] in included
        findings.append(
            Finding(
                finding_id={"fluid": "CFD.STALE_FLUID", "zone": "CFD.STALE_ZONE"}.get(item["kind"], "CFD.STALE_BODY"),
                severity=Severity.BLOCKING if used else Severity.WARNING,
                entity=item["object"],
                explanation=stale_text(item),
                evidence={"object": item["object"], "kind": item["kind"],
                          "because": item["because"], "published": used},
                suggested_action=item["action"],
                auto_repair_available=False,
            )
        )
    return findings


def _failed_rebuild_findings(ctx: HandlerContext, faces) -> list[Finding]:
    """A published body that is in error, or is made from something that is, blocks the export (F-11-27)."""
    if ctx.document is None:
        return []
    revision = ctx.revision.rev_id
    names = {ref.object_name for ref in faces} | {
        ref.object_name for region in ctx.regions.published_regions(revision)
        if (region.sem_id, revision) in ctx.regions.memberships
        for ref in ctx.regions.membership(region.sem_id, revision).members}
    published = [obj for obj in map(ctx.document.getObject, sorted(names)) if obj is not None]
    action = "undo the last change, or correct or suppress the feature, then publish again"
    return [
        Finding(
            finding_id="GEOM.REBUILD_FAILED",
            severity=Severity.BLOCKING,
            entity=body.Name,
            explanation=f"{failed_text(body, failed, reason)}. Next: {action}",
            evidence={"object": body.Name, "failed": failed.Name, "error": reason},
            suggested_action=action,
            auto_repair_available=False,
        )
        for body, failed, reason in failed_rebuilds(published)
    ]


def _validate(ctx: HandlerContext):
    """§12.16's gates. Contract E.4: nothing is produced unless these pass."""
    faces = _external_faces(ctx)
    report = validate_publication(
        ctx.regions,
        ctx.revision.rev_id,
        required_external_faces=faces or None,
        require_fluid_volume=bool(
            ctx.command.params.get("require_fluid_volume", True)
        ),
        frames=member_frames(ctx.document),
    )
    kernel_findings, geometry_checked, units_checked, reasons = _kernel_findings(
        ctx, faces
    )
    report.findings.extend(kernel_findings)
    # first: the refusal quotes the first four
    report.findings[:0] = _failed_rebuild_findings(ctx, faces) + _stale_dependency_findings(ctx, faces)
    categories = _category_evidence(
        report.findings,
        partition_checked=bool(faces),
        geometry_checked=geometry_checked,
        units_checked=units_checked,
        unchecked_reasons=reasons,
    )
    return report, faces, categories


def _refuse_if_unpublishable(ctx: HandlerContext, report, faces, categories) -> None:
    if not faces:
        # A partition check that examined nothing is not a passed partition
        # check. Publishing on it would ship whatever nobody looked at.
        raise PublishError(
            f"{ctx.command.command_id}: no geometry could be read, so the "
            f"boundary partition was never checked. Contract E.4 refuses on "
            f"an unchecked partition rather than publishing an unknown."
        )
    unchecked = [row["label"] for row in categories if not row["checked"]]
    if unchecked:
        raise PublishError(
            f"{ctx.command.command_id}: required validation categories were "
            f"not checked ({', '.join(unchecked)}). Contract E.4 refuses an "
            f"unknown rather than treating it as PASS."
        )
    if not report.is_publishable:
        detail = "; ".join(f.explanation for f in report.blocking[:4])
        raise PublishError(
            f"{ctx.command.command_id}: {len(report.blocking)} blocking "
            f"finding(s); Contract E.4 refuses. {detail}"
        )


def _software(ctx: HandlerContext) -> SoftwareVersions:
    FoamApp = _foamcad()
    config = FoamApp.ConfigDump()
    return SoftwareVersions(
        foamcad=str(config.get("ExeVersion", "") or "0.0.0"),
        core=".".join(FoamApp.Version()[0:3]),
        occt=str(config.get("OCC_VERSION", "") or "unknown"),
    )


def _published_objects(ctx: HandlerContext):
    """The objects a published region actually refers to.

    Only these. §16.4 keeps construction geometry, Boolean tools and caps out
    of a package by intent, and reading the document's object list instead
    would quietly put them back.
    """
    revision = ctx.revision.rev_id
    names: list[str] = []
    for region in ctx.regions.published_regions(revision):
        for ref in ctx.regions.membership(region.sem_id, revision).members:
            if ref.object_name not in names:
                names.append(ref.object_name)

    objects = []
    for name in names:
        obj = ctx.document.getObject(name) if ctx.document else None
        if obj is None:
            raise PublishError(
                f"{ctx.command.command_id}: a published region refers to "
                f"{name!r}, which is not in the document. The package would "
                f"describe geometry it does not contain."
            )
        objects.append(obj)
    from ..cad.assembly_export import check_exportable  # noqa: PLC0415

    check_exportable(objects, ctx.command.command_id)
    return objects


# --------------------------------------------------------------- operations


def validate_package(ctx: HandlerContext) -> None:
    """PUB.VALIDATE_PACKAGE (§12.16, Contract E.4): may this be published?

    A query. It reports rather than raising, because its whole job is to be
    asked *before* committing to a publish -- a user finding out at publish
    time has already stopped thinking about the model.
    """
    report, faces, categories = _validate(ctx)
    all_categories_pass = all(row["checked"] and row["passed"] for row in categories)
    ctx.artifacts.append(
        OperationArtifact(
            kind="package_validation",
            payload={
                "publishable": report.is_publishable and bool(faces) and all_categories_pass,
                "partition_checked": bool(faces),
                "faces_examined": len(faces),
                "summary": report.summary(),
                "category_evidence": categories,
                "blocking": [
                    {
                        "id": f.finding_id,
                        "category": finding_category(f.finding_id),
                        "entity": f.entity,
                        "why": f.explanation,
                    }
                    for f in report.blocking
                ],
                # D-B036-2: the warnings the summary counts, listed so the panel can show them
                "warnings": [
                    {"id": f.finding_id, "category": finding_category(f.finding_id), "entity": f.entity,
                     "why": f.explanation}
                    for f in report.warnings
                ],
            },
        )
    )
    if not faces:
        ctx.warnings.append(
            "no geometry could be read, so the boundary partition was not "
            "checked. This is not a pass."
        )
    for finding in report.blocking:
        ctx.warnings.append(f"blocking: {finding.explanation}")


def generate_exact(ctx: HandlerContext) -> None:
    """PUB.GENERATE_EXACT (§17.1): the exact B-rep, for meshing.

    STEP, because §17.1 wants exact geometry a downstream mesher can read, and
    a kernel-native BREP would tie the package to this OCCT version.

    Written through XCAF (`write_xcaf`), not `Part.export`: the latter drops
    every product name, so a downstream reader saw anonymous solids.
    """
    report, faces, categories = _validate(ctx)
    _refuse_if_unpublishable(ctx, report, faces, categories)

    objects = _published_objects(ctx)
    if not objects:
        raise PublishError(
            f"{ctx.command.command_id}: no published region refers to any "
            f"geometry; there is nothing to export"
        )

    path = os.path.join(_out_dir(ctx), "geometry.step")
    faces, _bodies, colours = _region_names(ctx, published_only=True)
    written = write_xcaf(objects, path, face_names=faces, colours=colours)
    ctx.artifacts.append(
        OperationArtifact(
            kind="exact_geometry",
            path=path,
            payload={"format": "step", "objects": [o.Name for o in objects], **written},
        )
    )


def part_module():
    """The Part kernel module, for callers outside the adapter packages.

    3.2 keeps the kernel boundary thin and in known places: only the adapter
    packages may import FoamCAD. A caller that needs Part therefore asks an
    adapter for it instead of importing it directly, so the boundary stays
    one grep wide and the missing-runtime error is raised in one place.
    """
    return _part()


def _part():
    try:
        import Part  # noqa: PLC0415

        return Part
    except ImportError as exc:  # pragma: no cover
        raise PublishError(
            "publication requires a FoamCAD runtime with Part"
        ) from exc


# ------------------------------------------------------ names and exchange

#: OCCT `write.step.schema` values. AP242 is the default: it is what current
#: CAD and CFD importers expect, and it carries product names like AP214.
STEP_SCHEMAS = {"AP203": "AP203", "AP214": "AP214IS", "AP242": "AP242DIS"}

#: Length units STEP and IGES can be written in (BUG-1070): OCCT unit name -> millimetres per unit.
#: OCCT 7.x's STEP writer only relabels `write.step.unit` (coordinates stay millimetre numbers), so
#: `write_xcaf` writes copies scaled into the unit; OCCT 8's STEP writer converts by itself (a pre-scaled
#: copy would be scaled twice), and its IGES writer always has.
EXCHANGE_UNITS = {"MM": 1.0, "CM": 10.0, "M": 1000.0, "INCH": 25.4, "FT": 304.8}


def step_writer_converts() -> bool:
    """True when the STEP writer rescales coordinates into `write.step.unit` (OCCT 8 and later)."""
    try:
        version = str(_foamcad().ConfigDump().get("OCC_VERSION", "") or "0")
        return int(version.split(".")[0]) >= 8
    except (AttributeError, ValueError):
        return False

#: Colour of a face that no surface region names.
_UNNAMED_COLOUR = (0.8, 0.8, 0.8)


def _region_colour(index: int) -> tuple[float, float, float]:
    """A deterministic, well-separated colour per region (golden-angle hue)."""
    import colorsys  # noqa: PLC0415

    red, green, blue = colorsys.hsv_to_rgb((index * 0.618033988749895) % 1.0, 0.65, 0.85)
    return (round(red, 4), round(green, 4), round(blue, 4))


def _region_names(ctx: HandlerContext, *, published_only: bool):
    """Region names for exchange formats, from the semantic region table.

    Returns ``(faces, bodies, colours)``:

    - ``faces``: ``{object_name: {"FaceN": export_name}}`` for surface regions;
    - ``bodies``: ``{object_name: export_name}`` for volume regions that name
      a whole object;
    - ``colours``: ``{export_name: (r, g, b)}``, the region's own colour when
      set, else a stable generated one.

    Sorted by export name so a face claimed twice resolves the same way every
    run. A publication uses only published regions (§16.4); a plain export
    uses every region with members in this revision.
    """
    revision = ctx.revision.rev_id
    if published_only:
        regions = ctx.regions.published_regions(revision)
    else:
        regions = ctx.regions.regions_for_revision(revision)
    faces: dict[str, dict[str, str]] = {}
    bodies: dict[str, str] = {}
    colours: dict[str, tuple[float, float, float]] = {}
    for index, region in enumerate(sorted(regions, key=lambda r: r.export_name)):
        if not ctx.regions.has_membership(region.sem_id, revision):
            continue
        kind = region.sem_id.kind.value
        members = ctx.regions.membership(region.sem_id, revision).members
        if kind == "surfreg":
            colours[region.export_name] = tuple(region.color or _region_colour(index))
            for ref in members:
                if ref.subelement.startswith("Face"):
                    faces.setdefault(ref.object_name, {}).setdefault(
                        ref.subelement, region.export_name
                    )
        elif kind == "volreg":
            for ref in members:
                if not ref.subelement:
                    bodies.setdefault(ref.object_name, region.export_name)
    return faces, bodies, colours


def _body_name(obj, bodies: dict[str, str]) -> str:
    """The name of the body or its volume region, as typed; ``distinct_patch_names`` makes the patch name of it."""
    return str(bodies.get(obj.Name) or getattr(obj, "Label", "") or obj.Name)


def _named_apart(ctx: HandlerContext, work: list) -> list:
    """F-32-1: *work* with a patch name for each body name, so that two names never make one patch.

    "Öl" and "Äl" are both ``_l`` in letters, digits and underscores; the file then had one patch for two bodies."""
    regions = {name for _shape, _name, _body, own, *_rest in work for name in own.values()}
    # a body whose every face has a region has no patch of its own
    names, met = distinct_patch_names([body for _shape, _name, body, own, count, _steps in work
                                       if len(own) < max(1, count)], regions)
    for first, second in met:
        ctx.warnings.append(f"'{first}' and '{second}' would have the same patch name; '{second}' is written as "
                            f"{names[second]}.")
    return [(shape, name, names.get(body, body), *rest) for shape, name, body, *rest in work]


def _features(objects) -> list:
    """The shaped bodies of *objects*: themselves, or what their groups and
    links hold, each once (group exports, ISSUE-22)."""
    from ..cad.assembly_scale import is_suppressed  # noqa: PLC0415

    found: list = []

    def walk(obj):
        if is_suppressed(obj):
            return
        if obj.isDerivedFrom("App::Link"):
            obj = obj.getLinkedObject(True)
        if obj in found:
            return
        if obj.isDerivedFrom("Part::Feature"):
            if not obj.Shape.isNull():
                found.append(obj)
        elif obj.hasExtension("App::GroupExtension"):
            for child in obj.Group:
                if left_out(child, linked=True) is None:
                    walk(child)

    for obj in objects:
        walk(obj)
    return found


def _styles(objects) -> list:
    """What `Import.export(styles=...)` writes beyond face colours and names (BUG-440/441).

    (feature, "layer", name) for a body with a `Layer`; (feature, "edges", colours) for a
    body whose `FileEdgeColours` has one colour per edge. A link's colour override is not
    written: OCCT's STEP writer drops it (BUG-441, reported as a loss by step_compare).
    """
    from ..cad.assembly_scale import is_suppressed  # noqa: PLC0415

    styles: list = []
    seen: set = set()

    def walk(obj):
        if _source_key(obj) in seen:
            return
        seen.add(_source_key(obj))
        if obj.isDerivedFrom("App::Link"):
            if obj.LinkedObject is not None:
                walk(obj.LinkedObject)
        elif obj.isDerivedFrom("Part::Feature"):
            if obj.Shape.isNull():
                return
            layer = str(obj.Layer) if "Layer" in obj.PropertiesList else ""
            if layer:
                styles.append((obj, "layer", layer))
            edges = [tuple(c) for c in getattr(obj, "FileEdgeColours", ()) or ()]
            if edges and len(edges) == len(obj.Shape.Edges):
                styles.append((obj, "edges", edges))
        elif obj.hasExtension("App::GroupExtension"):
            members(obj.Group)

    def members(found):
        for obj in found:
            if not is_suppressed(obj):  # asked of a member, not of what a link points at
                walk(obj)

    members(objects)
    return styles


#: Up axes the mesh formats can write; Y rotates the Z-up model by -90 deg about X.
UP_AXES = ("Z", "Y")


@contextlib.contextmanager
def _park_export_source():
    """Keep scratch-copy edits from grouping an empty undo step onto the source (BUG-1570)."""
    FoamApp = _foamcad()
    getter = getattr(FoamApp, 'activeDocument', None)
    setter = getattr(FoamApp, 'setActiveDocument', None)
    active = getter() if getter is not None else None
    name = getattr(active, 'Name', None)
    if name and setter is not None:
        setter('')
    try:
        yield
    finally:
        if name and setter is not None:
            from ..facade.history import restore_active_document
            restore_active_document(name)


def write_xcaf(objects, path: str, *, face_names=None, colours=None, schema: str = "AP242",
               export_hidden: bool = True, deviation: float | None = None, unit: str = "MM",
               frame=None) -> dict:
    """Write STEP, IGES or glTF through XCAF (`Import.export`), keeping names.

    Each object becomes a named product (its Label). Faces that a surface
    region names are coloured with that region's colour and carry the region
    name: in STEP as the face's own name (the representation item name, which
    OCCT-based readers load as a sub-shape name), in IGES as the face entity's
    406 name property, in glTF as the primitive's `extras.name`; the colour -> region
    table is returned for the caller to publish beside the file. A body with
    no region names keeps the colours it was imported with (`FileColours`,
    ISSUE-22). Bodies inside groups get the same, so a group export keeps them.

    The STEP schema is a process-wide OCCT static; it is set for this write
    and restored to the user's preference afterwards.

    ``unit`` (an `EXCHANGE_UNITS` key) writes STEP/IGES lengths in that unit, converted, not
    relabelled (BUG-1070). ``frame`` (a FoamCAD Placement) writes coordinates relative to it
    (BUG-1071). An assembly (parts, groups, links) is rebuilt as a scaled/moved copy with its tree kept
    (`_mirror_scaled_tree`), and so is one that stands elsewhere in the model than the writer would put it or that holds
    objects that are not written; an assembly that cannot be mirrored faithfully is refused with the reason, never
    flattened (BUG-1882). Bodies without structure are written as one product per placed body.

    A suppressed component is not written (F-7-11); its label is in the answer's ``suppressed``.
    """
    FoamApp = _foamcad()
    Part = _part()
    import Import  # noqa: PLC0415

    suppressed = suppressed_below(objects)
    objects = [obj for obj in objects if obj not in suppressed]
    if suppressed and not _features(objects):
        _refuse_all_suppressed()
    face_names = face_names or {}
    colours = colours or {}
    home = _source_key(objects[0])[0] if objects else ""    # the regions name faces of this document only (F-31-4)
    faces = []
    used: dict[str, tuple[float, float, float]] = {}
    for obj in _features(objects):
        count = len(obj.Shape.Faces)
        own = face_names.get(obj.Name) if _source_key(obj)[0] == home else None
        if not own:
            kept = [tuple(c) for c in getattr(obj, "FileColours", ()) or ()]
            kept = kept * count if len(kept) == 1 else kept
            kept_names = [str(n) for n in getattr(obj, "FileFaceNames", ()) or ()]
            if len(kept_names) != count:
                kept_names = []     # a name list from another shape is not carried
            if count and len(kept) == count:
                faces.append((obj, kept, kept_names))
            elif count and kept_names and any(kept_names):
                faces.append((obj, [_UNNAMED_COLOUR] * count, kept_names))
            continue
        per_face, names = [], []
        for index in range(1, count + 1):
            region = own.get(f"Face{index}")
            colour = colours.get(region, _UNNAMED_COLOUR) if region else _UNNAMED_COLOUR
            if region:
                used[region] = colour
            per_face.append(colour)
            names.append(region or "")
        faces.append((obj, per_face, names))
    named = _link_names(objects, face_names)
    for names in named.values():
        used.update({region: colours.get(region, _UNNAMED_COLOUR) for region in names if region})

    is_step = path.lower().endswith((".step", ".stp"))
    is_iges = path.lower().endswith((".iges", ".igs"))
    is_gltf = path.lower().endswith((".glb", ".gltf"))
    unit = str(unit).upper()
    if unit not in EXCHANGE_UNITS or (unit != "MM" and not (is_step or is_iges)):
        raise PublishError(f"unit {unit!r} is not written to {os.path.basename(path)}; "
                           f"STEP and IGES take one of {list(EXCHANGE_UNITS)}")
    if is_step and schema not in STEP_SCHEMAS:
        raise PublishError(f"unknown STEP schema {schema!r}; expected one of {sorted(STEP_SCHEMAS)}")
    styles = _styles(objects)
    # OCCT's IGES writer converts to write.iges.unit itself, and so does OCCT 8's STEP writer;
    # only an OCCT 7 STEP writer needs scaled copies.
    scale = 1.0 / EXCHANGE_UNITS[unit] if is_step and not step_writer_converts() else 1.0
    omitted: list = []     # objects without geometry that the kept assembly tree leaves out (BUG-1882)
    in_unit = is_step and unit != "MM"    # a non-mm STEP is written from placed copies on either OCCT
    # a link's colour override cannot be written on the occurrence (OCCT's writer drops it), so the tree is
    # rebuilt with that instance as its own product carrying the colour on its faces (BUG-441)
    tinted = _has_instance_colours(objects)
    # a link with face names of its own is its own product too: its target may be shown elsewhere with other names
    carriers = faces + [(row.target, None, names) for link, names in named.items()
                        for row in model_bodies([objects[0].Document.getObject(link[1])])]
    lone = _lone_named_faces(carriers)    # FC-1: a named stand-alone sheet is written as a one-face shell
    located = _located_named_faces(carriers)    # BUG-4652: a named face that is another face moved
    alone, structure, survey = _placed_alone(objects), _has_structure(objects), Survey(objects)
    # The writer gives every object its own placement only, and none at all to a lone one: what stands elsewhere in the
    # model goes through copies. So does a tree with members that are left out while others like them stay (PLAN-038).
    displaced = not alone and (any(moved(o.getParentGeoFeatureGroup()) for o in objects
                                   if o.getParentGeoFeatureGroup() is not None)
                               or (structure and len(objects) == 1 and moved(objects[0])))
    # OCCT's glTF writer leaves a scaled occurrence out, or writes it unscaled: such a model is written as loose bodies
    loose = is_gltf and structure and _has_scaled_link(objects)
    # a glTF mesh is known by its body's name only, so equal ones are told apart in a copy (F-31-4)
    alike = is_gltf and _same_label(objects)
    tree = structure and not loose and (
        frame is not None or in_unit or tinted or named or displaced or survey.own_tree or alike)
    export_hidden = export_hidden and not survey.left_out    # without copies every member left out is hidden
    scratch_copies = (tree or loose or frame is not None or in_unit or alone or displaced or alike
                      or bool(lone) or bool(located))
    if scratch_copies:
        if tree:
            copies = _scaled_tree(objects, faces, styles, scale, frame, omitted, lone, located,
                                  frame is None and not in_unit, named, colours)
        else:
            copies = _framed_copies(objects, faces, styles, frame, scale, lone, located, named, colours)
    else:
        copies = contextlib.nullcontext((list(objects), faces, styles))
    preference = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part/STEP")
    iges_preference = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part/IGES")
    parking = _park_export_source() if scratch_copies else contextlib.nullcontext()
    with parking, copies as (written_objects, faces, styles), _shapes_of_their_own(written_objects):
        bodies = [getattr(obj, "Label", obj.Name) for obj in (objects if tree else written_objects)]
        labels = {}    # glTF from copies: the name each is written under -> its own
        if is_gltf and scratch_copies and written_objects:
            for index, obj in enumerate(written_objects[0].Document.Objects):
                labels["FoamCADCopy%d" % index] = obj.Label
                obj.Label = "FoamCADCopy%d" % index
        if is_gltf:
            # The glTF writer only writes triangulated faces; headless nothing has
            # meshed them yet, and a file of empty nodes would be written.
            for obj in _features(written_objects):
                obj.Shape.tessellate(DEFAULT_DEVIATION_MM if deviation is None else deviation)
        try:
            if is_step:
                Part.setStaticValue("write.step.schema", STEP_SCHEMAS[schema])
                # Always set: a stock "Unit" preference of M would otherwise relabel mm numbers.
                Part.setStaticValue("write.step.unit", unit)
            if is_iges:
                Part.setStaticValue("write.iges.unit", unit)
            extra = {"styles": styles} if styles else {}
            with iges_guard(path):  # OCCT 8 IGES is not thread-safe
                Import.export(list(written_objects), path, exportHidden=export_hidden, legacy=False,
                              faces=faces, **extra)
        finally:
            if is_step:
                Part.setStaticValue("write.step.schema", preference.GetString("Scheme", "AP214IS"))
                Part.setStaticValue("write.step.unit", ("MM", "M", "INCH")[preference.GetInt("Unit", 0) % 3])
            if is_iges:
                Part.setStaticValue("write.iges.unit", ("MM", "M", "INCH")[iges_preference.GetInt("Unit", 0) % 3])
        if is_gltf:    # the copies are gone below
            _edit_gltf(path, lambda gltf: _name_gltf_faces(gltf, faces, labels))

    return {
        "schema": schema if is_step else None,
        "bodies": bodies,
        **({"tree_omitted": omitted} if omitted else {}),
        **({"suppressed": [obj.Label for obj in suppressed]} if suppressed else {}),
        "region_colours": {name: list(colour) for name, colour in sorted(used.items())},
        # Every format writes the region names on their faces: STEP as the
        # face's name, IGES as its 406 name property, glTF as primitive extras.
        "face_names": sorted(used),
    }


def _global_placement(obj):
    """*obj*'s placement in the document: its own, then each containing part's. (An App::Link has no
    ``getGlobalPlacement``, so the container chain is walked.)"""
    if hasattr(obj, "getGlobalPlacement"):
        return obj.getGlobalPlacement()
    placement = obj.Placement
    parent = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
    while parent is not None:
        placement = parent.Placement.multiply(placement)
        parent = parent.getParentGeoFeatureGroup()
    return placement


def _link_names(objects, face_names: dict) -> dict:
    """{link (`source_key`): [region name or "" for each face the link shows]} for the links among or below *objects*
    whose own faces are named (an occurrence in an assembly). A link whose faces are not those of its bodies one after
    the other is left out."""
    found: dict = {}

    def look(link):
        own = face_names.get(link.Name) if link.Document == objects[0].Document else None
        if own and not getattr(link, "ElementCount", 0):
            shown = [face.Area for face in _part().getShape(link).Faces]
            written = [face.Area for row in model_bodies([link]) for face in row.Shape.Faces]
            if len(shown) == len(written) and all(abs(a - b) <= 1e-6 * max(a, b) for a, b in zip(shown, written)):
                found[_source_key(link)] = [own.get("Face%d" % (n + 1), "") for n in range(len(shown))]
        return False

    _any_link(objects, look)
    return found


def _region_colours(names, colours: dict) -> list:
    return [colours.get(name, _UNNAMED_COLOUR) if name else _UNNAMED_COLOUR for name in names]


def _lone_named_faces(faces) -> set:
    """The bodies (`source_key`) whose whole shape is one face that carries a name (a fan disc, a porous screen).

    OCCT's XCAF writer names a face by adding it as a sub-shape of its product, and a shape is not a sub-shape of
    itself ("Failed to add subshape Face1"), so such a sheet reached the STEP without its name (FC-1). Their copies
    are written as a shell holding that one face."""
    return {_source_key(obj) for obj, _colours, names in faces
            if any(names) and obj.isDerivedFrom("Part::Feature") and obj.Shape.ShapeType == "Face"}


def _located_named_faces(faces) -> set:
    """The bodies (`source_key`) with face names whose faces carry their own moves (a location below the body's).

    An extruded or parametric body keeps a cap as the other cap moved: a Part::Cylinder sector's top is its bottom
    moved up. OCCT's STEP writer drops the name of such a face, and names are matched by the underlying face, so a
    shared one lent its name to the wrong cap (BUG-4652: rim expected 3, read 2). Their copies are written with the
    moves baked into the geometry (`removeLocations`: same faces, same order)."""
    out = set()
    for obj, _colours, names in faces:
        if any(names) and obj.isDerivedFrom("Part::Feature"):
            own = obj.Shape.Placement
            if any(not face.Placement.isSame(own, 1e-12) for face in obj.Shape.Faces):
                out.add(_source_key(obj))
    return out


def _placed_alone(objects) -> bool:
    """One placed body written on its own: `Import.export` writes a lone non-assembly shape without its placement
    (ExportOCAF2, keepPlacement off), so the file would hold it at the origin (BUG-1180). Its placement is baked
    into a copy instead."""
    if len(objects) != 1:
        return False
    obj = objects[0]
    target = obj.getLinkedObject(True) if obj.isDerivedFrom("App::Link") else obj
    if not target.isDerivedFrom("Part::Feature"):
        return False
    placement = _global_placement(obj)
    return not placement.isIdentity()


def _refuse_all_suppressed():
    raise input_error(PublishError("every part to export is suppressed, so nothing was written"))


def _name_scratch(doc, objects) -> None:
    """The scratch document's label becomes the file's root product name: the model's, not "FoamCADExportFrame"."""
    source = objects[0].Document if objects else None
    if source is not None:
        doc.Label = document_label(source)  # BUG-2804: the user's document, not a worker replica


def _relabel(copy, label: str) -> None:
    """Give *copy* its product name, also when a part of another file has it already (F-31-4): a document numbers equal
    labels ("Body001") unless the user's preference allows them, so it is on for this one assignment."""
    copy.Label = label
    if copy.Label == label:
        return
    group = _foamcad().ParamGet("User parameter:BaseApp/Preferences/Document")
    stored = "DuplicateLabels" in group.GetBools()
    group.SetBool("DuplicateLabels", True)
    try:
        copy.Label = label
    finally:
        group.SetBool("DuplicateLabels", False) if stored else group.RemBool("DuplicateLabels")


def _same_label(objects) -> bool:
    labels = [obj.Label for obj in _features(objects)]
    return len(set(labels)) < len(labels)


def _has_structure(objects) -> bool:
    """True when *objects* hold an assembly: a link, or a group/part with members."""
    return any(o.isDerivedFrom("App::Link")
               or (not o.isDerivedFrom("Part::Feature") and o.hasExtension("App::GroupExtension"))
               for o in objects)


def _link_tint(link):
    """The colour a link overrides its target with (its first `FileColours` entry), or None. A link without that
    property answers with its target's, which are no override."""
    colours = list(link.FileColours) if "FileColours" in link.PropertiesList else []
    return tuple(colours[0]) if colours else None


def _has_instance_colours(objects) -> bool:
    """True when a link below *objects* carries a colour override (BUG-441)."""
    return _any_link(objects, lambda link: _link_tint(link) is not None)


def _has_scaled_link(objects) -> bool:
    """True when a link below *objects* shows its target larger or smaller."""
    return _any_link(objects, lambda link: any(abs(v - 1.0) > 1e-9 for v in link.ScaleVector))


def _any_link(objects, test) -> bool:
    """True when *test* holds for a link among or below *objects*."""
    seen: set = set()

    def walk(obj):
        if _source_key(obj) in seen:
            return False
        seen.add(_source_key(obj))
        if obj.isDerivedFrom("App::Link"):
            return bool(test(obj)) or (obj.LinkedObject is not None and walk(obj.LinkedObject))
        if not obj.isDerivedFrom("Part::Feature") and obj.hasExtension("App::GroupExtension"):
            return any(walk(child) for child in obj.Group)
        return False

    return any(walk(o) for o in objects)


def suppressed_below(objects) -> list:
    """The suppressed components among *objects* and below them (F-7-11)."""
    from ..cad.assembly_scale import is_suppressed  # noqa: PLC0415

    found, seen = [], set()

    def walk(obj):
        if not hasattr(obj, "isDerivedFrom") or _source_key(obj) in seen:
            return
        seen.add(_source_key(obj))
        if obj.isDerivedFrom("App::Link"):
            walk(obj.LinkedObject)
        elif not obj.isDerivedFrom("Part::Feature") and obj.hasExtension("App::GroupExtension"):
            members(obj.Group)

    def members(group):
        for obj in group:
            if not is_suppressed(obj):  # asked of a member, not of what a link points at
                walk(obj)
            elif obj not in found:
                found.append(obj)

    members(objects)
    return found


@contextlib.contextmanager
def without_suppressed(objects, faces=(), styles=()):
    """Yield ``(objects, faces, styles)`` for a writer, without the suppressed components (F-7-11).

    *objects* themselves when nothing below them is suppressed. Otherwise a copy of the tree in a hidden temporary
    document; a lone root is copied without its own placement, which the writer drops too."""
    suppressed = suppressed_below(objects)
    if not suppressed:
        yield list(objects), list(faces), list(styles)
        return
    roots = [obj for obj in objects if obj not in suppressed]
    frame = _global_placement(roots[0]) if len(roots) == 1 else None
    with _park_export_source():
        doc, copies, new_faces, new_styles = _mirror_scaled_tree(roots, faces, styles, 1.0, frame, [], as_it_is=True)
        try:
            yield copies, new_faces, new_styles
        finally:
            _foamcad().closeDocument(doc.Name)


class _NoTree(Exception):
    """A structure the scaled/moved copy cannot mirror faithfully; the export is refused with the reason."""


def _mirror_scaled_tree(objects, faces, styles, scale: float, frame, omitted: list,
                        lone=frozenset(), located=frozenset(), as_it_is: bool = False, named=None, colours=None):
    """``(document, roots, faces, styles)``: *objects* rebuilt in a hidden scratch document with the assembly tree
    kept (parts, groups, links), every shape and every placement translation scaled by *scale* about the origin,
    and the roots moved into *frame* (a Placement; None = the document origin). A root's placement is its GLOBAL
    one, so a body or part named inside a placed part keeps where it is. Objects without geometry (a spreadsheet,
    a joint) are listed in *omitted*; members that are no part of the export (`left_out`) are skipped. *lone* and
    *located*: as in `_framed_copies`; *named*, *colours*: the face names of links (`_link_names`), each of which gets
    a copy of its target that carries them, and the colours of the regions; *as_it_is*: neither another unit nor a frame is asked for. Raises
    `_NoTree` (scratch document closed) for anything not mirrored
    faithfully: a link without a target and, in another unit or frame, a link array, a transform link or a
    copy-on-change link."""
    FoamApp = _foamcad()
    doc = FoamApp.newDocument("FoamCADExportFrame", hidden=True, temp=True)
    _name_scratch(doc, objects)
    mirrors: dict = {}
    tints: dict = {}        # mirrored copy name -> the colour its faces take (a link's override)
    given: dict = {}        # mirrored copy name -> the names its faces take (a named link's)
    to_frame = frame.inverse() if frame is not None else FoamApp.Placement()

    def place_of(obj):
        """Where *obj* puts what is in it; a folder or a BIM level moves nothing."""
        if not hasattr(obj, "Placement") or (is_container(obj) and not moves_members(obj)):
            return FoamApp.Placement()
        return obj.Placement

    def placed(placement):
        return FoamApp.Placement(placement.Base * scale, placement.Rotation)

    def root_placement(obj):
        if is_container(obj) and not moves_members(obj):
            return placed(to_frame)          # a plain group: its members are the roots, moved by the frame alone
        own = _global_placement(obj)
        return placed(to_frame.multiply(own))

    def under(push, placement):
        return push.multiply(placement) if push is not None else placement

    def geometry(obj) -> bool:
        return (obj.isDerivedFrom("App::Link") or obj.isDerivedFrom("Part::Feature")
                or obj.hasExtension("App::GroupExtension"))

    def mirror(obj, root=False, push=None, tint=None, linked=False, own=None):
        # A body named as a root AND held by another root's part is two copies: the root one moved by its global
        # placement, the one in the part by its placement in the part. `Import.export` drops a ROOT's placement
        # (ExportOCAF2, keepPlacement off: BUG-1180), so a root part's placement is pushed down onto its members
        # (`push`) and a root body has it baked into its shape.
        # *own*: the face names of the link this is a copy for, each body takes its part; such a copy is nobody else's
        key = (_source_key(obj), root, repr(push), tint, None if own is None else len(mirrors))
        if key in mirrors:
            return mirrors[key]
        if root and is_container(obj) and root_placement(obj).isIdentity() and place_of(obj).isIdentity():
            return mirror(obj, tint=tint, linked=linked)    # the part a link elsewhere shows: one place
        if push is not None and not push.isIdentity() and not obj.isDerivedFrom("App::Link"):
            # a member of a moved root: an instance of its (unmoved) copy, so a part that is also a link target
            # elsewhere stays one product with several usages
            target = mirror(obj, tint=tint, linked=linked, own=own)
            instance = doc.addObject("App::Link", obj.Name)
            instance.LinkedObject = target
            instance.Placement = push.multiply(placed(place_of(obj)))
            _relabel(instance, obj.Label)
            return instance
        if obj.isDerivedFrom("App::Link"):
            if obj.LinkedObject is None:
                raise _NoTree("link %s has no target" % obj.Label)
            if not hasattr(obj.LinkedObject, "isDerivedFrom"):  # an element of an object: written as its shape
                shape = _part().getShape(obj, "", needSubElement=False, transform=False).copy()
                shape.scale(scale)
                copy = doc.addObject("Part::Feature", obj.Name)
                copy.Shape = shape
                copy.Placement = root_placement(obj) if root else under(push, placed(obj.Placement))
                _relabel(copy, obj.Label)
                mirrors[key] = copy
                return copy
            if getattr(obj, "ElementCount", 0) and not as_it_is:
                raise _NoTree("link %s is an array (%d elements)" % (obj.Label, obj.ElementCount))
            if getattr(obj, "LinkTransform", False) and not as_it_is:
                raise _NoTree("link %s is a transform link" % obj.Label)
            if getattr(obj, "LinkCopyOnChange", "Disabled") != "Disabled" and not as_it_is:
                raise _NoTree("link %s is a copy-on-change link" % obj.Label)
            # an overridden instance links its own recoloured copy, so it is a product of its own colour
            if own is None and _source_key(obj) in (named or {}):
                own = list(named[_source_key(obj)])
            target = mirror(obj.LinkedObject, tint=_link_tint(obj) or tint, linked=True, own=own)
            copy = doc.addObject("App::Link", obj.Name)
            copy.LinkedObject = target
            copy.ScaleVector = obj.ScaleVector
            copy.LinkTransform = bool(getattr(obj, "LinkTransform", False))
            if getattr(obj, "ElementCount", 0):
                elements = list(obj.ElementList)
                copy.ShowElement = False
                copy.ElementCount = obj.ElementCount
                copy.PlacementList = [e.Placement for e in elements] if elements else obj.PlacementList
                copy.ScaleList = [e.ScaleVector for e in elements] if elements else obj.ScaleList
            copy.Placement = root_placement(obj) if root else under(push, placed(obj.Placement))
        elif obj.isDerivedFrom("Part::Feature"):
            if obj.Shape.isNull():
                raise _NoTree("%s has no shape" % obj.Label)
            shape = obj.Shape.copy()
            local = shape.Placement
            shape.Placement = FoamApp.Placement()
            shape.scale(scale)
            if _source_key(obj) in lone and shape.ShapeType == "Face":
                shape = _part().Shell([shape])
            if _source_key(obj) in located:
                shape = shape.removeLocations(False)
            copy = doc.addObject("Part::Feature", obj.Name)
            if own is not None:
                given[copy.Name] = own[:len(obj.Shape.Faces)]
                del own[:len(obj.Shape.Faces)]
            elif tint is not None:
                tints[copy.Name] = tint
            if root:
                copy.Shape = shape.transformed(root_placement(obj).toMatrix(), True)
            else:
                copy.Shape = shape
                copy.Placement = under(push, placed(local))
        elif obj.hasExtension("App::GroupExtension"):
            copy = doc.addObject("App::Part" if hasattr(obj, "Placement") else "App::DocumentObjectGroup", obj.Name)
            down = root_placement(obj) if root else None
            if down is not None and down.isIdentity():
                down = None
            if not root and hasattr(obj, "Placement"):
                copy.Placement = under(push, placed(place_of(obj)))
            for child in obj.Group:
                if left_out(child, linked=linked) is not None:
                    continue
                if not geometry(child):
                    omitted.append("%s (%s)" % (child.Label, child.TypeId))
                    continue
                copy.addObject(mirror(child, push=down, tint=tint, linked=linked, own=own))
        else:
            raise _NoTree("%s (%s) is not a part, group, link or shape" % (obj.Label, obj.TypeId))
        _relabel(copy, obj.Label)
        mirrors[key] = copy
        return copy

    try:
        roots = [mirror(o, root=True) for o in objects]
        if len(objects) == 1 and roots[0].isDerivedFrom("App::Link") and not roots[0].Placement.isIdentity():
            # a lone root loses its placement in the file (see above) and a link cannot carry it down
            holder = doc.addObject("App::Part", "Model")
            holder.Label = doc.Label
            holder.addObject(roots[0])
            roots = [holder]
        doc.recompute()
        new_faces = [(copy, [tints[copy.Name]] * len(per_face) if copy.Name in tints else per_face, names)
                     for f, per_face, names in faces
                     for (source, *_rest), copy in mirrors.items() if source == _source_key(f) and copy.Name not in given]
        new_faces += [(doc.getObject(name), _region_colours(names, colours or {}), names)
                      for name, names in given.items() if any(names)]
        # a recoloured copy of a body that carried no colours of its own has no entry above: it still takes the tint
        coloured = {copy.Name for copy, _per_face, _names in new_faces}
        new_faces += [(doc.getObject(name), [tint] * len(doc.getObject(name).Shape.Faces), [])
                      for name, tint in tints.items() if name not in coloured]
        new_styles = [(copy, kind, value) for f, kind, value in styles
                      for (source, *_rest), copy in mirrors.items() if source == _source_key(f)]
    except BaseException:
        FoamApp.closeDocument(doc.Name)
        raise
    return doc, roots, new_faces, new_styles


@contextlib.contextmanager
def _scaled_tree(objects, faces, styles, scale: float, frame, omitted: list, lone=frozenset(), located=frozenset(),
                 as_it_is: bool = False, named=None, colours=None):
    """The tree-keeping scaled/moved copies. What cannot be mirrored is refused, naming the object and why:
    flattening the assembly into loose bodies would silently drop its structure (BUG-1882)."""
    FoamApp = _foamcad()
    try:
        doc, roots, new_faces, new_styles = _mirror_scaled_tree(objects, faces, styles, scale, frame, omitted,
                                                                lone, located, as_it_is, named, colours)
    except _NoTree as exc:
        if as_it_is:
            raise PublishError(f"the export cannot write the assembly: {exc}. Nothing was written.") from exc
        raise input_error(PublishError(
            f"the export cannot keep the assembly tree in this unit or frame: {exc}. Nothing was written. "
            "Export in mm without a frame (the file is written as it is), or name the bodies themselves in "
            "objects= to write one product per placed body.")) from exc
    try:
        yield roots, new_faces, new_styles
    finally:
        FoamApp.closeDocument(doc.Name)


@contextlib.contextmanager
def _framed_copies(objects, faces, styles, frame, scale: float, lone=frozenset(), located=frozenset(), named=None,
                   colours=None):
    """Yield ``(objects, faces, styles)`` re-expressed as plain copies in a hidden temporary document.

    Every placed body (a link instance counts once per instance) becomes one Part::Feature with its
    instance's Label and its global shape, moved into ``frame`` (a Placement; None = the document
    origin) and scaled by ``scale`` about that origin (uniform: analytic surfaces stay analytic).
    The per-face colours/names and styles computed for the originals follow each copy. A body named in
    ``lone`` (a single named face, `_lone_named_faces`) is written as a shell of that face; one named in
    ``located`` (`_located_named_faces`) has its faces' own moves baked into their geometry.
    ``named``, ``colours``: as in `_mirror_scaled_tree`, for the links that show one body.
    """
    FoamApp = _foamcad()
    Part = _part()
    to_frame = frame.inverse().toMatrix() if frame is not None else FoamApp.Matrix()
    placed: list = []   # (source, feature, global shape)
    for body in model_bodies(objects):
        # Bake every placement into the geometry: a copy's Placement stays identity.
        shape = body.Shape.copy()
        total = to_frame.multiply(shape.Placement.toMatrix())
        shape.Placement = FoamApp.Placement()
        placed.append((body.source, body.target, shape.transformed(total, True)))
    doc = FoamApp.newDocument("FoamCADExportFrame", hidden=True, temp=True)
    _name_scratch(doc, objects)
    try:
        copies: dict = {}
        out, own_faces = [], []
        for source, feature, shape in placed:
            if scale != 1.0:
                shape.scale(scale)
            if _source_key(feature) in lone and shape.ShapeType == "Face":
                shape = Part.Shell([shape])
            if _source_key(feature) in located:
                shape = shape.removeLocations(False)
            copy = doc.addObject("Part::Feature", feature.Name)
            copy.Shape = shape
            _relabel(copy, source.Label)
            names = (named or {}).get(_source_key(source))
            if names:
                own_faces.append((copy, _region_colours(names, colours or {}), names))
            else:
                copies.setdefault(_source_key(feature), []).append(copy)
            out.append(copy)
        new_faces = [(c, per_face, names) for feature, per_face, names in faces
                     for c in copies.get(_source_key(feature), [])] + own_faces
        new_styles = [(c, kind, value) for feature, kind, value in styles
                      for c in copies.get(_source_key(feature), [])]
        yield out, new_faces, new_styles
    finally:
        FoamApp.closeDocument(doc.Name)


def _exchange_frame(ctx: HandlerContext):
    """``(unit, frame placement or None, frame object name)`` from ``unit`` / ``frame`` (BUG-1070/1071)."""
    params = ctx.command.params
    unit = str(params.get("unit", "MM")).strip().upper()
    if unit not in EXCHANGE_UNITS:
        raise input_error(PublishError(f"{ctx.command.command_id}: unit must be one of {list(EXCHANGE_UNITS)}"))
    name = params.get("frame")
    if not name:
        return unit, None, None
    obj = ctx.document.getObject(str(name)) if ctx.document is not None else None
    if obj is None or not hasattr(obj, "Placement"):
        raise input_error(PublishError(
            f"{ctx.command.command_id}: frame {name!r} is not a placed object in the document "
            "(name a coordinate system, datum or part)"))
    placement = _global_placement(obj)
    return unit, placement, obj.Name


def _placement_record(placement) -> dict:
    return {"base_mm": [round(v, 9) for v in placement.Base],
            "rotation_quaternion": [round(v, 12) for v in placement.Rotation.Q]}


def unit_area_mismatch(source: float, back: float) -> bool:
    """True when the read-back area is off by more than 1 %. BUG-4628: B-spline surfaces written in metres
    read back up to ~0.01 % off, which the old 1e-4 bound refused; the smallest unit slip (mm vs cm) is 100x."""
    return source > 0.0 and abs(back - source) > source * 1e-2


def _check_unit(command_id: str, pending: str, objects, unit: str) -> dict:
    """Read a STEP/IGES file written in ``unit`` back (the reader converts to mm) and compare its
    surface area with the model's: a relabelled, unconverted file is off by the unit factor squared."""
    with iges_guard(pending):
        shape = _part().read(pending)
    source = sum(body.Shape.Area for body in model_bodies(objects))
    back = shape.Area
    if unit_area_mismatch(source, back):
        raise PublishError(
            f"{command_id}: the file written in {unit} reads back with {back:.6g} mm² of surface, "
            f"the model has {source:.6g} mm²; the unit was not converted, so it was not written.")
    with open(pending, encoding="latin-1") as handle:
        label = _file_unit_label(handle.read())
    if {"FOOT": "FT", "IN": "INCH"}.get(label, label) != unit:
        raise PublishError(f"{command_id}: the file declares unit {label!r}, not {unit}, so it was not written.")
    return {"unit_area_ratio": round(back / source, 9) if source else None, "unit_label": label}


def _file_unit_label(text: str) -> str | None:
    """The length unit a STEP or IGES file declares, read from its text (not through OCCT)."""
    match = re.search(r"SI_UNIT\s*\(\s*(\.\w+\.|\$)\s*,\s*\.METRE\.\s*\)", text)
    named = re.search(r"CONVERSION_BASED_UNIT\s*\(\s*'([^']*)'", text)
    if named:
        return named.group(1).upper()
    if match:
        return {"$": "M", ".MILLI.": "MM", ".CENTI.": "CM", ".KILO.": "KM"}.get(match.group(1), match.group(1))
    fields = _iges_globals("".join(line[:72] for line in text.splitlines() if line[72:73] == "G"))
    # Global parameter 15 is the unit name (14 its flag).
    return fields[14].upper() if len(fields) > 14 and fields[14] else None


def _iges_globals(text: str) -> list:
    """The IGES global section's parameters (Hollerith strings decoded, default delimiters)."""
    fields, i, current = [], 0, ""
    while i < len(text):
        match = re.match(r"\s*(\d+)H", text[i:])
        if match and not current.strip():
            start = i + match.end()
            current = text[start:start + int(match.group(1))]
            i = start + int(match.group(1))
            continue
        char = text[i]
        if char in ",;":
            fields.append(current.strip())
            current = ""
            if char == ";":
                break
        else:
            current += char
        i += 1
    return fields


def _gltf_z_up(gltf: dict) -> None:
    """Undo the writer's Z-up -> Y-up turn: the scene's roots go under one node turned +90 deg about X."""
    for scene in gltf.get("scenes", []):
        roots = scene.get("nodes", [])
        gltf.setdefault("nodes", []).append({"name": "FoamCAD Z up", "children": roots,
                                             "rotation": [math.sqrt(0.5), 0.0, 0.0, math.sqrt(0.5)]})
        scene["nodes"] = [len(gltf["nodes"]) - 1]


def _user_properties(command_id: str, objects, path: str) -> list:
    """The user properties of *objects* (`step_properties`): written into the STEP file at *path* as property sets;
    for IGES, which has no property set, every one is a listed loss (BUG-1881)."""
    from . import step_properties  # noqa: PLC0415

    records = step_properties.collect(objects)
    if command_id == "DOC.EXPORT.STEP":
        return step_properties.embed(path, records)
    return [dict(r, carried=False, reason="IGES has no property set; export STEP to carry user properties")
            for r in records]


def _warn_unsupported(ctx: HandlerContext, command_id: str, objects, block: dict) -> None:
    """Say what the file cannot carry (BUG-1881). Never silent: every user property not written is named with its
    reason (*block* is the receipt's ``user_properties``), and a set FoamCAD material card is named too."""
    from ..cad import step_compare  # noqa: PLC0415

    lost = sorted({f"{attribute} ({obj.Label})" for obj in _features(objects)
                   for attribute in step_compare.unsupported_attributes(obj)})
    lost += sorted(f"{r['product']}.{r['name']} ({r['reason']})" for r in block["not_carried"])
    if lost:
        ctx.warnings.append(f"{command_id}: not carried by the file, so lost on read-back: {', '.join(lost)}.")


def _verify_step(ctx: HandlerContext, objects, path: str, faces, colours, records=None) -> dict:
    """{} unless `verify_roundtrip` is set; else {"roundtrip": verdict}. Read the staged STEP back through both readers and compare it with the model it was
    written from (`step_compare.compare_roundtrip`). The verdict goes in the receipt; a
    mismatch or a declared loss is a warning, since the file is already written."""
    from ..cad import step_compare  # noqa: PLC0415

    if not ctx.command.params.get("verify_roundtrip"):
        return {}
    # BUG-4609: a file written in `unit` declares that unit; the readers give millimetres either way.
    result = step_compare.compare_roundtrip(objects, path, write=False, face_names=faces, colours=colours,
                                            user_properties=records,
                                            units=str(ctx.command.params.get("unit", "MM")).strip().lower())
    xde, independent = result["xde"], result["independent"]
    mismatches = [{"reader": rep["reader"], **m} for rep in (xde, independent) for m in rep["mismatches"]]
    losses = sorted({loss["attribute"] for rep in (xde, independent) for loss in rep["losses"]})
    if mismatches:
        shown = "; ".join(f"{m['attribute']} at {m['occurrence'] or 'file'} ({m['reader']})"
                          for m in mismatches[:5])
        ctx.warnings.append(
            f"{ctx.command.command_id}: the written file does not read back as the model: "
            f"{len(mismatches)} mismatch(es): {shown}. The file is kept; see the receipt's roundtrip.")
    if losses:
        ctx.warnings.append(
            f"{ctx.command.command_id}: not carried by STEP, so lost on read-back: {', '.join(losses)}.")
    return {"roundtrip": {
        "ok": result["ok"], "lossless": result["lossless"],
        "xde_matched": xde["matched"], "independent_matched": independent["matched"],
        "mismatches": mismatches[:20], "losses": losses,
        "limitation": result["limitation"],
    }}


def _edit_gltf(path: str, edit=None) -> dict:
    """Read the JSON of a .gltf or .glb file; with `edit`, let it change the
    JSON and write the file back."""
    import struct  # noqa: PLC0415

    with open(path, "rb") as handle:
        data = handle.read()
    binary = data[:4] == b"glTF"
    if binary:
        length = struct.unpack_from("<I", data, 12)[0]
        gltf, rest = json.loads(data[20:20 + length]), data[20 + length:]
    else:
        gltf = json.loads(data)
    if edit is None:
        return gltf
    edit(gltf)
    text = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    if binary:
        text += b" " * (-len(text) % 4)  # chunks are 4-byte aligned
        chunk = struct.pack("<I4s", len(text), b"JSON") + text + rest
        text = struct.pack("<4sII", b"glTF", 2, 12 + len(chunk)) + chunk
    with open(path, "wb") as handle:
        handle.write(text)
    return gltf


def _name_gltf_faces(gltf: dict, faces, labels=None) -> None:
    """Put each region name on its face's glTF primitive as `extras.name`.

    OCCT's glTF writer names each node and mesh after its body (the product
    name) and writes one primitive per face, in the body's face order, but
    keeps a face's region only as its material colour. A mesh is matched to
    its body by that name; one whose primitive count differs from the body's
    face count (a face with no triangles) is left unnamed rather than guessed.
    *labels*: the names bodies and nodes get in the file where they were written under others.
    """
    by_label: dict[str, list] = {}
    for obj, _colours, names in faces:
        if any(names):
            by_label.setdefault(getattr(obj, "Label", obj.Name), []).append(names)
    for mesh in gltf.get("meshes", []):
        found = by_label.get(mesh.get("name"), [])
        primitives = mesh.get("primitives", [])
        if len(found) != 1 or len(found[0]) != len(primitives):
            continue
        for primitive, name in zip(primitives, found[0]):
            if name:
                primitive.setdefault("extras", {})["name"] = name
    for item in (*gltf.get("nodes", []), *gltf.get("meshes", [])):
        if labels and item.get("name") in labels:
            item["name"] = labels[item["name"]]


def angular_deflection_rad(deviation_mm: float) -> float:
    """The angular deflection FoamCAD derives from a linear one.

    Mirrors `defaultAngularDeflection` in src/Mod/Part/App/TopoShape.cpp:

        min(0.1, linearTolerance * 5 + 0.005)     [radians]

    Duplicated here rather than queried because `Shape.tessellate` takes only
    the linear tolerance and reports nothing back. §17.2 requires the
    tessellation tolerance be *recorded*, and recording the linear deviation
    alone would describe half of the criterion that actually shaped the mesh
    -- see `generate_tessellation` for why that half is often the inactive one.
    """
    return min(0.1, deviation_mm * 5.0 + 0.005)


def _deviation_mm(ctx: HandlerContext, objects=()) -> float:
    """The requested chordal deviation, in millimetres (Contract A.3).

    Without a ``deviation_mm`` parameter, the default scales with *objects*
    (`suggested_deviation_mm`).

    §17.2's deviation is a length, so it travels as a `Quantity` with an
    explicit unit and is converted here -- exactly like every other dimensional
    parameter in the product (`foamcad/cad/units.py`).

    BUG-2741: the key names its unit, so a plain number (int or float, the
    same physical value however it is spelled) is millimetres, on every op that
    takes ``deviation_mm`` (param_spec declares it a length or a plain number).
    """
    params = ctx.command.params
    if "deviation_mm" not in params:
        return suggested_deviation_mm(model_diagonal_mm(objects))

    raw = params["deviation_mm"]
    if isinstance(raw, Quantity):
        try:
            tolerance = to_mm(raw)
        except UnitError as exc:
            raise PublishError(
                f"{ctx.command.command_id}: deviation_mm must be a positive finite length; {exc}"
            ) from None
    elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
        tolerance = float(raw)
    else:
        raise PublishError(
            f"{ctx.command.command_id}: deviation_mm is a length: a number in mm "
            f"or a Quantity with a length unit; got {type(raw).__name__} ({raw!r})"
        )

    if not math.isfinite(tolerance) or tolerance <= 0.0:
        raise PublishError(
            f"{ctx.command.command_id}: deviation_mm must be a positive finite "
            f"length, got {tolerance} mm (from {raw!r})"
        )
    return tolerance


def generate_tessellation(ctx: HandlerContext) -> None:
    """PUB.GENERATE_TESSELLATION (§17.2): the faceted form.

    ASCII STL, written from the kernel's own tessellation rather than through
    the Mesh workbench: the deviation is a published number (§17.2 requires the
    tolerance be recorded), and a format whose text we control is one whose
    determinism we can state.

    Two things about that published number are load-bearing, and both were
    once wrong here.

    **It must control the mesh.** `Shape.tessellate(t)` reaches
    `BRepMesh_IncrementalMesh`, which *keeps* an existing triangulation when
    that triangulation is already at least as fine as the request. A shape
    tessellated earlier in the session -- by a previous publish at a finer
    deviation, or by anything else that triangulated it -- therefore answers a
    later, coarser request with the mesh it already had. The second argument to
    `tessellate` is FoamCAD's `BRepTools::Clean`; passing it discards the cached
    triangulation so the requested deviation actually reaches the mesher. The
    cost is that the shape's triangulation cache is dropped, which is a display
    cache the viewer rebuilds on demand.

    **It is an upper bound, not an achieved value.** FoamCAD derives the
    angular criterion from the linear one and clamps it (see
    `angular_deflection_rad`). Once the linear deviation exceeds about
    0.019 mm the angular term saturates at 0.1 rad and *it*, not the requested
    deviation, decides how finely a curved face is faceted: a cylinder of
    R = 15 mm comes out at 500 triangles for every request from 0.02 mm to
    5 mm. The mesh is finer than asked for -- never coarser -- so the bound the
    package publishes holds. But a caller who reads `deviation_mm` as "the
    chordal error of this mesh" would be reading a number the artifact does not
    owe. So both criteria are published, and the bound is published as a bound:
    `deviation_is_upper_bound` is what it says.

    FoamCAD's Python `tessellate` exposes only the linear tolerance, so the
    angular clamp cannot be lifted from here. It is recorded rather than worked
    around.
    """
    report, faces, categories = _validate(ctx)
    _refuse_if_unpublishable(ctx, report, faces, categories)

    objects = _published_objects(ctx)
    tolerance = _deviation_mm(ctx, objects)
    out = _out_dir(ctx)
    path = os.path.join(out, "geometry.stl")
    faces, bodies, _colours = _region_names(ctx, published_only=True)
    patches = _surface_patches(ctx, objects, tolerance, faces, bodies)
    counts = write_stl(path, patches)
    payload = {
        "format": "stl",
        "deviation_mm": tolerance,
        "angular_deflection_rad": angular_deflection_rad(tolerance),
        "deviation_is_upper_bound": True,
        "triangles": sum(counts.values()),
        "patches": counts,
    }
    # Optional extras, off by default so the package's file set is unchanged.
    extra = _write_extras(ctx, out, "geometry", objects, tolerance, faces, patches)
    if extra:
        payload["extra_files"] = extra
    ctx.artifacts.append(OperationArtifact(kind="tessellation", path=path, payload=payload))


def _triangles(points, facets) -> list:
    return [
        tuple((points[i].x, points[i].y, points[i].z) for i in facet) for facet in facets
    ]


def _progress_indicator(text: str, steps: int):
    """FoamCAD's progress indicator, started; None outside FoamCAD.

    In the GUI it is the status-bar progress bar, which keeps the window
    painted, holds off other input and lets Esc cancel (TD-L3-003).
    """
    try:
        import FoamApp  # noqa: PLC0415

        indicator = FoamApp.Base.ProgressIndicator()
    except (ImportError, AttributeError):
        return None
    indicator.start(text, steps)
    return indicator


# Faces meshed per progress step: a cancel acts between steps, inside a body.
_FACES_PER_STEP = 64


def _surface_patches(ctx: HandlerContext, objects, tolerance: float, faces, bodies):
    """Tessellate *objects* into named patches: ``[(name, triangles)]``.

    One patch per surface region (IE-06 / IB-09); a face no region names goes
    to a patch named after its body, or after the component or level that is written. A body is tessellated with the cache
    cleared first (see `generate_tessellation`) and each face then reads that
    same triangulation, so the patches share their boundary vertices and the
    union is exactly the mesh the deviation describes.

    A body of more than `_FACES_PER_STEP` faces is meshed that many faces at a
    time, from a copy with no triangulation (`Shape.cleaned`). BRepMesh
    discretises an edge the same way whichever of its faces is meshed with it,
    so the chunks still share their boundary vertices: the export_limits check
    finds the same triangles as the whole-body mesh, and no free edge.

    Progress is reported chunk by chunk; a cancel between chunks -- inside one
    large body too -- refuses the command before the surface file is written
    (DOC.EXPORT.* writes nothing).
    """
    work = []
    for obj in objects:
        for row in model_bodies([obj]):
            name, count = row.source.Name, len(getattr(row.Shape, "Faces", None) or ())
            named = row.source if name in bodies and not row.linked else obj
            work.append((row.Shape, name, _body_name(named, bodies), {} if row.linked else faces.get(name, {}),
                         count, max(1, math.ceil(count / _FACES_PER_STEP))))
    work = _named_apart(ctx, work)
    grouped: dict[str, list] = {}
    indicator = _progress_indicator(
        f"Tessellating {len(objects)} bodies", sum(steps for *_rest, steps in work)
    )

    def step():
        nonlocal indicator
        if indicator is None:
            return
        try:
            indicator.next(True)
        except RuntimeError:
            indicator = None
            raise PublishError(f"{ctx.command.command_id}: cancelled while tessellating") from None

    def read(chunk, start, own, body):
        for index, face in enumerate(chunk, start=start + 1):
            name = patch_name(own.get(f"Face{index}") or body)
            grouped.setdefault(name, []).extend(_triangles(*face.tessellate(tolerance)))

    try:
        for shape, name, body, own, count, steps in work:
            if steps == 1:
                points, facets = _tessellate(ctx, shape, name, tolerance)
                if count:
                    read(shape.Faces, 0, own, body)
                else:
                    grouped.setdefault(body, []).extend(_triangles(points, facets))
                step()
                continue
            Part = _part()
            shape_faces = shape.cleaned().Faces
            for start in range(0, count, _FACES_PER_STEP):
                chunk = shape_faces[start:start + _FACES_PER_STEP]
                Part.makeCompound(chunk).tessellate(tolerance)
                read(chunk, start, own, body)
                step()
    finally:
        if indicator is not None:
            indicator.stop()
    return sorted(grouped.items())


def _feature_angle(ctx: HandlerContext) -> float | None:
    """``feature_angle`` as degrees, or None when feature edges were not asked for."""
    raw = ctx.command.params.get("feature_angle")
    if raw is None:
        return None
    if not isinstance(raw, Quantity):
        raise PublishError(
            f"{ctx.command.command_id}: feature_angle is an angle, so it must be a "
            f"Quantity with an explicit unit (Contract A.3), e.g. Quantity(30, 'deg'); "
            f"got {type(raw).__name__}"
        )
    try:
        angle = to_deg(raw)
    except UnitError as exc:
        raise PublishError(f"{ctx.command.command_id}: {exc}") from None
    if not 0.0 < angle < 180.0:
        raise PublishError(f"{ctx.command.command_id}: feature_angle must be in (0, 180) deg")
    return angle


def _feature_edges(objects, tolerance: float, faces, angle_deg: float) -> list:
    """Sharp and region-boundary edges as polylines (IB-09).

    An edge is a feature when its two faces meet at more than *angle_deg*
    (angle between the outward normals at the edge midpoint), when the faces
    belong to different named patches, or when it is free or non-manifold.
    Seams of periodic faces are never features.
    """
    Part = _part()
    lines = []
    for row in model_bodies(objects):
        shape = row.Shape
        own = {} if row.linked else faces.get(row.source.Name, {})
        shape_faces = list(shape.Faces)
        by_hash: dict[int, list[int]] = {}
        for index, face in enumerate(shape_faces, start=1):
            by_hash.setdefault(face.hashCode(), []).append(index)

        def label(face):
            for index in by_hash.get(face.hashCode(), range(1, len(shape_faces) + 1)):
                if shape_faces[index - 1].isSame(face):
                    return own.get(f"Face{index}", "")
            return ""

        for edge in shape.Edges:
            adjacent = shape.ancestorsOfType(edge, Part.Face)
            if len(adjacent) == 1 and edge.isSeam(adjacent[0]):
                continue
            keep = len(adjacent) != 2
            if not keep:
                keep = label(adjacent[0]) != label(adjacent[1])
            if not keep:
                keep = _dihedral_deg(edge, adjacent) > angle_deg
            if keep:
                lines.append([(p.x, p.y, p.z) for p in edge.discretize(Deflection=tolerance)])
    return lines


def _dihedral_deg(edge, adjacent) -> float:
    """Angle between the two faces' normals at the edge midpoint, in degrees.

    A normal that cannot be evaluated counts as sharp: keeping an edge that is
    not a feature costs a little refinement; dropping one that is loses a
    corner.
    """
    middle = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
    try:
        normals = [face.normalAt(*face.Surface.parameter(middle)) for face in adjacent]
        return math.degrees(normals[0].getAngle(normals[1]))
    except Exception:  # noqa: BLE001 - see docstring
        return 180.0


def _write_extras(ctx: HandlerContext, out: str, stem: str, objects, tolerance, faces, patches,
                  *, stage=None, binary: bool = False) -> dict[str, str]:
    """Optional companions of a named-patch surface, by request only.

    - ``per_patch_files=True``: one ``<stem>_<patch>.stl`` per patch;
    - ``feature_angle=Quantity(a, 'deg')``: ``<stem>_features.obj``.

    Returns ``{role: path}``. *stage* maps a final path to the path to write
    (the DOC.EXPORT staging); publication writes in place. *binary* writes
    the per-patch files as binary STL.
    """
    stage = stage or (lambda final: final)
    params = ctx.command.params
    written: dict[str, str] = {}
    if params.get("per_patch_files"):
        writer = write_stl_binary if binary else write_stl
        for name, triangles in patches:
            final = os.path.join(out, f"{stem}_{name}.stl")
            writer(stage(final), [(name, triangles)])
            written[f"patch:{name}"] = final
    angle = _feature_angle(ctx)
    if angle is not None:
        final = os.path.join(out, f"{stem}_features.obj")
        write_edges_obj(stage(final), _feature_edges(objects, tolerance, faces, angle))
        written["feature_edges"] = final
    return written


def _tessellate(ctx: HandlerContext, shape, name: str, tolerance: float):
    """Tessellate the *shape* of body *name* at *tolerance*, ignoring any cached triangulation.

    The second argument to FoamCAD's `Shape.tessellate` runs
    `BRepTools::Clean` first. It has been there since upstream 0.19; the
    fallback is here so that a runtime without it fails as a stale mesh rather
    than as a refused publish, and says so.
    """
    try:
        return shape.tessellate(tolerance, True)
    except TypeError:  # pragma: no cover - only on a runtime without the flag
        ctx.warnings.append(
            f"{ctx.command.command_id}: this runtime's Shape.tessellate takes "
            f"no cache-clearing flag, so {name} may be published at a "
            f"deviation finer than the {tolerance} mm requested if it was "
            f"tessellated earlier in this session."
        )
        return shape.tessellate(tolerance)


def _body_volumes(ctx: HandlerContext) -> dict[str, float]:
    """Measure the enclosed volume of every solid a volume region names.

    §17.3's volume field, and the quantity FoamMesh reconciles a cell zone
    against. `foamcad/publication/manifest.py` cannot take this measurement --
    it is pure Python by Contract 7 and has no kernel -- so the adapter that
    does takes it here and hands it over.

    Keyed by both the full member reference and the bare object name, because a
    volume member is written either way depending on whether the region names a
    whole object or one solid of a compound.

    A shape that cannot be measured is left out rather than recorded as zero;
    the manifest publishes `null` for the region and says nothing it cannot
    support.
    """
    revision = ctx.revision.rev_id
    measured: dict[str, float] = {}
    for region in ctx.regions.published_regions(revision):
        if region.sem_id.kind.value != "volreg":
            continue
        for ref in ctx.regions.membership(region.sem_id, revision).members:
            obj = ctx.document.getObject(ref.object_name) if ctx.document else None
            shape = getattr(obj, "Shape", None)
            if ref.subelement:
                shape = _subshape(shape, ref.subelement)
            volume = getattr(shape, "Volume", None)
            if not isinstance(volume, (int, float)) or isinstance(volume, bool):
                continue
            measured[str(ref)] = float(volume)
            measured.setdefault(ref.object_name, float(volume))
    return measured


def _subshape(shape, subelement: str):
    """The named subelement of *shape*, or None if it cannot be resolved."""
    try:
        return shape.getElement(subelement)
    except Exception:  # noqa: BLE001 - any kernel refusal means "not measurable"
        return None


def generate_manifest(ctx: HandlerContext) -> None:
    """PUB.GENERATE_MANIFEST (§17.3): what the geometry *means*.

    The package's point. The geometry files say where the surfaces are; this
    says which of them is the inlet, and says it by stable ID so a rename
    downstream cannot break the mapping (§1, §17.4).
    """
    report, faces, categories = _validate(ctx)
    _refuse_if_unpublishable(ctx, report, faces, categories)

    publication = new_revision_id()
    try:
        manifest = build_manifest(
            table=ctx.regions,
            revision=ctx.revision.rev_id,
            publication=publication,
            project_id=str(ctx.command.params.get("project_id", "foamcad")),
            document_name=document_name(ctx.document),  # BUG-2804: not a worker replica's
            software=_software(ctx),
            parent_revision=ctx.revision.parent,
            units=UnitsAndFrame(),
            validation={
                "publishable": True,
                "summary": report.summary(),
                "category_evidence": categories,
            },
            provenance={
                "command": ctx.command.command_id,
                "actor": ctx.command.actor.value,
                "revision": str(ctx.revision.rev_id),
            },
            body_volumes=_body_volumes(ctx),
        )
    except ManifestViolation as exc:
        # Contract E's token gate. Reaching here means a FaceN was about to be
        # published, which is §1's central prohibition -- not a formatting slip.
        raise PublishError(
            f"{ctx.command.command_id}: the manifest would have leaked a "
            f"topological token: {exc}"
        ) from None

    path = os.path.join(_out_dir(ctx), "manifest.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(manifest.to_json())

    ctx.artifacts.append(
        OperationArtifact(
            kind="manifest",
            path=path,
            payload={
                "publication": str(publication),
                "schema_version": SCHEMA_VERSION,
                "content_hash": manifest.content_hash(),
                "surfaces": len(manifest.surfaces),
                "volumes": len(manifest.volumes),
            },
        )
    )


def publish_package(ctx: HandlerContext) -> None:
    """PUB.PUBLISH_PACKAGE (§17, Contract E): the package, as one act.

    Exact geometry, tessellation and manifest together, or nothing. A package
    whose manifest describes geometry that was never written is worse than a
    failed publish: the failure is downstream, at mesh time.
    """
    report, faces, categories = _validate(ctx)
    _refuse_if_unpublishable(ctx, report, faces, categories)

    command = ctx.command
    with all_or_nothing(ctx, _require(ctx, "output_dir")) as staging:
        ctx.command = replace(command, params={**command.params, "output_dir": staging})
        try:
            _write_package(ctx)
        finally:
            ctx.command = command


def _write_package(ctx: HandlerContext) -> None:
    first = len(ctx.artifacts)
    for step in (generate_exact, generate_tessellation, generate_manifest):
        step(ctx)

    # D-B036-8: only the files this package wrote; Export for Solver runs it after the CFD geometry set, whose
    # cfd_geometry.json sits one folder up and was listed here by its bare name
    written = {a.kind: a.path for a in ctx.artifacts[first:] if a.path}
    index = {
        "package_version": PACKAGE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "revision": str(ctx.revision.rev_id),
        "files": {kind: os.path.basename(path) for kind, path in written.items()},
    }
    path = os.path.join(_out_dir(ctx), "package.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(index, handle, indent=2, sort_keys=True)
        handle.write("\n")

    ctx.artifacts.append(
        OperationArtifact(kind="package", path=path, payload=index)
    )


# ------------------------------------------------------ governed exports

#: DOC.EXPORT.* -> accepted extensions. Exchange copies of the model, with
#: names; not publication packages (no gate, no manifest).
EXPORT_FORMATS: dict[str, tuple[str, ...]] = {
    "DOC.EXPORT.STEP": (".step", ".stp"),
    "DOC.EXPORT.IGES": (".iges", ".igs"),
    "DOC.EXPORT.BREP": (".brep", ".brp"),
    "DOC.EXPORT.STL": (".stl",),
    "DOC.EXPORT.OBJ": (".obj",),
    "DOC.EXPORT.3MF": (".3mf",),
    "DOC.EXPORT.PLY": (".ply",),
    "DOC.EXPORT.GLTF": (".glb", ".gltf"),
}


def _shared_topology(obj):
    """*obj*'s `SharedTopologyFeature` proxy when it is PREP.SHARE_TOPOLOGY's
    hidden compound, else None."""
    from ..cfd.handlers import SharedTopologyFeature  # noqa: PLC0415

    proxy = getattr(obj, "Proxy", None)
    return proxy if isinstance(proxy, SharedTopologyFeature) else None


#: Reference geometry, never exported: origins and their axes and planes,
#: datum planes/lines/points, coordinate systems (TD-L3-004).
_DATUM_TYPES = ("App::Origin", "App::DatumElement", "App::OriginFeature", "Part::Datum")


def _is_datum(obj) -> bool:
    """A datum, or the hidden stand-in for an input held in another part (F-21-1): no body of the model."""
    derived = getattr(obj, "isDerivedFrom", None)
    return hasattr(obj, "BoundInput") or bool(derived) and any(derived(kind) for kind in _DATUM_TYPES)


def _sketch_region(obj) -> bool:
    """A sketch's derived region face (``<Sketch>_Surface``, foamcad.cad.sketch_surface): the face Draw -> Pull
    pulls from, drawn while the sketch is finished. It stays in the document after the pull, and a default export
    wrote it beside the solid as a loose open shell (BUG-3797)."""
    return (type(getattr(obj, "Proxy", None)).__name__ in ("SketchDerivedFeature", "RemainingAreas")
            and getattr(obj, "SourceSketch", None) is not None and not getattr(obj.Shape, "Solids", None))


def _export_objects(ctx: HandlerContext, flatten_containers: bool = False, spaces: bool = False) -> list:
    """The objects to export: those named in ``objects``, else the whole model (`model_bodies.model_objects`).

    ``flatten_containers`` (the IFC operations) writes the members of a group or part, not the group
    as one compound, so a storey group of solids stays a set of elements; ``spaces`` counts BIM spaces in.

    The whole model is every body no feature replaced (a Boolean's tools, a Body's features), hidden or not, once.
    The hidden SharedTopology compound of PREP.SHARE_TOPOLOGY is no such feature: it
    holds the same bodies, so the bodies are written (ISSUE-25). Origins and
    datum planes are reference geometry, not model, and are never written.
    """
    from ..cad.history import waiting_text, waits_for  # noqa: PLC0415

    doc = ctx.document
    if doc is None:
        raise PublishError(f"{ctx.command.command_id}: no document is bound")
    from ..cad.assembly_export import check_exportable, is_occurrence  # noqa: PLC0415
    from ..cad.assembly_scale import is_suppressed  # noqa: PLC0415

    names = ctx.command.params.get("objects")
    if names:
        objects = []
        for name in names:
            obj = doc.getObject(str(name))
            if obj is None:
                raise PublishError(f"{ctx.command.command_id}: no object {name!r} in the document")
            objects.append(obj)
        if all(is_suppressed(obj) for obj in objects):
            _refuse_all_suppressed()
        asked = objects = [obj for obj in objects if not is_suppressed(obj)]
    else:
        objects = model_objects(doc, flatten_containers, spaces)
        asked = objects + [obj for obj in doc.Objects  # a component without its part is no body, so not in the list
                           if is_occurrence(obj) and left_out(obj, spaces) is None]
        asked = list({root.Name: root for root in map(outermost, asked)}.values())
    check_exportable(asked, ctx.command.command_id)
    if flatten_containers:   # a picked folder or level is its elements
        objects = list({_source_key(found): found for obj in objects for found in (
            elements(obj, spaces) if is_container(obj) and not moves_members(obj) else [obj])}.values())
    for obj in objects:
        if not has_faces(obj) and not any(body.Shape.Faces for body in model_bodies([obj])):
            raise PublishError(f"{ctx.command.command_id}: {obj.Name} has no surface to export")
        failed = waits_for(obj)
        if failed is not None:  # F-2-2
            ctx.warnings.append(waiting_text(obj, failed))
    if not objects:
        raise PublishError(f"{ctx.command.command_id}: the document has no geometry to export")
    return objects


def _brep_shapes(objects) -> list:
    """The shapes of *objects* for a BREP file.

    Bodies that PREP.SHARE_TOPOLOGY joined, all exported, are written as
    their solids in its SharedTopology compound, so each shared face is one
    face in the file, as in the model (ISSUE-25); BREP carries no names to
    lose. A compound that no longer matches its bodies is not used.
    """
    shapes = {obj.Name: export_shape(obj) for obj in objects}
    compounds = {p.Name: p for o in objects for p in o.InList if _shared_topology(p)}
    for compound in compounds.values():
        bodies = list(compound.Bodies)
        if not all(b.Name in shapes for b in bodies) or len(compound.BodySolids) != len(bodies):
            continue
        solids, start, slices = compound.Shape.Solids, 0, {}
        for body, count in zip(bodies, compound.BodySolids):
            slices[body.Name] = _part().makeCompound(solids[start:start + count])
            start += count
        if all(
            abs(slices[n].Volume - shapes[n].Volume) <= 1e-6 * max(1.0, shapes[n].Volume)
            and (slices[n].BoundBox.Center - shapes[n].BoundBox.Center).Length <= 1e-3
            for n in slices
        ):
            shapes.update(slices)
    return [shapes[obj.Name] for obj in objects]


def _offset_surface_owners(objects) -> list:
    """The objects, among *objects* and what they are built from, whose own shape has an OffsetSurface face."""
    seen = {}
    for obj in objects:
        for member in (obj, *getattr(obj, "OutListRecursive", ())):
            seen[_source_key(member)] = member
    owners = []
    for obj in seen.values():
        if str(getattr(obj, "TypeId", "")).startswith(("App::", "Assembly::")):
            continue  # containers and assemblies are rebuilt from their members
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or not shape.Solids:
            continue
        if any(type(face.Surface).__name__ == "OffsetSurface" for face in shape.Faces):
            owners.append(obj)
    return owners


def _set_shape_quietly(obj, shape) -> None:
    """Assign `obj.Shape` without opening an undo step or marking the document modified (BUG-1480).

    An export reads the model. The temporary B-spline swap below is not an edit, but each assignment opened
    the facade's transaction, so an export of a body with an OffsetSurface face (the Porsche, the quadcopter)
    left a "FoamCAD: Export Step" entry on top of the user's real steps. A property with the NoModify
    status does not open a transaction.
    """
    try:
        obj.setPropertyStatus("Shape", "NoModify")
    except Exception:  # noqa: BLE001 - a shape-less stand-in: fall back to a plain assignment
        obj.Shape = shape
        return
    try:
        obj.Shape = shape
    finally:
        obj.setPropertyStatus("Shape", "-NoModify")


@contextlib.contextmanager
def _shapes_of_their_own(objects):
    """Give each body that shares its shape with another one a copy of it for the duration of the write (F-9-22).

    Bodies imported from glTF nodes with one mesh share its shape. The XCAF writer takes such bodies for one part used
    several times: it wrote the colours of the first for all, and a STEP held one body and links to it.
    """
    seen, swapped = set(), []
    try:
        for obj in _features(objects):
            original = obj.Shape
            bare = _part().Shape(original)
            bare.Placement = _foamcad().Placement()
            key = bare.hashCode()  # of the geometry, wherever the body stands
            if key in seen:
                _set_shape_quietly(obj, original.copy())
                swapped.append((obj, original))
            seen.add(key)
        yield
    finally:
        for obj, original in swapped:
            _set_shape_quietly(obj, original)
            obj.purgeTouched()


@contextlib.contextmanager
def _offset_surfaces_as_bsplines(objects):
    """Write OffsetSurface faces as B-splines (BUG-671).

    OCCT's STEP translator writes a Geom_OffsetSurface as an offset_surface and reads it back as a broken
    solid (the Porsche's INT_Dashboard: valid, 5.6 million mm3 in the model; invalid, 144 million mm3 in the file,
    the same through a plain Part.exportStep). A B-spline copy reads back valid and its mesh volume agrees with
    the original's to 0.1 %. The writer takes each object's current shape, so the copy is put in the object for
    the duration of the write and the model's own shape is put back afterwards. Yields the converted names.
    """
    swapped, converted = [], []
    try:
        for obj in _offset_surface_owners(objects):
            original = obj.Shape
            try:
                # On a copy: toNurbs converts the geometry it is given in place, and on the model's own shape that
                # left the GUI process with an invalid solid (17487 mm3 for 16987, access violation in isValid and
                # in every later toNurbs of its B-spline faces), so the file held a shell (BUG-1842).
                nurbs = original.copy().toNurbs()
                if not nurbs.isValid():
                    # toNurbs leaves a freeform solid "unorientable" for OCCT's checker (the Porsche's INT_Dashboard)
                    # though the geometry is right; ShapeFix repairs the orientation. Still invalid: not a faithful copy.
                    getattr(nurbs, "fix", lambda *_a: None)(1e-6, 1e-6, 1e-6)
                if not nurbs.isValid() or len(nurbs.Solids) != len(original.Solids):
                    continue   # not a faithful copy: write the offset surface and let the read-back check judge it
                reference = sum(solid.Volume for solid in original.Solids)
                converted_volume = sum(solid.Volume for solid in nurbs.Solids)
                if abs(converted_volume - reference) > 1e-3 * max(reference, 1.0):
                    # The BRep Volume integral is off by up to a few % on B-spline faces (BUG-095: INT_Dashboard reads
                    # 5.70e6 for 5.56e6), so a freeform copy is judged on equal-deflection meshes, as the read-back
                    # check does (5e-3). On a copy: meshing the model's own shape leaves a triangulation on it
                    # that the read-back check then measures differently (0.9 % apart).
                    reference, converted_volume = _mesh_volume([original.copy()]), _mesh_volume([nurbs])
                    if abs(converted_volume - reference) > 5e-3 * max(reference, 1.0):
                        continue
            except Exception:  # noqa: BLE001 - keep the offset surface and let the read-back check judge it
                continue
            _set_shape_quietly(obj, nurbs)
            swapped.append((obj, original))
            converted.append(obj.Name)
        yield converted
    finally:
        for obj, original in reversed(swapped):
            _set_shape_quietly(obj, original)
            try:
                obj.purgeTouched()
            except Exception:  # noqa: BLE001 - the flag is cosmetic; the shape is what matters
                pass


def _mesh_frame(ctx: HandlerContext):
    """``(scale, up_axis)`` for a mesh export, validated; ``(1.0, "Z")`` when neither is given."""
    params = ctx.command.params
    scale = params.get("scale", 1.0)
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(scale) or scale <= 0:
        raise input_error(PublishError(f"{ctx.command.command_id}: scale must be a positive number"))
    up = str(params.get("up_axis", "Z")).strip().upper()
    if up not in UP_AXES:
        raise input_error(PublishError(f"{ctx.command.command_id}: up_axis must be one of {list(UP_AXES)}"))
    return float(scale), up


def _reframe(patches, scale: float, up: str):
    """Patches rotated to the requested up axis, then scaled. Z-up to Y-up is (x, y, z) -> (x, z, -y)."""
    if scale == 1.0 and up == "Z":
        return patches

    def move(point):
        x, y, z = point
        if up == "Y":
            y, z = z, -y
        return (x * scale, y * scale, z * scale)

    return [(name, [tuple(move(v) for v in tri) for tri in triangles]) for name, triangles in patches]


def _frame_digits(scale: float) -> int:
    """Decimals that keep micrometre-level detail after scaling a millimetre model."""
    return min(12, 6 + max(0, math.ceil(-math.log10(scale)))) if scale < 1.0 else 6


def _pending(final: str) -> str:
    """The staging name for *final*: same folder and extension, so the writer
    picks the same translator and the final `os.replace` stays on one volume."""
    stem, ext = os.path.splitext(final)
    return f"{stem}.pending{ext}"


def put_in_place(staged: dict) -> None:
    """Move the written files ``{final: staging}`` to their places: all of them, or none (F-9-13)."""
    for final in staged:
        if os.path.exists(final) and not os.access(final, os.W_OK):
            raise PublishError(f"{final} is read-only, so nothing was written; make it writable or choose another name")
    kept: dict = {}
    done: list = []
    try:
        for final, staging in staged.items():
            if os.path.exists(final):
                old = "%s.foamcad-%s" % (final, uuid.uuid4().hex[:8])     # no file of the user's has this name
                os.replace(final, old)
                kept[final] = old
            os.replace(staging, final)
            done.append(final)
    except OSError as exc:
        for final in done:
            if final not in kept:
                os.remove(final)
        for final, old in kept.items():
            os.replace(old, final)
        raise PublishError(f"{exc.strerror}: {exc.filename}; the files that were there are unchanged") from exc
    for old in kept.values():
        os.remove(old)


def _sha256(path: str) -> str:
    import hashlib  # noqa: PLC0415

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _percent(part: float, whole: float) -> str:
    share = 100.0 * part / whole
    return f"{share:.2g} %" if share < 0.1 else f"{share:.1f} %"


_ANALYTIC = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")


def _freeform(shapes) -> bool:
    """True when any face is not a plane/cylinder/cone/sphere/torus."""
    return any(type(face.Surface).__name__ not in _ANALYTIC
               for s in shapes for face in getattr(s, "Faces", ()))


_ANALYTIC_EDGES = ("Line", "Circle", "Ellipse", "Hyperbola", "Parabola")


def _spline_edges(shapes) -> bool:
    """True when any edge is not a line/conic (a B-spline where two round faces meet)."""
    def kind(edge):
        try:
            return type(edge.Curve).__name__
        except Exception:  # noqa: BLE001 - a curve Part cannot name is not a line or conic either
            return ""

    return any(kind(edge) not in _ANALYTIC_EDGES for s in shapes for edge in getattr(s, "Edges", ()))


def _mesh_volume(shapes, tessellate_all: bool = False) -> float:
    """Solid volume with freeform solids measured on a tessellation whose
    deflection scales with the solid, so model and read-back are measured
    alike; analytic solids keep their exact BRep volume (meshing all 445
    solids of the quadcopter took ~8 min). `tessellate_all` measures those on
    a tessellation too (BUG-2308: the BRep integral of a fuse of round parts is
    what drifts through STEP, so it cannot also be the referee)."""
    import MeshPart  # noqa: PLC0415

    total = 0.0
    for s in shapes:
        for solid in s.Solids:
            if not tessellate_all and not _freeform([solid]):
                total += solid.Volume
                continue
            deflection = max(solid.BoundBox.DiagonalLength * 1e-3, 1e-4)
            total += abs(MeshPart.meshFromShape(
                Shape=solid, LinearDeflection=deflection, AngularDeflection=0.1).Volume)
    return total


def _require_names(command_id: str, kind: str, expected, found) -> None:
    missing = [n for n in expected if n.isascii() and n not in found]
    if missing:
        raise PublishError(f"{command_id}: {kind} names missing from the file: {missing}")


def _check_export(command_id: str, pending: str, objects, written: dict) -> dict:
    """Read the staged file back. Returns evidence; raises on a bad file."""
    if not os.path.isfile(pending) or os.path.getsize(pending) == 0:
        raise PublishError(f"{command_id}: the writer produced no file")
    evidence: dict[str, Any] = {}
    if command_id in ("DOC.EXPORT.STEP", "DOC.EXPORT.IGES", "DOC.EXPORT.BREP"):
        shape = _part().read(pending)
        if shape.isNull():
            raise PublishError(f"{command_id}: the file reads back as an empty shape")
        shapes = [body.Shape for body in model_bodies(objects)]
        # Summed solid by solid on both sides: the Volume of a compound of
        # several solids is not their sum (F35 read 1.5 % low while every one
        # of its 21 solids came back exact, TD-L3-002).
        source = sum(solid.Volume for s in shapes for solid in s.Solids)
        if command_id != "DOC.EXPORT.IGES" and source > 0.0:
            # STEP reparameterises trimmed analytic intersections; same
            # tolerance as agent/handoff.py.
            back = sum(solid.Volume for solid in shape.Solids)
            drift = abs(back - source)
            if drift > max(0.1, source * 2e-6) and (_freeform(shapes) or _spline_edges(shapes)):
                # The BRep Volume integral itself is off by up to ~1 % on
                # B-spline faces (a quadcopter prop read 3180 mm³ while its
                # mesh converged on 3202 on both sides, BUG-095), so judge
                # freeform parts on equal-deflection meshes of both shapes.
                # BUG-4205: analytic faces trimmed by B-spline intersection
                # edges (cylinders fused into a bent tube) drift too: the M8
                # manifold read 99762.52 in the model and 99765.39 back
                # (29 ppm) while both meshes agree within 0.3 ppm; mesh all.
                analytic = not _freeform(shapes)
                source = _mesh_volume(shapes, tessellate_all=analytic)
                back = _mesh_volume([shape], tessellate_all=analytic)
                drift = abs(back - source)
                evidence["roundtrip_volume_method"] = "mesh"
            if drift > max(0.1, source * (5e-3 if "roundtrip_volume_method" in evidence else 2e-6)):
                raise PublishError(
                    f"{command_id}: the file did not read back as the model, so it "
                    f"was not written. Its solids hold {_percent(drift, source)} "
                    f"{'less' if back < source else 'more'} volume "
                    f"({back:.4g} mm³ read back, {source:.4g} mm³ in the model)."
                )
            evidence["roundtrip_volume_error_mm3"] = round(drift, 8)
        if command_id == "DOC.EXPORT.STEP":
            from . import step_properties  # noqa: PLC0415

            with open(pending, encoding="latin-1") as handle:
                text = handle.read()
            missing = [
                n for n in written.get("bodies", [])
                if n.isascii() and "'%s'" % step_properties.encode(n) not in text
            ]
            if missing:
                raise PublishError(f"{command_id}: body names missing from the file: {missing}")
            missing = [
                n for n in written.get("face_names", [])
                if n.isascii() and "FACE('%s'" % step_properties.encode(n) not in text
            ]
            if missing:
                raise PublishError(f"{command_id}: face names missing from the file: {missing}")
            evidence["names_verified"] = True
        if command_id == "DOC.EXPORT.IGES":
            # Names are 406 name properties, "406,1,<n>H<name>;" in the
            # parameter section (columns 1-64 of the lines marked P).
            with open(pending, encoding="latin-1") as handle:
                text = "".join(line[:64] for line in handle if line[72:73] == "P")
            names = {
                text[m.end():m.end() + int(m.group(1))]
                for m in re.finditer(r"(?:^|(?<=[\s;]))406,1,(\d+)H", text)
            }
            # OCCT's IGES writer drops some body names (every compound-shaped
            # body of F35; F15's Part::Cylinder) and IGES has no product
            # structure to put them in. Region (face) names are carried and
            # stay required; a lost body name is reported, not refused.
            lost = [n for n in written.get("bodies", []) if n.isascii() and n not in names]
            if lost:
                evidence["names_not_carried"] = lost
            _require_names(command_id, "face", written.get("face_names", []), names)
            evidence["names_verified"] = True
    elif command_id == "DOC.EXPORT.GLTF":
        gltf = _edit_gltf(pending)
        primitives = [p for mesh in gltf.get("meshes", []) for p in mesh.get("primitives", [])]
        if not primitives:
            raise PublishError(f"{command_id}: the file holds no triangles")
        _require_names(command_id, "body", written.get("bodies", []),
                       {n.get("name") for n in gltf.get("nodes", [])})
        _require_names(command_id, "face", written.get("face_names", []),
                       {p.get("extras", {}).get("name") for p in primitives})
        evidence["names_verified"] = True
    elif command_id in ("DOC.EXPORT.STL", "DOC.EXPORT.OBJ"):
        if not sum(written.get("patches", {}).values()):
            raise PublishError(f"{command_id}: no triangles were written")
    elif command_id in ("DOC.EXPORT.3MF", "DOC.EXPORT.PLY"):
        import Mesh  # noqa: PLC0415

        facets = Mesh.Mesh(pending).CountFacets
        if not facets:
            raise PublishError(f"{command_id}: the file reads back with no facets")
        evidence["facets"] = facets
    return evidence


@outside_undo()  # BUG-4882: Part caches an assembly's shape in the assembly; in a transaction that cleared Redo
def export_document(ctx: HandlerContext) -> None:
    """DOC.EXPORT.* (IE-07): write the model to an exchange file, with a receipt.

    Governed like every other command: through the Facade, journalled, and
    refused rather than half-done. The file (and any extras) is written under a
    ``.pending`` name, read back, and only then moved into place; an existing
    file is kept unless ``overwrite=True``. A ``<file>.json`` receipt beside it
    records what was written: hash, bodies, patches, region colours, units.

    Names travel with the geometry: STEP/IGES/glTF carry each body's Label as
    its product name and region names and colours per face (see `write_xcaf`);
    STL is one ``solid <region>`` per surface region (``binary=True``: one
    facet attribute index per region, in the receipt's ``patches`` order) and
    OBJ one ``g <region>`` group. BREP, 3MF and PLY carry no names -- the receipt still lists the
    bodies. After PREP.SHARE_TOPOLOGY each body is written on its own, its
    shared faces coincident with the other side's; BREP alone keeps them one
    face (`_brep_shapes`).
    """
    command_id = ctx.command.command_id
    extensions = EXPORT_FORMATS[command_id]
    path = os.path.abspath(str(_require(ctx, "path")))
    if os.path.splitext(path)[1].lower() not in extensions:
        raise input_error(PublishError(f"{command_id} writes {' or '.join(extensions)}, not {path}"))
    overwrite = bool(ctx.command.params.get("overwrite", False))
    objects = _export_objects(ctx)
    out = os.path.dirname(path)
    os.makedirs(out, exist_ok=True)

    faces, bodies, colours = _region_names(ctx, published_only=False)
    tolerance = _deviation_mm(ctx, objects)
    staged: dict[str, str] = {}
    unit, frame, frame_name = _exchange_frame(ctx)

    def stage(final: str) -> str:
        if os.path.exists(final) and not overwrite:
            raise PublishError(f"{command_id}: {final} exists; pass overwrite=True to replace it")
        staged[final] = _pending(final)
        return staged[final]

    try:
        pending = stage(path)
        written: dict[str, Any] = {"bodies": [getattr(o, "Label", o.Name) for o in objects]}
        if command_id in ("DOC.EXPORT.STEP", "DOC.EXPORT.IGES", "DOC.EXPORT.GLTF"):
            schema = str(ctx.command.params.get("schema", "AP242"))
            # ISSUE-22: the list holds the assemblies themselves, so the groups' placements and the links (repeated
            # parts) reach the file as its own assembly tree. What a feature replaced (an edited base) stays out.
            if path.lower().endswith(".gltf"):
                # The writer puts the buffer beside the file as <stem>.bin.
                buffer = os.path.splitext(path)[0] + ".bin"
                staged_buffer = os.path.basename(stage(buffer))
                written["extra_files"] = {"buffer": buffer}
            with (_offset_surfaces_as_bsplines(objects) if not path.lower().endswith((".glb", ".gltf"))
                  else contextlib.nullcontext([])) as converted:
                written.update(write_xcaf(objects, pending, face_names=faces, colours=colours,
                                          schema=schema, deviation=tolerance, unit=unit, frame=frame))
            if converted:
                written["offset_surfaces_as_bsplines"] = converted
            properties = (_user_properties(command_id, objects, pending)
                          if command_id in ("DOC.EXPORT.STEP", "DOC.EXPORT.IGES") else [])
            if command_id in ("DOC.EXPORT.STEP", "DOC.EXPORT.IGES"):
                from . import step_properties  # noqa: PLC0415

                written["user_properties"] = step_properties.summary(properties)
            if command_id == "DOC.EXPORT.STEP" and frame is not None and ctx.command.params.get("verify_roundtrip"):
                ctx.warnings.append(f"{command_id}: verify_roundtrip compares placements in the document "
                                    f"frame, so it was skipped for a file written in frame {frame_name}.")
            elif command_id == "DOC.EXPORT.STEP":
                written.update(_verify_step(ctx, objects, pending, faces, colours, properties))
            if written.get("tree_omitted"):
                ctx.warnings.append(
                    f"{command_id}: objects without geometry are not in the file: {', '.join(written['tree_omitted'])}.")
            if command_id in ("DOC.EXPORT.STEP", "DOC.EXPORT.IGES") and not (
                    command_id == "DOC.EXPORT.STEP" and frame is None and ctx.command.params.get("verify_roundtrip")):
                _warn_unsupported(ctx, command_id, objects, written["user_properties"])
            if command_id == "DOC.EXPORT.GLTF":
                up = str(ctx.command.params.get("up_axis", "Y")).strip().upper()
                if up not in UP_AXES:
                    raise input_error(PublishError(f"{command_id}: up_axis must be one of {list(UP_AXES)}"))
                written["up_axis"] = up
                if up == "Z":
                    _edit_gltf(pending, _gltf_z_up)
            if path.lower().endswith(".gltf"):
                _edit_gltf(pending, lambda gltf: [
                    b.update(uri=os.path.basename(buffer))
                    for b in gltf.get("buffers", []) if b.get("uri") == staged_buffer
                ])
        elif command_id == "DOC.EXPORT.BREP":
            Part = _part()
            compound = Part.makeCompound(_brep_shapes(objects))
            if frame is not None:
                compound = compound.copy()
                compound.transformShape(frame.inverse().toMatrix())
            compound.exportBrep(pending)
        elif command_id in ("DOC.EXPORT.STL", "DOC.EXPORT.OBJ"):
            patches = _surface_patches(ctx, objects, tolerance, faces, bodies)
            scale, up = _mesh_frame(ctx)
            patches = _reframe(patches, scale, up)
            digits = _frame_digits(scale)
            writer = write_stl if command_id == "DOC.EXPORT.STL" else write_obj
            if command_id == "DOC.EXPORT.STL" and ctx.command.params.get("binary"):
                writer = write_stl_binary
                written["binary"] = True
            if writer is write_stl_binary:
                written["patches"] = writer(pending, patches)
            elif writer is write_stl:
                written["patches"] = writer(pending, patches, digits=digits)
            else:
                written["patches"] = writer(pending, patches, digits=digits,
                                            note=f"units mm x {scale:g}" if scale != 1.0 else "units mm")
            if scale != 1.0 or up != "Z":
                written["scale"], written["up_axis"] = scale, up
            written["deviation_mm"] = tolerance
            stem = os.path.splitext(os.path.basename(path))[0]
            extra = _write_extras(ctx, out, stem, objects, tolerance, faces, patches, stage=stage,
                                  binary=bool(written.get("binary")))
            if extra:
                written["extra_files"] = extra
        else:  # 3MF, PLY
            import Mesh  # noqa: PLC0415

            scale, up = _mesh_frame(ctx)
            if scale == 1.0 and up == "Z":
                plain = not any(is_container(o.getLinkedObject(True)) or o.getParentGeoFeatureGroup() for o in objects)
                with (contextlib.nullcontext([objects]) if plain else _park_export_source()), (
                        contextlib.nullcontext([objects]) if plain
                        else _framed_copies(objects, (), (), None, 1.0)) as copies:
                    Mesh.export(copies[0], pending, tolerance)
            else:
                patches = _reframe(_surface_patches(ctx, objects, tolerance, faces, bodies), scale, up)
                Mesh.Mesh([list(tri) for _name, tris in patches for tri in tris]).write(pending)
                written["scale"], written["up_axis"] = scale, up
            written["deviation_mm"] = tolerance
        written.update(_check_export(command_id, pending, objects, written))
        if unit != "MM":
            written["unit"] = unit
            written.update(_check_unit(command_id, pending, objects, unit))
        if frame is not None:
            written["frame"] = {"object": frame_name, "placement": _placement_record(frame)}
        if written.get("names_not_carried"):
            ctx.warnings.append(
                f"{command_id}: the IGES writer did not carry these body names, so "
                f"the file has the shapes without them: "
                f"{', '.join(written['names_not_carried'])}. Region names are in the "
                f"file; export STEP to keep body names."
            )
        receipt = {
            "format": command_id.rsplit(".", 1)[1].lower(),
            "operation": command_id,
            "file": os.path.basename(path),
            "sha256": _sha256(pending),
            "bytes": os.path.getsize(pending),
            "units": ("mm x %g" % written["scale"] if written.get("scale")
                      else written.get("unit", "mm").lower()),
            # BUG-1570: export reads the retained authoring revision, not the
            # temporary draft discarded by the facade's read-only gate.
            "revision": str(ctx.revision.parent or ctx.revision.rev_id),
            "objects": [o.Name for o in objects],
            **written,
        }
        staged[path + ".json"] = _pending(path + ".json")
        with open(staged[path + ".json"], "w", encoding="utf-8", newline="\n") as handle:
            json.dump(receipt, handle, indent=2, sort_keys=True)
            handle.write("\n")
        put_in_place(staged)
        say_left_out(ctx, objects)
    finally:
        for staging in staged.values():
            if os.path.exists(staging):
                os.remove(staging)

    ctx.artifacts.append(OperationArtifact(kind="export", path=path, payload=receipt))


from . import foammesh_handoff as _foammesh_handoff, foammesh_handover as _foammesh_handover  # noqa: E402

HANDLERS = {
    "PUB.VALIDATE_PACKAGE": validate_package,
    "PUB.GENERATE_EXACT": generate_exact,
    "PUB.GENERATE_TESSELLATION": generate_tessellation,
    "PUB.GENERATE_MANIFEST": generate_manifest,
    "PUB.PUBLISH_PACKAGE": publish_package,
    "PUB.CFD_GEOMETRY": cfd_geometry,
    "PUB.IFC_EXPORT": ifc_export,
    "PUB.IFC_IMPORT": ifc_import,
    "PUB.IFC_CLASSIFY": ifc_classify,
    "PUB.FOAMMESH_SECTION": _foammesh_handoff.foammesh_section,
    "PUB.FOAMMESH_MEASURE": _foammesh_handoff.foammesh_measure,
    "PUB.FOAMMESH_HANDOVER": _foammesh_handover.foammesh_handover,
    **{operation_id: export_document for operation_id in EXPORT_FORMATS},
    **REIMPORT_HANDLERS,
}


def register_all(facade: Facade) -> list[str]:
    """Register every FC9 publication handler. Returns the operation IDs bound."""
    for operation_id, handler in HANDLERS.items():
        facade.register(operation_id, handler)
    if getattr(facade, "document", None) is not None:
        # FoamMesh hand-off: stage FoamMesh/ at every save of a .foamcad. Only where this facade holds a document:
        # a relay MCP server (--metadata-only / --session) has none, and importing FoamApp there loaded the CAD
        # kernel into it; the window installs the observer itself (Gui/commands.register).
        _foammesh_handoff.install_observer()
    _foammesh_handoff.remember_session(facade)   # ... from this facade's live regions
    return sorted(HANDLERS)
