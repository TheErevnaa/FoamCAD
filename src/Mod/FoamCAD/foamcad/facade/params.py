"""Per-operation parameter contract, checked before any handler runs.

Three failures shared one cause: nothing between the caller and the handler
looked at the parameters as a whole.

- IF-01: NaN or infinity reached OCCT as a coordinate and crashed the process
  (DIRECT.SHELL thickness=NaN, DIRECT.PULL.PLANAR distance=NaN/inf).
- IF-10 / IA-A-03: an unknown key (a typo, an option the op does not have) was
  silently ignored, so the caller got a result for a request it did not make.
- IF-04: a mutating op whose result is geometrically its input committed as if
  it had done something (shell t=0, a shell thicker than the body, self-fuse).

`check` runs in `Facade._validate` and raises ValueError, which the Facade turns
into a failure envelope with no undo entry. `postcondition` runs after the
handler inside the transaction and raises HandlerError, which rolls it back.

`DECLARED` lists the keys each op's handler reads, for every registered op;
it is derived from `param_spec.SPEC`, which also types each key.
`Test/test_param_validation.py` fails if a declared op's handler starts reading
a key this table does not name; `Test/test_param_coverage.py` fails if a
registered op has no entry. The MCP schemas and `Doc/OPERATION_REFERENCE.md`
are generated from this table.
"""

from __future__ import annotations

import re
from math import isfinite

from . import value_types
from .param_spec import RULES, SPEC, Param  # noqa: F401 -- Param re-exported with the table

#: The keys each op accepts: a view of the spec table (param_spec.SPEC), which
#: also types every key, says which the handler cannot run without, and
#: describes each one for the MCP schema (P1, decision D3).
DECLARED: dict[str, frozenset[str]] = {op: frozenset(keys) for op, keys in SPEC.items()}

#: Parameters that name another object or one of its faces/edges, read by the
#: agent-session recorder (foamcad/agent/recording.py) to link recorded steps.
#: Only keys whose meaning is unambiguous for the op are listed: `name`,
#: `path`, labels, `reference`, `up_to`, `profile`, `previous`, Move's `target`
#: and SEM `members` are left out on purpose. Forms: "object" (an object
#: name); ("index", body_key) a 1-based FaceN/EdgeN index (or list of them) on
#: the object named by body_key; ("subname", body_key) "FaceN"; "dotted"
#: "Object.FaceN"; "support" a SupportReference. Ops absent here record with
#: fixed references.
_PICK_REFS = {"base": "object", "faces": ("index", "base"), "seed": ("index", "base")}
_BOOLEAN_REFS = {"base": "object", "tool": "object", "tools": "object"}
_PARTDESIGN_REFS = {"base": "object", "body": "object", "up_to_face": "dotted"}
REFERENCES: dict[str, dict] = {
    "CAD.PRIMITIVE.CREATE": {},
    **{op: _BOOLEAN_REFS for op in (
        "CAD.BOOLEAN.FUSE", "CAD.BOOLEAN.CUT", "CAD.BOOLEAN.COMMON",
        "DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.SUBTRACT", "DIRECT.COMBINE.INTERSECT")},
    "DIRECT.PULL.PLANAR": {**_PICK_REFS, "target_body": "object"},
    "DIRECT.PULL.UP_TO": {**_PICK_REFS, "target": "object", "target_face": ("index", "target")},
    "DIRECT.PULL.CYLINDRICAL": _PICK_REFS,
    "DIRECT.PULL.CONICAL": _PICK_REFS,
    "DIRECT.PULL.REVOLVE": _PICK_REFS,
    "DIRECT.PULL.SWEEP": _PICK_REFS,
    "DIRECT.PULL.EDGE_ROUND": {**_PICK_REFS, "edges": ("index", "base")},
    "DIRECT.MOVE.FACE": _PICK_REFS,
    "DIRECT.MOVE.BODY": {"base": "object"},
    "DIRECT.MOVE.COMPONENT": {"base": "object"},
    "CAD.SKETCH.CREATE": {"support": "object", "support_face": ("index", "support"),
                          "support_ref": "support"},
    "CAD.PAD": _PARTDESIGN_REFS,
    "CAD.POCKET": _PARTDESIGN_REFS,
    "CAD.CONTEXT.REFERENCE": {"assembly": "object"},
    "CAD.CONTEXT.SKETCH": {"assembly": "object"},
    "CAD.CONTEXT.UPDATE": {"assembly": "object"},
    "CAD.CONTEXT.UPDATE_MODE": {"assembly": "object"},
    "CAD.CONTEXT.WHERE_USED": {"assembly": "object"},
    "CAD.CONTEXT.REPAIR": {"assembly": "object"},
    "CAD.ASSEMBLY.CREATE": {"assembly": "object", "parent": "object"},
    # `source`/`sources` may live in `source_document`, so they stay literal.
    "CAD.ASSEMBLY.INSERT": {"assembly": "object"},
    "CAD.ASSEMBLY.PLACE": {"target": "object"},
    "CAD.ASSEMBLY.GROUND": {"assembly": "object", "target": "object"},
    "CAD.ASSEMBLY.RENAME": {"assembly": "object", "target": "object"},
    "CAD.ASSEMBLY.REPARENT": {"assembly": "object", "target": "object", "destination": "object"},
    "CAD.ASSEMBLY.DUPLICATE": {"assembly": "object", "target": "object", "targets": "object"},
    "CAD.ASSEMBLY.COPY.INDEPENDENT": {"assembly": "object", "target": "object", "targets": "object"},
    "CAD.ASSEMBLY.DELETE.OCCURRENCE": {"assembly": "object", "target": "object"},
    "CAD.ASSEMBLY.SOLVE": {"assembly": "object"},
    "CAD.ASSEMBLY.FLEXIBLE": {"assembly": "object", "target": "object"},
    "CAD.ASSEMBLY.DRAG": {"assembly": "object", "target": "object"},
    "CAD.ASSEMBLY.MASS": {"assembly": "object"},
    "CAD.ASSEMBLY.DOF": {"assembly": "object"},
    "CAD.ASSEMBLY.JOINT.REMOVE": {"assembly": "object", "joint": "object"},
    "CAD.GROUP.ASSIGN": {"objects": "object", "parent": "object"},
    "CAD.VISIBILITY.SET": {"objects": "object"},
    "CAD.APPEARANCE.SET": {"objects": "object"},
    "CAD.DISPLAY.SET": {"objects": "object"},
    "CAD.DELETE": {"objects": "object", "replace_with": "object"},
    "CAD.COMPONENT.CREATE": {"objects": "object", "assembly": "object"},
    "CAD.PART.METADATA.SET": {"objects": "object"},
    "CAD.PART.PROPERTIES.SET": {"objects": "object"},
    "CAD.OBJECT.RENAME": {"object": "object"},
    "CAD.ASSEMBLY.EXPORT": {"assembly": "object"},
    "CAD.ASSEMBLY.CONFIG.SAVE": {"assembly": "object", "visible": "object"},
    "CAD.ASSEMBLY.CONFIG.APPLY": {"assembly": "object"},
    "CAD.ASSEMBLY.CONFIG.LIST": {"assembly": "object"},
    "CAD.ASSEMBLY.CONFIG.DELETE": {"assembly": "object"},
    "CAD.ASSEMBLY.EXPLODE": {"assembly": "object", "objects": "object"},
    "CAD.ASSEMBLY.MATE.CREATE": {"assembly": "object"},
    "CAD.ASSEMBLY.MATE.INFER": {"assembly": "object"},
    "CAD.ASSEMBLY.INTERFERENCE": {"assembly": "object"},
    "CAD.ASSEMBLY.PATTERN": {"assembly": "object"},
    "CAD.ASSEMBLY.REPLACE": {"assembly": "object"},
    "CAD.ASSEMBLY.OCCURRENCE.CONFIGURE": {"assembly": "object", "targets": "object"},
    "CAD.ASSEMBLY.BOM": {"assembly": "object"},
    "CAD.ASSEMBLY.EXPLODE.LINES": {"assembly": "object"},
    "CAD.ASSEMBLY.EXPLODE.STEP": {"assembly": "object"},
    "CAD.ASSEMBLY.MOTION.CREATE": {"assembly": "object"},
    "CAD.ASSEMBLY.MOTION.RUN": {"assembly": "object"},
    "CAD.ASSEMBLY.LIGHTWEIGHT": {"assembly": "object", "targets": "object"},
    "CAD.ASSEMBLY.SUPPRESS.COMPONENT": {"assembly": "object", "targets": "object"},
    "CAD.ASSEMBLY.LARGE_MODE": {"assembly": "object"},
}

