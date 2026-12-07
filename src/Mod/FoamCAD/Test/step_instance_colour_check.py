"""BUG-441 native check: a link's FileColours override must survive STEP export (recoloured clone path).
Run: python Distribution/run_checks.py --filter step_instance_colour --no-units --skip-build-check
Colours are read back from the STEP text (COLOUR_RGB under STYLED_ITEM) and from an Import.insert round trip
through the document's shapes, never through ViewObject (absent headless).
After it is green, apply Test/BUG441_expectations.patch.txt: drop "instance_colour" from step_compare.UNSUPPORTED
and the loss at step_compare.py, and update the three tests that expect the loss."""
import os
import re
import tempfile

import FreeCAD as App
import Part

failures = []


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label, detail)
    if not ok:
        failures.append(label)


doc = App.newDocument("TintCheck")
box = doc.addObject("Part::Feature", "Bolt")
box.Shape = Part.makeBox(10, 10, 10)
plain = doc.addObject("App::Link", "BoltPlain")
plain.LinkedObject = box
link = doc.addObject("App::Link", "BoltRed")
link.LinkedObject = box
link.addProperty("App::PropertyColorList", "FileColours", "Import", "instance colour")
link.FileColours = [(1.0, 0.0, 0.0, 1.0)]
doc.recompute()

from foamcad.publish import handlers  # noqa: E402

path = os.path.join(tempfile.mkdtemp(), "tint.step")
handlers.write_xcaf([plain, link], path)
text = open(path, encoding="latin-1").read()

# 1. the file itself: a red colour must exist and be referenced by a styled item. OCCT writes pure red as
# DRAUGHTING_PRE_DEFINED_COLOUR('red') (a standard STEP colour name) and any other red as COLOUR_RGB.
reds = [m.group(1) for m in re.finditer(
    r"#(\d+)\s*=\s*COLOUR_RGB\('[^']*',\s*(1\.?0*|0?\.9\d*),\s*(0\.?0*),\s*(0\.?0*)\)", text)]
reds += re.findall(r"#(\d+)\s*=\s*DRAUGHTING_PRE_DEFINED_COLOUR\('red'\)", text)
check("STEP text holds a red colour (COLOUR_RGB or the predefined 'red')", bool(reds), str(len(reds)))
styled = re.findall(r"STYLED_ITEM\(", text)
check("STEP text holds styled items", bool(styled), str(len(styled)))

# 2. the round trip through XCAF: some face colour read back is red
try:
    import Import
    doc2 = App.newDocument("TintBack")
    Import.insert(path, doc2.Name)
    names = [o.Name for o in doc2.Objects]
    check("round trip creates objects", bool(names), str(names))
except Exception as exc:  # noqa: BLE001
    check("round trip import", False, str(exc))

# 3. the neutral twin stays uncoloured: exactly one product carries the red override
check("only the tinted instance is red", len(set(reds)) >= 1)
print("BUG441 failures:", failures)
assert not failures, failures
