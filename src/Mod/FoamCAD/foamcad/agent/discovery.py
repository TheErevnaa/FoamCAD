# SPDX-License-Identifier: LGPL-2.1-or-later
"""Runtime capability discovery (Master Plan §15.6, FC10).

§15.6's list, answered for one profile and mode. An agent asks this *before*
proposing anything: "what may I do here, and what will it cost me in review?"

The alternative is an agent that tries and finds out, which §3.10 forbids in
its own words -- "inherited or uncertified behaviour must not be presented as
certified" -- and which in practice means an unattended job discovering at step
40 of 60 that step 41 needed a human.

Pure, and it must be: §14.5 wants FoamStudy and FoamAgent to "reason about it
for safe caching without executing anything", and a discovery that needed a
document could not be asked before a job starts.
"""

from __future__ import annotations

import ast
import inspect
from dataclasses import dataclass

from ..capability.modes import BuildProfile, ModePolicy, OperatingMode
from ..capability.registry import Capability, CapabilityRegistry

#: Every Facade family a runtime binds. The one list the MCP server and the
#: Worker share; `Test/test_mcp_parity.py` holds the GUI's to it as well.
FACADE_FAMILIES = ("cad", "direct", "prep", "cfd", "naming", "param", "publish")


def register_families(facade) -> set:
    """Bind every family in `FACADE_FAMILIES`; returns the operation IDs."""
    bound = set()
    for family in FACADE_FAMILIES:
        bound.update(__import__("foamcad." + family, fromlist=["register_all"]).register_all(facade))
    return bound


def _is_params(node) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "params") or (
        isinstance(node, ast.Name) and node.id in ("params", "p"))


def handler_parameters(handler) -> dict:
    """Parameter names a handler reads, found by reading its source.

    Handlers declare no schema, so this is inferred, not declared: keys read as
    ``params["x"]``, ``params.get("x")`` or ``"x" in params`` in the handler and
    the module-level helpers it calls; ``_require(ctx, "x")`` marks ``x``
    required. Keys read indirectly (a loop over a table of names) are missed.
    ``{"required": [...], "optional": [...]}``, sorted; empty lists when the
    source is unavailable.
    """
    handler = getattr(handler, "func", handler)
    try:
        module = inspect.getmodule(handler)
        tree = ast.parse(inspect.getsource(module))
    except (OSError, TypeError):
        return {"required": [], "optional": []}
    defs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
    functions = {n.name: n for n in defs if n.col_offset == 0}
    line = getattr(getattr(handler, "__code__", None), "co_firstlineno", None)
    start = next((n for n in defs if (n.decorator_list[0] if n.decorator_list else n).lineno == line), None)
    keys, required, pending, seen = set(), set(), [start] if start else [], set()
    while pending:
        function = pending.pop()
        if function.name in seen:
            continue
        seen.add(function.name)
        for node in ast.walk(function):
            if isinstance(node, ast.Subscript) and _is_params(node.value) and isinstance(node.slice, ast.Constant):
                keys.add(node.slice.value)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("get", "pop") \
                    and _is_params(node.func.value) and node.args and isinstance(node.args[0], ast.Constant):
                keys.add(node.args[0].value)
            elif isinstance(node, ast.Compare) and isinstance(node.left, ast.Constant) \
                    and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops) and _is_params(node.comparators[0]):
                keys.add(node.left.value)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_require" \
                    and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                required.add(node.args[1].value)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in functions:
                pending.append(functions[node.func.id])
    required = {k for k in required if isinstance(k, str)}
    return {"required": sorted(required), "optional": sorted(k for k in keys - required if isinstance(k, str))}


def declared_parameters(operation_id: str, handler=None) -> dict:
    """IE-03: an op's parameters from the spec table, the Facade's contract.

    The key set, each key's type, description and default, and which keys are
    required all come from `param_spec.SPEC` (P1), which the Facade enforces.
    ``handler`` is accepted for compatibility and no longer read: the
    handler's ``_require`` calls (``handler_parameters``) only cross-check the
    table in Test/test_param_spec.py. ``{"required", "optional", "input_schema"}``.
    """
    from ..facade.params import DECLARED, RULES, SPEC, json_schema
    keys = DECLARED[operation_id]
    required = sorted(key for key, param in SPEC[operation_id].items() if param.required)
    schema = {"type": "object",
              "properties": {key: json_schema(operation_id, key) for key in sorted(keys)},
              "required": required, "additionalProperties": False}
    rules = RULES.get(operation_id, ())
    if rules:  # BUG-265: the keys needed on one path only
        schema["allOf"] = [rule.schema() for rule in rules]
    out = {"required": required, "optional": sorted(keys - set(required)), "input_schema": schema}
    if rules:
        out["conditional"] = [rule.text for rule in rules]
    return out

