# SPDX-License-Identifier: LGPL-2.1-or-later
"""Automatic naming assistance (Master Plan §12.11).

§12.11 lists nine sources a suggestion may draw on -- imported names, source
component, flow direction, enclosure position, surface normal, opening
detection, adjacency to a volume, feature origin, and user naming templates --
and then constrains the whole feature in one sentence:

    Automatic naming is advisory. The UI must show the reason and confidence.

That sentence is the type signature of this module. A suggestion is never a
string; it is a `NameSuggestion` carrying the name, the source it came from,
the reason in words a user can check, and a confidence. There is no function
here that returns a bare name, because a caller holding a bare name cannot show
a reason, and a UI that cannot show a reason cannot satisfy §12.11.

The second constraint is §11.1's: a suggestion never silently replaces a name a
user chose. `NameSuggestion.conflicts_with` records the existing name, and
`applicable()` filters those out by default. Suggesting `inlet` for a face the
user already called `inlet_main_cooling` and applying it silently would be a
boundary condition changed by an autocomplete.

Confidence here is not the §12.15 mapping confidence and the thresholds
deliberately differ. §12.15's 0.95 is the bar for accepting an automatic remap
with no human in the loop; nothing in this module is ever applied without a
human, so its bands express "how strongly should the UI push this" rather than
"is it safe to do this unattended". Reusing `ConfidenceCategory` keeps one
vocabulary in front of the user; reusing the thresholds would have implied a
safety guarantee this module does not make.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Mapping, Sequence

from .names import FOAM_PROFILE, ExporterProfile, normalize
from .reconcile import ConfidenceCategory
from .region import SemanticRole, SurfaceType
from .rules import (
    DirectionMode,
    EntityInfo,
    RuleContext,
    directions_agree,
    natural_key,
)
from .templates import NameTemplate, TemplateError

#: Suggestion confidence bands. Advisory only -- see the module docstring for
#: why these are not §12.15's thresholds.
STRONG = 0.85  # the model told us: an imported name, an explicit flow inlet
LIKELY = 0.60  # a solid inference from one unambiguous signal
PLAUSIBLE = 0.35  # a reasonable default the user will often overrule
WEAK = 0.15  # better than an empty field, and not much better

#: Three suggestions sit deliberately between the bands. Written as literals
#: rather than as arithmetic on the constants above, because "STRONG - 0.05"
#: renders as 0.7999999999999999 in a UI, and a confidence a user cannot read
#: back is a confidence they will stop reading.
OUTLET_CONFIDENCE = 0.80  # an outlet is an inlet seen from behind, minus a hair
GROUND_CONFIDENCE = 0.45  # the floor of a bounding box is usually the ground
TEMPLATE_CONFIDENCE = 0.65  # a project convention beats a FoamCAD default


def categorise(confidence: float) -> ConfidenceCategory:
    """Band a suggestion confidence for display (§12.11)."""
    if confidence >= STRONG:
        return ConfidenceCategory.HIGH
    if confidence >= LIKELY:
        return ConfidenceCategory.MEDIUM
    if confidence > 0:
        return ConfidenceCategory.LOW
    return ConfidenceCategory.NONE


class SuggestionSource(str, Enum):
    """The nine sources §12.11 enumerates, in its order."""

    IMPORTED_NAME = "imported_name"
    SOURCE_COMPONENT = "source_component"
    FLOW_DIRECTION = "flow_direction"
    ENCLOSURE_POSITION = "enclosure_position"
    SURFACE_NORMAL = "surface_normal"
    OPENING_DETECTION = "opening_detection"
    VOLUME_ADJACENCY = "volume_adjacency"
    FEATURE_ORIGIN = "feature_origin"
    USER_TEMPLATE = "user_template"


#: Words that identify a role in an imported label or a feature name. Ordered
#: longest-first at match time so "outlet_return" does not match "let".
_ROLE_WORDS: dict[str, SemanticRole] = {
    "inlet": SemanticRole.INLET,
    "intake": SemanticRole.INLET,
    "supply": SemanticRole.INLET,
    "inflow": SemanticRole.INLET,
    "outlet": SemanticRole.OUTLET,
    "exhaust": SemanticRole.OUTLET,
    "outflow": SemanticRole.OUTLET,
    "return": SemanticRole.OUTLET,
    "wall": SemanticRole.WALL,
    "housing": SemanticRole.WALL,
    "casing": SemanticRole.WALL,
    "symmetry": SemanticRole.SYMMETRY,
    "symm": SemanticRole.SYMMETRY,
    "mirror": SemanticRole.SYMMETRY,
    "farfield": SemanticRole.FARFIELD,
    "far_field": SemanticRole.FARFIELD,
    "freestream": SemanticRole.FARFIELD,
    "ground": SemanticRole.GROUND,
    "floor": SemanticRole.GROUND,
    "interface": SemanticRole.INTERFACE_SIDE,
    "periodic": SemanticRole.PERIODIC_SIDE,
    "baffle": SemanticRole.BAFFLE,
    "porous": SemanticRole.POROUS_JUMP,
}


def role_from_text(text: str) -> SemanticRole | None:
    """Read a §12.1 role out of a label, if one is unambiguously there.

    Returns None rather than guessing `WALL`. §12.11 suggestions are shown with
    a reason, and "because everything unrecognised is a wall" is a reason that
    would train users to ignore the reason field.
    """
    if not text:
        return None
    lowered = re.sub(r"[^a-z0-9]+", "_", text.lower())
    for word in sorted(_ROLE_WORDS, key=len, reverse=True):
        if re.search(rf"(^|_){re.escape(word)}(_|$|\d)", lowered):
            return _ROLE_WORDS[word]
    return None


@dataclass(frozen=True)
class NameSuggestion:
    """One advisory name, with its justification (§12.11).

    `advisory` is a field rather than a comment so that it survives
    serialization into whatever the UI or an agent consumes: a suggestion that
    crossed a process boundary and arrived looking like a decision is exactly
    the failure §12.11's sentence guards against.
    """

    reference: str
    display_name: str
    export_name: str
    source: SuggestionSource
    reason: str
    confidence: float
    role: SemanticRole = SemanticRole.UNCLASSIFIED
    conflicts_with: str = ""
    advisory: bool = True

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(
                f"suggestion confidence must be in [0, 1], got {self.confidence}"
            )

    @property
    def confidence_category(self) -> ConfidenceCategory:
        return categorise(self.confidence)

    @property
    def is_safe_to_apply(self) -> bool:
        """§11.1: does applying this overwrite a name a user chose?"""
        return not self.conflicts_with

    def against(self, existing_name: str) -> "NameSuggestion":
        """This suggestion, aware of the name it would replace."""
        if not existing_name or existing_name == self.display_name:
            return self
        return NameSuggestion(
            reference=self.reference,
            display_name=self.display_name,
            export_name=self.export_name,
            source=self.source,
            reason=self.reason,
            confidence=self.confidence,
            role=self.role,
            conflicts_with=existing_name,
            advisory=self.advisory,
        )

    def to_dict(self) -> dict:
        return {
            "reference": self.reference,
            "display_name": self.display_name,
            "export_name": self.export_name,
            "role": self.role.value,
            "source": self.source.value,
            "reason": self.reason,
            "confidence": round(self.confidence, 4),
            "confidence_category": self.confidence_category.value,
            "advisory": self.advisory,
            "conflicts_with": self.conflicts_with,
            "safe_to_apply": self.is_safe_to_apply,
        }


@dataclass(frozen=True)
class SuggestionContext:
    """What the advisor knows about the model beyond one entity.

    `flow_direction` is the one field with no geometric source: nothing in a
    CAD file says which way the air goes. It comes from the user or from the
    enclosure command that built the domain (§11.1), and when it is absent the
    inlet/outlet suggestions simply do not fire -- rather than being guessed
    from an axis convention that would be wrong half the time.
    """

    flow_direction: tuple[float, float, float] | None = None
    rules: RuleContext = field(default_factory=RuleContext)
    templates: Mapping[str, NameTemplate] = field(default_factory=dict)
    profile: ExporterProfile = FOAM_PROFILE
    angle_tol_deg: float = 5.0  # generous: this is a heuristic, not a gate

    @property
    def model_bounds(self) -> tuple[float, ...] | None:
        return self.rules.model_bounds


class NamingAdvisor:
    """The §12.11 suggestion engine.

    Stateless between calls. Every generator is a separate method returning
    zero or more suggestions, so a source can be tested on its own -- and so
    that a source producing a bad suggestion can be disabled without unpicking
    a chain of `elif`s.
    """

    #: Generators in the order §12.11 lists them. Order does not decide
    #: ranking -- confidence does -- but it makes ties deterministic (§20.5).
    SOURCES: tuple[str, ...] = (
        "_from_imported_name",
        "_from_source_component",
        "_from_flow_direction",
        "_from_enclosure_position",
        "_from_surface_normal",
        "_from_opening",
        "_from_volume_adjacency",
        "_from_feature_origin",
        "_from_user_templates",
    )

    def suggest(
        self,
        entity: EntityInfo,
        context: SuggestionContext | None = None,
        *,
        current_name: str = "",
    ) -> tuple[NameSuggestion, ...]:
        """Every suggestion for one entity, best first.

        Returns all of them rather than the winner: §12.11 requires showing the
        reason, and a user comparing "because the STEP file called it INLET_1"
        against "because it is the upstream face of the enclosure" is making
        exactly the judgement this feature exists to support.
        """
        context = context or SuggestionContext()
        out: list[NameSuggestion] = []
        for name in self.SOURCES:
            generator = getattr(self, name)
            for suggestion in generator(entity, context):
                out.append(suggestion.against(current_name))

        ranked = sorted(
            out,
            key=lambda s: (-s.confidence, _SOURCE_ORDER[s.source], s.display_name),
        )
        return tuple(_deduplicate(ranked))

    def best(
        self,
        entity: EntityInfo,
        context: SuggestionContext | None = None,
        *,
        current_name: str = "",
        minimum_confidence: float = PLAUSIBLE,
    ) -> NameSuggestion | None:
        for suggestion in self.suggest(entity, context, current_name=current_name):
            if suggestion.confidence >= minimum_confidence:
                return suggestion
        return None

    def suggest_all(
        self,
        entities: Iterable[EntityInfo],
        context: SuggestionContext | None = None,
        *,
        current_names: Mapping[str, str] | None = None,
    ) -> dict[str, tuple[NameSuggestion, ...]]:
        """Suggestions for many entities, keyed by reference.

        Two entities may well be suggested the same name -- six faces of a
        housing are all `wall_housing`, and that is the right suggestion for
        each. Uniqueness is §12.3's rule about *export* names at the moment
        they are assigned, and it is enforced there, by
        `bulk.generate_export_names`. Deduplicating here would mean four of the
        six faces got a worse suggestion for no reason.
        """
        entities = list(entities)
        context = context or SuggestionContext()
        current_names = current_names or {}
        return {
            entity.reference: self.suggest(
                entity, context, current_name=current_names.get(entity.reference, "")
            )
            for entity in sorted(entities, key=lambda e: natural_key(e.reference))
        }

    # -- §12.11 sources ---------------------------------------------------

    def _from_imported_name(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: imported names. §8.3 preserved them for exactly this."""
        label = entity.imported_label
        if not label:
            return []
        role = role_from_text(label)
        confidence = STRONG if role is not None else LIKELY
        reason = (
            f"the imported geometry labelled this entity {label!r}"
            if role is None
            else f"the imported label {label!r} names the {role.value} role"
        )
        return [
            self._make(
                entity,
                label,
                SuggestionSource.IMPORTED_NAME,
                reason,
                confidence,
                role or SemanticRole.UNCLASSIFIED,
                context,
            )
        ]

    def _from_source_component(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: source component."""
        component = entity.component or entity.object_name
        if not component:
            return []
        role = role_from_text(component) or SemanticRole.WALL
        return [
            self._make(
                entity,
                f"{role.value}_{component}",
                SuggestionSource.SOURCE_COMPONENT,
                f"the entity belongs to component {component!r}",
                PLAUSIBLE,
                role,
                context,
            )
        ]

    def _from_flow_direction(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: flow direction.

        §12.11's worked example: "the most upstream enclosure face may be
        suggested as `inlet`". Upstream means the face whose outward normal
        opposes the flow -- flow enters through it -- and downstream the
        reverse. Both require the face to be on the corresponding side of the
        model, or every internal face facing the right way would be suggested
        as an inlet.
        """
        flow = context.flow_direction
        if flow is None or entity.normal is None:
            return []
        if entity.surface_type is not SurfaceType.PLANE:
            return []
        if not self._is_on_extreme_along(entity, context, flow):
            return []

        tol = context.angle_tol_deg
        if directions_agree(entity.normal, flow, DirectionMode.OPPOSITE, tol):
            return [
                self._make(
                    entity,
                    "inlet",
                    SuggestionSource.FLOW_DIRECTION,
                    "this is the most upstream face: its outward normal opposes "
                    "the flow direction, so flow enters through it",
                    STRONG,
                    SemanticRole.INLET,
                    context,
                )
            ]
        if directions_agree(entity.normal, flow, DirectionMode.SAME, tol):
            return [
                self._make(
                    entity,
                    "outlet",
                    SuggestionSource.FLOW_DIRECTION,
                    "this is the most downstream face: its outward normal follows "
                    "the flow direction, so flow leaves through it",
                    OUTLET_CONFIDENCE,
                    SemanticRole.OUTLET,
                    context,
                )
            ]
        return []

    def _from_enclosure_position(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: enclosure position (§11.1).

        The outer box of an external CFD domain: its floor is `ground`, its lid
        and remaining sides are `farfield_*`. Fires only for faces on the model
        bounding box, and stays below the flow-direction suggestion, which
        knows more.
        """
        bounds = context.model_bounds
        if bounds is None or entity.normal is None:
            return []
        side = self._bounding_box_side(entity, bounds)
        if side is None:
            return []
        if side == "z_min":
            return [
                self._make(
                    entity,
                    "ground",
                    SuggestionSource.ENCLOSURE_POSITION,
                    "this face is the floor of the model bounding box",
                    GROUND_CONFIDENCE,
                    SemanticRole.GROUND,
                    context,
                )
            ]
        label = {"z_max": "top", "x_min": "front", "x_max": "back"}.get(side, side)
        return [
            self._make(
                entity,
                f"farfield_{label}",
                SuggestionSource.ENCLOSURE_POSITION,
                f"this face lies on the {side} side of the model bounding box",
                PLAUSIBLE,
                SemanticRole.FARFIELD,
                context,
            )
        ]

    def _from_surface_normal(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: surface normal.

        A planar face normal to an axis, sitting on that axis's extreme, is the
        classic symmetry plane -- §12.3's own `symmetry_y`. Weak on purpose:
        the same geometry describes the end cap of a duct just as well, and the
        user is better placed to know which.
        """
        if entity.surface_type is not SurfaceType.PLANE or entity.normal is None:
            return []
        axis = _dominant_axis(entity.normal, context.angle_tol_deg)
        if axis is None:
            return []
        return [
            self._make(
                entity,
                f"symmetry_{axis}",
                SuggestionSource.SURFACE_NORMAL,
                f"the surface normal is parallel to the {axis} axis, which is "
                f"the usual signature of a symmetry plane",
                WEAK,
                SemanticRole.SYMMETRY,
                context,
            )
        ]

    def _from_opening(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: opening detection, and "cap faces may inherit opening names".

        A cap created over an opening carries the opening's name through
        `created_by`, which is how the inheritance §12.11 describes actually
        happens: the cap is a different face from the hole it closed, so the
        name has to travel through lineage rather than through geometry.
        """
        # Falsiness, not `== 0`: both fields are None when nobody measured
        # them, and an unmeasured face is not evidence of an opening. Testing
        # `free_edge_count == 0` would read None as "not zero" and start
        # suggesting opening names for every face of an unextracted model.
        if not entity.is_opening and not entity.free_edge_count:
            return []
        inherited = entity.created_by or entity.imported_label
        if inherited:
            return [
                self._make(
                    entity,
                    inherited,
                    SuggestionSource.OPENING_DETECTION,
                    f"this face caps an opening created by {inherited!r} and may "
                    f"inherit its name",
                    LIKELY,
                    role_from_text(inherited) or SemanticRole.UNCLASSIFIED,
                    context,
                )
            ]
        return [
            self._make(
                entity,
                f"opening_{entity.reference.lower()}",
                SuggestionSource.OPENING_DETECTION,
                "this face was detected as an opening or carries free edges, so "
                "it bounds the fluid domain rather than the solid",
                PLAUSIBLE,
                SemanticRole.UNCLASSIFIED,
                context,
            )
        ]

    def _from_volume_adjacency(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: adjacency to a volume, via §12.12's `{volume}_{surface_role}`."""
        volumes = sorted(entity.adjacent_volumes)
        if len(volumes) != 1:
            # Zero: nothing to say. Two or more: this is an interface, and
            # naming it after one of its volumes would be wrong in a way that
            # publishes (§12.6).
            return []
        volume = volumes[0]
        surface_role = (role_from_text(entity.imported_label or "") or SemanticRole.WALL).value
        return [
            self._make(
                entity,
                f"{volume}_{surface_role}",
                SuggestionSource.VOLUME_ADJACENCY,
                f"this face bounds volume {volume!r}",
                LIKELY,
                SemanticRole.WALL,
                context,
            )
        ]

    def _from_feature_origin(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: feature origin.

        §12.11's example verbatim: faces created by subtracting `fan_blade` may
        be suggested as `wall_fan_blade`. This is rung 3 of the §12.13 ladder
        being read forwards -- lineage as a naming source, not just a remapping
        one.
        """
        feature = entity.created_by
        if not feature or entity.is_opening:
            return []
        role = role_from_text(feature) or SemanticRole.WALL
        name = feature if role_from_text(feature) else f"wall_{feature}"
        operation = entity.created_by_operation
        reason = f"this face was created by feature {feature!r}"
        if operation:
            reason += f" ({operation})"
        return [
            self._make(
                entity,
                name,
                SuggestionSource.FEATURE_ORIGIN,
                reason,
                LIKELY,
                role,
                context,
            )
        ]

    def _from_user_templates(
        self, entity: EntityInfo, context: SuggestionContext
    ) -> list[NameSuggestion]:
        """§12.11: user naming templates.

        A template the user configured beats FoamCAD's own guesses at equal
        evidence, because it encodes a convention the project has already
        agreed. It cannot beat an imported name, which is evidence rather than
        convention.
        """
        if not context.templates:
            return []
        values = {
            "component": entity.component or entity.object_name,
            "body": entity.object_name,
            "layer": entity.layer,
            "label": entity.imported_label,
            "volume": next(iter(sorted(entity.adjacent_volumes)), ""),
            "surface_role": (role_from_text(entity.imported_label or "") or SemanticRole.WALL).value,
            "role": (role_from_text(entity.imported_label or entity.created_by or "") or SemanticRole.WALL).value,
            "name": entity.imported_label,
            "index": _reference_index(entity.reference),
        }
        out = []
        for key, template in sorted(context.templates.items()):
            missing = template.missing_fields(values)
            if missing:
                continue
            try:
                rendered = template.render(values)
            except TemplateError:
                continue
            out.append(
                self._make(
                    entity,
                    rendered,
                    SuggestionSource.USER_TEMPLATE,
                    f"your naming template {key!r} ({template.source}) applies to "
                    f"this entity",
                    TEMPLATE_CONFIDENCE,
                    role_from_text(rendered) or SemanticRole.UNCLASSIFIED,
                    context,
                )
            )
        return out

    # -- helpers ----------------------------------------------------------

    def _make(
        self,
        entity: EntityInfo,
        display_name: str,
        source: SuggestionSource,
        reason: str,
        confidence: float,
        role: SemanticRole,
        context: SuggestionContext,
    ) -> NameSuggestion:
        try:
            export_name = normalize(display_name, context.profile)
        except ValueError:
            # A label with nothing usable in it (a CJK-only STEP label, say) is
            # still a fine display name; it just cannot derive an export name,
            # and §12.3 wants the user to supply one rather than have one
            # invented.
            export_name = ""
        return NameSuggestion(
            reference=entity.reference,
            display_name=display_name,
            export_name=export_name,
            source=source,
            reason=reason,
            confidence=confidence,
            role=role,
        )

    @staticmethod
    def _bounding_box_side(
        entity: EntityInfo, bounds: Sequence[float], tolerance: float = 1e-6
    ) -> str | None:
        """Which side of the model bounding box this face lies on.

        The face's own normal decides which axis to ask about, when it has an
        axis-aligned one. Scanning x, y, z in order instead would name the
        floor of a domain that happens to be flat in y after its y extent,
        which is how a `ground` face ends up suggested as `farfield`.
        """
        order = list(range(3))
        if entity.normal is not None:
            axis = _dominant_axis(entity.normal, 1.0)
            if axis is not None:
                index = "xyz".index(axis)
                order = [index] + [i for i in order if i != index]

        for index in order:
            axis = "xyz"[index]
            value = entity.centroid[index]
            if abs(value - bounds[index]) <= tolerance:
                return f"{axis}_min"
            if abs(value - bounds[index + 3]) <= tolerance:
                return f"{axis}_max"
        return None

    @staticmethod
    def _is_on_extreme_along(
        entity: EntityInfo,
        context: SuggestionContext,
        direction: Sequence[float],
        tolerance: float = 1e-6,
    ) -> bool:
        """Is this face at one end of the model, measured along `direction`?

        Projects the model bounding box onto the flow axis and asks whether the
        face's centroid sits at either extreme. Without this test, "normal
        opposes the flow" would suggest `inlet` for every rearward-facing face
        in the model, including internal ones.
        """
        bounds = context.model_bounds
        if bounds is None:
            return False
        corners = [
            (bounds[0 + i], bounds[1 + j], bounds[2 + k])
            for i in (0, 3)
            for j in (0, 3)
            for k in (0, 3)
        ]
        projections = [
            corner[0] * direction[0] + corner[1] * direction[1] + corner[2] * direction[2]
            for corner in corners
        ]
        value = (
            entity.centroid[0] * direction[0]
            + entity.centroid[1] * direction[1]
            + entity.centroid[2] * direction[2]
        )
        span = max(projections) - min(projections)
        slack = max(tolerance, span * 1e-6)
        return (
            abs(value - min(projections)) <= slack
            or abs(value - max(projections)) <= slack
        )


def applicable(
    suggestions: Iterable[NameSuggestion],
    *,
    minimum_confidence: float = PLAUSIBLE,
    allow_overwrite: bool = False,
) -> tuple[NameSuggestion, ...]:
    """The suggestions a caller may act on (§11.1, §12.11).

    Default policy: nothing that would overwrite an existing name, and nothing
    below the plausible band. `allow_overwrite` exists for the case where the
    user selected the regions and asked for them to be renamed -- an explicit
    instruction, which is a different thing from an automatic pass.
    """
    return tuple(
        s
        for s in suggestions
        if s.confidence >= minimum_confidence
        and (allow_overwrite or s.is_safe_to_apply)
    )


def _deduplicate(
    suggestions: Sequence[NameSuggestion],
) -> list[NameSuggestion]:
    """Keep the highest-confidence suggestion for each proposed name.

    Two sources agreeing on `wall_housing` is corroboration, not two choices,
    and a UI listing it twice makes the user compare a name with itself.
    """
    seen: set[str] = set()
    out = []
    for suggestion in suggestions:
        if suggestion.display_name in seen:
            continue
        seen.add(suggestion.display_name)
        out.append(suggestion)
    return out


#: §12.11's own order, used to break confidence ties deterministically (§20.5).
_SOURCE_ORDER: dict[SuggestionSource, int] = {
    source: index for index, source in enumerate(SuggestionSource)
}


def _dominant_axis(normal: Sequence[float], angle_tol_deg: float) -> str | None:
    """Which axis this normal is parallel to, if any."""
    for index, axis in enumerate("xyz"):
        unit = [0.0, 0.0, 0.0]
        unit[index] = 1.0
        if directions_agree(normal, unit, DirectionMode.EITHER, angle_tol_deg):
            return axis
    return None


def _reference_index(reference: str) -> int:
    digits = re.findall(r"\d+", reference)
    return int(digits[-1]) if digits else 1
