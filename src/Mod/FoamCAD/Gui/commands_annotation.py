# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 OD-5 (D-B080-5): the Annotation Style panel of the Drafting tab.

One form with the usual text controls (font, size, bold, italic, alignment, colours, line spacing) and the dimension
ones (arrows, decimals, units). Apply makes or changes the named style and gives it to the chosen texts and
dimensions in one ``DRAFT.ANNOTATION_STYLE`` step: dimensions drawn with typed values in the Drafting tools are
Draft dimensions like any other, so they take it the same way. Renaming and deleting styles stay in Draft's own
style editor (the menu under the button).
"""

from __future__ import annotations

import re

try:
    from Gui.commands import _FoamCADCommand
    from Gui.drafting_panels import FieldRefusal
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
    from drafting_panels import FieldRefusal  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

ARROWS = ("Dot", "Circle", "Arrow", "Tick", "Tick-2", "None")  # Draft's ARROW_TYPES, the editor's order
ALIGNMENTS = ("Left", "Center", "Right")
#: Unit choice -> DRAFT.ANNOTATION_STYLE unit_override ('' keeps the document's unit system).
UNITS = {"Document units": "", "mm": "mm", "cm": "cm", "m": "m", "in": "in", "ft": "ft"}
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def hex_colour(packed) -> str:
    """Draft's packed RGBA colour as #rrggbb. Pure."""
    value = int(packed or 0)
    return "#%02x%02x%02x" % ((value >> 24) & 255, (value >> 16) & 255, (value >> 8) & 255)


def colour_value(field, text):
    """#rrggbb (or rrggbb) as [r, g, b] 0..1 for the operation; a FieldRefusal names the field otherwise. Pure."""
    found = _HEX.match(str(text or "").strip())
    if not found:
        raise FieldRefusal(field, tr("a colour as #rrggbb, for example #000000 for black"))
    digits = found.group(1)
    return [round(int(digits[i:i + 2], 16) / 255.0, 4) for i in (0, 2, 4)]


def style_fields(style_name, values, fonts, selection):
    """The panel's fields, opened on the style's values (Draft's own defaults for a new one). *values* uses Draft's
    style keys (FontName, FontSize ...), *fonts* the families the system offers."""
    from .options_host import OptionField  # noqa: PLC0415

    font = str(values.get("FontName") or "").split(":")[0]
    families = tuple(fonts) if font in fonts or not font else (font,) + tuple(fonts)
    unit = next((k for k, v in UNITS.items() if v == values.get("UnitOverride", "")), "Document units")
    arrow = values.get("ArrowTypeEnd", 2)
    arrow = ARROWS[arrow] if isinstance(arrow, int) and 0 <= arrow < len(ARROWS) else "Arrow"
    return (
        OptionField("name", "Style name", "text", style_name,
                    help="An existing style is changed, a new name makes a new style"),
        OptionField("objects", "Texts and dimensions", "text", ", ".join(selection),
                    help="Names separated by commas; the current selection is filled in"),
        OptionField("all", "All texts and dimensions in the model", "bool", not selection),
        OptionField("font_name", "Font", "choice", font or (families[0] if families else ""), families),
        OptionField("font_size", "Size", "length", float(values.get("FontSize", 3.5)), minimum=0.01),
        OptionField("bold", "Bold", "bool", bool(values.get("FontBold", False)),
                    help="Where the font has a bold face"),
        OptionField("italic", "Italic", "bool", bool(values.get("FontItalic", False)),
                    help="Where the font has an italic face"),
        OptionField("justification", "Alignment", "choice", values.get("Justification", "Left"), ALIGNMENTS,
                    help="Texts; a dimension keeps its text centred on its line"),
        OptionField("text_color", "Text colour", "text", hex_colour(values.get("TextColor", 255)),
                    help="#rrggbb"),
        OptionField("line_spacing", "Line spacing", "number", float(values.get("LineSpacing", 1.0)), minimum=0.1,
                    maximum=10.0, help="A factor of the text size between the lines of a text"),
        OptionField("arrow_type", "Arrows", "choice", arrow, ARROWS, group="Dimensions"),
        OptionField("arrow_size", "Arrow size", "length", float(values.get("ArrowSizeEnd", 1.0)), minimum=0.0,
                    group="Dimensions"),
        OptionField("decimals", "Decimals", "int", int(values.get("Decimals", 2)), minimum=0, maximum=12,
                    group="Dimensions"),
        OptionField("unit", "Units", "choice", unit, tuple(UNITS), group="Dimensions"),
        OptionField("show_unit", "Show the unit", "bool", bool(values.get("ShowUnit", True)), group="Dimensions"),
        OptionField("line_color", "Line colour", "text", hex_colour(values.get("LineColor", 255)), help="#rrggbb",
                    group="Dimensions"),
    )


