# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5026: every global name a module reads is bound in it (static, nothing is imported).

A name used without its import is only found when that line runs: Boundary Surface's button did nothing because its
fields() called tr() in a module that never imported it.
"""
import builtins
import re
import symtable
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]


def undefined_names(source, path="<text>"):
    """[(line of the scope, name)] of the global names *source* reads and never binds. Star imports: not judged."""
    if re.search(r"^\s*from \S+ import \*", source, re.M):
        return []
    top = symtable.symtable(source, path, "exec")
    known = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    scopes, found = [top], []
    for scope in scopes:
        scopes.extend(scope.get_children())
        known |= {s.get_name() for s in scope.get_symbols() if s.is_declared_global() and s.is_assigned()}
    for scope in scopes:
        for s in scope.get_symbols():
            name = s.get_name()
            if s.is_referenced() and (scope is top or s.is_global()) and name not in known \
                    and not hasattr(builtins, name) and not (name.startswith("__") and name.endswith("__")):
                found.append((scope.get_lineno(), name))
    return found


class UndefinedNames(unittest.TestCase):
    def test_the_scan_sees_a_missing_import(self):
        self.assertEqual(undefined_names("def f():\n    return tr('x')\n"), [(1, "tr")])
        self.assertEqual(undefined_names("from i import tr\ndef f(a):\n    return tr(a), len(a)\n"), [])

    def test_gui_and_foamcad_modules(self):
        bad = []
        for folder in ("Gui", "foamcad"):
            for path in sorted((MODULE / folder).rglob("*.py")):
                bad += ["%s:%d %s" % (path.relative_to(MODULE), line, name)
                        for line, name in undefined_names(path.read_text(encoding="utf-8"), str(path))]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
