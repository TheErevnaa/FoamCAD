#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Write the variant icons in ``Resources/foamcad-icons/`` (PLAN-035 A3, owner rule 2026-12-12).

Different tools never share an icon. Where an Assembly tool shared one with another tool and no unused stock icon
fits, its icon is a variant of the stock set: a stock icon with a smaller stock icon over it, nothing newly drawn.
Two layouts:

* corner: the base at 80 % in the top left, the badge at 50 % in the bottom right (the Assembly workbench cubes
  say "of the assembly", the joint group icon "of a joint");
* overlay: the base at full size with a stock overlay over it (the link arrow, the stock sign for a link, or
  the suppressed-feature slash).

The files are generated, not drawn: run this script again after a stock icon changes. ``--check`` exits 1 when a
written file differs from what the script would write (no file is changed then).

    python src/Mod/FoamCAD/Distribution/make_foamcad_icons.py [--check]
"""
from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
OUT = ROOT / "src" / "Mod" / "FoamCAD" / "Resources" / "foamcad-icons"

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
HREF = "{%s}href" % XLINK

G = "src/Gui/Icons"
AS = "src/Mod/Assembly/Gui/Resources/icons"
ASSEMBLY = AS + "/AssemblyWorkbench.svg"
JOINTS = AS + "/Assembly_JointGroup.svg"
LINK = G + "/LinkOverlay.svg"
SUPPRESSED = G + "/feature_suppressed.svg"
SKETCH = "src/Mod/Sketcher/Gui/Resources/icons/SketcherWorkbench.svg"
#: badges drawn for a full-size layer over the base (the stock overlay icons)
OVERLAYS = (LINK, SUPPRESSED)

#: file name -> (base, badge). An `OVERLAYS` badge is laid over the base at full size; any other badge goes in
#: the bottom-right corner.
VARIANTS: dict[str, tuple[str, str]] = {
    "FoamCAD_AssemblyPlace.svg": (G + "/Std_Placement.svg", ASSEMBLY),
    "FoamCAD_AssemblyDrag.svg": ("src/Mod/Draft/Resources/icons/Draft_Move.svg", ASSEMBLY),
    "FoamCAD_AssemblyPasteLinked.svg": (G + "/edit-paste.svg", LINK),
    "FoamCAD_AssemblyPasteIndependent.svg": (G + "/edit-paste.svg", ASSEMBLY),
    "FoamCAD_AssemblyDuplicate.svg": (G + "/Std_DuplicateSelection.svg", LINK),
    "FoamCAD_AssemblyOccurrenceConfig.svg": (G + "/media-playback-start.svg", ASSEMBLY),
    "FoamCAD_AssemblyIsolate.svg": (G + "/Invisible.svg", ASSEMBLY),
    "FoamCAD_AssemblyExitIsolation.svg": (G + "/Std_ShowObjects.svg", ASSEMBLY),
    "FoamCAD_AssemblyIsolateTransparent.svg": (G + "/Invisible.svg", G + "/Std_ToggleTransparency.svg"),
    "FoamCAD_AssemblySolve.svg": (G + "/view-refresh.svg", ASSEMBLY),
    "FoamCAD_AssemblyInterference.svg": ("src/Mod/Part/Gui/Resources/icons/booleans/Part_Common.svg", ASSEMBLY),
    "FoamCAD_AssemblyMass.svg": ("src/Mod/Measure/Gui/Resources/icons/Measurement-CenterOfMass.svg", ASSEMBLY),
    "FoamCAD_PartProperties.svg": (G + "/document-properties.svg", ASSEMBLY),
    "FoamCAD_OpenPart.svg": (G + "/document-open.svg", LINK),
    "FoamCAD_AssemblyConfigDelete.svg": (G + "/Std_SelectVisibleObjects.svg", G + "/edit-delete.svg"),
    "FoamCAD_AssemblyExplodeLines.svg": ("src/Mod/Sketcher/Gui/Resources/icons/geometry/Sketcher_CreateLine.svg",
                                         ASSEMBLY),
    # the same stock picture as another tool's icon under another key
    "FoamCAD_AssemblyInsert.svg": (G + "/LinkImport.svg", ASSEMBLY),
    "FoamCAD_AssemblyIndependentCopy.svg": (G + "/Unlink.svg", ASSEMBLY),
    "FoamCAD_AssemblyJointEdit.svg": (G + "/edit-edit.svg", JOINTS),
    "FoamCAD_AssemblyJointRepair.svg": (G + "/LinkReplace.svg", JOINTS),
    "FoamCAD_AssemblyJointRemove.svg": (G + "/list-remove.svg", JOINTS),
    "FoamCAD_AssemblyJointQuery.svg": (G + "/info.svg", JOINTS),
    "FoamCAD_AssemblyConfigApply.svg": (G + "/Std_SelectVisibleObjects.svg", ASSEMBLY),
    "FoamCAD_ContextReference.svg": (G + "/LinkSelect.svg", ASSEMBLY),
    "FoamCAD_ContextUpdate.svg": ("src/Mod/PartDesign/Gui/Resources/icons/PartDesign_MoveTip.svg", ASSEMBLY),
    "FoamCAD_ContextPanel.svg": (G + "/Std_DependencyGraph.svg", ASSEMBLY),
    "FoamCAD_AssemblyLargeMode.svg": (G + "/DrawStyleHiddenLine.svg", ASSEMBLY),
    "FoamCAD_AssemblyLightweight.svg": (G + "/DrawStyleWireFrame.svg", ASSEMBLY),
    "FoamCAD_AssemblySuppressComponent.svg": (ASSEMBLY, SUPPRESSED),
    # BUG-4726: Parameters Register Several shared edit-paste with Design Paste; Register Parameter + paste corner
    "FoamCAD_ParamRegisterBatch.svg": (G + "/bound-expression.svg", G + "/edit-paste.svg"),
    # M7 D-B044-5: Surface > Analyse tools that shared an icon with another tool; the base + a Measure corner
    "FoamCAD_SurfaceTolerance.svg": ("src/Mod/Part/Gui/Resources/icons/booleans/Part_CheckGeometry.svg",
                                     "src/Mod/Measure/Gui/Resources/icons/Measurement-Distance.svg"),
    "FoamCAD_QualityReport.svg": ("src/Mod/Sketcher/Gui/Resources/icons/general/Sketcher_ValidateSketch.svg",
                                  "src/Mod/Surface/Gui/Resources/icons/Surface_Workbench.svg"),
    "FoamCAD_DraftAnalysis.svg": ("src/Mod/PartDesign/Gui/Resources/icons/PartDesign_Draft.svg",
                                  "src/Mod/Measure/Gui/Resources/icons/Measurement-Angle.svg"),
    # M7 D-B044-5: Detect Openings shared Check Geometry's icon; the check with an open-edge corner
    "FoamCAD_DetectOpenings.svg": ("src/Mod/Part/Gui/Resources/icons/booleans/Part_CheckGeometry.svg",
                                   G + "/edge-selection.svg"),
    # M7 D-R11-1: the sketch clipboard buttons, apart from the model-level Copy, Cut and Paste
    "FoamCAD_SketchCopy.svg": (G + "/edit-copy.svg", SKETCH),
    "FoamCAD_SketchCut.svg": (G + "/edit-cut.svg", SKETCH),
    "FoamCAD_SketchPaste.svg": (G + "/edit-paste.svg", SKETCH),
    # M7 D-B076-1: Export PDF had the SVG export icon; Print to PDF owns Std_PrintPdf, so the sheet + the PDF mark
    "FoamCAD_DrawingExportPdf.svg": ("src/Mod/TechDraw/Gui/Resources/icons/TechDraw_TreePage.svg", G + "/Std_PrintPdf.svg"),
}

_DROP = {"metadata", "title", "desc", "namedview"}


def _ns(name: str) -> str:
    return name[1:].split("}", 1)[0] if name.startswith("{") else ""


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _clean(elem) -> None:
    """Drop editor data (Inkscape/Sodipodi elements and attributes, metadata, titles)."""
    for child in list(elem):
        if not isinstance(child.tag, str) or _local(child.tag) in _DROP or _ns(child.tag) not in ("", SVG):
            elem.remove(child)
            continue
        _clean(child)
    for key in list(elem.attrib):
        if key.startswith("{") and _ns(key) != XLINK:
            del elem.attrib[key]


def _prefix(root, prefix: str) -> None:
    """Make every id unique to its layer, with the references to it."""
    ids = {e.get("id") for e in root.iter() if e.get("id")}

    def url(match):
        return "url(#%s%s)" % (prefix, match.group(1)) if match.group(1) in ids else match.group(0)

    for elem in root.iter():
        for key, value in list(elem.attrib.items()):
            if key == "id":
                elem.set(key, prefix + value)
            elif key in (HREF, "href") and value.startswith("#") and value[1:] in ids:
                elem.set(key, "#" + prefix + value[1:])
            elif "url(#" in value:
                elem.set(key, re.sub(r"url\(#([^)]+)\)", url, value))


def _box(root) -> tuple[float, float, float, float]:
    box = root.get("viewBox")
    if box:
        x, y, w, h = (float(v) for v in box.replace(",", " ").split())
        return x, y, w, h
    size = [float(re.sub(r"[a-z%]+$", "", root.get(k, "64"))) for k in ("width", "height")]
    return 0.0, 0.0, size[0], size[1]


def _layer(path: str, prefix: str, x: float, y: float, size: float):
    root = ET.parse(ROOT / path).getroot()
    _clean(root)
    _prefix(root, prefix)
    vx, vy, vw, vh = _box(root)
    group = ET.Element("{%s}g" % SVG, {"transform": "translate(%g,%g) scale(%g,%g) translate(%g,%g)" % (
        x, y, size / vw, size / vh, -vx, -vy)})
    group.extend(list(root))
    return group


def compose(name: str, base: str, badge: str) -> bytes:
    svg = ET.Element("{%s}svg" % SVG, {"width": "64", "height": "64", "viewBox": "0 0 64 64", "version": "1.1"})
    ET.SubElement(svg, "{%s}title" % SVG).text = name[:-4]
    svg.append(ET.Comment(" FoamCAD variant icon (PLAN-035 A3), made by Distribution/make_foamcad_icons.py from "
                          "%s and %s; no new drawing " % (base, badge)))
    if badge in OVERLAYS:
        svg.append(_layer(base, "b_", 0, 0, 64))
        svg.append(_layer(badge, "o_", 0, 0, 64))
    else:
        svg.append(_layer(base, "b_", 0, 0, 51.2))
        svg.append(_layer(badge, "o_", 32, 32, 32))
    ET.indent(svg)
    return ET.tostring(svg, encoding="utf-8", xml_declaration=True) + b"\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only compare; exit 1 when a file differs")
    args = parser.parse_args(argv)
    ET.register_namespace("", SVG)
    ET.register_namespace("xlink", XLINK)
    OUT.mkdir(parents=True, exist_ok=True)
    stale = []
    for name, (base, badge) in VARIANTS.items():
        data = compose(name, base, badge)
        target = OUT / name
        if target.exists() and target.read_bytes().replace(b"\r\n", b"\n") == data:  # a CRLF checkout is the same file
            continue
        stale.append(name)
        if not args.check:
            target.write_bytes(data)
    print(("differs: " if args.check else "written: ") + (", ".join(stale) or "none"))
    return 1 if args.check and stale else 0


if __name__ == "__main__":
    sys.exit(main())
