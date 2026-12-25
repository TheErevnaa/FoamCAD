# SPDX-License-Identifier: LGPL-2.1-or-later
"""Formula and constraint evaluation (Master Plan §14.1, §14.2).

§14.1 lists "Expression" and "User-defined formula" as parameter sources, and
§14.2 requires every parameter to carry a formula and constraint expressions.
This is what evaluates them.

**It does not use `eval`, and that is the entire point of the module.** Since
CR-06 (PM-4) the checked syntax tree is walked by an interpreter in this file
(`_Eval`); nothing is compiled or executed by Python.

A formula is a string a user types, saved in a document, and re-evaluated every
time a design point regenerates. `eval("__import__('os').system(...)")` is a
valid Python expression. So a parametric study that evaluates formulas with
`eval` is a study that executes whatever was in the file it opened -- on a
build machine, unattended, under §15.4's automation. §21.4 forbids an
unrestricted Python console in the Standard profile; a formula field that
reaches `eval` is that console with a different label.

So the grammar is a whitelist, checked against the parsed AST before anything
runs. Anything not named here is refused by construction rather than by
sanitising: there is no attribute access, no subscripting, no calls except the
functions below, no comprehensions, no lambdas, no names except parameters.

Unit-aware (CR-06 / PM-4): a number followed by a unit ("10 mm", "45 deg",
"1 in") is a quantity, every value carries a dimension, and `evaluate_typed` /
`dimension_of` refuse "length + angle" and the like. Values are canonical
(millimetres, degrees); see `dimensions.py`.

Pure. No kernel, no document, no imports beyond `ast`, `re` and `math`.
"""

from __future__ import annotations

import ast
import math
import re
from typing import Any

from ..cad.number_text import to_plain
from ..semantic.names import normalize as _normalize
from . import dimensions as D


class FormulaError(ValueError):
    """A formula could not be parsed, or is not allowed, or cannot evaluate."""


#: Functions a formula may call. Deliberately short: each one is here because a
#: dimension calculation plausibly needs it, not because it exists.
FUNCTIONS: dict[str, Any] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "radians": math.radians,
    "degrees": math.degrees,
    "floor": math.floor,
    "ceil": math.ceil,
    "log": math.log,
    "exp": math.exp,
    # PM-4's richer set
    "log10": math.log10,
    "log2": math.log2,
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
    "hypot": math.hypot,
    "trunc": math.trunc,
    "sign": lambda x: (x > 0) - (x < 0),
    "clamp": lambda x, low, high: min(max(x, low), high),
}

#: Constants a formula may name.
CONSTANTS: dict[str, float] = {"pi": math.pi, "e": math.e, "tau": math.tau}

#: Node types the grammar permits. Everything else -- Attribute, Subscript,
#: Lambda, comprehensions, walrus, f-strings, starred args -- is refused.
_ALLOWED_NODES: tuple[type, ...] = (
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.USub,
    ast.UAdd,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
)

#: A formula longer than this is refused before parsing.
#:
#: Not a style rule. `9**9**9**9` is eleven characters and parses instantly;
#: evaluating it hangs the process on an integer nobody can hold. Length alone
#: does not stop that -- `_MAX_POWER` does -- but it bounds what the parser is
#: handed, and an expression this long in a dimension field is a mistake either
#: way. BUG-2733: 4000, not 1000, so a sum of readable full-word names (an add-on's
#: derived parameters) fits.
MAX_LENGTH = 4000

#: Refuse an exponent above this.
#:
#: The one operator in the grammar whose cost is not proportional to its size.
#: Python integers are arbitrary precision, so `2**10000000` is a denial of
#: service typed into a length field. No real dimension formula raises anything
#: to a power above a few.
MAX_POWER = 64