#: Sizes that are only meaningful when strictly positive. Without this a
#: negative fillet radius reached OCCT and came back as "try a smaller radius".
_POSITIVE = {
    "CAD.FILLET": ("radius",),
    "CAD.CHAMFER": ("distance",),
    "CAD.FILLET.VARIABLE": ("radius_start", "radius_end"),
    "DIRECT.PULL.EDGE_ROUND": ("distance", "radius"),
    "CAD.SHELL": ("thickness",),
    "DIRECT.SHELL": ("thickness",),
    "CAD.PRIMITIVE.CREATE": ("length", "width", "height", "radius"),
    # BUG-229 residual: a 0 mm rectangle reached the Sketcher as "Both points are equal".
    "CAD.SKETCH.CONSTRAIN": ("width", "height"),
}

#: Declared-dimensionless parameters (a ratio, a factor, a scale) that may be a
#: bare number (BUG-068). Contract A.3 refuses a bare float everywhere else,
#: because there it is a length or angle someone forgot to qualify; here no
#: unit exists to forget, and demanding Quantity(1.0, "ratio") is noise. Each
#: handler reads these through `units.to_scalar`, which accepts both forms.
#: CAD.FEATURE.SET `value` is listed because its handler picks the converter
#: from the target property's own unit: a Length/Angle property still goes
#: through to_mm/to_deg, which refuse a bare number. PARAM.SET is not listed:
#: its handler stores a bare value unconverted, so a length would lose its unit.
#: Counts and indices are ints, which Contract A.3 never refused.
DIMENSIONLESS: dict[str, frozenset[str]] = {op: frozenset(keys) for op, keys in {
    "CAD.APPEARANCE.SET": ("line_width", "shininess", "point_size"),  # D8 / PLAN-028 PB: pixels, 0..1
    "CAD.DISPLAY.SET": ("deviation", "point_size"),  # BUG-2262: % of object size, screen pixels
    "CAD.ASSEMBLY.EXPLODE": ("factor",),
    "CAD.ASSEMBLY.EXPLODE.STEP": ("progress",),
    "CAD.ASSEMBLY.MOTION.CREATE": ("start", "end", "step"),
    "CAD.SURFACE.CONTINUITY": ("g2_absolute_per_mm", "g2_relative"),
    "CAD.SURFACE.MATCH": ("curvature_scale",),  # SF-8
    "CAD.SURFACE.TRANSFORM": ("factor",),  # SF-9
    "CAD.SURFACE.FLATTEN": ("max_distortion",),  # SF-9
    "CAD.ANALYZE.CONTINUITY": ("g2_absolute_per_mm", "g2_relative", "time_budget_s"),
    "CAD.SURFACE.BLEND": ("first_tension", "second_tension", "rho", "rho_end", "first_tension_end",
                          "second_tension_end"),
    "CAD.REFERENCE.IMAGE": ("opacity",),
    "CAD.FEATURE.SET": ("value",),
    "DRAFT.ANNOTATION_STYLE": ("line_spacing", "scale_multiplier"),  # PLAN-024 4-D: factors of the text size
    "CAD.CURVE.CREATE": ("parameter",),
    "CAD.DATUM.CREATE": ("parameter",),
    "CAD.CURVE.BLEND": ("tension",),
    "CAD.PART.PROPERTIES.SET": ("density",),  # D6: kg/m^3, a material property not a length
    "CAD.SWEEP": ("scale", "twist_turns", "helix_turns"),
    "CAD.LOFT": ("scale", "twist_turns"),  # E5 BUG-926: a centreline loft's scale law and turns
    "CAD.FILLET": ("rho",),  # a conic round's Rho is a 0..1 ratio
    "SKETCH.IMPORT.DXF": ("scale",),
    "DOC.REIMPORT.DXF": ("scale",),
    "DOC.REIMPORT.STEP": ("scale",),
    "CAD.SKETCH.SCALE": ("factor",),
    "DRAWING.VIEW.BASE": ("scale",),
    "DRAWING.VIEW.DETAIL": ("magnification",),
    "DRAWING.HATCH": ("scale",),
    "CAD.CURVE.ANALYZE": ("curvature_tolerance",),
    "CAD.CURVE.EDIT": ("parameter",),
    "CAD.CURVE.STYLE": ("curvature", "comb_scale"),  # SF-1
    "CAD.SURFACE.EDIT": ("parameter",),  # SM-40
    "DOC.IMPORT.STEP": ("scale",),
    "DOC.IMPORT.IGES": ("scale",),
    "DOC.IMPORT.BREP": ("scale",),
    "DOC.EXPORT.3MF": ("scale",),
    "DOC.EXPORT.OBJ": ("scale",),
    "DOC.EXPORT.PLY": ("scale",),
    "DOC.EXPORT.STL": ("scale",),
    "DOC.IMPORT.STL": ("scale",),
    "DOC.IMPORT.OBJ": ("scale",),
    "DOC.IMPORT.GLTF": ("scale",),
    "DOC.IMPORT.MESH": ("scale",),
    "CAD.SURFACE.FILL": ("tolerance_2d", "tolerance_g2"),
    "DIRECT.FILL.LOOP_PATCH": ("tolerance_2d", "tolerance_g2"),
    "CAD.SCALE": ("factor", "factors"),
    "CAD.SPLIT_LINE": ("direction",),
    "PARAM.STUDY.RUN": ("density_g_per_mm3",),  # the unit is in the name: g/mm3
    # BUG-2300: image pixels per model mm is a ratio of two spaces with no unit in the tables (as an import
    # or drawing scale); the solve tolerance is screen pixels (as line_width). The camera's lengths
    # (focal_length, sensor_height, ortho_height, the render tolerance and scale bar) and its fov take a
    # Quantity or a plain number in the camera's documented units (mm, degrees): QuantityType(bare_ok=True)
    # in param_spec, which `bare_number_allowed` reads; camera_ops converts.
    "CAD.CAMERA.SET": ("scale",),
    "CAD.CAMERA.RENDER": ("scale",),
    "CAD.CAMERA.SOLVE": ("tolerance",),
    # PLAN-028: the scene's ratios, intensities and the turntable period (seconds); lengths and angles there are
    # QuantityType(bare_ok) in param_spec_scene (mm, degrees).
    "CAD.SCENE.SET": ("shadow_darkness", "shadow_softness", "ao_intensity", "turntable_period"),
    "CAD.SCENE.LIGHT.ADD": ("intensity", "drop_off_rate"),
    "CAD.SCENE.LIGHT.SET": ("intensity", "drop_off_rate"),
    # BUG-2300 sweep (test_dimensionless_params.FloatClassScan): numbers that are not a length or angle.
    "CAD.FEATURE.EDIT": ("value",),  # as CAD.FEATURE.SET: the property's unit picks to_mm/to_deg
    "CFD.POROUS_JUMP": ("loss_coefficient",),  # K, a pressure-loss coefficient
    "CFD.FAN_SURFACE": ("pressure_rise_pa",),  # the unit is in the name: Pa (recorded intent)
    "DIRECT.PULL.EDGE_ROUND": ("rho",),  # as CAD.FILLET: a conic round's 0..1 ratio
    "DRAFT.HATCH": ("scale",),  # pattern spacing factor
    "DRAFT.LAYER": ("line_width",),  # screen pixels, as CAD.APPEARANCE.SET
    "DRAFT.MODIFY": ("factor",),  # uniform scale factor
    "DRAWING.MAKE": ("scale",),  # view scale, as DRAWING.VIEW.BASE
    "PREP.DEFEATURE.RULE": ("min_aspect_ratio",),
    "PREP.WRAP.ENVELOPE": ("memory_budget_mb",),  # the unit is in the name: MB
    "CAD.ASSEMBLY.MASS": ("density",),  # kg/m^3 as a number, as CAD.PART.PROPERTIES.SET
    "CAD.MEASURE": ("density", "mass"),  # kg/m^3 and kg as numbers (or text / a Quantity with its unit)
    # BUG-4719: kg/m^3, Pa s, J/(kg K), W/(m K) as numbers, as the user material file keeps them
    "CAD.MATERIAL.USER.SET": ("density", "viscosity", "specific_heat", "conductivity"),
}.items()}


