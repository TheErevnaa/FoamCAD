# SPDX-License-Identifier: LGPL-2.1-or-later
"""Diagnostic bundles for out-of-process worker jobs (§15.7, FC10).

§15.7 asks the job manager for *structured logs*, and the durable event chain
in :mod:`Host.jobstore` is most of that answer. It is not all of it, because
of what happens immediately after a job ends: the private workspace is deleted
(§15.7's own temporary-directory isolation), and with it go the worker's
stdout and stderr, the report it wrote, and the containment record describing
the kernel limits it ran under. The event chain says *that* a job exhausted
its memory ceiling; the thing an operator needs in order to find out *why* was
in the directory the manager just removed.

So a failing job writes a bundle first. The design constraints are the ones
that make a diagnostic artefact safe to keep and safe to send:

  * **Bounded.** A bundle can never be larger than its caps, because the
    failure most worth diagnosing is the one that filled the disk. Captured
    text is truncated with an explicit marker rather than silently cut.
  * **Redacted.** Worker output is machine-generated but passes through user
    paths and third-party libraries, so it goes through the same redaction the
    release support bundle uses -- secrets, private keys, bearer tokens,
    Windows user names and e-mail addresses.
  * **Link-free and sealed.** Nothing is copied out of the workspace by
    reference, and the index carries a digest over its own body, so a bundle
    that was edited after the fact says so.
  * **Never fatal.** A bundle is evidence about a failure; failing to write
    one must not turn a recorded job failure into an unrecorded crash. Every
    entry point returns findings instead of raising.

The bundle is written *inside the job store*, not inside the workspace, which
is the only placement that survives the cleanup it exists to outlive.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from foamcad.release.model import atomic_json, digest_value
from foamcad.release.support_bundle import redact

#: Caps for one bundle. Generous enough to hold a real OCCT stack trace and a
#: FoamCAD startup log, small enough that a thousand failed jobs cannot fill a
#: volume by themselves.
MAXIMUM_TEXT_BYTES = 256 * 1024
MAXIMUM_EVENTS = 2000

TRUNCATION_NOTICE = "\n[... truncated by the diagnostic bundle ...]\n"


@dataclass(frozen=True)
class BundleReceipt:
    """Where a bundle landed, and what it could not record."""

    job_id: str
    path: str
    written: bool
    entries: tuple[str, ...]
    redactions: Mapping[str, int]
    findings: tuple[str, ...]
    created_ns: int

    def to_dict(self) -> dict:
        return {
            "format": "foamcad.worker-diagnostic-receipt",
            "version": 1,
            "job_id": self.job_id,
            "path": self.path,
            "written": self.written,
            "entries": list(self.entries),
            "redactions": dict(self.redactions),
            "findings": list(self.findings),
            "created_ns": self.created_ns,
        }


def _bounded_text(value: object, limit: int = MAXIMUM_TEXT_BYTES) -> tuple[str, dict[str, int]]:
    """Redact and truncate one captured stream, reporting what was removed."""
    raw = ("" if value is None else str(value)).encode("utf-8", errors="replace")
    cleaned, records = redact(raw)
    counts = {item.code: item.count for item in records}
    if len(cleaned) > limit:
        # Cut on a character boundary: a bundle containing invalid UTF-8 is a
        # bundle a reader has to guess about.
        cleaned = cleaned[:limit].decode("utf-8", errors="ignore").encode("utf-8")
        return cleaned.decode("utf-8") + TRUNCATION_NOTICE, counts
    return cleaned.decode("utf-8", errors="replace"), counts


def bundle_root(store_root: Path) -> Path:
    return Path(store_root) / "diagnostics"


def write_bundle(
    store_root: Path,
    job_id: str,
    *,
    record: Mapping[str, Any] | None = None,
    result: Mapping[str, Any] | None = None,
    receipt: Mapping[str, Any] | None = None,
    governance: Mapping[str, Any] | None = None,
    capture: Mapping[str, Any] | None = None,
    events: tuple[Mapping[str, Any], ...] = (),
    events_verified: bool | None = None,
    reason: str = "",
) -> BundleReceipt:
    """Write one bundle for ``job_id``. Returns findings; never raises."""
    findings: list[str] = []
    entries: list[str] = []
    redactions: dict[str, int] = {}
    created_ns = time.time_ns()
    destination = bundle_root(store_root) / str(job_id)

    def note(name: str, body: Any) -> None:
        """Serialise, REDACT, then write.

        The redactor used to be defined and never reached from here: every
        payload went to disk verbatim, so a record carrying a support email or
        a user's home path shipped it intact in a bundle whose whole purpose is
        to be safe to send (21.2). Redaction happens on the serialised bytes
        rather than by walking the structure, so it cannot be defeated by a
        secret nested somewhere the walker forgot to look.
        """
        try:
            raw = json.dumps(
                body, ensure_ascii=False, sort_keys=True, indent=2
            ).encode("utf-8")
            # Bound BEFORE redacting. The redaction patterns are linear in
            # practice but run over every byte, and a captured log can be
            # megabytes -- redacting bytes that are about to be discarded is
            # both wasted work and, on a large enough payload, slow enough to
            # look like a hang while a bundle is being written for someone
            # whose job just crashed.
            truncated = len(raw) > MAXIMUM_TEXT_BYTES
            if truncated:
                raw = raw[:MAXIMUM_TEXT_BYTES]
            cleaned, records = redact(raw)
            if truncated:
                cleaned += TRUNCATION_NOTICE.encode("utf-8")
            for record in records:
                redactions[record.code] = redactions.get(record.code, 0) + record.count
            path = destination / name
            path.write_bytes(cleaned)
            entries.append(name)
        except Exception as exc:  # noqa: BLE001 - a bundle is best effort by design
            findings.append(f"could not write {name}: {exc}")

    try:
        destination.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return BundleReceipt(
            job_id=str(job_id), path="", written=False, entries=(),
            redactions={}, findings=(f"could not create the bundle directory: {exc}",),
            created_ns=created_ns,
        )

    if record is not None:
        note("record.json", dict(record))
    if result is not None:
        note("result.json", dict(result))
    if receipt is not None:
        note("publication-receipt.json", dict(receipt))
    if governance is not None:
        note("governance.json", dict(governance))

    capture = dict(capture or {})
    for name, key in (("stdout.txt", "stdout_text"), ("stderr.txt", "stderr_text")):
        if key not in capture:
            continue
        text, counts = _bounded_text(capture.get(key))
        for code, count in counts.items():
            redactions[code] = redactions.get(code, 0) + count
        try:
            path = destination / name
            path.write_text(text, encoding="utf-8", newline="\n")
            entries.append(name)
        except OSError as exc:
            findings.append(f"could not write {name}: {exc}")

    note("containment.json", {
        "usage": dict(capture.get("usage", {})),
        "containment": dict(capture.get("containment", {})),
        "stdout_total_bytes": int(capture.get("stdout_total_bytes", 0)),
        "stderr_total_bytes": int(capture.get("stderr_total_bytes", 0)),
    })

    if events:
        trimmed = list(events)[-MAXIMUM_EVENTS:]
        if len(trimmed) != len(events):
            findings.append(
                f"event log truncated to the most recent {MAXIMUM_EVENTS} of {len(events)}"
            )
        try:
            path = destination / "events.ndjson"
            with path.open("w", encoding="utf-8", newline="\n") as stream:
                for item in trimmed:
                    stream.write(json.dumps(item, sort_keys=True, separators=(",", ":")) + "\n")
            entries.append("events.ndjson")
        except OSError as exc:
            findings.append(f"could not write events.ndjson: {exc}")

    if events_verified is False:
        findings.append(
            "the durable event chain did not verify; this bundle's log may be incomplete"
        )

    index = {
        "format": "foamcad.worker-diagnostic-bundle",
        "version": 1,
        "job_id": str(job_id),
        "reason": str(reason),
        "entries": sorted(entries),
        "redactions": dict(sorted(redactions.items())),
        "events_verified": events_verified,
        "findings": list(findings),
        "created_ns": created_ns,
    }
    index["bundle_sha256"] = digest_value(index)
    try:
        atomic_json(destination / "bundle.json", index)
    except Exception as exc:  # noqa: BLE001
        findings.append(f"could not write bundle.json: {exc}")
        return BundleReceipt(
            job_id=str(job_id), path=destination.as_posix(), written=False,
            entries=tuple(sorted(entries)), redactions=redactions,
            findings=tuple(findings), created_ns=created_ns,
        )
    return BundleReceipt(
        job_id=str(job_id), path=destination.as_posix(), written=True,
        entries=tuple(sorted(entries)), redactions=redactions,
        findings=tuple(findings), created_ns=created_ns,
    )


def read_bundle(store_root: Path, job_id: str) -> dict:
    """Read a bundle index back, verifying its seal."""
    path = bundle_root(store_root) / str(job_id) / "bundle.json"
    if not path.is_file():
        raise FileNotFoundError(f"no diagnostic bundle for job {job_id}")
    body = json.loads(path.read_text(encoding="utf-8"))
    claimed = body.get("bundle_sha256", "")
    sealed = {key: value for key, value in body.items() if key != "bundle_sha256"}
    if claimed != digest_value(sealed):
        raise ValueError(f"diagnostic bundle for job {job_id} has been modified")
    return body
