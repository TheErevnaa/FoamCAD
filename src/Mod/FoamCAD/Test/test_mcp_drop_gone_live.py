"""BUG-3114: a single missed pipe probe must not detach a live session.

BUG-5110: nor may a record that Windows does not let the server delete or read for a moment end the caller's request.
"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import errors as mcp_errors  # noqa: E402
from foamcad.agent import app_endpoint, mcp  # noqa: E402,F401 - app_endpoint keeps _get_discovery_dir, not the patched one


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


REFUSED = PermissionError(13, "Access is denied")


class RefusedRecordTests(unittest.TestCase):
    """BUG-5110: WinError 5 or 32 on the record of a session."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.record = self.folder / "s1.json"
        self.record.write_text(json.dumps({"pid": 77, "document_id": "Mine"}), encoding="utf-8")
        for patch in (mock.patch("foamcad.agent.session._get_discovery_dir", return_value=self.folder),
                      mock.patch.object(mcp.time, "sleep")):
            patch.start()
            self.addCleanup(patch.stop)
        self.server = DropGoneLiveTests._server(self)
        self.server.live_pid, self.server.bound_pid = 77, None

    def test_the_window_of_a_gone_session_is_kept_in_mind(self):
        with mock.patch("foamcad.agent.session.pipe_alive", return_value=False), \
                mock.patch.object(app_endpoint, "find_app_endpoint", return_value={"pid": 77}), \
                mock.patch.object(Path, "unlink", side_effect=REFUSED):
            self.server.drop_gone_live()
        self.assertIsNone(self.server.live)
        self.assertEqual(self.server.closed_in, 77)

    def test_the_reason_of_a_failed_start_is_told(self):
        self.record.with_suffix(".failed").write_text("no document", encoding="utf-8")
        self.record.unlink()
        for refused, told in (("unlink", "no document"), ("read_text", "could not be read")):
            self.server.pending = ("s1", time.monotonic() + 60, 0)
            with mock.patch.object(Path, refused, side_effect=REFUSED), self.assertRaises(mcp_errors.CadApiError) as err:
                self.server.attach_pending()
            self.assertIn(told, str(err.exception))
            self.assertIsNone(self.server.pending)

    def _client(self):
        client = mock.Mock()
        client.call.return_value = {"ok": True}
        return client, mock.patch.multiple(app_endpoint, AppClient=mock.Mock(return_value=client),
                                           find_app_endpoint=mock.Mock(return_value={"pid": 77}))

    def test_a_record_refused_once_is_read_again(self):
        text = self.record.read_text(encoding="utf-8")
        for call, sent in ((lambda: self.server.document_call("save", {}), mock.call("save", document="Mine")),
                           (lambda: self.server.quit_app({"discard_unsaved": True}), mock.call("quit"))):
            client, patches = self._client()
            with patches, mock.patch.object(Path, "read_text", side_effect=[REFUSED, text]):
                call()
            self.assertEqual(client.call.call_args, sent)

    def test_without_the_record_nothing_is_sent_to_the_document_in_front(self):
        client, patches = self._client()
        for call in (lambda: self.server.document_call("close", {}), lambda: self.server.quit_app({"discard_unsaved": True})):
            with patches, mock.patch.object(Path, "read_text", side_effect=REFUSED), \
                    self.assertRaises(mcp_errors.CadApiError) as err:
                call()
            self.assertTrue(err.exception.retryable)
        client.call.assert_not_called()
        self.assertIsNotNone(self.server.live)


if __name__ == "__main__":
    unittest.main()
