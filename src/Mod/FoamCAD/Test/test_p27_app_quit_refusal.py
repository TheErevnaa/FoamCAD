"""BUG-3629: app_quit without discard_unsaved=true says the window was not closed."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402


class AppQuitRefusal(unittest.TestCase):
    def test_refusal_says_nothing_was_closed(self):
        server = mcp.__dict__.get("McpServer") or next(
            v for v in vars(mcp).values() if isinstance(v, type) and hasattr(v, "quit_app"))
        for args in ({}, {"discard_unsaved": False}):
            with self.assertRaises(CadApiError) as caught:
                server.quit_app(object.__new__(server), args)
            self.assertIn("Nothing was closed", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
