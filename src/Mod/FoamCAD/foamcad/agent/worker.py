# SPDX-License-Identifier: LGPL-2.1-or-later
"""Isolated job execution (Master Plan §3.12, §15.7, FC10).

§3.12's worker model, in its own words:

    Parametric design points, automation jobs, and agent operations shall run
    on child revisions or isolated working copies. A worker shall either
    publish a validated result atomically or discard the failed copy without
    changing the parent revision.

`run_isolated` is the working-copy half: the job runs against a byte-copy of
the document in a fresh Facade with its own revision graph, region table and
journal. Whatever the job does -- succeed, fail, half-fail -- the live
document, its Facade, and its head are untouched by construction, because the
worker never holds a reference to them. The single-writer rule (§3.12) is
satisfied the strong way: not by locking the live document, but by never
writing to it.

What crosses the boundary OUT is only what §3.12 permits: published files
(the job's steps write packages to their own output directories) and the
JobResult. Geometry created in the copy dies with the copy -- deliberately.
Merging worker edits back into a live document is not this function's job,
and pretending otherwise would re-open the concurrent-mutation door the
single-writer rule exists to close.

Semantic state travels INTO the copy when the source document carries
persisted metadata (revision/persistence.py, FC2): the copy is opened from
bytes, so whatever was saved is what the worker sees. A document with unsaved
semantic state runs isolated with a fresh table, and the result says so.

**Process isolation is NOT what this provides**, and the distinction is kept
loud: the worker shares this interpreter and this kernel, so a crash in OCCT
still takes the caller with it, and no resource limit is enforced. §21.1's
security posture forbids `subprocess` inside `foamcad` (test_security.py
enforces it), so an out-of-process worker must be launched by the HOST -- a
scheduler, a CI runner, `foamcad.bat` -- with this module as its entry point,
not by this module spawning children. Document-copy isolation is the half
that can live inside the security boundary; recorded as such.

Adapter: imports FoamCAD lazily, like every kernel-touching module.
"""

from __future__ import annotations

import os
import tempfile

from .job import JobManager, JobResult


class WorkerError(RuntimeError):
    """The isolated run could not be set up."""


def _foamcad():
    try:
        import FoamApp  # noqa: PLC0415

        return FoamApp
    except ImportError as exc:  # pragma: no cover - only outside FoamCAD
        raise WorkerError(
            "isolated execution copies a FoamCAD document; there is no "
            "FoamCAD in this process"
        ) from exc


def run_isolated(
    document,
    steps,
    *,
    job_id: str = "worker",
    actor=None,
    source=None,
    register=None,
    bundle_dir: str | None = None,
) -> JobResult:
    """Run a job against an isolated copy of `document` (§3.12).

    `register` is a callable receiving the worker's Facade, used to bind the
    handler families the job needs -- the caller knows which, and importing
    all seven here would make every worker pay for all of them.

    The copy is atomic by construction: it is discarded whole, so the job
    runs with `atomic=True` for its own internal consistency and the live
    document needs no rollback because it was never touched.
    """
    FoamApp = _foamcad()

    from ..capability import CapabilityRegistry  # noqa: PLC0415
    from ..facade.dispatch import Facade, refuse_if_restoring  # noqa: PLC0415
    from ..facade.envelope import Actor, Source  # noqa: PLC0415
    from ..revision import persistence  # noqa: PLC0415
    from ..revision.journal import OperationJournal  # noqa: PLC0415
    from ..revision.model import RevisionGraph  # noqa: PLC0415
    from ..semantic.region import RegionTable  # noqa: PLC0415

    # A directory, not mkstemp: saveCopy refuses to overwrite an existing
    # file, and mkstemp's whole point is to create one.
    workdir = tempfile.mkdtemp(prefix=f"foamcad_{job_id}_")
    path = os.path.join(workdir, "working_copy.foamcad")
    copy_doc = None
    try:
        try:
            refuse_if_restoring(document, "isolated execution copy")  # BUG-086
            document.saveCopy(path)
        except Exception as exc:
            raise WorkerError(
                f"could not copy {getattr(document, 'Name', '?')!r} for "
                f"isolated execution: {exc}"
            ) from exc

        copy_doc = FoamApp.openDocument(path, True)

        regions = (
            persistence.load_from_document(copy_doc)
            if persistence.has_metadata(copy_doc)
            else RegionTable()
        )
        facade = Facade(
            graph=RevisionGraph(root_actor="worker"),
            regions=regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=copy_doc,
        )
        if register is not None:
            register(facade)

        manager = JobManager(
            facade,
            actor=actor or Actor.WORKER,
            source=source or Source.API,
        )
        return manager.run(
            steps, job_id=job_id, atomic=True, bundle_dir=bundle_dir
        )
    finally:
        # Discarded whole, success or failure: §3.12's "discard the failed
        # copy without changing the parent", applied to every outcome because
        # the worker's product is its published files, never its document.
        if copy_doc is not None:
            try:
                FoamApp.closeDocument(copy_doc.Name)
            except Exception:  # noqa: BLE001
                pass
        try:
            os.unlink(path)
        except OSError:
            pass
        try:
            os.rmdir(workdir)
        except OSError:
            pass
