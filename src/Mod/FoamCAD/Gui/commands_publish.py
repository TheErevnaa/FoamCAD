# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI commands for the Validate and Publish workspace (Master Plan 5.6).

The `PUB.*` publication operations plus the two enclosure shapes that had no button.
Every one of them was `gui=required` in artifact 1 with nothing behind it,
which is 3.10's failure mode stated in the matrix itself: a promised surface
that does not exist.

Three rules shape this file, and none of them is stylistic.

**3.5 -- no second implementation.** Every button collects parameters and
calls `commands.invoke`. Nothing here opens a package file for writing. That
matters more in this family than anywhere else: `foamcad/publish/handlers.py`
is the writer, and a GUI that wrote `manifest.json` itself would be a second
one.

**3.12 -- single-writer, atomic publication.** A package is published by
`PUB.PUBLISH_PACKAGE` and by nothing else. The three generators are exposed
too, because each is a committed operation with its own matrix row and a user
who wants only the STEP is entitled to it -- but a generator writes one *file*
and never `package.json`, so a half-written directory can never present itself
as a package. The panel says so in as many words. Chaining the three from the
GUI to imitate a publish would be exactly the second, non-atomic path 3.12
exists to forbid, and it is not done here.

**Contract E.4 -- refusal is the default, so a refusal must explain itself.**
When the Facade refuses a publish it raises out of the handler, and the
rollback carries back a message with the first few findings in it. That is
enough to know something failed and not enough to fix it. So a refused publish
here re-asks the same gate as a query (`PUB.VALIDATE_PACKAGE`, which reports
rather than raises) and shows every blocking finding with the entity it names
and the step that clears it. `SEMANTIC.UNRESOLVED_REVIEW` is the one that will
be hit most (12.16 blocks on it until a reviewer decides), and pointing at the
Named Regions panel is the difference between a gate and a wall.

Architecture Contract 7 forbids `foamcad/` importing this. The Worker profile
installs none of it (19.5).
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error, user_message, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message, user_warning  # type: ignore[no-redef]

from foamcad.facade import Quantity

# FoamCAD imports the Gui modules as a package in the installed layout and
# flat in some evidence sessions, so both spellings have to work -- the same
# reason `discover_family_commands` tries `Gui.<name>` then `<name>`.
try:  # pragma: no cover - exercised by whichever layout the runtime uses
    from .commands import _FoamCADCommand, _SelectionCommand, invoke, preview
except ImportError:  # pragma: no cover
    from commands import _FoamCADCommand, _SelectionCommand, invoke, preview
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


def invoke_background(command_id: str, *, then=None, **params):
    """`invoke(command_id, then=...)` at the scheduler's BACKGROUND priority (PLAN-019 P3).

    Publish and export operations read the whole document and can run for a long time, so they queue behind
    anything the user is waiting on. The class is requested only when `invoke` accepts a `priority` keyword;
    until it does, the operation runs at the default USER priority, which changes the order and nothing else.
    """
    import inspect  # noqa: PLC0415

    try:
        accepts = "priority" in inspect.signature(invoke).parameters
    except (TypeError, ValueError):  # pragma: no cover - a builtin or a mock
        accepts = False
    if accepts:
        from foamcad.sched import Priority  # noqa: PLC0415

        params["priority"] = Priority.BACKGROUND
    return call(invoke, command_id, then, **params)


# ==========================================================================
# Rendering helpers
# ==========================================================================
#
# Pure functions over what the Facade returned. They format; they do not
# decide. Kept free of Qt and of FoamCAD so the wording that a user's refusal
# arrives in is unit-testable on a bare interpreter -- the console path and the
# panel path then cannot drift apart, because they share these.


