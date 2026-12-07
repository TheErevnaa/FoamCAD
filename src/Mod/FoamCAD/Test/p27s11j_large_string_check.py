# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4487 (STEP 11 lane J run 1): a PropertyString of 1 MiB or more is saved as its own archive file and restores
byte for byte, by the synchronous open and by the stepped open (beginRestore/stepRestore); a small value stays in
Document.xml. BUG-4499: no stepped slice of a 37 MB document string (the airliner's history class) is over 50 ms.
Run: FoamCADCmd.exe Test/p27s11j_large_string_check.py"""
import json
import os
import tempfile
import time
import zipfile

import FoamApp

failed = 0


def check(label, ok, detail=""):
    global failed
    failed += int(not ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


BIG = json.dumps([{"rev": i, "label": "Fus_S%03d" % (i % 500), "q": '"<&>\'', "u": "é中"}
                  for i in range(int(os.environ.get("BIG_ROWS", "500000")))])
SMALL = 'small "value" <&>'
doc = FoamApp.newDocument("LargeString")
doc.addProperty("App::PropertyString", "BigText", "Test")
doc.BigText = BIG
obj = doc.addObject("App::FeaturePython", "Holder")
obj.addProperty("App::PropertyString", "Big", "Test")
obj.addProperty("App::PropertyString", "Small", "Test")
obj.Big = BIG[: 2 * 1024 * 1024]
obj.Small = SMALL
path = os.path.join(tempfile.mkdtemp(prefix="bug4487"), "large_string.FCStd")
doc.saveAs(path)
FoamApp.closeDocument(doc.Name)

with zipfile.ZipFile(path) as z:
    xml = z.read("Document.xml").decode("utf-8")
    members = z.namelist()
check("Document.xml no longer carries the large values", len(xml) < 200000, "(%d bytes)" % len(xml))
check("each large value has its own member", sum(1 for m in members if m.endswith(".txt")) == 2, str(members))
check("the small value stays an attribute", "small &quot;value&quot; &lt;&amp;&gt;" in xml)


def compare(d, how):
    check("%s: document string identical" % how, d.BigText == BIG, "(%d chars)" % len(d.BigText))
    h = d.getObject("Holder")
    check("%s: object string identical" % how, h.Big == BIG[: 2 * 1024 * 1024])
    check("%s: small string identical" % how, h.Small == SMALL)


sync = FoamApp.openDocument(path)
compare(sync, "synchronous open")
FoamApp.closeDocument(sync.Name)

d = FoamApp.newDocument("Stepped")
d.beginRestore(path)
longest, slow = 0.0, ""
while True:
    t = time.perf_counter()
    r = d.stepRestore(8.0)
    ms = (time.perf_counter() - t) * 1000.0
    if ms > longest:
        longest, slow = ms, d.restoreSlowestItem() if hasattr(d, "restoreSlowestItem") else ""
    if r != "running":
        break
check("stepped open done", r == "done", r)
compare(d, "stepped open")
print("[INFO] longest stepped slice %.1f ms %s (document string %.1f MB)" % (longest, slow, len(BIG) / 1e6), flush=True)
# BUG-4499: the string's file is inflated in chunks over the slices; only the copy into the property is one slice
check("BUG-4499: no stepped slice over 50 ms", longest < 50.0, "(%.1f ms, %s)" % (longest, slow))
FoamApp.closeDocument(d.Name)
print("FAILED=%d" % failed)
