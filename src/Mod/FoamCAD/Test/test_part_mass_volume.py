# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-299: a part's mass reads the adaptive volume, not OCCT's Shape.Volume (wrong on long B-spline edges)."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class PartMassUsesAdaptiveVolume(unittest.TestCase):
    def test_mass_comes_from_cad_volume_not_shape_volume(self):
        from foamcad.cad import part_properties as pp

        shape = SimpleNamespace(Volume=1000.0, Solids=[object()], isNull=lambda: False)
        item = SimpleNamespace(Shape=shape, InList=[])
        part = SimpleNamespace(**{pp.DENSITY_PROPERTY: 1000.0})
        adaptive = mock.Mock(return_value=-900.0)  # signed: the integral can be negative
        with mock.patch("foamcad.cad.assembly_operations._shown_tree", return_value=[item], create=True), \
                mock.patch("foamcad.cad.assembly_operations._is_container", return_value=False, create=True), \
                mock.patch("foamcad.cad.volume.volume", adaptive), \
                mock.patch.object(pp.materials, "mass_kg", side_effect=lambda v, d: (v, d)):
            result = pp.part_mass_kg(part)
        adaptive.assert_called_once_with(shape)
        self.assertEqual(result, (900.0, 1000.0))


if __name__ == "__main__":
    unittest.main()
