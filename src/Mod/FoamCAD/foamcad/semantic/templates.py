# SPDX-License-Identifier: LGPL-2.1-or-later
"""Naming templates (Master Plan §12.12).

§12.12 gives four templates and no grammar:

    {role}_{component}
    {role}_{component}_{index:02}
    {volume}_{surface_role}
    interface_{side_a}_to_{side_b}

This module is the grammar. It is deliberately *not* `str.format`, although the
syntax is a subset of it, and the reason is worth stating because the shortcut
is tempting:

  * `"{role}_{component}".format(**values)` raises `KeyError: 'role'` when a
    field is missing -- a message that names the field but not the template,
    the subject, or the operation. A bulk rename over 400 faces would report
    the first failure and abandon the other 399.
  * `str.format` accepts attribute and index access (`{a.b}`, `{a[0]}`), which
    means a template read from a project file could reach into the objects the
    renderer was handed. A naming template is untrusted data (§21.1); this
    parser only accepts a field name and a format spec.
  * A template must be *inspectable* before it is rendered. §12.12's bulk
    operations preview their result, and a preview needs to know which fields a
    template requires in order to say "three of these regions have no
    component" before renaming anything.

So: parse once into literals and fields, report every problem with the template
text quoted, and render with an explicit missing-field policy.

Format specs are real. `{index:02}` zero-pads to two digits, as §12.12's own
example requires, and the numeric specs are delegated to Python's formatter
after an int coercion so `{index:03}`, `{index:d}`, and `{count:>4}` all behave
as an engineer expects. Four textual converters are added -- `upper`, `lower`,
`title`, `snake` -- because "the component name, lower_snake_cased" is what
§12.3's export-name rules need and expressing it any other way means a second
normalization path that can disagree with `names.normalize`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from .names import FOAM_PROFILE, ExporterProfile, normalize


class TemplateError(ValueError):
    """A template is malformed, or could not be rendered.

    One exception type for both, because to the user they are one problem --
    "this template did not produce a name" -- and the message says which.
    """


#: Field names FoamCAD supplies for the §12.12 templates and their relatives.
#: Advisory, not a whitelist: a caller may supply any field, and a template may
#: use any field the caller supplies. Used to spell-check a template against the
#: values it is about to be rendered with, so `{compnent}` is a message rather
#: than an empty name.
KNOWN_FIELDS: frozenset[str] = frozenset(
    {
        "role",  # §12.1 semantic role: inlet, outlet, wall
        "component",  # source component or assembly occurrence
        "index",  # sequential number (§12.12: number sequentially)
        "volume",  # owning volume region
        "surface_role",  # the surface's role within that volume
        "side_a",  # §12.6 interface pairing
        "side_b",
        "body",  # parent body
        "layer",  # imported layer
        "label",  # imported label
        "name",  # the current display name
        "export",  # the current export name
        "direction",  # +x, -z: derived from the surface normal
        "count",  # size of the group being named
        "component_index",  # disconnected-component number
    }
)

#: `{index:02}` in §12.12 means "zero-padded to two digits". Python's own
#: formatter reads a bare `02` as "zero-padded, width two" for ints, which is
#: the same thing -- provided the value is an int, which is what `_apply_spec`
#: guarantees before delegating.
_NUMERIC_SPEC = re.compile(r"^[<>^=+\- ]?0?\d*(?:_|,)?[bdnoxX]?$")

#: Textual converters, applied before any width/alignment handling.
_CONVERTERS = {
    "upper": lambda text: text.upper(),
    "lower": lambda text: text.lower(),
    "title": lambda text: text.title(),
    "snake": lambda text: normalize(text) if text else text,
}

_FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class TemplateField:
    """One `{field}` or `{field:spec}` placeholder."""

    name: str
    spec: str = ""

    def __str__(self) -> str:
        return f"{{{self.name}:{self.spec}}}" if self.spec else f"{{{self.name}}}"


@dataclass(frozen=True)
class NameTemplate:
    """A parsed §12.12 naming template.

    Frozen and pre-parsed: a template is validated once, when the user types
    it, and then rendered hundreds of times without re-examining the syntax.
    """

    source: str
    parts: tuple[Any, ...]  # str literals and TemplateField placeholders

    @classmethod
    def parse(cls, text: str) -> "NameTemplate":
        """Parse template text. Raises TemplateError with the position of the
        problem, because "unmatched brace" without a column is a puzzle."""
        if not isinstance(text, str):
            raise TemplateError(f"a template must be a string, got {type(text).__name__}")

        parts: list[Any] = []
        literal: list[str] = []
        index = 0
        length = len(text)

        while index < length:
            char = text[index]

            if char == "{":
                # `{{` is an escaped brace, per str.format convention.
                if index + 1 < length and text[index + 1] == "{":
                    literal.append("{")
                    index += 2
                    continue
                close = text.find("}", index)
                if close == -1:
                    raise TemplateError(
                        f"template {text!r}: unmatched '{{' at position {index}. "
                        f"Write '{{{{' for a literal brace."
                    )
                body = text[index + 1 : close]
                if literal:
                    parts.append("".join(literal))
                    literal = []
                parts.append(cls._parse_field(body, text, index))
                index = close + 1
                continue

            if char == "}":
                if index + 1 < length and text[index + 1] == "}":
                    literal.append("}")
                    index += 2
                    continue
                raise TemplateError(
                    f"template {text!r}: unmatched '}}' at position {index}. "
                    f"Write '}}}}' for a literal brace."
                )

            literal.append(char)
            index += 1

        if literal:
            parts.append("".join(literal))
        return cls(source=text, parts=tuple(parts))

    @staticmethod
    def _parse_field(body: str, text: str, position: int) -> TemplateField:
        name, _, spec = body.partition(":")
        name = name.strip()
        if not name:
            raise TemplateError(
                f"template {text!r}: empty field name at position {position}. "
                f"Positional fields ('{{}}') are not supported; name the field."
            )
        if not _FIELD_NAME.match(name):
            raise TemplateError(
                f"template {text!r}: {name!r} is not a valid field name. Use "
                f"letters, digits, and underscores, starting with a letter. "
                f"Attribute and index access are not permitted in a template."
            )
        spec = spec.strip()
        if spec and spec not in _CONVERTERS and not _NUMERIC_SPEC.match(spec):
            converters = ", ".join(sorted(_CONVERTERS))
            raise TemplateError(
                f"template {text!r}: unsupported format spec {spec!r} on field "
                f"{name!r}. Use a numeric spec such as '02' or '03d', or one of: "
                f"{converters}."
            )
        return TemplateField(name=name, spec=spec)

    # -- inspection

    @property
    def fields(self) -> tuple[TemplateField, ...]:
        return tuple(p for p in self.parts if isinstance(p, TemplateField))

    @property
    def field_names(self) -> tuple[str, ...]:
        """Field names in first-appearance order, deduplicated."""
        seen: list[str] = []
        for field in self.fields:
            if field.name not in seen:
                seen.append(field.name)
        return tuple(seen)

    @property
    def is_constant(self) -> bool:
        return not self.fields

    def missing_fields(self, values: Mapping[str, Any]) -> tuple[str, ...]:
        """Which required fields the caller cannot supply.

        The half of §12.12's preview requirement that belongs here: a bulk
        rename can report "12 regions have no component" before it renames the
        other 388.
        """
        return tuple(
            name
            for name in self.field_names
            if name not in values or values[name] in (None, "")
        )

    def unknown_fields(self) -> tuple[str, ...]:
        """Fields outside `KNOWN_FIELDS`. Advisory: a caller may add its own."""
        return tuple(n for n in self.field_names if n not in KNOWN_FIELDS)

    # -- rendering

    def render(
        self,
        values: Mapping[str, Any],
        *,
        on_missing: str = "error",
    ) -> str:
        """Render the template.

        `on_missing` is explicit rather than defaulted-to-lenient:

            error  raise TemplateError naming the field and the template
            empty  substitute nothing, then collapse the separator debris
            keep   leave the placeholder in place, for a UI live preview

        "empty" exists because `{role}_{component}` with no component should
        produce `inlet`, not `inlet_`. A trailing separator is not a name a
        user typed, and §12.3 would reject the export name derived from it.
        """
        if on_missing not in ("error", "empty", "keep"):
            raise TemplateError(
                f"on_missing must be 'error', 'empty', or 'keep', got {on_missing!r}"
            )

        out: list[str] = []
        for part in self.parts:
            if isinstance(part, str):
                out.append(part)
                continue

            if part.name not in values or values[part.name] in (None, ""):
                if on_missing == "error":
                    available = ", ".join(sorted(values)) or "none"
                    raise TemplateError(
                        f"template {self.source!r} needs field {part.name!r}, "
                        f"which has no value. Available fields: {available}."
                    )
                out.append(str(part) if on_missing == "keep" else "")
                continue

            out.append(_apply_spec(values[part.name], part, self.source))

        rendered = "".join(out)
        return _tidy(rendered) if on_missing == "empty" else rendered

    def render_export(
        self,
        values: Mapping[str, Any],
        *,
        profile: ExporterProfile = FOAM_PROFILE,
        on_missing: str = "error",
    ) -> str:
        """Render, then normalize to an export name (§12.3).

        Delegates to `names.normalize` rather than post-processing here. §12.3's
        rules -- begin with a letter, lower_snake_case, avoid reserved names,
        deterministic from the display name -- are implemented once, in the
        module that owns them, and a second implementation in the template
        renderer would be a second set of rules to keep in step.
        """
        return normalize(self.render(values, on_missing=on_missing), profile)

    def __str__(self) -> str:
        return self.source

    def to_dict(self) -> dict:
        return {"template": self.source, "fields": list(self.field_names)}


def _apply_spec(value: Any, field: TemplateField, source: str) -> str:
    """Apply one field's format spec, with a message that names the template."""
    spec = field.spec
    if not spec:
        return str(value)

    converter = _CONVERTERS.get(spec)
    if converter is not None:
        try:
            return converter(str(value))
        except ValueError as exc:
            raise TemplateError(
                f"template {source!r}: cannot apply {spec!r} to "
                f"{field.name}={value!r}: {exc}"
            ) from None

    # Numeric spec. Coerce first: "{index:02}" against the *string* "7" would
    # otherwise render as "7" -- Python ignores zero-padding for strings -- and
    # the user would get inlet_7 where §12.12 promised inlet_07. A value that
    # arrived from JSON is a string more often than not, so this is the common
    # path, not the defensive one.
    coerced: Any = value
    numeric = True
    try:
        coerced = int(value)
    except (TypeError, ValueError):
        try:
            coerced = float(value)
        except (TypeError, ValueError):
            numeric = False

    if not numeric:
        # A width/alignment spec is meaningful for text too ("{role:<8}").
        # Padding and integer types are not, and guessing would produce a name
        # that silently differs from the one the template describes.
        if spec.startswith("0") or spec[-1:] in "bdnoxX":
            raise TemplateError(
                f"template {source!r}: field {field.name!r} has format spec "
                f"{spec!r}, which needs a number, but the value is {value!r}."
            )
        coerced = str(value)

    try:
        return format(coerced, spec)
    except ValueError as exc:
        raise TemplateError(
            f"template {source!r}: format spec {spec!r} on field {field.name!r} "
            f"is not valid: {exc}"
        ) from None


