# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, BUG-3946: Split Body makes one body per region (plain CPython; fails on bc9826de86).

Split Body returned one Part::Feature holding a compound of every region, so no piece could be picked, moved or
merged on its own, although the tool tip says every region is returned. Each region is now its own body; the D4
naming (`result_names.name_results`) then labels them "<source> 1..n".
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import patch_modules  # noqa: E402
from foamcad.direct import handlers  # noqa: E402


class _Solid:
    def __init__(self, volume):
        self.Volume = volume


class _Doc:
    def __init__(self):
        self.Objects = []

    def addObject(self, _type, name):
        taken = {o.Name for o in self.Objects}
        unique, n = name, 0
        while unique in taken:
            n += 1
            unique = f"{name}{n:03d}"
        obj = types.SimpleNamespace(Name=unique, Shape=None)
        self.Objects.append(obj)
        return obj


def _split(volumes, **params):
    doc = _Doc()
    base = types.SimpleNamespace(Name="Base", Visibility=True, Shape=object(),
                                 getParentGeoFeatureGroup=lambda: None)  # in no Part or Body
    tool = types.SimpleNamespace(Name="Tool")
    cutter = types.SimpleNamespace(shape=object(), new_kind=False, kind="body")
    compound = types.SimpleNamespace(Solids=[_Solid(v) for v in volumes])
    split_api = types.SimpleNamespace(slice=lambda *_a: compound)
    bop = types.ModuleType("BOPTools")
    bop.SplitAPI = split_api
    ctx = types.SimpleNamespace(command=types.SimpleNamespace(params={"base": "Base", "tool": "Tool", **params}),
                                artifacts=[])
    recorded = []
    with patch_modules({"BOPTools": bop, "BOPTools.SplitAPI": split_api,
                        "Part": types.ModuleType("Part")}), \
            mock.patch.object(handlers, "_object", lambda _c, name: base if name == "Base" else tool), \
            mock.patch.object(handlers, "_split_cutter", lambda *_a: cutter), \
            mock.patch.object(handlers, "_doc", lambda _c: doc), \
            mock.patch.object(handlers, "_recompute", lambda *_a: None), \
            mock.patch.object(handlers, "_record", lambda _c, obj: recorded.append(obj.Name)):
        handlers.split_body(ctx)
    return doc, base, recorded, ctx.artifacts[0].payload


class SplitBodies(unittest.TestCase):
    def test_every_region_is_its_own_body(self):
        doc, base, recorded, payload = _split([10.0, 20.0, 30.0])
        self.assertEqual([o.Shape.Volume for o in doc.Objects], [10.0, 20.0, 30.0])
        self.assertEqual(recorded, ["Split", "Split001", "Split002"])
        self.assertEqual(payload["bodies"], recorded)
        self.assertEqual(payload["regions"], 3)
        self.assertFalse(base.Visibility)

    def test_a_named_split_keeps_the_name_on_the_first_piece(self):
        doc, _base, _recorded, _payload = _split([5.0, 7.0], name="R")
        self.assertEqual([o.Name for o in doc.Objects], ["R", "R001"])


if __name__ == "__main__":
    unittest.main()
