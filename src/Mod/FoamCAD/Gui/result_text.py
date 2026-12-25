# SPDX-License-Identifier: LGPL-2.1-or-later
"""Readable one-line results for analysis operations (TD-L5-010, TD-L4-008).

Pure: no FoamCAD or Qt import, so it is unit-tested in plain CPython. It
restates numbers an operation artifact already carries; it never computes one.
"""

from __future__ import annotations

import re
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
try:
    from . import kernel_texts
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import kernel_texts  # type: ignore[no-redef]
try:  # BUG-3650: Inspect reads volumes, areas and masses in the unit system the status chip shows
    from . import measure_zone
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import measure_zone  # type: ignore[no-redef]

#: BUG-2459: a region's role is a SemanticRole code ("unassigned face" for a face in no region). Rows,
#: comparisons, facade requests (role=), MCP and export-name templates ({role}_...) keep the code;
#: where a role is drawn it is role_text(code). An unknown code is drawn as it is.
ROLE_WORDS = {
    "wall": "wall", "inlet": "inlet", "outlet": "outlet", "symmetry": "symmetry", "farfield": "farfield",
    "ground": "ground", "interface_side": "interface_side", "periodic_side": "periodic_side",
    "baffle": "baffle", "thin_wall": "thin_wall", "porous_jump": "porous_jump", "fan_disk": "fan_disk",
    "external_boundary": "external_boundary", "fluid_volume": "fluid_volume", "solid_volume": "solid_volume",
    "rotating_volume": "rotating_volume", "stationary_volume": "stationary_volume",
    "porous_volume": "porous_volume", "refinement_volume": "refinement_volume", "enclosure": "enclosure",
    "overset_volume": "overset_volume", "auxiliary_volume": "auxiliary_volume",
    "exclusion_volume": "exclusion_volume", "analysis_group": "analysis_group",
    "unclassified": "unclassified", "unassigned face": "unassigned face",
}


def role_text(role) -> str:
    """A region role as drawn: the translated word of a known code, any other value as it is."""
    return tr(ROLE_WORDS[role]) if role in ROLE_WORDS else str(role)


#: Artifact kinds produced by read-only analyses. A result that carries only
#: these, and created/modified/deleted nothing, is reported as an analysis
#: rather than as "committed".
ANALYSIS_KINDS = frozenset({
    "measurement", "interference_report", "clearance_report",
    "wall_thickness_report", "curvature_report", "diagnosis",
    "curvature", "draft", "deviation",
})


def humanize(command_id) -> str:
    """``CAD.WALL_THICKNESS`` -> ``Wall thickness``; ``DIRECT.PULL.PLANAR`` -> ``Pull planar``, in the interface
    language (BUG-5007; ``i18n_extract`` collects the name of every operation)."""
    parts = str(command_id or "").split(".")
    tail = " ".join(parts[1:] if len(parts) > 1 else parts)
    return tr(tail.replace("_", " ").capitalize()) or str(command_id or "")


#: Facade operation families. A leading ``PREP.ANALYZE:`` names an operation
#: and becomes its words; any other dotted code (``GEOM.NO_SOLID:``) is a
#: finding id, kept in the details and dropped from the one-line wording.
OPERATION_FAMILIES = frozenset({
    "CAD", "CFD", "DIRECT", "DOC", "PARAM", "PREP", "PUB", "QUERY", "SEM",
})

_CODE_PREFIX = re.compile(r"^([A-Z][A-Z0-9_]*(?:\.[A-Z0-9_]+)+):\s*")
_OPERATION_ID = re.compile(
    r"\b(?:%s)(?:\.[A-Z0-9_]+)+\b" % "|".join(sorted(OPERATION_FAMILIES)))


