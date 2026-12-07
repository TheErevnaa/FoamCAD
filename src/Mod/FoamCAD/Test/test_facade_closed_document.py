# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-572: work against a closed document is refused with a message, never ReferenceError.

FoamCAD proxies raise `ReferenceError: Cannot access attribute ... of deleted object` once
their document is closed; `getattr(doc, "Restoring", False)` does not swallow that.
"""
import unittest

from foamcad.facade import dispatch


class _ClosedDocument:
    def __getattr__(self, name):
        raise ReferenceError("Cannot access attribute %r of deleted object" % name)


class _OpenDocument:
    Name = "Doc"
    Restoring = False


class TestClosedDocument(unittest.TestCase):
    def test_closed_document_is_detected(self):
        self.assertTrue(dispatch.document_closed(_ClosedDocument()))
        self.assertFalse(dispatch.document_closed(_OpenDocument()))
        self.assertFalse(dispatch.document_closed(None))

    def test_restoring_check_does_not_raise_on_closed_document(self):
        self.assertFalse(dispatch.document_restoring(_ClosedDocument()))

    def test_refuse_if_restoring_gives_an_actionable_message(self):
        with self.assertRaises(dispatch.DocumentClosed) as ctx:
            dispatch.refuse_if_restoring(_ClosedDocument(), "recovery checkpoint")
        self.assertIsInstance(ctx.exception, dispatch.DocumentRestoring)
        self.assertIn("closed", str(ctx.exception))
        self.assertIn("reopen", str(ctx.exception).lower())

    def test_execute_on_closed_document_returns_refusal(self):
        facade = dispatch.Facade.__new__(dispatch.Facade)
        facade._document = _ClosedDocument()
        from foamcad.facade import Actor, Command, Source
        from foamcad.revision.model import IdKind, SemanticId
        command = Command(command_id="SKETCH.IMPORT.DXF", actor=Actor.USER, source=Source.GUI,
                          expected_revision=SemanticId.new(IdKind.OPERATION),
                          idempotency_key="k")
        result = facade.execute(command)
        self.assertFalse(result.succeeded)
        self.assertIn("closed", result.message)
        self.assertIn("reopen", result.recovery.guidance.lower())


if __name__ == "__main__":
    unittest.main()