def bare_number_allowed(command_id: str, name: str) -> bool:
    """True when `name` on `command_id` is declared dimensionless, or its schema type documents what a plain
    number means (a QuantityType with ``bare_ok``, e.g. the camera's mm / degrees, BUG-2300)."""
    if name in DIMENSIONLESS.get(command_id, ()):
        return True
    spec = SPEC.get(command_id, {}).get(name)
    types = getattr(spec.type, "types", (spec.type,)) if spec is not None else ()
    return any(isinstance(t, value_types.QuantityType) and t.bare_ok for t in types)


#: Keys that hold 1-based topology indices on the declared ops.
_INDEX_LISTS = ("faces", "edges")
_INDEX_SCALARS = ("seed", "target_face", "neutral_face")

#: Ops whose result must differ from their `base` (IF-04). Booleans are not
#: here: fusing in a body already inside the base still consumes the tool, so
#: an unchanged base shape is a real result; self-combination is refused by
#: `check` instead.
_MUST_CHANGE = frozenset({
    "CAD.SHELL", "DIRECT.SHELL", "CAD.FILLET", "CAD.CHAMFER", "CAD.FILLET.VARIABLE",
    "DIRECT.PULL.EDGE_ROUND",
})
_BOOLEAN_OPS = frozenset({
    "CAD.BOOLEAN.FUSE", "CAD.BOOLEAN.CUT", "CAD.BOOLEAN.COMMON",
    "DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.SUBTRACT", "DIRECT.COMBINE.INTERSECT",
    "CAD.BODY.MERGE",
})


def _is_quantity(value) -> bool:
    # By name: foamcad is purged and re-imported at runtime (see Quantity).
    return type(value).__name__ == "Quantity"


# -- refusal codes (BUG-230) ---------------------------------------------------

#: The agent ErrorCode values the Facade sets on a refusal (`CommandResult.error_code`).
#: Plain strings: the facade does not import foamcad.agent.
INVALID_INPUT = "INVALID_INPUT"
UNSUPPORTED_OPERATION = "UNSUPPORTED_OPERATION"
MISSING_REFERENCE = "MISSING_REFERENCE"


class InvalidParameter(ValueError):
    """A parameter is missing, has the wrong type, or is out of range.

    Raised by `check` (before any handler) and by handlers' required-parameter
    helpers; the Facade reports it as INVALID_INPUT, never INVALID_GEOMETRY.
    """

    error_code = INVALID_INPUT


class UnsupportedOperation(ValueError):
    """The operation is outside FoamCAD's scope or has no handler."""

    error_code = UNSUPPORTED_OPERATION


def input_error(exc: BaseException, code: str = INVALID_INPUT) -> BaseException:
    """Mark a handler's own exception as a caller error (INVALID_INPUT by default).

    For helpers that must keep raising their family's class (GeometryError,
    NamingError...) because callers catch it: `raise input_error(GeometryError(...))`.
    `code` may be MISSING_REFERENCE for a name that resolves to nothing.
    """
    exc.error_code = code
    return exc


#: Builtin exceptions a handler raises when a value it never checked has the
#: wrong type or shape ('Quantity' object is not iterable, a bare KeyError on a
#: missing key, int('Face1')). Before BUG-229 their text was the whole refusal.
#: AttributeError is left out: it is as often FoamCAD's own defect (an object
#: missing a property) as the caller's value, and must not read as INVALID_INPUT.
_LEAKED_INPUT_ERRORS = (TypeError, KeyError, IndexError, ValueError)

#: PLAN-027 RW (BUG-3554/3948): builtin exceptions that are FoamCAD's own defect ('tuple' object has no attribute
#: 'Name'). At the facade boundary they become INTERNAL_FAILURE with a plain message; the Python text goes to the
#: result's failure_detail (``internal``), never into the message a panel shows.
_INTERNAL_ERRORS = (AttributeError, NameError, ZeroDivisionError, UnboundLocalError, AssertionError, RecursionError)
INTERNAL_FAILURE = "INTERNAL_FAILURE"