#: The step that clears a blocking finding, keyed by its stable ID (13.4).
#:
#: Not advice invented here: each entry names an operation or panel that
#: already exists. A finding with no entry is shown without a suggestion
#: rather than with a guess, because "try validating again" is what a user
#: does when the tool has nothing to say and should not be dressed as help.
_NEXT_STEPS = {
    "SEMANTIC.UNRESOLVED_REVIEW": (
        "resolve the mapping in the Named Regions panel (Review queue); "
        "12.16 blocks publication until a reviewer decides"
    ),
    "PARTITION.UNASSIGNED_FACE": (
        "name the face: Named Regions > Find Unassigned, then Name Surface"
    ),
    "PARTITION.UNREVIEWED_DEFAULT_WALL": (
        "review the leftover faces: 12.16 refuses an invisible default_wall"
    ),
    "PARTITION.OVERLAP": (
        "two published patches claim the same face: Named Regions > Detect "
        "Overlap, then remove the face from one of them"
    ),
    "NAME.DUPLICATE_EXPORT": "rename one of the two export names (SEM.RENAME.EXPORT)",
    "NAME.EMPTY_REGION": "add members to the region, or unpublish it",
    "MEMBER.MISSING": (
        "the region names geometry that is no longer in the document; "
        "re-reconcile it or remove the member"
    ),
    "INTERFACE.NO_SIDES": "give the interface both of its sides (SEM.INTERFACE.CREATE)",
    "INTERFACE.MISSING_SIDE": "give the interface its second side",
    "INTERFACE.SAME_SIDE": "an interface cannot couple a region to itself",
    "INTERFACE.EMPTY_SIDE": "one side of the interface has no members",
    "INTERFACE.SHARED_FACE": "the two sides of the interface share a face",
    "INTERFACE.WRONG_PARENT": "the interface sides do not bound the volumes named",
    "INTERFACE.DEGENERATE_PAIR": "one side of the pair has no measurable area",
    "VOLUME.NO_FLUID_VOLUME": (
        "select the flow domain (Prepare > Volume Extract or Enclosure makes "
        "one) and name it: Name Volume, Classification fluid_volume"
    ),
}


#: The severities of the findings as the gate line counts them.
_SEVERITY_WORDS = {"information": "information", "recommendation": "recommendation", "warning": "warning",
                   "blocking_error": "blocking_error"}


# The panel always renders these five required rows.  Their checked/pass state
# comes only from the Facade's `category_evidence`; absence is NOT CHECKED,
# never an inferred pass from an empty findings list.
REQUIRED_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("geometry", "Geometry"),
    ("domain", "Domain"),
    ("naming", "Naming"),
    ("interfaces", "Interfaces"),
    ("units", "Units & CS"),
)


def next_step(finding_id: str) -> str:
    """What clears *finding_id*, or "" when nothing specific is known."""
    return tr(_NEXT_STEPS[finding_id]) if finding_id in _NEXT_STEPS else ""


def blocking_rows(payload: dict) -> list[dict]:
    """The blocking findings from a `package_validation` artifact, as rows.

    The artifact publishes id/entity/why for each; the next step is added
    here. Order is preserved: the validator emits gates in 12.16's order and
    reordering them would put a naming slip above a missing boundary.
    """
    rows = []
    for finding in payload.get("blocking", []):
        rows.append(
            {
                "finding_id": finding.get("id", ""),
                # Classification is validator evidence.  Do not guess from a
                # prefix here: VOLUME, MEMBER and THIN findings proved that a
                # default-to-Geometry rule is not a harmless presentation
                # shortcut.
                "category_id": finding.get("category", ""),
                "entity": finding.get("entity", ""),
                "explanation": kernel_words(finding.get("why", "")),
                "next_step": next_step(finding.get("id", "")),
            }
        )
    return rows


def warning_rows(payload: dict) -> list[dict]:
    """D-B036-2: the warnings of a `package_validation` artifact, as rows after the blocking ones.

    They do not block publication; the explanation says so, so a warning row cannot read as a refusal."""
    return [{"finding_id": finding.get("id", ""), "category_id": finding.get("category", ""),
             "entity": finding.get("entity", ""),
             "explanation": tr("Warning, does not block: {why}").format(why=kernel_words(finding.get("why", ""))),
             "next_step": next_step(finding.get("id", ""))}
            for finding in payload.get("warnings", [])]


def hidden_rows(rows: list[dict], category: str) -> list[bool]:
    """Which finding rows the category filter hides.

    A filter that would hide every row hides none: an empty table under
    "N blocking finding(s)" reads as a pass (TD-L7-007).
    """
    hidden = [category != "All" and row.get("category") != category for row in rows]
    return [False] * len(rows) if hidden and all(hidden) else hidden


def face_selection(entities) -> list[tuple[str, str]]:
    """``(object, "FaceN")`` for each ``[doc#]Object.FaceN`` entity string."""
    picks = []
    for entity in entities:
        name, _, sub = str(entity).rpartition("#")[2].partition(".")
        if name and sub:
            picks.append((name, sub))
    return picks


