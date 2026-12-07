# SPDX-License-Identifier: LGPL-2.1-or-later
"""Structured errors that name the failing step and feature (PLAN-022 R4).

Every failed workflow step, and every failing MCP result, carries an ``error`` block next to the existing fields:

    {code, step_id, step_index, kind, object, inputs, parameters, message, kernel, hint}

``code`` is a stable string from `errors.DOMAIN_CODES`: a domain code (LOFT_SECTIONS_INCOMPATIBLE,
FILLET_RADIUS_TOO_LARGE ...) when the failure is recognised, else the Facade's own code, else INVALID_GEOMETRY. The
classifier reads what a rolled-back command brings back: its message, its legacy ``error_code``, and its artifacts
(``rollback_diagnostics`` with the kernel's ``native_error``, ``failure_detail`` that a handler or the Facade attached
with a ``domain_code`` and ``hint``). Pure Python: no FoamCAD import, so it is tested in plain CPython.
"""

from __future__ import annotations

import re

#: The block's keys, in order.
FIELDS = ("code", "step_id", "step_index", "kind", "object", "inputs", "parameters", "message", "kernel", "hint")

#: Parameters that name the objects a step consumes.
INPUT_KEYS = ("base", "tool", "tools", "sections", "profile", "profiles", "path", "spine", "guides", "target",
              "targets", "objects", "bodies", "body", "source", "sources", "sketch", "shapes", "first", "second",
              "support", "operands", "edges_of", "face", "faces_of", "rails")

#: Parameters that name the object a step builds or changes, after ``name``.
OBJECT_KEYS = ("name", "target", "base", "body", "object", "sketch", "source")

_MISSING = re.compile(
    r"\bno object named\b|\bno object '[^']*' in this document\b|\bis not a shape in this document\b|"
    r"\b(?:Face|Edge|Vertex)\d+ (?:no longer exists|not found)\b|\bno parameter '[^']*'; known:|"
    r"Missing or forward workflow output|\bUnknown (?:object|parameter|checkpoint)\b|\bhas \d+ edges; no edge \[")
#: The name a MISSING_REFERENCE message says is missing ("no object named 'NoSheet' in document ...").
_MISSING_NAME = re.compile(r"\bno object (?:named )?'([^']+)'")
_RANGE = re.compile(r"((?:'[^']*'|\S+) = \S+ is (?:below|above) its (?:minimum|maximum) [-+0-9.eE]*[0-9]\w*)")
_BLEND_HINT = re.compile(r"(?:These edges|This edge) fails? even on (?:their|its) own at (?:radius|size) "
                         r"([^:]+): (.*?)\.(?: The same selection blends at (?:radius|size) ([^.]+?)\.)?(?:\s|$)")
_KERNEL = re.compile(r"(BRep_API: command not done|StdFail_NotDone[^.;]*|Standard_\w+[^.;]*|"
                     r"Segments of a Loft/Pad do not have sufficient separation|"
                     r"Need (?:at least|all)[^.;]*|BRepFill[^.;]*|BRepOffsetAPI[^.;]*|ChFi3d[^.;]*)")
_NAME = re.compile(r"^[A-Za-z_][\w.\-]*$")


def _findings(artifacts, kind="rollback_diagnostics"):
    for artifact in artifacts or ():
        if (artifact or {}).get("kind") == kind:
            payload = artifact.get("payload") or {}
            yield from (payload.get("findings") or [payload])


def _detail(artifacts):
    """The first ``failure_detail`` payload, or {}."""
    return next(iter(_findings(artifacts, "failure_detail")), {}) or {}


def kernel_of(message: str, artifacts=()) -> str | None:
    """The geometry kernel's own message, when the failure has one."""
    detail = _detail(artifacts)
    if detail.get("kernel"):
        return str(detail["kernel"])
    for finding in _findings(artifacts):
        if finding.get("native_error"):
            return str(finding["native_error"])
    match = _KERNEL.search(message or "")
    return match.group(1).strip() if match else None