def _internal(exc) -> bool:
    """A Python defect, not a worded refusal: an AttributeError counts only in Python's own wording."""
    return isinstance(exc, _INTERNAL_ERRORS) and (
        not isinstance(exc, AttributeError) or " has no attribute " in str(exc))


#: A handler's own input refusal reads "<OP>: give color or transparency", "<OP> needs either edge or
#: faces", "<OP>: pass a sketch". The phrase must come straight after the operation id: the same
#: words later in a sentence ("the radius needs more room than the edge has") describe geometry.
_INPUT_PHRASE = re.compile(
    r"^\s*:?\s*(?:give|pass|supply|provide|specify|choose|select|pick|needs?|requires?|expects?|"
    r"missing|unknown|no such|nothing to|is required|are required)\b", re.I)


#: BUG-230 residual: refusals that judge a value the caller gave, wherever the phrase sits. Each names the
#: value's fault (its type, range, kind or that it repeats another), never a result the kernel could not build.
_VALUE_REFUSAL = re.compile(
    r"\bmust be (?:true or false|positive|greater than zero|a whole number|a number|an integer|a sketch|one of|"
    r"[A-Z]\w*, )|\bis not a number\b|\bis not lower_snake_case\b|\bnot a number with an optional unit\b|"
    r"\bunit '[^']*' is not supported\b|\bneeds a positive\b|\bmust be positive\b|^\s*(?:\S+:\s*)?unknown "
    r"(?:\w+ ){0,2}(?:'[^']*'|None)|\bno such file\b|\bno image file\b|\bno package manifest at\b|"
    r"\bdoes not exist\b|\bhas no property\b|\bis not a (?:face|group|direct edit)\b|, not a group\b|"
    r"\bis taken by another object\b|\bare the same object\b|\bonto its own object\b|\bnot neither\b|"
    r"\bmust list\b|\bis missing the field\b|\bneeds (?:either )?\w+(?: \w+)? or (?:a |an )?\w+|\bneeds \w+=|"
    r"(?:^|[.;:]\s*)[Pp]ass \w+(?:=|\s+and/or\b)|^\s*(?:\S+:\s*)?Select \w+|"
    r"\bmust be (?:'[^']*'|[a-z]+) or \b|\bis not supported; supported:|\bmust be a non-empty list\b|"
    r"\bis (?:above|below) its (?:maximum|minimum)\b|\bexceeds \d+ characters\b|\bonly numbers are allowed\b|"
    r"\bwhich is a constant blend\b|\bnot '[^']*' or \[r, g, b\]|"
    # BUG-1461: refusals that judge the selection or values the caller gave (blends and fills)
    r"\bno edges selected\b|\bmust share an edge with the face\b|\bstations lie strictly between\b|"
    r"\bis planar, not a round\b|\bis the seam of a closed face\b|\ba fill needs a closed loop\b|"
    # BUG-230 (ET-22 leftovers): a missing tool, a wrong kind of face or object, a malformed rule or stage
    r"\bwithout a tool there is nothing\b|\bpredicate mapping has no\b|\bstage must be '|"
    r"\bworks on \w+ faces only\b|\bis an? \w+, not an? \w+; only\b|\bis a solid\. A baffle is\b|"
    # BUG-230 (second audit): a selection or reference that gives the operation nothing to act on
    r"\bno faces smaller than\b|\bno fillet faces matched\b|\bno features matched any rule\b|"
    r"\bno holes matched\b|\bSolids are not Processed\b|"
    # BUG-2975 / BUG-2863: a name that is taken, or a pick the operation cannot act on (assembly, drawing)
    r"\balready exists\b|\bboth connectors already resolve\b|\bmotion drives an? \w+|"
    r"\btargets must be assembly link occurrences\b|\bhas no geometry to draw\b|"
    r"; in-context references live in\b|\bhas no editable title-block fields\b|"
    # BUG-3492: a repair's working tolerance against its declared maximum or policy budget (prep.policy.Tolerance)
    r"\bexceeds the declared maximum of\b|\bpermits at most \S+ mm, but\b|\bworking tolerance must be >= 0\b")

#: ...of those, the ones that say a reference resolves to nothing.
_MISSING_REFERENCE = re.compile(
    r"\bis not a shape in this document\b|\bno object '[^']*' in this document\b|"
    # BUG-230 (ET-22 leftovers): a face, edge or parameter the caller named that is not there
    r"\b(?:Face|Edge|Vertex)\d+ no longer exists\b|\b(?:Face|Edge|Vertex)\d+ not found\b|"
    r"\bhas \d+ edges; no edge \[\d+\]|\bno parameter '[^']*'; known:|"
    # BUG-2975 / BUG-2863: a configuration, occurrence, mate reference, view or sketch the caller named is not there
    r"\b(?:has )?no configuration '[^']*'|\bis not a direct occurrence in\b|\bin reference \S+ does not resolve\b|"
    r"\bno occurrence shares a mate reference name\b|\bprojects onto the picked one\b|"
    r"\bno sketch lies behind\b|\bis not drawn in view\b")


def _worded_input_refusal(command_id: str, message: str) -> bool:
    text = message.lstrip()
    return text.startswith(command_id) and bool(_INPUT_PHRASE.match(text[len(command_id):]))


# -- the fourth part of a refusal: what to do next (N9-29, PLAN-015 M6) ---------
#
# A refusal names the operation, the target, the failed condition and a next action. The handlers
# state the first three; many of them stop there ("no object named 'Nope' in document 'D'"). The
# table below adds the missing next action in ONE place, keyed on the stable wording of the handler
# refusal, so a handler family need not be edited to be helpful. An entry only fires on its own
# wording; each entry names a phrase of its own hint, and is skipped when that phrase is already in the
# message, so running a message through twice changes nothing.

def _pick_range(match) -> str:
    count = int(match.group("count"))
    if count == 0:
        return match.group("head") + " -- there is nothing of that kind to pick; select an object that has some"
    if match.groupdict().get("base") == "0":  # BUG-3332: a 0-based index (wire=) runs from 0 to count-1
        return match.group("head") + f" -- pick a number from 0 to {count - 1}"
    return match.group("head") + f" -- pick a number from 1 to {count}"


