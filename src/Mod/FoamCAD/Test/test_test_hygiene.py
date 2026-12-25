# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2452 / BUG-2453: no test module changes sys.modules or os.environ while it is being imported.

`unittest discover` imports every test module before it runs any test, so a stub put into sys.modules (or a
variable put into os.environ) at import time is in place for the whole run: test_feature_history and
test_edge_refind took another module's empty `Part`, and a Qt child in test_mcp_dead_session inherited
QT_QPA_PLATFORM=offscreen from options_offscreen_check. Install stubs in setUpModule / setUp and remove them in
tearDownModule / tearDown (or use patch.dict as a context manager).

Scanned: every Test/test_*.py and every Test/*.py one of them imports (the modules discover loads). Code that
runs at import is everything outside a function body (module level, class bodies, if/try/with/for blocks), plus
any call made there to a function of the same file, or of another Test module, that does the mutation. A
statement that truly must do it carries `# test-hygiene-ok: <reason>` on its first line.

The scan cannot see what an imported module does as it loads (Distribution/run_checks.py sets
FOAMCAD_VERIFY_INCREMENTAL; a build's bin on sys.path loads the native runtime), so a second test loads the whole
suite the way discover does, in a child process, and compares os.environ and the stand-in modules before and after.
"""
import ast
import json
import os
import re
import subprocess
import sys
import types
import unittest
import warnings
from pathlib import Path

TEST = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST))
from _module_stubs import patch_modules  # noqa: E402
MARKER = "test-hygiene-ok:"
MUTATORS = {"setdefault", "update", "pop", "popitem", "clear", "__setitem__", "__delitem__"}
# Loads every test module as `unittest discover` does; prints the stand-in modules (no import spec, no file) and
# the environment variables that loading left behind.
_LOAD = """
import json, os, sys, unittest
# What these set as they load is theirs, not a test module's: third-party libraries, and the program itself when this
# Python is the build's own (its start-up puts bin on PATH and makes the module Image).
for name in ("PySide6.QtWidgets", "pivy.coin", "FoamApp"):
    try:
        __import__(name)
    except ImportError:
        pass
environ, modules = dict(os.environ), set(sys.modules)
unittest.TestLoader().discover(sys.argv[1], pattern="test_*.py")
stand_ins = sorted(n for n in set(sys.modules) - modules if sys.modules[n] is not None
                   and getattr(sys.modules[n], "__spec__", None) is None and not hasattr(sys.modules[n], "__file__"))
changed = sorted(k for k in set(environ) | set(os.environ) if environ.get(k) != os.environ.get(k))
print(json.dumps({"stand_ins": stand_ins, "environ": changed}))
"""


def _is_guarded(node):
    """sys.modules / os.environ (or a bare `modules` / `environ` taken from them)."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return (node.value.id, node.attr) in {("sys", "modules"), ("os", "environ")}
    return isinstance(node, ast.Name) and node.id in {"modules", "environ"}


def _mutation(node):
    """A description when ``node`` itself writes sys.modules / os.environ, else None."""
    targets = []
    if isinstance(node, ast.Assign):
        targets = list(node.targets)  # a copy: popping below must not empty the tree's own list
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        targets = [node.target]
    elif isinstance(node, ast.Delete):
        targets = list(node.targets)
    while targets:
        target = targets.pop()
        if isinstance(target, (ast.Tuple, ast.List)):
            targets.extend(target.elts)
        elif isinstance(target, ast.Subscript) and _is_guarded(target.value):
            return "writes " + ast.unparse(target.value)  # (an attribute set on sys.modules["X"] is not)
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in MUTATORS and _is_guarded(func.value):
            return "calls %s.%s" % (ast.unparse(func.value), func.attr)
        if isinstance(func, ast.Attribute) and func.attr in {"putenv", "unsetenv"} and \
                isinstance(func.value, ast.Name) and func.value.id == "os":
            return "calls os." + func.attr
        # patch.dict(sys.modules, ...).start() never stopped at import
        if isinstance(func, ast.Attribute) and func.attr == "start" and isinstance(func.value, ast.Call):
            inner = func.value
            if inner.args and _is_guarded(inner.args[0]) and ast.unparse(inner.func).endswith("dict"):
                return "starts a patch.dict of " + ast.unparse(inner.args[0])
            if ast.unparse(inner.func).endswith("patch_modules"):
                return "starts a patch_modules of sys.modules"
    return None


def _import_time_nodes(tree):
    """Every node executed when the module is imported (function bodies are skipped)."""
    stack = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for default in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                stack.append(default)
            stack.extend(getattr(node, "decorator_list", []))
            continue
        if isinstance(node, ast.If) and ast.unparse(node.test).replace("'", '"') == '__name__ == "__main__"':
            stack.extend(node.orelse)  # the body runs only as a script, never on import
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _mutating_functions(tree, lines=None):
    """Names of the file's functions that write sys.modules / os.environ, directly or through each other.

    A function whose `def` line carries the marker is a sanctioned loader (it registers a real module it has
    just loaded from a file, as an import would): calls to it are not flagged."""
    functions = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if lines is not None:
        functions = {k: f for k, f in functions.items() if MARKER not in lines[f.lineno - 1]}
    found = {name for name, fn in functions.items() if any(_mutation(n) for n in ast.walk(fn))}
    grew = True
    while grew:
        grew = False
        for name, fn in functions.items():
            if name not in found and any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                                         and n.func.id in found for n in ast.walk(fn)):
                found.add(name)
                grew = True
    return found


def violations(path, shared=frozenset(), others=None):
    """``shared``: names of functions / methods in the Test helper modules that write sys.modules / os.environ
    (ModuleStubs.install ...); a call to one at import is flagged unless it is a `with` item.
    ``others``: {Test module name: its mutating functions}, for a function imported from another test module
    (`from test_x import _stub; _stub()`, or `import test_x as base; base._stub()`)."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source, str(path))
    helpers = set(_mutating_functions(tree, lines))
    aliases = {}  # local alias -> mutating functions of the Test module it names
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in (others or {}):
            helpers.update(a.asname or a.name for a in node.names if a.name in others[node.module])
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name in (others or {}):
                    aliases[a.asname or a.name] = others[a.name]
    in_with = {id(item.context_expr) for node in ast.walk(tree) if isinstance(node, (ast.With, ast.AsyncWith))
               for item in node.items}
    found = []
    for node in _import_time_nodes(tree):
        what = _mutation(node)
        if what is None and isinstance(node, ast.Call) and id(node) not in in_with:
            name = node.func.id if isinstance(node.func, ast.Name) else \
                node.func.attr if isinstance(node.func, ast.Attribute) else None
            owner = node.func.value.id if isinstance(node.func, ast.Attribute) and \
                isinstance(node.func.value, ast.Name) else None
            if (isinstance(node.func, ast.Name) and name in helpers) or name in shared or \
                    name in aliases.get(owner, ()):
                what = "calls %s(), which writes sys.modules / os.environ" % name
        if what is None:
            continue
        if MARKER in lines[node.lineno - 1]:
            continue
        found.append("%s:%d %s" % (path.name, node.lineno, what))
    return found


_CONTAINERS = {("sys", "modules"): "sys.modules", ("os", "environ"): "os.environ"}
_TEARDOWN_WORDS = ("teardown", "restore", "cleanup", "remove", "uninstall", "stop", "reset", "undo")
_BARE = {}  # name -> container, for a file that does `from sys import modules` / `from os import environ`
_ANY = object()  # a key the scan cannot read (a variable): any restore of the container may be its restore


def _container(node):
    """"sys.modules" / "os.environ" when ``node`` names one of them, else None."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return _CONTAINERS.get((node.value.id, node.attr))
    if isinstance(node, ast.Name):
        return _BARE.get(node.id)
    return None


def _key(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else _ANY


def _write(node):
    """(container, key) that ``node`` adds or overwrites -- an assignment, setdefault, update, putenv, a started
    patch.dict -- else None. Removals are not writes: they are how a test restores."""
    targets = list(node.targets) if isinstance(node, ast.Assign) else \
        [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
    while targets:
        target = targets.pop()
        if isinstance(target, (ast.Tuple, ast.List)):
            targets.extend(target.elts)
        elif isinstance(target, ast.Subscript) and _container(target.value):
            return _container(target.value), _key(target.slice)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        func = node.func
        if func.attr in {"setdefault", "__setitem__"} and _container(func.value):
            return _container(func.value), _key(node.args[0]) if node.args else _ANY
        if func.attr == "update" and _container(func.value):
            return _container(func.value), _ANY
        if func.attr == "putenv" and isinstance(func.value, ast.Name) and func.value.id == "os":
            return "os.environ", _key(node.args[0]) if node.args else _ANY
        if func.attr == "start" and isinstance(func.value, ast.Call) and func.value.args and \
                ast.unparse(func.value.func).endswith("dict") and _container(func.value.args[0]):
            return _container(func.value.args[0]), _ANY
        if func.attr == "start" and isinstance(func.value, ast.Call) and \
                ast.unparse(func.value.func).endswith("patch_modules"):
            return "sys.modules", _ANY
    return None


def _same(a, b):
    return a is _ANY or b is _ANY or a == b


def _arg_key(call):
    return _key(call.args[0]) if call.args else _ANY


def _restores(scope, container, key):
    """True when ``scope`` (a node, or a list of them) puts ``container[key]`` back: deletes or pops it,
    reassigns it, clears / updates the container, stops a patcher, or registers a cleanup that does."""
    for top in scope if isinstance(scope, list) else [scope]:
        for node in ast.walk(top):
            if isinstance(node, ast.Delete) and any(isinstance(t, ast.Subscript) and _container(t.value) == container
                                                    and _same(_key(t.slice), key) for t in node.targets):
                return True
            written = _write(node)
            if written and written[0] == container and _same(written[1], key) and \
                    not (isinstance(node, ast.Call) and node.func.attr == "start"):
                return True  # in a finally / teardown, a write is the restore of a saved value
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                if attr in {"pop", "__delitem__"} and _container(node.func.value) == container and \
                        _same(_arg_key(node), key):
                    return True
                if attr in {"popitem", "clear", "update"} and _container(node.func.value) == container:
                    return True
                if attr in {"stop", "stopall"}:
                    return True
                if attr == "unsetenv" and container == "os.environ" and _same(_arg_key(node), key):
                    return True
                if attr in {"addCleanup", "addClassCleanup", "addModuleCleanup", "enterContext", "callback"}:
                    text = ast.unparse(node)
                    if ".stop" in text or "remove" in text or "restore" in text:
                        return True
                    named = [a for a in node.args[1:] if isinstance(a, ast.Constant)]
                    if container.split(".")[1] in text and (key is _ANY or not named or
                                                            any(_same(_key(a), key) for a in named)):
                        return True
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and \
                    node.func.id in {"addModuleCleanup", "addClassCleanup"}:
                return True
    return False


def _is_teardown(name):
    return any(word in name.lower() for word in _TEARDOWN_WORDS)


def run_time_violations(path):
    """Writes to sys.modules / os.environ anywhere in the file that nothing visible undoes.

    A write is accepted inside `with patch.dict(...)` (or a ModuleStubs `with`), inside a finally block, in a
    function whose name says it restores (tearDown*, *restore*, *cleanup*, remove, ...), or when the try /
    function / class / module that holds it also restores the same key of the same container (a finally, an
    addCleanup, a patcher's stop, a tearDown method or tearDownModule that pops / reassigns it; a key held in a
    variable matches any). A helper function is accepted when every caller is. Otherwise it needs the marker,
    on its line or on its function's def line."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source, str(path))
    _BARE.clear()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in ("sys", "os"):
            for a in node.names:
                if (node.module, a.name) in _CONTAINERS:
                    _BARE[a.asname or a.name] = _CONTAINERS[(node.module, a.name)]
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node

    def chain(node):
        while node in parents:
            node = parents[node]
            yield node

    def functions(body):
        return [n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]

    module_down = [n for n in functions(tree.body) if n.name == "tearDownModule"]
    module_assigned = any(isinstance(n, ast.Assign) and "tearDownModule" in ast.unparse(n) for n in tree.body)

    def class_restores(cls, container, key):
        if any(_restores(d, container, key) for d in functions(cls.body) if _is_teardown(d.name)):
            return True
        return any(isinstance(n, ast.Assign) and any(_is_teardown(ast.unparse(t)) for t in n.targets)
                   for n in cls.body)  # tearDown = fixture.stop

    def by_cleanup(function, container, key):
        return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and
                   n.func.attr in {"addCleanup", "addClassCleanup", "enterContext"} and _restores(n, container, key)
                   for n in ast.walk(function))

    def accepted(node, container, key, depth=0):
        child = node
        for parent in chain(node):
            if isinstance(parent, (ast.With, ast.AsyncWith)) and child in parent.body and any(
                    ast.unparse(item.context_expr.func if isinstance(item.context_expr, ast.Call)
                                else item.context_expr).endswith(("dict", "STUBS", "ModuleStubs", "patch_modules"))
                    for item in parent.items):
                return True
            if isinstance(parent, ast.Try) and (child in parent.finalbody or
                                                _restores(parent.finalbody, container, key)):
                return True
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if _is_teardown(parent.name) or by_cleanup(parent, container, key) or any(
                        isinstance(t, ast.Try) and _restores(t.finalbody, container, key) for t in ast.walk(parent)):
                    return True
                if parent.name == "setUpModule" and (module_assigned or any(_restores(d, container, key)
                                                                            for d in module_down)):
                    return True
            if isinstance(parent, ast.ClassDef) and class_restores(parent, container, key):
                return True
            child = parent
        # a helper: accepted when each caller is
        function = next((p for p in chain(node) if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef))), None)
        if function is None or depth > 3:
            return False
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and (
            (isinstance(n.func, ast.Name) and n.func.id == function.name) or
            (isinstance(n.func, ast.Attribute) and n.func.attr == function.name))]
        refs = [n for n in ast.walk(tree) if isinstance(n, (ast.Name, ast.Attribute)) and
                (getattr(n, "id", None) or getattr(n, "attr", None)) == function.name and
                not isinstance(parents.get(n), ast.Call)]
        return bool(calls) and not refs and all(accepted(c, container, key, depth + 1) for c in calls)

    found = []
    for node in ast.walk(tree):
        written = _write(node)
        if written is None or MARKER in lines[node.lineno - 1] or accepted(node, *written):
            continue
        if any(isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)) and MARKER in lines[p.lineno - 1]
               for p in chain(node)):
            continue  # a sanctioned loader: its def line says why
        found.append("%s:%d writes %s and nothing restores it" % (path.name, node.lineno, written[0]))
    return found


def raw_module_patch_violations(path):
    """BUG-2590: a `mock.patch.dict(sys.modules, ...)` puts back the whole old sys.modules when it ends, so it also
    drops the compiled modules (Part, Materials, _PartDesign ...) first imported while it was active. Under
    FoamCADCmd the next import of Part runs its native init again, and PartDesign's Body then refuses a
    PartDesign::Plane: test_assembly_gui_contract broke test_datum_edit_native that way. Use
    `_module_stubs.patch_modules` (patch.dict that keeps them) or `ModuleStubs`; a patch.dict made after the
    native modules are certainly imported carries the marker with that reason."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    found = []
    for node in ast.walk(ast.parse(source, str(path))):
        if not isinstance(node, ast.Call) or not ast.unparse(node.func).endswith(("patch.dict", "_patch_dict")):
            continue
        target = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "in_dict"), None)
        named = isinstance(target, ast.Constant) and target.value == "sys.modules"
        modules = target is not None and _is_guarded(target) and "environ" not in ast.unparse(target)
        if (modules or named) and MARKER not in lines[node.lineno - 1]:
            found.append("%s:%d patch.dict of sys.modules: use _module_stubs.patch_modules" % (path.name, node.lineno))
    return found


NATIVE = {"FoamApp", "FoamGui", "Part", "Sketcher", "PartDesign", "Import", "ImportGui", "Mesh", "MeshPart",
          "TechDraw", "Draft", "Arch", "Assembly", "Spreadsheet", "Materials", "Measure", "FreeCAD", "FreeCADGui"}


def unguarded_native_violations(path):
    """A test_*.py must load under plain CPython in both run forms (`python -m unittest Test.<name>` and discover).

    So at module level (a statement directly in the module body, not under if / try / with): no import of a
    native FoamCAD module -- it fails with ModuleNotFoundError outside FoamCADCmd -- and no `raise SkipTest`,
    which discover reports as a skip but `python -m unittest Test.<name>` lets escape as a traceback. Put the
    imports under `if native_foamcad() is None: def setUpModule(): raise SkipTest(...) else: ...`, in a
    setUpModule / setUpClass, or under `with` a ModuleStubs that stands them in."""
    lines = path.read_text(encoding="utf-8").splitlines()
    tree = ast.parse("\n".join(lines), str(path))
    found = []
    for node in tree.body:
        what = None
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] in NATIVE for a in node.names):
            what = "imports %s at module level" % ", ".join(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] in NATIVE:
            what = "imports from %s at module level" % node.module
        elif isinstance(node, ast.If):
            for raised in (n for n in node.body if isinstance(n, ast.Raise) and n.exc is not None):
                if "SkipTest" in ast.unparse(raised.exc):
                    what = "raises SkipTest at import (escapes `python -m unittest Test.%s`)" % path.stem
                    node = raised
        elif isinstance(node, ast.Raise) and node.exc is not None and "SkipTest" in ast.unparse(node.exc):
            what = "raises SkipTest at import (escapes `python -m unittest Test.%s`)" % path.stem
        if what and MARKER not in lines[node.lineno - 1]:
            found.append("%s:%d %s" % (path.name, node.lineno, what))
    return found


def scanned_files():
    tests = sorted(TEST.glob("test_*.py"))
    local = {p.stem: p for p in TEST.glob("*.py")}
    files = {p.stem: p for p in tests}
    for path in tests:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module.split(".")[0]]
            for name in names:
                if name in local:
                    files.setdefault(name, local[name])
    return sorted(files.values())


class ImportTimeHygiene(unittest.TestCase):
    def test_no_test_module_changes_sys_modules_or_environ_at_import(self):
        files = scanned_files()
        others = {p.stem: _mutating_functions(ast.parse(p.read_text(encoding="utf-8"))) for p in files}
        shared = frozenset().union(*(m for stem, m in others.items() if not stem.startswith("test_")))
        found = [v for path in files for v in violations(path, shared, others)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_no_test_leaves_a_write_to_sys_modules_or_environ_behind(self):
        """The run-time half: test_a10_ux_shell's setdefault of a FoamApp MagicMock inside a test made
        test_publish, much later, believe it ran inside FoamCAD."""
        # What discover loads into one process: the test_*.py modules and the Test helpers they import. A *_check.py
        # runs in a process of its own (FoamCADCmd / gui_evidence), whose environment ends with it.
        files = [p for p in scanned_files() if p.name != "_module_stubs.py"]  # ModuleStubs is the restore
        found = [v for path in files for v in run_time_violations(path)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_run_time_scan_sees_each_form(self):
        cases = {
            "import sys\nclass T:\n    def test(self):\n        sys.modules.setdefault('FoamApp', 1)\n": 1,
            "import os\ndef helper():\n    os.environ['Q'] = 'x'\nclass T:\n    def test(self):\n        helper()\n": 1,
            "import os\ndef f():\n    os.putenv('Q', 'x')\n": 1,
            "import sys\ndef f():\n    sys.modules.update({'a': 1})\n": 1,
            "import sys\nfrom unittest import mock\ndef f():\n    with mock.patch.dict(sys.modules, {}):\n"
            "        sys.modules['a'] = 1\n": 0,
            "from _module_stubs import patch_modules\nimport sys\ndef f():\n    with patch_modules({}):\n"
            "        sys.modules['a'] = 1\n": 0,
            "from _module_stubs import patch_modules\nclass T:\n    def test(self):\n"
            "        patch_modules({'a': 1}).start()\n": 1,
            "import sys\ndef f():\n    sys.modules['a'] = 1\n    try:\n        pass\n    finally:\n"
            "        sys.modules.pop('a')\n": 0,
            "import sys\nclass T:\n    def setUp(self):\n        sys.modules['a'] = 1\n"
            "        self.addCleanup(sys.modules.pop, 'a')\n": 0,
            "import sys\nclass T:\n    def setUp(self):\n        sys.modules['a'] = 1\n    def tearDown(self):\n"
            "        del sys.modules['a']\n": 0,
            "import sys\ndef setUpModule():\n    sys.modules['a'] = 1\ndef tearDownModule():\n"
            "    sys.modules.pop('a', None)\n": 0,
            "import sys\ndef setUpModule():\n    sys.modules['a'] = 1\n": 1,
            "import sys\ndef f():\n    sys.modules['a'] = 1  # test-hygiene-ok: a real module, loaded as import would\n": 0,
            "import sys\ndef helper():\n    sys.modules['a'] = 1\nclass T:\n    def setUp(self):\n        helper()\n"
            "    def tearDown(self):\n        sys.modules.pop('a')\n": 0,
        }
        tmp = TEST / "__pycache__"
        tmp.mkdir(exist_ok=True)
        probe = tmp / "_hygiene_run_probe.py"
        try:
            for source, expected in cases.items():
                probe.write_text(source, encoding="utf-8")
                self.assertEqual(len(run_time_violations(probe)), expected, source)
        finally:
            probe.unlink(missing_ok=True)

    def test_no_test_patches_sys_modules_with_a_bare_patch_dict(self):
        files = [p for p in sorted(TEST.glob("*.py")) if p.name not in ("_module_stubs.py", Path(__file__).name)]
        found = [v for path in files for v in raw_module_patch_violations(path)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_module_patch_scan_sees_each_form(self):
        cases = {
            "import sys\nfrom unittest import mock\nwith mock.patch.dict(sys.modules, {'a': 1}):\n    pass\n": 1,
            "import sys\nfrom unittest.mock import patch\np = patch.dict(sys.modules, {'a': 1})\n": 1,
            "from unittest.mock import patch\nwith patch.dict('sys.modules', {'a': 1}):\n    pass\n": 1,
            "import sys\nfrom unittest import mock\nwith mock.patch.dict(sys.modules):\n    pass\n": 1,
            "import sys\nfrom unittest import mock\nmock.patch.dict(in_dict=sys.modules, values={})\n": 1,
            "import os\nfrom unittest import mock\nwith mock.patch.dict(os.environ, {'Q': 'x'}):\n    pass\n": 0,
            "from _module_stubs import patch_modules\nwith patch_modules({'a': 1}):\n    pass\n": 0,
            "import sys\nfrom unittest import mock\nwith mock.patch.dict(sys.modules, {}):  "
            "# test-hygiene-ok: Part is imported above\n    pass\n": 0,
        }
        tmp = TEST / "__pycache__"
        tmp.mkdir(exist_ok=True)
        probe = tmp / "_hygiene_module_patch_probe.py"
        try:
            for source, expected in cases.items():
                probe.write_text(source, encoding="utf-8")
                self.assertEqual(len(raw_module_patch_violations(probe)), expected, source)
        finally:
            probe.unlink(missing_ok=True)

    def test_patch_modules_keeps_a_compiled_module_and_drops_the_rest(self):
        """The helper itself: what patch.dict restores, except a compiled module imported meanwhile."""
        import importlib.machinery
        import types
        sys.path.insert(0, str(TEST))
        try:
            from _module_stubs import patch_modules
        finally:
            sys.path.remove(str(TEST))
        compiled = types.ModuleType("_cxx_compiled_probe")
        compiled.__spec__ = importlib.machinery.ModuleSpec(
            "_cxx_compiled_probe", importlib.machinery.ExtensionFileLoader("_cxx_compiled_probe", "x.pyd"))
        plain = types.ModuleType("_cxx_plain_probe")
        stub = types.ModuleType("_cxx_stub_probe")
        with patch_modules({"_cxx_stub_probe": stub}):
            self.assertIs(sys.modules["_cxx_stub_probe"], stub)
            sys.modules["_cxx_compiled_probe"] = compiled
            sys.modules["_cxx_plain_probe"] = plain
        try:
            self.assertNotIn("_cxx_stub_probe", sys.modules)
            self.assertNotIn("_cxx_plain_probe", sys.modules)
            self.assertIs(sys.modules.get("_cxx_compiled_probe"), compiled)
        finally:
            sys.modules.pop("_cxx_compiled_probe", None)

    def test_every_test_module_loads_without_the_native_runtime_in_both_run_forms(self):
        found = [v for path in sorted(TEST.glob("test_*.py")) for v in unguarded_native_violations(path)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_native_scan_sees_each_form(self):
        cases = {
            "import FoamApp\n": 1,
            "import Part as P\n": 1,
            "from FoamApp import Vector\n": 1,
            "import unittest\nif x is None:\n    raise unittest.SkipTest('no')\n": 1,
            "import unittest\nraise unittest.SkipTest('no')\n": 1,
            "if x is None:\n    def setUpModule():\n        raise SkipTest('no')\nelse:\n    import FoamApp\n": 0,
            "try:\n    import FoamApp\nexcept ImportError:\n    FoamApp = None\n": 0,
            "with _STUBS:\n    import FoamGui\n": 0,
            "def setUpModule():\n    import Part\n": 0,
            "import PySide6\nfrom foamcad.facade import Facade\n": 0,
        }
        tmp = TEST / "__pycache__"
        tmp.mkdir(exist_ok=True)
        probe = tmp / "_hygiene_native_probe.py"
        try:
            for source, expected in cases.items():
                probe.write_text(source, encoding="utf-8")
                self.assertEqual(len(unguarded_native_violations(probe)), expected, source)
        finally:
            probe.unlink(missing_ok=True)

    def test_loading_the_suite_changes_neither(self):
        done = subprocess.run([sys.executable, "-c", _LOAD, str(TEST)], cwd=str(TEST.parent), capture_output=True,
                              text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-4000:])
        found = json.loads(done.stdout.strip().splitlines()[-1])
        # A C extension makes spec-less submodules too (pyexpat.errors, cython_runtime): a stand-in is one this
        # suite names, as a string in one of its files.
        named = {n.value for p in TEST.glob("*.py") for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
                 if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        found["stand_ins"] = [n for n in found["stand_ins"] if n in named]
        self.assertEqual(found, {"stand_ins": [], "environ": []},
                         "loading the suite left these stand-in modules in sys.modules / changed these variables")

    def test_the_scan_sees_each_form(self):
        cases = {
            "import sys\nsys.modules['Part'] = 1\n": 1,
            "import sys\nsys.modules.setdefault('Part', 1)\n": 1,
            "import os\nos.environ.setdefault('Q', 'x')\n": 1,
            "import os\nos.environ['Q'] = 'x'\n": 1,
            "import sys\nfor n in 'ab':\n    sys.modules[n] = 1\n": 1,
            "import sys\nclass T:\n    sys.modules.update({})\n": 1,
            "import sys\ndef _stub(n):\n    sys.modules[n] = 1\n_stub('a')\n": 1,
            "import sys\nfrom unittest import mock\nmock.patch.dict(sys.modules, {}).start()\n": 1,
            "from _module_stubs import patch_modules\npatch_modules({}).start()\n": 1,
            "from _module_stubs import patch_modules\nwith patch_modules({}):\n    pass\n": 0,
            "import sys\ndef setUpModule():\n    sys.modules['Part'] = 1\n": 0,
            "import sys\nsys.modules['x'] = 1  # test-hygiene-ok: needed by dataclasses\n": 0,
            "import sys\nfrom unittest import mock\nwith mock.patch.dict(sys.modules, {}):\n    pass\n": 0,
            "from _module_stubs import ModuleStubs\n_S = ModuleStubs({})\n_S.install()\n": 1,
            "from _module_stubs import ModuleStubs\n_S = ModuleStubs({})\nwith _S:\n    pass\n"
            "setUpModule, tearDownModule = _S.install, _S.remove\n": 0,
        }
        cases.update({
            "from test_x import _stub\n_stub()\n": 1,
            "import test_x as base\nbase._stub()\n": 1,
            "from test_x import _STUBS\nwith _STUBS:\n    pass\n": 0,
        })
        shared = _mutating_functions(ast.parse((TEST / "_module_stubs.py").read_text(encoding="utf-8")))
        others = {"test_x": {"_stub"}}
        tmp = TEST / "__pycache__"
        tmp.mkdir(exist_ok=True)
        probe = tmp / "_hygiene_probe.py"
        try:
            for source, expected in cases.items():
                probe.write_text(source, encoding="utf-8")
                self.assertEqual(len(violations(probe, shared, others)), expected, source)
        finally:
            probe.unlink(missing_ok=True)


_BUILD_LITERAL = re.compile(r"^[A-Za-z]:[\\/].*[\\/]build[\\/]release([\\/]|$)", re.IGNORECASE)


def build_literals(path):
    """Absolute paths into a build tree written into a check (BUG-2391): the check then runs that build whatever
    FOAMCAD_BUILD_DIR or the running FoamCADCmd says. Docstrings (prose) are not paths."""
    tree = ast.parse(path.read_bytes(), str(path))
    prose = {id(node.body[0].value) for node in ast.walk(tree)
             if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body
             and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    return ["%s:%d %s" % (path.name, node.lineno, node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in prose
            and _BUILD_LITERAL.match(node.value)]


class ModuleStubsRestore(unittest.TestCase):
    def test_a_module_bound_to_a_copy_of_an_earlier_with_is_dropped_too(self):
        """A module imported in a `with` while setUpModule's install holds, bound to a class of a module of the first
        `with` (solid_options, the FieldError of options_host), stayed in sys.modules, and test_lane3a_tools met two
        FieldError classes."""
        import types
        sys.path.insert(0, str(TEST))
        try:
            import _module_stubs
        finally:
            sys.path.remove(str(TEST))
        first, second = types.ModuleType("_p37_host"), types.ModuleType("_p37_options")
        for module in (first, second):
            module.__file__ = os.path.join(_module_stubs._ROOT, "Gui", module.__name__ + ".py")
        stubs = _module_stubs.ModuleStubs({"_p37_stub": types.ModuleType("_p37_stub")})
        try:
            with stubs:
                first.stub = sys.modules["_p37_stub"]
                first.FieldError = type("FieldError", (ValueError,), {"__module__": "_p37_host"})
                sys.modules["_p37_host"] = first
            stubs.install()         # setUpModule
            with stubs:             # a test's setUp
                self.assertIs(sys.modules["_p37_host"], first)
                second.FieldError = first.FieldError
                sys.modules["_p37_options"] = second
            self.assertNotIn("_p37_host", sys.modules)
            self.assertNotIn("_p37_options", sys.modules, "left behind, bound to a module that is gone")
            with stubs:
                self.assertIs(sys.modules["_p37_options"], second)
        finally:
            for key in ("_p37_host", "_p37_options", "_p37_stub"):
                sys.modules.pop(key, None)

    def test_a_swapped_in_package_does_not_leave_its_submodule_on_the_other_package(self):
        """BUG-4514: ModuleStubs drops a product package (Gui) bound to its stubs, puts it back in sys.modules while
        its tests run and the other package back afterwards. The restore of the package's attributes looked the
        package up by name after that, found the other one, and left the stale submodule on it (``from Gui import
        commands_display`` then read a module bound to a dead FoamApp). Whether it did depended on the set order of
        the dropped names, i.e. on PYTHONHASHSEED, so each round uses other names (other hashes, other orders)."""
        import types
        sys.path.insert(0, str(TEST))
        try:
            import _module_stubs
        finally:
            sys.path.remove(str(TEST))
        gui = os.path.join(_module_stubs._ROOT, "Gui")
        for round_ in range(24):
            name = "_bug4514_pkg_%d" % round_
            stub = types.ModuleType("_bug4514_stub")
            stubs = _module_stubs.ModuleStubs({"_bug4514_stub": stub})
            try:
                with stubs:                   # a test module imports the package and a submodule against the stub
                    package = types.ModuleType(name)
                    package.__file__ = os.path.join(gui, "__init__.py")
                    sub = types.ModuleType(name + ".sub")
                    sub.__file__ = os.path.join(gui, "_bug4514_sub.py")
                    sub.stub = stub
                    package.sub = sub
                    sys.modules[name], sys.modules[name + ".sub"] = package, sub
                self.assertNotIn(name, sys.modules, "the package bound to the stub is dropped")
                other = types.ModuleType(name)      # the package another test module imported meanwhile
                sys.modules[name] = other
                stubs.install()                     # this module's tests run against its own package again
                self.assertIs(sys.modules[name], package)
                self.assertIs(sys.modules[name + ".sub"], sub)
                self.assertIs(package.sub, sub)
                stubs.remove()
                self.assertIs(sys.modules.get(name), other)
                self.assertNotIn("sub", vars(other), "round %d: the dropped submodule was left on the other package"
                                 % round_)
            finally:
                for key in (name, name + ".sub", "_bug4514_stub"):
                    sys.modules.pop(key, None)


class CheckScriptHygiene(unittest.TestCase):
    def test_every_python_file_compiles_without_a_syntax_warning(self):
        """BUG-2394: a bare backslash in a docstring ("N:\\FoamCAD") is a SyntaxWarning now and an error later."""
        found = []
        for path in sorted(TEST.parent.rglob("*.py")):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                compile(path.read_bytes(), str(path), "exec")
            found += ["%s: %s" % (path.relative_to(TEST.parent), w.message) for w in caught
                      if issubclass(w.category, SyntaxWarning)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_no_check_names_a_fixed_build_tree(self):
        """BUG-2391: par_recompute_scaling_check started its workers from build/release while the parent ran a copy."""
        found = [v for folder in (TEST, TEST.parent / "Distribution") for path in sorted(folder.glob("*.py"))
                 for v in build_literals(path)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_build_literal_scan_sees_each_form(self):
        cases = {
            'EXE = r"N:\\FoamCAD\\foamcad-src\\build\\release\\bin\\FoamCADCmd.exe"\n': 1,
            'M = "D:/x/build/release/Mod/FoamCAD"\n': 1,
            '"""Run with D:\\\\x\\\\build\\\\release\\\\bin\\\\FoamCADCmd.exe."""\n': 0,
            'p = "build/release"\n': 0,
            'EXE = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe")\n': 0,
        }
        tmp = TEST / "__pycache__"
        tmp.mkdir(exist_ok=True)
        probe = tmp / "_hygiene_build_probe.py"
        try:
            for source, expected in cases.items():
                probe.write_text(source, encoding="utf-8")
                self.assertEqual(len(build_literals(probe)), expected, source)
        finally:
            probe.unlink(missing_ok=True)

    def test_no_check_defaults_its_output_folder_to_the_working_directory(self):
        """W7-X35: `os.environ.get("FOAMCAD_D6_OUT", ".")` put d6's PNGs into the repository root, where
        gui_evidence runs (until W7-X23); an output folder defaults to P24_CHECK_EVIDENCE or the temp folder.
        BUG-3524 (W7-X41): field_axis_gui_check defaulted to `Path.cwd()`, and a bare relative "x.png" saves there."""
        found = [v for path in sorted(TEST.glob("*.py")) for v in cwd_output_defaults(path)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_cwd_output_scan_sees_each_form(self):
        cases = {
            'out = Path(os.environ.get("FOAMCAD_D6_OUT", ".")).resolve()\n': 1,
            "out = Path(os.environ.get('FOAMCAD_X_OUT', ''))\n": 1,
            "out = os.environ.get('FOAMCAD_X_OUT', '')\n": 0,
            'out = os.environ.get("FOAMCAD_X_OUT", tempfile.gettempdir())\n': 0,
            'only = os.environ.get("FOAMCAD_CHANGESET_ONLY", "")\n': 0,
            'tmp = os.environ.get("TEMP", ".")\n': 0,
            'shots = Path(os.environ.get("FOAMCAD_FIELD_AXIS_SHOTS", str(Path.cwd()))).resolve()\n': 1,
            'shots = os.environ.get("FOAMCAD_X_SHOTS", os.getcwd())\n': 1,
            'window.grab().save("bug070-circular-pattern-centre.png")\n': 1,
            'view.saveImage("end-on.png", 800, 600, "Current")\n': 1,
            'window.grab().save(str(out / "end-on.png"))\n': 0,
            'cwd = os.getcwd()\n': 0,
        }
        tmp = TEST / "__pycache__"
        tmp.mkdir(exist_ok=True)
        probe = tmp / "_hygiene_cwd_probe.py"
        try:
            for source, expected in cases.items():
                probe.write_text(source, encoding="utf-8")
                self.assertEqual(len(cwd_output_defaults(probe)), expected, source)
        finally:
            probe.unlink(missing_ok=True)


def _calls_cwd(node):
    return any(isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) in ("cwd", "getcwd")
               for n in ast.walk(node))


def cwd_output_defaults(path):
    """`os.environ.get("FOAMCAD_*_OUT", ".")`, or `Path(os.environ.get("FOAMCAD_*_OUT", ""))`, in a check: unset, its
    evidence lands in the working directory. A bare "" default that means "write nothing" is not one. BUG-3524: so
    does a `FOAMCAD_*` folder that defaults to `Path.cwd()`/`os.getcwd()`, and an image saved under a bare relative
    name (`.save("x.png")`, `saveImage("x.png", ...)`)."""
    tree = ast.parse(path.read_bytes(), str(path))
    in_path = {id(arg) for node in ast.walk(tree) if isinstance(node, ast.Call)
               and getattr(node.func, "id", getattr(node.func, "attr", "")) == "Path" for arg in node.args}
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        name = getattr(node.func, "attr", "")
        first = node.args[0]
        if (name == "get" and len(node.args) == 2 and isinstance(first, ast.Constant) and isinstance(first.value, str)
                and first.value.startswith("FOAMCAD_")):
            default = node.args[1]
            if isinstance(default, ast.Constant) and isinstance(default.value, str):
                if re.fullmatch(r"FOAMCAD_[A-Z0-9_]*_OUT", first.value) and (
                        default.value == "." or (default.value == "" and id(node) in in_path)):
                    found.append("%s:%d %s" % (path.name, node.lineno, first.value))
            elif _calls_cwd(default):
                found.append("%s:%d %s defaults to the working directory" % (path.name, node.lineno, first.value))
        elif (name in ("save", "saveImage") and isinstance(first, ast.Constant) and isinstance(first.value, str)
              and first.value.lower().endswith((".png", ".jpg", ".jpeg", ".bmp"))
              and not os.path.isabs(first.value)):
            found.append("%s:%d %s saves %r in the working directory" % (path.name, node.lineno, name, first.value))
    return found


class PatchModulesKeepsQtResources(unittest.TestCase):
    """BUG-4958: test_draft_helpers_install imported the real Draft_rc inside a patch_modules, which dropped it again.
    Qt reads its bytes through plain pointers, so a later test's first Qt resource ended the whole run."""

    def test_a_resource_module_first_imported_meanwhile_stays(self):
        resource, plain = types.ModuleType("zz_probe_rc"), types.ModuleType("zz_probe_plain")
        resource.qt_resource_data = b"icons"
        self.addCleanup(sys.modules.pop, "zz_probe_rc", None)
        with patch_modules({}):
            sys.modules["zz_probe_rc"], sys.modules["zz_probe_plain"] = resource, plain
        self.assertIs(sys.modules.get("zz_probe_rc"), resource)
        self.assertNotIn("zz_probe_plain", sys.modules)


if __name__ == "__main__":
    unittest.main()
