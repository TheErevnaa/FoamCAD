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
    from Gui.ribbon_spec import RIBBON_SPEC

    where = "../Gui/ribbon_spec.py"
    for tab in RIBBON_SPEC:
        _add(messages, CONTEXT, tab.label, where)
        for group in tab.groups:
            _add(messages, CONTEXT, group.label, where)
            for button in group.buttons:
                _add(messages, CONTEXT, button.label, where)
                for entry in button.menu:
                    _add(messages, CONTEXT, entry.label, where)


def _purposes(messages):
    """PLAN-034 D16: the purpose line of every tool (``tool_guidance.PURPOSE``), shown as ``tr(purpose)`` in the
    ribbon tip, the Options panel heading and the F1 box."""
    sys.path.insert(0, str(MODULE))
    from Gui.tool_guidance import PURPOSE

    for line in PURPOSE.values():
        _add(messages, CONTEXT, line, "../Gui/tool_guidance.py")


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
                _add(messages, context, first.value, where)
            elif name == "trn" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                for form in node.args[:2]:
                    if isinstance(form, ast.Constant):
                        _add(messages, CONTEXT, form.value, where)
            elif name == "QT_TRANSLATE_NOOP" and len(node.args) > 1 and isinstance(first, ast.Constant) \
                    and isinstance(node.args[1], ast.Constant):
                _add(messages, first.value, node.args[1].value, where)


def _str(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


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
            if name != "OptionField":
                continue
            if len(node.args) > 1:
                _add(messages, CONTEXT, _str(node.args[1]), where)
            for keyword in node.keywords:
                if keyword.arg in ("label", "help"):
                    _add(messages, CONTEXT, _joined(keyword.value, texts), where)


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
    if isinstance(node, ast.Name):
        return list(constants.get(node.id, ()))
    if isinstance(node, ast.Attribute):  # a module's constant: solid_options.END_CONDITIONS
        return list(constants.get(node.attr, ()))
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("list", "tuple") and node.args:
        return _strings(node.args[0], constants)
    return []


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
    for path, tree in trees.items():
        where = f"../Gui/{path.name}"
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name == "OptionField":
                keywords = {k.arg: k.value for k in node.keywords}
                kind = node.args[2] if len(node.args) > 2 else keywords.get("kind")
                choices = node.args[4] if len(node.args) > 4 else keywords.get("choices")
                if _str(kind) == "choice" and choices is not None:
                    for value in _strings(choices, constants):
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


#: command class attributes shown translated: menu text, tooltip and the selection hint of a refusal (BUG-2459)
COMMAND_TEXT = ("menu_text", "tool_tip", "pick_hint", "selection_hint", "prompt")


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
    """Names passed as the text of a ``tr()`` / ``trn()`` call under *node*."""
    out = set()
    for inner in ast.walk(node):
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
            if len(pair) == 2 and pair[0].strip() and _COMMAND_ID.fullmatch(pair[1]):
                _add(messages, CONTEXT, pair[0], where)


def collect_messages() -> dict:
    """``{(context, source): [locations]}`` in a stable order."""
    messages: dict = {}
    _ribbon(messages)
    _purposes(messages)
    _tab_lines(messages)
    _help_parameters(messages)
    _preferences(messages)
    _options(messages)
    _choices(messages)
    _commands(messages)
    _constants(messages)
    _tables(messages)
    _command_rows(messages)
    _calls(messages)
    return messages


def read_ts(path, include_obsolete: bool = False) -> dict:
    """``{(context, source): translation}``; an unfinished entry reads as ``""``."""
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
            out[(name, message.findtext("source") or "")] = text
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
            lines.append(f"        <source>{escape(source)}</source>")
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
