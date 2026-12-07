# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2649: a check that profiles with the pure-Python ``profile`` module must not call enable()/disable().

``profile.Profile`` (unlike ``cProfile.Profile``) has neither; the per-thread profile BUG-1763 wants is
``Profile.runcall``. The w3 check raised AttributeError in its first cancel round until 2026-11-14.
"""
import ast
import profile
import time
import unittest
from pathlib import Path

TEST = Path(__file__).resolve().parent


def _profile_misuse(path):
    """Lines that call enable()/disable() in a file that imports the pure-Python profile module."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
               for alias in node.names if alias.name == "profile"}
    if not aliases:
        return []
    uses_cprofile = any(isinstance(node, ast.Import) and any(a.name == "cProfile" for a in node.names)
                        for node in ast.walk(tree))
    if uses_cprofile:
        return []  # ambiguous; none of the checks mixes the two today
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute) and node.func.attr in ("enable", "disable")
            and isinstance(node.func.value, ast.Name) and "prof" in node.func.value.id.lower()]


class ProfileApi(unittest.TestCase):
    def test_pure_python_profile_has_runcall_not_enable(self):
        profiler = profile.Profile(time.perf_counter)
        self.assertFalse(hasattr(profiler, "enable"))
        self.assertEqual(profiler.runcall(sum, (1, 2, 3)), 6)

    def test_w3_check_profiles_with_runcall(self):
        source = (TEST / "w3_pending_cancel_gui_check.py").read_text(encoding="utf-8")
        self.assertIn("profiler.runcall(", source)
        self.assertEqual(_profile_misuse(TEST / "w3_pending_cancel_gui_check.py"), [])

    def test_no_check_calls_enable_on_a_pure_python_profile(self):
        bad = {path.name: lines for path in sorted(TEST.glob("*.py")) if (lines := _profile_misuse(path))}
        self.assertEqual(bad, {})


if __name__ == "__main__":
    unittest.main()
