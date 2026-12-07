# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3630: the refusal of a tangent-chain face on a body over the kernel offset limit says what failed.

On Schenkel.stp (409 faces) Pull on Face318, a drafted corner round, refused with "pick the whole chain"; picking
the whole chain is refused too (the band route takes no touching picks), so the message sent the user nowhere.
Within the kernel's limit the old advice stands: the whole chain goes to the kernel offset.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.direct import stack  # noqa: E402

LIMIT = stack._KERNEL_OFFSET_FACE_LIMIT  # noqa: SLF001


class TestTangentChainRefusal(unittest.TestCase):
    def test_over_the_limit_the_message_names_the_real_reason(self):
        text = stack.tangent_chain_refusal("Face318", "Cone", 409)
        self.assertNotIn("pick the whole chain", text)
        for words in ("Face318", "drafted round", "cannot be offset or resized here", "409 faces",
                      "over the %d" % LIMIT, "alone or with its whole chain", "Fillet or Defeature",
                      "tangent rim chain first"):
            self.assertIn(words, text)

    def test_the_whole_chain_picked_over_the_limit_gets_the_same_reason(self):
        text = stack.tangent_chain_refusal("Face318, Face313, Face317", "Cone", 409, touching=True)
        self.assertNotIn("through the kernel only", text)
        self.assertIn("Fillet or Defeature", text)

    def test_other_blends_are_named_by_kind(self):
        self.assertIn("(a round in a tangent chain)", stack.tangent_chain_refusal("Face2", "Cylinder", 500))
        self.assertIn("(a curved face in a tangent chain)", stack.tangent_chain_refusal("Face2", "BSplineSurface", 500))

    def test_within_the_limit_picking_the_whole_chain_is_still_the_way_out(self):
        self.assertIn("pick the whole chain", stack.tangent_chain_refusal("Face7", "Cone", LIMIT))
        self.assertIn("through the kernel only", stack.tangent_chain_refusal("Face7", "Cone", 120, touching=True))


if __name__ == "__main__":
    unittest.main()
