# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane A, F3: pairs reach the package manifest's `semantics.interfaces` (it was always
empty). Plain CPython: pairs made through the facade, the manifest built from the table.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fmh_support import Harness, faces, sig  # noqa: E402

from foamcad.publication.manifest import SoftwareVersions, build_manifest  # noqa: E402
from foamcad.semantic.ids import new_publication_id  # noqa: E402

BOX = {"Box.Face1": sig(100, (0, 10, 2.5), (-1, 0, 0), body="Box"),
       "Box.Face2": sig(100, (10, 10, 2.5), (1, 0, 0), body="Box"),
       "Box.Face3": sig(50, (5, 0, 2.5), (0, -1, 0), body="Box"),
       "Box.Face4": sig(50, (5, 20, 2.5), (0, 1, 0), body="Box")}


class Interfaces(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        with faces(BOX):
            self.a = self.h.create("SEM.SURFACE.CREATE", "Left", members=["Box.Face1"])
            self.b = self.h.create("SEM.SURFACE.CREATE", "Right", members=["Box.Face2"])
            result = self.h.ok("SEM.INTERFACE.CREATE", name="Sides", side_a=str(self.a.sem_id),
                               side_b=str(self.b.sem_id), kind="cyclic", match_tolerance=0.05,
                               transform={"type": "translational", "separationVector": [10, 0, 0]})
            self.pair = self.h.region(self.h.payload(result, "interface_pair")["interface"])
            c = self.h.create("SEM.SURFACE.CREATE", "Front", members=["Box.Face3"])
            d = self.h.create("SEM.SURFACE.CREATE", "Back", members=["Box.Face4"])
            self.h.ok("SEM.INTERFACE.CREATE", name="Legacy", side_a=str(c.sem_id), side_b=str(d.sem_id),
                      kind="periodic")

    def manifest(self, publication=None):
        return build_manifest(table=self.h.regions, revision=self.h.graph.head,
                              publication=publication or new_publication_id(),
                              project_id="p", document_name="d",
                              software=SoftwareVersions(foamcad="0.0.1", core="1.1.1", occt="8.0.1"))

    def test_pairs_are_published(self):
        manifest = self.manifest()
        entries = {e["id"]: e for e in manifest.to_dict()["semantics"]["interfaces"]}
        self.assertEqual(len(entries), 2)
        e = entries[str(self.pair.sem_id)]
        self.assertEqual(e["name"], self.pair.export_name)
        self.assertEqual((e["kind"], e["relationKind"]), ("cyclic", "periodic"))
        self.assertEqual((e["sideA"], e["sideB"]), (str(self.a.sem_id), str(self.b.sem_id)))
        self.assertEqual(e["transform"], {"type": "translational", "separationVector": [10.0, 0.0, 0.0]})
        self.assertEqual(e["matchTolerance"], 0.05)
        self.assertEqual(e["check"]["status"], "passed")
        self.assertIsNone(e["zone"])
        self.assertEqual(set(e), {"id", "name", "kind", "relationKind", "sideA", "sideB", "regionA", "regionB",
                                  "zone", "transform", "matchTolerance", "check", "sectorCount"})

    def test_legacy_kind_is_written_as_what_it_meant(self):
        kinds = sorted(e["kind"] for e in self.manifest().interfaces)
        self.assertEqual(kinds, ["cyclic", "cyclic"])

    def test_deterministic_and_token_free(self):
        pub = new_publication_id()
        a, b = self.manifest(pub), self.manifest(pub)
        self.assertEqual(a.to_json(), b.to_json())
        self.assertNotRegex(json.dumps(a.to_dict()["semantics"]), r"Face\d")


if __name__ == "__main__":
    unittest.main()
