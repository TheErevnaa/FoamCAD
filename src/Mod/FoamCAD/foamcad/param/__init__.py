# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parametric modelling and design variation (Master Plan §14, FC8).

The Parameters workspace (§19.1). A parameter is what FoamStudy moves to make a
design point, so this is the surface an unattended study drives -- which is why
§14.2's metadata is not bookkeeping: `may_change_topology` decides whether a
point can be accepted without a human, and `impact` (§14.5) decides what a
study may reuse from the last one.

Split like `cfd`: `registry.py` and `formula.py` are pure and hold everything
that decides whether a design point is *valid*; `handlers.py` is the adapter
that writes values into a document. A study rejects a point on arithmetic far
more often than on geometry, and that arithmetic must be checkable without a
kernel.

`formula.py` does not use `eval`. See its docstring; the reason is not style.
"""

from .formula import (
    FormulaError,
    dependencies,
    dimension_of,
    evaluate,
    evaluate_typed,
    parse,
)
from .handlers import HANDLERS, ParameterBindingError, register_all
from .registry import (
    Binding,
    BindingKind,
    Parameter,
    ParameterError,
    ParameterRegistry,
    ParameterType,
    check_constraints,
    check_formula,
    new_parameter_id,
    row_errors,
)

__all__ = [
    "HANDLERS",
    "Binding",
    "BindingKind",
    "FormulaError",
    "Parameter",
    "ParameterBindingError",
    "ParameterError",
    "ParameterRegistry",
    "ParameterType",
    "check_constraints",
    "check_formula",
    "dependencies",
    "dimension_of",
    "evaluate",
    "evaluate_typed",
    "new_parameter_id",
    "parse",
    "register_all",
    "row_errors",
]
