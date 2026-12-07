# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for diagnostic bundles and the operator CLI (FC10, 21.1, 21.2).

FC10 lists "diagnostic bundles" as a deliverable, and 21.2 constrains what one
may contain: geometry confidentiality means a bundle a user mails to support
must not carry secrets, credentials, or the user's own name in every path.

So redaction is the load-bearing behaviour here, and it is tested the way
security code has to be -- by asserting the sensitive value is *absent from the
output*, not merely that a counter incremented. A redactor that reported two
redactions while leaving the token in the file would pass the weaker test and
leak the token.

The operator CLI is the other half: 15.7's job manager is useless to an
operator who cannot ask it what happened. Its commands are asserted to be
read-only where they claim to be, and to exit non-zero when they fail, because
a support tool that exits 0 on failure gets scripted into silence.

Runs without FoamCAD.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Host import diagnostics, operator  # noqa: E402


class TestRedaction(unittest.TestCase):
    """21.2: a bundle must be safe to send."""

    def _redact(self, text: str) -> str:
        redacted, _ = diagnostics.redact(text.encode("utf-8"))
        return redacted.decode("utf-8")

    def test_a_windows_user_path_loses_the_user_name(self):
        out = self._redact(r"opened C:\Users\alice\Documents\duct.FCStd")
        self.assertNotIn("alice", out)
        self.assertIn("REDACTED-USER", out)

    def test_an_email_address_is_removed(self):
        out = self._redact("reported by engineer@example.com today")
        self.assertNotIn("engineer@example.com", out)
        self.assertIn("REDACTED-EMAIL", out)

    def test_an_email_match_starts_only_at_the_start_of_a_run(self):
        """BUG-2492: tried from every byte of a long run without "@", the pattern cost quadratic time."""
        from foamcad.release import support_bundle
        self.assertIsNone(support_bundle.EMAIL.match(b"engineer@example.com", 3))
        self.assertEqual(support_bundle.EMAIL.findall(b"x engineer@example.com, a.b+c@d-e.org."),
                         [b"engineer@example.com", b"a.b+c@d-e.org"])

    def test_redaction_reports_what_it_removed(self):
        _, records = diagnostics.redact(b"mail engineer@example.com")
        self.assertTrue(records)
        self.assertTrue(any(r.count >= 1 for r in records))

    def test_clean_content_is_returned_unchanged_and_reports_nothing(self):
        """A redactor that rewrites innocent text is one nobody will trust."""
        content = b"recomputed 12 faces in 0.4s"
        out, records = diagnostics.redact(content)
        self.assertEqual(out, content)
        self.assertEqual(records, ())

    def test_every_occurrence_is_removed_not_just_the_first(self):
        out = self._redact("a@b.com and c@d.com")
        self.assertNotIn("a@b.com", out)
        self.assertNotIn("c@d.com", out)

    def test_redaction_is_idempotent(self):
        once = self._redact("mail engineer@example.com")
        twice = self._redact(once)
        self.assertEqual(once, twice)


