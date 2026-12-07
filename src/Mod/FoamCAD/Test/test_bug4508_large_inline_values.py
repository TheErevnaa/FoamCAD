# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4508: an older file that links other files and holds a multi-MB value inline in Document.xml (the workflow
string, saved before BUG-4487) still had one long step in the stepped reference scan: expat buffers the whole
attribute token and re-scans it as it grows, then ElementTree builds the string (906 ms on the airliner). The scan
now drops every attribute value over VALUE_LIMIT before the parser sees it, except the FoamCADLayoutLinks value it
reads. Plain CPython."""
from __future__ import annotations

import json
import os
import random
import sys
import tempfile
import types
import unittest
import unittest.mock
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

from foamcad.cad import pack_and_go  # noqa: E402

_BIG = "x&amp;&quot;" * 400_000  # about 4.8 MB, escaped as the save writes it
_LAYOUT = json.dumps({"schema": 1, "rows": {"Bay%d" % k: {"source": "bays/B%d.foamcad" % k} for k in range(3000)}})
_ESCAPED = _LAYOUT.replace("&", "&amp;").replace('"', "&quot;")
_XML = ('<?xml version="1.0" encoding="utf-8"?>\n<!-- a "comment" with > in it -->\n<Document>'
        '<Properties><Property name="FoamCADWorkflow" type="App::PropertyString">\n<String value="%s"/>'
        '</Property></Properties><ObjectData>'
        '<Object name="Shaft"><Properties><Property name="LinkedObject" type="App::PropertyXLink">'
        '<XLink file="parts/M7.foamcad" stamp="" name="Shaft"/></Property>'
        '<Property name="Note" type="App::PropertyString"><String><![CDATA[a "quote" > <b>]]></String></Property>'
        '<Property name="FoamCADLayoutLinks" type="App::PropertyString" status="0">\n<String value="%s"/>'
        '</Property></Properties></Object></ObjectData></Document>') % (_BIG, _ESCAPED)


def _chunks(data, sizes):
    i = 0
    while i < len(data):
        n = sizes()
        yield data[i:i + n]
        i += n


class LargeValuesNeverReachTheParser(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "Hangar.foamcad")
        with zipfile.ZipFile(self.path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("Document.xml", _XML)

    def tearDown(self):
        self.tmp.cleanup()

    def test_filter_empties_only_the_large_value_at_any_chunk_size(self):
        data = _XML.encode("utf-8")
        expected = data.replace(_BIG.encode("utf-8"), b"")
        rng = random.Random(4508)
        for sizes in (lambda: 1 << 16, lambda: 7, lambda: rng.randint(1, 200_000)):
            values = pack_and_go._LargeValueFilter()
            out = b"".join(values.feed(chunk) for chunk in _chunks(data, sizes)) + values.close()
            self.assertEqual(out, expected)

    def test_rows_match_an_unfiltered_parse(self):
        scan = pack_and_go.scan_document(self.path)
        self.assertTrue(scan.readable, scan.error)
        self.assertEqual([(l.owner, l.prop, l.name, l.file) for l in scan.links],
                         [("Shaft", "LinkedObject", "Shaft", "parts/M7.foamcad")])
        self.assertEqual(len(scan.layout), 3000)
        self.assertIn(("Bay7", "bays/B7.foamcad"), scan.layout)
        root = ET.fromstring(_XML.encode("utf-8"))
        self.assertEqual(scan.objects, {o.get("name") for o in root.iter("Object")})

    def test_no_parser_feed_holds_the_large_value(self):
        feeds = []

        class Recording:
            def __init__(self):
                self.parser = ET.XMLParser()

            def feed(self, data):
                feeds.append(len(data))
                self.parser.feed(data)

            def close(self):
                return self.parser.close()

        stub = types.SimpleNamespace(XMLParser=Recording, ParseError=ET.ParseError)
        with unittest.mock.patch.object(pack_and_go, "ET", stub):
            steps = pack_and_go.iter_missing_references(self.path)
            rows = pack_and_go._drain(steps)
        self.assertEqual(rows[0]["file"], "parts/M7.foamcad")
        self.assertEqual(rows[0]["reason"], "file_missing")
        self.assertEqual(len(rows), 3001)
        self.assertLess(sum(feeds), len(_XML) - len(_BIG) + 4096)
        self.assertLessEqual(max(feeds), pack_and_go.STEP_BYTES + len(_ESCAPED) + 1024)


if __name__ == "__main__":
    unittest.main()
