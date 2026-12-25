# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5018: what the kernel says (a refusal, a warning, a note) in the interface language.

The kernel under ``foamcad/`` writes English: macros, MCP clients and the checks read it. Only the window translates.
``wordings`` reads the kernel's sources and turns every such text into a wording with numbered fields
(``f"the hole centre is {gap:g} mm off the face"`` -> ``the hole centre is {1} mm off the face``). The wordings that
have German stand in ``Resources/translations/kernel_texts.json`` and in the catalogue; ``translated`` finds the one a
message was made from and fills the translation with the message's own values.

    python Gui/kernel_texts.py --update de      # after a change of a refusal, and after adding German to the catalogue

No FoamCAD or Qt import at module level.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import zlib
from functools import lru_cache
from itertools import product
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(MODULE))
try:
    from .i18n import current_language, tr
except ImportError:  # the flat module path, or run as a script
    from i18n import current_language, tr  # type: ignore[no-redef]

TABLE = MODULE / "Resources" / "translations" / "kernel_texts.json"
#: The packages whose texts a window shows. The others speak to MCP clients and to the release tools only.
PACKAGES = ("cad", "direct", "prep", "cfd", "naming", "param", "publish", "publication", "semantic", "drawing", "facade",
            "scene", "study", "compute", "offload", "replica")
#: Single files outside them whose texts the packages pass on in a refusal of their own.
FILES = ("support/open_files.py",)
#: Calls that state a reason besides ``raise``, and the lists and keywords that carry one.
_SAYS = re.compile(r"_?(?:refuse|refused|Refused|fail|lost|skip|miss|unsupported|warn|unit|needed|end|finding)")
_LISTS = re.compile(r"warn|note|reason|problem|error|issue|why|message|detail|hint|advice|finding|no_change")
_KEYWORDS = {"message", "detail", "reason", "warning", "guidance", "hint", "why", "note", "suggested_action",
             "explanation"}
_CODE = re.compile(r"[A-Z][A-Z0-9_]*(?:\.[A-Z0-9_]+)+:\s*")
_LEAD = re.compile(r"\{\d+\}:\s*")
_FIELD = re.compile(r"\{(\d+)\}")
_PERCENT = re.compile(r"%(?:\(\w+\))?[-+ #0]*[\d*]*(?:\.[\d*]+)?([a-zA-Z%])")
_ALTERNATIVES = 12
#: Texts no window can bring up; ``wordings`` marks them as not read and they need no translation:
#: - how two processes talk (``replica/``; its ``task_`` files answer a panel): for the log only;
_PROCESSES = re.compile(r"replica/(?!task_)")
#: - errors of the program itself: Python's own classes for them, and a kept result that differs from a full one;
_PROGRAM = re.compile(r"(?:.*\.)?(?:Assertion|Type|NotImplemented)Error|(?:.*\.)?\w+Mismatch")
#: - a request of the wrong make. A panel puts its lists, mappings and switches together itself, so only a macro or an
#:   MCP client sends the wrong kind of value (a number or a text is different: people type those), a key that does not
#:   exist, or an object of another shape than ``{key, key}``. Only a client asks for a dry run or repeats a request.
_CONTAINERS = {"bool", "dict", "list", "str", "tuple", "Mapping", "Sequence"}
_REQUEST = re.compile(
    r"internal: |dry run: |idempotent |(?:CAD\.BATCH steps\[\{1\}\]: )?unknown (?:keys?\b|parameter\(s\))|"
    r"[^.;:]*(?:must be|must map|are|is|takes|expects|expected) (?:an? |two |three )?(?:non-empty )?"
    r"(?:list of |mapping (?:like )?)?\{\{[\w'\"]")


class _Field(str):
    """A value inside a text; its string is the expression, for the translator."""