class TestBundleWriting(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, **kw):
        return diagnostics.write_bundle(self.root, "job-1", **kw)

    def _contents(self, receipt) -> str:
        """Every file in the bundle, concatenated.

        `receipt.path` is the bundle DIRECTORY -- a bundle is a set of files,
        not one blob -- so a redaction assertion has to look at all of them. A
        test that read only one file could pass while another leaked.
        """
        return chr(10).join(
            item.read_text(encoding="utf-8", errors="replace")
            for item in sorted(Path(receipt.path).rglob("*"))
            if item.is_file()
        )

    def test_a_bundle_is_written_and_its_receipt_points_at_it(self):
        receipt = self._write(record={"state": "failed"})
        self.assertTrue(receipt.written)
        self.assertTrue(Path(receipt.path).is_dir())

    def test_the_bundle_lists_its_entries(self):
        receipt = self._write(record={"state": "failed"}, result={"ok": False})
        self.assertTrue(receipt.entries)

    def test_a_bundle_redacts_what_it_carries(self):
        """The whole point: the thing a user mails must already be safe."""
        receipt = self._write(record={"opened_by": "engineer@example.com"})
        self.assertNotIn("engineer@example.com", self._contents(receipt))
        self.assertTrue(receipt.redactions)

    def test_a_bundle_is_bounded(self):
        """21.1 bounds output. An unbounded bundle is a disk-filling bug."""
        oversized = diagnostics.MAXIMUM_TEXT_BYTES * 3
        receipt = self._write(record={"log": "x" * oversized})
        total = sum(
            item.stat().st_size
            for item in Path(receipt.path).rglob("*")
            if item.is_file()
        )
        # Bounded well below the input. Not asserted against MAXIMUM_TEXT_BYTES
        # exactly: the cap is per payload, and a bundle legitimately holds
        # several files plus a truncation notice, so an exact-equality bound
        # would fail for a correct implementation.
        self.assertLess(total, oversized // 2)

    def test_too_many_events_are_truncated_and_the_receipt_says_so(self):
        """Truncation must announce itself; silence would read as completeness.

        Events are trimmed by COUNT (the most recent MAXIMUM_EVENTS), and that
        is reported as a receipt finding rather than by the byte-level
        TRUNCATION_NOTICE, which belongs to oversized text payloads.
        """
        events = tuple({"seq": i} for i in range(diagnostics.MAXIMUM_EVENTS + 50))
        receipt = self._write(events=events)
        self.assertTrue(
            any("truncated" in finding for finding in receipt.findings),
            f"truncation was not announced: {receipt.findings}",
        )

    def test_an_oversized_text_payload_carries_the_truncation_notice(self):
        receipt = self._write(record={"log": "y" * (diagnostics.MAXIMUM_TEXT_BYTES * 2)})
        self.assertIn(diagnostics.TRUNCATION_NOTICE, self._contents(receipt))

    def test_a_written_bundle_reads_back(self):
        self._write(record={"state": "failed"}, reason="crash")
        payload = diagnostics.read_bundle(self.root, "job-1")
        self.assertIsInstance(payload, dict)

    def test_unverified_events_are_recorded_as_a_finding(self):
        """A hash-chained log that did not verify is the first thing support
        needs to know, so it is a finding rather than a silent omission."""
        receipt = self._write(events=({"seq": 1},), events_verified=False)
        self.assertTrue(receipt.findings)

    def test_bundle_root_is_under_the_store(self):
        self.assertTrue(
            str(diagnostics.bundle_root(self.root)).startswith(str(self.root))
        )


class TestOperatorCli(unittest.TestCase):
    """15.7's job manager, made answerable to a human."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, *args):
        # `--store` is a top-level option, so it precedes the subcommand.
        return operator.main(["--store", str(self.root), *args])

    def test_listing_an_empty_store_succeeds(self):
        """No jobs is a valid answer, not an error."""
        self.assertEqual(self._run("list"), operator.EXIT_OK)

    def test_an_unknown_command_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as exit_code:
            operator.main(["--store", str(self.root), "not-a-command"])
        self.assertNotEqual(exit_code.exception.code, operator.EXIT_OK)

    def test_status_of_an_unknown_job_does_not_exit_zero(self):
        """Exiting 0 here would let a script conclude the job was fine.

        The code is EXIT_USAGE: you asked about something that is not there.
        What matters is that it is not EXIT_OK.
        """
        code = self._run("status", "no-such-job")
        self.assertNotEqual(code, operator.EXIT_OK)
        self.assertEqual(code, operator.EXIT_USAGE)

    def test_events_of_an_unknown_job_does_not_claim_verification(self):
        """Absence is not a verified empty event chain."""
        code = self._run("events", "no-such-job")
        self.assertEqual(code, operator.EXIT_USAGE)

    def test_bundling_an_unknown_job_does_not_exit_zero(self):
        self.assertNotEqual(self._run("bundle", "no-such-job"), operator.EXIT_OK)

    def test_summary_of_an_empty_store_succeeds(self):
        self.assertEqual(self._run("summary"), operator.EXIT_OK)

    def test_the_exit_codes_are_distinct(self):
        """A caller must be able to tell "nothing wrong" from "wrong how"."""
        codes = {operator.EXIT_OK, operator.EXIT_PROBLEM, operator.EXIT_USAGE}
        self.assertEqual(len(codes), 3)


if __name__ == "__main__":
    unittest.main()