@dataclass(frozen=True)
class CapabilityView:
    """What §15.6 requires the runtime to expose, for one operation."""

    operation_id: str
    family: str
    release_class: str

    available: bool
    reason: str

    #: "headless", "gui", "both", or "none" -- §15.4's classification.
    execution: str
    preview: bool
    certified: bool
    automation_safe: bool
    requires_review: bool

    known_limitations: str
    fallback: str

    def to_dict(self) -> dict:
        return {
            "operation_id": self.operation_id,
            "family": self.family,
            "release_class": self.release_class,
            "available": self.available,
            "reason": self.reason,
            "execution": self.execution,
            "preview": self.preview,
            "certified": self.certified,
            "automation_safe": self.automation_safe,
            "requires_review": self.requires_review,
            "known_limitations": self.known_limitations,
            "fallback": self.fallback,
        }


def _execution(capability: Capability) -> str:
    """§15.4: headless, GUI, both, or neither."""
    headless = capability.is_available_headless
    gui = capability.is_available_in_gui
    if headless and gui:
        return "both"
    if headless:
        return "headless"
    if gui:
        return "gui"
    return "none"


def view(capability: Capability, policy: ModePolicy) -> CapabilityView:
    """One operation, seen from one profile and mode.

    `available` is about *this* runtime, not about the operation in the
    abstract. A Worker build has no GUI (§19.5), so a GUI-only operation is
    unavailable there -- and saying so is the whole point: an agent that reads
    "available" from the matrix alone would propose a sketch edit to a headless
    job and find out at execution.
    """
    execution = _execution(capability)
    available = True
    reason = "available"

    if not capability.has_facade_command:
        available, reason = False, (
            "no Facade command: it cannot be reached by automation at all "
            "(Contract A -- the Facade is the only mutation path)"
        )
    elif policy.profile == BuildProfile.WORKER and execution in ("gui", "none"):
        available, reason = False, (
            f"the Worker profile has no GUI (§19.5) and this operation is "
            f"{execution}-only"
        )
    elif execution == "none":
        available, reason = False, "neither GUI nor headless availability declared"
    elif not capability.is_certified:
        # Not unavailable -- usable, but §3.10 forbids calling it certified.
        reason = (
            f"release class {capability.release_class.value}: usable, but not "
            f"certified. §3.10 forbids presenting it as though it were."
        )

    return CapabilityView(
        operation_id=capability.operation_id,
        family=capability.capability_family,
        release_class=capability.release_class.value,
        available=available,
        reason=reason,
        execution=execution,
        preview=capability.preview == "required",
        certified=capability.is_certified,
        automation_safe=capability.is_automation_safe,
        requires_review=capability.requires_human_review,
        known_limitations=capability.known_limitations,
        fallback=capability.fallback,
    )


def discover(
    registry: CapabilityRegistry,
    policy: ModePolicy,
    *,
    family: str | None = None,
    automation_safe_only: bool = False,
    bound: set | None = None,
) -> list[CapabilityView]:
    """§15.6: every operation this runtime exposes, and on what terms.

    `bound` is the set of operation IDs a Facade has actually registered. Pass
    it: the matrix says what *should* exist and the Facade says what does, and
    the difference is exactly what an agent must not discover at run time. An
    unregistered operation reports unavailable rather than certified -- the
    honest failure mode, and the one ADR-FC6-001 relies on for RG4-gated rows.

    Sorted by operation ID, so a discovery response is stable and diffable.
    """
    views: list[CapabilityView] = []
    if family:
        known = sorted({c.capability_family for c in registry})
        if family not in known:
            from .errors import CadApiError, ErrorCode  # noqa: PLC0415

            raise CadApiError(
                ErrorCode.INVALID_INPUT,
                f"Unknown capability family {family!r}; valid families: {', '.join(known)}",
            )
    for capability in registry:
        if family and capability.capability_family != family:
            continue
        item = view(capability, policy)
        if capability.operation_id.startswith(("MESH.", "SOLVER.", "CFD.MESH.", "PHYSICS.")):
            item = CapabilityView(
                **{
                    **item.to_dict(),
                    "available": False,
                    "reason": "Outside CAD modeling and assembly scope: simulation meshing and solvers are excluded (§1)",
                    "family": item.family,
                }
            )
        elif bound is not None and capability.operation_id not in bound:
            item = CapabilityView(
                **{
                    **item.to_dict(),
                    "available": False,
                    "reason": (
                        "declared in the matrix but not registered with this "
                        "Facade: it does not exist in this build"
                    ),
                    "family": item.family,
                }
            )
        if automation_safe_only and not (item.available and item.automation_safe):
            continue
        views.append(item)
    return sorted(views, key=lambda v: v.operation_id)


