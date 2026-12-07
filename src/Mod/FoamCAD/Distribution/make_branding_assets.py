# SPDX-License-Identifier: LGPL-2.1-or-later
"""Generate the FoamCAD branding raster assets from the vector mark.

Artwork is generated rather than hand-placed so it is reviewable as a diff and
reproducible from one source. The mark is generated here too, so the palette
lives in exactly one place: change a stop and the mark, the AppIcon shadow,
the splash and every size in the .ico all move together.

Three outputs:

``Resources/branding/foamcad.svg``
    The mark. FoamCAD's icon stays legible at 16px because it is a solid
    rather than a drawing -- full bleed, a 45-degree chamfer carrying
    extrusion depth, and the letterform knocked out white so its counters are
    holes in a mass. Those properties are borrowed; the geometry is ours and
    the palette is Erevnaa's, sampled from the logo PDF.

``Resources/branding/freecad.svg``
    The mark under FoamCAD's hardcoded ``AppIcon`` name, so the ProgramIcons
    search path shadows it. Its own header comment explains the name and is
    preserved; the drawable payload is copied from foamcad.svg so the two
    cannot drift apart.

``Resources/branding/foamcad-splash.png``
    The startup splash. Its geometry is dictated by ``Gui/SplashScreen.cpp``,
    which paints text onto whatever pixmap it is handed:

    - the application name at 20pt at ``SplashInfoPosition``. Only the literal
      string "FoamCAD" is suppressed there (SplashScreen.cpp:390), so with the
      name branded to FoamCAD the title *is* drawn and must not also be baked
      into the image, or it renders twice;
    - the version at 11pt at ``x + titleWidth + 235`` (SplashScreen.cpp:395).
      That 235 is tuned for FoamCAD, where the title width is forced to zero.
      With a real title width added the version runs off the right edge of a
      stock 568px canvas, which is why this one is wider;
    - console messages bottom-left during startup, in ``SplashTextColor``.

    So the image reserves: a clear band at the title baseline, clear space to
    its right for the version, and a clear bottom strip for messages.

Run from src/Mod/FoamCAD with the FoamCAD environment on PATH::

    python Distribution/make_branding_assets.py

Test/fc1_distribution_check.py asserts the outputs exist and agree with the
mark, so a stale regeneration is caught rather than shipped.
"""

from __future__ import annotations

import math
import os
import pathlib
import struct
import sys

# Deliberately NOT forced to "offscreen": that platform plugin loads no fonts
# at all (QFontDatabase.families() is empty), and QPainter.drawText then bakes
# every glyph as a .notdef box into the PNG. The failure is invisible in any
# check that only asks whether the file exists, so the platform is left native
# and require_fonts() below turns a fontless environment into a hard error.

from PySide6 import QtCore, QtGui, QtSvg  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
BRANDING = HERE.parent / "Resources" / "branding"
MARK = BRANDING / "foamcad.svg"
SHADOW = BRANDING / "freecad.svg"
SPLASH = BRANDING / "foamcad-splash.png"
ICO = BRANDING / "foamcad.ico"

# Windows shows the shortcut icon at whatever size the shell asks for, and
# scaling one large bitmap down to 16px is visibly worse than a hinted small
# rendering, so every common size is rendered from the vector separately.
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

# Canvas. Wider than FoamCAD's 568x368 for the version-offset reason above:
# the version sits a fixed 235px to the right of the end of the title, so a
# drawn title needs title_width + 235 + version_width of clear canvas after it.
W, H = 800, 400

# Layout, in canvas pixels. TITLE_XY is what branding.xml must declare as
# SplashInfoPosition: the two are one decision and drift silently if separated,
# so the check script compares them.
MARK_XY, MARK_SIZE = (56, 105), 170
TITLE_XY = (236, 205)
SUBTITLE_XY = (238, 236)

