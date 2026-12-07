# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure helpers for the Model workflow panel (no Qt, no FoamCAD).

A recipe's stored step rows are shown as recipe -> group -> steps. The keys
``group``, ``note`` and ``fixed_reference`` are optional on every row.
"""

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def step_label(row):
    """A step's tree label: its note, else its operation ID."""
    return row.get("note") or row.get("command_id") or ""


def step_alias(row, index):
    """The identifier ``suppress`` and output references use (1-based index)."""
    return row.get("step_id") or str(index + 1)


def recipe_tree(recipes):
    """``[(name, recipe, children)]``. A child is ``("step", index, row)`` for an
    ungrouped step, or ``("group", group, [(index, row), ...])``; groups and
    ungrouped steps keep the order in which they first appear."""
    tree = []
    for name, recipe in recipes.items():
        children, groups = [], {}
        for index, row in enumerate(recipe.get("steps", [])):
            group = row.get("group")
            if not group:
                children.append(("step", index, row))  # i18n-ok: a row kind code
                continue
            if group not in groups:
                groups[group] = []
                children.append(("group", group, groups[group]))  # i18n-ok: a row kind code
            groups[group].append((index, row))
        tree.append((name, recipe, children))
    return tree


def _references(value, alias):
    if isinstance(value, dict):
        if value.get("$type") == "output" and value.get("step") == alias:
            return True
        return any(_references(item, alias) for item in value.values())
    if isinstance(value, list):
        return any(_references(item, alias) for item in value)
    return False


def dependents(rows, alias):
    """``[(index, row)]`` of later steps whose parameters use *alias*'s output."""
    return [(index, row) for index, row in enumerate(rows)
            if step_alias(row, index) != alias and _references(row.get("params"), alias)]


def suppress_refusal(rows, alias):
    """The refusal naming each dependent step and its group, or None."""
    found = dependents(rows, alias)
    if not found:
        return None
    names = ", ".join(tr("{label} (step {alias}, group {group})").format(
        label=step_label(row), alias=step_alias(row, index), group=row.get("group") or tr("none"))
        for index, row in found)
    return tr("Step {alias} cannot be suppressed: later steps use its output: {names}. "
              "Retarget them first.").format(alias=alias, names=names)
