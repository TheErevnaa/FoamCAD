# SPDX-License-Identifier: LGPL-2.1-or-later
"""Append the GUI's entries to a worker-written document archive (PLAN-019 P6-SAVE, design 2.2).

The worker has no GUI, so its archive lacks `GuiDocument.xml` and the thumbnail. The GUI thread writes those two
into a small zip of its own (`Document.beginSaveCopy(path, skip_thumbnail, True)`); `append_entries` copies them,
in the sidecar's order (the order stock registration writes them in), after the worker's own entries. Restore
skips an entry that matches nothing registered, so a sidecar that lags the body by a few edits is benign.
"""

from __future__ import annotations

import zipfile


def append_entries(archive: str, sidecar: str) -> list:
    """Copy every entry of `sidecar` that `archive` does not have to the end of `archive`; the names appended."""
    appended: list = []
    with zipfile.ZipFile(sidecar, "r") as source, zipfile.ZipFile(archive, "a") as target:
        have = set(target.namelist())
        for info in source.infolist():
            if info.filename in have or info.is_dir():
                continue
            target.writestr(info.filename, source.read(info.filename), compress_type=info.compress_type)
            appended.append(info.filename)
    return appended