def validation_categories(payload: dict) -> list[dict]:
    """Normalise Facade category evidence without manufacturing a pass."""
    supplied = {
        str(row.get("id", "")): row
        for row in payload.get("category_evidence", [])
        if isinstance(row, dict)
    }
    rows = []
    for category_id, label in REQUIRED_CATEGORIES:
        raw = supplied.get(category_id, {})
        checked = raw.get("checked") is True
        passed = checked and raw.get("passed") is True
        rows.append(
            {
                "id": category_id,
                "label": label,
                "checked": checked,
                "passed": passed,
                "blocking": int(raw.get("blocking", 0) or 0),
                "warnings": int(raw.get("warnings", 0) or 0),
                "finding_ids": list(raw.get("finding_ids", [])),
                "checks": list(raw.get("checks", [])),
                "unchecked_reasons": list(raw.get("unchecked_reasons", [])),
            }
        )
    return rows


def all_required_categories_pass(payload: dict) -> bool:
    """True only when every GP6 row explicitly says checked and passed."""
    rows = validation_categories(payload)
    return len(rows) == len(REQUIRED_CATEGORIES) and all(
        row["checked"] and row["passed"] for row in rows
    )


def gate_summary(payload: dict) -> str:
    """One line stating whether the gate opened, and on what evidence.

    `partition_checked` is reported separately from `publishable` on purpose:
    a validation that could read no geometry examined no boundary, and the
    handler says in as many words that this "is not a pass". Collapsing the
    two into a green light would republish that mistake in the UI.
    """
    blocking = len(payload.get("blocking", []))
    counts = payload.get("summary", {})
    detail = ", ".join(f"{count} {tr(_SEVERITY_WORDS[name]) if name in _SEVERITY_WORDS else name}" for name, count in sorted(counts.items()))

    parts = []
    category_rows = validation_categories(payload)
    unchecked = [tr(row["label"]) for row in category_rows if not row["checked"]]
    failed = [tr(row["label"]) for row in category_rows if row["checked"] and not row["passed"]]
    if unchecked:
        parts.append(
            tr("NOT CHECKED: required category evidence is absent for {categories}. This is not a pass "
               "(Contract E.4).").format(categories=", ".join(unchecked))
        )
    elif not payload.get("partition_checked", False):
        parts.append(tr(
            "NOT CHECKED: no geometry could be read, so the boundary partition "
            "was never examined. This is not a pass (Contract E.4)."
        ))
    # Both can be true at once, and both are said. An unchecked partition
    # hides findings that were never looked for; the blocking findings that
    # *were* found are still the ones the user has to clear first.
    if blocking:
        parts.append(
            tr("REFUSED: {blocking} blocking finding(s); Contract E.4 refuses to publish ({detail})").format(
                blocking=blocking, detail=detail) if detail else
            tr("REFUSED: {blocking} blocking finding(s); Contract E.4 refuses to publish").format(blocking=blocking)
        )
    elif failed:
        parts.append(tr("REFUSED: required categories failed: {categories}").format(categories=", ".join(failed)))
    elif (
        payload.get("publishable", False)
        and payload.get("partition_checked", False)
        and all_required_categories_pass(payload)
    ):
        # Never a green light on an unexamined partition, whatever the
        # `publishable` flag says: the two are reported separately so that a
        # disagreement between them shows up as a refusal to claim, not a pass.
        examined = payload.get('faces_examined', 0)
        parts.append(
            tr("publishable: {examined} face(s) examined; {detail}").format(examined=examined, detail=detail)
            if detail else tr("publishable: {examined} face(s) examined").format(examined=examined)
        )
    return " ".join(parts)


def tessellation_params(deviation_mm: float, feature_angle_deg: float = 0.0,
                        per_patch_files: bool = False) -> dict:
    """PUB.GENERATE_TESSELLATION parameters for the tessellation options.

    Lengths and angles cross the Facade as Quantities (Contract A.3); a
    feature angle of 0 means no feature-edge file, and options left at their
    defaults are omitted.
    """
    params = {"deviation_mm": Quantity(float(deviation_mm), "mm")}
    if feature_angle_deg > 0.0:
        params["feature_angle"] = Quantity(float(feature_angle_deg), "deg")
    if per_patch_files:
        params["per_patch_files"] = True
    return params


def default_deviation_mm() -> float:
    """The handler's default deviation for the active document's shapes."""
    from foamcad.publish.patches import model_diagonal_mm, suggested_deviation_mm

    doc = FoamApp.ActiveDocument
    objects = [
        o for o in (doc.Objects if doc else [])
        if getattr(o, "Shape", None) is not None and not o.Shape.isNull() and o.Shape.Faces
    ]
    return suggested_deviation_mm(model_diagonal_mm(objects))