#: BUG-2459: fixed facade / worker texts the panel shows, translated where shown; the facade keeps them English.
#: ``{whole-text pattern: wording}``; the pattern's named groups fill the wording's fields.
_FACADE_TEXTS = {
    r"Preview — model unchanged": "Preview — model unchanged",
    r"No visible geometry was produced by this preview\.": "No visible geometry was produced by this preview.",
    r"cancelled before it started": "cancelled before it started",
    # F-19-1: foamcad/addons.py, which the wordings of kernel_texts do not cover
    r"the chosen folder is the installed add-on itself; choose a copy outside the Mod folder":
        "the chosen folder is the installed add-on itself; choose a copy outside the Mod folder",
    r"cannot replace the add-on: (?P<error>.*)\. Its folder could not be put back; it is (?P<path>.*)":
        "cannot replace the add-on: {error}. Its folder could not be put back; it is {path}",
    r"cancelled while running": "cancelled while running",
    r"replaced by a newer edit of the same parameter": "replaced by a newer edit of the same parameter",
    r"the worker replica could not be brought in step": "the worker replica could not be brought in step",
    r"the model kept changing under (?P<command>\S+): (?P<error>.*)":
        "the model kept changing under {command}: {error}",
    (r"(?P<label>.+)'s tolerances were repaired: max (?P<before>\S+) mm -> (?P<after>\S+) mm, "
     r"volume change (?P<volume>\S+) \(relative\), (?P<count>\d+) vertex\(es\) moved onto their edges"):
        ("{label}'s tolerances were repaired: max {before} mm -> {after} mm, volume change {volume} (relative), "
         "{count} vertex(es) moved onto their edges"),
    # BUG-4283: was "carries a .. mm tolerance it inherited; ... recompute it on a build with the refine fix"
    (r"(?P<label>.+) already had a (?P<tolerance>\S+) mm edge tolerance \(looser than its shape needs\) from an "
     r"earlier step; this step kept it as it was"):
        ("{label} already had a {tolerance} mm edge tolerance (looser than its shape needs) from an earlier step; "
         "this step kept it as it was"),
    # BUG-2480: a Revolve profile that crosses its axis (handlers.revolve_crossing_text)
    (r"the profile (?P<profile>.+) crosses its revolve axis \(the (?P<axis>[XYZ]) axis through (?P<base>\(.*?\)) "
     r"mm\) from (?P<start>\(.*?\)) to (?P<end>\(.*?\)) mm\. A revolved profile must lie on one side of its axis "
     r"\(it may touch it\): move the axis \(axis_base\) or the profile"):
        ("the profile {profile} crosses its revolve axis (the {axis} axis through {base} mm) from {start} to {end} "
         "mm. A revolved profile must lie on one side of its axis (it may touch it): move the axis (axis_base) or "
         "the profile"),
    (r"the profile (?P<profile>.+) crosses its revolve axis \(the axis along (?P<direction>\(.*?\)) through "
     r"(?P<base>\(.*?\)) mm\) from (?P<start>\(.*?\)) to (?P<end>\(.*?\)) mm\. A revolved profile must lie on one "
     r"side of its axis \(it may touch it\): move the axis \(axis_base\) or the profile"):
        ("the profile {profile} crosses its revolve axis (the axis along {direction} through {base} mm) from "
         "{start} to {end} mm. A revolved profile must lie on one side of its axis (it may touch it): move the "
         "axis (axis_base) or the profile"),
    # BUG-2761: the agent wording of a missing option, a profile that is a solid and a full round, said for the form
    r"[A-Z][A-Z0-9_]*(?:\.[A-Z0-9_]+)+ needs (?P<what>.+?)(?:; got .+?)?; given: \[[^\]]*\]":
        "fill in {what} first",
    r"[A-Z][A-Z0-9_]*(?:\.[A-Z0-9_]+)+ requires parameter\(s\) \[(?P<missing>[^\]]*)\]; given: \[[^\]]*\].*":
        "fill in {missing} first",
    (r"profile (?P<profile>'[^']*') is a \S+, not a sketch, so it cannot go into a PartDesign Body\. To work on a "
     r"face of that solid, draw a sketch on the face .*"):
        ("{profile} is a solid, not a sketch: draw a sketch on the face (New Sketch) and use that sketch, or Pull "
         "the face itself"),
    (r"profile (?P<profile>'[^']*') is a \S+, not a sketch, so it cannot go into a PartDesign Body\. Pass a sketch "
     r"as profile= .*"):
        "{profile} is not a sketch: select a sketch (New Sketch draws one)",
    # BUG-4976: an edited, repaired or flipped joint that would not hold
    (r"(?P<joint>.+) cannot hold together with (?P<others>.+) this way; suppress or remove that relation, or change "
     r"what you asked for"):
        ("{joint} cannot hold together with {others} this way; suppress or remove that relation, or change what you "
         "asked for"),
    (r"(?P<joint>.+) cannot hold together with (?P<others>.+) this way; suppress or remove one of them, or change "
     r"what you asked for"):
        ("{joint} cannot hold together with {others} this way; suppress or remove one of them, or change what you "
         "asked for"),
    (r"(?P<joint>.+) cannot be held this way: its parts are fixed, or held by other relations\. Suppress or remove "
     r"one of those, or change what you asked for"):
        ("{joint} cannot be held this way: its parts are fixed, or held by other relations. Suppress or remove one of "
         "those, or change what you asked for"),
    (r"(?P<joint>.+) joins parts that nothing fixes, so the solver leaves them where they are\. Fix one component "
     r"first"):
        "{joint} joins parts that nothing fixes, so the solver leaves them where they are. Fix one component first",
    (r"(?P<joint>.+) stands at (?P<value>\S+) (?P<unit>mm|deg), outside its limit of (?P<limit>\S+) (?:mm|deg), and "
     r"its parts cannot move there\. Give another limit, or suppress the relation that holds them"):
        ("{joint} stands at {value} {unit}, outside its limit of {limit} {unit}, and its parts cannot move there. Give "
         "another limit, or suppress the relation that holds them"),
    (r"Flip cannot turn (?P<first>.+) or (?P<second>.+): both are already held by other relations\. Clear Flip, or "
     r"suppress the relation that holds one of them first"):
        ("Flip cannot turn {first} or {second}: both are already held by other relations. Clear Flip, or suppress the "
         "relation that holds one of them first"),
    # BUG-4991: a new joint in an assembly that did not solve before
    (r"(?P<joint>.+) cannot be held, because (?P<others>.+) did not hold before and the assembly does not solve\. "
     r"Suppress or remove what does not hold first"):
        ("{joint} cannot be held, because {others} did not hold before and the assembly does not solve. Suppress or "
         "remove what does not hold first"),
    # BUG-4991: a Gears or Belt joint without its radii
    r"(?P<joint>.+) needs two radii, and the assembly does not solve without them\. Give both":
        "{joint} needs two radii, and the assembly does not solve without them. Give both",
    # BUG-4993: a component, a configuration or a rigid sub-assembly switched joints on that do not hold
    (r"the change is made, but (?P<joint>.+) cannot hold together with (?P<others>.+); suppress or remove one of "
     r"them"):
        "the change is made, but {joint} cannot hold together with {others}; suppress or remove one of them",
    (r"the change is made, but (?P<joint>.+) cannot hold: nothing fixes the parts\. Fix one component first"):
        "the change is made, but {joint} cannot hold: nothing fixes the parts. Fix one component first",
    (r"the change is made, but (?P<joint>.+) cannot hold: the parts are fixed, or held by other relations\. "
     r"Suppress or remove one of those"):
        ("the change is made, but {joint} cannot hold: the parts are fixed, or held by other relations. Suppress or "
         "remove one of those"),
    # BUG-5005: a motion that something stands against
    (r"nothing fixes the parts of the driven joint, so nothing would move\. Fix one component first"):
        "nothing fixes the parts of the driven joint, so nothing would move. Fix one component first",
    (r"the motion cannot run, because it breaks (?P<joints>.+)\. Suppress what stands against it, or drive another "
     r"joint"):
        ("the motion cannot run, because it breaks {joints}. Suppress what stands against it, or drive another joint"),
    # BUG-5008: a deleted part takes its groundings and joints along
    r"also deleted the groundings and joints of what was deleted: (?P<joints>.+)":
        "also deleted the groundings and joints of what was deleted: {joints}",
    # BUG-4978: Tangent of two curved faces
    (r"(?P<first>.+) and (?P<second>.+) stand on one axis and both are fixed, so neither can move to where they touch\. "
     r"Unfix one of them, or use Concentric"):
        ("{first} and {second} stand on one axis and both are fixed, so neither can move to where they touch. Unfix one "
         "of them, or use Concentric"),
    (r"(?P<first>.+) and (?P<second>.+) stand on one axis and both are fixed, so neither can move to where they touch\. "
     r"Unfix one of them"):
        ("{first} and {second} stand on one axis and both are fixed, so neither can move to where they touch. Unfix one "
         "of them"),
    r"face (?P<face>\d+) has (?P<count>\d+) neighbouring faces; name the two it rounds between as sides=\[a, b\]":
        "face {face} has {count} neighbouring faces: pick the two side faces it rounds between",
    # BUG-5007: why a typed value or a formula is refused (foamcad.param.formula)
    r"a formula cannot be empty": "a formula cannot be empty",
    r"formula exceeds (?P<count>\d+) characters": "formula exceeds {count} characters",
    r"(?P<text>'.*'|\".*\") is not a valid expression: (?P<word>.*)": "{text} is not a valid expression: {word}",
    r"(?P<kind>\w+) is not allowed in a formula\. Formulas are arithmetic over parameters, not Python\.":
        "{kind} is not allowed in a formula. Formulas are arithmetic over parameters, not Python.",
    r"only numbers are allowed as literals, got (?P<kind>\w+)": "only numbers are allowed as literals, got {kind}",
    r"only named functions may be called": "only named functions may be called",
    r"unknown function (?P<name>'.*'); allowed: (?P<names>\[.*\])": "unknown function {name}; allowed: {names}",
    r"keyword arguments are not allowed in a formula": "keyword arguments are not allowed in a formula",
    r"unknown unit (?P<name>'.*')": "unknown unit {name}",
    (r"exponent (?P<value>\S+) exceeds (?P<limit>\d+)\. Python integers are unbounded, so a large power is a hang, not a "
     r"big number\."): (
         "exponent {value} exceeds {limit}. Python integers are unbounded, so a large power is a hang, not a big "
         "number."),
    r"(?P<text>'.*'|\".*\") refers to (?P<names>\[.*\]), which is not defined":
        "{text} refers to {names}, which is not defined",
    r"(?P<text>'.*'|\".*\") refers to (?P<names>\[.*\]), which are not defined":
        "{text} refers to {names}, which are not defined",
    r"(?P<text>'.*'|\".*\") divides by zero": "{text} divides by zero",
    r"(?P<text>'.*'|\".*\") could not be evaluated: (?P<word>.*)": "{text} could not be evaluated: {word}",
    r"(?P<text>'.*'|\".*\"): cannot add (?P<word_left>\S+) and (?P<word_right>[^\s(]+)":
        "{text}: cannot add {word_left} and {word_right}",
    (r"(?P<text>'.*'|\".*\"): cannot add (?P<word_left>\S+) and (?P<word_right>[^\s(]+) \(write the unit on a bare "
     r"number, e\.g\. '10 mm'\)"):
        "{text}: cannot add {word_left} and {word_right} (write the unit on a bare number, e.g. '10 mm')",
    r"(?P<text>'.*'|\".*\"): cannot (?P<word_verb>[a-z0-9 ]+?) (?P<word_left>\S+) and (?P<word_right>[^\s(]+)":
        "{text}: cannot {word_verb} {word_left} and {word_right}",
    (r"(?P<text>'.*'|\".*\"): cannot (?P<word_verb>[a-z0-9 ]+?) (?P<word_left>\S+) and (?P<word_right>[^\s(]+) \(write "
     r"the unit on a bare number, e\.g\. '10 mm'\)"):
        "{text}: cannot {word_verb} {word_left} and {word_right} (write the unit on a bare number, e.g. '10 mm')",
    r"(?P<text>'.*'|\".*\"): an exponent must be dimensionless, not (?P<word>\S+)":
        "{text}: an exponent must be dimensionless, not {word}",
    r"(?P<text>'.*'|\".*\"): a (?P<word>\S+) can only be raised to a whole-number literal power":
        "{text}: a {word} can only be raised to a whole-number literal power",
    r"(?P<text>'.*'|\".*\"): exponent (?P<value>\S+) exceeds (?P<limit>\d+)":
        "{text}: exponent {value} exceeds {limit}",
    r"(?P<text>'.*'|\".*\"): a negative base cannot take a fractional power":
        "{text}: a negative base cannot take a fractional power",
    r"(?P<text>'.*'|\".*\"): sqrt of (?P<word>\S+) has no whole dimension":
        "{text}: sqrt of {word} has no whole dimension",
    r"(?P<text>'.*'|\".*\"): (?P<name>\w+)\(\) takes (?P<count>\d+\.\.\d+) arguments, got (?P<given>\d+)":
        "{text}: {name}() takes {count} arguments, got {given}",
    r"(?P<text>'.*'|\".*\"): (?P<name>\w+)\(\) takes an angle, not (?P<word>\S+)":
        "{text}: {name}() takes an angle, not {word}",
    r"(?P<text>'.*'|\".*\"): (?P<name>\w+)\(\) takes a dimensionless value, not (?P<word>\S+)":
        "{text}: {name}() takes a dimensionless value, not {word}",
    r"(?P<text>'.*'|\".*\"): (?P<name>\w+)\(\) takes dimensionless values":
        "{text}: {name}() takes dimensionless values",
    r"invalid character '(?P<sign>.)' \((?P<code>U\+\w+)\)": "invalid character '{sign}' ({code})",
    r"closing parenthesis '(?P<sign>.)' does not match opening parenthesis '(?P<open>.)'":
        "closing parenthesis '{sign}' does not match opening parenthesis '{open}'",
    # PLAN-038 F-2-12: the rows of the Relations list (foamcad.direct.relations)
    r"Coaxial: (?P<faces>Face\d+ \([^()]*\)(?:, Face\d+ \([^()]*\))*)": "Coaxial: {faces}",
    (r"Bolt circle: (?P<count>\d+) x (?P<word>hole|boss) r (?P<radius>\S+) equally spaced on pitch diameter "
     r"(?P<pitch>\S+)"): "Bolt circle: {count} x {word} r {radius} equally spaced on pitch diameter {pitch}",
    r"Equal radius: (?P<count>\d+) x r (?P<radius>\S+)": "Equal radius: {count} x r {radius}",
    (r"Concentric: (?P<word_a>bolt circle|(?:bore|outer wall) Face[^:]*) with "
     r"(?P<word_b>bolt circle|(?:bore|outer wall) Face[^:]*)"): "Concentric: {word_a} with {word_b}",
    r"bore (?P<faces>Face\d+(?:, Face\d+)*)": "bore {faces}",
    r"outer wall (?P<faces>Face\d+(?:, Face\d+)*)": "outer wall {faces}",
    r"Symmetric: (?P<a>Face\d+) and (?P<b>Face\d+) \(r (?P<radius>[^\s()]+)\)": "Symmetric: {a} and {b} (r {radius})",
    r"Symmetric planes: (?P<a>Face\d+) and (?P<b>Face\d+)": "Symmetric planes: {a} and {b}",
    r"Tangent: (?P<a>Face\d+) and (?P<b>Face\d+)": "Tangent: {a} and {b}",
    r"Slot: (?P<a>Face\d+) and (?P<b>Face\d+) \(r (?P<radius>\S+), ends (?P<length>\S+) apart\)":
        "Slot: {a} and {b} (r {radius}, ends {length} apart)",
}