def style_params(values, existing, annotations):
    """DRAFT.ANNOTATION_STYLE params for the panel's *values*: create or update the style and give it to the chosen
    annotations. *existing* are the document's style names, *annotations* the names of its texts and dimensions.
    Pure; a FieldRefusal names the field it is about."""
    name = str(values.get("name") or "").strip()
    if not name:
        raise FieldRefusal("name", tr("a style needs a name"))
    if values.get("all"):
        objects = list(annotations)
    else:
        objects = [n.strip() for n in str(values.get("objects") or "").split(",") if n.strip()]
        unknown = [n for n in objects if n not in annotations]
        if unknown:
            raise FieldRefusal("objects", tr("not a text or dimension: %s") % ", ".join(unknown))
    from foamcad.facade import Quantity  # noqa: PLC0415

    params = {
        "action": "update" if name in existing else "create", "name": name,
        "font_name": str(values.get("font_name") or ""), "font_size": Quantity(float(values["font_size"]), "mm"),
        "bold": bool(values.get("bold")), "italic": bool(values.get("italic")),
        "justification": values.get("justification") or "Left",
        "text_color": colour_value("text_color", values.get("text_color")),
        "line_spacing": float(values.get("line_spacing", 1.0)),
        "arrow_type_start": values.get("arrow_type") or "Arrow", "arrow_type_end": values.get("arrow_type") or "Arrow",
        "arrow_size_start": Quantity(float(values.get("arrow_size", 1.0)), "mm"),
        "arrow_size_end": Quantity(float(values.get("arrow_size", 1.0)), "mm"),
        "decimals": int(values.get("decimals", 2)), "unit_override": UNITS.get(values.get("unit"), ""),
        "show_unit": bool(values.get("show_unit", True)),
        "line_color": colour_value("line_color", values.get("line_color")),
    }
    if not params["font_name"]:
        del params["font_name"]
    if objects:
        params["objects"] = objects
    return params


def open_annotation_style():  # pragma: no cover - GUI
    """Show the Annotation Style panel; Apply runs DRAFT.ANNOTATION_STYLE (one undo step)."""
    import json  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide import QtGui  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .family_async import call  # noqa: PLC0415
    from .options_host import FieldError, show_options  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    if doc is None:
        return None
    meta = dict(doc.Meta or {})
    styles = {k[len("Draft_Style_"):]: v for k, v in meta.items() if k.startswith("Draft_Style_")}
    annotations = [o.Name for o in doc.Objects if "AnnotationStyle" in getattr(getattr(o, "ViewObject", None),
                                                                             "PropertiesList", ())]
    selection = [o.Name for o in FoamGui.Selection.getSelection() if o.Name in annotations]
    used = [getattr(doc.getObject(n).ViewObject, "AnnotationStyle", "") for n in selection]
    name = next((u for u in used if u), None) or (sorted(styles)[0] if styles else tr("Standard"))
    if name in styles:
        values = json.loads(styles[name])
    else:
        from draftutils import utils  # noqa: PLC0415

        values = {key: value[1] for key, value in utils.get_default_annotation_style().items()}
    try:
        fonts = tuple(QtGui.QFontDatabase.families())
    except TypeError:  # Qt5 bindings: an instance method
        fonts = tuple(QtGui.QFontDatabase().families())

    def apply(values):
        try:
            params = style_params(values, set(styles), annotations)
        except FieldRefusal as exc:
            raise FieldError(exc.field, exc.text) from exc
        return call(invoke, "DRAFT.ANNOTATION_STYLE", None, **params)

    return show_options("FoamCAD_AnnotationStyle", tr("Annotation Style"),
                        style_fields(name, values, fonts, selection), apply,
                        instructions=tr("Apply saves the style and gives it to the texts and dimensions in one undo step,"
                                     " Esc cancels."),
                        prompt=tr("Set the style, then Apply."))


class AnnotationStyle(_FoamCADCommand):
    operation_id = "DRAFT.ANNOTATION_STYLE"
    menu_text = "Annotation Style"
    tool_tip = ("Font, size, bold, italic, alignment, colour and line spacing of texts, and the arrows, decimals and "
                "units of dimensions, saved as a named style")
    icon_key = "dfstyleapply"  # M7 OD-5: its own icon, not the stock editor's

    def Activated(self):  # pragma: no cover - GUI
        open_annotation_style()


COMMANDS = {
    "FoamCAD_AnnotationStyle": AnnotationStyle,
}