# What SplashScreen.cpp will paint, needed to verify the layout fits.
TITLE_TEXT = "FoamCAD"
VERSION_SAMPLE = "1.0.0"
VERSION_GAP = 235  # SplashScreen.cpp:395, x + titleWidth + 235
# Generous, on purpose: the metrics below are this machine's. Font
# substitution and DPI differ per install, and the C++ side clips silently,
# so the canvas carries headroom rather than fitting the local measurement.
EDGE_MARGIN = 24

SUBTITLE = "Based on FoamCAD"
SUBTITLE_FAMILY = "Segoe UI"

# Developer credit, bottom right. Its baseline sits above the hairline rather
# than in the message strip: QSplashScreen draws startup messages across the
# full canvas width, so a long module path would run straight through it.
CREDIT = "Developed by Erevnaa · www.erevnaa.com"
CREDIT_RIGHT, CREDIT_BASELINE = W - 40, H - 70

# Erevnaa's palette, measured off Erevnaa-Logo-Final.pdf: the mark's gradient
# is linear top-to-bottom, so these are the sampled row means with the two end
# stops extrapolated. Sampling beats eyeballing here -- the brand is the
# customer's, and "close enough" would be visibly off beside the real logo.
TEAL = "#00D4C2"
MID_BLUE = "#018EB1"
DEEP_BLUE = "#023A82"
NAVY = "#011D5C"

# Splash ground: the dark end of the same ramp, so the splash and the mark are
# demonstrably the same palette rather than merely similar.
DEEP, MID = "#01133A", "#023A82"
CYAN = QtGui.QColor(TEAL)

#: The mark's canvas. 256 because that is the largest size the .ico carries,
#: so the vector grid and the biggest raster line up exactly.
MARK_VIEWBOX = 256

#: The bevel face: a lighter cut of the same ramp, so the chamfer reads as the
#: same material catching light rather than as a second colour.
BEVEL_LIT, BEVEL_SHADE = "#7BF3E4", "#0AA7BE"

#: How loudly the gear speaks. A ghost, not a feature: the F names the
#: product and the gear only has to say 'engineering tool'. Raising this
#: past roughly 0.45 starts to fight the letterform at 48px and above.
GEAR_ALPHA = 0.30


def gear_path(cx, cy, r_out, r_root, teeth, hub, phase=0.0) -> str:
    """A gear outline with its hub cut out, as one ``fill-rule="evenodd"`` path.

    Eight fat teeth rather than a realistic count: below about 32px a gear with
    fine teeth resolves to a grey disc. FoamCAD's own gear reads as a gear at
    16px for exactly this reason, and copying the tooth count is copying the
    part of their icon that is engineering rather than identity.

    The hub is appended as a separate subpath wound the opposite way, so
    evenodd removes it instead of filling it.
    """
    step = 2.0 * math.pi / teeth
    points = []
    for index in range(teeth):
        base = phase + index * step
        for fraction, radius in ((0.00, r_root), (0.11, r_out),
                                 (0.39, r_out), (0.50, r_root)):
            angle = base + fraction * step
            points.append((cx + radius * math.cos(angle),
                           cy + radius * math.sin(angle)))
    d = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in points) + " Z"
    return (f"{d} M {cx + hub:.1f} {cy:.1f}"
            f" A {hub:.1f} {hub:.1f} 0 1 0 {cx - hub:.1f} {cy:.1f}"
            f" A {hub:.1f} {hub:.1f} 0 1 0 {cx + hub:.1f} {cy:.1f} Z")