#: the ``word`` groups of those rows
_RELATION_WORDS = ("hole", "boss", "bolt circle")

#: Words inside a refused formula's reason (the ``word`` groups above): Python's reason for a text it cannot read, what
#: the formula does with two values, and the kinds of value.
_FORMULA_WORDS = (
    "invalid syntax", "invalid syntax. Perhaps you forgot a comma?", "invalid decimal literal",
    "invalid hexadecimal literal", "invalid syntax. Maybe you meant '==' or ':=' instead of '='?",
    "leading zeros in decimal integer literals are not permitted; use an 0o prefix for octal integers",
    "unterminated string literal (detected at line 1)", "unexpected EOF while parsing",
    "'(' was never closed", "'[' was never closed", "unmatched ')'", "unmatched ']'", "unmatched '}'",
    "expected 'else' after 'if' expression",
    "subtract", "divide", "take the remainder of", "compare", "combine", "choose between", "take atan2 of",
    "scalar", "length", "angle", "area", "volume")


def facade_text(text) -> str:
    """A fixed facade / worker text (``_FACADE_TEXTS``) in the interface language, after any code prefix
    (``CAD.REVOLVE: ...``, which stays); any other text as it is."""
    text = str(text or "")
    prefix = _CODE_PREFIX.match(text)
    head = text[:prefix.end()] if prefix else ""
    for pattern in _FACADE_TEXTS:
        match = re.fullmatch(pattern, text[len(head):], re.DOTALL)
        if match:
            return head + tr(_FACADE_TEXTS[pattern]).format(**{
                name: facade_text(tr(value)) if name.startswith("word") else value
                for name, value in match.groupdict().items()})
    return head + kernel_texts.translated(text[len(head):])  # BUG-5018: every other text of the kernel


