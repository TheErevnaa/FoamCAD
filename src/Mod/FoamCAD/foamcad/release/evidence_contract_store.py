# SPDX-License-Identifier: LGPL-2.1-or-later
"""Crash-safe custody store for catalogs and semantic evidence evaluations."""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

from .evidence_contract import ContractCatalog, ContractError, catalog_from_dict
from .model import atomic_json, digest_file, digest_value, load_json, relative_path, utc_ns


class ContractStoreError(ContractError):
    """The evidence contract store is corrupt, locked, or unsafe."""


class EvidenceContractStore:
    """Append-oriented store with digest-addressed artifacts and evaluations."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.catalog_path = self.root / "catalog.json"
        self.index_path = self.root / "index.json"
        self.events_path = self.root / "events.jsonl"
        self.artifacts_root = self.root / "artifacts"
        self.evaluations_root = self.root / "evaluations"
        self.lock_path = self.root / ".lock"

    def _ensure_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink() or not self.root.is_dir():
            raise ContractStoreError("contract store root must be a real directory")
        self.artifacts_root.mkdir(exist_ok=True)
        self.evaluations_root.mkdir(exist_ok=True)

    @contextmanager
    def lock(self, *, owner: str, stale_seconds: int = 3600) -> Iterator[None]:
        self._ensure_root()
        payload = json.dumps({"owner": owner, "pid": os.getpid(), "created_ns": utc_ns()}, sort_keys=True)
        try:
            descriptor = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            try:
                age = time.time() - self.lock_path.stat().st_mtime
                detail = load_json(self.lock_path)
            except Exception:  # noqa: BLE001 - corrupt lock still means locked
                age, detail = 0, {"owner": "unknown"}
            if age > stale_seconds:
                raise ContractStoreError(f"contract store has a stale lock ({age:.0f}s): {detail}") from exc
            raise ContractStoreError(f"contract store is locked: {detail}") from exc
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            yield
        finally:
            try:
                self.lock_path.unlink()
            except FileNotFoundError:
                pass

    def initialize(self, catalog: ContractCatalog, *, owner: str = "initializer", created_ns: int | None = None) -> dict:
        with self.lock(owner=owner):
            if self.catalog_path.exists() or self.index_path.exists() or self.events_path.exists():
                raise ContractStoreError("contract store is already initialized")
            atomic_json(self.catalog_path, catalog.to_dict())
            body = {
                "format": "foamcad.evidence-contract-store-index",
                "version": 1,
                "catalog_sha256": catalog.catalog_sha256,
                "artifacts": {},
                "evaluations": {},
                "created_ns": created_ns or utc_ns(),
                "sequence": 0,
            }
            atomic_json(self.index_path, body | {"index_sha256": digest_value(body)})
            self._append_event("initialized", {"catalog_sha256": catalog.catalog_sha256}, prior="")
        return self.audit()

    def load_catalog(self) -> ContractCatalog:
        try:
            value = load_json(self.catalog_path)
        except Exception as exc:  # noqa: BLE001
            raise ContractStoreError(f"cannot load contract catalog: {exc}") from exc
        if not isinstance(value, Mapping):
            raise ContractStoreError("contract catalog must be an object")
        return catalog_from_dict(value)

    def _load_index(self) -> dict:
        try:
            value = load_json(self.index_path)
        except Exception as exc:  # noqa: BLE001
            raise ContractStoreError(f"cannot load contract index: {exc}") from exc
        if not isinstance(value, dict) or value.get("format") != "foamcad.evidence-contract-store-index" or value.get("version") != 1:
            raise ContractStoreError("unsupported contract store index")
        supplied = value.pop("index_sha256", None)
        expected = digest_value(value)
        value["index_sha256"] = supplied
        if supplied != expected:
            raise ContractStoreError("contract store index digest mismatch")
        return value

    def _write_index(self, value: Mapping[str, Any]) -> None:
        body = dict(value)
        body.pop("index_sha256", None)
        atomic_json(self.index_path, body | {"index_sha256": digest_value(body)})

    def _read_events(self) -> tuple[dict, ...]:
        if not self.events_path.exists():
            return ()
        rows = []
        try:
            for line_number, line in enumerate(self.events_path.read_text("utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise ContractStoreError(f"event {line_number} is not an object")
                rows.append(value)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ContractStoreError(f"cannot read contract events: {exc}") from exc
        return tuple(rows)

    def _append_event(self, kind: str, details: Mapping[str, Any], *, prior: str | None = None) -> dict:
        events = self._read_events()
        prior = prior if prior is not None else (events[-1]["event_sha256"] if events else "")
        body = {
            "sequence": len(events) + 1,
            "kind": kind,
            "created_ns": utc_ns(),
            "prior_sha256": prior,
            "details": dict(details),
        }
        event = body | {"event_sha256": digest_value(body)}
        with self.events_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return event

    def put_artifact(self, source: str | Path, *, artifact_format: str, owner: str = "importer") -> dict:
        source = Path(source).resolve()
        if source.is_symlink() or not source.is_file():
            raise ContractStoreError(f"artifact must be a regular file: {source}")
        digest = digest_file(source)
        destination = self.artifacts_root / digest[:2] / f"{digest}.json"
        with self.lock(owner=owner):
            catalog = self.load_catalog()
            catalog.artifact(artifact_format)
            index = self._load_index()
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                if digest_file(destination) != digest:
                    raise ContractStoreError("digest-addressed artifact is corrupt")
            else:
                temporary = destination.with_suffix(".tmp")
                try:
                    temporary.write_bytes(source.read_bytes())
                    if digest_file(temporary) != digest:
                        raise ContractStoreError("artifact changed while being imported")
                    os.replace(temporary, destination)
                finally:
                    if temporary.exists():
                        temporary.unlink()
            record = {
                "artifact_format": artifact_format,
                "sha256": digest,
                "size": destination.stat().st_size,
                "path": destination.relative_to(self.root).as_posix(),
                "imported_ns": utc_ns(),
            }
            index["artifacts"][digest] = record
            index["sequence"] += 1
            self._write_index(index)
            self._append_event("artifact-imported", record)
        return record

    def put_evaluation(self, value: Mapping[str, Any], *, owner: str = "evaluator") -> dict:
        required = {"artifact_sha256", "evaluation_sha256", "decision", "contract_id"}
        missing = required - set(value)
        if missing:
            raise ContractStoreError(f"evaluation is missing fields: {sorted(missing)}")
        evaluation_sha256 = value["evaluation_sha256"]
        if not isinstance(evaluation_sha256, str) or len(evaluation_sha256) != 64:
            raise ContractStoreError("evaluation digest is invalid")
        body = dict(value)
        supplied = body.pop("evaluation_sha256")
        if digest_value(body) != supplied:
            raise ContractStoreError("evaluation digest mismatch")
        with self.lock(owner=owner):
            index = self._load_index()
            if value["artifact_sha256"] not in index["artifacts"]:
                raise ContractStoreError("evaluation artifact is not in custody")
            destination = self.evaluations_root / f"{evaluation_sha256}.json"
            if destination.exists():
                if load_json(destination) != dict(value):
                    raise ContractStoreError("evaluation digest collision")
            else:
                atomic_json(destination, dict(value))
            record = {
                "evaluation_sha256": evaluation_sha256,
                "artifact_sha256": value["artifact_sha256"],
                "contract_id": value["contract_id"],
                "decision": value["decision"],
                "path": destination.relative_to(self.root).as_posix(),
                "stored_ns": utc_ns(),
            }
            index["evaluations"][evaluation_sha256] = record
            index["sequence"] += 1
            self._write_index(index)
            self._append_event("evaluation-stored", record)
        return record

    def load_evaluation(self, evaluation_sha256: str) -> dict:
        if not isinstance(evaluation_sha256, str) or len(evaluation_sha256) != 64:
            raise ContractStoreError("evaluation digest is invalid")
        index = self._load_index()
        record = index["evaluations"].get(evaluation_sha256)
        if record is None:
            raise ContractStoreError(f"evaluation is not in custody: {evaluation_sha256}")
        path = (self.root / relative_path(record["path"])).resolve()
        if not path.is_relative_to(self.root) or path.is_symlink() or not path.is_file():
            raise ContractStoreError("evaluation custody path is unsafe or missing")
        value = load_json(path)
        supplied = value.pop("evaluation_sha256", None)
        if supplied != evaluation_sha256 or digest_value(value) != evaluation_sha256:
            raise ContractStoreError("evaluation custody digest mismatch")
        return value | {"evaluation_sha256": supplied}

    def audit(self) -> dict:
        failures = []
        try:
            catalog = self.load_catalog()
            index = self._load_index()
            if index["catalog_sha256"] != catalog.catalog_sha256:
                failures.append("index catalog digest differs from catalog")
        except Exception as exc:  # noqa: BLE001
            body = {
                "format": "foamcad.evidence-contract-store-audit", "version": 1,
                "root": str(self.root), "failures": [str(exc)], "decision": "fail",
                "created_ns": utc_ns(),
            }
            return body | {"audit_sha256": digest_value(body)}
        for digest, record in sorted(index["artifacts"].items()):
            try:
                path = (self.root / relative_path(record["path"])).resolve()
                if not path.is_relative_to(self.root) or path.is_symlink() or not path.is_file():
                    failures.append(f"artifact path is unsafe or missing: {digest}")
                elif digest_file(path) != digest:
                    failures.append(f"artifact digest mismatch: {digest}")
            except Exception as exc:  # noqa: BLE001
                failures.append(f"artifact audit failed {digest}: {exc}")
        for digest, record in sorted(index["evaluations"].items()):
            try:
                path = (self.root / relative_path(record["path"])).resolve()
                value = load_json(path)
                supplied = value.pop("evaluation_sha256")
                if supplied != digest or digest_value(value) != digest:
                    failures.append(f"evaluation digest mismatch: {digest}")
                if record["artifact_sha256"] not in index["artifacts"]:
                    failures.append(f"evaluation references missing artifact: {digest}")
            except Exception as exc:  # noqa: BLE001
                failures.append(f"evaluation audit failed {digest}: {exc}")
        prior = ""
        try:
            events = self._read_events()
            for expected_sequence, event in enumerate(events, 1):
                body = dict(event)
                supplied = body.pop("event_sha256", None)
                if event.get("sequence") != expected_sequence:
                    failures.append(f"event sequence mismatch at {expected_sequence}")
                if event.get("prior_sha256") != prior:
                    failures.append(f"event chain mismatch at {expected_sequence}")
                if supplied != digest_value(body):
                    failures.append(f"event digest mismatch at {expected_sequence}")
                prior = supplied or ""
        except Exception as exc:  # noqa: BLE001
            failures.append(f"event audit failed: {exc}")
            events = ()
        body = {
            "format": "foamcad.evidence-contract-store-audit",
            "version": 1,
            "root": str(self.root),
            "catalog_sha256": catalog.catalog_sha256,
            "artifacts": len(index["artifacts"]),
            "evaluations": len(index["evaluations"]),
            "events": len(events),
            "failures": failures,
            "decision": "pass" if not failures else "fail",
            "created_ns": utc_ns(),
        }
        return body | {"audit_sha256": digest_value(body)}

    def recover_lock(self, *, minimum_age_seconds: int = 3600) -> dict:
        if not self.lock_path.exists():
            return {"recovered": False, "reason": "no-lock"}
        age = time.time() - self.lock_path.stat().st_mtime
        if age < minimum_age_seconds:
            raise ContractStoreError(f"lock is only {age:.0f}s old")
        detail = load_json(self.lock_path)
        self.lock_path.unlink()
        return {"recovered": True, "age_seconds": int(age), "lock": detail}
