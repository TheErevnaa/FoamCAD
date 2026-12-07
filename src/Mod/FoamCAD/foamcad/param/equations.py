# SPDX-License-Identifier: LGPL-2.1-or-later
"""PM-4: what the Equations grid shows and offers (pure; no FoamCAD, no Qt).

The grid is Name / Formula / Evaluates to over the parameter rows `Facade.parameters()` states. This module
decides the three things the panel must not decide for itself: what a formula would evaluate to *before* it is
committed (the live preview), which words the formula editor completes, and which parameters depend on which
(the dependents view). Committing is `PARAM.REPLACE` / `PARAM.REGISTER`; nothing here writes.
"""

from __future__ import annotations

from . import dimensions as D
from .formula import CONSTANTS, FUNCTIONS, FormulaError, dependencies, evaluate_typed
from .registry import check_formula

_SHOWN_UNIT = D.CANONICAL_UNIT


def _text(value, dims) -> str:
    unit = _SHOWN_UNIT.get(D.name_of(dims), "")
    number = ("%.9g" % value) if isinstance(value, float) else str(value)
    return f"{number} {unit}".strip()


def dependents_of(rows, export_name: str) -> list[str]:
    """Export names of the parameters whose formula reads ``export_name``, directly or through another."""
    graph: dict[str, set[str]] = {}
    for row in rows:
        try:
            graph[row["export_name"]] = dependencies(row["formula"]) if row.get("formula") else set()
        except FormulaError:
            graph[row["export_name"]] = set()
    found: list[str] = []
    queue = [export_name]
    while queue:
        current = queue.pop()
        for name, deps in graph.items():
            if current in deps and name not in found and name != export_name:
                found.append(name)
                queue.append(name)
    return sorted(found)


def preview(rows, export_name: str, formula: str) -> tuple[str, str]:
    """(evaluates to, error) for ``formula`` as the formula of ``export_name`` over the current values.

    The same grammar, dimension and cycle rules the registry enforces (``check_formula``), then the typed
    evaluator over the stored values. ``export_name`` may be '' for a row that does not exist yet.
    """
    formula = (formula or "").strip()
    if not formula:
        return "", ""
    own = next((r for r in rows if r["export_name"] == export_name), None)
    scope = {r["export_name"]: (float(r["value"]), D.vector_of(r.get("dimension", "")))
             for r in rows if r["export_name"] != export_name and _numeric(r)}
    try:
        value, dims = evaluate_typed(formula, scope)
    except (FormulaError, ZeroDivisionError, ValueError, OverflowError, KeyError) as exc:
        problem = check_formula(formula, str((own or {}).get("dimension") or "scalar"), rows, own=export_name)
        return "", problem or str(exc)
    # a new row takes the formula's own dimension; an existing one must keep its dimension
    dimension = str(own.get("dimension") or "scalar") if own is not None else D.name_of(dims)
    problem = check_formula(formula, dimension, rows, own=export_name)
    if problem:
        return "", problem
    return _text(value, dims), ""


def _numeric(row) -> bool:
    try:
        float(row["value"])
    except (TypeError, ValueError):
        return False
    return not isinstance(row["value"], bool)


def equation_rows(rows) -> list[dict]:
    """One grid row per parameter: ``name``, ``export_name``, ``formula``, ``evaluates_to``, ``error``,
    ``driven``, ``dependents`` (export names), ``dimension``."""
    out = []
    for row in rows:
        formula = row.get("formula") or ""
        shown, problem = preview(rows, row["export_name"], formula) if formula else ("", "")
        if formula and not problem:
            shown = _text(float(row["value"]), D.vector_of(row.get("dimension", ""))) if _numeric(row) else shown
        elif not formula:
            shown = _text(float(row["value"]), D.vector_of(row.get("dimension", ""))) if _numeric(row) else str(row.get("value", ""))
        out.append({"name": row.get("display_name", row["export_name"]), "export_name": row["export_name"],
                    "formula": formula, "evaluates_to": shown, "error": problem, "driven": bool(formula),
                    "dependents": dependents_of(rows, row["export_name"]),
                    "dimension": str(row.get("dimension") or "scalar")})
    return out


def completions(rows) -> list[str]:
    """Words the formula editor completes: parameter export names, functions, constants and unit literals."""
    names = sorted(r["export_name"] for r in rows)
    return names + sorted(FUNCTIONS) + sorted(CONSTANTS) + sorted(D.UNITS)


def link_formula(rows, target: str, source: str) -> str:
    """The formula that links ``target``'s value to ``source`` (PM-4's "link values" shortcut).

    Both must be numeric and the same dimension: linking a length to an angle is refused with the reason.
    """
    by_name = {r["export_name"]: r for r in rows}
    for name in (target, source):
        if name not in by_name:
            raise ValueError(f"no parameter {name!r}; known: {sorted(by_name)}")
    if target == source:
        raise ValueError("a parameter cannot be linked to itself")
    a, b = by_name[target], by_name[source]
    if str(a.get("dimension") or "scalar") != str(b.get("dimension") or "scalar"):
        raise ValueError(f"{a.get('display_name', target)} is {a.get('dimension') or 'scalar'} but "
                         f"{b.get('display_name', source)} is {b.get('dimension') or 'scalar'}")
    problem = check_formula(source, str(a.get("dimension") or "scalar"), rows, own=target)
    if problem:
        raise ValueError(problem)
    return source


def new_equation(rows, name: str, formula: str) -> dict:
    """PARAM.REGISTER parameters for a new driven parameter ``name = formula``.

    The dimension is the formula's own (inferred over the existing parameters); the value is what it
    evaluates to now. Raises ValueError with the reason when the name or formula cannot be used.
    """
    name = (name or "").strip()
    formula = (formula or "").strip()
    if not name or not formula:
        raise ValueError("an equation needs a name and a formula")
    scope = {r["export_name"]: (float(r["value"]), D.vector_of(r.get("dimension", ""))) for r in rows if _numeric(r)}
    try:
        value, dims = evaluate_typed(formula, scope)
    except (FormulaError, ZeroDivisionError, ValueError, OverflowError, KeyError) as exc:
        raise ValueError(str(exc)) from None
    dimension = D.name_of(dims)
    if dimension not in D.CANONICAL_UNIT and dimension != "scalar":
        raise ValueError(f"the formula is a {dimension}; equations are scalar, length, angle, area or volume")
    return {"name": name, "dimension": dimension, "formula": formula, "value": float(value)}