def plain_message(text) -> str:
    """Status-bar / header wording for a warning or message (ISSUE-26).

    ``GEOM.NO_SOLID: the shape contains no solids`` -> ``The shape contains no
    solids``; ``PREP.ANALYZE: unknown kind`` -> ``Analyze: unknown kind``. The
    code stays in the Report view, the technical details and Copy JSON.
    """
    text = str(text or "").replace("[FoamCAD]", "").strip()
    match = _CODE_PREFIX.match(text)
    if not match:
        return user_words(facade_text(text))
    code, rest = match.group(1), user_words(facade_text(text[match.end():]), sentence=False)
    if code.split(".")[0] in OPERATION_FAMILIES:
        return "%s: %s" % (humanize(code), rest) if rest else humanize(code)
    return rest[:1].upper() + rest[1:] if rest else humanize(code)


def user_words(text, sentence=True) -> str:
    """PLAN-027 RW: *text* with no operation id, state list, Python error or API parameter
    (``foamcad.facade.messages.user_text``); a text with none of them is returned as it is."""
    from foamcad.facade.messages import leaks, user_text  # noqa: PLC0415

    return user_text(text, sentence=sentence) if leaks(text) else text


def plain_ids(text) -> str:
    """Operation ids inside running text in words (``PREP.ANALYZE findings``)."""
    return _OPERATION_ID.sub(lambda m: humanize(m.group(0)), str(text or ""))


def _num(value, digits=4) -> str:
    text = ("%.*f" % (digits, float(value))).rstrip("0").rstrip(".")
    return "0" if text == "-0" else text  # M7 D-B043-3: a zero rounded from a tiny negative reads 0, not -0


def in_units(template_mm, template, value, dimension, digits=4) -> str:
    """BUG-3650: *value* (mm, mm^2, mm^3 or kg) in the unit system in force, as the status chip and Measure show it.

    ``template_mm`` carries the stored unit (used without an application); ``template`` takes "<number> <unit>".
    """
    convert = measure_zone.UNIT[0]
    if convert is not measure_zone._millimetres:  # noqa: SLF001 - the zone's own "no unit schema" marker
        try:
            shown, unit = convert(float(value), dimension)
            return template % ("%s %s" % (_num(shown, digits), unit))
        except Exception:  # noqa: BLE001 - a schema that cannot convert keeps the stored unit
            pass
    return template_mm % _num(value, digits)


_STORED_UNIT = {"length": "mm", "area": "mm^2", "volume": "mm^3"}  # i18n-ok: unit symbols


def _amounts(values, dimension) -> tuple:
    """F-10-9: *values* (mm, mm^2, mm^3) as numbers in the unit system in force, and the one unit they share."""
    convert, unit = measure_zone.UNIT[0], _STORED_UNIT[dimension]
    shown = [float(v or 0) for v in values]
    if convert is not measure_zone._millimetres:  # noqa: SLF001 - as in in_units
        try:
            largest = max(shown, key=abs, default=0.0)
            size, name = convert(largest or 1.0, dimension)  # the largest picks the unit (mm or m) for all
            factor = size / (largest or 1.0)
            converted, unit = [v * factor for v in shown], name
            return [_num(new) if _num(new) != "0" or _num(old) == "0" else "%.3g" % new
                    for new, old in zip(converted, shown)], unit
        except Exception:  # noqa: BLE001 - a schema that cannot convert keeps the stored unit
            pass
    return [_num(v) for v in shown], unit


def _amount(value, dimension) -> str:
    """One such value with its unit: "1 in"."""
    (number,), unit = _amounts((value,), dimension)
    return "%s %s" % (number, unit)


def _scaled(value, factor, digits=4) -> str:
    """*value* as `_num` writes it; a converted one with five significant figures, so a small one is not 0."""
    return _num(value, digits) if factor == 1.0 else "%.5g" % (float(value) * factor)


def comparison_volumes(volume) -> tuple:
    """Compare Bodies' added, removed and common volume, each with its unit."""
    factor, unit = measure_zone.system_unit("volume", "mm3")
    return tuple("%.5g %s" % (float(volume.get(k) or 0) * factor, unit) for k in ("added", "removed", "common"))


def identical_within(tolerance_mm) -> str:
    """The tolerance of Compare Bodies with its unit."""
    factor, unit = measure_zone.system_unit("length", "mm")
    return "%.4g %s" % (float(tolerance_mm or 0) * factor, unit)


def _kind_payload(artifact):
    if isinstance(artifact, dict):
        return artifact.get("kind"), artifact.get("payload") or {}
    return getattr(artifact, "kind", None), getattr(artifact, "payload", None) or {}


def is_analysis(result) -> bool:
    """Whether *result* is a read-only analysis (no model object touched)."""
    kinds = [_kind_payload(a)[0] for a in getattr(result, "artifacts", ()) or ()]
    if not kinds or not all(kind in ANALYSIS_KINDS for kind in kinds):
        return False
    return not any(getattr(result, name, None) for name in ("created", "modified", "deleted"))


def _measurement(p) -> list:
    lines = []
    if "distance_mm" in p:
        lines.append(tr("Distance %s") % _amount(p["distance_mm"], "length"))
    if "centre_distance_mm" in p:
        lines.append(tr("Centre distance %s") % _amount(p["centre_distance_mm"], "length"))
    if "angle_deg" in p:
        lines.append(tr("Angle %s deg") % _num(p["angle_deg"]))
    elif p.get("angle_note"):
        lines.append(str(p["angle_note"]))
    for key in ("first", "second"):
        item = p.get(key)
        if not isinstance(item, dict):
            continue
        parts = []
        for field, template, dimension in (("area_mm2", tr("area %s"), "area"), ("length_mm", tr("length %s"), "length"),
                                           ("radius_mm", tr("radius %s"), "length")):
            if item.get(field) is not None:
                parts.append(template % _amount(item[field], dimension))
        if parts:
            lines.append("%s: %s" % (item.get("ref") or key, ", ".join(parts)))
    if p.get("volume_mm3") is not None:
        lines.append(in_units(tr("Volume %s mm^3"), tr("Volume %s"), p["volume_mm3"], "volume"))
    if p.get("area_mm2") is not None:
        lines.append(in_units(tr("Area %s mm^2"), tr("Area %s"), p["area_mm2"], "area"))
    box = p.get("bounding_box_mm")
    if isinstance(box, dict) and box.get("min") and box.get("max"):
        size = [float(b) - float(a) for a, b in zip(box["min"], box["max"])]
        numbers, unit = _amounts(size, "length")
        lines.append(tr("Bounding box %s") % ("%s %s" % (" x ".join(numbers), unit)))
    lines.extend(mass_lines(p))
    return lines


