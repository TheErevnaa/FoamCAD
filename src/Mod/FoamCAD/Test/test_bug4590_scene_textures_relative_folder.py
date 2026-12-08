# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4590: scene_textures refuses a relative folder like every other path-taking MCP tool (BUG-2910).

The 1.1.0 server listed the pictures under a relative folder (resolved against its working directory) while
view_capture refused a relative path as INVALID_INPUT in the same session.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.facade import value_types  # noqa: E402


class SceneTexturesFolderMustBeAbsolute(unittest.TestCase):
    def test_a_relative_folder_is_refused(self):
        with self.assertRaises(CadApiError) as caught:
            mcp.refuse_relative_paths("scene_textures", {"action": "list", "folder": "textures-empty"})
        self.assertEqual(caught.exception.code, ErrorCode.INVALID_INPUT)
        self.assertIn("scene_textures: folder must be", str(caught.exception))
        self.assertIn(value_types.RELATIVE_PATH, str(caught.exception))

    def test_an_absolute_folder_and_a_gallery_texture_pass(self):
        mcp.refuse_relative_paths("scene_textures", {"action": "list",
                                                     "folder": os.path.abspath(os.sep + "textures")})
        mcp.refuse_relative_paths("scene_textures", {"action": "list"})
        mcp.refuse_relative_paths("scene_textures", {"action": "apply", "objects": ["Box"], "texture": "Oak"})


if __name__ == "__main__":
    unittest.main()
