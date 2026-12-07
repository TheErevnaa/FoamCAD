# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-6: region names as CSV -- the spreadsheet round trip an analyst uses to name a case.

Pure text handling, no FoamCAD.  Columns are `sem_id, display_name, export_name, role, members`.
Only `display_name` and `export_name` are editable on import; `sem_id` is the key (regions are
addressed by stable id, never by name) and `role` / `members` are written for reading only and
ignored when read back.
"""

from __future__ import annotations

import csv
import io

COLUMNS = ("sem_id", "display_name", "export_name", "role", "members")


def to_csv(rows) -> str:
    """Region rows (dicts with the COLUMNS keys; `members` may be `member_count`) as CSV text."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow([
            row.get("sem_id", ""), row.get("display_name", ""), row.get("export_name", ""),
            row.get("role", ""), row.get("members", row.get("member_count", "")),
        ])
    return out.getvalue()


def parse(text: str) -> tuple[list[dict], list[str]]:
    """(rows, problems).  A row is {sem_id, display_name, export_name}; the problems name each
    refusable line (missing key column, blank sem_id, duplicate sem_id) so the caller can refuse the
    whole file rather than apply half of it."""
    problems: list[str] = []
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    fields = [f.strip() for f in (reader.fieldnames or [])]
    reader.fieldnames = fields
    if "sem_id" not in fields or not ({"display_name", "export_name"} & set(fields)):
        return [], ["the header must contain sem_id and at least one of display_name, export_name "
                    "(found: %s)" % (", ".join(fields) or "nothing")]
    rows, seen = [], set()
    for number, record in enumerate(reader, start=2):
        sem_id = (record.get("sem_id") or "").strip()
        if not any((v or "").strip() for v in record.values() if not isinstance(v, list)):
            continue
        if not sem_id:
            problems.append("line %d: sem_id is empty" % number)
            continue
        if sem_id in seen:
            problems.append("line %d: sem_id %s appears twice" % (number, sem_id))
            continue
        seen.add(sem_id)
        row = {"sem_id": sem_id}
        for key in ("display_name", "export_name"):
            if key in fields:
                row[key] = (record.get(key) or "").strip()
        rows.append(row)
    return rows, problems