#: BUG-3649: below this a density in kg/m3 is more likely a g/cm3 value typed without its unit (water 1, steel
#: 7.85, the densest metals about 22.6 g/cm3).
LIGHT_DENSITY_KG_M3 = 25.0


def mass_lines(p) -> list:
    """Mass and density, when the payload carries them."""
    if not isinstance(p, dict) or p.get("mass_kg") is None:
        return []
    density_text = _num(p.get("density_kg_m3", 0))
    lines = [in_units(tr("Mass %s kg (density %s kg/m^3)") % ("%s", density_text),
                      tr("Mass %s (density %s kg/m^3)") % ("%s", density_text), p["mass_kg"], "mass", 6)]
    density = p.get("density_kg_m3") or 0
    if 0 < density < LIGHT_DENSITY_KG_M3:  # BUG-3649: 7.85 typed bare is 7.85 kg/m3, a mass 1000 times too small
        lines.append(tr("%s kg/m^3 is the density of a light foam: if you meant g/cm3, type the unit "
                        "(e.g. %s g/cm3)") % (_num(density), _num(density)))
    moments = p.get("principal_moments_kg_mm2")
    if moments:
        mass, mass_unit = measure_zone.system_unit("mass", "kg")
        length, length_unit = measure_zone.system_unit("length", "mm")
        lines.append(tr("Principal moments %s") % "%s %s*%s^2" % (  # i18n-ok: unit symbols
            ", ".join(_scaled(m, mass * length ** 2) for m in moments), mass_unit, length_unit))
    return lines


def reason_text(why) -> str:
    """A reason of ``linked_files.REASONS``, as the kernel filled it in, in the window's language (pure)."""
    from foamcad.replica.linked_files import REASONS  # noqa: PLC0415

    for reason in REASONS:
        found = re.fullmatch(re.escape(reason).replace("%s", "(.*)"), why, re.DOTALL)
        if found:
            return tr(reason) % found.groups()
    return why


def _interference(p) -> list:
    pairs = p.get("pairs") or []
    count = int(p.get("interference_count", sum(bool(r.get("interferes")) for r in pairs)))
    lines = [tr("%d of %d pair(s) interfere, %d touch only") % (
        count, len(pairs), int(p.get("contact_count", 0)))]
    for row in pairs:
        if row.get("comparison_failed"):  # BUG-4909: no answer, so not "clear"
            lines.append(tr("%s / %s: the comparison failed (%s)") % (
                row.get("left"), row.get("right"), kernel_texts.translated(tr(str(row["comparison_failed"])))))
        elif row.get("interferes") and row.get("common_volume_mm3", 0) is None:
            lines.append(tr("%s / %s overlap; the shared volume could not be measured") % (
                row.get("left"), row.get("right")))
        elif row.get("interferes"):
            lines.append(tr("%s / %s: common volume %s") % (
                row.get("left"), row.get("right"), _amount(row.get("common_volume_mm3", 0), "volume")))
        elif row.get("contact_only") and row.get("below_threshold"):  # BUG-058: numeric noise, not a clash
            lines.append(tr("%s / %s: contact area %s (overlap %s is below the %s threshold)") % (
                row.get("left"), row.get("right"), _amount(row.get("common_area_mm2", 0), "area"),
                _amount(row.get("common_volume_mm3", 0), "volume"), _amount(row.get("threshold_mm3", 0), "volume")))
        elif row.get("below_threshold"):  # M7 D-B054-5: under Smallest volume, not a contact
            lines.append(tr("%s / %s: small overlap %s, under the %s smallest volume reported") % (
                row.get("left"), row.get("right"), _amount(row.get("common_volume_mm3", 0), "volume"),
                _amount(row.get("threshold_mm3", 0), "volume")))
        elif row.get("contact_only"):
            lines.append(tr("%s / %s: contact area %s") % (
                row.get("left"), row.get("right"), _amount(row.get("common_area_mm2", 0), "area")))
    return lines


def _clearance(p) -> list:
    lines = []
    if p.get("minimum_clearance_mm") is not None:
        lines.append(tr("Minimum clearance %s") % _amount(p["minimum_clearance_mm"], "length"))
    for row in p.get("pairs") or []:
        lines.append("%s / %s: %s" % (row.get("left"), row.get("right"),
                                     _amount(row.get("clearance_mm", 0), "length")))
    return lines


def _wall(p) -> list:
    if p.get("minimum_thickness_mm") is None:
        return [tr("No wall thickness found on %s") % p.get("object", tr("the body"))]
    return [tr("Minimum wall thickness %s on %s (%s)") % (  # M7 D-B046-3: the body, as several can be listed
        _amount(p["minimum_thickness_mm"], "length"), p.get("object", tr("the body")),
        " / ".join(p.get("minimum_pair") or ()))]


def _curvature_report(p) -> list:
    lines = []
    factor, unit = measure_zone.system_unit("length", "mm")
    for row in p.get("faces") or []:
        radius = row.get("analytic_radius_mm")
        if radius is not None:
            lines.append(tr("%s: %s, radius %s") % (
                row.get("face"), row.get("surface_type"), _amount(radius, "length")))
        else:
            k = row.get("principal_curvature_per_mm") or ()
            lines.append("%s: %s, curvature %s /%s" % (
                row.get("face"), row.get("surface_type"), ", ".join(_scaled(v, 1.0 / factor, 6) for v in k), unit))
    return lines


def _diagnosis(p) -> list:
    findings = p.get("findings") or []
    return ["%d finding(s)" % len(findings)] if findings else ["No findings"]


def _quality(kind, p) -> list:
    if kind == "curvature":
        if p.get("min_radius_mm") is None:
            return [tr("Curvature: no curved face sampled")]
        return [tr("Tightest radius %s on %s") % (_amount(p["min_radius_mm"], "length"), p.get("tightest_face"))]
    if kind == "draft":
        return [tr("Draft: %d positive, %d negative, %d insufficient") % tuple(
            len(p.get(k) or ()) for k in ("positive", "negative", "insufficient"))]
    return [tr("Deviation max %s, mean %s, RMS %s") % tuple(
        _amount(p.get(k) or 0, "length") for k in ("max_mm", "mean_mm", "rms_mm"))]


def _relations(payload) -> list:
    """BUG-2972: one line per feature relation, so List Relations answers above the fold."""
    rows = payload.get("relations") or ()
    if not rows:
        return ["No feature relations"]
    lines = ["%d feature relation%s" % (len(rows), "" if len(rows) == 1 else "s")]
    for row in rows:
        state = "holds" if row.get("holds") else "does not hold" + (": %s" % row["why"] if row.get("why") else "")
        lines.append("%s (%s): %s - %s" % (row.get("label") or row.get("relation"), row.get("kind"),
                                           ", ".join(row.get("members") or ()), state))
    return lines


