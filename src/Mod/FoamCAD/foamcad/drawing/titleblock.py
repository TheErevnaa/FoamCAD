# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6 / R1-m109: the drawing title block read from the model's part properties.

The stock ISO 5457 "*_titleblock" templates carry editable text fields (``drawing_number``,
``revision_index``, ``title``, ``part_material``, ``date_of_issue``...). A part's BOM identity
(CAD.PART.METADATA.SET: part number, revision, description, material) fills them: when a base view
is added (so Make Drawing too), only the fields the user has not typed; on Refresh Drawing, every
field the properties give, so a revision bump reaches the sheet. (A new sheet's fields hold the template's
stock placeholders such as "DN" and "AAA", so "not typed by the user" is "the sheet has not been filled yet":
a flag on the sheet, ``FcTitleBlock``.) The mapping and merge are pure;
``fill_sheet`` is the FoamCAD side.
"""

from __future__ import annotations

import datetime

#: part property -> ISO template field.
FIELD_FOR = {"part_number": "drawing_number", "revision": "revision_index", "description": "title",
             "material": "part_material"}

#: BUG-4214: the stock template's sample entries no part property replaces, and what a first fill writes there.
STOCK_PLACEHOLDERS = {"creator": "", "approval_person": "", "legal_owner_1": "", "legal_owner_2": "",
                      "legal_owner_3": "", "legal_owner_4": "", "sheet_number": "1 / 1"}


def shared(rows) -> dict:
    """The non-empty values every row agrees on."""
    rows = list(rows)
    if not rows:
        return {}
    out = {}
    for key in FIELD_FOR:
        values = {str(r.get(key, "") or "").strip() for r in rows}
        if len(values) == 1 and next(iter(values)):
            out[key] = next(iter(values))
    return out


def title_fields(properties: dict, label: str = "", today: str | None = None) -> dict:
    """Template fields for ``properties`` ({part_number, revision, description, material})."""
    out = {}
    for key, field in FIELD_FOR.items():
        value = str(properties.get(key, "") or "").strip()
        if value:
            out[field] = value
    if "title" not in out and label:
        out["title"] = str(label)
    out["date_of_issue"] = today or datetime.date.today().isoformat()
    return out


def cleared_stock(current: dict) -> tuple:
    """BUG-3658: ``(fields, changed)`` for a new sheet: the part-linked fields other than the title (which the template
    fills from the document) lose the template's stock text ("Stainless steel Mat.No. 1.4301", "DN", "AAA"), which
    read as the part's own on a sheet that has no part yet; BUG-5163: so do the stock names and "X / Y". Pure."""
    wanted = {f: "" for f in FIELD_FOR.values() if f != "title"}
    return merge(current, dict(wanted, **STOCK_PLACEHOLDERS), only_empty=False)


def merge(current: dict, wanted: dict, only_empty: bool):
    """``(fields, changed)``: ``current`` with ``wanted`` applied to the fields it already has."""
    out = dict(current)
    changed = []
    for field, value in wanted.items():
        if field not in current:
            continue  # the template has no such field
        if only_empty and str(current[field]).strip():
            continue
        if out[field] != value:
            out[field] = value
            changed.append(field)
    return out, changed


#: BUG-3849: the everyday names for the ISO 5457 template's fields.
ALIASES = {"drawn_by": "creator", "author": "creator", "approved_by": "approval_person", "owner": "legal_owner_1",
           "revision": "revision_index", "material": "part_material", "part_number": "drawing_number",
           "date": "date_of_issue",
           # the other common spellings (title-block names of other CAD systems)
           "created_by": "creator", "designer": "creator", "approver": "approval_person",
           "company": "legal_owner_1", "legal_owner": "legal_owner_1", "rev": "revision_index",
           "drawing_no": "drawing_number", "dwg_no": "drawing_number", "issue_date": "date_of_issue",
           "sheet": "sheet_number", "tolerances": "general_tolerances", "general_tolerance": "general_tolerances",
           "language": "language_code"}


