# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bulk naming and templates (Master Plan §12.12).

The nine operations §12.12 requires -- prefix/suffix, find and replace, convert
to lower snake case, number sequentially, generate from component and role,
generate paired interface names, rename by disconnected component, copy
imported names to display names, and generate export names without changing
display names.

Every one of them returns a **plan**, not a mutation. That is the single design
decision this module rests on, and it comes from what a bulk rename is: the one
operation that can re-point four hundred downstream references in a keystroke.
§12.3 requires a warning before an export name in use changes; §11.1 forbids
silently overwriting a name a user chose; §15.2 requires a dry-run mode on
every mutating command. A function that renamed as it went could satisfy none
of those, because by the time it found the twelfth problem it had already
committed the first eleven.

So: each operation computes a `BulkNamingPlan` of `NameProposal`s, the caller
inspects it -- what changed, what was skipped and why, which names collide,
which export names violate §12.3 -- and only then applies it. Preview and
application share the plan, so what the user approved is what runs.

Two rules are enforced here rather than left to callers:

  * **Display and export names move independently.** §12.12 asks for
    "generate export names without changing display names" as its own
    operation, and §17.4 requires that a display rename never disturb a
    downstream mapping. Display operations in this module never touch an
    export name; `generate_export_names` never touches a display name.
  * **Export names go through `names.py`.** Normalization, validation, and
    collision suffixing are §12.3's rules, implemented once in `names.py` and
    reused here. A second normalizer living in the bulk tool would eventually
    disagree with the single-rename path, and the divergence would surface as
    a manifest diff nobody could explain.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from dataclasses import fields as dataclass_fields
from dataclasses import replace
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

from .names import (
    FOAM_PROFILE,
    ExporterProfile,
    NameViolation,
    disambiguate,
    normalize,
    validate_export_name,
)
from .templates import (
    INTERFACE_PAIR,
    ROLE_COMPONENT,
    VOLUME_SURFACE_ROLE,
    NameTemplate,
    TemplateError,
)


class BulkNamingError(ValueError):
    """A bulk operation could not be planned.

    Raised for a caller error -- an unparseable template, a bad regular
    expression, a numbering step of zero. Never raised because a *subject*
    could not be renamed: that is a proposal with a status and a reason, so the
    other 399 subjects still get planned.
    """


class ProposalStatus(str, Enum):
    """What the plan intends to do with one subject."""

    CHANGED = "changed"
    UNCHANGED = "unchanged"
    SKIPPED = "skipped"  # locked, or would overwrite a name a user chose
    BLOCKED = "blocked"  # the proposed name is not acceptable (§12.3)


class NameField(str, Enum):
    """Which of the §12.2 names a proposal touches. Never both at once."""

    DISPLAY = "display_name"
    EXPORT = "export_name"


@dataclass(frozen=True)
class NamingSubject:
    """One renameable thing, flattened for the naming tools.

    Deliberately not a `SemanticRegion`. A bulk rename runs over regions, but
    also over imported bodies that have no region yet (§12.12: "copy imported
    names to display names" happens before regions exist) and over faces in a
    preview. Flattening to the fields the templates need keeps all three on one
    code path, and keeps this module testable without building a region table.

    `key` is the caller's handle -- a `surfreg_...` ID for a region, an object
    name for a body. It is opaque here and passed back on every proposal.
    """

    key: str
    display_name: str = ""
    export_name: str = ""
    imported_name: str = ""
    role: str = ""
    component: str = ""
    volume: str = ""
    surface_role: str = ""
    body: str = ""
    layer: str = ""
    label: str = ""
    component_index: int | None = None
    locked: bool = False
    extras: Mapping[str, Any] = field(default_factory=dict)

    def template_values(self, **extra: Any) -> dict:
        """The field values a §12.12 template may reference."""
        values: dict[str, Any] = {
            "name": self.display_name,
            "export": self.export_name,
            "label": self.label or self.imported_name,
            "imported": self.imported_name,
            "role": self.role,
            "component": self.component,
            "volume": self.volume,
            "surface_role": self.surface_role,
            "body": self.body,
            "layer": self.layer,
        }
        if self.component_index is not None:
            values["component_index"] = self.component_index
        values.update(self.extras)
        values.update(extra)
        return values