def canonical_name(identifier: str) -> str:
    """The export name a formula identifier stands for (BUG-2303 / BUG-2305).

    Export names are lower_snake_case, so `R`, `Rv`, `Pa` and `r_` mean `r`, `rv`, `pa` and `r`, and a
    parameter may be written the way it was registered (its display name) as well as by its export name.
    """
    if identifier.islower() and identifier.replace("_", "a").isalnum() and not identifier.endswith("_")             and "__" not in identifier:
        return identifier
    try:
        return _normalize(identifier)
    except ValueError:
        return identifier


def _check(node: ast.AST, names: set[str]) -> None:
    """Walk the tree, refusing anything outside the grammar."""
    # BUG-2356: a function name is the function only where it is called; a bare `floor` is a parameter.
    called = {id(n.func) for n in ast.walk(node) if isinstance(n, ast.Call)}
    for child in ast.walk(node):
        if not isinstance(child, _ALLOWED_NODES):
            raise FormulaError(
                f"{type(child).__name__} is not allowed in a formula. "
                f"Formulas are arithmetic over parameters, not Python."
            )
        if isinstance(child, ast.Constant) and not isinstance(
            child.value, (int, float, bool)
        ):
            raise FormulaError(
                f"only numbers are allowed as literals, got "
                f"{type(child.value).__name__}"
            )
        if isinstance(child, ast.Call):
            if not isinstance(child.func, ast.Name):
                raise FormulaError("only named functions may be called")
            if child.func.id not in FUNCTIONS:
                raise FormulaError(
                    f"unknown function {child.func.id!r}; allowed: "
                    f"{sorted(FUNCTIONS)}"
                )
            if child.keywords:
                raise FormulaError("keyword arguments are not allowed in a formula")
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
            if child.id in CONSTANTS or id(child) in called:
                continue
            if child.id.startswith(D.UNIT_PREFIX):
                if child.id[len(D.UNIT_PREFIX):] not in D.UNITS:
                    raise FormulaError(
                        f"unknown unit {child.id[len(D.UNIT_PREFIX):]!r}"
                    )
                continue
            names.add(canonical_name(child.id))
        if isinstance(child, ast.BinOp) and isinstance(child.op, ast.Pow):
            # Checked here rather than at evaluation: by then it has already run.
            right = child.right
            if isinstance(right, ast.Constant) and isinstance(right.value, (int, float)):
                if abs(right.value) > MAX_POWER:
                    raise FormulaError(
                        f"exponent {right.value} exceeds {MAX_POWER}. Python "
                        f"integers are unbounded, so a large power is a hang, "
                        f"not a big number."
                    )


_UNIT_RE = re.compile(
    r"(?<![\w.])(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+)\s*("
    + "|".join(sorted((re.escape(u) for u in D.UNITS), key=len, reverse=True))
    + r")(?![\w(])"
)


def _rewrite_units(text: str) -> str:
    """'10 mm' -> '(10*_unit_mm)': a unit after a number is a multiplier.

    `in` is a Python keyword, so "1 in" cannot be parsed as written; the
    rewrite is also what lets `dependencies` ignore unit names.
    """
    return _UNIT_RE.sub(lambda m: "(%s*%s%s)" % (m.group(1), D.UNIT_PREFIX, m.group(2)), text)


#: BUG-2328: parsed trees and dependency sets by formula text. A registry of 400
#: parameters re-parsed every formula on each command; the text is the whole input,
#: so the memo cannot go stale. Trees are shared and never mutated; sets are copied.
_PARSED: dict[str, ast.Expression] = {}
_DEPENDENCIES: dict[str, frozenset] = {}
_MEMO_LIMIT = 4096


def parse(expression: str) -> ast.Expression:
    """Parse and validate a formula. Returns the tree; raises FormulaError."""
    tree = _PARSED.get(expression) if isinstance(expression, str) else None
    if tree is None:
        tree = _parse(expression)
        if len(_PARSED) >= _MEMO_LIMIT:
            _PARSED.clear()
        _PARSED[expression] = tree
    return tree


