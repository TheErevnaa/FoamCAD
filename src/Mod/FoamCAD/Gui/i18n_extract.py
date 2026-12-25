# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-6: string extraction for FoamCAD's GUI -> Qt Linguist ``.ts`` files.

``lupdate`` reads C++, QML and JavaScript, not FoamCAD's Python, and its labels
live in data (the ribbon spec) rather than in call sites. This extractor reads
the same sources a translator needs and writes the standard TS 2.1 XML that
Qt Linguist and ``lrelease`` accept:

* every tab, group, button and menu-entry label of ``Gui/ribbon_spec.py``;
* every setting label of ``Gui/preferences_page.py``;
* every ``tr("...")`` / ``i18n.tr("...")`` / ``QT_TRANSLATE_NOOP("ctx", "...")``
  call with a literal first argument under ``Gui/``.

Updating keeps existing translations, adds new sources as ``unfinished`` and
keeps a removed source's translation as ``vanished`` (lupdate's behaviour)::

    python Gui/i18n_extract.py --update de      # create or refresh Resources/translations/FoamCAD_de.ts
    python Gui/i18n_extract.py --check de       # exit 1 if the catalogue misses a source
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

MODULE = Path(__file__).resolve().parents[1]
TRANSLATIONS = MODULE / "Resources" / "translations"
CONTEXT = "FoamCAD"
LOCALES = {"de": "de_DE", "fr": "fr_FR", "es": "es_ES", "it": "it_IT", "pt": "pt_PT", "ja": "ja_JP",
           "zh": "zh_CN", "ru": "ru_RU", "pl": "pl_PL", "cs": "cs_CZ"}
_TR_NAMES = {"tr", "_tr"}


def _add(messages, context, source, where):
    if isinstance(source, str) and source.strip():
        bucket = messages.setdefault((context, source), [])
        if where not in bucket:
            bucket.append(where)


def _ribbon(messages):
    sys.path.insert(0, str(MODULE))
    from Gui.i18n import LABEL_MEANINGS, message_key
    from Gui.ribbon_spec import RIBBON_SPEC

    where = "../Gui/ribbon_spec.py"
    for tab in RIBBON_SPEC:
        _add(messages, CONTEXT, tab.label, where)
        for group in tab.groups:
            _add(messages, CONTEXT, group.label, where)
            for button in group.buttons:
                for item in (button, *button.menu):  # BUG-5017: two tools may share a label and mean different things
                    _add(messages, CONTEXT, message_key(item.label, LABEL_MEANINGS.get(item.action)), where)


def _purposes(messages):
    """PLAN-034 D16: the purpose line of every tool (``tool_guidance.PURPOSE``), shown as ``tr(purpose)`` in the
    ribbon tip, the Options panel heading and the F1 box."""
    sys.path.insert(0, str(MODULE))
    from Gui.tool_guidance import PURPOSE

    for line in PURPOSE.values():
        _add(messages, CONTEXT, line, "../Gui/tool_guidance.py")


def _impact_flags(messages):
    """F-12-20: the steps a parameter's change can reach (``commands_param.IMPACT_FLAGS``), shown as ``tr(label)``."""
    for label in _module_lists(MODULE / "Gui" / "commands_param.py")["IMPACT_FLAGS"][1::2]:
        _add(messages, CONTEXT, label, "../Gui/commands_param.py")


def _tool_prompts(messages):
    """What an armed tool waits for (``toolmode.TOOL_MODES``), shown as ``tr(mode.prompt)``, and the words and tips of
    the preview states."""
    sys.path.insert(0, str(MODULE))
    from Gui.panel_contract import PREVIEW_STATES
    from Gui.toolmode import TOOL_MODES

    for state in PREVIEW_STATES.values():
        for text in (state.word, state.tip):
            _add(messages, CONTEXT, text, "../Gui/panel_contract.py")

    for mode in TOOL_MODES.values():
        _add(messages, CONTEXT, mode.prompt, "../Gui/toolmode.py")


def _tab_lines(messages):
    """BUG-4720: the line and hover tip of every tab on the Ribbon tabs page (``ribbon_tabs_page.TAB_LINES``,
    shown as ``tr(row.line)`` / ``tr(row.tip)``)."""
    sys.path.insert(0, str(MODULE))
    from Gui.ribbon_tabs_page import EXTENSION_LINE, TAB_LINES

    for pair in (*TAB_LINES.values(), EXTENSION_LINE):
        for text in pair:
            _add(messages, CONTEXT, text, "../Gui/ribbon_tabs_page.py")


