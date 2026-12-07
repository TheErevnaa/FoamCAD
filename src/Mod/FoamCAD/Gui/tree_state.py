# SPDX-License-Identifier: LGPL-2.1-or-later
"""PM-1/2/3 (Q04): how the feature tree shows rollback, suppression and error states.

Pure presentation over `foamcad.cad.browser.FeatureNode` (no Qt, no FoamCAD), so the same wording is
unit-tested here and used by the Feature Browser dock and the native tree's commands. Icons are stock
FoamCAD ones, resolved through `icon_map`.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: state kind -> (icon_map key, short status word)
_STATES = {
    "error": ("tree_error", "ERROR"),
    "blocked": ("tree_blocked", "BLOCKED"),
    "suppress": ("tree_suppressed", "SUPPRESSED"),
    "rollback": ("tree_rolled_back", "ROLLED BACK"),
    "busy": ("refresh", "WORKING"),  # PLAN-019 P3: a background job will write this feature
}


def state_icon_key(kind: str) -> str | None:
    """The icon_map key for a state, None for a healthy feature."""
    return _STATES.get(kind, (None, ""))[0]


def _name(model, name: str) -> str:
    node = model.get(name) if model is not None else None
    return (node.label or node.name) if node is not None else name


def status_text(node, model=None) -> str:
    """The Status column: the state word and the feature responsible, else the existing touched/ok text."""
    if node.state in _STATES:
        word = tr(_STATES[node.state][1])
        if node.state == "error":
            return f"{word}: {node.state_reason or node.error}"
        root = _name(model, node.state_root) if node.state_root else ""
        if root and root != (node.label or node.name):
            return tr("{word} by {root}").format(word=word, root=root)
        return word
    if not node.is_valid:
        return tr("FAILED: {error}").format(error=node.error)
    return tr("touched") if node.is_touched else tr("ok")


def tooltip(node, model=None) -> str:
    """The row tooltip: names the failing reason and the upstream cause (PM-3)."""
    label = node.label or node.name
    if node.state == "error":
        lines = [tr("{label} failed to rebuild.").format(label=label),
                 tr("Reason: {reason}").format(reason=node.state_reason or node.error)]
        if node.state_cause:
            lines.append(tr("Caused by: {cause}").format(cause=node.state_cause))
        lines.append(tr("Use Fix to edit the failing parameter or reattach the reference; everything behind it "
                        "recomputes together."))
        return "\n".join(lines)
    root = _name(model, node.state_root) if node.state_root else ""
    if node.state == "blocked":
        lines = [tr("{label} cannot compute because {root} failed.").format(
                     label=label, root=root or tr("a feature before it")),
                 tr("Reason: {reason}").format(reason=node.state_reason) if node.state_reason else ""]
        if node.state_cause:
            lines.append(tr("Caused by: {cause}").format(cause=node.state_cause))
        return "\n".join(line for line in lines if line)
    if node.state == "suppress":
        if root and root != label:
            return tr("{label} is suppressed with {root}; it keeps its definition but is not computed. "
                      "Unsuppress to rebuild it.").format(label=label, root=root)
        return tr("{label} is suppressed; it keeps its definition but is not computed. "
                  "Unsuppress to rebuild it.").format(label=label)
    if node.state == "rollback":
        return tr("{label} is after the rollback bar, so it is not computed. "
                  "Roll forward to compute it again.").format(label=label)
    return ""


def bar_text(bar, model=None) -> str:
    """The text of the rollback-bar row, or '' when there is no bar."""
    if not bar:
        return ""
    where = tr("after") if bar.get("position", "after") == "after" else tr("before")
    return tr("ROLLBACK BAR: {where} {name} - later features are not computed").format(
               where=where, name=_name(model, bar['root']))


def bar_row_index(model, bar) -> int | None:
    """Index in `model.nodes` after which the bar row is drawn (None: no bar, or its feature is gone)."""
    if not bar:
        return None
    names = [n.name for n in model.nodes]
    if bar["root"] not in names:
        return None
    at = names.index(bar["root"])
    if bar.get("position", "after") == "before":
        return at - 1
    return at


def actions_for(node, bar=None) -> list[str]:
    """Context-menu actions for one feature, in menu order."""
    actions = ["rollback"]
    if bar:
        actions.append("roll_forward")
    if node.state == "suppress" and node.state_root == node.name:
        actions.append("unsuppress")
    elif node.state in ("ok", "error"):
        actions.append("suppress")
    if node.state == "error":
        actions.insert(0, "fix")
    return actions


#: (value, label) for the "when a rebuild fails" choice every history command takes (``on_failure``).
ON_FAILURE_CHOICES = (
    ("mark", "Keep the feature as an error state"),
    ("refuse", "Refuse the command (keep the previous model)"),
)
ON_FAILURE_TIP = ("What happens when a feature cannot rebuild after the command: 'Keep the feature as an error "
                  "state' commits and marks it (and what follows it) so you can fix it; 'Refuse' undoes the whole "
                  "command and leaves the model as it was.")


def split_top_level(text: str) -> list[str]:
    """Split on commas that are not inside brackets, braces, parentheses or quotes."""
    parts, depth, quote, current = [], 0, "", []
    for char in text:
        if quote:
            current.append(char)
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
            current.append(char)
        elif char in "[{(":
            depth += 1
            current.append(char)
        elif char in "]})":
            depth -= 1
            current.append(char)
        elif char == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


_UNITS = ("mm", "deg", "cm", "m", "in", "rad", "ratio")


def parse_value(text: str):
    """One value of the Insert dialog's parameter line: JSON, ``12 mm`` (a Quantity) or plain text."""
    import json  # noqa: PLC0415
    import re  # noqa: PLC0415

    text = text.strip()
    match = re.fullmatch(r"([-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)\s*([A-Za-z]+)", text)
    if match and match.group(2) in _UNITS:
        from foamcad.facade import Quantity  # noqa: PLC0415

        return Quantity(float(match.group(1)), match.group(2))
    try:
        return json.loads(text)
    except ValueError:
        return text.strip("'\"")