def _tidy(text: str) -> str:
    """Collapse the separator debris a missing field leaves behind.

    `{role}_{component}` with no component renders as "inlet_", and
    `interface_{side_a}_to_{side_b}` with no side_b as "interface_rotor_to_".
    Neither is a name; both are the template showing through. Collapsing runs
    of separators and trimming the ends is the minimum that turns the first
    into "inlet" without inventing anything the user did not write.
    """
    text = re.sub(r"[_\-\s]{2,}", "_", text)
    return text.strip("_- \t")


def render_template(
    template: str | NameTemplate,
    values: Mapping[str, Any],
    *,
    on_missing: str = "error",
) -> str:
    """Parse (if needed) and render in one call."""
    parsed = template if isinstance(template, NameTemplate) else NameTemplate.parse(template)
    return parsed.render(values, on_missing=on_missing)


def parse_templates(entries: Mapping[str, str]) -> dict[str, NameTemplate]:
    """Parse a user's template set, reporting *every* bad template.

    §12.11 lets a user configure naming templates. Reporting them one at a
    time means as many round trips as mistakes, so this collects.
    """
    parsed: dict[str, NameTemplate] = {}
    problems: list[str] = []
    for key, text in entries.items():
        try:
            parsed[key] = NameTemplate.parse(text)
        except TemplateError as exc:
            problems.append(f"{key}: {exc}")
    if problems:
        raise TemplateError("; ".join(problems))
    return parsed


#: The four templates §12.12 names, ready to use and covered by the tests.
#: Present as constants so the examples in the Master Plan are executable
#: rather than illustrative -- if the grammar ever stops parsing one of them,
#: a test fails here rather than a user meeting it in a dialog.
ROLE_COMPONENT = "{role}_{component}"
ROLE_COMPONENT_INDEXED = "{role}_{component}_{index:02}"
VOLUME_SURFACE_ROLE = "{volume}_{surface_role}"
INTERFACE_PAIR = "interface_{side_a}_to_{side_b}"

BUILTIN_TEMPLATES: dict[str, str] = {
    "role_component": ROLE_COMPONENT,
    "role_component_indexed": ROLE_COMPONENT_INDEXED,
    "volume_surface_role": VOLUME_SURFACE_ROLE,
    "interface_pair": INTERFACE_PAIR,
}


def builtin_templates() -> dict[str, NameTemplate]:
    return parse_templates(BUILTIN_TEMPLATES)
