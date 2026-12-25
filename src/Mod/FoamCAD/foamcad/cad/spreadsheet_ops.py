# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-3008): the Parameters tab's Spreadsheet buttons as facade operations.

- ``CAD.SPREADSHEET.CREATE``  New Sheet (Spreadsheet_CreateSheet): an empty ``Spreadsheet::Sheet``, optionally filled
                              with ``cells`` (cell -> content, as typed into the sheet) and ``aliases``
- ``CAD.SPREADSHEET.IMPORT``  Import CSV (Spreadsheet_Import): a new sheet read from a delimited file
- ``CAD.SPREADSHEET.ALIAS``   Set Alias (Spreadsheet_SetAlias): name one cell, or clear its alias with ""
- ``CAD.SPREADSHEET.EXPORT``  Export CSV (Spreadsheet_Export): write a sheet to a delimited file (the model is unchanged)

The delimiter, quote and escape defaults are the stock preferences' (Preferences > Spreadsheet: tab, ", \\).
"""

from __future__ import annotations

import os

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from ..support.open_files import model_refusal
from .handlers import GeometryError, _doc, _object, _record, _recompute, _require

#: The stock preference's named delimiters (Sheet::getCharsFromPrefs); any other single character works too.
DELIMITERS = {"tab": "\t", "comma": ",", "semicolon": ";"}
SHEET = "Spreadsheet::Sheet"


def _module() -> None:
    try:
        import Spreadsheet  # noqa: F401, PLC0415 - registers Spreadsheet::Sheet in a headless session
    except ImportError as exc:  # pragma: no cover - only without the Spreadsheet module
        raise GeometryError("the Spreadsheet module is missing from this installation") from exc


def _chars(ctx: HandlerContext) -> tuple[str, str, str]:
    params = ctx.command.params
    raw = str(params.get("delimiter", "tab"))
    delimiter = DELIMITERS.get(raw.lower(), "\t" if raw == "\\t" else raw)
    quote, escape = str(params.get("quote", '"')), str(params.get("escape", "\\"))
    for name, value in (("delimiter", delimiter), ("quote", quote), ("escape", escape)):
        if len(value) != 1:
            raise input_error(GeometryError(
                f"{name} must be one character (or for the delimiter tab, comma or semicolon); got {value!r}"))
    return delimiter, quote, escape


def _sheet(ctx: HandlerContext, key: str = "sheet"):
    sheet = _object(ctx, str(_require(ctx, key)))
    if getattr(sheet, "TypeId", "") != SHEET:
        raise input_error(GeometryError(f"{sheet.Name} is not a spreadsheet"))
    return sheet


def _cell(value) -> str:
    text = str(value).strip().upper()
    letters = text.rstrip("0123456789")
    digits = text[len(letters):]
    if not (letters.isalpha() and 1 <= len(letters) <= 2 and digits.isdigit() and int(digits) >= 1):
        raise input_error(GeometryError(f"{value!r} is not a cell address such as 'A1' or 'BC12'"))
    return text


def _alias(sheet, cell: str, alias: str) -> None:
    owner = sheet.getCellFromAlias(alias) if alias else None
    if owner and owner != cell:
        raise input_error(GeometryError(f"{alias!r} cannot be the alias of {cell}: it already names cell {owner}"))
    try:
        sheet.setAlias(cell, alias)
    except ValueError as exc:  # the Sheet's reason (not a valid identifier, a unit name, ...)
        raise input_error(GeometryError(f"{alias!r} cannot be the alias of {cell}: {exc}")) from None


def _new_sheet(ctx: HandlerContext, label_default: str):
    _module()
    doc = _doc(ctx)
    sheet = doc.addObject(SHEET, "Spreadsheet")
    label = ctx.command.params.get("name")
    sheet.Label = str(label) if label not in (None, "") else label_default
    return sheet


def create_sheet(ctx: HandlerContext) -> None:
    """CAD.SPREADSHEET.CREATE: a new spreadsheet, with ``cells`` and ``aliases`` written in one undo step."""
    params = ctx.command.params
    cells, aliases = params.get("cells") or {}, params.get("aliases") or {}
    if not isinstance(cells, dict) or not isinstance(aliases, dict):
        raise input_error(GeometryError("cells and aliases are objects: {cell: content} and {cell: alias}"))
    written = {_cell(c): str(v) for c, v in cells.items()}
    named = {_cell(c): str(a) for c, a in aliases.items()}
    sheet = _new_sheet(ctx, "Spreadsheet")
    for cell, content in written.items():
        sheet.set(cell, content)
    for cell, alias in named.items():
        _alias(sheet, cell, alias)
    _recompute(ctx, sheet)
    _record(ctx, sheet)
    ctx.artifacts.append(OperationArtifact(kind="spreadsheet", payload={
        "action": "create", "sheet": sheet.Name, "label": sheet.Label, "cells": sorted(written),
        "aliases": named}))


def import_sheet(ctx: HandlerContext) -> None:
    """CAD.SPREADSHEET.IMPORT: a new spreadsheet read from the delimited text file ``path``."""
    path = os.fspath(_require(ctx, "path"))
    if not os.path.isfile(path):
        raise input_error(GeometryError(f"CAD.SPREADSHEET.IMPORT: no file at {path}"))
    delimiter, quote, escape = _chars(ctx)
    sheet = _new_sheet(ctx, os.path.splitext(os.path.basename(path))[0] or "Spreadsheet")
    try:
        sheet.importFile(path, delimiter, quote, escape)
    except Exception as exc:  # noqa: BLE001 - the Sheet's reason is the message
        raise GeometryError(f"CAD.SPREADSHEET.IMPORT: {path} could not be read: {exc}") from None
    first = sheet.getContents("A1").lstrip("'")
    if first.startswith("\ufeff"):  # F-12-19: the mark at the start of Excel's "CSV UTF-8" is no text
        sheet.set("A1", first[1:])
    _recompute(ctx, sheet)
    used = list(sheet.getUsedCells())
    if not used:
        raise GeometryError(f"CAD.SPREADSHEET.IMPORT: {path} gave no cells (is the delimiter right?)")
    _record(ctx, sheet)
    ctx.artifacts.append(OperationArtifact(kind="spreadsheet", path=path, payload={
        "action": "import", "sheet": sheet.Name, "label": sheet.Label, "cells": len(used),
        "range": ":".join(sheet.getUsedRange())}))


def set_alias(ctx: HandlerContext) -> None:
    """CAD.SPREADSHEET.ALIAS: ``alias`` names ``cell`` of ``sheet`` (an expression can then use Sheet.alias);
    an empty alias clears it."""
    sheet = _sheet(ctx)
    cell = _cell(_require(ctx, "cell"))
    alias = str(_require(ctx, "alias"))
    before = sheet.getAlias(cell) or ""
    if alias == before:
        raise input_error(GeometryError(f"{sheet.Name}.{cell} already has alias {alias!r}: nothing to change"))
    _alias(sheet, cell, alias)
    _recompute(ctx, sheet)
    ctx.modified.append(EntityRef("object", sheet.Name))
    ctx.artifacts.append(OperationArtifact(kind="spreadsheet", payload={
        "action": "alias", "sheet": sheet.Name, "cell": cell, "alias": alias, "previous": before}))


def export_sheet(ctx: HandlerContext) -> None:
    """CAD.SPREADSHEET.EXPORT: ``sheet`` written to the delimited text file ``path``; the model is unchanged."""
    sheet = _sheet(ctx)
    path = os.fspath(_require(ctx, "path"))
    refused = model_refusal(path)
    if refused:
        raise input_error(GeometryError(f"CAD.SPREADSHEET.EXPORT: {refused}"))
    if os.path.exists(path) and not ctx.command.params.get("overwrite", False):
        raise input_error(GeometryError(f"CAD.SPREADSHEET.EXPORT: {path} exists; pass overwrite=true to replace it"))
    delimiter, quote, escape = _chars(ctx)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    try:
        sheet.exportFile(path, delimiter, quote, escape)
    except Exception as exc:  # noqa: BLE001 - the Sheet's reason is the message
        raise GeometryError(f"CAD.SPREADSHEET.EXPORT: {path} could not be written: {exc}") from None
    ctx.artifacts.append(OperationArtifact(kind="spreadsheet", path=path, payload={
        "action": "export", "sheet": sheet.Name, "cells": len(list(sheet.getUsedCells())),
        "bytes": os.path.getsize(path)}))


SPREADSHEET_HANDLERS = {
    "CAD.SPREADSHEET.CREATE": create_sheet,
    "CAD.SPREADSHEET.IMPORT": import_sheet,
    "CAD.SPREADSHEET.ALIAS": set_alias,
    "CAD.SPREADSHEET.EXPORT": export_sheet,
}