_NEXT_ACTION: tuple = (
    (re.compile(r"(no object named '[^']*' in document '[^']*')"),
     r"\1 (check the name in the model tree -- names are case-sensitive -- or create the object first)",
     "names are case-sensitive"),
    (re.compile(r"(?P<head>does not exist; [^\n]*?\bhas? (?P<count>\d+) (?:faces|edges|vertices|vertexes|wires)"
                r"(?: \((?P<base>[01])-based\))?)"), _pick_range,
     ("pick a number from 1 to", "pick a number from 0 to", "nothing of that kind")),
    (re.compile(r"(?P<head>does not exist; (?P<count>\d+) faces \(1-based\))"), _pick_range,
     ("pick a number from 1 to", "nothing of that kind")),
    (re.compile(r"(has no property (?:'[^']*'|\w+(?![\w\[])))"),
     r"\1 -- check the spelling; the object's property list shows the valid names", "property list shows"),
    (re.compile(r"(no such file: [^\n]*)$"),
     r"\1 -- check the path exists and can be read, or choose the file again", "choose the file again"),
    (re.compile(r"(has no face '[^']*')"),
     r"\1 -- faces are numbered Face1 to FaceN; check the number against the body's face count", "Face1 to FaceN"),
    (re.compile(r"(the result has no solids; the hole may be larger than the body)"),
     r"\1 -- use a smaller diameter, or place the hole inside the face", "smaller diameter, or place"),
    (re.compile(r"^(DIRECT\.PULL\.[A-Z_.]+): (pass faces=)"), r"\1: no face was given; \2", "no face was given"),
    (re.compile(r"(CAD\.APPEARANCE\.SET): (give color)"), r"\1: nothing to change; \2", "nothing to change"),
    (re.compile(r"(is certified for planar faces only(?: \(artifact 1: geometry_class=\w+\))?)"),
     r"\1 -- pick a planar face", "pick a planar face"),
    (re.compile(r"(the enclosure and the obstacle are the same object \([^)]*\); the result would be empty)"),
     r"\1 -- choose a different obstacle", "choose a different obstacle"),
    (re.compile(r"(stations lie strictly between 0 \(the edge's start\) and 1 \(its end\), in increasing order)"),
     r"\1 -- list the stations again with increasing values inside that range", "increasing values inside"),
)

#: A kernel recompute refusal: the model is unchanged, say what to try.
_RECOMPUTE_FAILED = re.compile(r"failed to recompute", re.I)
_RECOMPUTE_HINT = "the model is unchanged -- reduce the size or change the selection, then retry"


def add_next_action(message: str) -> str:
    """Append the missing 'what to do next' to a handler refusal that stops at the problem."""
    text = message or ""
    for pattern, replacement, done in _NEXT_ACTION:
        if not any(m in text for m in ((done,) if isinstance(done, str) else done)):
            text = pattern.sub(replacement, text, count=1)
    if _RECOMPUTE_FAILED.search(text) and "reduce the size or change the selection" not in text.lower():
        hint = _RECOMPUTE_HINT[0].upper() + _RECOMPUTE_HINT[1:]
        # BUG-4117: "The model is unchanged." said twice (the user text turns "The previous revision is
        # preserved." into it)
        if "the model is unchanged" in text.lower() or "previous revision is preserved" in text.lower():
            hint = "Next, reduce the size or change the selection and retry"
        text = text.rstrip() + (" " if text.rstrip().endswith(".") else ". ") + hint + "."
    return text


#: The geometry kernel's own wording of a failed build, raised as a builtin ValueError/RuntimeError by Part.
_KERNEL_TEXT = re.compile(r"^\s*(?:Null shape|BRep_API: command not done|StdFail_NotDone|Standard_\w+)", re.I)


def _kernel_text(exc) -> bool:
    return type(exc) in (ValueError, RuntimeError) and bool(_KERNEL_TEXT.match(str(exc)))


#: PLAN-022 R4: exception types whose text is the geometry kernel's own message.
_KERNEL_ERRORS = ("OCCError", "CADKernelError", "OCCDomainError", "OCCRangeError", "OCCConstructionError")


def failure_detail(exc: BaseException) -> dict:
    """What a structured error needs beyond the message (PLAN-022 R4): the ``domain_code``, ``hint``, ``object`` and
    ``detail`` a handler set on its exception, and ``kernel``, the text of a kernel exception in its chain. {} when
    there is none."""
    detail = {key: getattr(exc, key) for key in ("domain_code", "hint", "object", "detail")
              if getattr(exc, key, None) is not None}
    seen, current = set(), exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if (type(current).__name__ in _KERNEL_ERRORS or _kernel_text(current)) and str(current):
            detail.setdefault("kernel", str(current))
            break
        current = current.__cause__ or current.__context__
    if _internal(exc) and not getattr(exc, "error_code", ""):
        detail.setdefault("internal", f"{type(exc).__name__}: {exc}")
    return detail


def classify_failure(command_id: str, params: dict, exc: BaseException) -> tuple[str, str]:
    """(error_code, message) for an exception that rolled a command back; see `_classify`.

    The message gains the refusal's next action where the handler gave none (`add_next_action`).
    """
    code, message = _classify(command_id, params, exc)
    if command_id and message and command_id not in message:
        message = f"{command_id}: {message}"  # a helper's bare text ("Block has no property X") still names the operation
    return code, add_next_action(message)


def _classify(command_id: str, params: dict, exc: BaseException) -> tuple[str, str]:
    """(error_code, message) for an exception that rolled a command back.

    An exception carrying `error_code` (InvalidParameter, UnitError, a helper's
    `input_error`) keeps its code and message. A builtin TypeError, KeyError,
    IndexError or plain ValueError escaping a handler is a
    parameter the handler did not validate: INVALID_INPUT, with the op and the
    exception type named instead of bare Python text. Anything else is the
    handler's own refusal and keeps an empty code (the caller decides).
    """
    code = getattr(exc, "error_code", "")
    if code:
        return code, str(exc)
    # A handler that rewraps a UnitError (`except UnitError as e: raise
    # GeometryError(f"{key}: {e}") from None`) keeps it as __context__ even
    # with `from None`; the refusal is still about the caller's value.
    inner = exc.__cause__ or exc.__context__
    if getattr(inner, "error_code", "") == INVALID_INPUT:
        return INVALID_INPUT, str(exc)
    if _internal(exc):
        return INTERNAL_FAILURE, (f"{command_id}: FoamCAD hit an internal error and did not apply the edit; "
                                  "try another selection, and report this if it repeats")
    if type(exc) is KeyError and exc.args and isinstance(exc.args[0], str):
        key = exc.args[0]
        if key in DECLARED.get(command_id, ()) and key not in params:
            return INVALID_INPUT, (f"{command_id}: missing required parameter {key!r}; "
                                   f"given: {sorted(params)}")
    if type(exc) is ValueError and command_id in str(exc):
        return INVALID_INPUT, str(exc)  # the handler's own worded refusal
    if _worded_input_refusal(command_id, str(exc)):
        return INVALID_INPUT, str(exc)  # BUG-275: a handler-family error that tells the caller what to give
    if _MISSING_REFERENCE.search(str(exc)):
        return MISSING_REFERENCE, str(exc)  # BUG-230 residual
    if _VALUE_REFUSAL.search(str(exc)):
        return INVALID_INPUT, str(exc)  # BUG-230 residual: a value's type, range or kind refused
    if _kernel_text(exc):
        # PLAN-027 KR (BUG-3758/3799): OCCT's own ValueError ("Null shape") is a geometry the kernel could not
        # build, not a parameter of the wrong type; its text goes to failure_detail's ``kernel``
        return "", (f"{command_id}: the geometry kernel could not build this edit from the selection, so nothing "
                    "was applied. Change the value or the selection and retry")
    if type(exc) in _LEAKED_INPUT_ERRORS:
        return INVALID_INPUT, (f"{command_id}: the parameters could not be used "
                               f"({type(exc).__name__}: {exc}); check each value's type "
                               f"against the operation's input schema")
    return "", str(exc)


