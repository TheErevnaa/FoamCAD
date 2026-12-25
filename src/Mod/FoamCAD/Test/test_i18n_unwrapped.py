# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2459: no user-visible string literal in Gui/*.py bypasses the translator (plain CPython).

A literal (or f-string, concatenation, ``%`` / ``.format`` of a literal) shown by a widget text
sink - setText, setToolTip, setWindowTitle, QLabel(...), QPushButton(...), addItem, addRow, a
QMessageBox, a GetResources ``MenuText``/``ToolTip`` ... - never reaches ``i18n.tr`` and so never
changes language. The scan follows the text one step further than the call itself:

- through a local name: ``text = "..."`` and later ``label.setText(text)`` in the same function, or a
  module-level one (``_COLUMNS = ("Name", ...)``, ``setHeaderLabels(list(_COLUMNS))``) anywhere in the
  module - translate those where they are shown (``[tr(c) for c in _COLUMNS]``);
- through Gui helpers: a function whose parameter reaches a sink as it is (``def _status(text):
  dock.setText(text)``) is a sink for that parameter, transitively, also across modules
  (``from .statusbar import user_error``, ``assembly_ui.warn(...)``); status-bar notices
  (``statusbar.notify``) count as display. A marked sink line (a field value, a diagnostic)
  makes no helper.