def classify(command_id: str, message: str, error_code: str = "", artifacts=()) -> tuple[str, str | None]:
    """(code, hint) of a failed step. Never returns an empty code."""
    command_id, message = command_id or "", message or ""
    detail = _detail(artifacts)
    if detail.get("domain_code"):
        return str(detail["domain_code"]), detail.get("hint") or None
    if error_code == "MISSING_REFERENCE" or _MISSING.search(message):
        return "MISSING_REFERENCE", None
    if error_code in ("STALE_REVISION", "SEMANTIC_REVIEW_PENDING", "CANCELLATION_COMPLETE", "BUSY_DOCUMENT",
                      "UNSUPPORTED_OPERATION", "AMBIGUOUS_REFERENCE", "EXPORT_FAILURE"):
        return error_code, None
    match = _RANGE.search(message)
    if match:
        return "PARAM_OUT_OF_RANGE", match.group(1)
    if error_code == "INVALID_INPUT":
        return error_code, None
    if "Both points are equal" in message:  # a zero-length sketch line: the caller's geometry, not the kernel
        return "INVALID_INPUT", ("a line of zero length; a corner radius of half the side leaves no straight edge "
                                 "between the arcs, so leave that line out")
    kernel = kernel_of(message, artifacts)
    blend = command_id.startswith(("CAD.FILLET", "CAD.CHAMFER", "DIRECT.ROUND", "DIRECT.CHAMFER"))
    if blend and (kernel or any(f.get("kind") == "blend_failed_edges" for f in _findings(artifacts))
                  or "failed to recompute" in message):
        code = "CHAMFER_SIZE_TOO_LARGE" if "CHAMFER" in command_id else "FILLET_RADIUS_TOO_LARGE"
        hint = None
        found = _BLEND_HINT.search(message)
        if found:
            hint = f"{found.group(1).strip()} fails on {found.group(2).strip()}"
            if found.group(3):
                hint += f"; the same selection builds at {found.group(3).strip()}"
        return code, hint
    if command_id.startswith("CAD.BOOLEAN") or command_id.startswith("DIRECT.COMBINE"):
        if "has no solids" in message or "no solid" in message:
            if command_id.endswith("CUT"):
                return "BOOLEAN_REMOVES_BODY", "the tool encloses the whole base body, so nothing is left"
            return "BOOLEAN_EMPTY_RESULT", "the operands do not overlap where the operation needs them to"
        if command_id in ("CAD.BOOLEAN.COMMON", "DIRECT.COMBINE.INTERSECT") and "does not overlap" in message:
            # BUG-4544 says an empty common in Subtract's words; the code stays the empty-result one
            return "BOOLEAN_EMPTY_RESULT", "the operands do not overlap where the operation needs them to"
        if "volume was lost" in message:
            return "BOOLEAN_VOLUME_LOSS", None
    if command_id.startswith("CAD.LOFT"):
        if "sufficient separation" in message:
            return "LOFT_STATION_SPACING", "neighbouring sections lie at the same station"
        if re.search(r"all (?:profiles|sections) must be (?:closed|open)|closed or all open|compatib", message, re.I):
            return "LOFT_SECTIONS_INCOMPATIBLE", None
        if kernel or "failed to recompute" in message or "no solid was produced" in message:
            return "LOFT_FAILED", None
    if error_code:
        return error_code, None
    if kernel:
        return "KERNEL_FAILURE", None
    return "INVALID_GEOMETRY", None


def _names(value):
    """Object names in a resolved parameter value ('Obj', 'Obj.Face3', [..], (obj, subs))."""
    if isinstance(value, str):
        head = value.split(".", 1)[0] if "." in value else value
        return [head] if head and _NAME.match(head) else []
    if isinstance(value, (list, tuple)):
        return [name for item in value for name in _names(item)]
    if isinstance(value, dict):
        return [name for key in ("object", "body", "edge", "face") if key in value for name in _names(value[key])]
    return []


def object_of(command_id: str, params: dict, artifacts=()) -> str | None:
    """The document object (or, for PARAM.*, the parameter) the step was building or changing."""
    for finding in _findings(artifacts):
        if finding.get("code") == "TARGET_INVALID" and finding.get("object"):
            return str(finding["object"])
    detail = _detail(artifacts)
    if detail.get("object"):
        return str(detail["object"])
    params = params or {}
    if (command_id or "").startswith("PARAM."):
        # PARAM.CONFIG.* `name` is a configuration, not a parameter (BUG-2975)
        for key in ("parameter",) if command_id.startswith("PARAM.CONFIG.") else ("parameter", "name"):
            if isinstance(params.get(key), str):
                return params[key]
    for key in OBJECT_KEYS:
        names = _names(params.get(key))
        if names:
            return names[0]
    return None


def inputs_of(params: dict, obj: str | None = None) -> list[str]:
    """Names of the objects the step consumes, in parameter order, without the step's own object."""
    seen = []
    for key in INPUT_KEYS:
        for name in _names((params or {}).get(key)):
            if name != obj and name not in seen:
                seen.append(name)
    return seen


def parameters_of(facade, command_id: str, params: dict, names) -> list[str]:
    """Parameters that feed the failing feature: bound to it or to its inputs, or the one a PARAM.* step names."""
    found = []
    if (command_id or "").startswith("PARAM."):
        for key in ("parameter", "name"):
            if isinstance((params or {}).get(key), str):
                found.append(params[key])
                break
        values = (params or {}).get("values")
        if isinstance(values, dict):
            found += [str(k) for k in values if str(k) not in found]
    try:
        from ..param.registry import registry_of  # noqa: PLC0415 - optional: a facade without a registry
        registry = registry_of(facade._regions) if facade is not None else None  # noqa: SLF001
    except Exception:  # noqa: BLE001 - no registry, nothing bound
        registry = None
    wanted = {n for n in names if n}
    if registry is not None and wanted:
        for parameter in registry.parameters.values():
            try:
                bindings = parameter.all_bindings()
            except Exception:  # noqa: BLE001
                bindings = ()
            if any(getattr(b, "object_name", "") in wanted for b in bindings):
                label = parameter.display_name
                if label not in found:
                    found.append(label)
    return found


