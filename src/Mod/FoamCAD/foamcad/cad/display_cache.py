# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deduplicate exact local geometry in a preview; placements stay per instance."""
import hashlib
import math
import time

#: Chordal deviation as a fraction of the shape's box diagonal (TD-L1-001).
#: A fixed 0.3 mm gave a 32 MB, 63 s preview of a kilometre-scale body and
#: one facet per face at micrometre scale; relative, both stay bounded.
DEVIATION_FRACTION = 1e-3
#: Floor near OCCT's confusion tolerance (1e-7 mm) for degenerate boxes.
MIN_DEVIATION = 1e-6
DEFAULT_DEVIATION = 0.3  # FoamCAD's writeInventor default, for an unusable box


def display_deviation(diagonal):
    """Tessellation deviation for a display of a shape with this box diagonal."""
    if not isinstance(diagonal, (int, float)) or not math.isfinite(diagonal) or diagonal <= 0:
        return DEFAULT_DEVIATION
    return max(MIN_DEVIATION, diagonal * DEVIATION_FRACTION)


class DisplayGeometryCache:
    """Request-local cache avoids lifetime/invalidation assumptions about OCCT.

    The full normalized BRep is hashed, not just its volume or bounding box.
    Equal-looking parts with different topology cannot share a display entry.
    Cached Inventor and Coin nodes are visual data, never modeling inputs.
    """
    def __init__(self, max_bytes=32*1024**2):
        self.entries = {}
        self.max_bytes = max_bytes
        self.bytes = 0
        self.hits = 0
        self.misses = 0
        self.hash_ms = 0.0
        self.serialize_ms = 0.0

    def encode(self, shape):
        started = time.perf_counter()
        # Tessellation mutates OCCT's cached triangulation. Exclude that
        # transient data from identity so serializing one occurrence cannot
        # cause the next identical occurrence to miss the cache.
        local = shape.cleaned()
        brep = local.exportBrepToString()
        key = hashlib.sha256(brep.encode('utf-8') if isinstance(brep, str) else brep).hexdigest()
        self.hash_ms += (time.perf_counter()-started)*1000
        if key in self.entries:
            self.hits += 1
            return key, self.entries[key]
        started = time.perf_counter()
        box = local.BoundBox
        diagonal = box.DiagonalLength if box.isValid() else None
        inventor = local.writeInventor(Deviation=display_deviation(diagonal))
        self.serialize_ms += (time.perf_counter()-started)*1000
        self.misses += 1
        size = len(inventor.encode('utf-8'))
        if self.bytes+size <= self.max_bytes:
            self.entries[key] = inventor
            self.bytes += size
        return key, inventor

    def metrics(self):
        return {'shared_instance_hits': self.hits, 'unique_geometry': self.misses,
                'serialized_bytes': self.bytes, 'hash_ms': self.hash_ms,
                'serialize_ms': self.serialize_ms}