Wrap it: ``tr("Text")``, or ``tr("Saved {name}").format(name=name)`` for a composite message. A
literal that must stay as it is (a unit, a product name, a value read back by code) carries
``# i18n-ok: <reason>`` on its line. There is no file allowlist.
"""

import ast
import re
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import i18n_extract  # noqa: E402

MARKER = "i18n-ok"

#: sink name -> positional argument indexes that are displayed (None: every positional string)
SINKS = {
    "setText": (0,), "setToolTip": (0,), "setWindowTitle": (0,), "setPlaceholderText": (0,),
    "setStatusTip": (0,), "setWhatsThis": (0,), "setTitle": (0,), "setLabelText": (0,),
    "setInformativeText": (0,), "setDetailedText": (0,), "showMessage": (0,),
    "setSpecialValueText": (0,), "setButtonText": (1,), "setTabText": (1,), "setTabToolTip": (1,),
    "setItemText": (1,), "setHeaderLabels": (0,), "setHorizontalHeaderLabels": (0,),
    "setVerticalHeaderLabels": (0,), "addItems": (0,), "insertItem": (1,), "insertItems": (1,),
    "addTab": (1,), "insertTab": (2,), "addRow": (0,), "addItem": (0,),
    "addAction": None, "addMenu": None, "addSection": None, "addButton": (0,), "setHtml": (0,),
    "setPlainText": (0,), "setToolTipText": (0,), "_foamcad_set_invalid": (0,),
    "QDockWidget": (0,), "QLabel": (0,), "QPushButton": None, "QCheckBox": (0,), "QRadioButton": (0,),
    "QGroupBox": (0,),
    "QAction": None, "QMenu": (0,), "QTableWidgetItem": (0,), "QTreeWidgetItem": (0, 1),
    "QListWidgetItem": None, "QStandardItem": None, "QCommandLinkButton": (0, 1),
    "information": (1, 2), "warning": (1, 2), "question": (1, 2), "critical": (1, 2), "about": (1, 2),
    "QMessageBox": (1, 2), "getText": (1, 2), "getInt": (1, 2), "getDouble": (1, 2), "getItem": (1, 2),
    "getMultiLineText": (1, 2), "getOpenFileName": (1,), "getOpenFileNames": (1,),
    "getSaveFileName": (1,), "getExistingDirectory": (1,),
    # BUG-2459: a GUI-raised message reaches the user through the status line, user_error or a dialog
    "ValueError": (0,), "RuntimeError": (0,), "FieldError": (1,),  # shown beside its field
    # a result's message= reaches the status line / preview label
    "CommandResult": (), "DisplayResult": (), "SimpleNamespace": (),
}
KEYWORDS = {"text", "toolTip", "tooltip", "title", "windowTitle", "caption", "label", "message"}
RESOURCE_KEYS = {"MenuText", "ToolTip", "StatusTip", "WhatsThis"}
#: Gui helpers that display a parameter although no sink above sees it directly: (module, function) -> index
SEED_HELPERS = {("statusbar", "notify"): {0: "text"},
                # BUG-5007: keyword-only; the panel, its help tip and the status bar show them
                ("options_host", "show_options"): {5: "instructions", 11: "prompt"}}
#: helpers that translate a parameter themselves (i18n_extract collects a plain literal there):
#: only a composite (``"Edit " + name``) must be wrapped by the caller
# (module, function) -> {parameter index: name} the callee translates itself: literal arguments there are
# collected by i18n_extract (a show_options title, the labels of a commands_assembly_mates combo).
TRANSLATED_INSIDE = {("options_host", "show_options"): {1: "title"},
                     ("commands_assembly_mates", "_combo"): {3: "items"}}
_WORD = re.compile(r"[A-Za-z]{2,}|\b[A-Za-z]\.[A-Za-z]\.")  # a word, or e.g. / i.e.


_IDENTIFIER = re.compile(r"\S*(?:[A-Za-z0-9]_|[A-Za-z]\.[A-Za-z]{2})\S*")  # angle_deg, FoamCAD_Pull, CAD.FILLET, x.svg


def _texty(value) -> bool:
    """Words a person reads: not the product name, not an identifier, operation id or file name."""
    return isinstance(value, str) and bool(_WORD.search(value.replace("FoamCAD", ""))) \
        and not _IDENTIFIER.fullmatch(value)


def literal(node) -> bool:
    """True when ``node`` is display text built from a string literal without ``tr``."""
    if isinstance(node, ast.Constant):
        return _texty(node.value)
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(v, ast.Constant) and _texty(v.value) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return literal(node.left) or literal(node.right)
    if isinstance(node, ast.IfExp):
        return literal(node.body) or literal(node.orelse)
    if isinstance(node, ast.BoolOp):  # message or "refused"
        return any(literal(v) for v in node.values)
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "str" and node.args:
        return literal(node.args[0])
    if isinstance(node, (ast.List, ast.Tuple)):
        return any(literal(e) for e in node.elts)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
            and node.func.attr in ("format", "join", "strip", "rstrip", "lstrip", "upper", "lower",
                                   "capitalize", "title", "replace"):
        return literal(node.func.value) or (node.func.attr in ("join", "format") and any(
            literal(a) for a in [*node.args, *(k.value for k in node.keywords)]))
    return False


_PASS_METHODS = ("replace", "strip", "rstrip", "lstrip", "upper", "lower", "capitalize", "title", "get",
                 "items", "values", "keys", "copy")
_PASS_CALLS = ("list", "tuple", "sorted", "reversed", "enumerate", "zip", "dict", "set")


def _operands(node):
    """Names a sink argument shows as they are: ``x``, ``x + y``, ``a if c else x``, ``f"{x}"``, ``[x]``,
    ``NAME[key]``, ``NAME.get(key)``, ``"{}".format(x)``, ``", ".join(x)``, ``[c for c in x]``, ``self.attr``
    (``"self.attr"``) and the value of a call (``"()name"``)."""
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
        return ["self." + node.attr]
    if isinstance(node, ast.Subscript):  # a value of the container, not its keys
        return [_value_of(name) for name in _operands(node.value)]
    if isinstance(node, ast.BinOp):
        return _operands(node.left) + _operands(node.right)
    if isinstance(node, ast.IfExp):
        return _operands(node.body) + _operands(node.orelse)
    if isinstance(node, ast.BoolOp):
        return [name for v in node.values for name in _operands(v)]
    if isinstance(node, ast.JoinedStr):
        return [name for v in node.values if isinstance(v, ast.FormattedValue) for name in _operands(v.value)]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [name for e in node.elts for name in _operands(e)]
    if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
        return _operands(node.elt)
    if isinstance(node, ast.Starred):
        return _operands(node.value)
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id in _PASS_CALLS:
            return [name for a in node.args for name in _operands(a)]  # setHeaderLabels(list(_COLUMNS))
        if isinstance(func, ast.Attribute) and func.attr in ("get", "values"):
            return [_value_of(name) for name in _operands(func.value)]
        if isinstance(func, ast.Attribute) and func.attr == "items":
            return [n for name in _operands(func.value) for n in (name, _value_of(name))]
        if isinstance(func, ast.Attribute) and func.attr in _PASS_METHODS:
            return _operands(func.value)
        if isinstance(func, ast.Attribute) and func.attr in ("format", "join"):
            return _operands(func.value) + [name for a in [*node.args, *(k.value for k in node.keywords)]
                                            for name in _operands(a)]
        if isinstance(func, ast.Name) and func.id not in ("tr", "trn", "str", "len", "int", "float", "repr"):
            return ["()" + func.id]
        if isinstance(func, ast.Attribute):  # self.method(), module.describe(...), model.rejected(ref)
            base = func.value.id if isinstance(func.value, ast.Name) else "?"
            return ["()" + base + "." + func.attr]
    return []


def _value_of(name):
    """``NAME[]``: an element (a dict's value) of ``NAME``; ``NAME`` alone is the whole or its keys."""
    return name if name.endswith("[]") or name.startswith("()") else name + "[]"


def _iterated(node):
    """Names whose elements a ``for`` target takes: ``NAME``, ``NAME.items()``, ``enumerate(NAME)``..."""
    return _operands(node)


def _bind(target, sources, alias):
    if isinstance(target, ast.Name):
        alias.setdefault(target.id, set()).update(sources)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            _bind(element, sources, alias)
    elif isinstance(target, ast.Starred):
        _bind(target.value, sources, alias)


def local_aliases(func) -> dict:
    """local name -> the names its value comes from in ``func``: ``x = NAME[k]``, ``for k, x in NAME.items()``,
    ``[x for x in NAME]``, ``prompt = text.strip() or default`` - resolved transitively."""
    alias = {}
    for inner in ast.walk(func):
        if isinstance(inner, ast.Assign):
            for target in inner.targets:
                _bind(target, _operands(inner.value), alias)
        elif isinstance(inner, (ast.AnnAssign, ast.AugAssign)) and inner.value is not None:
            _bind(inner.target, _operands(inner.value), alias)
        elif isinstance(inner, (ast.For, ast.AsyncFor, ast.comprehension)):
            _bind(inner.target, _iterated(inner.iter), alias)
        for target, value, whole in _added(inner):  # lines.append(text): text is shown where lines is
            for name in _operands(target):
                for key in (name, name + "[]"):
                    alias.setdefault(key, set()).update(_operands(value) if not whole else
                                                        [n for o in _operands(value) for n in (o, _value_of(o))])
    changed = True
    while changed:
        changed = False
        for name, sources in alias.items():
            extra = resolve(sources, alias) - sources
            if extra:
                sources |= extra
                changed = True
    return alias


#: list methods that add to a list: method -> (index of the added argument, whether it adds a whole sequence)
_ADDERS = {"append": (0, False), "extend": (0, True), "insert": (1, False)}


def _added(node):
    """``(list, added value, whole sequence?)`` of ``x.append(v)``, ``x.extend(vs)``, ``x.insert(i, v)`` and
    ``x += vs``: text added to a list is shown wherever the list is (``", ".join(lines)``)."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _ADDERS:
        index, whole = _ADDERS[node.func.attr]
        if len(node.args) > index:
            return [(node.func.value, node.args[index], whole)]
    if isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Add) and isinstance(
            node.value, (ast.List, ast.Tuple, ast.ListComp, ast.Name, ast.Call, ast.BinOp, ast.Constant,
                         ast.JoinedStr)):  # lines += [...], text += " more"
        return [(node.target, node.value, True)]
    return []


def resolve(names, alias) -> set:
    out = set(names)
    for name in names:
        if name.endswith("[]"):
            out |= {_value_of(source) for source in alias.get(name[:-2], set())} | alias.get(name, set())
        else:
            out |= alias.get(name, set())
    return out


class Module:
    """One parsed Gui file: its functions (with parameters) and the names it imports from other Gui files."""

    def __init__(self, stem, text):
        self.stem, self.text = stem, text
        self.tree = ast.parse(text, stem)
        self.lines = text.splitlines()
        self.imported = {}  # local name -> (module, function) or (module, None) for a module
        self.external = set()  # names bound by a plain ``import x`` (html, os...): not a Gui function
        self.functions = []  # (key, params, node)
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                self.external.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
            if isinstance(node, ast.ImportFrom) and (node.level or 0) <= 1:
                for alias in node.names:
                    local = alias.asname or alias.name
                    if node.module:
                        self.imported[local] = (node.module.split(".")[-1], alias.name)
                    else:  # from . import statusbar
                        self.imported[local] = (alias.name, None)
            elif isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name == "__init__":
                        self.functions.append(((stem, node.name), self._params(item, True), item))
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                method = bool(node.args.args) and node.args.args[0].arg in ("self", "cls")
                self.functions.append(((stem, node.name), self._params(node, method), node))

    @staticmethod
    def _params(node, method):
        names = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
        return names[1:] if method else names

    def callee(self, call):
        """The (module, function) key a call reaches, as far as names tell."""
        func = call.func
        if isinstance(func, ast.Name):
            target = self.imported.get(func.id)
            return target if target and target[1] else (self.stem, func.id)
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            base = func.value.id
            if base in ("self", "cls"):
                return (self.stem, func.attr)
            target = self.imported.get(base)
            return (target[0] if target and target[1] is None else base, func.attr)
        return None


def display_args(call, module, helpers):
    """``(sink, argument)`` for every argument of ``call`` that is shown to the user."""
    func = call.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
    if name in SINKS:
        wanted = SINKS[name]
        for index, arg in enumerate(call.args):
            if wanted is None or index in wanted:
                yield name, arg
        for keyword in call.keywords:
            if keyword.arg in KEYWORDS:
                yield name, keyword.value
        return
    key = module.callee(call) if module is not None else None
    inside = TRANSLATED_INSIDE.get(key, {})
    for index, pname in inside.items():
        args = call.args[index:index + 1] + [k.value for k in call.keywords if k.arg == pname]
        for arg in args:
            if not isinstance(arg, (ast.Constant, ast.Attribute)) and not _literal_rows(arg):
                yield name, arg  # a command's own title, a literal combo table: collected by the extractor
    params = helpers.get(key)
    if params:
        for index, arg in enumerate(call.args):
            if index in params and index not in inside:
                yield name, arg
        names = set(params.values()) - set(inside.values())
        for keyword in call.keywords:
            if keyword.arg in names:
                yield name, keyword.value


def _literal_rows(node) -> bool:
    """A literal tuple / list of labels or of (label, value) rows."""
    try:
        value = ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError):
        return False
    return isinstance(value, (tuple, list))


def find_helpers(modules) -> dict:
    """(module, function) -> {parameter index: name} for every function that shows a parameter as it is."""
    helpers = {key: dict(value) for key, value in SEED_HELPERS.items()}
    aliases = {}
    changed = True
    while changed:
        changed = False
        for module in modules:
            for key, params, node in module.functions:
                if id(node) not in aliases:
                    aliases[id(node)] = local_aliases(node)
                for call in ast.walk(node):
                    if not isinstance(call, ast.Call):
                        continue
                    for _sink, arg in display_args(call, module, helpers):
                        if any(MARKER in module.lines[n - 1] for n in range(arg.lineno, arg.end_lineno + 1)):
                            continue  # shown raw on purpose: the parameter is not display text
                        for name in resolve(_operands(arg), aliases[id(node)]):
                            if name in params and params.index(name) not in helpers.get(key, {}):
                                helpers.setdefault(key, {})[params.index(name)] = name
                                changed = True
    return helpers


def text_value(node) -> bool:
    """A literal, or a dict / list / tuple holding one (as a key or a value)."""
    if literal(node):
        return True
    if isinstance(node, ast.Dict):
        return any(k is not None and text_value(k) for k in node.keys) or any(text_value(v) for v in node.values)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return any(text_value(e) for e in node.elts)
    return False


def _label_key(key) -> bool:
    """A dict key that is a label (``"Face plane"``, ``"Linear"``), not a field name (``"frames"``)."""
    return isinstance(key, ast.Constant) and _texty(key.value) and (" " in key.value or key.value[:1].isupper())


def returned_text(node) -> bool:
    """A shown function's return value holding text. A returned record (``{"frames": 0, ...}``) counts
    only for a label key or a phrase (``"Rule selection"``), not for its field names or value codes."""
    if isinstance(node, ast.Dict):
        wrapped = {id(c) for call in ast.walk(node) if isinstance(call, ast.Call)
                   and getattr(call.func, "id", "") in ("tr", "trn") for c in ast.walk(call)}
        return any(_label_key(k) for k in node.keys) or any(
            isinstance(v, ast.Constant) and _texty(v.value) and " " in v.value and id(v) not in wrapped
            for v in ast.walk(node))
    if isinstance(node, (ast.Tuple, ast.List)):  # (operation id, {record}): each part by its own rule
        return any(returned_text(e) for e in node.elts)
    return text_value(node)


def shown_text(value, name, shown):
    """The sink that shows ``value`` (bound to ``name``) as it is, or None: the whole of it (a dict's keys
    when iterated) through ``name``, an element / a dict value through ``name[]``."""
    if name in shown:
        whole = (any(_label_key(k) for k in value.keys) if isinstance(value, ast.Dict) else text_value(value))
        if whole:
            return shown[name]
    if name + "[]" in shown:
        parts = (value.values if isinstance(value, ast.Dict) else value.elts
                 if isinstance(value, (ast.List, ast.Tuple, ast.Set)) else [])
        if any(text_value(v) for v in parts):
            return shown[name + "[]"]
    return None


def module_constants(tree) -> dict:
    out = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            target, value = stmt.targets[0], stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            target, value = stmt.target, stmt.value
        else:
            continue
        if text_value(value):
            out[target.id] = value
    return out


def class_attributes(tree) -> list:
    """``(name, value)`` of class-body text attributes and ``self.name = "..."`` assignments."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 \
                        and isinstance(stmt.targets[0], ast.Name) and text_value(stmt.value):
                    out.append((stmt.targets[0].id, stmt.value))
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Attribute) \
                and getattr(node.targets[0].value, "id", "") == "self" and text_value(node.value):
            out.append((node.targets[0].attr, node.value))
    return out