def _help_parameters(messages):
    """BUG-4720: what the F1 box shows of an operation's parameter table: the description and default of the
    parameters it gives a line each (``command_help.format_text``)."""
    sys.path.insert(0, str(MODULE))
    from Gui import command_help
    from Gui.ribbon_spec import iter_buttons

    for _tab, _group, button in iter_buttons():
        for row in command_help.shown_parameters(button.facade or ""):
            _add(messages, CONTEXT, row["description"], "../foamcad/facade/param_spec.py")
            _add(messages, CONTEXT, row["default"], "../foamcad/facade/param_spec.py")


def _preferences(messages):
    path = MODULE / "Gui" / "preferences_page.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if (isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "SETTINGS" for t in node.targets)
                and isinstance(node.value, ast.Tuple)):
            for row in node.value.elts:
                if isinstance(row, ast.Tuple) and len(row.elts) > 2 and isinstance(row.elts[2], ast.Constant):
                    _add(messages, CONTEXT, row.elts[2].value, "../Gui/preferences_page.py")
                if isinstance(row, ast.Tuple) and len(row.elts) > 5 and isinstance(row.elts[5], ast.Constant) \
                        and row.elts[5].value:  # BUG-2459: the setting's tooltip
                    _add(messages, CONTEXT, row.elts[5].value, "../Gui/preferences_page.py")


def _calls(messages):
    sys.path.insert(0, str(MODULE))
    from Gui.i18n import message_key

    for path in sorted((MODULE / "Gui").glob("*.py")):
        if path.name == "i18n_extract.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            where = f"../Gui/{path.name}"
            first = node.args[0]
            if name in _TR_NAMES and isinstance(first, ast.Constant):
                context = CONTEXT
                if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                    context = node.args[1].value
                meaning = next((k.value.value for k in node.keywords if k.arg == "disambiguation"
                                and isinstance(k.value, ast.Constant)), None)
                _add(messages, context, message_key(first.value, meaning), where)
            elif name == "trn" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                for form in node.args[:2]:
                    if isinstance(form, ast.Constant):
                        _add(messages, CONTEXT, form.value, where)
            elif name == "buttons":  # PanelFrame.buttons(primary, secondary=, extras=) translates its labels itself
                for label in [first] + [k.value for k in node.keywords if k.arg in ("secondary", "extras")]:
                    for part in getattr(label, "elts", [label]):
                        if isinstance(part, ast.Constant) and part.value:
                            _add(messages, CONTEXT, part.value, where)
            elif name == "QT_TRANSLATE_NOOP" and len(node.args) > 1 and isinstance(first, ast.Constant) \
                    and isinstance(node.args[1], ast.Constant):
                _add(messages, first.value, node.args[1].value, where)


