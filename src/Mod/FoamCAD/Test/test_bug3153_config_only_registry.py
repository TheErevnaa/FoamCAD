# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3153: a parameter registry that holds only part configurations (no parameter) survives persistence.

BUG-2984 made `persistence.encode` keep such a registry; this is its round trip: encode -> JSON -> decode gives
the configurations back, and the memoised undo record (`state_text`) equals the full encode for it. Plain CPython.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.param.registry import REGISTRY_ATTRIBUTE, ParameterRegistry, registry_of  # noqa: E402
from foamcad.revision import persistence  # noqa: E402
from foamcad.semantic import RegionTable, new_revision_id  # noqa: E402

CONFIG = {"name": "Small", "values": {"Box.Length": 5.0}, "suppressed": ["Fillet"], "properties": {"note": "a"}}


def _table():
    table = RegionTable()
    registry = ParameterRegistry()
    registry.configurations = [dict(CONFIG)]
    registry.active_configuration = "Small"
    setattr(table, REGISTRY_ATTRIBUTE, registry)
    return table


class ConfigurationOnlyRegistry(unittest.TestCase):
    def test_encode_decode_round_trip(self):
        table = _table()
        self.assertEqual(len(registry_of(table)), 0)
        payload = persistence.encode(table)
        self.assertIn("parameters", payload)
        back = persistence.from_json(persistence.to_json(table))
        registry = registry_of(back)
        self.assertIsNotNone(registry)
        self.assertEqual(registry.configurations, [CONFIG])
        self.assertEqual(registry.active_configuration, "Small")
        self.assertEqual(persistence.to_json(back), persistence.to_json(table))

    def test_the_undo_record_keeps_the_configurations(self):
        table, head = _table(), new_revision_id()
        text = persistence.state_text(table, head)
        self.assertEqual(text, persistence._head_state_full(table, head))
        self.assertFalse(persistence.is_empty_state(text))
        self.assertEqual(json.loads(text)["table"]["parameters"]["configurations"], [CONFIG])


if __name__ == "__main__":
    unittest.main()