def scan_module(module, helpers, shown_attrs=None) -> list:
    """``[(line, sink, source segment)]`` of every unwrapped display literal in one module."""
    text, lines = module.text, module.lines
    found = {}
    module.nodes = {}  # (line, column) -> the literal node found (for tools that fix them)

    def hit(sink, node):
        first, last = node.lineno, getattr(node, "end_lineno", node.lineno)
        if not any(MARKER in lines[n - 1] for n in range(first, last + 1)):
            found.setdefault((first, node.col_offset), (first, sink, ast.get_source_segment(text, node) or ""))
            module.nodes.setdefault((first, node.col_offset), node)

    def added_text(scope, shown):
        """BUG-2459 round 5: literal text appended / extended / inserted / ``+=``-ed onto a shown list."""
        for inner in ast.walk(scope):
            for target, value, whole in _added(inner):
                sink = next((shown.get(name) or shown.get(name + "[]") for name in _operands(target)
                             if name in shown or name + "[]" in shown), None)
                if sink and (text_value(value) if whole else literal(value)):
                    hit(sink, value)

    def shown_in(scope, alias):
        shown = {}
        for inner in ast.walk(scope):
            if isinstance(inner, ast.Call):
                for sink, arg in display_args(inner, module, helpers):
                    for name in resolve(_operands(arg), alias):
                        shown.setdefault(name, sink)
        return shown

    everywhere = shown_in(module.tree, {})
    for node in ast.walk(module.tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # A local name given literal text, then shown by a sink in the same function: ``text = "..."``,
            # also through ``label = NAME[key]`` or ``for key, label in NAME.items()``.
            shown = shown_in(node, local_aliases(node))
            for name, sink in shown.items():
                everywhere.setdefault(name, sink)
            added_text(node, shown)
            for inner in ast.walk(node):
                if isinstance(inner, ast.Assign) and len(inner.targets) == 1 \
                        and isinstance(inner.targets[0], ast.Name):
                    sink = shown_text(inner.value, inner.targets[0].id, shown)
                    if sink:
                        hit(sink, inner.value)
                elif isinstance(inner, (ast.For, ast.comprehension)) and text_value(inner.iter):
                    # ``for label, widget in (("Count", spin), ...): form.addRow(label, widget)``
                    targets = [n.id for n in ast.walk(inner.target) if isinstance(n, ast.Name)]
                    sink = next((shown.get(t) or shown[t + "[]"] for t in targets if t in shown or t + "[]" in shown),
                                None)
                    if sink:
                        hit(sink, inner.iter)
        if isinstance(node, ast.Call):
            for sink, arg in display_args(node, module, helpers):
                if literal(arg):
                    hit(sink, arg)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value in RESOURCE_KEYS and literal(value):
                    hit(key.value, value)
    # A function whose value is shown (``label.setText(target_text())``, here or from another module): its
    # literal return values, and the locals / module constants it returns (``return _STATES[state][1]``).
    functions = [n for n in ast.walk(module.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    done = set()
    while True:
        calls = {}
        for name, sink in everywhere.items():
            for key in call_keys(module, name) if name.startswith("()") else ():
                calls.setdefault(key, sink)
        todo = []
        for node in functions:
            key = "()%s:%s" % (module.stem, node.name)
            sink = calls.get(key) or (shown_attrs or {}).get(key)
            if sink and id(node) not in done:
                todo.append((node, sink))
        if not todo:
            break
        for node, sink in todo:
            done.add(id(node))
            alias = local_aliases(node)
            returned = set()
            for inner in ast.walk(node):
                if isinstance(inner, ast.Return) and inner.value is not None:
                    if returned_text(inner.value):
                        hit(sink, inner.value)
                    returned |= resolve(_operands(inner.value), alias)
            shown_here = dict.fromkeys(returned, sink)
            added_text(node, shown_here)
            for inner in ast.walk(node):
                if isinstance(inner, ast.Assign) and len(inner.targets) == 1 \
                        and isinstance(inner.targets[0], ast.Name) \
                        and shown_text(inner.value, inner.targets[0].id, shown_here):
                    hit(sink, inner.value)
            for name in returned:
                everywhere.setdefault(name, sink)
    # Module constants (``_COLUMNS = (...)``, ``_STATUS_WORD = {...}``) shown as they are, by name, element or
    # iteration.
    for name, value in module_constants(module.tree).items():
        sink = shown_text(value, name, everywhere)
        if sink:
            hit(sink, value)
    # Class attributes (``pick_hint = "..."``) shown through ``self.pick_hint`` here or in a subclass elsewhere.
    for name, value in class_attributes(module.tree):
        sink = shown_text(value, name, shown_attrs or {}) or shown_text(value, "self." + name, everywhere)
        if sink:
            hit(sink, value)
    module.shown = everywhere
    return sorted(found.values())


def scan_source(text: str, filename: str = "<src>") -> list:
    """Scan one self-contained source text (its own helpers only)."""
    module = Module(Path(filename).stem, text)
    return scan_module(module, find_helpers([module]))


def call_keys(module, name, defs=None) -> list:
    """``["()module:function"]`` a shown call value reaches: ``f()`` (local or imported), ``self.f()``,
    ``mod.f()`` (an imported module); ``obj.f()``: every Gui module that defines a method ``f``."""
    target = name[2:]
    base, _, attr = target.rpartition(".")
    if not base:
        found = module.imported.get(attr)
        return ["()%s:%s" % (found if found and found[1] else (module.stem, attr))]
    if base in ("self", "cls"):
        return ["()%s:%s" % (module.stem, attr)]
    found = module.imported.get(base)
    if found and found[1] is None:
        return ["()%s:%s" % (found[0], attr)]
    if base in module.external:
        return []
    return ["()%s:%s" % (owner, attr) for owner in (defs or {}).get(attr, ())]


def _shown_attributes(modules, helpers) -> dict:
    """``attr`` -> sink for every ``self.attr`` shown as it is anywhere (a subclass may show a base's text);
    ``"()module:function"`` -> sink for every function whose value is shown, from any module."""
    defs = {}
    for module in modules:
        for node in ast.walk(module.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owners = defs.setdefault(node.name, [])
                owners += [] if module.stem in owners else [module.stem]
    out = {}
    for module in modules:
        scan_module(module, helpers)
        for name, sink in module.shown.items():
            if name.startswith("self."):
                out.setdefault(name[5:], sink)
            elif name.startswith("()"):
                for key in call_keys(module, name, defs):
                    out.setdefault(key, sink)
    return out


def load_tree(folder: Path = MODULE / "Gui") -> list:
    return [Module(path.stem, path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.py"))]


def scan_tree(folder: Path = MODULE / "Gui") -> dict:
    modules = load_tree(folder)
    helpers = find_helpers(modules)
    shown_attrs = _shown_attributes(modules, helpers)
    out = {}
    for module in modules:
        rows = scan_module(module, helpers, shown_attrs)
        if rows:
            out[module.stem + ".py"] = rows
    return out


class UnwrappedLiteralTests(unittest.TestCase):
    def test_scanner_flags_and_accepts(self):
        flagged = scan_source(
            'w.setText("Open file")\n'
            'w.setToolTip(f"Saved {n} items")\n'
            'QLabel("Count: " + str(n))\n'
            'box.addRow("Width", spin)\n'
            'res = {"MenuText": "Pull", "Pixmap": "x.svg"}\n'
            'QMessageBox.warning(None, "FoamCAD", "Nothing selected")\n'
            'def f(w, n):\n'
            '    text = "%d walls" % n\n'
            '    w.setText(text)\n'
            'def _status(text):\n'
            '    dock.label.setText("[FoamCAD] " + text)\n'
            'def _say(message, level=0):\n'
            '    _status(message)\n'
            '_say("Pick a face first", level=1)\n'
            '_say(str(message or "no result"))\n'
            'COLUMNS = ("Name", "Value")\n'
            'tree.setHeaderLabels(list(COLUMNS))\n')
        self.assertEqual([row[1] for row in flagged],
                         ["setText", "setToolTip", "QLabel", "addRow", "MenuText", "warning", "setText", "_say",
                          "_say", "setHeaderLabels"])
        clean = scan_source(
            'w.setText(tr("Open file"))\n'
            'w.setToolTip(tr("Saved {n} items").format(n=n))\n'
            'w.setText(str(value))\n'
            'w.setText("")\n'
            'w.setSuffix(" mm")\n'
            'w.setText("mm")  # i18n-ok: unit symbol\n'
            'w.setObjectName("FoamCADOptions")\n'
            'def f(w, n):\n'
            '    text = tr("%d walls") % n\n'
            '    unit = "mm"  # i18n-ok: unit symbol\n'
            '    key = "Pull"\n'
            '    w.setText(text + unit)\n'
            'def _status(text, key):\n'
            '    dock.label.setText(text)\n'
            '_status(tr("Pick a face first"), "pick-face")\n'
            'HEADERS = ("Name", "Value")\n'
            'tree.setHeaderLabels([tr(c) for c in HEADERS])\n')
        self.assertEqual(clean, [])

    def test_scanner_follows_list_append_extend_and_add(self):
        flagged = scan_source(
            'def f(w, n):\n'
            '    lines = []\n'
            '    lines.append("Text")\n'
            '    lines.extend(["More", f"{n} parts"])\n'
            '    lines += ["Tail"]\n'
            '    w.setText("\\n".join(lines))\n')
        self.assertEqual([row[:2] for row in flagged], [(3, "setText"), (4, "setText"), (5, "setText")])
        clean = scan_source(
            'def f(w, n, a, b):\n'
            '    lines = []\n'
            '    lines.append(tr("Text"))\n'
            '    lines.extend([tr("More"), tr("{n} parts").format(n=n)])\n'
            '    lines.append("%s.%s" % (a, b))  # i18n-ok: an identifier\n'
            '    lines += [str(n)]\n'
            '    w.setText("\\n".join(lines))\n')
        self.assertEqual(clean, [])

    def test_scanner_wants_panel_instructions_in_tr(self):
        """BUG-5007: a panel's instructions and prompt, given in the call or kept in a name of the file."""
        head = "from .options_host import show_options\n"
        flagged = scan_source(
            head + 'HINT = "Pick a face, then Done."\n'
            'show_options("Tool", "Tool", fields, run, instructions="Pick the edges to use.")\n'
            'show_options("Tool", "Tool", fields, run, instructions=HINT)\n'
            'show_options("Tool", "Tool", fields, run, prompt=f"Pick the {what}.")\n'
            'class Tool:\n'
            '    instructions = "Pick a body."\n'
            '    def Activated(self):\n'
            '        show_options("Tool", "Tool", fields, run, instructions=self.instructions)\n')
        self.assertEqual([row[:2] for row in flagged], [(n, "show_options") for n in (2, 3, 5, 7)])
        clean = scan_source(
            head + 'HINT = "Pick a face, then Done."\n'
            'show_options("Tool", "Tool", fields, run, instructions=tr("Pick the edges to use."))\n'
            'show_options("Tool", "Tool", fields, run, instructions=tr(HINT), prompt=tr("Pick the %s.") % what)\n')
        self.assertEqual(clean, [])

    def test_labels_and_helps_put_together_are_in_tr(self):
        """BUG-5007: ``OptionField`` translates a label or help the extractor can read whole; one put together with
        ``%``, ``+`` a value, ``format`` or an f-string is translated by its caller."""
        def loose(text):
            tree, lines = ast.parse(text), text.splitlines()
            texts = {n.targets[0].id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
                     and isinstance(n.targets[0], ast.Name) and i18n_extract._str(n.value) is not None}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "OptionField":
                    for value in node.args[1:2] + [k.value for k in node.keywords if k.arg in ("label", "help")]:
                        if None in i18n_extract._either(value, texts) and literal(value) \
                                and not any(MARKER in line for line in lines[value.lineno - 1:value.end_lineno]):
                            yield value.lineno, ast.unparse(value)[:70]

        self.assertEqual([line for line, _ in loose(
            'TAIL = "The end."\n'
            'OptionField("a", "Length", help="Along the edge. " + TAIL)\n'
            'OptionField("a", "Size %s" % name)\n'
            'OptionField("a", tr("Size %s") % name, help=f"The {name} of it")\n')], [3, 4])
        found = [f"Gui/{path.name}:{line}: {text}" for path in sorted((MODULE / "Gui").glob("*.py"))
                 for line, text in loose(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])

    def test_no_unwrapped_user_visible_literal_in_gui(self):
        found = scan_tree()
        report = "\n".join(f"Gui/{name}:{line}: {sink}({segment[:70]})"
                           for name, rows in found.items() for line, sink, segment in rows)
        total = sum(len(rows) for rows in found.values())
        self.assertEqual(total, 0, f"{total} unwrapped display literals (wrap in tr() or mark "
                                   f"'# {MARKER}: <reason>'):\n{report}")


if __name__ == "__main__":
    unittest.main()