def _str(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


#: the functions that make a panel's fields, their second argument the label (else ``OptionField`` itself)
FIELD_MAKERS = {"drawing_panels_ext.py": ("OptionField", "F", "_edge_pick")}


def _options(messages):
    """BUG-1011: option-panel labels and help (``OptionField("name", "Label", help="...")``); BUG-2459: tool
    titles (``show_options("tool", "Title", ...)``), which options_host translates where it shows them."""
    for path in sorted((MODULE / "Gui").glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        where = f"../Gui/{path.name}"
        texts = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and len(n.targets) == 1
                 for t in n.targets if isinstance(t, ast.Name) and _str(n.value) is not None}
        for node in ast.walk(tree):
            name = getattr(node.func, "id", getattr(node.func, "attr", "")) if isinstance(node, ast.Call) else ""
            if name == "show_options":
                title = node.args[1] if len(node.args) > 1 else next(
                    (k.value for k in node.keywords if k.arg == "title"), None)
                if title is not None:
                    _add(messages, CONTEXT, _str(title), where)
                continue
            if name not in FIELD_MAKERS.get(path.name, ("OptionField",)):
                continue
            if len(node.args) > 1:
                for text in _either(node.args[1], texts):
                    _add(messages, CONTEXT, text, where)
            for keyword in node.keywords:
                if keyword.arg in ("label", "help"):
                    for text in _either(keyword.value, texts):
                        _add(messages, CONTEXT, text, where)


def _either(node, texts):
    """The strings an argument can be: both sides of ``a if test else b``, else the one ``_joined`` builds."""
    if isinstance(node, ast.IfExp):
        return _either(node.body, texts) + _either(node.orelse, texts)
    return [_joined(node, texts)]


def _joined(node, texts):
    """A str literal, a module str constant (``texts``) or ``a + b`` of those, as the one string it builds;
    None for anything else."""
    if isinstance(node, ast.Name):
        return texts.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _joined(node.left, texts), _joined(node.right, texts)
        return left + right if left is not None and right is not None else None
    return _str(node)


def _strings(node, constants):
    """BUG-2459: the literal strings an expression lists: a str, a tuple/list of them, a module constant naming one
    (``END_CONDITIONS``), ``a + b`` / ``*a`` of those, ``list(...)`` / ``tuple(...)``; other parts list nothing."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return [s for e in node.elts for s in _strings(e, constants)]
    if isinstance(node, ast.Starred):
        return _strings(node.value, constants)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _strings(node.left, constants) + _strings(node.right, constants)
    if isinstance(node, ast.IfExp):
        return _strings(node.body, constants) + _strings(node.orelse, constants)
    if isinstance(node, ast.Name):
        return list(constants.get(node.id, ()))
    if isinstance(node, ast.Attribute):  # a module's constant: solid_options.END_CONDITIONS
        return list(constants.get(ast.unparse(node), constants.get(node.attr, ())))
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("list", "tuple") and node.args:
        return _strings(node.args[0], constants)
    return []


def _module_lists(path):
    """What each module-level name of a file lists: the strings of a tuple or list, the keys of a dict."""
    out = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        target, value = node.target if isinstance(node, ast.AnnAssign) else node.targets[0], node.value
        pairs = zip(target.elts, value.elts) if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple) \
            else ((target, value),)
        for name, item in pairs:
            keys = item.keys if isinstance(item, ast.Dict) else (item,)
            out[ast.unparse(name)] = [s for key in keys if key is not None for s in _strings(key, out)]
    return out


def _imported_lists(tree, read):
    """BUG-5007: the lists a file takes from another module, by the name it has here: ``from foamcad.cad.features
    import SWEEP_TRANSITIONS``, and ``da.BBOX_PLANES`` after ``from foamcad.cad import datum_analysis as da``."""
    out = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        base = (MODULE / "Gui" if node.level else MODULE).joinpath(*(node.module or "").split("."))
        for alias in node.names:
            name = alias.asname or alias.name
            if (base / f"{alias.name}.py").is_file():
                path = base / f"{alias.name}.py"
                read[path] = read.get(path) or _module_lists(path)
                out.update({f"{name}.{key}": texts for key, texts in read[path].items()})
            elif base.with_suffix(".py").is_file():
                path = base.with_suffix(".py")
                read[path] = read.get(path) or _module_lists(path)
                if alias.name in read[path]:
                    out[name] = read[path][alias.name]
    return out


_CHOICE_COMBOS = {"choice_combo", "_choice_combo"}


def _choices(messages):
    """BUG-2459: choice values, which ``options_host.choice_combo`` draws as ``tr(value)``: the ``choices`` of a
    "choice" ``OptionField`` and the literal items added to a choice combo (``combo = _choice_combo(parent)``,
    ``combo.addItems([...])`` / ``addItem("...")`` / ``insertItem(i, "...")``)."""
    trees, constants = {}, {}
    for path in sorted((MODULE / "Gui").glob("*.py")):
        try:
            trees[path] = tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if len(targets) == 1 and isinstance(targets[0], ast.Name):
                    constants.setdefault(targets[0].id, [])
                    constants[targets[0].id] += _strings(node.value, constants)
    read = {}
    for path, tree in trees.items():
        where = f"../Gui/{path.name}"
        # PLAN-037: with the lists a function puts together (``policies += ("Copy face",)``)
        built = {**constants, **_imported_lists(tree, read)}
        built.update((name, texts) for name, texts in _module_lists(path).items() if texts)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):  # ``tuple(WORDS)``: its keys
                built[ast.unparse(node.targets[0])] = [s for key in node.value.keys for s in _strings(key, constants)]
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AugAssign)):
                target = node.target if isinstance(node, ast.AugAssign) else node.targets[0]
                if isinstance(target, ast.Name) and isinstance(node.value, (ast.Tuple, ast.List, ast.IfExp)):
                    built[target.id] = built.get(target.id, []) + _strings(node.value, constants)
            elif isinstance(node, ast.FunctionDef):  # ``choices=tuple(WORDS)``: a field's choices as a default
                for name, value in zip(reversed(node.args.args), reversed(node.args.defaults)):
                    if name.arg == "choices":
                        built["choices"] = built.get("choices", []) + _strings(value, built)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name == "OptionField":
                keywords = {k.arg: k.value for k in node.keywords}
                kind = node.args[2] if len(node.args) > 2 else keywords.get("kind")
                choices = node.args[4] if len(node.args) > 4 else keywords.get("choices")
                if _str(kind) == "choice" and choices is not None \
                        and (_str(node.args[0]), path.stem) != ("template", "drawing_panels"):  # file names
                    for value in _strings(choices, built):
                        _add(messages, CONTEXT, value, where)
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            combos = set()
            for node in ast.walk(function):
                if isinstance(node, ast.Assign) and any(
                        isinstance(c, ast.Call) and getattr(c.func, "id", getattr(c.func, "attr", "")) in _CHOICE_COMBOS
                        for c in ast.walk(node.value)):
                    combos |= {ast.unparse(t) for t in node.targets}
            for node in ast.walk(function):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and ast.unparse(node.func.value) in combos and node.args):
                    method = node.func.attr
                    items = node.args[0] if method in ("addItems", "addItem") else (
                        node.args[1] if method == "insertItem" and len(node.args) > 1 else None)
                    for value in _strings(items, constants) if items is not None else ():
                        _add(messages, CONTEXT, value, where)


#: command class attributes shown translated: menu text, tooltip, the selection hint of a refusal (BUG-2459)
#: and a panel's prompt and instructions (BUG-5007)
COMMAND_TEXT = ("menu_text", "tool_tip", "pick_hint", "selection_hint", "prompt", "instructions", "cutter_help",
                "needs")


def _commands(messages):
    """BUG-1011/1012: command menu text and tooltips (class attributes ``menu_text`` / ``tool_tip``)."""
    for path in sorted((MODULE / "Gui").glob("commands*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        where = f"../Gui/{path.name}"
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef):
                for node in cls.body:
                    if (isinstance(node, ast.Assign) and any(getattr(t, "id", "") in COMMAND_TEXT
                                                              for t in node.targets)):
                        _add(messages, CONTEXT, _str(node.value), where)


def _reasons(messages):
    """PLAN-038 F-19-3: why a control is off: what ``unavailable_reason`` returns and the ribbon's table by prefix."""
    for path in sorted((MODULE / "Gui").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        texts = _module_lists(path)
        nodes = [n.value for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)
                 and f.name in ("unavailable_reason", "_reason_in_document") for n in ast.walk(f)
                 if isinstance(n, ast.Return) and n.value is not None]
        nodes += [row.elts[1] for n in tree.body if isinstance(n, ast.Assign)
                  and getattr(n.targets[0], "id", "") == "_REASON_BY_PREFIX" for row in n.value.elts]
        for text in (s for node in nodes for s in _strings(node, texts)):
            _add(messages, CONTEXT, text, f"../Gui/{path.name}")


def _constants(messages):
    """BUG-2459: module-level text constants translated where they are shown: ``tr(NAME)``,
    ``tr(NAME[i])``, ``tr(NAME.get(k))`` and ``[tr(c) for c in NAME]``; of a dict, its values."""
    for path in sorted((MODULE / "Gui").glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        values = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, SyntaxError, TypeError):
                    continue
                if isinstance(value, str):
                    values[node.targets[0].id] = (value,)
                elif isinstance(value, (tuple, list)) and all(isinstance(v, str) for v in value):
                    values[node.targets[0].id] = tuple(value)
                elif isinstance(value, dict) and all(isinstance(v, str) for v in value.values()):
                    values[node.targets[0].id] = tuple(value.values())  # a word table: tr(NAME[key])
        if not values:
            continue
        where = f"../Gui/{path.name}"
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and node.args and getattr(node.func, "id", "") in _TR_NAMES:
                first = node.args[0]
                if isinstance(first, ast.Subscript):
                    first = first.value
                elif isinstance(first, ast.Call) and getattr(first.func, "attr", "") == "get":
                    first = first.func.value  # tr(NAME.get(key, key))
                if isinstance(first, ast.Name):
                    used.add(first.id)
            elif isinstance(node, (ast.ListComp, ast.GeneratorExp)) and isinstance(node.elt, ast.Call) \
                    and getattr(node.elt.func, "id", "") in _TR_NAMES:
                for generator in node.generators:
                    if isinstance(generator.iter, ast.Name):
                        used.add(generator.iter.id)
        for name in sorted(used & set(values)):
            for value in values[name]:
                _add(messages, CONTEXT, value, where)


def _cells(node):
    """A literal row table read cell by cell: a non-literal cell (``lambda: ...``) is None."""
    if not isinstance(node, (ast.Tuple, ast.List)) or not node.elts:
        return None
    rows = []
    for row in node.elts:
        if not isinstance(row, (ast.Tuple, ast.List)):
            return None
        rows.append(tuple(e.value if isinstance(e, ast.Constant) else None for e in row.elts))
    return rows


def _rows_of(node, tables, local=None):
    """The rows a loop iterates: a module or function-local table by name, ``enumerate(...)`` of one
    (rows ``(None, row)``), or a literal tuple/list of tuples."""
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "enumerate" and node.args:
        rows = _rows_of(node.args[0], tables, local)
        return [(None, row) for row in rows] if rows else None
    if isinstance(node, ast.Name):
        return tables.get(node.id) or (local or {}).get(node.id)
    if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("items", "values") \
            and isinstance(node.func.value, ast.Name):
        return tables.get(node.func.value.id + "." + node.func.attr)
    return _cells(node)


#: helpers that translate a row table argument themselves: name -> (argument index, label columns)
TRANSLATED_ROWS = {"_combo": (3, (0,)), "_add_action_page": (3, (0, 2))}


def _tr_names(node) -> set:
    """Names passed as the text of a ``tr()`` / ``trn()`` call or as the label of an ``OptionField`` under *node*."""
    out = set()
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call) and getattr(inner.func, "id", "") == "OptionField" and len(inner.args) > 1 \
                and isinstance(inner.args[1], ast.Name):
            out.add(inner.args[1].id)
        if isinstance(inner, ast.Call) and inner.args and getattr(inner.func, "id", "") in _TR_NAMES | {"trn"}:
            for arg in inner.args[:2] if getattr(inner.func, "id", "") == "trn" else inner.args[:1]:
                if isinstance(arg, ast.Name):
                    out.add(arg.id)
    return out