# -- typed values (BUG-227/228/231; the seed of the MCP plan's P1 spec table) --

#: Largest length the Facade admits, in mm: 10 km. A coordinate of 1e7 mm still
#: resolves to ~2e-9 mm in a double (1e7 * 2.2e-16), 50x finer than OCCT's
#: Precision::Confusion (1e-7 mm), so every kernel tolerance keeps its meaning.
#: It also covers the largest CFD domain FoamCAD prepares (an airliner with a
#: 20-body-length far field is ~1 km). 1e12 mm (BUG-228) is refused.
MAX_LENGTH_MM = 1.0e7

#: Longest object name or label, in characters: a path component's limit on
#: every filesystem FoamCAD exports to (an OpenFOAM patch name becomes a file
#: name). A 10 000-character name was accepted before (BUG-231).
MAX_NAME_LENGTH = value_types.MAX_NAME_LENGTH

def spec_of(command_id: str, key: str) -> Param | None:
    """The spec entry for `key` on `command_id`, or None if the op does not declare it."""
    return SPEC.get(command_id, {}).get(key)


def json_schema(command_id: str, key: str) -> dict:
    """JSON Schema (wire form) for one declared key, with its description and default."""
    param = spec_of(command_id, key)
    if param is None:
        return {}
    schema = dict(param.type.schema())
    text = param.description
    if param.default is not None:
        text += f" Default: {param.default}."
    if schema.get("description"):  # Opaque, or an enum's "case-insensitive"
        text = f"{text} ({schema['description']})" if text else schema["description"]
    schema["description"] = text
    return schema


_describe = value_types.describe


def _length_mm(value) -> float | None:
    """`value` in mm if it is a length Quantity, else None."""
    if not _is_quantity(value):
        return None
    from ..cad.units import _LENGTH_TO_MM  # noqa: PLC0415 -- lazy: cad imports facade
    unit = str(value.unit).strip()
    factor = _LENGTH_TO_MM.get(unit) or _LENGTH_TO_MM.get(unit.lower())
    if factor is None or isinstance(value.value, bool) or not isinstance(value.value, (int, float)):
        return None
    return float(value.value) * factor


def out_of_range(value, path: str) -> tuple[str, float] | None:
    """(path, mm) of the first length Quantity in `value` beyond MAX_LENGTH_MM."""
    length = _length_mm(value)
    if length is not None:
        return (path, length) if abs(length) > MAX_LENGTH_MM else None
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, (list, tuple)):
        items = enumerate(value)
    else:
        return None
    for key, item in items:
        found = out_of_range(item, f"{path}[{key!r}]")
        if found:
            return found
    return None


def non_finite(value, path: str) -> tuple[str, float] | None:
    """(path, number) of the first NaN or infinity inside `value`, else None."""
    if _is_quantity(value):
        value = value.value
    if isinstance(value, float):
        return None if isfinite(value) else (path, value)
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, (list, tuple)):
        items = enumerate(value)
    else:
        return None
    for key, item in items:
        found = non_finite(item, f"{path}[{key!r}]")
        if found:
            return found
    return None


def _index(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, str) and value.strip().isdigit()


#: Operations whose handlers take objects from another open document themselves (BUG-259/277).
#: (A key with a `<key>_document` companion, e.g. INSERT/REPLACE `source` + `source_document`, also takes one:
#: the reference is split into the two keys.)
CROSS_DOCUMENT_OPS = frozenset({"CAD.ASSEMBLY.DUPLICATE", "CAD.ASSEMBLY.COPY.INDEPENDENT"})


def _qualified_name(command_id: str, key: str, value, document: str):
    """The object name a {document, object} reference stands for in `document`, or `value` unchanged."""
    if not (isinstance(value, dict) and isinstance(value.get("object"), str)
            and set(value) <= {"document", "object"}):
        return value
    owner = value.get("document")
    if owner in (None, "", document):
        return value["object"]
    raise InvalidParameter(
        f"{command_id}: {key} refers to {value['object']!r} in document {owner!r}, but this operation acts on "
        f"document {document!r}; only {', '.join(sorted(CROSS_DOCUMENT_OPS))} and a source with a "
        f"source_document key take objects from another document (insert the part as a component first)")


def _by_label(command_id: str, key: str, value, document: str, forms: str = ""):
    """BUG-2332 (D3): `value` when it is an object's internal Name in `document`, else the Name of the one
    object whose Label it is (CAD.OBJECT.RENAME changes the Label only). A Label several objects share is
    refused with the candidates, and a name no object has is refused here for every operation (F-16-5: handlers
    left it out without a word). "Name.Sub" goes to the handler when an object has the part before the dot.
    ``forms``: what else the key takes, for the refusal."""
    import sys  # noqa: PLC0415

    app = sys.modules.get("FreeCAD")  # never imported here: plain-CPython callers have no document
    if not isinstance(value, str) or not document or app is None:
        return value
    try:
        doc = app.getDocument(document)
    except Exception:  # noqa: BLE001 - not an open document: nothing to look up
        return value
    if doc.getObject(value) is not None:
        return value
    found = doc.getObjectsByLabel(value)
    if len(found) > 1:
        raise InvalidParameter(
            f"{command_id}: {key} {value!r} is the label of {len(found)} objects "
            f"({', '.join(sorted(o.Name for o in found))}); name the one meant by its internal name")
    if found:
        return found[0].Name
    parts = value.split(".")  # a label may hold dots itself
    heads = (".".join(parts[:n]) for n in range(1, len(parts)))
    if value and not any(doc.getObject(head) is not None or doc.getObjectsByLabel(head) for head in heads):
        raise input_error(InvalidParameter(add_next_action(
            f"{command_id}: {key}: no object named {value!r} in document {document!r}"
            + (f"; {key} must be {forms}" if forms else ""))), MISSING_REFERENCE)
    return value


#: BUG-2332: an element reference "Object.Face3" / "Object.Edge2" / "Object.Vertex1" (the object part may hold dots).
_ELEMENT = re.compile(r"^(.+)\.((?:Face|Edge|Vertex)[0-9]+)$")


def _is_object(value_type) -> bool:
    """A key that takes the bare name of an object of this document."""
    return value_type is value_types.WHOLE_OBJECT or (
        isinstance(value_type, value_types.ObjectRef) and not value_type.qualified)


def _is_dotted(value_type) -> bool:
    return value_type is value_types.DOTTED or value_type is value_types.FACE_DOTTED


