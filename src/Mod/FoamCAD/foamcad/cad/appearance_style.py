# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-7): the pure rules behind per-face colour, stock materials and edge style.

CAD.APPEARANCE.SET stores display state only. This module holds the parts of
that which need no FoamCAD: how a per-face colour list is encoded on the body
(``FoamCADFaceColors``, ``"N:#RRGGBB"``), merged, and validated, and how a
stock Materials-library entry becomes a colour and transparency.
"""

from __future__ import annotations

FACE_COLOR_PROPERTY = "FoamCADFaceColors"
EDGE_COLOR_PROPERTY = "FoamCADEdgeColor"
LINE_WIDTH_PROPERTY = "FoamCADLineWidth"
MAX_LINE_WIDTH = 10.0


def _hex(rgb) -> str:
    return "#%02X%02X%02X" % tuple(int(round(max(0.0, min(1.0, c)) * 255)) for c in rgb[:3])


def encode_face_colours(colours) -> list:
    """``{face: (r, g, b)}`` -> sorted ``["N:#RRGGBB", ...]``."""
    return ["%d:%s" % (n, _hex(colours[n])) for n in sorted(colours)]


def decode_face_colours(items) -> dict:
    """``{face: (r, g, b)}``; an entry's optional transparency suffix is ignored here (see ``decode_face_appearance``)."""
    return {n: rgb for n, (rgb, _t) in decode_face_appearance(items).items()}


