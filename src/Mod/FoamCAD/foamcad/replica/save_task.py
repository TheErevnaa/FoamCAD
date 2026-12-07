# SPDX-License-Identifier: LGPL-2.1-or-later
"""The replica's half of a worker-written save (PLAN-019 P6-SAVE, design 2.1).

`run_save` writes the replica document, which stands at the master's revision, to the exact path the master gave
(`Document.saveCopy` writes the path as given since BUG-2220), appends the GUI sidecar entries, and reports size and
sha256 so the master can check the file before moving it into place. A replica that is not at the requested
revision answers `resync` and writes nothing.
"""

from __future__ import annotations

import hashlib
import os
import time
from typing import Any

from . import header as _header
from . import zip_append
from .messages import SaveReport, SaveRequest


def _file_sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run_save(api: Any, doc: Any, req: SaveRequest, header_cache: dict) -> SaveReport:
    started = time.perf_counter()
    if doc is None or api.doc_uuid(doc) != req.doc_uuid or api.seq(doc) != req.seq:
        return SaveReport(req.save_id, "resync", seq=api.seq(doc) if doc is not None else -1,
                          detail="replica is not at the requested revision")
    try:
        need = _header.apply(doc, req.header, header_cache)
        if need:
            return SaveReport(req.save_id, "need_header", seq=req.seq, need=list(need))
        api.save_snapshot(doc, req.tmp_path)
        if req.sidecar:
            zip_append.append_entries(req.tmp_path, req.sidecar)
        return SaveReport(req.save_id, "done", seq=req.seq, size=os.path.getsize(req.tmp_path),
                          sha256=_file_sha(req.tmp_path), seconds=time.perf_counter() - started)
    except Exception as exc:  # noqa: BLE001 - reported; the master falls back to the inline save
        try:
            os.remove(req.tmp_path)
        except OSError:
            pass
        return SaveReport(req.save_id, "error", seq=req.seq, detail=f"{type(exc).__name__}: {exc}")
