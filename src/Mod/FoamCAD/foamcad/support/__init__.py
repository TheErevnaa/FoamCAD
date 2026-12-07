# SPDX-License-Identifier: LGPL-2.1-or-later
"""Support and diagnostics (Master Plan FC1, WP-A5).

Logging and crash diagnostics: the two FC1 deliverables that decide whether a
failure at a customer is a bug report or a shrug.

Pure Python, like `semantic`. Nothing here imports FoamCAD -- the App-side
values a report needs are passed in from `Init.py`, which is the file FoamCAD
already gives an App-side entry point. That keeps Contract 7 intact and, more
usefully, makes the whole of diagnostics testable on a bare interpreter: a
crash reporter that can only be exercised by crashing FoamCAD is a crash
reporter nobody exercises.

`defaults` joined them on the same terms: it decides which stock FoamCAD
parameters FoamCAD seeds on a first run, and takes the parameter-group
factory as an argument so the decision is testable without an application.
"""

from .diagnostics import (
    Environment,
    Library,
    crash_report_path,
    make_excepthook,
    render_report,
)
from .defaults import (
    DEFAULTS,
    MARKER_GROUP,
    SEED_MARKER,
    SKETCH_GROUP,
    SNAP_GROUP,
    Setting,
    VIEW_GROUP,
    apply_defaults,
    describe,
    existing_names,
    groups,
    pending,
    settings,
)
from .runtime import (
    build_environment,
    default_install_roots,
    install_excepthook,
    probe_libraries,
)

__all__ = [
    "DEFAULTS",
    "Environment",
    "Library",
    "MARKER_GROUP",
    "SEED_MARKER",
    "SKETCH_GROUP",
    "SNAP_GROUP",
    "Setting",
    "VIEW_GROUP",
    "apply_defaults",
    "build_environment",
    "crash_report_path",
    "default_install_roots",
    "describe",
    "existing_names",
    "groups",
    "install_excepthook",
    "make_excepthook",
    "pending",
    "probe_libraries",
    "render_report",
    "settings",
]
