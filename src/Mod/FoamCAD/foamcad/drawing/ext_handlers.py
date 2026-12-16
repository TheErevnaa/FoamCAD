# SPDX-License-Identifier: LGPL-2.1-or-later
"""The wave-A drawing operations (A9), merged into ``DRAWING_HANDLERS`` by ``foamcad.drawing``."""

from . import dims_ext, export_ext, notes, views_ext
from . import handlers as HD

EXT_DRAWING_HANDLERS = {
    op: HD._observed(handler)
    for table in (views_ext.VIEW_EXT_HANDLERS, dims_ext.DIMS_EXT_HANDLERS, notes.NOTES_HANDLERS,
                  export_ext.EXPORT_EXT_HANDLERS)
    for op, handler in table.items()
}
# BUG-4706: an annotation's font and letter height are applied after it is made (dims_ext.styled)
EXT_DRAWING_HANDLERS[notes.OP_ANNOTATE] = HD._observed(dims_ext.styled(notes.annotate))