def parse_insert_params(text: str) -> dict:
    """``edges=[5], distance=1 mm, name=Chamfer`` -> {"edges": [5], "distance": Quantity(1, mm), "name": "Chamfer"}.

    Raises ValueError naming the piece that is not ``key=value``.
    """
    found: dict = {}
    for piece in split_top_level(text or ""):
        key, equals, value = piece.partition("=")
        if not equals or not key.strip().replace("_", "").isalnum():
            raise ValueError(tr("{piece!r} is not key=value (example: edges=[5], distance=1 mm)").format(piece=piece))
        found[key.strip()] = parse_value(value)
    return found


def insertable_operations(declared, registered, admitted) -> list[str]:
    """Operations CAD.HISTORY.INSERT accepts: in-document modelling operations that take a ``base``."""
    return sorted(op for op in declared
                  if "base" in declared[op] and op in registered and op in admitted
                  and not op.startswith(("CAD.HISTORY.", "CAD.BATCH", "CAD.FEATURE.")))


#: Menu entries every feature offers after `actions_for`: the bar on its other side, and PM-1's insert.
EXTRA_ACTIONS = ("rollback_before", "insert")

ACTION_TEXT = {
    "rollback": "Roll back to here",
    "roll_forward": "Roll forward (compute all)",
    "suppress": "Suppress",
    "unsuppress": "Unsuppress",
    "fix": "Fix...",
    "insert": "Insert feature here...",
    "rollback_before": "Roll back to before here",
}


def summary(model) -> str:
    """The Feature Browser status line."""
    parts = [tr("{count} feature(s) in {document}").format(count=len(model), document=model.document)]
    errors = [n for n in model.nodes if n.state == "error"]
    blocked = [n for n in model.nodes if n.state == "blocked"]
    suppressed = [n for n in model.nodes if n.state == "suppress"]
    rolled = [n for n in model.nodes if n.state == "rollback"]
    failed = [n for n in model.failed if n.state not in ("error", "blocked")]
    parts.append(tr("{count} failed").format(count=len(errors) + len(failed)))
    if blocked:
        parts.append(tr("{count} blocked").format(count=len(blocked)))
    if suppressed:
        parts.append(tr("{count} suppressed").format(count=len(suppressed)))
    if rolled:
        parts.append(tr("{count} rolled back").format(count=len(rolled)))
    parts.append(tr("{count} awaiting recompute").format(count=len(model.touched)))
    return ", ".join(parts)


def repairable_parameters(node) -> list:
    """Numeric parameters the Fix dialog offers: the dimensions of the failing feature."""
    wanted = ("Radius", "Size", "Length", "Distance", "Diameter", "Depth", "Angle", "Thickness", "Value", "Offset")
    return [p for p in node.parameters if p.name in wanted]