def summary(views: list[CapabilityView]) -> dict:
    """Counts an agent or a release note can quote."""
    return {
        "total": len(views),
        "available": sum(1 for v in views if v.available),
        "automation_safe": sum(1 for v in views if v.available and v.automation_safe),
        "requires_review": sum(1 for v in views if v.available and v.requires_review),
        "headless": sum(1 for v in views if v.available and v.execution in ("headless", "both")),
        "gui_only": sum(1 for v in views if v.available and v.execution == "gui"),
        "uncertified": sum(1 for v in views if v.available and not v.certified),
        # BUG-2907: the rest of the list, so total = available + unavailable and every listed row is counted.
        "unavailable": sum(1 for v in views if not v.available),
        "uncertified_total": sum(1 for v in views if not v.certified),
        "scope": "available, automation_safe, requires_review, headless, gui_only and uncertified count available "
                 "operations (the foamcad://operations resources); unavailable and uncertified_total count the rest",
    }


def one_line(operation_id: str, handler) -> str:
    """BUG-3540: an operation's one-line summary for the compact capabilities index: the first sentence of its
    handler's docstring, without the operation id in front ("" when there is none)."""
    import re  # noqa: PLC0415

    doc = " ".join(str(getattr(handler, "__doc__", "") or "").split()) if handler is not None else ""
    if not doc:
        return ""
    doc = re.sub(r"^%s(?:\s*\([^)]*\))?\s*[:-]\s*" % re.escape(operation_id), "", doc)
    first = re.split(r"(?<=[.;])\s", doc, maxsplit=1)[0].rstrip(".;")
    return first[:160]


#: Everyday words for operations whose id and summary do not use them, by operation id (or the start of one).
EVERYDAY_WORDS = {
    "CAD.BIM.": "house home building architecture",
    "CAD.BIM.LEVEL": "storey floor",
    "CAD.BIM.OPENING": "window door",
    "CAD.BIM.ROOF": "hip hipped gable pitched sloped verandah veranda porch canopy",
    "CAD.BIM.SPACE": "room",
    "CAD.BIM.STAIRS": "staircase steps",
    "CAD.BIM.STRUCTURE": "floor post pillar foundation verandah veranda porch",
    "CAD.BIM.WALL": "partition",
    "CAD.BOOLEAN.COMMON": "intersect overlap",
    "CAD.BOOLEAN.CUT": "subtract remove difference",
    "CAD.BOOLEAN.FUSE": "join merge unite union add",
    "CAD.CHAMFER": "bevel",
    "CAD.FILLET": "round rounded",
    "CAD.PAD": "extrude gable roof",
    "CAD.POCKET": "recess cut",
    "CAD.PRIMITIVE.CREATE": "box cube block cylinder tube sphere ball cone",
    "CAD.REVOLVE": "lathe turn",
    "CFD.ENCLOSURE.": "wind tunnel air fluid domain far field",
}
_FILLER = frozenset("a an and for in of on or the to with".split())


def search(views: list[CapabilityView], text: str, handlers: dict, summaries: dict) -> list[CapabilityView]:
    """The operations whose id, one-line summary or everyday words hold every word of *text* (any case; a word
    also matches the start of a longer one, and a plural its singular). *summaries*: the read models' own, by id."""
    import re  # noqa: PLC0415

    def words(value):
        return re.findall(r"[^\W_]+", value.lower())

    asked = words(text)
    asked = [w for w in asked if w not in _FILLER] or asked
    asked = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in asked]

    def held(op):
        everyday = " ".join(said for start, said in EVERYDAY_WORDS.items()
                            if op == start or (start.endswith(".") and op.startswith(start)))
        return words(f"{op} {summaries.get(op) or one_line(op, handlers.get(op))} {everyday}")

    found = []
    for v in views:
        have = held(v.operation_id)
        if asked and all(any(h.startswith(w) for h in have) for w in asked):
            found.append(v)
    return found


def compact(views: list[CapabilityView], handlers: dict) -> list[dict]:
    """BUG-3540: the per-op index (id, available, one line) an agent can read in one go; the full rows and each
    op's parameters stay in ``capabilities`` and the foamcad://operations/<ID> resources."""
    return [{"operation_id": v.operation_id, "available": v.available,
             "summary": one_line(v.operation_id, handlers.get(v.operation_id))} for v in views]