def _dotted_by_label(command_id: str, key: str, value, document: str):
    """BUG-2332: "Label.Face3" with the object part resolved as `_by_label` does ("Name.Face3")."""
    found = _ELEMENT.match(value) if isinstance(value, str) else None
    if not found:
        return value
    name = _by_label(command_id, key, found.group(1), document)
    return value if name == found.group(1) else f"{name}.{found.group(2)}"


def _resolve_value(command_id: str, key: str, value, value_type, document: str):
    if isinstance(value_type, value_types.ObjectRef):
        if value_type.qualified:
            return value
        return _by_label(command_id, key, _qualified_name(command_id, key, value, document), document)
    if value_type is value_types.WHOLE_OBJECT:
        return _by_label(command_id, key, value, document)
    if _is_dotted(value_type):
        return _dotted_by_label(command_id, key, value, document)
    if isinstance(value_type, value_types.AnyOf) and isinstance(value, str):
        forms = list(_forms(value_type))
        # BUG-2332: a word another form takes as given (an axis, "normal", a category) is never a label.
        if any(t.accepts(value) for t in forms
               if not (isinstance(t, value_types.ObjectRef) or _is_object(t) or _is_dotted(t))):
            return value
        if value.startswith("-") and any(t.accepts("-X") for t in forms if isinstance(t, value_types.Enum)):
            return "-" + _resolve_value(command_id, key, value[1:], value_type, document)  # "-Body.Face2": reversed
        if _ELEMENT.match(value) and any(_is_dotted(t) for t in forms):
            return _dotted_by_label(command_id, key, value, document)
        if any(_is_object(t) for t in forms):
            words = any(not (_is_object(t) or _is_dotted(t)) for t in forms)
            return _by_label(command_id, key, value, document, value_type.text if words else "")
        return value
    if isinstance(value_type, value_types.ListOf) and isinstance(value, (list, tuple)):
        items = [_resolve_value(command_id, key, item, value_type.item, document) for item in value]
        return type(value)(items) if any(a is not b for a, b in zip(items, value)) else value
    if isinstance(value_type, value_types.ListOf) and value_type.single_ok and not isinstance(value, (list, tuple)):
        return _resolve_value(command_id, key, value, value_type.item, document)  # one bare item
    if isinstance(value_type, value_types.Mapping) and isinstance(value, dict):
        # BUG-2332: the object / element references inside a mapping ({edge, support}, {condition, face}...).
        # {object, document, name}: the object is one of the document named beside it.
        if "document" in value_type.properties and isinstance(value.get("document"), str) and value["document"]:
            document = value["document"]
        found = {name: _resolve_value(command_id, f"{key}.{name}", value[name], kind, document)
                 for name, kind in value_type.properties.items() if name in value}
        if all(found[name] is value[name] for name in found):
            return value
        return {**value, **found}
    if isinstance(value_type, value_types.Tagged) and value_type.plain is not None:
        return _resolve_value(command_id, key, value, value_type.plain, document)
    if isinstance(value_type, value_types.AnyOf) and isinstance(value, dict):
        if any(isinstance(t, value_types.ObjectRef) and not t.qualified for t in value_type.types) and \
                not any(t.accepts(value) for t in value_type.types):
            name = _qualified_name(command_id, key, value, document)
            if name is not value:
                return _by_label(command_id, key, name, document)
    if isinstance(value_type, value_types.AnyOf) and isinstance(value, (dict, list, tuple)):
        # BUG-2332: the first form of that shape that holds a reference to resolve. A form that finds no such
        # object refuses only when no other form takes the value.
        refused = None
        for kind in value_type.types:
            if isinstance(kind, value_types.Mapping) and isinstance(value, dict) and not _fits(kind, value):
                continue
            if isinstance(kind, (value_types.Mapping, value_types.ListOf, value_types.AnyOf, value_types.Tagged)):
                try:
                    new = _resolve_value(command_id, key, value, kind, document)
                except InvalidParameter as exc:
                    refused = refused or exc
                    continue
                if new is not value:
                    return new
                if refused is not None and kind.accepts(value):
                    return value
        if refused is not None:
            raise refused
    return value


def _forms(value_type):
    """The forms of an AnyOf, nested AnyOfs flattened."""
    for kind in value_type.types:
        if isinstance(kind, value_types.AnyOf):
            yield from _forms(kind)
        else:
            yield kind


def _fits(mapping, value: dict) -> bool:
    """`value` has the keys of `mapping`'s form (its required ones, and no others unless extra keys are allowed)."""
    return all(name in value for name in mapping.required) and (mapping.extra or set(value) <= set(mapping.properties))


def resolve_qualified(command_id: str, params, document: str):
    """BUG-277: one place that turns {document, object} references into object names.

    Keys typed as an object name (alone, in a list, or as one form of several)
    accept the qualified reference the MCP schema publishes: one naming the
    document the command acts on (or no document) becomes the plain name before
    validation, so every handler resolves it. One naming another document is
    refused with INVALID_INPUT unless the operation takes cross-document objects
    itself (`CROSS_DOCUMENT_OPS`, whose keys are typed qualified and kept as
    given). Returns `params` itself when nothing changed.
    """
    spec = SPEC.get(command_id)
    if not spec or not document or command_id in CROSS_DOCUMENT_OPS:
        return params
    resolved, changed = dict(params), False
    for key, value in params.items():
        entry = spec.get(key)
        if entry is None:
            continue
        companion = f"{key}_document"
        if (companion in spec and isinstance(value, dict) and isinstance(value.get("object"), str)
                and set(value) <= {"document", "object"}):
            owner = value.get("document")
            if owner not in (None, ""):
                given = params.get(companion)
                if given not in (None, "", owner):
                    raise InvalidParameter(f"{command_id}: {key} names document {owner!r} but {companion} "
                                           f"is {given!r}")
                # BUG-3447: the bound document too; dropped, a name also open elsewhere was refused as ambiguous
                resolved[companion] = owner
            resolved[key], changed = value["object"], True
            continue
        owner = params.get(companion) if companion in spec else None  # the object is one of that document
        new = _resolve_value(command_id, key, value, entry.type, owner if isinstance(owner, str) and owner else document)
        if new is not value:
            resolved[key], changed = new, True
    return resolved if changed else params


def _declared_reference(param, item) -> bool:
    """True when `item` is a text reference ('Obj.FaceN') that the key's declared list type takes as an item."""
    return isinstance(item, str) and param is not None and param.type.accepts([item])