def build_mark() -> None:
    """Write foamcad.svg: a chamfered solid with the F knocked out of it.

    FoamCAD's icon works at 16px because it is a *solid* rather than a
    drawing: full bleed, no floating margin, a 45 degree chamfer that reads as
    extrusion depth, and the letterform knocked out white so the counters are
    holes in a mass instead of thin strokes. Those are the properties borrowed
    here; the geometry and the palette are not FoamCAD's.

    Four shapes, back to front:

    * the body, the full square with its top left corner cut away, filled with
      Erevnaa's gradient;
    * the chamfer face, in a lighter cut of the same ramp. This is the only
      thing carrying the depth, which is why it is a distinct fill and not a
      lightened edge;
    * the gear, ghosted at low alpha behind the letter. Deliberately quiet: at
      full strength it competes with the F, and the F is what names the
      product. Its radius was chosen off a size sweep (16 to 128px, dark and
      light grounds): at r=96 the teeth still resolve at 32px, and below that
      the mark falls back to reading as the plain extruded letter. Growing it
      further buys 24px but starts cropping teeth into the chamfer, which
      muddies the extrusion read;
    * the F, knocked out white and drawn last so it stays crisp over the gear.
    """
    body = f"M74 0 H{MARK_VIEWBOX} V{MARK_VIEWBOX} H0 V74 Z"
    chamfer = "M74 0 L0 74 V128 L128 0 Z"
    letter = "M96 56 h104 v38 h-62 v30 h52 v38 h-52 v76 h-42 Z"
    gear = gear_path(172, 170, 96, 73, 8, 33, phase=math.radians(22))

    svg = f"""<?xml version="1.0" encoding="utf-8"?>
<!--
  The FoamCAD mark. GENERATED by Distribution/make_branding_assets.py. Edit
  that, not this, or the next run overwrites you. Note that XML forbids a
  double hyphen inside a comment, so this header uses none.

  Built on the property that makes FoamCAD's icon survive 16px: it is a solid,
  not a drawing. Full bleed, a 45 degree chamfer for extrusion depth, the
  letterform knocked out white so its counters are holes in a mass, and a gear
  as the second silhouette. The palette is Erevnaa's, sampled from
  Erevnaa-Logo-Final.pdf rather than eyeballed; the geometry is our own.
-->
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {MARK_VIEWBOX} {MARK_VIEWBOX}"
     width="{MARK_VIEWBOX}" height="{MARK_VIEWBOX}">
  <defs>
    <linearGradient id="erevnaa" x1="0.18" y1="0" x2="0.72" y2="1">
      <stop offset="0" stop-color="{TEAL}"/>
      <stop offset="0.5" stop-color="{MID_BLUE}"/>
      <stop offset="1" stop-color="{DEEP_BLUE}"/>
    </linearGradient>
    <linearGradient id="chamfer" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{BEVEL_LIT}"/>
      <stop offset="1" stop-color="{BEVEL_SHADE}"/>
    </linearGradient>
  </defs>
  <path d="{body}" fill="url(#erevnaa)"/>
  <path d="{chamfer}" fill="url(#chamfer)" opacity="0.85"/>
  <path d="{gear}" fill="#ffffff" fill-rule="evenodd" opacity="{GEAR_ALPHA}"/>
  <path d="{letter}" fill="#ffffff"/>
</svg>
"""
    MARK.write_text(svg, encoding="utf-8", newline=chr(10))
    if not QtSvg.QSvgRenderer(str(MARK)).isValid():
        raise SystemExit(f"generated {MARK} does not parse as SVG")


def payload(svg_text: str) -> str:
    """The drawing itself, without the leading XML declaration and comment."""
    return svg_text[svg_text.index("<svg") :]


def sync_shadow() -> None:
    mark = MARK.read_text(encoding="utf-8")
    shadow = SHADOW.read_text(encoding="utf-8")
    header = shadow[: shadow.index("<svg")]
    SHADOW.write_text(header + payload(mark), encoding="utf-8", newline="\n")


def flow_field(painter: QtGui.QPainter, centre: "tuple[float, float]") -> None:
    """Faint wavefronts radiating from the mark.

    This replaced a hexagon tiling when the mark stopped being a hexagon. A
    background texture that no longer echoes the mark is not neutral -- it
    reads as a second, competing idea -- so it tracks the mark. Concentric
    rings centred on the mark are the one texture that stays subordinate to a
    hard-edged geometric solid instead of arguing with it.
    """
    cx, cy = centre
    painter.setBrush(QtCore.Qt.NoBrush)
    reach = math.hypot(max(cx, W - cx), max(cy, H - cy))
    radius = 96.0
    while radius < reach:
        # Fade with distance: near the mark the rings are structure, far away
        # they would just be noise across the message strip.
        alpha = max(4, int(26 * (1.0 - radius / reach)))
        pen = QtGui.QPen(QtGui.QColor(255, 255, 255, alpha))
        pen.setWidthF(1.3)
        painter.setPen(pen)
        painter.drawEllipse(QtCore.QPointF(cx, cy), radius, radius)
        radius *= 1.26


