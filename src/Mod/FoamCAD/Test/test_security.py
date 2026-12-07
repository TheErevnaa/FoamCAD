# SPDX-License-Identifier: LGPL-2.1-or-later
"""Security review (FC11 deliverable), as checks rather than a document.

A security review written as prose is true on the day it is written. This is
the same review as executable assertions, so it is true on the day it is read
-- and it fails the build when it stops being true, which a PDF cannot.

What it protects, and why each one is here rather than on a list:

  * **§21.4: production automation must not expose unrestricted Python.** A
    setting can say that; the code has to mean it. The whole `foamcad` package
    is checked for `eval`, `exec`, `compile`, `subprocess` and friends, because
    the rule is only real if there is no path to them.
  * **The formula evaluator is the one exception**, and it is grammar-checked
    before it compiles anything. A formula is a string a user types, saved in a
    document, re-evaluated by an unattended study on a build machine. It is the
    single most attacker-reachable input in the product.
  * **No network, ever.** Nothing in FoamCAD's model needs one, so a socket
    import is either a mistake or an exfiltration path, and both are worth
    failing over.
  * **No pickle.** Loading a pickle executes it. A document format that
    unpickles is a document format that runs whatever it was sent.

Runs without FoamCAD: static analysis plus the pure evaluator.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

_PACKAGE = _MODULE / "foamcad"

from foamcad.capability import BuildProfile, OperatingMode, resolve  # noqa: E402
from foamcad.param import FormulaError, evaluate  # noqa: E402
from foamcad.publication import ManifestViolation, assert_no_topological_tokens  # noqa: E402
from foamcad.support import crash_report_path  # noqa: E402


def _sources():
    return sorted(_PACKAGE.rglob("*.py"))


def _tree(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def _calls(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            names.add(node.func.id)
    return names


class TestNoArbitraryExecution(unittest.TestCase):
    """§21.4, enforced rather than declared."""

    #: The one module allowed to compile anything, because it refuses
    #: everything first. See foamcad/param/formula.py.
    GRAMMAR_CHECKED = "formula.py"

    def test_nothing_but_the_formula_grammar_may_eval(self):
        offenders = []
        for path in _sources():
            if path.name == self.GRAMMAR_CHECKED:
                continue
            for call in _calls(path) & {"eval", "exec", "compile"}:
                offenders.append(f"{path.relative_to(_MODULE)} calls {call}()")
        self.assertEqual(
            offenders,
            [],
            "§21.4: production automation must not expose unrestricted Python. "
            f"Only {self.GRAMMAR_CHECKED} may compile, and only after checking "
            f"the AST against a whitelist: {offenders}",
        )

    def test_the_formula_module_checks_before_it_compiles(self):
        """The exception earns itself. Since CR-06 (PM-4) the checked tree is
        walked by an interpreter, so the formula module may not compile or
        execute Python at all, and it still refuses before evaluating."""
        path = _PACKAGE / "param" / "formula.py"
        self.assertIn("_check(tree", path.read_text(encoding="utf-8"))
        self.assertEqual(_calls(path) & {"eval", "exec", "compile"}, set())

    def test_no_subprocess_or_shell(self):
        offenders = []
        for path in _sources():
            for name in _imports(path):
                root = name.split(".")[0]
                if root in ("subprocess", "commands", "pty"):
                    offenders.append(f"{path.relative_to(_MODULE)} imports {name}")
            for call in _calls(path) & {"system", "popen", "spawn"}:
                offenders.append(f"{path.relative_to(_MODULE)} calls {call}()")
        self.assertEqual(offenders, [], f"no shell-out from the product: {offenders}")

    def test_no_pickle(self):
        """Loading a pickle executes it. A document format that unpickles runs
        whatever it was sent."""
        offenders = [
            f"{p.relative_to(_MODULE)} imports {n}"
            for p in _sources()
            for n in _imports(p)
            if n.split(".")[0] in ("pickle", "cPickle", "dill", "shelve", "marshal")
        ]
        self.assertEqual(offenders, [], f"no pickle anywhere: {offenders}")

    def test_no_network(self):
        """Nothing in FoamCAD's model needs one, so an import is either a
        mistake or an exfiltration path."""
        offenders = [
            f"{p.relative_to(_MODULE)} imports {n}"
            for p in _sources()
            for n in _imports(p)
            if n.split(".")[0]
            in ("socket", "urllib", "urllib2", "requests", "http", "ftplib", "telnetlib")
        ]
        self.assertEqual(offenders, [], f"the product makes no network calls: {offenders}")


class TestFormulaIsTheAttackSurface(unittest.TestCase):
    """A formula is saved in a document and re-run unattended. It is the most
    attacker-reachable input in the product; these are live attempts, not
    lint."""

    def refused(self, expression):
        with self.assertRaises(FormulaError, msg=f"{expression!r} was allowed"):
            evaluate(expression, {"a": 1.0})

    def test_import_and_builtins(self):
        self.refused('__import__("os").system("id")')
        self.refused("open('/etc/passwd').read()")
        self.refused("eval('1')")
        self.refused("exec('x=1')")

    def test_the_subclasses_escape(self):
        """The classic sandbox break: reach object.__subclasses__ through any
        value's dunder chain. It starts with a dot, and the grammar has no
        Attribute node."""
        self.refused("a.__class__")
        self.refused("().__class__.__bases__")

    def test_resource_exhaustion(self):
        """Python ints are unbounded: 2**10000000 is a hang typed into a
        length field, not a big number."""
        self.refused("2 ** 10000000")


class TestPolicyMeansIt(unittest.TestCase):
    """§15.8 / §19.5: the modes that promise no unrestricted Python."""

    def test_standard_mode_has_no_unrestricted_python(self):
        policy = resolve(BuildProfile.STANDARD, OperatingMode.STANDARD)
        self.assertFalse(policy.unrestricted_python)

    def test_a_worker_has_no_python_console(self):
        policy = resolve(BuildProfile.WORKER, OperatingMode.STANDARD)
        self.assertFalse(policy.python_console)
        self.assertFalse(policy.unrestricted_python)

    def test_developer_mode_marks_the_revision(self):
        """Unrestricted Python is available to a developer, and §21.4's price
        is that the revision says so for ever."""
        policy = resolve(BuildProfile.FULL, OperatingMode.DEVELOPER)
        if policy.unrestricted_python:
            self.assertTrue(policy.marks_revision_developer_modified)


class TestPublishedDataIsClean(unittest.TestCase):
    """Contract E: what leaves the product."""

    def test_a_face_token_cannot_be_published(self):
        with self.assertRaises(ManifestViolation):
            assert_no_topological_tokens({"patch": "Face17"})

    def test_a_nested_face_token_cannot_be_published(self):
        with self.assertRaises(ManifestViolation):
            assert_no_topological_tokens({"surfaces": [{"members": ["Face3"]}]})

    def test_clean_payloads_pass(self):
        assert_no_topological_tokens({"surfaces": [{"sem_id": "surfreg_01ABC"}]})


class TestWrittenPathsStayPut(unittest.TestCase):
    def test_a_crash_report_cannot_escape_its_directory(self):
        """The timestamp is ours, but it reaches a filename, and a separator in
        it would be a path traversal.

        Containment is the property, not the absence of dots. `_sanitise`
        replaces every separator, so "../../etc/passwd" lands as the file
        `crash-..-..-etc-passwd-1.txt` *inside* the reports directory -- an ugly
        name and a harmless one. An earlier version of this test demanded no
        ".." in the filename and failed on exactly that: it was asserting a
        proxy rather than the thing that matters.
        """
        directory = Path("reports").resolve()
        path = Path(crash_report_path(str(directory), "../../etc/passwd", 1)).resolve()
        self.assertEqual(path.parent, directory)
        for separator in ("/", "\\"):
            self.assertNotIn(separator, path.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
