# SPDX-License-Identifier: LGPL-2.1-or-later
"""Drawing sheets (Part II II.9, DR-1/2/3/5): TechDraw pages, views, dimensions and PDF through the facade."""

from . import handlers as _handlers
from .assembly_handlers import ASSEMBLY_DRAWING_HANDLERS
from .ext_handlers import EXT_DRAWING_HANDLERS
from .observer import install as install_observer

# BUG-4262: no wrapper forces TechDraw's hidden-line removal inline any more; in the GUI process it stays on TechDraw's
# own thread and handlers name the views still drawing (``handlers.view_state``, ``drawing_pending``).
DRAWING_HANDLERS = {**_handlers.DRAWING_HANDLERS, **ASSEMBLY_DRAWING_HANDLERS, **EXT_DRAWING_HANDLERS}

__all__ = ["DRAWING_HANDLERS", "install_observer"]