def _assembly(payload) -> list:
    """BUG-4371: Joint diagnostics (CAD.ASSEMBLY.DOF, CAD.ASSEMBLY.JOINT.QUERY) said only "done": its DOF and pose
    words. Other assembly operations have no lines here."""
    operation = payload.get("operation")
    if operation == "joint.query":
        rows = payload.get("relations") or ()
        lines = [tr("%d joint(s)") % len(rows)]
        lines.extend("%s (%s)" % (row.get("name"), row.get("type")) for row in rows)
        return lines
    if operation != "dof":
        return []
    lines = [plain_message(payload["message"])] if payload.get("message") else []
    if payload.get("pose_satisfied"):
        lines.append(tr("The current pose satisfies the joints"))
    elif payload.get("pose_satisfied_after_solve"):
        lines.append(tr("The current pose does not satisfy the joints yet; Solve places the parts"))
    elif "pose_satisfied" in payload:
        lines.append(tr("The current pose does not satisfy the joints"))
    return lines


def _geometry_check(p) -> list:
    """M7 D-B043-1: Check Self-Intersection's verdict, above the fold."""
    return [str(p["summary"])] if p.get("summary") else []


def _tolerance(p) -> list:
    """M7 D-B044-2: Edge Tolerances' figures, above the fold."""
    factor, unit = measure_zone.system_unit("length", "mm")
    lines = [tr("%s: %s - %d edges, largest tolerance %s, largest gap %s (limit %s)") % (
        p.get("target"), tr("passed") if p.get("passed") else tr("over the limit"), int(p.get("edges") or 0),
        *("%.3g %s" % (float(p.get(k) or 0) * factor, unit) for k in ("max_edge_mm", "max_gap_mm", "limit_mm")))]
    over = [(tr("edges over the limit"), p.get("edges_over_limit")), (tr("gaps over the limit"), p.get("edges_gap_over_limit")),
            (tr("open seams over the limit"), p.get("open_gaps_over_limit")), (tr("free edges"), p.get("free_edges"))]
    lines.append(", ".join("%d %s" % (int(n or 0), what) for what, n in over))
    return lines


def _curve_analysis(p) -> list:
    """M7 D-B044-1: Curve Analysis' figures, above the fold."""
    lines = []
    if p.get("min_radius") is not None:
        lines.append(tr("Smallest radius %s on %s") % (
            _amount(p["min_radius"], "length"), _edge_name(p.get("min_radius_edge"))))
    else:
        lines.append(tr("Straight: no radius"))
    lines.append(tr("%d inflection(s)") % int(p.get("inflection_count") or 0))
    joins = p.get("joins") or ()
    if joins:
        lines.append(tr("%d join(s), weakest %s") % (len(joins), p.get("worst_continuity")))
        lines.extend("%s - %s: %s" % (*map(_edge_name, j.get("edges", ("?", "?"))), j.get("continuity"))
                     for j in joins)
    return lines


def _edge_name(edge) -> str:
    """An edge of one target is its index; of several targets (M7 D-B044-8) already 'Object.EdgeN'."""
    return edge if isinstance(edge, str) else "Edge%s" % edge


def _comparison(p) -> list:
    """M7 D-B043-2: Compare Bodies' volumes and face counts, above the fold."""
    if p.get("identical"):
        return [tr("The bodies are identical within %s.") % identical_within(p.get("tolerance_mm"))]
    counts = p.get("status_counts") or {}
    return [tr("%s against %s: added %s (green), removed %s (red), common %s") % (
                p.get("target"), p.get("reference"), *comparison_volumes(p.get("volume") or {})),
            "%s: %s; %s: %s" % (tr("new body faces"), _counts(counts.get("target")),
                                tr("reference faces"), _counts(counts.get("reference")))]


def _counts(counts) -> str:
    return ", ".join("%d %s" % (n, tr(k)) for k, n in sorted((counts or {}).items())) or "-"


_BY_KIND = {
    "part_comparison": _comparison,
    "geometry_check": _geometry_check,
    "surface_tolerance_report": _tolerance,
    "curve_analysis": _curve_analysis,
    "measurement": _measurement,
    "interference_report": _interference,
    "clearance_report": _clearance,
    "wall_thickness_report": _wall,
    "curvature_report": _curvature_report,
    "diagnosis": _diagnosis,
    "feature_relations": _relations,
    "assembly_operation": _assembly,
}


def artifact_lines(artifacts) -> list:
    """Readable lines for every analysis artifact in *artifacts*."""
    lines = []
    for artifact in artifacts or ():
        kind, payload = _kind_payload(artifact)
        if not isinstance(payload, dict):
            continue
        if kind in _BY_KIND:
            lines.extend(_BY_KIND[kind](payload))
        elif kind in ("curvature", "draft", "deviation"):
            lines.extend(_quality(kind, payload))
    return lines


def header_lines(title, payload, summary="") -> list:
    """The Inspect header for an operation payload: title, numbers, summary.

    The numbers sit above the fold, so a Measure or Interference answer does
    not need "Show technical details" (TD-L5-010).
    """
    artifacts = payload.get("artifacts") if isinstance(payload, dict) else ()
    lines = [str(title)] if title else []
    lines.extend(artifact_lines(artifacts))
    if isinstance(payload, dict) and str(payload.get("status")) in ("FAILED", "ROLLED_BACK") and payload.get("message"):
        lines.append(plain_message(payload["message"]))  # M7 D-B046-4: why there is no value, in the panel
    warnings = payload.get("warnings") if isinstance(payload, dict) else ()
    lines.extend(plain_message(w) for w in warnings or ())
    if summary:
        lines.append(plain_ids(summary))
    return lines


def payload_json(title, payload) -> str:
    """Clipboard text for an operation payload shown in Inspect (TD-L5-014)."""
    import json  # noqa: PLC0415

    body = payload if isinstance(payload, dict) else {"result": payload}
    return json.dumps({"title": str(title or ""), **body}, indent=2, sort_keys=True, default=str)


def quality_legend(kind, payload) -> str:
    """The colour key for a Surface Quality display of *payload* (TD-L5-011)."""
    payload = payload or {}
    if kind == "draft":
        return ("Green: positive draft   Red: negative draft   "
                "Yellow: insufficient draft   Grey: not sampled")
    key = "max_curvature" if kind == "curvature" else "max_mm"
    values = [float(row[key]) for row in payload.get("faces") or ()
              if row.get(key) is not None and (kind != "curvature" or row.get("samples"))]
    top = max(values, default=0.0)
    factor, unit = measure_zone.system_unit("length", "mm")
    if kind == "curvature":
        factor, unit = 1.0 / factor, "1/%s" % unit
    label = "curvature" if kind == "curvature" else "deviation"
    return ("Blue: 0 %s   Green: %s %s   Red: %s %s (highest %s)   Grey: not sampled"
            % (unit, _scaled(top / 2.0, factor, 6), unit, _scaled(top, factor, 6), unit, label))