@dataclass(frozen=True)
class NameProposal:
    """One intended rename, with its justification.

    Carries `reason` even when nothing changes. "Why is `wall_housing` not in
    the list of things this operation touched?" is the question a user asks of
    a bulk preview, and an entry that says "locked by review" answers it
    without a second command.
    """

    key: str
    name_field: NameField
    before: str
    after: str
    status: ProposalStatus
    reason: str = ""
    violations: tuple[NameViolation, ...] = ()

    @property
    def changed(self) -> bool:
        return self.status is ProposalStatus.CHANGED

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "field": self.name_field.value,
            "from": self.before,
            "to": self.after,
            "status": self.status.value,
            "reason": self.reason,
            "violations": [
                {"code": v.code, "message": v.message, "suggestion": v.suggestion}
                for v in self.violations
            ],
        }


@dataclass(frozen=True)
class BulkNamingPlan:
    """What a bulk operation would do (§12.12, §15.2 dry run).

    Frozen: a plan that could change between preview and application would make
    the preview a decoration. The same object is shown to the user and then
    applied.
    """

    operation: str
    proposals: tuple[NameProposal, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def changed(self) -> tuple[NameProposal, ...]:
        return tuple(p for p in self.proposals if p.status is ProposalStatus.CHANGED)

    @property
    def unchanged(self) -> tuple[NameProposal, ...]:
        return tuple(p for p in self.proposals if p.status is ProposalStatus.UNCHANGED)

    @property
    def skipped(self) -> tuple[NameProposal, ...]:
        return tuple(p for p in self.proposals if p.status is ProposalStatus.SKIPPED)

    @property
    def blocked(self) -> tuple[NameProposal, ...]:
        return tuple(p for p in self.proposals if p.status is ProposalStatus.BLOCKED)

    @property
    def count(self) -> int:
        """How many subjects this plan would actually rename."""
        return len(self.changed)

    @property
    def is_applicable(self) -> bool:
        """§12.16: a plan with a blocked proposal is not applied in part.

        Half a bulk rename is worse than none: the user is left with a naming
        scheme that is neither the old one nor the one they asked for, and no
        record of where the boundary fell.
        """
        return not self.blocked

    def for_key(self, key: str) -> tuple[NameProposal, ...]:
        return tuple(p for p in self.proposals if p.key == key)

    def apply(self, subjects: Iterable[NamingSubject]) -> tuple[NamingSubject, ...]:
        """Return the subjects as this plan would leave them.

        Used by tests and by callers that hold plain subjects. The Facade
        handler applies proposals to `SemanticRegion`s instead, so that locking,
        review state, and semantic impacts are honoured -- but it applies the
        same proposals.
        """
        if not self.is_applicable:
            raise BulkNamingError(
                f"{self.operation}: {len(self.blocked)} proposal(s) are blocked; "
                f"resolve them before applying"
            )
        by_key: dict[str, list[NameProposal]] = {}
        for proposal in self.changed:
            by_key.setdefault(proposal.key, []).append(proposal)

        out = []
        for subject in subjects:
            updates: dict[str, Any] = {}
            for proposal in by_key.get(subject.key, ()):
                field_name = (
                    "display_name"
                    if proposal.name_field is NameField.DISPLAY
                    else "export_name"
                )
                updates[field_name] = proposal.after
            out.append(replace(subject, **updates) if updates else subject)
        return tuple(out)

    def to_dict(self) -> dict:
        return {
            "operation": self.operation,
            "count": self.count,
            "proposals": [p.to_dict() for p in self.proposals],
            "changed": len(self.changed),
            "unchanged": len(self.unchanged),
            "skipped": len(self.skipped),
            "blocked": len(self.blocked),
            "warnings": list(self.warnings),
            "applicable": self.is_applicable,
        }


# ------------------------------------------------------------------ helpers

#: Fields a bulk operation may group by. Derived from the dataclass rather than
#: listed, so adding a subject field cannot leave this behind.
_SUBJECT_FIELDS: frozenset[str] = frozenset(
    f.name for f in dataclass_fields(NamingSubject) if f.name not in ("key", "extras")
)


def _template(value: str | NameTemplate) -> NameTemplate:
    if isinstance(value, NameTemplate):
        return value
    try:
        return NameTemplate.parse(value)
    except TemplateError as exc:
        raise BulkNamingError(str(exc)) from None


def _display_proposal(
    subject: NamingSubject,
    proposed: str,
    *,
    reason: str = "",
    allow_locked: bool = False,
) -> NameProposal:
    """Build a display-name proposal, applying the §12.4 lock and §11.1 rule."""
    before = subject.display_name
    if subject.locked and not allow_locked:
        return NameProposal(
            key=subject.key,
            name_field=NameField.DISPLAY,
            before=before,
            after=before,
            status=ProposalStatus.SKIPPED,
            reason="locked: a reviewed definition is not renamed in bulk (§12.4)",
        )
    if not proposed:
        return NameProposal(
            key=subject.key,
            name_field=NameField.DISPLAY,
            before=before,
            after=before,
            status=ProposalStatus.BLOCKED,
            reason="the operation produced an empty name",
        )
    if proposed == before:
        return NameProposal(
            key=subject.key,
            name_field=NameField.DISPLAY,
            before=before,
            after=before,
            status=ProposalStatus.UNCHANGED,
            reason=reason or "the name is already what this operation would produce",
        )
    return NameProposal(
        key=subject.key,
        name_field=NameField.DISPLAY,
        before=before,
        after=proposed,
        status=ProposalStatus.CHANGED,
        reason=reason,
    )


def _duplicate_warnings(
    proposals: Sequence[NameProposal], subjects: Sequence[NamingSubject]
) -> tuple[str, ...]:
    """Display names need not be unique, but a collision is worth saying.

    §12.3 requires uniqueness of *export* names only. Two regions called
    "Inlet" are legal and occasionally intended; they are also, far more often,
    a bulk rename that collapsed a distinction the user wanted to keep. So this
    warns and does not block.
    """
    final: dict[str, list[str]] = {}
    proposed = {p.key: p.after for p in proposals if p.changed}
    for subject in subjects:
        name = proposed.get(subject.key, subject.display_name)
        if name:
            final.setdefault(name, []).append(subject.key)
    return tuple(
        f"display name {name!r} would be shared by {len(keys)} regions: "
        f"{', '.join(sorted(keys))}"
        for name, keys in sorted(final.items())
        if len(keys) > 1
    )


# --------------------------------------------------------- §12.12 operations


def add_affixes(
    subjects: Iterable[NamingSubject],
    *,
    prefix: str = "",
    suffix: str = "",
) -> BulkNamingPlan:
    """§12.12: prefix or suffix."""
    subjects = list(subjects)
    if not prefix and not suffix:
        raise BulkNamingError("add_affixes needs a prefix, a suffix, or both")

    proposals = [
        _display_proposal(
            subject,
            f"{prefix}{subject.display_name}{suffix}",
            reason=f"prefix {prefix!r}, suffix {suffix!r}",
        )
        for subject in subjects
    ]
    return BulkNamingPlan(
        operation="prefix_suffix",
        proposals=tuple(proposals),
        warnings=_duplicate_warnings(proposals, subjects),
    )


def find_and_replace(
    subjects: Iterable[NamingSubject],
    find: str,
    replacement: str = "",
    *,
    regex: bool = False,
    ignore_case: bool = False,
    count: int = 0,
) -> BulkNamingPlan:
    """§12.12: find and replace.

    A bad regular expression is a `BulkNamingError` before any subject is
    examined, rather than a per-subject failure. It is one mistake, and
    reporting it four hundred times would bury it.
    """
    subjects = list(subjects)
    if not find:
        raise BulkNamingError("find_and_replace needs a non-empty search string")

    if regex:
        try:
            pattern = re.compile(find, re.IGNORECASE if ignore_case else 0)
        except re.error as exc:
            raise BulkNamingError(f"invalid search expression {find!r}: {exc}") from None
    else:
        pattern = re.compile(re.escape(find), re.IGNORECASE if ignore_case else 0)

    # In a literal replacement, a backslash is a backslash. Without escaping,
    # replacing "wall" with "C:\parts\1" would raise "invalid group reference"
    # -- an error about regular expressions, raised at a user who was not using
    # one.
    substitution = replacement if regex else replacement.replace("\\", "\\\\")

    proposals = [
        _display_proposal(
            subject,
            pattern.sub(substitution, subject.display_name, count=count),
            reason=f"replaced {find!r} with {replacement!r}",
        )
        for subject in subjects
    ]
    return BulkNamingPlan(
        operation="find_replace",
        proposals=tuple(proposals),
        warnings=_duplicate_warnings(proposals, subjects),
    )


def to_lower_snake_case(
    subjects: Iterable[NamingSubject],
    *,
    profile: ExporterProfile = FOAM_PROFILE,
) -> BulkNamingPlan:
    """§12.12: convert to lower snake case.

    Uses `names.normalize`, the same function that derives an export name from
    a display name (§12.3). That is the point: after this operation the display
    name and the export name agree, which is what a user asking for
    lower_snake_case display names is usually trying to achieve.
    """
    subjects = list(subjects)
    proposals = []
    for subject in subjects:
        try:
            proposed = normalize(subject.display_name, profile)
        except ValueError as exc:
            proposals.append(
                NameProposal(
                    key=subject.key,
                    name_field=NameField.DISPLAY,
                    before=subject.display_name,
                    after=subject.display_name,
                    status=ProposalStatus.BLOCKED,
                    reason=str(exc),
                )
            )
            continue
        proposals.append(
            _display_proposal(subject, proposed, reason="normalized to lower_snake_case")
        )
    return BulkNamingPlan(
        operation="lower_snake_case",
        proposals=tuple(proposals),
        warnings=_duplicate_warnings(proposals, subjects),
    )


def number_sequentially(
    subjects: Iterable[NamingSubject],
    *,
    template: str | NameTemplate = "{name}_{index:02}",
    start: int = 1,
    step: int = 1,
    group_by: str | None = None,
) -> BulkNamingPlan:
    """§12.12: number sequentially.

    Numbers in the order the subjects are given -- the caller owns the order,
    because "sequential" means the sequence the user is looking at, and this
    module cannot see it. `group_by` restarts the count per role, per component,
    or per any subject attribute, which is what produces `inlet_cooling_01`,
    `inlet_cooling_02` alongside `outlet_return_01`.
    """
    subjects = list(subjects)
    parsed = _template(template)
    if step == 0:
        raise BulkNamingError("number_sequentially needs a non-zero step")
    if group_by is not None and group_by not in _SUBJECT_FIELDS:
        raise BulkNamingError(
            f"cannot group by {group_by!r}; use one of: {', '.join(sorted(_SUBJECT_FIELDS))}"
        )

    counters: dict[Any, int] = {}
    proposals = []
    for subject in subjects:
        bucket = getattr(subject, group_by) if group_by else None
        index = counters.get(bucket, start)
        counters[bucket] = index + step
        try:
            proposed = parsed.render(subject.template_values(index=index))
        except TemplateError as exc:
            proposals.append(_blocked(subject, NameField.DISPLAY, str(exc)))
            continue
        proposals.append(
            _display_proposal(subject, proposed, reason=f"sequential index {index}")
        )
    return BulkNamingPlan(
        operation="number_sequentially",
        proposals=tuple(proposals),
        warnings=_duplicate_warnings(proposals, subjects),
    )


def generate_from_component_and_role(
    subjects: Iterable[NamingSubject],
    *,
    template: str | NameTemplate = ROLE_COMPONENT,
    on_missing: str = "empty",
) -> BulkNamingPlan:
    """§12.12: generate from component and role.

    `on_missing="empty"` by default: a region with a role and no component
    should become `inlet`, not `inlet_` and not a failure. §12.12 lists this as
    a bulk operation over a whole model, where some regions will always lack a
    component, and an operation that refuses the batch because of them is an
    operation nobody can run.
    """
    subjects = list(subjects)
    parsed = _template(template)
    proposals = []
    for subject in subjects:
        values = subject.template_values()
        try:
            proposed = parsed.render(values, on_missing=on_missing)
        except TemplateError as exc:
            proposals.append(_blocked(subject, NameField.DISPLAY, str(exc)))
            continue
        missing = parsed.missing_fields(values)
        reason = f"generated from {parsed.source}"
        if missing:
            reason += f" (no value for: {', '.join(missing)})"
        proposals.append(_display_proposal(subject, proposed, reason=reason))
    return BulkNamingPlan(
        operation="from_component_and_role",
        proposals=tuple(proposals),
        warnings=_duplicate_warnings(proposals, subjects),
    )


def generate_from_volume_and_surface_role(
    subjects: Iterable[NamingSubject],
    *,
    template: str | NameTemplate = VOLUME_SURFACE_ROLE,
    on_missing: str = "empty",
) -> BulkNamingPlan:
    """§12.12's `{volume}_{surface_role}` template, as an operation.

    Same machinery as `generate_from_component_and_role`; named separately
    because the two answer different questions ("which part is this?" versus
    "which fluid volume does this bound?") and a user picking from a menu
    should not have to know they share an implementation.
    """
    plan = generate_from_component_and_role(
        subjects, template=template, on_missing=on_missing
    )
    return replace(plan, operation="from_volume_and_surface_role")


@dataclass(frozen=True)
class InterfacePair:
    """Two sides of one interface (§12.6).

    Both sides are named from one statement, because an interface whose sides
    were named independently is an interface whose sides can disagree -- and a
    mismatched pair is a §12.16 blocking finding at publication time, found
    hours after the rename that caused it.
    """

    key_a: str
    key_b: str
    side_a: str
    side_b: str


def generate_interface_names(
    pairs: Iterable[InterfacePair],
    *,
    template: str | NameTemplate = INTERFACE_PAIR,
    profile: ExporterProfile = FOAM_PROFILE,
    existing_exports: Iterable[str] = (),
) -> BulkNamingPlan:
    """§12.12: generate paired interface names.

    The one operation here that proposes a display *and* an export name. An
    interface name is generated rather than authored -- §12.3's own examples
    are `interface_rotor_to_stator` and `interface_stator_to_rotor` -- so
    deriving both from one template is what keeps the pair symmetric. Every
    other operation in this module keeps the two names strictly apart.

    A pair that is not a pair is skipped with the reason, never named. §12.6
    opens with "an interface must be an explicit object, not merely two
    similarly named faces", and lists Side A and Side B as separate fields with
    separate parent volumes -- so the sides are two, they are distinct, and
    they are not interchangeable. Three statements fail that and each is
    refused here rather than in a caller: an unnamed side, one role given to
    both sides, and one region given both sides of its own interface. The last
    is the one that used to get through, and its result was not an error but
    something worse -- two proposals for the same region, the second silently
    overwriting the first, leaving a region named as the far side of an
    interface with itself.
    """
    parsed = _template(template)
    taken = set(existing_exports)
    proposals: list[NameProposal] = []
    warnings: list[str] = []

    for pair in pairs:
        if not pair.side_a or not pair.side_b:
            warnings.append(
                f"interface {pair.key_a}/{pair.key_b}: both sides need a name; "
                f"got {pair.side_a!r} and {pair.side_b!r}"
            )
            continue
        if pair.side_a == pair.side_b:
            warnings.append(
                f"interface {pair.key_a}/{pair.key_b}: both sides are {pair.side_a!r}; "
                f"an interface joins two different volumes (§12.6)"
            )
            continue
        if pair.key_a == pair.key_b:
            warnings.append(
                f"interface {pair.key_a}/{pair.key_b}: a region cannot be both "
                f"sides of its own interface; §12.6's Side A and Side B are two "
                f"regions with two parent volumes"
            )
            continue

        for key, side_a, side_b in (
            (pair.key_a, pair.side_a, pair.side_b),
            (pair.key_b, pair.side_b, pair.side_a),
        ):
            try:
                display = parsed.render({"side_a": side_a, "side_b": side_b})
            except TemplateError as exc:
                proposals.append(
                    NameProposal(
                        key=key,
                        name_field=NameField.DISPLAY,
                        before="",
                        after="",
                        status=ProposalStatus.BLOCKED,
                        reason=str(exc),
                    )
                )
                continue
            export = disambiguate(normalize(display, profile), taken, profile)
            taken.add(export)
            proposals.append(
                NameProposal(
                    key=key,
                    name_field=NameField.DISPLAY,
                    before="",
                    after=display,
                    status=ProposalStatus.CHANGED,
                    reason=f"interface side {side_a} -> {side_b} (§12.6)",
                )
            )
            proposals.append(
                NameProposal(
                    key=key,
                    name_field=NameField.EXPORT,
                    before="",
                    after=export,
                    status=ProposalStatus.CHANGED,
                    reason="derived from the paired display name (§12.3)",
                    violations=tuple(
                        validate_export_name(
                            export, profile, existing=taken - {export}
                        )
                    ),
                )
            )

    return BulkNamingPlan(
        operation="interface_pairs",
        proposals=tuple(proposals),
        warnings=tuple(warnings),
    )


def rename_by_disconnected_component(
    subjects: Iterable[NamingSubject],
    *,
    template: str | NameTemplate = "{name}_{index:02}",
    start: int = 1,
) -> BulkNamingPlan:
    """§12.12: rename by disconnected component.

    A solid that a Boolean split into three lumps arrives as three subjects
    sharing one name and differing only in `component_index` (§12.5: "split
    disconnected solids into separate volume names"). Subjects whose base name
    is not shared keep it: appending `_01` to the only piece of a body adds a
    number that means nothing.

    Where the source supplies no component index, one is assigned in the order
    given -- the components are disconnected, so any consistent order is as
    good as another, and refusing would leave the user unable to name a split
    result at all.
    """
    subjects = list(subjects)
    parsed = _template(template)

    grouped: dict[str, list[NamingSubject]] = {}
    for subject in subjects:
        grouped.setdefault(subject.display_name, []).append(subject)

    proposals = []
    for subject in subjects:
        siblings = grouped[subject.display_name]
        if len(siblings) < 2:
            proposals.append(
                NameProposal(
                    key=subject.key,
                    name_field=NameField.DISPLAY,
                    before=subject.display_name,
                    after=subject.display_name,
                    status=ProposalStatus.UNCHANGED,
                    reason="only one component carries this name; no number needed",
                )
            )
            continue
        if subject.component_index is not None:
            index = subject.component_index
        else:
            index = siblings.index(subject) + start
        try:
            proposed = parsed.render(subject.template_values(index=index))
        except TemplateError as exc:
            proposals.append(_blocked(subject, NameField.DISPLAY, str(exc)))
            continue
        proposals.append(
            _display_proposal(
                subject,
                proposed,
                reason=f"disconnected component {index} of {len(siblings)}",
            )
        )
    return BulkNamingPlan(
        operation="by_disconnected_component",
        proposals=tuple(proposals),
        warnings=_duplicate_warnings(proposals, subjects),
    )


def copy_imported_names(
    subjects: Iterable[NamingSubject],
    *,
    overwrite: bool = False,
) -> BulkNamingPlan:
    """§12.12: copy imported names to display names (§8.3).

    `overwrite=False` by default, and that default is §11.1: a name a user
    authored is not replaced by one a CAD exporter generated, without the user
    saying so. Subjects that already carry a display name are skipped with a
    reason that says how to proceed, rather than quietly losing the name.
    """
    subjects = list(subjects)
    proposals = []
    for subject in subjects:
        if not subject.imported_name:
            proposals.append(
                NameProposal(
                    key=subject.key,
                    name_field=NameField.DISPLAY,
                    before=subject.display_name,
                    after=subject.display_name,
                    status=ProposalStatus.UNCHANGED,
                    reason="no imported name was preserved for this entity (§8.3)",
                )
            )
            continue
        if subject.display_name and not overwrite and subject.display_name != subject.imported_name:
            proposals.append(
                NameProposal(
                    key=subject.key,
                    name_field=NameField.DISPLAY,
                    before=subject.display_name,
                    after=subject.display_name,
                    status=ProposalStatus.SKIPPED,
                    reason=(
                        f"already named {subject.display_name!r}; pass overwrite to "
                        f"replace it with the imported {subject.imported_name!r} (§11.1)"
                    ),
                )
            )
            continue
        proposals.append(
            _display_proposal(
                subject,
                subject.imported_name,
                reason="copied from the imported name (§8.3)",
            )
        )
    return BulkNamingPlan(
        operation="copy_imported_names",
        proposals=tuple(proposals),
        warnings=_duplicate_warnings(proposals, subjects),
    )


def generate_export_names(
    subjects: Iterable[NamingSubject],
    *,
    profile: ExporterProfile = FOAM_PROFILE,
    reserved: Iterable[str] = (),
    template: str | NameTemplate | None = None,
    overwrite: bool = True,
) -> BulkNamingPlan:
    """§12.12: generate export names without changing display names.

    Every produced name satisfies §12.3: it begins with a letter, uses only
    letters, digits, and underscores, is lower_snake_case, is unique within the
    namespace, and is not reserved by the profile. It gets those properties by
    going through `names.normalize`, `names.disambiguate`, and
    `names.validate_export_name` -- the same three functions the single-region
    rename uses -- rather than by re-deriving the rules here.

    Determinism (§12.3: "produce a deterministic normalized suggestion") holds
    per subject: the same display name always normalizes to the same candidate.
    Collision suffixes depend on the order the subjects are given, which is why
    the suffixing lives in `disambiguate` and not in the normalizer, and why
    the plan records `renumbered` in the reason when it fires.

    Not a single display name is touched. That is the operation's name and its
    guarantee.
    """
    subjects = list(subjects)
    parsed = _template(template) if template is not None else None
    taken = set(reserved)

    # Names we are not regenerating still occupy the namespace.
    for subject in subjects:
        if subject.export_name and not overwrite:
            taken.add(subject.export_name)

    proposals: list[NameProposal] = []
    for subject in subjects:
        before = subject.export_name

        if subject.locked:
            proposals.append(
                NameProposal(
                    key=subject.key,
                    name_field=NameField.EXPORT,
                    before=before,
                    after=before,
                    status=ProposalStatus.SKIPPED,
                    reason="locked: a reviewed export name is not regenerated (§12.4)",
                )
            )
            if before:
                taken.add(before)
            continue

        if before and not overwrite:
            proposals.append(
                NameProposal(
                    key=subject.key,
                    name_field=NameField.EXPORT,
                    before=before,
                    after=before,
                    status=ProposalStatus.UNCHANGED,
                    reason="already has an export name; pass overwrite to regenerate",
                )
            )
            continue

        source = subject.display_name
        if parsed is not None:
            try:
                source = parsed.render(subject.template_values(), on_missing="empty")
            except TemplateError as exc:
                proposals.append(_blocked(subject, NameField.EXPORT, str(exc)))
                continue

        try:
            candidate = normalize(source, profile)
        except ValueError as exc:
            proposals.append(
                NameProposal(
                    key=subject.key,
                    name_field=NameField.EXPORT,
                    before=before,
                    after=before,
                    status=ProposalStatus.BLOCKED,
                    reason=str(exc),
                )
            )
            continue

        # Uniqueness is checked against everything already claimed, but not
        # against this subject's own current name: regenerating `inlet_main`
        # to `inlet_main` must not become `inlet_main_01`.
        namespace = taken - {before} if before else taken
        resolved = disambiguate(candidate, namespace, profile)
        taken.add(resolved)

        violations = tuple(
            validate_export_name(resolved, profile, existing=namespace - {resolved})
        )
        reason = f"normalized from display name {source!r} (§12.3)"
        if resolved != candidate:
            reason += f"; {candidate!r} was taken, disambiguated to {resolved!r}"

        if violations:
            proposals.append(
                NameProposal(
                    key=subject.key,
                    name_field=NameField.EXPORT,
                    before=before,
                    after=before,
                    status=ProposalStatus.BLOCKED,
                    reason="the generated name violates the export profile",
                    violations=violations,
                )
            )
            continue

        status = (
            ProposalStatus.UNCHANGED if resolved == before else ProposalStatus.CHANGED
        )
        proposals.append(
            NameProposal(
                key=subject.key,
                name_field=NameField.EXPORT,
                before=before,
                after=resolved,
                status=status,
                reason=reason,
            )
        )

    warnings = []
    published = [p for p in proposals if p.changed and p.before]
    if published:
        warnings.append(
            f"{len(published)} export name(s) change. §12.3: anything already "
            f"consuming the old name -- a mesh mapping, a solver case -- "
            f"refers to a name that will no longer exist. Region IDs are unchanged."
        )
    return BulkNamingPlan(
        operation="generate_export_names",
        proposals=tuple(proposals),
        warnings=tuple(warnings),
    )


def apply_template(
    subjects: Iterable[NamingSubject],
    template: str | NameTemplate,
    *,
    on_missing: str = "empty",
    extra: Mapping[str, Any] | None = None,
) -> BulkNamingPlan:
    """Rename display names from any §12.12 template.

    The general case the four named generators specialize. Exposed because
    §12.11 lets a user define their own templates, and a template the user
    wrote needs the same preview, locking, and duplicate reporting as one
    FoamCAD shipped.
    """
    subjects = list(subjects)
    parsed = _template(template)
    proposals = []
    for subject in subjects:
        values = subject.template_values(**(dict(extra) if extra else {}))
        try:
            proposed = parsed.render(values, on_missing=on_missing)
        except TemplateError as exc:
            proposals.append(_blocked(subject, NameField.DISPLAY, str(exc)))
            continue
        proposals.append(
            _display_proposal(subject, proposed, reason=f"template {parsed.source}")
        )
    return BulkNamingPlan(
        operation="apply_template",
        proposals=tuple(proposals),
        warnings=_duplicate_warnings(proposals, subjects),
    )


def _blocked(subject: NamingSubject, name_field: NameField, reason: str) -> NameProposal:
    before = (
        subject.display_name
        if name_field is NameField.DISPLAY
        else subject.export_name
    )
    return NameProposal(
        key=subject.key,
        name_field=name_field,
        before=before,
        after=before,
        status=ProposalStatus.BLOCKED,
        reason=reason,
    )


#: Operation name -> planner, for the Facade handler and any UI that offers
#: §12.12's list. Keyed by the wire name so a command parameter maps straight
#: through without a chain of ifs that can fall out of step with this module.
BULK_OPERATIONS: dict[str, Any] = {
    "prefix_suffix": add_affixes,
    "find_replace": find_and_replace,
    "lower_snake_case": to_lower_snake_case,
    "number_sequentially": number_sequentially,
    "from_component_and_role": generate_from_component_and_role,
    "from_volume_and_surface_role": generate_from_volume_and_surface_role,
    "interface_pairs": generate_interface_names,
    "by_disconnected_component": rename_by_disconnected_component,
    "copy_imported_names": copy_imported_names,
    "generate_export_names": generate_export_names,
    "apply_template": apply_template,
}