def check(command_id: str, params: dict, deferred: frozenset = frozenset(), draft: bool = False) -> None:
    """Refuse a request no handler should see. Raises InvalidParameter (a ValueError).

    ``deferred`` (BUG-291): keys whose value is not known yet (a recipe step's
    OutputRef or face query). They count as given for the unknown-key,
    required-key and rule checks, and their value is not type-checked.
    ``draft`` (BUG-291): a recipe step still being written. Keys it does not give yet
    are not "missing" (a later edit may add them); what is given is checked in full.
    Quantities given as "40 mm" or {"value": 40, "unit": "mm"} are rewritten in ``params``
    as Quantity before any check (BUG-3636/BUG-3691).
    """
    for name, spec_param in SPEC.get(command_id, {}).items():
        if name in params and name not in deferred:
            coerced = value_types.coerce_quantities(spec_param.type, params[name])
            if coerced is not params[name]:
                params[name] = coerced
    for name, value in params.items():
        if name in deferred:
            continue
        found = non_finite(value, name)
        if found:
            raise InvalidParameter(
                f"{command_id}: parameter {found[0]} is not a finite number ({found[1]}); "
                f"NaN and infinity are refused -- give a finite value"
            )
        # BUG-228: a finite but absurd length (1e12 mm) built a valid 1e12 mm box.
        huge = out_of_range(value, name)
        if huge:
            raise InvalidParameter(
                f"{command_id}: parameter {huge[0]} is out of range: {huge[1]:.6g} mm is beyond FoamCAD's "
                f"model-size limit of {MAX_LENGTH_MM:g} mm (10 km); lengths, distances and "
                f"tolerances must be within +/-{MAX_LENGTH_MM:g} mm"
            )

    declared = DECLARED.get(command_id)
    if declared is None:
        return
    unknown = sorted(set(params) - declared)
    if unknown:
        raise InvalidParameter(
            f"{command_id} does not accept parameter(s) {unknown}; "
            f"accepted: {sorted(declared)}"
        )

    # P1 (BUG-227/229/231): every value against its spec type, before a
    # handler iterates a Quantity, hands a dict to FoamCAD as an object name
    # or reads truthiness from a Quantity. None means "absent" for an optional
    # key unless the type refuses it (names and text reach FoamCAD as-is).
    spec = SPEC.get(command_id, {})
    for name, value in params.items():
        if name in deferred:
            continue
        kind = spec[name].type
        if value is None and kind.nullable:
            continue
        if not kind.accepts(value):
            why = kind.reason(value)
            key = why.partition(" must be ")[0]
            if isinstance(value, dict) and key in value:  # BUG-5239: one key is wrong, not the object
                raise InvalidParameter(f"{command_id}: {name}.{why}")
            raise InvalidParameter(
                f"{command_id}: {name} must be {kind.text}; got {_describe(value)}"
                + (f" ({why})" if why else "")
            )
    missing = [name for name, param in spec.items() if param.required and params.get(name) is None]
    if missing and not draft:
        # Each missing key's form too: the handler's own refusal used to say
        # what it wanted ("plane must be XY, XZ or YZ"), not only that it was absent.
        wanted = "; ".join(f"{name} must be {spec[name].type.text}" for name in missing)
        raise InvalidParameter(
            f"{command_id} requires parameter(s) {missing}; given: {sorted(params)}; {wanted}"
        )
    # BUG-265: a key needed on one path only ("angle when mode=distance_angle").
    for rule in RULES.get(command_id, ()):
        why = rule.conflict(params) if draft else rule.violation(params)
        if why:
            raise InvalidParameter(f"{command_id} {why}; given: {sorted(params)}")

    for name in _INDEX_LISTS:
        value = params.get(name)
        if name not in deferred and isinstance(value, (list, tuple)):
            # BUG-2742: an op whose spec also takes 'Obj.FaceN' references in the list (CAD.SPLIT_LINE) keeps them;
            # the spec type above has already refused anything else.
            bad = [item for item in value if not _index(item) and not _declared_reference(spec.get(name), item)]
            if bad:
                raise InvalidParameter(
                    f"{command_id}: {name} must be 1-based integer indices; got {bad[0]!r}"
                )
    for name in _INDEX_SCALARS:
        value = params.get(name)
        if name in deferred:
            continue
        if name == "seed" and command_id.startswith("CFD."):
            continue  # CFD extraction's seed is a point in the fluid, not a face
        if value is not None and not _index(value):
            raise InvalidParameter(
                f"{command_id}: {name} must be a 1-based integer index; got {value!r}")

    for name in _POSITIVE.get(command_id, ()):
        value = params.get(name)
        if name not in deferred and _is_quantity(value) and not float(value.value) > 0.0:
            raise InvalidParameter(
                f"{command_id}: {name} {value} is invalid; it must be a positive length"
            )

    if command_id == "CAD.PRIMITIVE.CREATE":  # F-16-4: a cone may end in a point (0); a torus needs both radii
        torus = str(params.get("kind", "")).lower() == "torus"
        for name in ("radius1", "radius2"):
            value = params.get(name)
            if name in deferred or not _is_quantity(value) or value.value > 0 or (value.value == 0 and not torus):
                continue
            raise InvalidParameter(f"{command_id}: {name} {value} is invalid; it must be a positive length" if torus
                                   else f"{command_id}: {name} must not be negative; got {value}")

    if command_id in _BOOLEAN_OPS:
        base = params.get("base")
        tools = params.get("tools") or ()
        tools = ([tools] if isinstance(tools, str) else list(tools)) + [params.get("tool")]
        if base is not None and str(base) in {str(t) for t in tools if t is not None}:
            raise InvalidParameter(
                f"{command_id}: base and tool are the same object ({base}); "
                f"a boolean needs two different bodies -- pick a different object for tool"
            )


def _same_geometry(a, b) -> bool:
    if len(a.Faces) != len(b.Faces) or len(a.Edges) != len(b.Edges):
        return False
    tol = 1e-6 * max(1.0, abs(a.Volume), abs(a.Area))
    if abs(abs(a.Volume) - abs(b.Volume)) > tol or abs(a.Area - b.Area) > tol:
        return False
    box_a, box_b = a.BoundBox, b.BoundBox
    corners = ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax")
    return all(abs(getattr(box_a, c) - getattr(box_b, c)) <= 1e-6 * max(1.0, box_a.DiagonalLength)
               for c in corners)


def unchanged(command_id: str, params: dict, created: list, document) -> str | None:
    """A refusal message when a must-change op returned its input unchanged."""
    if command_id not in _MUST_CHANGE or document is None:
        return None
    base = document.getObject(str(params.get("base")))
    shape = getattr(base, "Shape", None)
    if shape is None or shape.isNull():
        return None
    for ref in created:
        obj = document.getObject(str(getattr(ref, "identifier", "")))
        result = getattr(obj, "Shape", None)
        group = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
        if group is not None and (group is base or group is base.getParentGeoFeatureGroup()):
            continue  # a PartDesign feature on the base's Body: the Body is edited in place and handled there
        if result is not None and not result.isNull() and _same_geometry(shape, result):
            return (
                f"{command_id}: the result is geometrically identical to {base.Name}; "
                f"nothing would change, so nothing was committed. Check the "
                f"parameters (a shell thicker than the body, every face opened, "
                f"or a body combined with itself all do this)."
            )
    return None