def _parse(expression: str) -> ast.Expression:
    if not isinstance(expression, str):
        raise FormulaError(f"a formula must be text, got {type(expression).__name__}")
    text = expression.strip()
    if not text:
        raise FormulaError("a formula cannot be empty")
    if len(text) > MAX_LENGTH:
        raise FormulaError(f"formula exceeds {MAX_LENGTH} characters")
    try:
        if "," in text or ";" in text:  # PLAN-038: 2,5 is 2.5; in the brackets of a function a comma separates
            text = to_plain(text, group="")
        tree = ast.parse(_rewrite_units(text), mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"{expression!r} is not a valid expression: {exc.msg}") from None
    except ValueError as exc:
        raise FormulaError(str(exc)) from None
    _check(tree, set())
    return tree


def dependencies(expression: str) -> set[str]:
    """Which parameters a formula reads (§14.2: formula and dependencies).

    Names that are not functions or constants. The registry uses this to order
    evaluation and to find cycles, so it must be exact: a missed dependency is
    a parameter evaluated against a stale value.
    """
    names = _DEPENDENCIES.get(expression) if isinstance(expression, str) else None
    if names is None:
        found: set[str] = set()
        _check(parse(expression), found)
        names = frozenset(found)
        if len(_DEPENDENCIES) >= _MEMO_LIMIT:
            _DEPENDENCIES.clear()
        _DEPENDENCIES[expression] = names
    return set(names)


_IDENTIFIER_RE = re.compile(r"(?<![\w.])[^\W\d]\w*(?![\w])")


def rename_identifier(expression: str, old: str, new: str) -> str:
    """`expression` with every reference to parameter `old` (an export name) written as `new` (BUG-2331).

    A reference is an identifier that `dependencies` reads as `old` (its export name or a spelling that
    normalises to it); a called function, the constants and the unit after a number are left alone.
    """
    units = [m.span(2) for m in _UNIT_RE.finditer(expression)]

    def swap(match):
        word = match.group(0)
        if (word in CONSTANTS or canonical_name(word) != old
                or any(a <= match.start() < b for a, b in units)
                or expression[match.end():].lstrip().startswith("(")):
            return word
        return new

    return _IDENTIFIER_RE.sub(swap, expression)




# ---------------------------------------------------------------- evaluation
#
# A tree-walking interpreter over the whitelisted AST. Three modes share it:
#   "lenient"  plain numbers, no dimension checks (constraints, legacy callers)
#   "typed"    (value, dimension) pairs; mismatches are refused
#   "dims"     dimensions only, no arithmetic: used when a formula is defined,
#              so "width / (x - 1)" cannot fail at definition on a zero


#: name -> (min args, max args)
_ARITY: dict[str, tuple[int, int]] = {
    "abs": (1, 1), "min": (1, 99), "max": (1, 99), "round": (1, 2),
    "sqrt": (1, 1), "sin": (1, 1), "cos": (1, 1), "tan": (1, 1),
    "asin": (1, 1), "acos": (1, 1), "atan": (1, 1), "atan2": (2, 2),
    "radians": (1, 1), "degrees": (1, 1), "floor": (1, 1), "ceil": (1, 1),
    "log": (1, 2), "exp": (1, 1),
    "log10": (1, 1), "log2": (1, 1), "sinh": (1, 1), "cosh": (1, 1), "tanh": (1, 1),
    "hypot": (1, 99), "trunc": (1, 1), "sign": (1, 1), "clamp": (3, 3),
}

_ZERO = D.SCALAR

#: BUG-600: a bare number literal next to one of these takes its dimension, read in the
#: canonical (document) unit FoamCAD stores it in -- mm, deg, mm2, mm3 -- as SolidWorks reads a
#: bare number in an equation in the document's units. A mixed dimension (length*angle) has
#: no single unit to read it in, and a computed scalar (a ratio parameter) never adopts.
_ADOPTS = (D.LENGTH, D.ANGLE, D.AREA, D.VOLUME)