def _parts(node, names) -> list:
    """The texts *node* can be, each a list of fixed strings and ``_Field``."""
    if isinstance(node, ast.Constant):
        return [[node.value]] if isinstance(node.value, str) else [[_Field(ast.unparse(node))]]
    if isinstance(node, ast.JoinedStr):
        return _joined([_parts(value, names) for value in node.values])
    if isinstance(node, ast.FormattedValue):
        return _parts(node.value, names) if node.format_spec is None and node.conversion == -1 \
            else [[_Field(ast.unparse(node.value))]]
    if isinstance(node, ast.IfExp):
        return _parts(node.body, names) + _parts(node.orelse, names)
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return [found for value in node.values for found in _parts(value, names)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _joined([_parts(node.left, names), _parts(node.right, names)])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        values = node.right.elts if isinstance(node.right, ast.Tuple) else [node.right]
        return [_filled(text, _PERCENT, values) for text in _parts(node.left, names)]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return [_filled(text, re.compile(r"\{[^{}]*\}"), node.args + [k.value for k in node.keywords])
                for text in _parts(node.func.value, names)]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "add_next_action":
        return _parts(node.args[0], names)  # it adds a sentence of its own to the text it is given
    if isinstance(node, ast.Name) and node.id in names:
        inner = {name: found for name, found in names.items() if name != node.id}
        found = [text for value in names[node.id] for text in _parts(value, inner)]
        if found and len(found) <= _ALTERNATIVES and any(_says_something(text) for text in found):
            return found
    return [[_Field(ast.unparse(node))]]


def _joined(columns) -> list:
    size = 1
    for index, column in enumerate(columns):
        size *= len(column)
        if size > _ALTERNATIVES:  # too many ways to put it: the choice stays a value, translated on its own
            columns = [c if len(c) == 1 else [[_Field("...")]] for c in columns]
            break
    return [[part for text in row for part in text] for row in product(*columns)]


def _filled(text, field, values) -> list:
    out, values = [], list(values)
    for part in text:
        if isinstance(part, _Field):
            out.append(part)
            continue
        last = 0
        for match in field.finditer(part):
            out.append(part[last:match.start()])
            if match.group(0) == "%%":
                out.append("%")
            else:
                out.append(_Field(ast.unparse(values.pop(0)) if values else "..."))
            last = match.end()
        out.append(part[last:])
    return out


def _says_something(text) -> bool:
    fixed = " ".join(part for part in text if not isinstance(part, _Field))
    return len(re.findall(r"[^\W\d_]{2,}", _CODE.sub("", fixed))) >= 2


def _wording(text) -> tuple:
    """``(wording, the expression of each field)`` without the operation or the name in front."""
    out, fields = "", []
    for part in text:
        if isinstance(part, _Field):
            if re.search(r"\{\d+\}$", out):  # two values side by side read as one
                fields[-1] += part
                continue
            fields.append(str(part))
            out += "{%d}" % len(fields)
        else:
            out += part.replace("{", "{{").replace("}", "}}")
    out = out.strip()
    while True:
        lead = _CODE.match(out) or _LEAD.match(out)
        if not lead:
            break
        out = out[lead.end():]
    gone = len(fields) - len(set(_FIELD.findall(out)))
    if gone > 0:
        out, fields = _FIELD.sub(lambda m: "{%d}" % (int(m.group(1)) - gone), out), fields[gone:]
    return out, tuple(fields)


def _names(body) -> dict:
    """``{name: [the values a plain assignment in *body* gives it]}``."""
    found: dict = {}
    for node in body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            found.setdefault(node.targets[0].id, []).append(node.value)
    return found


def _wrong_kind(test) -> bool:
    """*test* asks for nothing but the kind of a list, a mapping, a text or a switch."""
    if isinstance(test, ast.BoolOp):
        return all(map(_wrong_kind, test.values))
    switch = not isinstance(test, ast.UnaryOp)  # ``isinstance(value, bool)``: a switch where a number goes
    call = test if switch else test.operand
    if not isinstance(call, ast.Call) or ast.unparse(call.func) not in ("isinstance", "all"):
        return False
    if isinstance(call.args[0], ast.GeneratorExp):
        return not switch and _wrong_kind(ast.UnaryOp(ast.Not(), call.args[0].elt))
    kinds = call.args[-1].elts if isinstance(call.args[-1], ast.Tuple) else [call.args[-1]]
    return {ast.unparse(kind).split(".")[-1] for kind in kinds} <= ({"bool"} if switch else _CONTAINERS)


def _unread(function) -> set:
    """The expressions in the ``raise`` statements of *function* that no window can bring up."""
    out = set()
    for node in ast.walk(function):
        if isinstance(node, ast.If) and _wrong_kind(node.test):
            out |= {part for inner in node.body if isinstance(inner, ast.Raise) for part in ast.walk(inner)}
        elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) \
                and _PROGRAM.fullmatch(ast.unparse(node.exc.func)):
            out |= set(ast.walk(node))
    return out


