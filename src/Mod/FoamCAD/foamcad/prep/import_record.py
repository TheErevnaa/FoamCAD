# SPDX-License-Identifier: LGPL-2.1-or-later
"""The import record that travels with a document (L5-016, ISSUE-26).

DOC.IMPORT.* builds an `import_report` artifact, but an artifact lives only in
the command result: a document saved and reopened had no report. The
handler therefore writes the record onto the first body it imported, as a
hidden string property. On the imported object, not the document: the object
is created inside the import's transaction, so a rolled-back import, a dry run
and an Undo take the record away with the geometry.

Pure: `obj` and `doc` are duck-typed, so the format is tested without FoamCAD.
"""

from __future__ import annotations

import json
from typing import Any

#: Hidden property holding one import's record as JSON.
PROPERTY = "FoamCADImportRecord"


def attach(obj: Any, record: dict) -> None:
    """Store *record* on *obj* (an object the import created)."""
    if PROPERTY not in getattr(obj, "PropertiesList", ()):
        obj.addProperty("App::PropertyString", PROPERTY, "FoamCAD",
                        "What this import produced (do not edit)")
        try:
            obj.setPropertyStatus(PROPERTY, "Hidden")
        except Exception:  # noqa: BLE001 -- cosmetic only
            pass
    setattr(obj, PROPERTY, json.dumps(record, sort_keys=True, default=str))


def records(doc: Any) -> list:
    """Every import record in *doc*, in object order; [] for a native model."""
    found = []
    for obj in getattr(doc, "Objects", ()) or ():
        if PROPERTY not in getattr(obj, "PropertiesList", ()):
            continue
        try:
            record = json.loads(getattr(obj, PROPERTY) or "")
        except (TypeError, ValueError):
            continue
        if isinstance(record, dict):
            found.append(record)
    return found