def build_splash() -> None:
    image = QtGui.QImage(W, H, QtGui.QImage.Format_ARGB32)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.Antialiasing, True)

    background = QtGui.QLinearGradient(0, 0, W, H)
    background.setColorAt(0.0, QtGui.QColor(MID))
    background.setColorAt(1.0, QtGui.QColor(DEEP))
    painter.fillRect(0, 0, W, H, background)

    flow_field(painter, (MARK_XY[0] + MARK_SIZE / 2.0,
                         MARK_XY[1] + MARK_SIZE / 2.0))

    # A soft cyan bloom behind the mark, so it lifts off the mesh texture.
    glow = QtGui.QRadialGradient(
        MARK_XY[0] + MARK_SIZE / 2.0, MARK_XY[1] + MARK_SIZE / 2.0, MARK_SIZE * 1.5
    )
    glow.setColorAt(0.0, QtGui.QColor(0, 212, 194, 44))
    glow.setColorAt(1.0, QtGui.QColor(0, 212, 194, 0))
    painter.fillRect(0, 0, W, H, glow)

    renderer = QtSvg.QSvgRenderer(str(MARK))
    if not renderer.isValid():
        raise SystemExit(f"cannot render {MARK}")
    renderer.render(
        painter, QtCore.QRectF(MARK_XY[0], MARK_XY[1], MARK_SIZE, MARK_SIZE)
    )

    # 21.3 attribution, on the surface a user actually sees at startup. The
    # full notice lives in branding.xml CopyrightInfo; this is the short form.
    font = QtGui.QFont(SUBTITLE_FAMILY, 10)
    painter.setFont(font)
    painter.setPen(QtGui.QColor("#5F93B4"))
    painter.drawText(SUBTITLE_XY[0], SUBTITLE_XY[1], SUBTITLE)

    font.setPointSizeF(9.0)
    painter.setFont(font)
    credit_w = QtGui.QFontMetrics(font).horizontalAdvance(CREDIT)
    painter.drawText(CREDIT_RIGHT - credit_w, CREDIT_BASELINE, CREDIT)

    # A hairline above the message strip, marking the reserved band.
    painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 26), 1))
    painter.drawLine(40, H - 58, W - 40, H - 58)

    # Accent rule under the mark column, picking the gradient's top colour up.
    painter.setPen(QtGui.QPen(CYAN, 3))
    painter.drawLine(TITLE_XY[0] + 2, TITLE_XY[1] + 16, TITLE_XY[0] + 74, TITLE_XY[1] + 16)

    painter.end()
    image.save(str(SPLASH), "PNG")


def require_fonts() -> None:
    """Refuse to bake text with no font loaded.

    The subtitle is painted into the PNG here, unlike the title and version
    which the C++ splash draws at runtime. Under a fontless Qt platform plugin
    QPainter still succeeds and still writes a file; the text is just boxes.
    """
    families = QtGui.QFontDatabase.families()
    if not families:
        raise SystemExit(
            "no fonts available to this Qt platform plugin "
            f"(QT_QPA_PLATFORM={os.environ.get('QT_QPA_PLATFORM', '<default>')!r}): "
            "the baked subtitle would render as boxes. Run with a platform "
            "plugin that loads system fonts."
        )
    resolved = QtGui.QFontInfo(QtGui.QFont(SUBTITLE_FAMILY, 10)).family()
    if resolved != SUBTITLE_FAMILY:
        print(
            f"note: {SUBTITLE_FAMILY!r} unavailable, substituting {resolved!r}",
            file=sys.stderr,
        )


