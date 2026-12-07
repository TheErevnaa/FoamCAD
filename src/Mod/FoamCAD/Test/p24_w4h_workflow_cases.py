# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-H: the workflow refusal cases, shared by the headless and the live check (not a check itself).

Rows: BUG-2820 (a missing recipe name is refused with a message that names it and the saved recipes, not the bare
KeyError text "'nope'"), BUG-2821 (workflow_put refuses unregistered operation ids, also inside CAD.BATCH, and unknown
step keys, before anything is stored), BUG-2904 (workflow_open_bundle on a missing folder and workflow_restore with a
malformed id are INVALID_INPUT with a readable message, not INTERNAL_FAILURE "[Errno 2]" or "badly formed
hexadecimal UUID string").

``cases(tool, check, folder, attached)``: *tool(name, **arguments)* -> (structured value, is_error) of one MCP client;
*check(label, ok, detail)* records one result; *attached* is True for a client attached to a live GUI session, where
execution_* is refused by design (UNSUPPORTED_OPERATION) and is checked as such.
"""
from pathlib import Path


def _box(name):
    from foamcad.agent.codec import encode
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    return {"command_id": "CAD.PRIMITIVE.CREATE", "schema_version": 1, "step_id": "S1",
            "params": encode({"kind": "box", "name": name, "length": mm(10), "width": mm(10), "height": mm(10)})}


def _message(value):
    return str((value or {}).get("message", "")) if isinstance(value, dict) else str(value)


def _refusal(value, err, code="INVALID_INPUT"):
    return bool(err) and isinstance(value, dict) and value.get("code") == code


def cases(tool, check, folder, attached=False):
    folder = Path(folder)

    def revision():
        return tool("session_status")[0]["revision"]

    def recipes():
        return set((tool("workflow_state")[0] or {}).get("recipes", {}))

    # A saved recipe, so "the saved recipes" has something to list.
    saved = "w4h_saved"
    put, bad = tool("workflow_put", name=saved, steps=[_box("W4HBox")], expected_revision=revision())
    check("setup: a valid recipe is saved", not bad and isinstance(put, dict) and put.get("steps"), put)

    # -- BUG-2820: a missing recipe name ------------------------------------------------------------------------------
    rev = revision()
    calls = [("workflow_run", {"name": "nope", "expected_revision": rev}),
             ("workflow_preview", {"name": "nope", "expected_revision": rev}),
             ("workflow_edit", {"name": "nope", "steps": [_box("W4HEdit")], "expected_revision": rev}),
             ("workflow_suppress", {"name": "nope", "step_id": "S1", "expected_revision": rev})]
    if not attached:
        calls.append(("execution_begin", {"name": "nope", "expected_revision": rev}))
    for name, arguments in calls:
        value, err = tool(name, **arguments)
        text = _message(value)
        check("2820 %s with a missing recipe is INVALID_INPUT naming the recipe and the saved ones" % name,
              _refusal(value, err) and text != "'nope'" and "recipe" in text.lower() and "'nope'" in text
              and saved in text, value)
        block = (value or {}).get("error") or {} if isinstance(value, dict) else {}
        check("2820 %s error block names the name argument" % name, "name" in (block.get("parameters") or []), block)
    if attached:
        value, err = tool("execution_begin", name="nope", expected_revision=rev)
        check("2820 attached execution_begin stays UNSUPPORTED_OPERATION by design",
              _refusal(value, err, "UNSUPPORTED_OPERATION"), value)

    # -- BUG-2821: workflow_put validates operation ids and step keys ----------------------------------------------------
    for op in ("CAD.NO_SUCH", "NATIVE.PART"):
        name = "w4h_bad_" + op.replace(".", "_").lower()
        step = {**_box("W4HX"), "command_id": op, "params": {}}
        value, err = tool("workflow_put", name=name, steps=[_box("W4HOk"), {**step, "step_id": "S2"}],
                          expected_revision=revision())
        text = _message(value)
        block = (value or {}).get("error") or {} if isinstance(value, dict) else {}
        check("2821 workflow_put refuses unregistered %s, naming it and its step" % op,
              _refusal(value, err) and op in text and block.get("step_id") == "S2" and block.get("kind") == op, value)
        check("2821 nothing is stored for the refused %s recipe" % op, name not in recipes())

    batch = {"command_id": "CAD.BATCH", "schema_version": 1, "step_id": "B1",
             "params": {"steps": [{"id": "c1", "operation": "CAD.NO_SUCH_CHILD", "params": {}}]}}
    value, err = tool("workflow_put", name="w4h_bad_batch", steps=[batch], expected_revision=revision())
    check("2821 workflow_put refuses an unregistered CAD.BATCH child operation",
          _refusal(value, err) and "CAD.NO_SUCH_CHILD" in _message(value), value)
    check("2821 nothing is stored for the refused batch recipe", "w4h_bad_batch" not in recipes())

    value, err = tool("workflow_put", name="w4h_bad_key", steps=[{**_box("W4HKey"), "bogus_key": 1}],
                      expected_revision=revision())
    check("2821 workflow_put refuses an unknown step key, naming it",
          _refusal(value, err) and "bogus_key" in _message(value), value)
    check("2821 nothing is stored for the refused unknown-key recipe", "w4h_bad_key" not in recipes())

    value, err = tool("workflow_put", name="w4h_good", steps=[{**_box("W4HGood"), "note": "n", "group": "g"}],
                      expected_revision=revision())
    check("2821 a valid recipe with note and group is still stored", not err and "w4h_good" in recipes(), value)

    # -- BUG-2904: readable bundle and checkpoint refusals --------------------------------------------------------------
    missing = folder / "w4h_no_such_bundle"
    value, err = tool("workflow_open_bundle", directory=str(missing))
    text = _message(value)
    check("2904 workflow_open_bundle on a missing folder is INVALID_INPUT naming the folder",
          _refusal(value, err) and "Errno" not in text and str(missing) in text and "directory" in text, value)
    empty = folder / "w4h_empty_bundle"
    empty.mkdir(parents=True, exist_ok=True)
    value, err = tool("workflow_open_bundle", directory=str(empty))
    text = _message(value)
    check("2904 workflow_open_bundle on a folder without manifest.json says it is not a bundle",
          _refusal(value, err) and "Errno" not in text and "manifest.json" in text, value)
    value, err = tool("workflow_restore", checkpoint_id="garbage")
    text = _message(value)
    check("2904 workflow_restore with a malformed id is INVALID_INPUT naming checkpoint_id",
          _refusal(value, err) and "hexadecimal" not in text and "checkpoint_id" in text and "'garbage'" in text,
          value)