def _tables(messages):
    """Row tables (``(("Label", "Command_Id"), ...)``, ``{key: ("Title", "hint")}``) whose labels are
    translated where they are shown: by loop/comprehension unpacking, ``tr(T[k][i])`` or ``trn(*T[k], n)``."""
    for path in sorted((MODULE / "Gui").glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        tables = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, SyntaxError, TypeError):
                    continue
                name = node.targets[0].id
                if isinstance(value, (tuple, list)) and value and all(isinstance(r, (tuple, list)) for r in value):
                    tables[name] = [tuple(r) for r in value]
                elif isinstance(value, dict) and value:
                    if all(isinstance(v, (tuple, list)) for v in value.values()):
                        tables[name] = [tuple(v) for v in value.values()]
                        tables[name + ".values"] = tables[name]
                    tables[name + ".items"] = [(k, v) for k, v in value.items()]
        where = f"../Gui/{path.name}"

        def add(rows, index):
            for row in rows or ():
                if index < len(row) and isinstance(row[index], str):
                    _add(messages, CONTEXT, row[index], where)

        def unpack(target, rows, shown):
            for index, element in enumerate(target.elts):
                if isinstance(element, ast.Name) and element.id in shown:
                    add(rows, index)
                elif isinstance(element, ast.Tuple):  # for index, (label, slot) in enumerate(rows)
                    unpack(element, [row[index] for row in rows if isinstance(row[index], tuple)], shown)

        local = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                    and _cells(node.value):
                local[node.targets[0].id] = _cells(node.value)
            name = getattr(node.func, "id", getattr(node.func, "attr", "")) if isinstance(node, ast.Call) else ""
            if name in TRANSLATED_ROWS and len(node.args) > TRANSLATED_ROWS[name][0]:
                table = node.args[TRANSLATED_ROWS[name][0]]
                rows = _cells(table) or [(e.value,) for e in getattr(table, "elts", ())
                                         if isinstance(e, ast.Constant)]
                for column in TRANSLATED_ROWS[name][1]:
                    add(rows, column)
        for node in ast.walk(tree):
            loops = []
            if isinstance(node, ast.For):
                loops.append((node.target, node.iter, node))
            elif isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp, ast.DictComp)):
                body = node if not isinstance(node, ast.DictComp) else node
                loops += [(g.target, g.iter, body) for g in node.generators]
            for target, source, body in loops:
                rows = _rows_of(source, tables, local)
                if rows and isinstance(target, ast.Tuple):
                    unpack(target, rows, _tr_names(body))
            if isinstance(node, ast.Call) and node.args and getattr(node.func, "id", "") in _TR_NAMES | {"trn"}:
                first = node.args[0]
                if isinstance(first, ast.Starred):  # trn(*TABLE[key], n)
                    first = first.value
                    if isinstance(first, ast.Call) and getattr(first.func, "attr", "") == "get":
                        first = first.func.value
                    elif isinstance(first, ast.Subscript):
                        first = first.value
                    if isinstance(first, ast.Name):
                        for row in tables.get(first.id) or ():
                            for index in range(len(row)):
                                add([row], index)
                elif isinstance(first, ast.Subscript) and isinstance(first.slice, ast.Constant) \
                        and isinstance(first.slice.value, int):  # tr(TABLE[key][i])
                    inner = first.value
                    if isinstance(inner, ast.Call) and getattr(inner.func, "attr", "") == "get":
                        inner = inner.func.value
                    elif isinstance(inner, ast.Subscript):
                        inner = inner.value
                    if isinstance(inner, ast.Name):
                        add(tables.get(inner.id), first.slice.value)


