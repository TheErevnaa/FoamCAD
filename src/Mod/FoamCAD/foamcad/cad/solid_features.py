# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1 solid features: the handler table for boundary boss, rib, thread, scale, split line, dome and wrap."""

from __future__ import annotations

from .rib import RIB_HANDLERS
from .scale_feature import SCALE_HANDLERS
from .thread_feature import THREAD_HANDLERS
from .dome import DOME_HANDLERS
from .split_line import SPLIT_LINE_HANDLERS
from .wrap import WRAP_HANDLERS
from .boundary_boss import BOUNDARY_HANDLERS

SOLID_FEATURE_HANDLERS = {**RIB_HANDLERS, **SCALE_HANDLERS, **THREAD_HANDLERS, **DOME_HANDLERS, **SPLIT_LINE_HANDLERS, **WRAP_HANDLERS, **BOUNDARY_HANDLERS}