def error_block(*, step_id, step_index, command_id, message, error_code="", artifacts=(), params=None,
                facade=None, code=None, hint=None, kernel=None) -> dict:
    """The structured ``error`` of one failed step (see the module docstring)."""
    params = params if isinstance(params, dict) else {}
    found_code, found_hint = classify(command_id, message, error_code, artifacts)
    obj = object_of(command_id, params, artifacts)
    missing = _MISSING_NAME.search(message or "") if (code or found_code) == "MISSING_REFERENCE" else None
    if missing:  # BUG-2790: the reference that is missing, not the first object the step names (its source)
        obj = missing.group(1)
    inputs = inputs_of(params, obj)
    return {
        "code": code or found_code,
        "step_id": step_id,
        "step_index": step_index,
        "kind": command_id,
        "object": obj,
        "inputs": inputs,
        # BUG-2818: the step's own parameter keys the message names, then the model parameters feeding it
        "parameters": list(dict.fromkeys([*named_keys(message, params),
                                          *parameters_of(facade, command_id, params, [obj, *inputs])])),
        "message": message or "",
        "kernel": kernel or kernel_of(message, artifacts),
        "hint": hint or found_hint,
    }


#: Tool arguments that hold object names (the `inputs` of a refused tool call).
_CALL_INPUT_KEYS = ("objects", "object", "body", "target", "fit_target", "align_to", "document", "names")

_QUOTED = re.compile(r"['\"]([^'\"]{1,200})['\"]")


def named_keys(message: str, keys) -> list[str]:
    """The keys of *keys* that *message* names as a whole word (``objects[0]`` names ``objects``), in order."""
    found = []
    for key in keys:
        key = str(key)
        if key not in found and re.search(r"(?<![\w.])" + re.escape(key) + r"(?!\w)", message or ""):
            found.append(key)
    return found


def call_error(payload: dict, exc: BaseException | None = None, args: dict | None = None) -> dict:
    """The ``error`` block of a failing MCP call that is not a step outcome (a refused tool call).

    ``step_id`` and the step fields come from the exception or its ``details`` when the refusal was about one recipe
    step (workflow_put's validation), else they are null: the block always has every key.

    BUG-2818: ``parameters`` names the arguments the refusal is about: the ``parameter``/``missing``/``unknown`` of its
    details, every argument key (and, for session_execute/proposal_submit, every operation parameter key) the message
    names, and expected_revision for a STALE_REVISION. ``inputs`` names the objects the call gave that the message
    names, or every object the call gave when the message names none. They stay [] only when there is nothing."""
    details = payload.get("details") or {}
    args = args if isinstance(args, dict) else {}
    message = payload.get("message", "") or ""

    def pick(key):
        value = getattr(exc, key, None) if exc is not None else None
        return value if value is not None else details.get(key)

    block = {key: None for key in FIELDS}
    block.update(code=payload.get("code") or "INTERNAL_FAILURE", message=message, inputs=[], parameters=[])
    for key in ("step_id", "step_index", "kind", "object", "hint", "kernel"):
        block[key] = pick(key)

    parameters = []
    for key in ("parameter", "missing", "unknown"):
        value = details.get(key)
        parameters += [item for item in ([value] if isinstance(value, str) else value or ())
                       if isinstance(item, str) and item not in parameters]
    operation = args.get("params") if isinstance(args.get("params"), dict) else {}
    parameters += [key for key in named_keys(message, [*args, *operation]) if key not in parameters]
    if block["code"] == "STALE_REVISION" and "expected_revision" in args and "expected_revision" not in parameters:
        parameters.append("expected_revision")
    block["parameters"] = parameters

    given, owner = [], {}
    sources = [(key, args.get(key)) for key in _CALL_INPUT_KEYS] + [(key, operation.get(key))
                                                                    for key in INPUT_KEYS + OBJECT_KEYS]
    for key, value in sources:
        for name in _names(value):
            if name not in given:
                given.append(name)
                owner[name] = key
    quoted = set(_QUOTED.findall(message))
    named = [name for name in given if name in quoted or named_keys(message, [name])]
    block["inputs"] = named or given
    # the argument that carried a named object is a parameter of the refusal too (objects=['Nope'] -> objects)
    parameters += [owner[name] for name in named if owner[name] not in parameters]
    return block
