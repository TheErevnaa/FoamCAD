# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6.1: rebuild a reference model from its recipe through the facade and grade it against its SPEC.

The corpus is ``Documentation/tutorials/<slug>/``: ``recipe.json`` (the steps as ``workflow_put`` takes them, one
JobStep dict each; shared with PLAN-025's tutorial factory, decision D5) and ``spec.json`` (the SPEC's numbers, read
by ``_replay_grade``). Each ``w6_replay_<model>_check.py`` calls ``main(slug)``.

Steps run one by one through ``Facade.execute``, as ``workflow_run`` runs them, but a refused step does not stop
the replay: later steps that do not depend on it still run, so one open row does not hide the rest of the model.
In a recipe, ``{examples}`` is the shipped examples folder and ``{tmp}`` a scratch folder for exports.

A spec's ``upto`` stops the standing run after that step when the rest of the recipe is too heavy for the shared
machine; ``W6_FULL=1`` runs the whole recipe and adds the spec's ``full`` targets. ``W6_TRACE=1`` prints each step.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

MODULE = Path(__file__).resolve().parents[1]
CORPUS = MODULE / "Documentation" / "tutorials"
if not os.environ.get("FOAMCAD_FROM_BUILD"):
    sys.path.insert(0, str(MODULE))
    for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
        del sys.modules[_name]  # test-hygiene-ok: a development run swaps in this tree's foamcad
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

from _replay_grade import grade, pairs  # noqa: E402
from foamcad.agent.codec import resolve_step  # noqa: E402
from foamcad.agent.job import JobStep  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


def load(slug):
    folder = CORPUS / slug
    return (json.loads((folder / "recipe.json").read_text(encoding="utf-8")),
            json.loads((folder / "spec.json").read_text(encoding="utf-8")))


def _substitute(value, tokens):
    if isinstance(value, str):
        for key, text in tokens.items():
            value = value.replace(key, text)
        return value
    if isinstance(value, list):
        return [_substitute(v, tokens) for v in value]
    if isinstance(value, dict):
        return {k: _substitute(v, tokens) for k, v in value.items()}
    return value


def new_facade(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
    from foamcad import cad, direct, naming, param, prep, publish  # noqa: PLC0415 - the families the app registers

    for family in (cad, direct, naming, param, prep, publish):
        family.register_all(facade)
    return doc, facade


def execute(facade, operation, params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def replay(facade, steps, tokens, upto=None):
    """Run *steps* (JobStep dicts); returns ({step_id: message} for refused steps, seconds per step, outputs)."""
    outputs, refused, seconds = {}, {}, {}
    for index, payload in enumerate(steps, 1):
        step = JobStep.from_dict(_substitute(payload, tokens))
        alias = step.step_id or str(index)
        started = time.perf_counter()
        try:
            params = resolve_step(step.command_id, step.params, outputs, facade)
        except ValueError as exc:
            refused[alias] = "%s not run: %s" % (step.command_id, exc)
            continue
        result = execute(facade, step.command_id, params)
        seconds[alias] = time.perf_counter() - started
        if os.environ.get("W6_TRACE"):
            print("  step %s %s %s %.2f s" % (alias, step.command_id, result.status.value, seconds[alias]), flush=True)
        if getattr(result, "succeeded", False):
            outputs[alias] = list(result.created)
        else:
            refused[alias] = "%s %s: %s" % (step.command_id, result.status.value, (result.message or "")[:300])
        if upto is not None and alias == upto:
            break
    return refused, seconds, outputs


def find(doc, name, outputs):
    """The object *name*; ``@step`` is the first solid the recipe step ``step`` created (an import's name comes
    from its file)."""
    if name.startswith("@"):
        for ref in outputs.get(name[1:], ()):
            obj = doc.getObject(ref.identifier)
            if obj is not None and getattr(obj, "Shape", None) is not None and obj.Shape.Solids:
                return obj
        return None
    obj = doc.getObject(name)
    if obj is None:
        found = doc.getObjectsByLabel(name)
        obj = found[0] if found else None
    return obj


def measure(obj):
    shape = getattr(obj, "Shape", None) if obj is not None else None
    if shape is None or shape.isNull():
        return None
    box = shape.BoundBox
    return {"volume": shape.Volume, "area": shape.Area, "extents": [box.XLength, box.YLength, box.ZLength],
            "solids": len(shape.Solids), "shells": len(shape.Shells), "faces": len(shape.Faces),
            "valid": shape.isValid(), "visible": bool(getattr(obj, "Visibility", True))}


def names(spec):
    wanted = []
    for entry in spec.get("targets", []):
        wanted.append(entry["object"])
        if "same_as" in entry:
            wanted.append(entry["same_as"])
        if "delta" in entry:
            wanted.append(entry["delta"]["from"])
        for key in ("distance_to", "common_with"):
            if key in entry:
                wanted.append(entry[key]["object"])
    return list(dict.fromkeys(wanted))


def main(slug):
    passed = failed = 0
    recipe = spec = None
    scratch = tempfile.mkdtemp(prefix="w6replay_")
    doc = None
    try:
        recipe, spec = load(slug)
        if os.environ.get("W6_FULL") and "full" in spec:
            # the whole recipe and the targets only it builds (minutes of booleans: never in the standing run)
            spec = dict(spec, targets=spec["targets"] + spec["full"]["targets"], upto=None)
        tokens = {"{examples}": os.path.join(FoamApp.getResourceDir(), "examples").replace("\\", "/"),
                  "{tmp}": scratch.replace("\\", "/")}
        doc, facade = new_facade("W6_" + slug.replace("-", "_"))
        started = time.perf_counter()
        refused, seconds, outputs = replay(facade, recipe["steps"], tokens, spec.get("upto"))
        print("%s: %d steps replayed in %.1f s, %d refused" % (slug, len(seconds), time.perf_counter() - started,
                                                                len(refused)), flush=True)
        slow = sorted(seconds.items(), key=lambda kv: -kv[1])[:3]
        print("  slowest steps: %s" % ", ".join("%s %.1f s" % kv for kv in slow), flush=True)
        measured = {name: measure(find(doc, name, outputs)) for name in names(spec)}
        for name, other, word in pairs(spec):
            a, b = find(doc, name, outputs), find(doc, other, outputs)
            if measured.get(name) is not None and b is not None and getattr(b, "Shape", None) is not None:
                measured[name]["%s:%s" % (word, other)] = (a.Shape.distToShape(b.Shape)[0] if word == "distance"
                                                           else a.Shape.common(b.Shape).Volume)
        rows = grade(spec, measured, refused)
    except Exception:  # noqa: BLE001 - reported as a failure
        import traceback

        traceback.print_exc()
        rows = [(False, "the replay ran to the end")]
    finally:
        if doc is not None:
            FoamApp.closeDocument(doc.Name)
        shutil.rmtree(scratch, ignore_errors=True)
    model = (spec or {}).get("model", slug)
    for ok, text in rows:
        passed += ok
        failed += not ok
        print("[%s] %s: %s" % ("PASS" if ok else "FAIL", model, text), flush=True)
    print("W6 MODEL REPLAY %s: %d pass, %d fail" % (slug, passed, failed), flush=True)
    return failed