def tessellation_summary(payload: dict) -> str:
    """How a tessellation artifact may honestly be described.

    §17.2's recorded tolerance is an upper bound, not an achieved chordal
    error: FoamCAD derives the angular criterion from the linear one and
    clamps it at 0.1 rad, past which the angular term -- not the requested
    deviation -- decides how finely a curved face is faceted. The mesh is then
    finer than asked for, so the bound holds, but "0.5 mm deviation" would be
    a claim about this mesh that the artifact does not make. The handler
    publishes `deviation_is_upper_bound` precisely so the display can say
    "at most", and this is the display that says it.
    """
    deviation = payload.get("deviation_mm")
    angular = payload.get("angular_deflection_rad")
    triangles = payload.get("triangles", 0)
    bounded = payload.get("deviation_is_upper_bound", False)
    text = (tr("{triangles} triangle(s), chordal deviation at most {deviation} mm") if bounded else
            tr("{triangles} triangle(s), chordal deviation {deviation} mm")).format(
                triangles=triangles, deviation=deviation)
    if angular is not None:
        text += tr(
            "; angular criterion {angular:.4f} rad also applies, and on curved "
            "faces it is often the one that binds -- the achieved error is not "
            "measured here"
        ).format(angular=angular)
    return text


# ==========================================================================
# Console reporting
# ==========================================================================


def _print_blocking(rows: list[dict]) -> None:
    for row in rows:
        user_warning(
            "[FoamCAD]   %s (%s): %s\n"
            % (row["finding_id"], row["entity"], row["explanation"])
        )
        if row["next_step"]:
            user_message("[FoamCAD]     -> %s\n" % row["next_step"])


def validation_payload(result):
    """The `package_validation` payload of a result, or None."""
    for artifact in getattr(result, "artifacts", []) or []:
        if artifact.kind == "package_validation":
            return artifact.payload
    return None


def explain_refusal(*, then=None, **params) -> list[dict]:
    """Re-ask the publication gate as a query and report what it blocks on.

    Called after a refused publish. `PUB.VALIDATE_PACKAGE` is the same gate
    (`validate_publication`, §12.16) asked in the mode that reports instead of
    raising, so this adds no judgement of its own -- it turns "3 blocking
    findings; Contract E.4 refuses" into the three findings, with the entity
    each one names.

    Re-running it also means the list is current: the user may have fixed one
    of them between the two clicks, and showing the refusal's own stale text
    would send them after a finding that is gone.
    """
    outcome: list = []

    def done(result):
        payload = validation_payload(result)
        if payload is None:
            user_error(
                tr("[FoamCAD] the publication gate could not be re-read, so the "
                "refusal above is all the detail there is\n")
            )
            rows = []
        else:
            user_warning("[FoamCAD] %s\n" % gate_summary(payload))
            rows = blocking_rows(payload)
            _print_blocking(rows)
        outcome.append(rows)
        if then is not None:
            then(rows)

    call(invoke, "PUB.VALIDATE_PACKAGE", done, **params)
    # Inline mode has finished by now; a routed run returns [] and reports through `then`.
    return outcome[0] if outcome else []


# ==========================================================================
# Parameter collection
# ==========================================================================
#
# Directory and file pickers. Interaction, which is the GUI's own job; the
# path itself is a parameter the handler validates.


def _qt():
    from PySide import QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtGui


def default_output(document, suffix: str = "_package") -> str:
    """W7-R-H-002/004: where an export goes when nothing was chosen yet: ``<label><suffix>`` beside the saved
    document, or in the home folder for one never saved (as Export for Solver's ``solver_export``)."""
    import os  # noqa: PLC0415

    filename = str(getattr(document, "FileName", "") or "")
    folder = os.path.dirname(filename) if filename else os.path.expanduser("~")
    label = str(getattr(document, "Label", "") or getattr(document, "Name", "") or "foamcad")  # i18n-ok: a file name
    stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in label).strip("_") or "foamcad"  # i18n-ok: a file name
    return os.path.join(folder, stem + suffix)


def package_directory(document, folder: str) -> str:
    """BUG-5176: *folder*, or, when it holds the package of another model, the model's own folder beside it: a
    second model never overwrites the first one's package. Without *folder*: `default_output`."""
    import json  # noqa: PLC0415
    import os  # noqa: PLC0415

    fresh = default_output(document)
    if not folder:
        return fresh
    try:
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as handle:
            owner = str(json.load(handle).get("document_name") or "")
    except (OSError, ValueError, AttributeError):
        return folder
    if not owner or owner in (getattr(document, "Name", None), getattr(document, "Label", None)):
        return folder
    return os.path.join(os.path.dirname(os.path.normpath(folder)), os.path.basename(fresh))