def decode_face_appearance(items) -> dict:
    """``{face: ((r, g, b), transparency %)}`` from ``"N:#RRGGBB"`` or ``"N:#RRGGBBTT"``.

    ``TT`` is the face's transparency in percent as two hex digits (``46`` is 70 %). An entry without
    it is opaque, so documents saved before per-face transparency read back unchanged.
    """
    out = {}
    for item in items or ():
        number, _, code = str(item).partition(":")
        if len(code) not in (7, 9) or not code.startswith("#"):
            continue
        try:
            rgb = tuple(int(code[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
            transparency = int(code[7:9], 16) if len(code) == 9 else 0
            out[int(number)] = (rgb, max(0, min(100, transparency)))
        except ValueError:
            continue
    return out


def encode_face_appearance(entries) -> list:
    """``{face: (rgb, transparency %)}`` -> sorted entries; an opaque face keeps the short form."""
    out = []
    for n in sorted(entries):
        rgb, transparency = entries[n]
        transparency = int(round(max(0, min(100, transparency))))
        out.append("%d:%s%s" % (n, _hex(rgb), "%02X" % transparency if transparency else ""))
    return out


def merge_face_appearance(existing, faces, rgb=None, transparency=None, face_count=None,
                          base=(0.8, 0.8, 0.8), base_transparency=0) -> list:
    """*existing* with *faces* given a new colour and/or transparency (percent); the other half is kept.

    A face with no entry yet starts from *base* and *base_transparency* (what the body shows).
    Entries past *face_count* are dropped.
    """
    entries = decode_face_appearance(existing)
    for number in faces:
        old_rgb, old_transparency = entries.get(int(number), (tuple(base)[:3], base_transparency))
        entries[int(number)] = (tuple(rgb)[:3] if rgb is not None else old_rgb,
                                old_transparency if transparency is None else transparency)
    if face_count is not None:
        entries = {n: e for n, e in entries.items() if 1 <= n <= face_count}
    return encode_face_appearance(entries)


def merge_face_colours(existing, faces, rgb, face_count=None) -> list:
    """*existing* with *faces* set to *rgb*; a face keeps the transparency it already had; entries past *face_count* are dropped."""
    return merge_face_appearance(existing, faces, rgb=rgb, face_count=face_count)


def check_transparency(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError("transparency must be an integer percentage 0-100")
    return value


def face_rgba(base_rgb, items, face_count, base_transparency=0) -> list:
    """One ``(r, g, b, a)`` per face with ``a`` the *opacity* 0-1 (1 opaque): the helper behind per-face transparency.

    *base_rgb* / *base_transparency* (percent) are what a face with no stored entry shows; a stored face
    takes its own transparency. CAD.APPEARANCE.SET paints these on the view (BUG-3648, owner D19).
    """
    out = [tuple(base_rgb)[:3] + (round(1.0 - base_transparency / 100.0, 4),)] * face_count
    for number, (rgb, transparency) in decode_face_appearance(items).items():
        if 1 <= number <= face_count:
            out[number - 1] = tuple(rgb) + (round(1.0 - transparency / 100.0, 4),)
    return out


def check_faces(faces, face_count) -> list:
    """Sorted unique 1-based face numbers, or ValueError naming what is wrong."""
    if isinstance(faces, (str, bytes)) or not isinstance(faces, (list, tuple)) or not faces:
        raise ValueError("faces must be a non-empty list of face numbers (1 is Face1)")
    numbers = []
    for item in faces:
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError(f"face {item!r} is not a face number")
        if not 1 <= item <= face_count:
            raise ValueError(f"face {item} is out of range: the body has {face_count} faces")
        numbers.append(item)
    return sorted(set(numbers))


def face_list(base, items, face_count) -> list:
    """One RGB per face: *base* with the stored per-face colours laid over it."""
    colours = [tuple(base)[:3]] * face_count
    for number, rgb in decode_face_colours(items).items():
        if 1 <= number <= face_count:
            colours[number - 1] = rgb
    return colours


def face_colours(view) -> list:
    """The RGB per face *view* shows: ``DiffuseColor``, or upstream 1.1's ``ShapeAppearance``."""
    if hasattr(view, "DiffuseColor"):
        return list(view.DiffuseColor or ())
    return [tuple(m.DiffuseColor)[:3] for m in getattr(view, "ShapeAppearance", None) or ()]


def face_appearance(view, face_count) -> list:
    """``(rgb, transparency %)`` per face as *view* shows it now (one material stands for every face)."""
    materials = list(getattr(view, "ShapeAppearance", None) or ())
    if not materials:
        rgb = tuple(getattr(view, "ShapeColor", (0.8, 0.8, 0.8)))[:3]
        return [(rgb, int(getattr(view, "Transparency", 0) or 0))] * face_count
    out = []
    for index in range(face_count):
        material = materials[index] if len(materials) == face_count else materials[0]
        out.append((tuple(material.DiffuseColor)[:3], int(round(material.Transparency * 100))))
    return out


def apply_face_colours(view, colours, transparencies=None) -> None:
    """Show one RGB per face on *view* (BUG-1290, BUG-1440).

    upstream 1.1 view providers have no ``DiffuseColor``; per-face colour is a
    ``ShapeAppearance`` list of materials. Each face keeps its material's other
    terms (shininess, transparency) and takes the new diffuse colour;
    *transparencies* (percent, one per face) replaces the transparency too (BUG-3648).

    PLAN-027 RP2 (BUG-3648, replay R215): the Part view provider also answers ``DiffuseColor`` (a Python custom
    attribute over ``ShapeAppearance``), and writing it RGB-only made every face opaque, so per-face
    transparencies go to ``ShapeAppearance`` whenever the view has it.
    """
    if hasattr(view, "DiffuseColor") and (transparencies is None or not hasattr(view, "ShapeAppearance")):
        view.DiffuseColor = [tuple(c)[:3] for c in colours]
        return
    import FoamApp  # noqa: PLC0415 - only when a view provider is handed in

    base = list(view.ShapeAppearance)
    materials = []
    for index, colour in enumerate(colours):
        template = base[min(index, len(base) - 1)]
        materials.append(FoamApp.Material(
            DiffuseColor=tuple(colour)[:3], AmbientColor=template.AmbientColor,
            SpecularColor=template.SpecularColor, EmissiveColor=template.EmissiveColor,
            Shininess=template.Shininess,
            Transparency=template.Transparency if transparencies is None else transparencies[index] / 100.0))
    view.ShapeAppearance = materials


def show_file_colours(obj) -> bool:
    """Show an object's ``FileColours`` (the colours an import read from its file, kept as document data) on its
    view (BUG-2444): one colour as ShapeColor, several as per-face colours. False when there is no view (a headless
    worker) or no colours; the data stays on the object either way."""
    view = getattr(obj, "ViewObject", None)
    colours = [tuple(c)[:3] for c in (getattr(obj, "FileColours", ()) or ())]
    if view is None or not colours or not hasattr(view, "ShapeColor"):
        return False
    view.ShapeColor = colours[0]
    if len(set(colours)) > 1:
        apply_face_colours(view, colours)
    return True


def set_view_proxy(view, proxy) -> None:
    """Assign *view*'s Proxy and keep the look it showed (BUG-3550/3575/3770): a Part FeaturePython view provider
    resets ShapeAppearance to the default colour when its Proxy is assigned, so a Pull or Scale result painted with
    its body's colour went grey again when `rebind_proxies` or the GUI gave it its view provider."""
    keep_look(view, lambda: setattr(view, "Proxy", proxy))


def keep_look(view, assign):
    """Run *assign* (which gives *view* a view provider) and put back the ShapeAppearance it reset; its result."""
    look = list(getattr(view, "ShapeAppearance", None) or ())
    result = assign()
    if look and list(getattr(view, "ShapeAppearance", None) or ()) != look:
        view.ShapeAppearance = look
    return result


def check_line_width(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= MAX_LINE_WIDTH:
        raise ValueError(f"line_width must be a number above 0 and at most {MAX_LINE_WIDTH:g} pixels")
    return float(value)


def parse_colour_string(text):
    """``"(r, g, b, a)"`` as the Materials library writes it -> ``(r, g, b)``, else None."""
    try:
        parts = [float(p) for p in str(text).strip().strip("()").split(",")]
    except ValueError:
        return None
    return tuple(parts[:3]) if len(parts) >= 3 else None


def material_appearance(name, library):
    """``(rgb, transparency %)`` of *name* in *library* (``{name: (rgb, transparency)}``)."""
    wanted = str(name).strip().lower()
    for key, value in library.items():
        if key.lower() == wanted:
            return value
    raise ValueError(f"unknown material {name!r}; the library has: " + ", ".join(sorted(library)))


def stock_library() -> dict:  # pragma: no cover - needs FoamCAD's Materials module
    """``{name: (rgb, transparency %)}`` of the stock Materials entries that define a colour (not the black default)."""
    import Materials

    out = {}
    for material in Materials.MaterialManager().Materials.values():
        try:
            rgb = parse_colour_string(material.getAppearanceValue("DiffuseColor"))
        except Exception:  # noqa: BLE001 - a material with no appearance model
            continue
        if rgb is None or not material.Name:
            continue
        if rgb == (0.0, 0.0, 0.0) and "black" not in material.Name.lower():
            continue  # the library's "no appearance defined" default, not a colour anyone chose
        try:
            transparency = int(round(float(material.getAppearanceValue("Transparency") or 0) * 100))
        except Exception:  # noqa: BLE001
            transparency = 0
        out.setdefault(material.Name, (rgb, max(0, min(100, transparency))))
    return out


# PLAN-028 PB (AP01, AP03-AP10): the view-style keys of CAD.APPEARANCE.SET, stored on the body like the edge
# style and shown on its view provider. Values and swatches are the reference Appearance panel's.
SHAPE_COLORS = ("#cccccc", "#e59a40", "#3d7cc9", "#c94a3d", "#4f9d5a", "#2b2b2b")
LINE_COLORS = ("#191919", "#ffffff", "#3d7cc9", "#c94a3d")
DISPLAY_MODES = ("Flat Lines", "Shaded", "Wireframe", "Points")
LIGHTINGS = ("One side", "Two side")
DRAW_STYLES = ("Solid", "Dashed", "Dotted", "Dashdot")
MAX_POINT_SIZE = 64.0
#: colour-like keys stored on the body as the edge style is: key -> (stored property, App property type)
STORED_STYLE = {"shininess": ("FoamCADShininess", "App::PropertyFloat"),
                "point_color": ("FoamCADPointColor", "App::PropertyColor")}
#: keys written straight to the view provider, as CAD.DISPLAY.SET writes them: key -> view property
VIEW_PROPERTIES = {"display_mode": "DisplayMode", "lighting": "Lighting", "draw_style": "DrawStyle",
                   "point_size": "PointSize"}
VIEW_STYLE = {**STORED_STYLE, **VIEW_PROPERTIES}
VIEW_STYLE_KEYS = tuple(VIEW_STYLE)
_CHOICES = {"display_mode": DISPLAY_MODES, "lighting": LIGHTINGS, "draw_style": DRAW_STYLES}


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def user_textures(folder: str, names, suffixes, taken=()) -> list:
    """PLAN-028 PB (PF06): ``[(name, path)]`` of the pictures in the user's texture folder, sorted by name; a
    file whose name is already offered (`taken`: the gallery) or whose suffix is not a picture is left out."""
    import os

    if not folder:
        return []
    out = {}
    for name in names:
        if os.path.splitext(name)[1].lower() in suffixes and name not in taken:
            out[name] = os.path.join(folder, name)
    return sorted(out.items(), key=lambda item: item[0].lower())


def check_view_style(params, parse_color) -> dict:
    """{key: value} of the view-style keys given in `params` (None ones left out); ValueError on a bad one.

    `parse_color` is CAD.APPEARANCE.SET's colour parser ('#RRGGBB' or [r, g, b]) returning None when it fails.
    """
    out = {}
    for key in VIEW_STYLE_KEYS:
        value = params.get(key)
        if value is None:
            continue
        if key == "shininess":
            if not _number(value) or not 0.0 <= value <= 1.0:
                raise ValueError("shininess must be a number 0..1 (0 = matte, 1 = small sharp highlights)")
            out[key] = float(value)
        elif key == "point_size":
            if not _number(value) or not 0 < value <= MAX_POINT_SIZE:
                raise ValueError(f"point_size must be a number above 0 and at most {MAX_POINT_SIZE:g} pixels")
            out[key] = float(value)
        elif key == "point_color":
            rgb = parse_color(value)
            if rgb is None:
                raise ValueError(f"point_color {value!r} is not '#RRGGBB' or [r, g, b]")
            out[key] = tuple(rgb)
        else:
            choices = _CHOICES[key]
            match = next((c for c in choices if isinstance(value, str) and c.lower() == value.strip().lower()), None)
            if match is None:
                raise ValueError(f"{key} must be one of {', '.join(choices)}")
            out[key] = match
    return out