def typed_fields(current: dict, wanted: dict) -> tuple:
    """PLAN-021 A5-30: ``(fields, changed, unknown)`` -- ``current`` with the typed ``wanted`` values; field names the
    template does not have are returned in ``unknown`` (the operation refuses them). An everyday name in
    ``ALIASES`` stands for the template's field when the template has no field by that name. Pure."""
    wanted = {(ALIASES[k] if k not in current and ALIASES.get(k) in current else k): v for k, v in wanted.items()}
    unknown = sorted(str(k) for k in wanted if k not in current)
    out = dict(current)
    changed = []
    for field, value in wanted.items():
        if field in current and out[field] != str(value):
            out[field] = str(value)
            changed.append(field)
    return out, changed, unknown


def linked(field: str):
    """The part property that fills ``field`` on Refresh Drawing, or None (typed only)."""
    for key, name in FIELD_FOR.items():
        if name == field:
            return key
    return None


def _part_of(obj):
    from ..cad.assembly_scale import definition  # noqa: PLC0415

    return definition(obj) or obj


def fill_sheet(page, sources, first_only: bool, today: str | None = None) -> list:
    """Write the sources' part properties into the sheet template's editable texts; the changed fields.

    ``first_only``: do nothing when the sheet has been filled before (a later base view keeps what the
    user typed since); otherwise write every field the properties give."""
    from ..cad.assembly_export import part_metadata  # noqa: PLC0415

    if first_only and getattr(page, "FcTitleBlock", ""):
        return []
    if not sources:
        return []  # M7 D-B072-6: a sheet that draws no part has nothing to fill from; its title block stays as it is

    template = getattr(page, "Template", None)
    if template is None or not hasattr(template, "EditableTexts"):
        return []
    current = dict(template.EditableTexts)
    if not current:
        return []
    parts = [_part_of(s) for s in sources]
    rows = [part_metadata(p) for p in parts]
    first_fill = not getattr(page, "FcTitleBlock", "")
    # BUG-3848: the label stands in for a missing description only on the first fill; a refresh used to put
    # "Body" back over a title the user had typed.
    label = parts[0].Label if len(parts) == 1 and first_fill else ""
    wanted = title_fields(shared(rows), label, today)
    scale = sheet_scale(page)
    if scale:  # M7 D-B047-2: the template's Scale field read 1 : 1 whatever the views were drawn at
        wanted["scale"] = scale_field(scale)
    if first_fill:
        # BUG-3658: a field no property fills loses the template's stock text ("Stainless steel Mat.No.
        # 1.4301", "DN"), which read as if it were the part's own.
        for field in FIELD_FOR.values():
            wanted.setdefault(field, "")
        # BUG-4214: the stock names ("A. Nemesis", "B. Hecate", the legal owner lines) and "X / Y" also
        # read as real entries on a fresh sheet.
        for field, value in STOCK_PLACEHOLDERS.items():
            wanted.setdefault(field, value)
    elif str(current.get("date_of_issue", "") or "").strip():
        del wanted["date_of_issue"]  # BUG-4851: a refresh put today over the date the user had typed
    merged, changed = merge(current, wanted, only_empty=False)
    if changed:
        template.EditableTexts = merged
    if first_only and sources and not hasattr(page, "FcTitleBlock"):
        page.addProperty("App::PropertyString", "FcTitleBlock", "FoamCAD", "Title block filled from part properties")
        page.FcTitleBlock = "filled"
    return changed


def sheet_scale(page):
    """The scale of the sheet's base view (the first part view when none is marked base), or None."""
    views = [v for v in getattr(page, "Views", None) or [] if getattr(v, "Source", None) and hasattr(v, "Scale")]
    base = next((v for v in views if getattr(v, "FcRole", "") == "base"), views[0] if views else None)
    return float(base.Scale) if base is not None and float(base.Scale) > 0 else None


def scale_field(scale) -> str:
    """The title block's Scale text, spaced as the stock template writes it: ``2 : 1``, ``1 : 2``."""
    from .model import scale_text  # noqa: PLC0415

    return scale_text(scale).replace(":", " : ")


def sheet_sources(page) -> list:
    """The model objects the sheet's views draw (each once)."""
    from . import kept_lines  # noqa: PLC0415

    seen, out = set(), []
    for view in getattr(page, "Views", None) or []:
        # Only part views draw a model list; a BOM view's Source is one Spreadsheet::Sheet (BUG-1043).
        if "Source" not in getattr(view, "PropertiesList", ()) or view.getTypeIdOfProperty("Source") != "App::PropertyLinkList":
            continue
        for source in kept_lines.sources(view):
            if source.Name not in seen:
                seen.add(source.Name)
                out.append(source)
    return out