def _choose_directory(title: str) -> str:
    """Ask for a directory, or "" if the user cancelled or Qt is absent."""
    try:
        _qt()
    except ImportError:  # pragma: no cover - GUI-less session
        user_error(
            tr("[FoamCAD] no Qt in this session: pass output_dir through the "
            "Facade or the CLI instead\n")
        )
        return ""
    try:
        from .options_host import file_dialog
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import file_dialog  # type: ignore[no-redef]
    return str(file_dialog("folder", FoamGui.getMainWindow(), title, key="publish") or "")


# ==========================================================================
# The publication commands (FC9, §17)
# ==========================================================================


class ValidatePackage(_FoamCADCommand):
    operation_id = "PUB.VALIDATE_PACKAGE"
    menu_text = "Validate Package"
    tool_tip = (
        "Ask the publication gate whether this document may be published "
        "(12.16, Contract E.4). Reports; changes nothing."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        from .panel_publish import show_publish_panel, validate_package

        validate_package(show_publish_panel())


class _PackageWriteCommand(_FoamCADCommand):
    """A command that writes one package file into the Publish panel's directory (A6-24).

    One path for every export: the ribbon button opens the Validate and Publish panel and runs the
    panel's own generator, with the panel's remembered directory (Browse... beside it) and its inline
    tessellation options -- no folder picker per click and no modal options dialog. The refusal path
    is the panel's: 12.16's findings land in its table; the written files in its list.
    """

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .panel_publish import generate_from_ribbon  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat module path
            from panel_publish import generate_from_ribbon  # type: ignore[no-redef]  # noqa: PLC0415
        generate_from_ribbon(self.operation_id)


class GenerateExact(_PackageWriteCommand):
    operation_id = "PUB.GENERATE_EXACT"
    menu_text = "Generate Exact Geometry"
    tool_tip = (
        "Export the published regions as exact B-rep geometry, STEP (17.1). "
        "One file, not a package: only Publish in the Validate and Publish panel writes a package."
    )


class GenerateTessellation(_PackageWriteCommand):
    operation_id = "PUB.GENERATE_TESSELLATION"
    menu_text = "Generate Tessellation"
    tool_tip = (
        "Export the published regions as a faceted STL (17.2). The deviation "
        "is an upper bound on chordal error, not a measured one -- the "
        "angular criterion often binds first on curved faces."
    )


class GenerateManifest(_PackageWriteCommand):
    operation_id = "PUB.GENERATE_MANIFEST"
    menu_text = "Generate Manifest"
    tool_tip = (
        "Write the semantic manifest: which surface is the inlet, by stable "
        "ID (17.3). The geometry files say where; this says what."
    )


class PublishPackage(_PackageWriteCommand):
    operation_id = "PUB.PUBLISH_PACKAGE"
    menu_text = "Validate & Export Package..."
    tool_tip = (
        "Validate the package, then write the complete package -- exact "
        "geometry, tessellation and manifest -- as one act into the Validate "
        "and Publish panel's folder (17, Contract E). Refused, writing nothing, "
        "unless every 12.16 gate passes; the panel lists what blocks it."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        # Publishing begins at the visual gate.  The panel asks the same
        # Facade operation and enables its publish control only after every
        # required category was checked and none blocks.
        try:
            from .panel_publish import show_publish_panel, validate_and_publish  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat module path
            from panel_publish import show_publish_panel, validate_and_publish  # noqa: PLC0415

        # W7-R-H-003: validate, then export when the gate passes; BUG-359: otherwise end on the control the
        # user needs next. The gate decides, so both happen when its answer arrives.
        validate_and_publish(show_publish_panel())

    def describe(self, result) -> None:  # pragma: no cover - requires a GUI
        for artifact in result.artifacts:
            if artifact.kind == "tessellation":
                user_message(
                    "[FoamCAD]   %s\n" % tessellation_summary(artifact.payload)
                )
            elif artifact.path:
                user_message(tr("[FoamCAD]   wrote %s\n") % artifact.path)


try:  # the FoamMesh hand-off gate (2026-12-06): disabled, with the missing operation named, until it is registered
    from .commands_foammesh import _FoamMeshCommand
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from commands_foammesh import _FoamMeshCommand  # type: ignore[no-redef]


class PublishToFoamMesh(_FoamMeshCommand):
    """F8: save, read the hand-off validation, hand the `.foamcad` to FoamMesh when nothing blocks."""

    operation_id = "PUB.FOAMMESH_SECTION"
    needs = ("PUB.FOAMMESH_SECTION", "PUB.FOAMMESH_HANDOVER")
    icon_key = "foammesh"
    menu_text = "Publish to FoamMesh"
    tool_tip = (
        # D-B037-4: the check runs before the save (foammesh_handover._validate), so a blocked hand-over saves nothing
        "Check that the document is ready for FoamMesh, save it (its FoamMesh section is written with every save) "
        "and open it in FoamMesh. A blocking finding is shown; nothing is saved or sent."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .foammesh_handover import publish_to_foammesh  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat module path
            from foammesh_handover import publish_to_foammesh  # type: ignore[no-redef]  # noqa: PLC0415
        publish_to_foammesh()


class PublishPanel(_FoamCADCommand):
    # Gated on the validation query rather than on the publish itself: the
    # panel's first job is to show the gate, and it must open on a document
    # that cannot be published -- which is every document that needs it.
    operation_id = "PUB.VALIDATE_PACKAGE"
    menu_text = "Validate and Publish Panel"
    tool_tip = "Show or hide the Validate and Publish panel (5.6)"

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .panel_publish import toggle_publish_panel  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            from panel_publish import toggle_publish_panel  # noqa: PLC0415

        toggle_publish_panel()


# ==========================================================================
# The remaining enclosure shapes (FC6, §11)
# ==========================================================================
#
# `CFD.ENCLOSURE.BOX` has had a button since FC6; these two are the same
# operation family with a different far-field shape, and they follow its
# pattern exactly -- including the part that matters, which is that the
# defaults are a disclosed starting point rather than an answer. The margins
# are recorded in the operation artifact, so a domain that is too small is
# visible in the record instead of only in the results.


class _EnclosureCommand(_SelectionCommand):
    required_selection = None

    def _characteristic(self, selection) -> float:
        """The model's largest extent, in mm: the scale clearances are read in.

        The GUI is allowed to measure the selection -- that is the same
        bounding-box read `EnclosureBox` does to seed its dialog-free
        defaults. What the enclosure *is* remains the handler's decision
        (3.5): this only chooses the number to suggest.
        """
        box = selection[0].Shape.BoundBox
        for extra in selection[1:]:
            box = box.united(extra.Shape.BoundBox)
        return max(box.XLength, box.YLength, box.ZLength, 1.0)


def _enclosure_name_fields():
    """PLAN-024 3-G: the options every primitive enclosure shares (name, cut the model out)."""
    from .options_host import OptionField

    return (
        OptionField("subtract_obstacles", "Subtract the selected bodies from the enclosure", "bool", False,
                    help="All selected bodies are cut in one step; overlapping bodies are refused."),
        OptionField("obstacle_surface", "Obstacle wall name", "text", "",
                    help="With the subtraction: one wall surface over all faces the bodies left in the fluid. "
                         "Blank leaves them unnamed."),  # BUG-5238
        OptionField("name", "Enclosure name", "text", "Enclosure", group="Names",
                    help="Name of the new enclosure object; blank keeps Enclosure."),
    )


def _wall_name_with_the_cut(dock) -> None:  # pragma: no cover - requires a GUI session
    """Obstacle wall name shows while the bodies are subtracted."""
    if dock is None or "subtract_obstacles" not in dock._foamcad_fields:
        return
    subtract = dock._foamcad_fields["subtract_obstacles"][0]
    subtract.toggled.connect(lambda on: dock._foamcad_show_field("obstacle_surface", on))
    dock._foamcad_show_field("obstacle_surface", subtract.isChecked())


def _enclosure_common(values) -> dict:
    params = {}
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    if values.get("subtract_obstacles"):
        params["subtract_obstacles"] = True
        walls = str(values.get("obstacle_surface") or "").strip()
        if walls:
            params["obstacle_surface"] = walls
    return params


def enclosure_cylinder_params(values) -> dict:
    """CFD.ENCLOSURE.CYLINDER parameters from the Cylindrical Enclosure panel."""
    return {"flow_axis": values["flow_axis"],
            "margins": {key: values[key] for key in ("upstream", "downstream", "side")},
            **_enclosure_common(values)}


def enclosure_sphere_params(values) -> dict:
    """CFD.ENCLOSURE.SPHERE parameters: a clearance or a radius (never both), name and the cut."""
    size = {"radius": values["radius"]} if values.get("size_by") == "Radius" else {"clearance": values["clearance"]}
    return {**size, **_enclosure_common(values)}


class EnclosureCylinder(_EnclosureCommand):
    operation_id = "CFD.ENCLOSURE.CYLINDER"
    menu_text = "Create Cylindrical Enclosure"
    tool_tip = (
        "Build a far-field tube around the selection, aligned to the flow "
        "axis. One model length of clearance upstream and radially, two "
        "downstream; set them in the Upstream, Downstream and Radial fields of "
        "the options panel."  # M7 D-B029-11
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        selection = self._selected()
        if not selection:
            return
        characteristic = self._characteristic(selection)
        from .options_host import OptionField, show_options

        around = [o.Name for o in selection]
        fields = (
            OptionField("upstream", "Upstream", default=characteristic, minimum=0.0),
            OptionField("downstream", "Downstream", default=2.0 * characteristic, minimum=0.0),
            OptionField("side", "Radial", default=characteristic, minimum=0.0),
            OptionField("flow_axis", "Flow axis", "choice", "+x", ("+x", "-x", "+y", "-y", "+z", "-z"), remember=False),
        ) + _enclosure_name_fields()

        def params(values):
            return enclosure_cylinder_params(values)

        dock = show_options(
            "Enclosure", "Cylindrical Enclosure", fields,
            lambda values: invoke(self.operation_id, around=around, **params(values)),
            preview=lambda values: preview(self.operation_id, around=around, **params(values)),
            prompt=tr("Set the clearances, preview, then Done."),
        )
        _wall_name_with_the_cut(dock)


class EnclosureSphere(_EnclosureCommand):
    operation_id = "CFD.ENCLOSURE.SPHERE"
    menu_text = "Create Spherical Enclosure"
    tool_tip = (
        "Build an omnidirectional far field around the selection: the model's "
        "circumscribing radius plus one model length of clearance. A sphere "
        "has no upstream, so margins do not apply."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        selection = self._selected()
        if not selection:
            return
        from .options_host import OptionField, show_options

        around = [o.Name for o in selection]
        length = self._characteristic(selection)
        fields = (
            # PLAN-024 3-G: sized by its clearance around the model, or by an exact radius.
            OptionField("size_by", "Size by", "choice", "Clearance", ("Clearance", "Radius"), remember=False,
                        help="Clearance beyond the model's bounding sphere, or the sphere's own radius."),
            OptionField("clearance", "Clearance", default=length, minimum=0.0),
            OptionField("radius", "Radius", default=2.0 * length, minimum=0.0),
        ) + _enclosure_name_fields()
        dock = show_options(
            "Enclosure", "Spherical Enclosure", fields,
            lambda values: invoke(self.operation_id, around=around, **enclosure_sphere_params(values)),
            preview=lambda values: preview(self.operation_id, around=around, **enclosure_sphere_params(values)),
            prompt=tr("Set the size, preview, then Done."),
        )
        _wall_name_with_the_cut(dock)
        if dock is not None and "size_by" in dock._foamcad_fields:
            size_by = dock._foamcad_fields["size_by"][0]

            def update_size(*_):
                radius = size_by.currentText() == "Radius"
                dock._foamcad_show_field("radius", radius)
                dock._foamcad_show_field("clearance", not radius)

            size_by.currentIndexChanged.connect(update_size)
            update_size()


#: The six wall coordinates of the Custom Enclosure panel, in the order the
#: panel lists them: (field name, label, world axis the in-canvas handle drags).
ENCLOSURE_CUSTOM_WALLS = (
    ("xmin", "Min X", "X"), ("ymin", "Min Y", "Y"), ("zmin", "Min Z", "Z"),
    ("xmax", "Max X", "X"), ("ymax", "Max Y", "Y"), ("zmax", "Max Z", "Z"),
)


def enclosure_custom_seed(box, length: float) -> dict:
    """Starting walls, in mm: the model's box grown by one characteristic length.

    A disclosed starting point, like the primitive enclosures' clearances; the
    handler decides whether the result contains the model.
    """
    return {
        "xmin": box.XMin - length, "ymin": box.YMin - length, "zmin": box.ZMin - length,
        "xmax": box.XMax + length, "ymax": box.YMax + length, "zmax": box.ZMax + length,
    }


def enclosure_custom_solids(objects, around) -> list:
    """Names of the solids that may become the enclosure: not the model itself."""
    around = set(around)
    names = []
    for obj in objects:
        shape = getattr(obj, "Shape", None)
        if obj.Name in around or shape is None or shape.isNull():
            continue
        if shape.Solids:
            names.append(obj.Name)
    return names


def enclosure_custom_params(values) -> dict:
    """CFD.ENCLOSURE.CUSTOM parameters from the Custom Enclosure panel's values.

    Exactly one of ``bounds`` / ``shape``, as the handler requires; the walls
    arrive as Quantities (length fields) and go through untouched.
    """
    if values.get("source") == "Existing solid":
        params = {"shape": values["solid"]}
    else:
        params = {"bounds": {
            "min": tuple(values[f"{axis}min"] for axis in "xyz"),
            "max": tuple(values[f"{axis}max"] for axis in "xyz"),
        }}
    return {**params, **_enclosure_common(values)}


class EnclosureCustom(_EnclosureCommand):
    operation_id = "CFD.ENCLOSURE.CUSTOM"
    menu_text = "Create Custom Enclosure"
    tool_tip = (
        "Build a far field whose walls you give: six coordinates, or a solid "
        "you already modelled. The model must lie inside it; the exact check "
        "refuses a domain the model pokes through and creates nothing."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        selection = self._selected()
        if not selection:
            return
        box = selection[0].Shape.BoundBox
        for extra in selection[1:]:
            box = box.united(extra.Shape.BoundBox)
        seed = enclosure_custom_seed(box, self._characteristic(selection))
        around = [o.Name for o in selection]
        doc = FoamApp.ActiveDocument
        solids = enclosure_custom_solids(doc.Objects if doc is not None else (), around)
        from .options_host import OptionField, show_options

        sources = ("Bounds", "Existing solid") if solids else ("Bounds",)
        fields = (
            OptionField("source", "Source", "choice", "Bounds", sources,
                        help="Bounds: six wall coordinates. Existing solid: a copy of a solid you "
                             "modelled (offered only when the document has one besides the model)."),
            *(OptionField(name, label, default=seed[name], axis=axis)
              for name, label, axis in ENCLOSURE_CUSTOM_WALLS),
            OptionField("solid", "Solid", "choice", solids[0] if solids else "", tuple(solids), remember=False),
        ) + _enclosure_name_fields()

        def run(values, dispatcher):
            return dispatcher(self.operation_id, around=around, **enclosure_custom_params(values))

        dock = show_options(
            "Enclosure", "Custom Enclosure", fields,
            lambda values: run(values, invoke),
            preview=lambda values: run(values, preview),
            instructions=tr("Give the six walls, or choose a solid you already modelled. "
                         "The model must lie inside it. Defaults are the model's box grown by one model length."),
            prompt=tr("Give the six walls or choose a solid; the model must lie inside."),
        )
        _wall_name_with_the_cut(dock)
        if dock is not None and "solid" in dock._foamcad_fields:
            source_choice = dock._foamcad_fields["source"][0]

            def update_source(*_):
                bounds = source_choice.currentText() == "Bounds"
                for name, _label, _axis in ENCLOSURE_CUSTOM_WALLS:
                    dock._foamcad_show_field(name, bounds)
                dock._foamcad_show_field("solid", not bounds)

            source_choice.currentIndexChanged.connect(update_source)
            update_source()


#: GUI command name -> class, merged into the curated set by
#: `commands.discover_family_commands`.
COMMANDS: dict[str, type] = {
    "FoamCAD_ValidatePackage": ValidatePackage,
    "FoamCAD_GenerateExact": GenerateExact,
    "FoamCAD_GenerateTessellation": GenerateTessellation,
    "FoamCAD_GenerateManifest": GenerateManifest,
    "FoamCAD_PublishPackage": PublishPackage,
    "FoamCAD_PublishToFoamMesh": PublishToFoamMesh,
    "FoamCAD_PublishPanel": PublishPanel,
    "FoamCAD_EnclosureCylinder": EnclosureCylinder,
    "FoamCAD_EnclosureSphere": EnclosureSphere,
    "FoamCAD_EnclosureCustom": EnclosureCustom,
}


#: The Validate and Publish workspace toolbar (5.6), in the order the work is
#: done: ask the gate, then export the package.
#:
#: Validate comes first and Publish sits next to it because 5.6's purpose is
#: "prove that the geometry is ready", not "export it". The three generators
#: follow rather than lead: they are single files, and a user who reaches for
#: them expecting a package should have passed the package button first.
PUBLISH_TOOLBAR = (
    "FoamCAD_PublishPanel",
    "FoamCAD_ValidatePackage",
    "FoamCAD_PublishPackage",
    "FoamCAD_GenerateExact",
    "FoamCAD_GenerateTessellation",
    "FoamCAD_GenerateManifest",
)

#: The two enclosure shapes belong to the Prepare workspace toolbar (5.3)
#: beside `FoamCAD_EnclosureBox`, which lives in `commands.PREPARE_TOOLBAR`.
#: They are named here so that toolbar can pick them up without this module
#: reaching into another family's tuple.
ENCLOSURE_TOOLBAR = (
    "FoamCAD_EnclosureCylinder",
    "FoamCAD_EnclosureSphere",
    "FoamCAD_EnclosureCustom",
)
