"""BUG-3114: a single missed pipe probe must not detach a live session."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import mcp  # noqa: E402


class _Live:
    pipe_name = r"\.\pipe\foamcad-test"
    session_id = "s1"

    def close(self):
        pass


class DropGoneLiveTests(unittest.TestCase):
    def _server(self):
        server = mcp.Server.__new__(mcp.Server)
        server.live = _Live()
        server.pending = None
        return server

    def test_transient_miss_keeps_session(self):
        server = self._server()
        with mock.patch("foamcad.agent.session.pipe_alive", side_effect=[False, False, True]), \
                mock.patch.object(mcp.time, "sleep"):
            server.drop_gone_live()
        self.assertIsNotNone(server.live)

    def test_gone_pipe_detaches(self):
        server = self._server()
        with mock.patch("foamcad.agent.session.pipe_alive", return_value=False), \
                mock.patch.object(mcp.time, "sleep"), \
                mock.patch("foamcad.agent.session._get_discovery_dir", return_value=Path("Z:/nonexistent-dir")), \
                mock.patch.object(Path, "unlink"):
            server.drop_gone_live()
        self.assertIsNone(server.live)


if __name__ == "__main__":
    unittest.main()
