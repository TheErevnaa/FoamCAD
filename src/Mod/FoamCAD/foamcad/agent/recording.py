# SPDX-License-Identifier: LGPL-2.1-or-later
"""Record a live agent session's committed steps as an editable recipe.

Plan: Plan/artifacts/live-agent-recipes-20260929/PLAN.md section 2.1. Only
successful execute-mode calls are recorded; dry runs, previews, failures,
queries and receipt replays never reach ``record``. Object parameters named in
``facade.params.REFERENCES`` are linked to earlier steps' outputs; a face or
edge that a ``reference_resolve`` answer produced is saved as its query
(``FaceQuery``) so it re-resolves in the rebuilt document. Anything else is
kept as-is and the step is marked ``fixed_reference``.
"""
from datetime import datetime

from ..cad.support_reference import SupportReference
from ..facade.params import REFERENCES
from .codec import FaceQuery, OutputRef
from .job import JobResult, JobStep, StepOutcome


class SessionRecorder:
    """``store`` is the document's RecipeStore; ``checkpoint(label)`` returns
    a WorkflowService checkpoint record ({"id", "label", "revision", ...})."""

    def __init__(self, store, checkpoint, clock=datetime.now):
        self._store = store
        self._checkpoint = checkpoint
        self._clock = clock
        self._answers = {}    # (body, "FaceN") -> (query without body, revision)
        self._session = None  # base recipe name, fixed at the first step
        self._part = 0
        self.name = None      # the recipe being appended to
        self._created = {}    # identifier -> OutputRef, within the current part
        self._last = None     # revision after the last recorded step
        self._base = None     # pending base checkpoint for the next part

    def remember(self, query, answer):
        """Keep a reference_resolve answer so a later step naming it links."""
        if answer.get("type") in ("face", "edge"):
            kept = {k: v for k, v in query.items() if k not in ("body", "expected_revision")}
            self._answers[(answer["body"], answer["reference"])] = (kept, answer.get("revision", ""))

    def before(self, revision):
        """Called before an execute; takes the base checkpoint of a new part."""
        if self._needs_part(revision) and (self._base is None or self._base["revision"] != revision):
            self._base = self._checkpoint("Agent session base")

    def record(self, command_id, params, *, created, before_revision, after_revision,
               status="COMMITTED", note="", group=None):
        if self._needs_part(before_revision):
            self._start(before_revision)
        index = self._store.steps(self.name) + 1
        step_id = f"s{index}"
        linked, fixed = self._link(command_id, params, before_revision)
        row = JobStep(command_id, linked, note=note or "", step_id=step_id, group=group,
                      fixed_reference=fixed).to_dict()
        outcome = StepOutcome(index, command_id, status, True, revision=after_revision)

        def append(recipe):
            recipe["steps"].append(row)
            run = recipe["runs"][-1]
            run["steps"].append(outcome.to_dict())
            run["ok"], run["committed"] = True, len(run["steps"])
            run["final_head"] = after_revision
            return recipe

        self._store.update(self.name, append)
        for position, identifier in enumerate(created):
            self._created[identifier] = OutputRef(step_id, position)
        self._last = after_revision
        return step_id

    def _needs_part(self, revision):
        return self.name is None or revision != self._last

    def _start(self, revision):
        if self._base is None or self._base["revision"] != revision:
            raise ValueError("No base checkpoint at this revision; the step was not recorded")
        recipes = self._store.names()
        if self._session is None:
            base = self._clock().strftime("Agent session %Y-%m-%d %H:%M")
            self._session, n = base, 2
            while self._session in recipes:
                self._session, n = f"{base} (session {n})", n + 1
        self._part += 1
        self.name = self._session if self._part == 1 else f"{self._session} (part {self._part})"
        run = JobResult(started_head=revision, final_head=revision).to_dict()
        self._store.put(self.name, {"schema_version": 1, "base_revision": revision, "steps": [],
                                    "runs": [run], "versions": [], "checkpoints": [self._base]})
        self._base, self._created = None, {}

    def _link(self, command_id, params, revision):
        forms = REFERENCES.get(command_id)
        if forms is None:
            return dict(params), True
        fixed = False
        out = dict(params)
        for key, form in forms.items():
            if params.get(key) is None:
                continue
            value = params[key]
            if form == "object":
                out[key] = self._object(value)
                continue
            if form == "support":
                ref = SupportReference.from_value(value)
                face = self._face(ref.object_name, ref.subelement, "support", revision)
            elif form == "dotted":
                body, _, sub = value.partition(".") if isinstance(value, str) else (value[0], "", value[1])
                face = self._face(str(body), str(sub), "dotted", revision)
            else:
                kind, body_key = form
                body = params.get(body_key)
                prefix = "Edge" if "edge" in key else "Face"
                if isinstance(value, (list, tuple)):
                    faces = [self._face(body, f"{prefix}{v}" if kind == "index" else v, kind, revision)
                             for v in value]
                    if any(f is None for f in faces):
                        fixed = True
                    else:
                        out[key] = type(value)(faces)
                    continue
                face = self._face(body, f"{prefix}{value}" if kind == "index" else value, kind, revision)
            if face is None:
                fixed = True
            else:
                out[key] = face
        return out, fixed

    def _object(self, value):
        if isinstance(value, str):
            return self._created.get(value, value)
        if isinstance(value, (list, tuple)):
            return type(value)(self._object(v) for v in value)
        return value

    def _face(self, body, reference, form, revision):
        answer = self._answers.get((body, reference)) if isinstance(body, str) else None
        if answer is None or answer[1] != revision:
            return None
        return FaceQuery(self._object(body), dict(answer[0]), form)