_COMMAND_ID = re.compile(r"(?:[A-Z][A-Za-z0-9]*_[A-Za-z0-9_]+|@[A-Za-z0-9_-]+)")


def _command_rows(messages):
    """BUG-2459: a ``(label, command, ...)`` row (a menu, toolbar or button table, or ``Row(label, command)``)
    shows its label, translated where the row is shown; the command id stays a value."""
    for path in sorted((MODULE / "Gui").glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        where = f"../Gui/{path.name}"
        for node in ast.walk(tree):
            items = node.elts if isinstance(node, (ast.Tuple, ast.List)) else node.args if (
                isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Row") else ()
            pair = [e.value for e in items[:2] if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if len(pair) == 2 and pair[0].strip() and _COMMAND_ID.fullmatch(pair[1]) \
                    and not _COMMAND_ID.fullmatch(pair[0]):  # a list of command ids is no labelled row
                _add(messages, CONTEXT, pair[0], where)


#: Text constants shown translated away from where they stand (a choice built at run time, a reason the kernel gives).
SHOWN_CONSTANTS = {
    "Gui/commands_assembly_mates.py": ("MATE_ROLES", "HINGE_ROLES"), "Gui/commands_link_array.py": ("STORED_AXIS",),
    "Gui/feature_edit.py": ("AS_MADE", "_PRIMITIVE_LABELS"), "Gui/panel_regions.py": ("REMAP_PREAMBLE",),
    "Gui/result_text.py": ("_FORMULA_WORDS", "_RELATION_WORDS"), "Gui/commands_solid_features.py": ("_MODES",),
    "Gui/commands.py": ("HOLE_BY_DIAMETER", "HOLE_OTHER_SIZE"),
    "Gui/commands_assembly_config.py": ("ASSEMBLED",), "foamcad/cad/overlap.py": ("REASONS",),
    "foamcad/replica/linked_files.py": ("REASONS",), "Gui/sketch_tools.py": ("NEW_SKETCH", "_DIMENSIONS"),
    "Gui/drawing_panels.py": ("DRAWING_EDIT", "BIM_EDIT")}
#: Label tables a panel's fields are made from: file -> the names of the tables (rows ``(field, label, ...)``; also a
#: dict of such tables). A command class's ``roles`` are read in every file.
FIELD_ROWS = {"commands.py": ("PRIMITIVE_SIZES",), "commands_direct.py": ("LOOP_SETTINGS",),
              "commands_publish.py": ("ENCLOSURE_CUSTOM_WALLS",)}
#: The fields of the ISO title blocks (the ``*_titleblock`` templates), the label of their row in the Title Block panel.
TITLE_BLOCK_FIELDS = (
    "title", "sheet_number", "revision_index", "drawing_number", "document_type", "date_of_issue", "creator",
    "approval_person", "responsible_department", "language_code", "scale", "part_material", "general_tolerances",
    "document_status", "technical_reference", "page_number", "key_words", "legal_owner_1", "legal_owner_2",
    "legal_owner_3", "legal_owner_4", "part_number", "revision", "description", "material")


def _groups(messages):
    """BUG-5007: the headings a panel folds its fields under: ``group="Pattern of holes"``, also as a parameter's
    default or through a name of the file (``law, helix = "Scale and twist laws", "Helix"``)."""
    for path in sorted((MODULE / "Gui").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        named = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                target, value = node.targets[0], node.value
                pairs = zip(target.elts, value.elts) if isinstance(target, ast.Tuple) \
                    and isinstance(value, ast.Tuple) else ((target, value),)
                for name, item in pairs:
                    if _str(item):
                        named.setdefault(ast.unparse(name), []).append(_str(item))
        for node in ast.walk(tree):
            groups = [k.value for k in node.keywords if k.arg == "group"] if isinstance(node, ast.Call) else ()
            if isinstance(node, ast.FunctionDef):
                groups = [value for name, value in zip(reversed(node.args.args), reversed(node.args.defaults))
                          if name.arg.endswith("group")]
            for text in (s for group in groups for s in _strings(group, named)):
                if re.search("[A-Za-z]", text):
                    _add(messages, CONTEXT, text, f"../Gui/{path.name}")


def _field_rows(messages):
    """BUG-5007: labels that reach ``OptionField`` from a table: ``FIELD_ROWS``, a command's ``roles`` and the
    BIM panel's ``TOOLS``."""
    for path in sorted((MODULE / "Gui").glob("*.py")):
        wanted = FIELD_ROWS.get(path.name, ()) + ("roles",)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in wanted):
                continue
            for table in node.value.values if isinstance(node.value, ast.Dict) else [node.value]:
                for row in getattr(table, "elts", ()):
                    if isinstance(row, ast.Tuple) and len(row.elts) > 1:
                        _add(messages, CONTEXT, _str(row.elts[1]), f"../Gui/{path.name}")
    from Gui import drawing_panels_ext as drawings
    from Gui.bim_panel import TOOLS

    for key in drawings.TITLES:  # choices the drawing kernel lists (hatch patterns, callout kinds); not template names
        for kind in drawings.ANNOTATION_NEEDS if key == "annotate" else (None,):
            for field in drawings.panel_fields(key, kind):
                if field["kind"] == "choice" and field["name"] != "template" and not isinstance(field["choices"], str):
                    for text in field["choices"]:
                        _add(messages, CONTEXT, text, "../Gui/drawing_panels_ext.py")
    from Gui import surface_keys_params as keys

    for operation, rows in keys.ADVANCED.items():
        for key in rows:
            for text in keys.choices_of(operation, key)[0] if key.kind == "choice" else ():
                _add(messages, CONTEXT, text, "../Gui/surface_keys_params.py")
    for tool in TOOLS.values():
        for field in tool["fields"]:
            for text in (field["label"], field["help"], *field["choices"]):
                if not text.startswith("@"):
                    _add(messages, CONTEXT, text, "../Gui/bim_panel.py")


def _operation_names(messages):
    """BUG-5007: the name of every operation as the last-command line says it (``result_text.humanize``)."""
    from foamcad.facade import params as declared
    from Gui.result_text import humanize

    for operation in declared.SPEC:
        _add(messages, CONTEXT, humanize(operation), "../Gui/result_text.py")


def _edit_forms(messages):
    """BUG-5007: a recorded result's edit form labels its fields with the operation's parameter names
    (``feature_edit.open_recorded_edit``, ``commands_surface.open_surface_edit``), the Title Block panel with the
    template's field names: ``"up_to_face"`` is shown as ``tr("Up to face")``."""
    from foamcad.cad.replay_feature import RECORDED_OPERATIONS
    from foamcad.facade import params as declared
    from Gui import surface_params
    from Gui.ribbon_spec import TAB_BY_LABEL, iter_buttons

    names = {"../Gui/drawing_panels.py": set(TITLE_BLOCK_FIELDS)}
    path = MODULE / "Gui" / "feature_edit.py"
    table = next(n.value for n in ast.parse(path.read_text(encoding="utf-8")).body
                 if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "RECORDED_EDITORS")
    names["../Gui/feature_edit.py"] = {n for fields, _picks in ast.literal_eval(table).values() for n in fields}
    surface = [b.facade for tab, _group, b in iter_buttons() if tab is TAB_BY_LABEL["Surface"]]
    names["../Gui/commands_surface.py"] = {
        n for op in surface_params.surface_edit_ops(surface, RECORDED_OPERATIONS) for n in declared.SPEC[op]}
    for where, fields in names.items():
        for name in sorted(fields):
            _add(messages, CONTEXT, name.replace("_", " ").capitalize(), where)


def _kernel_texts(messages):
    """BUG-5018: the wordings of the kernel's refusals and notes that have a translation (``kernel_texts.TABLE``)."""
    import json

    where = "../Resources/translations/kernel_texts.json"
    for wording in json.loads((TRANSLATIONS / "kernel_texts.json").read_text(encoding="utf-8"))["wordings"]:
        _add(messages, CONTEXT, wording, where)


def _shown_constants(messages):
    for name, wanted in SHOWN_CONSTANTS.items():
        for node in ast.parse((MODULE / name).read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") in wanted for t in node.targets):
                parts = node.value.values if isinstance(node.value, ast.Dict) else [node.value]
                for text in (s for part in parts for s in _strings(part, {})):
                    _add(messages, CONTEXT, text, "../" + name)


def collect_messages() -> dict:
    """``{(context, source): [locations]}`` in a stable order."""
    messages: dict = {}
    _ribbon(messages)
    _purposes(messages)
    _tool_prompts(messages)
    _tab_lines(messages)
    _help_parameters(messages)
    _preferences(messages)
    _options(messages)
    _choices(messages)
    _commands(messages)
    _reasons(messages)
    _constants(messages)
    _tables(messages)
    _command_rows(messages)
    _shown_constants(messages)
    _field_rows(messages)
    _groups(messages)
    _edit_forms(messages)
    _operation_names(messages)
    _calls(messages)
    _impact_flags(messages)
    _kernel_texts(messages)
    return messages


def read_ts(path, include_obsolete: bool = False) -> dict:
    """``{(context, source): translation}``; an unfinished entry reads as ``""``. A source with a disambiguation
    reads as ``source\\x04comment`` (``i18n.message_key``)."""
    import xml.etree.ElementTree as ET

    out = {}
    for context in ET.parse(path).getroot().iter("context"):
        name = context.findtext("name") or ""
        for message in context.iter("message"):
            tr = message.find("translation")
            kind = tr.get("type") if tr is not None else None
            if kind in ("vanished", "obsolete") and not include_obsolete:
                continue
            text = "" if tr is None or kind == "unfinished" and not (tr.text or "").strip() else (tr.text or "")
            comment = message.findtext("comment")
            out[(name, (message.findtext("source") or "") + (f"\x04{comment}" if comment else ""))] = text
    return out


def write_ts(path, code: str, messages: dict, existing: dict) -> None:
    """Write ``path`` as TS 2.1: ``messages`` current, ``existing`` the translations to keep."""
    contexts: dict = {}
    for (context, source), where in messages.items():
        contexts.setdefault(context, []).append((source, where, False))
    for (context, source), text in existing.items():
        if (context, source) not in messages and text:
            contexts.setdefault(context, []).append((source, [], True))
    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<!DOCTYPE TS>",
             f'<TS version="2.1" language="{LOCALES.get(code, code)}" sourcelanguage="en_US">']
    for context in sorted(contexts):
        lines += ["<context>", f"    <name>{escape(context)}</name>"]
        for source, where, vanished in contexts[context]:
            text = existing.get((context, source), "")
            lines.append("    <message>")
            for location in where:
                lines.append(f'        <location filename="{escape(location)}"/>')
            source, _, comment = source.partition("\x04")
            lines.append(f"        <source>{escape(source)}</source>")
            if comment:
                lines.append(f"        <comment>{escape(comment)}</comment>")
            if vanished:
                lines.append(f'        <translation type="vanished">{escape(text)}</translation>')
            elif text:
                lines.append(f"        <translation>{escape(text)}</translation>")
            else:
                lines.append('        <translation type="unfinished"></translation>')
            lines.append("    </message>")
        lines.append("</context>")
    lines.append("</TS>")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def update(code: str, directory=None) -> Path:
    path = Path(directory or TRANSLATIONS) / f"FoamCAD_{code}.ts"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = read_ts(path, include_obsolete=True) if path.is_file() else {}
    write_ts(path, code, collect_messages(), existing)
    return path


def missing(code: str, directory=None) -> list:
    """Sources the catalogue has no entry for at all (an unfinished entry counts as present)."""
    path = Path(directory or TRANSLATIONS) / f"FoamCAD_{code}.ts"
    have = read_ts(path) if path.is_file() else {}
    return [key for key in collect_messages() if key not in have]


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "--update":
        path = update(args[1])
        have = read_ts(path)
        done = sum(1 for text in have.values() if text)
        print(f"{path}: {len(have)} sources, {done} translated, {len(have) - done} unfinished")
        return 0
    if len(args) == 2 and args[0] == "--check":
        absent = missing(args[1])
        for context, source in absent:
            print(f"missing: [{context}] {source}")
        return 1 if absent else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
