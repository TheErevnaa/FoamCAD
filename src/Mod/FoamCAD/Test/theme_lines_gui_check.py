# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check (BUG-129): the default line colour follows the 3D background.

Switches the View background between the stock Dark and Light colours
and confirms the default line colour flips to white and to black, that a new
wire-only object takes it, and that a user's own line colour is kept. Every
preference it touches is restored afterwards.
"""

import os
import tempfile
from pathlib import Path

DARK = 522133503     # stock Dark pack, #1f1f1f
LIGHT = 4160223231   # stock Light pack
KEYS = ("Simple", "Gradient", "RadialGradient")


def check(label, condition):
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def main():
    import FoamApp
    import FoamGui
    from Gui import theme_lines as tl

    group = FoamApp.ParamGet(tl.VIEW)
    saved = ({k: group.GetBool(k, k == "Simple") for k in KEYS},
             group.GetUnsigned("BackgroundColor", DARK), group.GetUnsigned(tl.LINE_KEY, tl.STOCK_LINE))
    out = Path(os.environ.get("FOAMCAD_THEME_LINES_OUT", tempfile.gettempdir()))
    doc = FoamApp.newDocument("ThemeLines")
    try:
        check("start-up left no stock near-black line colour (%#010x)" % saved[2], saved[2] != tl.STOCK_LINE)
        group.SetBool("Gradient", False)
        group.SetBool("RadialGradient", False)
        group.SetBool("Simple", True)
        for name, background, wanted in (("light", LIGHT, tl.BLACK), ("dark", DARK, tl.WHITE)):
            group.SetUnsigned("BackgroundColor", background)
            got = group.GetUnsigned(tl.LINE_KEY, 0)
            check("%s background: default line colour %#010x" % (name, got), got == wanted)
            line = doc.addObject("Part::Line", "Line_" + name)
            line.X2 = 100
            doc.recompute()
            colour = tuple(round(c, 2) for c in line.ViewObject.LineColor[:3])
            expected = (1.0, 1.0, 1.0) if wanted == tl.WHITE else (0.0, 0.0, 0.0)
            check("%s background: a new curve draws %s" % (name, colour), colour == expected)
            line.ViewObject.LineWidth = 3
            FoamGui.SendMsgToActiveView("ViewFit")
            FoamGui.updateGui()
            FoamGui.ActiveDocument.ActiveView.saveImage(str(out / ("theme_lines_%s.png" % name)), 800, 500)
            line.ViewObject.Visibility = False
        group.SetUnsigned(tl.LINE_KEY, 0xFF0000FF)
        group.SetUnsigned("BackgroundColor", DARK)
        check("a user's own line colour is kept", group.GetUnsigned(tl.LINE_KEY, 0) == 0xFF0000FF)
    finally:
        for key, value in saved[0].items():
            group.SetBool(key, value)
        group.SetUnsigned(tl.LINE_KEY, saved[2])
        group.SetUnsigned("BackgroundColor", saved[1])
        FoamApp.closeDocument(doc.Name)
    print("screenshots: %s" % out, flush=True)


if __name__ in ("__main__", "theme_lines_gui_check") or globals().get("__spec__") is None:
    main()
