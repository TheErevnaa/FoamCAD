# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 MD-A0068 (D-B045-1): Mass Properties offers the materials of Measure's Material list at the same densities."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.cad import materials  # noqa: E402


def _density_presets():
    """`panel_query.density_presets`, taken from the source (the module itself needs Qt)."""
    tree = ast.parse((MODULE / "Gui" / "panel_query.py").read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "density_presets")
    space = {}
    exec(compile(ast.Module([node], []), "panel_query.py", "exec"), space)  # noqa: S102 - our own source
    return space["density_presets"]()


class DensityPresets(unittest.TestCase):
    def test_one_name_one_density_in_measure_and_mass_properties(self):
        presets = dict(_density_presets())
        self.assertIn("Steel", presets)
        self.assertEqual(presets["Steel"], "%g kg/m3" % materials.density_of("Steel"))
        for name, value in presets.items():
            self.assertIn(name, materials.names())
            self.assertEqual(float(value.split()[0]), materials.density_of(name))


if __name__ == "__main__":
    unittest.main()