class _Eval:
    def __init__(self, text: str, scope: dict[str, Any], mode: str) -> None:
        self.text = text
        self.scope = scope
        self.check = mode != "lenient"
        self.calc = mode != "dims"
        self.mode = mode

    # -- helpers ---------------------------------------------------------

    def _fail(self, message: str):
        raise FormulaError(f"{self.text!r}: {message}")

    def _same(self, left, right, verb: str):
        if self.check and left != right:
            hint = ""
            if _ZERO in (left, right):
                hint = " (write the unit on a bare number, e.g. '10 mm')"
            self._fail(
                f"cannot {verb} {D.name_of(left)} and {D.name_of(right)}{hint}"
            )

    def _adopt(self, lnode, ld, rnode, rd):
        """(ld, rd) with a bare literal on one side taking the other side's dimension (BUG-600)."""
        if self.check and ld != rd:
            if rd == _ZERO and ld in _ADOPTS and self._const(rnode) is not None:
                return ld, ld
            if ld == _ZERO and rd in _ADOPTS and self._const(lnode) is not None:
                return rd, rd
        return ld, rd

    def _adopt_all(self, nodes, dims):
        """Bare literals among several arguments take the one adoptable dimension the others share."""
        if not self.check:
            return dims
        found = {d for n, d in zip(nodes, dims) if not (d == _ZERO and self._const(n) is not None)}
        if len(found) == 1 and next(iter(found)) in _ADOPTS:
            return [next(iter(found))] * len(dims)
        return dims

    def _const(self, node):
        """A literal number for an exponent, when dimensions are tracked."""
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            inner = self._const(node.operand)
            if inner is not None:
                return -inner if isinstance(node.op, ast.USub) else inner
        return None

    # -- walk ------------------------------------------------------------

    def run(self, node):
        method = getattr(self, "_" + type(node).__name__, None)
        if method is None:  # pragma: no cover - _check refused it already
            self._fail(f"{type(node).__name__} is not allowed")
        return method(node)

    def _Expression(self, node):
        return self.run(node.body)

    def _Constant(self, node):
        return node.value, _ZERO

    def _Name(self, node):
        name = node.id
        if name.startswith(D.UNIT_PREFIX):
            factor, dims = D.UNITS[name[len(D.UNIT_PREFIX):]]
            return (factor if self.calc else 1.0), (dims if self.check else _ZERO)
        if name in CONSTANTS:
            return CONSTANTS[name], _ZERO
        entry = self.scope[canonical_name(name)]
        if self.check:
            return entry
        return entry, _ZERO

    def _UnaryOp(self, node):
        value, dims = self.run(node.operand)
        if isinstance(node.op, ast.Not):
            return (not value if self.calc else True), _ZERO
        if isinstance(node.op, ast.USub):
            return (-value if self.calc else value), dims
        return value, dims

    def _BinOp(self, node):
        left, ld = self.run(node.left)
        op = node.op
        if isinstance(op, ast.Pow):
            return self._pow(node, left, ld)
        right, rd = self.run(node.right)
        calc = self.calc
        if isinstance(op, (ast.Add, ast.Sub)):
            ld, rd = self._adopt(node.left, ld, node.right, rd)
            self._same(ld, rd, "add" if isinstance(op, ast.Add) else "subtract")
            if not calc:
                return 1.0, ld
            return (left + right if isinstance(op, ast.Add) else left - right), ld
        if isinstance(op, ast.Mult):
            return (left * right if calc else 1.0), D.add(ld, rd)
        if isinstance(op, ast.Div):
            return (left / right if calc else 1.0), D.sub(ld, rd)
        if isinstance(op, ast.FloorDiv):
            self._same(ld, rd, "divide")
            return (left // right if calc else 1.0), _ZERO
        if isinstance(op, ast.Mod):
            self._same(ld, rd, "take the remainder of")
            return (left % right if calc else 1.0), ld
        self._fail(f"{type(op).__name__} is not allowed")  # pragma: no cover

    def _pow(self, node, left, ld):
        right, rd = self.run(node.right)
        if self.check and rd != _ZERO:
            self._fail(f"an exponent must be dimensionless, not {D.name_of(rd)}")
        dims = _ZERO
        if self.check and ld != _ZERO:
            n = self._const(node.right)
            if n is None or float(n) != int(n):
                self._fail(
                    f"a {D.name_of(ld)} can only be raised to a whole-number "
                    f"literal power"
                )
            dims = D.scale(ld, int(n))
        if not self.calc:
            return 1.0, dims
        if abs(right) > MAX_POWER:
            self._fail(f"exponent {right} exceeds {MAX_POWER}")
        result = left ** right
        if isinstance(result, complex):
            self._fail("a negative base cannot take a fractional power")
        return result, dims

    def _Compare(self, node):
        left, ld = self.run(node.left)
        lnode = node.left
        result = True
        for op, comparator in zip(node.ops, node.comparators):
            right, rd = self.run(comparator)
            ld, rd = self._adopt(lnode, ld, comparator, rd)
            self._same(ld, rd, "compare")
            if self.calc:
                if isinstance(op, ast.Eq):
                    ok = left == right
                elif isinstance(op, ast.NotEq):
                    ok = left != right
                elif isinstance(op, ast.Lt):
                    ok = left < right
                elif isinstance(op, ast.LtE):
                    ok = left <= right
                elif isinstance(op, ast.Gt):
                    ok = left > right
                else:
                    ok = left >= right
                result = result and ok
            left, ld, lnode = right, rd, comparator
        return (result if self.calc else True), _ZERO

    def _BoolOp(self, node):
        is_and = isinstance(node.op, ast.And)
        dims = None
        value = None
        for operand in node.values:
            value, d = self.run(operand)
            if dims is not None:
                self._same(dims, d, "combine")
            dims = d
            if self.calc and (bool(value) != is_and):
                break
        return (value if self.calc else True), dims

    def _IfExp(self, node):
        test, _ = self.run(node.test)
        if not self.calc:
            body, bd = self.run(node.body)
            other, od = self.run(node.orelse)
            self._same(bd, od, "choose between")
            return 1.0, bd
        chosen, skipped = (node.body, node.orelse) if test else (node.orelse, node.body)
        value, dims = self.run(chosen)
        if self.check:
            _, other = _Eval(self.text, self.scope, "dims").run(skipped)
            self._same(dims, other, "choose between")
        return value, dims

    def _Call(self, node):
        name = node.func.id
        low, high = _ARITY[name]
        if not low <= len(node.args) <= high:
            self._fail(f"{name}() takes {low}..{high} arguments, got {len(node.args)}")
        args = [self.run(a) for a in node.args]
        values = [a[0] for a in args]
        dims = [a[1] for a in args]
        calc = self.calc
        fn = FUNCTIONS[name]

        if name in ("abs", "floor", "ceil", "trunc"):
            return (fn(values[0]) if calc else 1.0), dims[0]
        if name == "sign":
            return (fn(values[0]) if calc else 1.0), _ZERO
        if name in ("hypot", "clamp", "min", "max"):
            dims = self._adopt_all(node.args, dims)
        if name in ("hypot", "clamp"):
            for d in dims[1:]:
                self._same(dims[0], d, "combine")
            return (fn(*values) if calc else 1.0), dims[0]
        if name == "round":
            if len(args) == 2 and self.check and dims[1] != _ZERO:
                self._fail("round()'s digits must be dimensionless")
            return (fn(*values) if calc else 1.0), dims[0]
        if name in ("min", "max"):
            for d in dims[1:]:
                self._same(dims[0], d, "compare")
            return (fn(*values) if calc else 1.0), dims[0]
        if name == "sqrt":
            out = _ZERO
            if self.check:
                if dims[0][0] % 2 or dims[0][1] % 2:
                    self._fail(f"sqrt of {D.name_of(dims[0])} has no whole dimension")
                out = (dims[0][0] // 2, dims[0][1] // 2)
            return (fn(values[0]) if calc else 1.0), out
        if name in ("sin", "cos", "tan"):
            x = values[0]
            if self.check:
                if dims[0] not in (D.ANGLE, _ZERO):
                    self._fail(f"{name}() takes an angle, not {D.name_of(dims[0])}")
                if dims[0] == D.ANGLE and calc:
                    x = math.radians(x)  # canonical angles are degrees
            return (fn(x) if calc else 1.0), _ZERO
        if name in ("asin", "acos", "atan"):
            if self.check and dims[0] != _ZERO:
                self._fail(f"{name}() takes a dimensionless value, not {D.name_of(dims[0])}")
            if not calc:
                return 1.0, D.ANGLE if self.check else _ZERO
            out = fn(values[0])
            return (math.degrees(out), D.ANGLE) if self.check else (out, _ZERO)
        if name == "atan2":
            self._same(dims[0], dims[1], "take atan2 of")
            if not calc:
                return 1.0, D.ANGLE if self.check else _ZERO
            out = fn(values[0], values[1])
            return (math.degrees(out), D.ANGLE) if self.check else (out, _ZERO)
        if name == "radians":
            if self.check and dims[0] not in (D.ANGLE, _ZERO):
                self._fail(f"radians() takes an angle, not {D.name_of(dims[0])}")
            return (fn(values[0]) if calc else 1.0), _ZERO
        if name == "degrees":
            if self.check and dims[0] != _ZERO:
                self._fail(f"degrees() takes radians (dimensionless), not {D.name_of(dims[0])}")
            return (fn(values[0]) if calc else 1.0), (D.ANGLE if self.check else _ZERO)
        # log, exp
        if self.check and any(d != _ZERO for d in dims):
            self._fail(f"{name}() takes dimensionless values")
        return (fn(*values) if calc else 1.0), _ZERO


def _run(expression: str, scope: dict, mode: str):
    tree = parse(expression)
    missing = {name for name in dependencies(expression) if name not in scope}  # BUG-2328: no O(P) set(scope)
    if missing:
        raise FormulaError(
            f"{expression!r} refers to {sorted(missing)}, which "
            f"{'is' if len(missing) == 1 else 'are'} not defined"
        )
    try:
        result = _Eval(expression, scope, mode).run(tree)
        if mode != "dims" and isinstance(result[0], float) and not math.isfinite(result[0]):  # F-12-14
            raise FormulaError(f"{expression!r} gives no finite number")
        return result
    except FormulaError:
        raise
    except ZeroDivisionError:
        raise FormulaError(f"{expression!r} divides by zero") from None
    except Exception as exc:  # noqa: BLE001 - a bad formula is a user error
        raise FormulaError(f"{expression!r} could not be evaluated: {exc}") from None


def evaluate(expression: str, values: dict[str, Any]) -> Any:
    """Evaluate a formula against plain parameter values (no dimension checks).

    `values` maps export name to value. A name the formula reads and `values`
    does not have is an error, not a zero: silently substituting a default is
    how a dimension becomes wrong without anything looking wrong.
    """
    return _run(expression, values, "lenient")[0]


def evaluate_typed(expression: str, scope: dict[str, tuple]) -> tuple:
    """Evaluate against `{name: (value, dims)}`; returns `(value, dims)`.

    Raises FormulaError on a dimension mismatch ("length + angle"). Values are
    canonical (mm, deg); unit literals in the text are converted to those.
    """
    return _run(expression, scope, "typed")


def dimension_of(expression: str, dims: dict[str, tuple]) -> tuple:
    """The dimension a formula has, given its names' dimensions; no arithmetic.

    This is the definition-time check: it refuses a mismatch without needing
    the values to be evaluable.
    """
    # BUG-2328: only the names the formula reads, not every parameter's dimension per call.
    needed = {k: (1.0, dims[k]) for k in dependencies(expression) if k in dims}
    return _run(expression, needed, "dims")[1]