def no_change_line(result) -> str:
    """D20 (BUG-3737/3971): the status-line note of a Move or Pull that changed nothing (its ``no_change``
    artifact) in plain words; "" for any other result."""
    if any(_kind_payload(a)[0] == "no_change" for a in getattr(result, "artifacts", ()) or ()):
        return plain_message(getattr(result, "message", ""))
    return ""


def note_lines(result) -> list:
    """The information lines of a commit, under its report: an artifact payload's ``note`` (M7 D-B041-4: a spline
    an edit converted to poles, said once and not as a warning) and ``hidden_helpers`` (M7 D-B040-8: a Coons
    fill's cubic copies of its boundary edges, so they are not found unexplained)."""
    payloads = [p for p in (_kind_payload(a)[1] for a in getattr(result, "artifacts", ()) or ()) if isinstance(p, dict)]
    lines = [str(p["note"]) for p in payloads if p.get("note")]
    names = [str(n) for p in payloads for n in (p.get("hidden_helpers") or ())]
    if names:
        lines.append(tr("Kept hidden to keep it editable: {names}").format(names=", ".join(names)))
    return lines


def named_operation(result) -> str:
    """The operation a result is named after: its own, or for CAD.BATCH the step the batch is for (M7 D-B051-2:
    Insert part's first placement read "Batch: done")."""
    command_id = getattr(result, "command_id", "") or ""
    if command_id != "CAD.BATCH":
        return command_id
    for artifact in getattr(result, "artifacts", ()) or ():
        payload = getattr(artifact, "payload", None) or {}
        if getattr(artifact, "kind", "") == "batch" and payload.get("steps"):
            from foamcad.facade.dispatch import batch_named_after  # noqa: PLC0415

            return batch_named_after(step.get("operation") for step in payload["steps"])
    return command_id


def report_line(result) -> str:
    """The console/status line for a finished command (replaces "committed")."""
    quiet = no_change_line(result)
    if quiet:
        return quiet
    name = humanize(named_operation(result))
    status = getattr(result, "status", None)
    code = str(getattr(status, "value", status) or "")  # i18n-ok: status code
    if code == "CANCELLED":
        return "%s: %s" % (name, tr("cancelled"))
    if code in NOT_KEPT:
        # BUG-3941/3596 (PLAN-027 RP1): a refusal read "<Name>: done"; it reads as the panel's does (_result_text)
        from foamcad.facade.messages import blend_text, result_user_text, tool_text  # noqa: PLC0415
        message = str(getattr(result, "message", "") or "")
        text = (blend_text(getattr(result, "command_id", ""), message)
                or (user_words(facade_text(message)) if message else "") or result_user_text(result))
        text = facade_text(tool_text(text, getattr(result, "command_id", "") or ""))  # BUG-4171, BUG-5018
        return tr("Not applied: {message}").format(message=text or tr("operation did not commit"))
    if is_analysis(result):
        lines = artifact_lines(getattr(result, "artifacts", ()))
        return "%s: %s" % (name, "; ".join(lines) if lines else tr("done"))
    # BUG-3612/3866/3907: a rebuild that leaves features failing said "Recompute: done" over a stale model.
    failing = [str(n) for a in getattr(result, "artifacts", ()) or () if _kind_payload(a)[0] == "recompute"
               for n in (_kind_payload(a)[1].get("invalid") or ())]
    if failing:
        return tr("%s: done, but %s still fail to rebuild: %s. Repair them (Fix "
                  "Feature, re-pick) or suppress them") % (name, len(failing), ", ".join(failing))
    dof = dof_lines(result)  # BUG-4371
    return "%s: %s" % (name, "; ".join(dof)) if dof else tr("%s: done") % name


def dof_lines(result) -> list:
    """BUG-4371: the DOF and pose words of a Joint diagnostics (CAD.ASSEMBLY.DOF) result; [] for any other."""
    return [line for artifact in getattr(result, "artifacts", ()) or ()
            if _kind_payload(artifact)[0] == "assembly_operation" and _kind_payload(artifact)[1].get("operation") == "dof"
            for line in _assembly(_kind_payload(artifact)[1])]


# BUG-2459: a result status in words, translated; the status codes themselves stay English values.
_STATUS_WORDS = {"REQUESTED": "requested", "VALIDATED": "validated", "PLANNED": "planned",
                 "PREVIEWED": "previewed", "PREVIEW_SKIPPED_BY_POLICY": "preview skipped by policy",
                 "RUNNING": "running", "RECOMPUTING": "recomputing",
                 "SEMANTIC_RECONCILIATION": "semantic reconciliation", "VALIDATING": "validating",
                 "COMMITTED": "committed", "REQUIRES_REVIEW": "requires review",
                 "ROLLED_BACK": "rolled back", "FAILED": "failed", "CANCELLED": "cancelled",
                 "unknown": "unknown"}


# BUG-2459: a worker job outcome (``foamcad.offload.states.JobOutcome``, or ``superseded``) in words.
_OUTCOME_WORDS = {"committed": "committed", "cancelled": "cancelled", "failed": "failed",
                  "crashed": "crashed", "timed_out": "timed out", "stale_revision": "stale revision",
                  "stale_input": "stale input", "document_gone": "document gone",
                  "command_refused": "command refused", "fell_back": "fell back", "computed": "computed",
                  "superseded": "superseded"}


def outcome_word(code) -> str:
    """A worker job outcome in words (``timed_out`` -> ``timed out``), in the interface language."""
    code = str(code or "")
    if code in _OUTCOME_WORDS:
        return tr(_OUTCOME_WORDS[code])
    return code.replace("_", " ")  # i18n-ok: an outcome code with no word, as is


def status_word(result) -> str:
    """A result status in words (``ROLLED_BACK`` -> ``rolled back``)."""
    status = getattr(result, "status", None)
    code = str(getattr(status, "value", status) or "unknown")  # i18n-ok: status code
    if code in _STATUS_WORDS:
        return tr(_STATUS_WORDS[code])
    return code.replace("_", " ").lower()  # i18n-ok: a status code with no word, as is


#: PLAN-027 FS (systemic item 4): statuses that say the step was not kept.
NOT_KEPT = frozenset({"ROLLED_BACK", "FAILED", "CANCELLED"})


def document_truth(before, after) -> str:
    """What the document says the step did: ``"kept"`` (the model changed and an undo step was added),
    ``"none"`` (neither) or ``"unknown"``. *before* / *after* are ``(model stamp, undo count)`` pairs taken
    around the step; a pair holding None cannot be read."""
    if not before or not after or None in tuple(before) + tuple(after):
        return "unknown"
    changed, stepped = before[0] != after[0], after[1] > before[1]
    if changed and stepped:
        return "kept"
    return "none" if not changed and not stepped else "unknown"