def verify_text_fits() -> None:
    """The runtime text is painted by C++ onto this canvas; check it lands.

    SplashScreen.cpp does no wrapping and no fitting: it draws the version at
    a hardcoded offset and whatever falls off the right edge is simply lost.
    Measuring here turns that into a build-time failure instead of a splash
    that silently stops showing its version.
    """
    title_font = QtGui.QFont()
    title_font.setPointSizeF(20.0)
    title_w = QtGui.QFontMetrics(title_font).horizontalAdvance(TITLE_TEXT)

    version_font = QtGui.QFont()
    version_font.setPointSizeF(11.0)
    version_w = QtGui.QFontMetrics(version_font).horizontalAdvance(VERSION_SAMPLE)

    right = TITLE_XY[0] + title_w + VERSION_GAP + version_w
    if right > W - EDGE_MARGIN:
        raise SystemExit(
            f"version text would reach x={right} on a {W}px canvas "
            f"(title {title_w}px at x={TITLE_XY[0]}, gap {VERSION_GAP}, "
            f"version {version_w}px): widen W or move TITLE_XY left"
        )
    # The title must not run into where the version starts, either.
    if TITLE_XY[0] + title_w > TITLE_XY[0] + title_w + VERSION_GAP:
        raise SystemExit("title overlaps version")
    print(
        f"layout ok: title {title_w}px at x={TITLE_XY[0]}, "
        f"version {version_w}px at x={TITLE_XY[0] + title_w + VERSION_GAP}, "
        f"right edge {right} of {W}"
    )


def build_ico() -> None:
    """A multi-resolution .ico for Windows shortcuts and the uninstall entry.

    The executable's own embedded icon lives in src/Main/icon.ico, which is
    FoamCAD core and outside the thin-patch boundary (3.2), so it is left
    alone. This file is what the FoamCAD installer points shortcuts and the
    Add/Remove Programs DisplayIcon at -- and those shortcuts target
    foamcad.bat, which without an explicit icon would otherwise show the
    generic batch-file icon.

    Written by hand because QImage.save() emits a single-size .ico. Entries are
    PNG-compressed, which Windows has accepted at every size since Vista.
    """
    renderer = QtSvg.QSvgRenderer(str(MARK))
    if not renderer.isValid():
        raise SystemExit(f"cannot render {MARK}")

    images = []
    for size in ICO_SIZES:
        image = QtGui.QImage(size, size, QtGui.QImage.Format_ARGB32)
        image.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(image)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        renderer.render(painter, QtCore.QRectF(0, 0, size, size))
        painter.end()

        buffer = QtCore.QBuffer()
        buffer.open(QtCore.QIODevice.WriteOnly)
        image.save(buffer, "PNG")
        images.append((size, bytes(buffer.data())))

    # ICONDIR, then one 16-byte ICONDIRENTRY per image, then the payloads.
    offset = 6 + 16 * len(images)
    header = struct.pack("<HHH", 0, 1, len(images))
    directory = b""
    for size, payload in images:
        directory += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,  # 0 means 256 in this field
            0 if size >= 256 else size,
            0,  # palette size: 0 for truecolour
            0,  # reserved
            1,  # colour planes
            32,  # bits per pixel
            len(payload),
            offset,
        )
        offset += len(payload)

    ICO.write_bytes(header + directory + b"".join(p for _, p in images))


def main() -> int:
    app = QtGui.QGuiApplication(sys.argv)  # noqa: F841 - required for QImage/QFont
    build_mark()
    sync_shadow()
    require_fonts()
    verify_text_fits()
    build_splash()
    build_ico()
    print(f"wrote {MARK.name} (mark)")
    print(f"wrote {SHADOW.name} (payload synced from {MARK.name})")
    print(f"wrote {SPLASH.name} ({W}x{H}), SplashInfoPosition must be "
          f"{TITLE_XY[0]},{TITLE_XY[1]}")
    print(f"wrote {ICO.name} ({len(ICO_SIZES)} sizes: "
          f"{', '.join(str(s) for s in ICO_SIZES)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
