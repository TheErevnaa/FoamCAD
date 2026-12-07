# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3650: the units chip called US customary (schema 2) "SI mm/kg" and read only the preference."""
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import statusbar  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

DATA = Path(__file__).resolve().parents[3] / "Base" / "UnitsSchemasData.h"


class UnitsChip(unittest.TestCase):
    def test_names_follow_the_schema_table(self):
        table = dict((int(n), d) for n, d in re.findall(
            r'^\{ (\d+), "\w+", "[^"]*"\s*,.*?QT_TRANSLATE_NOOP\("UnitsApi", "([^"]+)"\)', DATA.read_text(
                encoding="utf-8"), re.M))
        self.assertEqual(set(table), set(statusbar.UNIT_SCHEMA_NAMES))
        for number, description in table.items():
            first_word = description.split()[0]
            self.assertTrue(statusbar.units_label(number).startswith(first_word), (number, description))
        self.assertTrue(statusbar.units_label(2).startswith("US customary"))

    def test_schema_in_force_is_read(self):
        app = types.SimpleNamespace(Units=types.SimpleNamespace(getSchema=lambda: 2))
        with mock.patch.object(statusbar, "FoamApp", app):
            self.assertEqual(statusbar._units_text(), "US customary in/lb")


if __name__ == "__main__":
    unittest.main()