def written_lines(result) -> list:
    """D-B075-2 / D-B076-5 / D-B063-11: one "Wrote <file> (<size> bytes) in <folder>" line per file the step
    wrote (an artifact payload's ``path``, or the ``dxf_path`` of a DWG export), for a step that leaves the model as
    it was."""
    import os  # noqa: PLC0415

    lines = []
    for artifact in getattr(result, "artifacts", None) or ():
        payload = getattr(artifact, "payload", None)
        if not isinstance(payload, dict):
            continue
        for key in ("path", "dxf_path"):
            path = payload.get(key)
            if isinstance(path, str) and path and os.path.isfile(path):
                lines.append(tr("Wrote {name} ({size} bytes) in {folder}").format(
                    name=os.path.basename(path), size=os.path.getsize(path), folder=os.path.dirname(path)))
    return lines


def _listed_files(value) -> set:
    """Every file a payload names: the string of a ``file`` key and the strings of a ``files`` list, at any depth."""
    found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "file" and isinstance(item, str) and item:
                found.add(item)
            elif key == "files" and isinstance(item, (list, tuple)):
                found.update(str(f) for f in item if isinstance(f, str) and f)
            else:
                found |= _listed_files(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            found |= _listed_files(item)
    return found


def written_line(artifacts) -> str:
    """D-B036-6: "Wrote N file(s) in <folder> ..." for a step that wrote files outside the model (its artifacts with
    a path, and the files their payloads list); "" when it wrote none."""
    import os  # noqa: PLC0415

    paths = [str(a.path) for a in artifacts if getattr(a, "path", "")]
    if not paths:
        return ""
    count = len(set(paths)) + sum(len(_listed_files(getattr(a, "payload", None))) for a in artifacts
                                  if getattr(a, "path", ""))
    folder = os.path.dirname(paths[-1]) or paths[-1]
    if count == 1:  # D-B025-4 / D-B026-6: one file is named ("Wrote out.step in ...")
        return tr("Wrote {file} in {folder}; the model is as it was and no undo step was added.").format(
            file=os.path.basename(paths[-1]), folder=folder)
    return tr("Wrote {n} file(s) in {folder} ({file} and {more} more); the model is as it was and no undo step was "
              "added.").format(n=count, folder=folder, file=os.path.basename(paths[-1]), more=count - 1)


def truthful_text(text, status, before, after, wrote=()) -> str:
    """The commit's status line as the document has it (BUG-3948/3973/3950/3960/3924): a step the result calls
    rolled back or failed while the model changed and an undo step was added is said to be applied, with the
    reported problem kept as a warning; a committed step that left the model and the undo stack as they were is
    said to have changed nothing, or, when it wrote files (*wrote*, `written_lines`), what it wrote with the
    reported notes under it. Any other case keeps *text*."""
    code = str(getattr(status, "value", status) or "")
    truth = document_truth(before, after)
    if code in NOT_KEPT and truth == "kept":
        prefix = tr("Not applied: {message}").split("{message}")[0]
        reason = text[len(prefix):] if prefix and text.startswith(prefix) else text
        return tr("Applied: the model changed and one undo step was added. Check the result; the operation "
                  "reported: {reason}").format(reason=reason)
    if code == "COMMITTED" and truth == "none":
        if wrote:
            return "\n".join([*wrote, *str(text or "").splitlines()[1:]])
        return tr("No change: the model is as it was and no undo step was added.")
    return text


#: PLAN-027 FS (BUG-3571/3562): a tool that reopens on its own result says what the commit did; its first preview
#: on the result (a default value: "no change", or a refusal on the new shape) does not replace that report.
CARRY_SECONDS = 10.0


#: BUG-4282, BUG-4293: one Move panel (title "Move Face") runs the face, body and component moves; the commit line
#: names the move that ran.
_OPERATION_TITLES = {"DIRECT.MOVE.BODY": "Move Body", "DIRECT.MOVE.COMPONENT": "Move Component"}


def commit_title(title, command_id) -> str:
    """The tool's *title*, or the name of the operation *command_id* when one panel runs several."""
    name = _OPERATION_TITLES.get(str(command_id or ""))
    return tr(name) if name else title


def kept_open_text(title, report, command_id="", removed=False) -> str:
    """BUG-3618: the report of a commit whose tool stays open (Keep tool open) on fresh default values says the
    step was applied, so the reset form does not read as nothing committed. A report that says it changed nothing
    or was not applied is kept as it is. *command_id* names the operation that ran (BUG-4282, BUG-4293)."""
    report = str(report or "").strip()
    for word in ("Not applied", "No change"):
        if report.startswith(tr(word)):
            return report
    # D-B075-2 / D-B036-6: files written, no undo step (not "applied (one undo step)")
    if report.startswith(tr("Wrote {name}").split("{name}")[0]):
        return "%s\n%s" % (report, tr("The tool stays open for the next one."))
    head = (tr("{title}: removed (one undo step); the tool stays open for the next one.") if removed  # M7 D-B074-3
            else tr("{title} applied (one undo step); the tool stays open for the next one.")).format(
        title=commit_title(title, command_id))
    lines = report.split("\n")
    if lines[0].strip() == tr("committed"):  # BUG-4283: the bare status word above the commit's warnings
        report = "\n".join(lines[1:]).strip()
    return "%s\n%s" % (head, report) if report else head


def stays_open_after_commit(after, keep_open) -> bool:
    """Whether the form stays open once its commit is in (options_host.finish_apply): only with Keep tool open (OD-1:
    a double click), and not when another tool takes over (``after`` "switch")."""
    return after != "switch" and bool(keep_open)


def commit_status(title, report, command_id, stays_open) -> str:
    """BUG-4324: the status line a form shows the moment its commit is in. A form that stays open says what
    `kept_open_text` says from the start; the bare report ("committed" above the commit's warnings) showed until the
    tool reopened on its result, a turn or a sliced re-find later."""
    return kept_open_text(title, report, command_id) if stays_open else report


def after_commit(carry, tool_id, text, refused, now, stamp=None) -> str:
    """*text*, the reopened tool's first preview status, with the carried commit report ``(tool_id, report, time
    [, model stamp[, title]])`` of the same tool in front; a carry of another tool, older than ``CARRY_SECONDS``, or
    (BUG-4190) taken on another model state than *stamp* (an undo since the commit) is ignored. M7 D-B040-4: the tool
    re-armed for a new pick names itself by the form's title (a surface tool's form id is its class name)."""
    if not carry or tool_id not in carry[:1] + carry[4:5] or now - carry[2] > CARRY_SECONDS:
        return text
    if stamp is not None and len(carry) > 3 and carry[3] is not None and carry[3] != stamp:
        return text
    # BUG-4181: the reopened tool's preview of the same values on the result is not this commit's outcome: a
    # refusal there ("The same values again on the result would not work: ...") read as a failure of the commit just
    # made (BUG-4106 had only reworded it). The report stands alone; a second Enter or Done gives that refusal.
    return carry[1]