def _spoken(function) -> list:
    """The expressions of *function* that end in a message."""
    out = []
    for node in ast.walk(function):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            calls = [node.exc] + [a for a in node.exc.args if isinstance(a, ast.Call)]
            out += [value for call in calls for value in call.args + [k.value for k in call.keywords]]
        elif isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            owner = ast.unparse(node.func.value) if isinstance(node.func, ast.Attribute) else ""
            if _SAYS.fullmatch(name) or name in ("append", "add", "insert") and _LISTS.search(owner):
                out += node.args
            out += [k.value for k in node.keywords if k.arg in _KEYWORDS]
        elif isinstance(node, ast.Dict):  # a row of the list of what is out of date
            out += [value for key, value in zip(node.keys, node.values)
                    if isinstance(key, ast.Constant) and key.value in ("because", "action")]
        elif isinstance(node, ast.Return) and node.value is not None:
            out += node.value.elts if isinstance(node.value, ast.Tuple) else [node.value]
        elif isinstance(node, (ast.Assign, ast.AugAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if _LISTS.search(ast.unparse(target)):
                out.append(node.value)
    return out


def wordings(root=None) -> dict:
    """``{wording: (file, line, the expression of each field, whether a window can show it)}`` of the kernel's
    sources, in their order."""
    root = Path(root) if root is not None else MODULE / "foamcad"
    found: dict = {}
    for path in sorted([p for package in PACKAGES for p in (root / package).rglob("*.py")]
                       + [root / name for name in FILES if (root / name).is_file()]):
        name = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        shared = _names(tree.body)
        functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        inner = {n for f in functions for n in ast.walk(f) if n is not f and n in functions}
        for function in (f for f in functions if f not in inner):
            names, unread = {**shared, **_names(ast.walk(function))}, _unread(function)
            for node in _spoken(function):
                for text in _parts(node, names):
                    if not _says_something(text):
                        continue
                    wording, fields = _wording(text)
                    if _says_something([_FIELD.sub(" ", wording)]) and " " in wording and wording[0] != "<":
                        read = not (node in unread or _PROCESSES.match(name) or _REQUEST.match(wording))
                        if wording not in found or read and not found[wording][3]:
                            found[wording] = (name, node.lineno, fields, read)
    return found


def _mark(wording) -> str:
    return "%08x" % zlib.crc32(wording.encode("utf-8"))


def _already_said(wording) -> bool:
    """The hand-made patterns of ``result_text`` say this one (they come first)."""
    from Gui.result_text import _FACADE_TEXTS

    sample = wording.format(*"01234567890123456789")
    return any(re.fullmatch(pattern, sample, re.DOTALL) for pattern in _FACADE_TEXTS)


def open_wordings(root=None, table=None) -> dict:
    """``wordings`` a window can show that have no German and are not on the list of those still to be done."""
    known = table if table is not None else json.loads(TABLE.read_text(encoding="utf-8"))
    done, later = set(known["wordings"]), known["without_german"]
    return {wording: place for wording, place in wordings(root).items()
            if place[3] and wording not in done and _mark(wording) not in later.get(place[0], "").split()
            and not _already_said(wording)}


def update(code="de", more=()) -> dict:
    """Write the table from the sources: what the catalogue *code* (or *more*) has German for, and the marks of the
    rest by file."""
    from Gui import i18n_extract

    german = {source for (_context, source), text in i18n_extract.read_ts(
        i18n_extract.TRANSLATIONS / f"FoamCAD_{code}.ts").items() if text} | set(more)
    done, later = [], {}
    for wording, place in wordings().items():
        if wording in german:
            done.append(wording)
        elif place[3] and not _already_said(wording):
            later.setdefault(place[0], []).append(_mark(wording))
    table = {"wordings": done, "without_german": {name: " ".join(sorted(marks)) for name, marks in later.items()}}
    TABLE.write_text(json.dumps(table, ensure_ascii=False, indent=0) + "\n", encoding="utf-8", newline="\n")
    return table


def _word(value) -> str:
    """The kernel's own names for the parts of a shape and for its sizes, where one is a whole value of a message."""
    if value.lower() in ("length", "width", "depth", "height", "thickness"):
        return tr(value.capitalize())
    return {"start": tr("start"), "end": tr("end"), "section": tr("section"), "guide": tr("guide"),
            "profile": tr("profile"), "path": tr("path"), "inside": tr("inside"), "outside": tr("outside"),
            "fluid region": tr("fluid region"), "stationary region": tr("stationary region"),
            "enclosure region": tr("enclosure region"), "porous region": tr("porous region"),
            "rotating region": tr("rotating region"), "overset region": tr("overset region"),
            "solid region": tr("solid region"), "excluded region": tr("excluded region")
            }.get(value, value)


def _bare(text) -> str:
    """*text* without a full stop at its end."""
    return text[:-1] if text.endswith(".") and not text.endswith("..") else text


@lru_cache(maxsize=1)
def _patterns() -> dict:
    """``{word: [wordings]}``: each wording under the longest word it has between two spaces. A message made from it
    has that word too, so it need be held against the wordings of its own words only."""
    try:
        found = json.loads(TABLE.read_text(encoding="utf-8"))["wordings"]
    except (OSError, ValueError, KeyError):  # a damaged installation still shows the English text
        return {}
    out: dict = {}
    for wording in found:
        words = [word for word in _bare(wording).split() if "{" not in word and "}" not in word]
        out.setdefault(max(words, key=len, default=""), []).append(wording)
    return out


@lru_cache(maxsize=None)
def _row(wording) -> tuple:
    """``(length of the fixed parts, the fixed parts)``; the wording with the most fixed text comes first. A full stop at
    the end does not count: ``height must be greater than zero`` is the better one for that sentence too."""
    parts = [p.replace("{{", "{").replace("}}", "}") for p in _FIELD.split(_bare(wording))[::2]]
    return sum(map(len, parts)), parts


def _whole(text, loose=False):
    """*text* translated when one wording made all of it, else None. A card or a report may have changed the case of
    its first letter. Only *loose* takes a wording one value of which holds a second message nothing is known of."""
    table, core = _patterns(), _bare(text)
    rows = [(-_row(wording)[0], n, wording, form)
            for n, form in enumerate((core, core[:1].swapcase() + core[1:]))
            for word in {"", *form.split()} for wording in table.get(word, ())]
    for _size, _n, wording, form in sorted(rows):
        parts = _row(wording)[1]
        match = all(part in form for part in parts) and re.fullmatch(
            "(.*?)".join(map(re.escape, parts)), form, re.DOTALL)
        if not match:
            continue
        values = match.groups()
        lead = "" if parts[0] else re.sub(r"\([^()]*\)", "", values[0])  # a colon in brackets starts no second message
        if not loose and (": " in lead or any(re.search(r"[.;]\s", value) and not _whole(value) for value in values)):
            continue
        by_field = dict(zip(map(int, _FIELD.findall(wording)), values))
        said = tr(wording).format(None, *(_word(translated(by_field[n + 1])) for n in range(len(values))))
        return _bare(said) + text[len(core):]
    return None


def translated(text) -> str:
    """The kernel's *text* in the interface language; what no wording covers stays as it is, and in English all."""
    text = str(text or "")
    if not current_language() or " " not in text:
        return text
    if text != text.strip():
        end = len(text.rstrip())
        start = end - len(text[:end].lstrip())
        return text[:start] + translated(text[start:end]) + text[end:]
    whole = _whole(text)
    if whole is not None:
        return whole
    code = _CODE.match(text)
    if code:
        return code.group(0) + translated(text[code.end():])
    ends = [m.end() for m in re.finditer(r"[.;]\s+", text)]
    for end in reversed(ends):  # two texts one after the other
        said = _whole(text[:end].rstrip()) or _whole(text[:end].rstrip().rstrip(".;"))
        if said is not None:
            sign = text[:end].rstrip()[-1]
            return said.rstrip(".;") + sign + " " + translated(text[end:])
    lead = re.match(r"[^:;.]{1,80}:\s+", text)  # after the above: a wording can hold a colon itself (F-2-12)
    if lead:
        return lead.group(0) + translated(text[lead.end():])
    return _whole(text, loose=True) or text


if __name__ == "__main__":
    if sys.argv[1:2] != ["--update"] or len(sys.argv) < 3:
        sys.exit(__doc__)
    extra = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if len(sys.argv) > 3 else ()
    result = update(sys.argv[2], extra)
    print("%d kernel texts translated, %d without %s" % (
        len(result["wordings"]), sum(len(v.split()) for v in result["without_german"].values()), sys.argv[2]))
