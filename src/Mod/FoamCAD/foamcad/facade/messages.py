# SPDX-License-Identifier: LGPL-2.1-or-later
"""User wording for facade refusals (PLAN-027 lane A, systemic item 5, RW).

A facade result's ``message`` is written for agents and the Report view: it names the operation id
(``DIRECT.PULL.PLANAR: ...``), may carry a kernel or Python text, and names API parameters (``base=``).
None of that is for the person at the panel. ``user_text`` turns such a message into the user's words,
and ``MESSAGES`` gives, per error code, the plain wording and the next step. ``leaks`` is the lint
``Test/test_user_wording.py`` runs over every user-visible text.

Pure: no FoamCAD runtime or Qt import, so it is unit-tested in plain CPython.
"""

from __future__ import annotations

import re

#: error code -> (what happened, in the user's words; the next step). The codes are the facade's
#: (``params.INVALID_INPUT``...) and the published ones (``agent.errors.ErrorCode``).
MESSAGES: dict[str, tuple[str, str]] = {
    "INVALID_INPUT": ("A value or selection was not accepted", "Check the values and the selection, then retry."),
    "UNSUPPORTED_OPERATION": ("This tool cannot do that here", "Choose another tool or another selection."),
    "AMBIGUOUS_REFERENCE": ("The selection matches more than one item", "Pick the item you mean directly."),
    "MISSING_REFERENCE": ("A selected item no longer exists", "Select it again on the current model."),
    "STALE_REVISION": ("The model changed meanwhile", "Reopen the tool on the current model."),
    "INVALID_GEOMETRY": ("The result would not be a valid solid", "Change the size or the selection, then retry."),
    "BUSY_DOCUMENT": ("Another edit is still running", "Wait for it to finish, then retry."),
    "CANCELLATION_REQUESTED": ("The edit is being cancelled", "Retry when it has stopped."),
    "CANCELLATION_COMPLETE": ("The edit was cancelled", "Nothing was applied."),
    "EXPORT_FAILURE": ("The file could not be written", "Check the folder and the file name, then retry."),
    "INTERNAL_FAILURE": ("FoamCAD hit an internal error and did not apply the edit",
                         "Try another selection; report this if it repeats."),
    "KERNEL_FAILURE": ("The geometry kernel could not build this shape",
                       "Change the size or the selection, then retry."),
    "KERNEL_CRASH": ("The geometry kernel stopped and was restarted", "Retry; the model is as it was before."),
    "FILLET_RADIUS_TOO_LARGE": ("The radius is too large for the selected edges and their faces",
                                "Use a smaller radius."),
    "CHAMFER_SIZE_TOO_LARGE": ("The chamfer is too large for the selected edges and their faces",
                               "Use a smaller size."),
    "BOOLEAN_EMPTY_RESULT": ("The bodies do not overlap, so the result is empty",
                             "Move the bodies so they overlap or touch."),
    "BOOLEAN_REMOVES_BODY": ("The cut would remove the whole body", "Use a smaller tool or another body."),
    "BOOLEAN_VOLUME_LOSS": ("The combined result would lose volume", "Check that the bodies overlap cleanly."),
    "PARAM_OUT_OF_RANGE": ("A value is outside its allowed range", "Enter a value within the range."),
    "LOFT_FAILED": ("The loft could not be built from these sections", "Check the sections' order and shape."),
}

#: Operation families of facade ids (the dotted, upper-case op names).
_FAMILIES = ("CAD", "CFD", "DIRECT", "DOC", "PARAM", "PREP", "PUB", "QUERY", "SEM", "DATUM", "DRAW", "BIM",
             "ASM", "GEOM", "VIEW", "SKETCH", "AGENT")
_OP_ID = re.compile(r"\b(?:%s)(?:\.[A-Z][A-Z0-9_]*)+\b" % "|".join(_FAMILIES))
_LEAD_ID = re.compile(r"^\s*(?:(?:%s)(?:\.[A-Z][A-Z0-9_]*)+)(?:\s*/\s*(?:%s)(?:\.[A-Z][A-Z0-9_]*)+)*\s*:\s*"
                      % ("|".join(_FAMILIES), "|".join(_FAMILIES)))
#: A status code a panel put in front ("ROLLED_BACK: ", "refused: ", "Not applied: ").
_LEAD_STATUS = re.compile(r"^\s*(?:ROLLED_BACK|FAILED|CANCELLED|PLANNED|REQUESTED|refused|Not applied)\s*:\s*")

#: Python's own wording of a programming error: never the user's problem, never shown.
_PYTHON_ERROR = re.compile(
    r"'[\w.]+' object (?:has no attribute|is not (?:subscriptable|iterable|callable)|does not support)"
    r"|unsupported operand type|takes \d+ positional argument|missing \d+ required positional argument"
    r"|NoneType|Traceback \(most recent call last\)|list index out of range|referenced before assignment"
    r"|\b(?:AttributeError|TypeError|KeyError|IndexError|NameError|ZeroDivisionError|RuntimeError|ValueError)\b")
#: Geometry kernel class / API words.
_KERNEL_WORDS = re.compile(r"(?:\bclass\s+)?\b(?:BRep_API|BRepAlgoAPI|StdFail_NotDone|Standard_Failure|Standard_\w+Error"
                           r"|Standard_ConstructionError|OCC(?:Domain|Range|Construction)?Error|gp_\w+|TopoDS_\w+)"
                           r"\b[^.;]*")
#: A document object's recompute state list (``state: ['Touched', 'Invalid']``).
_STATE_LIST = re.compile(r"\s*\(?\s*state:?\s*\[[^\]]*\]\s*\)?|\s*\(\s*(?:Touched|Invalid)(?:,\s*\w+)*\s*\)")
_BUG_REF = re.compile(r"\s*\(?\bBUG-\d+\)?")
#: ``pass base=``, ``give faces=``: an API parameter the user cannot type.
_PARAM_VALUE = r"""(?:\[(?:[^\[\]]|\[[^\]]*\])*\]?|<[^>]*>?|'[^']*'|"[^"]*"|\{[^}]*\}|[\w.\-]+)?"""
_PASS_PARAM = re.compile(r"\b(?:[Pp]ass|[Gg]ive|[Ss]et|[Uu]se)\s+(\w+)=" + _PARAM_VALUE)
#: ``faces=[n,...]``, ``solid=True``, ``kind=extrude``: the parameter's name in words, its value dropped.
_BARE_PARAM = re.compile(r"\b(?![XYZ]=)([A-Za-z][a-z0-9]*(?:_[a-z0-9]+)*)=" + _PARAM_VALUE)
#: An aside for scripts, ``(or set maintain_relations=false)``, ``(relations=[...])``: dropped whole.
_API_ASIDE = re.compile(r"\s*\((?:or |e\.g\. )?(?:set |pass |give )?[a-z_]+=[^()]*\)")
_PREVIEW_DOC = re.compile(r"\s*in document '?FoamCADPreview'?")
#: BUG-4117: an object of the preview's own document named with it ("Preview#Mirror002"): the name alone.
_PREVIEW_PREFIX = re.compile(r"\b(?:FoamCADPreview|Preview)\d*#(?=\w)")
_FACE_N = re.compile(r"\bObject\.FaceN\b")
#: BUG-4171: an OCC class or method name (``BOPAlgo_AlertBOPNotAllowed``, ``NCollection_List::First``,
#: ``BRepOffsetAPI_MakePipeShell::MakeSolid``) by its package prefix; FoamCAD object names (``K15_surface``,
#: ``A1_Assembly``) carry no such prefix.
_OCC_PACKAGES = (r"BOPAlgo|BOPTools|BRep\w*|NCollection|Geom\w*|gp|TopoDS|TopExp|TopOpeBRep\w*|Standard|StdFail"
                 r"|Shape(?:Fix|Analysis|Upgrade|Build|Construct)|ChFi\w*|IntTools|IntPatch|IntWalk|Extrema|Approx"
                 r"|LocOpe|BiTgte|Adaptor\w*|Poly|OSD|TColStd|TColgp|Law|Hatch\w*|Bnd|Message")
_OCC_NAME = re.compile(r"\b(?:%s)_\w+(?:::\w+)?(?:\(\))?" % _OCC_PACKAGES)
_OCC_TEXT = re.compile(r"(?:the geometry kernel reported )?(?:\bclass\s+)?(?:%s|\bMultiFusion failed\b)[^.;]*" % _OCC_NAME.pattern)
#: BUG-4171/4230: a worker's exception class in front of its text ("Preview failed: FoamCADError: ...").
_EXC_TYPE = re.compile(r"\b(?:FoamCAD|OCC|CADKernel|Geometry|DirectEdit|Base|Part)\w*(?:Error|Exception):\s*")
#: BUG-4171: "<Name> failed to recompute -- <Name>: <Name>: <reason>": the feature's name said once.
_RECOMPUTE = re.compile(r"(?P<name>[\w .()-]+?) failed to recompute(?:\s*(?:--|:)\s*(?P<rest>.*))?", re.S)
#: The generic next step a recompute refusal gains (``params.add_next_action``); wrong when the reason is known.
_SIZE_HINT = re.compile(r"\s*(?:Next, reduce the size or change the selection and retry"
                        r"|The model is unchanged -- reduce the size or change the selection, then retry)\.?", re.I)
#: BUG-4171: a batch the GUI ran for a multi-body pick: its step names are the script's, not the user's.
_BATCH_LEAD = re.compile(r"^\s*(?:CAD\.BATCH|Batch) failed(?: at steps? [^;:]*)?;\s*the whole batch was rolled "
                         r"back:\s*", re.I)
#: BUG-4171: a long run of names (about 50 faces, 36 constraints): the first few and a count.
_NAME_RUN = re.compile(r"(?:[\w.#'-]+, ){7,}(?:and )?[\w.#'-]+")
_RUN_SHOWN = 4
#: BUG-4293: "is a {kind}" builders with a vowel-initial kind ("Face6 is a offset surface"); not before a word said
#: with a consonant ("a unit", "a one-sided") or a letter used as a name ("faces a and b").
_ARTICLE = re.compile(r"(?<![\w'.-])([Aa]) (?=[aeiouAEIOU])(?!(?i:uni|use|usu|uti|ure|one\b|once\b|eu|u\b|u-"
                      r"|and\b|or\b|is\b|of\b|in\b|at\b|as\b|on\b|if\b|e\.g\.|i\.e\.))")
#: BUG-4171: shared stack steps that refuse in their own name (Offset face -> "Pull requires ...", Move with
#: relations -> "Fill cannot ..."): said as the tool the user ran.
_INNER_TOOLS = re.compile(r"(?:(?<=^)|(?<=[.;:]\s)|(?<=--\s))(?P<inner>Pull|Fill|Surface sew|Sew|Move|Combine)"
                          r"(?=:\s|\s+(?:cannot|can't|requires|needs|must|failed|could not|refused)\b)")

#: Words a known parameter name stands for, said to the user.
_PARAM_WORDS = {
    "base": "select the body as well (Ctrl+click it)",
    "faces": "select the faces",
    "face": "select a face",
    "edges": "select the edges",
    "profile": "select a sketch",
    "target": "select the target",
    "tool_face": "the tool face",
    "tool": "select the tool body",
    "keep_through": "tick Keep through holes",  # M7 D-B032-3: the box's name in Remove Holes (and Defeature Rule)
}

#: M7 D-B042-2: parameter names a refusal names as advice ("raise max_distortion"), said as the panel's labels.
_LABEL_WORDS = {"max_distortion": "Max distortion", "max_deformation": "Max deformation", "auto_seams": "Auto seams"}
_LABEL_NAME = re.compile(r"\b(" + "|".join(_LABEL_WORDS) + r")\b(?!=)")
_SEAMS_ASIDE = re.compile(r"\(seams, Auto seams\)")

#: Lint patterns: none may appear in a user-visible text.
LEAK_PATTERNS: tuple = (
    ("operation id", _OP_ID),
    ("recompute state list", re.compile(r"\[\s*'?(?:Touched|Invalid)'?\s*(?:,\s*'?\w+'?\s*)*\]"
                                        r"|\(\s*Touched,\s*Invalid\s*\)")),
    ("Python error text", _PYTHON_ERROR),
    ("kernel class name", re.compile(r"\b(?:BRep_API|StdFail_NotDone|Standard_Failure|Standard_\w+Error)\b"
                                     r"|" + _OCC_NAME.pattern + r"|\bMultiFusion failed\b")),
    ("recompute wording", re.compile(r"failed to recompute")),  # BUG-4171
    ("exception class", _EXC_TYPE),  # BUG-4230
    ("batch step", re.compile(r"\bbatch was rolled back\b")),  # BUG-4171
    ("long name list", _NAME_RUN),  # BUG-4171
    ("article", _ARTICLE),  # BUG-4293
    ("API parameter", re.compile(r"\b(?![XYZ]=)[A-Za-z_]+=")),
    ("bug number", re.compile(r"\bBUG-\d+")),
    ("internal name", re.compile(r"\btool_face\b|\bFoamCADPreview\b|\bObject\.FaceN\b")),
)


def leaks(text) -> list:
    """The names of the ``LEAK_PATTERNS`` found in *text* (empty when it is plain)."""
    text = str(text or "")
    return [name for name, pattern in LEAK_PATTERNS if pattern.search(text)]


#: Operations whose tool has another name than its id's tail.
_TOOL_NAMES = {"PREP.SEW": "Stitch",  # D-B050-2: the Repair tool; Sew is the Surface tool
               "CAD.MATERIAL.LIST": "Material Library"}  # D-B091-4: the ribbon tool, not "Material list"


def humanize(command_id) -> str:
    """``DIRECT.PULL.PLANAR`` -> ``Pull planar``; ``CAD.FILLET`` -> ``Fillet``."""
    if str(command_id) in _TOOL_NAMES:
        return _TOOL_NAMES[str(command_id)]
    parts = str(command_id or "").split(".")
    tail = " ".join(parts[1:] if len(parts) > 1 else parts)
    return tail.replace("_", " ").lower().capitalize()


def _param(match) -> str:
    words = _PARAM_WORDS.get(match.group(1), "select the " + match.group(1).replace("_", " "))
    return words[:1].upper() + words[1:] if match.group(0)[:1].isupper() else words


def _tidy(text, sentence=True) -> str:
    text = re.sub(r"\s+([;,.)])", r"\1", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"(?:\s*(?:--|\.\.\.|…)\s*){2,}", " -- ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"^[\s:;,.-]+|[\s:;,-]+$", "", text)
    return text[:1].upper() + text[1:] if text and sentence else text


def _recompute_text(match) -> str:
    """BUG-4171: "Mirror failed to recompute -- Mirror: Mirror: Mirror plane face must be planar." -> "Mirror could
    not be built: Mirror plane face must be planar."; the generic "reduce the size" step only when the reason is the
    kernel's own (no better one is known)."""
    name, rest = match.group("name").strip(), (match.group("rest") or "").strip()
    bare = re.sub(r"\s*\(\w+\)$", "", name)  # "Label (Name)"
    heads = {re.escape(n) for n in (name, bare, bare.split()[-1] if bare else "") if n}
    lead = re.compile(r"^(?:(?:%s)(?:\s*\(\w+\))?\s*:\s*)+" % "|".join(sorted(heads, key=len, reverse=True)))
    rest = lead.sub("", rest)
    generic = not rest or rest.lower().startswith(("the geometry kernel could not build it", "the model is"))
    if not generic:
        rest = _SIZE_HINT.sub("", rest)
    rest = re.sub(r"\.{2,}(?!\.)", ".", rest)  # "Wire is not closed.." (the kernel's own two dots)
    kernel = "the geometry kernel could not build it"
    if rest.lower().startswith(kernel):
        return "%s could not be built by the geometry kernel%s" % (bare or name, rest[len(kernel):])
    return "%s could not be built%s" % (bare or name, (": " + rest) if rest else ".")


def _name_run(match) -> str:
    names = [n.strip() for n in re.split(r",\s*(?:and\s+)?", match.group(0)) if n.strip()]
    return "%s and %d more" % (", ".join(names[:_RUN_SHOWN]), len(names) - _RUN_SHOWN)


def tool_text(text, command_id="") -> str:
    """BUG-4171: a shared step's refusal in its own name ("Pull requires exactly one solid base" under Offset face,
    "Fill cannot remove every face of the body" under Move) said as the tool the user ran (*command_id*)."""
    tool = humanize(command_id) if command_id and not str(command_id).startswith("CAD.BATCH") else ""
    if not tool:
        return text

    def swap(match):
        inner = match.group("inner")
        return match.group(0) if tool.lower().startswith(inner.lower()) else tool

    return _INNER_TOOLS.sub(swap, text)


#: F-28-1: the kernel's words for a link to a face, edge or corner that its body does not have (any more).
_NO_ELEMENT = re.compile(r"Shape index \d+ out of bound \d+|Invalid shape name \??;?\w[^\s;.]*")


def element_text(text) -> str:
    """*text* with "Shape index 3 out of bound 2" and "Invalid shape name ?Edge4" said as what they mean."""
    return _NO_ELEMENT.sub(element_gone_text(), str(text))


def element_gone_text() -> str:
    return "a face or edge it was made with is no longer on its body; pick it again, or undo the change"


def user_text(message, error_code="", domain_code="", sentence=True, command_id="") -> str:
    """*message* (a facade result's message, maybe with a status in front) in the user's words.

    The operation id, recompute state lists, bug numbers, kernel class names and API parameter names
    are removed or put in words; a Python error is replaced by the INTERNAL_FAILURE wording. When the
    message says nothing usable, the wording of *domain_code* or *error_code* stands in. The full
    message stays in the Report view and the result's details. ``sentence=False``: the first letter is
    left as it is (the text follows an ``Operation:`` prefix).
    """
    text = str(message or "").replace("[FoamCAD]", "").strip()
    while True:
        stripped = _LEAD_STATUS.sub("", text, count=1)
        stripped = _BATCH_LEAD.sub("", stripped, count=1)
        stripped = _LEAD_ID.sub("", stripped, count=1)
        if stripped == text:
            break
        text = stripped
    if _PYTHON_ERROR.search(text):
        wording, step = MESSAGES.get(error_code) or MESSAGES["INTERNAL_FAILURE"]
        return f"{wording}. {step}"
    text = element_text(_STATE_LIST.sub("", text))
    text = _EXC_TYPE.sub("", text)  # BUG-4230
    text = _KERNEL_WORDS.sub("the geometry kernel could not build it", text)
    text = _OCC_TEXT.sub("the geometry kernel could not build it", text)  # BUG-4171
    text = re.sub(r"(the geometry kernel could not build it)(?:\s*(?:[:;,-]+|--)\s*\1)+", r"\1", text)
    text = _BUG_REF.sub("", text)
    text = _PREVIEW_DOC.sub("", text)
    text = _PREVIEW_PREFIX.sub("", text)
    text = _FACE_N.sub("a face of the body", text)
    text = _API_ASIDE.sub("", text)
    text = _PASS_PARAM.sub(_param, text)
    text = _BARE_PARAM.sub(lambda m: m.group(1).replace("_", " "), text)
    text = re.sub(r"\btool_face\b", "tool face", text)
    text = _LABEL_NAME.sub(lambda m: _LABEL_WORDS[m.group(1)], text)  # M7 D-B042-2
    text = _SEAMS_ASIDE.sub("(Seams, Auto seams)", text)
    text = _OP_ID.sub(lambda m: humanize(m.group(0)), text)
    # names of their own, so that the catalogue has the two sentences by themselves too (F-2-12)
    kept_note = "The previous revision is preserved."
    unchanged_note = "The model is unchanged."
    text = text.replace(kept_note, unchanged_note)
    text = _RECOMPUTE.sub(_recompute_text, text, count=1)  # BUG-4171
    text = _NAME_RUN.sub(_name_run, text)  # BUG-4171
    text = tool_text(text, command_id)  # BUG-4171
    text = _ARTICLE.sub(r"\1n ", text)  # BUG-4293
    text = _tidy(text, sentence)
    if not text:
        wording, step = MESSAGES.get(domain_code) or MESSAGES.get(error_code) or ("", "")
        return f"{wording}. {step}" if wording else ""
    return text


#: PLAN-027 A2 (BUG-3794): blend operations, and the kernel's words for a blend it could not build.
_BLEND_OPS = ("CAD.FILLET", "CAD.CHAMFER", "DIRECT.PULL.EDGE_ROUND")
_BLEND_FAILED = re.compile(r"command not done|failed to recompute|StdFail_NotDone|BRep_API|kernel could not build"
                           r"|no solid was produced|degenerate", re.I)
#: BUG-3833: `_blend_diagnosis`'s note for edges whose faces meet tangentially.
_BLEND_TANGENT = re.compile(r"Edge\d+(?:, Edge\d+)*: its two faces already meet smoothly \(tangent\).*?"
                            r"leave (?:it|them) out\."
                            # BUG-4168: an open edge of a surface body (one face) has no corner at any size
                            r"|Edge\d+(?:, Edge\d+)*: only one face meets (?:it|them).*?pick edges where two faces meet\.")
#: BUG-1462 (BUG-4163): `_blend_diagnosis`'s notes naming the edges that fail, and the size that works.
_BLEND_EDGES = re.compile(r"(?:These edges fail even on their own at|Every edge blends on its own).*Edge\d.*", re.S)


#: BUG-5051: the rolling ball's refusal of a radius too small for the edges, with the radius that works.
_BLEND_BALL_SMALL = re.compile(r"a ball of radius \S+ mm is too small for these loops.*?use a radius of at least \S+ mm",
                               re.S)


def blend_text(command_id, message) -> str:
    """BUG-3794: a fillet, chamfer or edge round the kernel could not build ("BRep_API: command not done",
    "failed to recompute") said as what it nearly always is, a size too large for the edges; else "".
    BUG-1462: the diagnosis naming the failing edges stays, in place of the general advice."""
    command_id = str(command_id or "")
    if not command_id.startswith(_BLEND_OPS) or not _BLEND_FAILED.search(str(message or "")):
        return ""
    tangent = _BLEND_TANGENT.search(str(message))
    if tangent:  # BUG-3833: the diagnosis found the real cause, a smooth edge; "too large" sent the user elsewhere
        return ("The " + ("chamfer" if "CHAMFER" in command_id else "round") + " could not be built: "
                + tangent.group(0))
    ball = _BLEND_BALL_SMALL.search(str(message))
    if ball:  # BUG-5051: "too large, reduce the size" sent the user the wrong way
        return "The round could not be built: " + _tidy(ball.group(0) + ".", sentence=False)
    edges = _BLEND_EDGES.search(str(message))
    if "CHAMFER" in command_id:
        return ("The chamfer could not be built: the size is probably too large for the selected edges and "
                "their faces. " + (_tidy(edges.group(0)) if edges else "Try a smaller size."))
    return ("The round could not be built: the radius is probably too large for the selected edges and their "
            "faces. " + (_tidy(edges.group(0)) if edges else "Try a smaller radius."))


def result_user_text(result) -> str:
    """``user_text`` of a result: its message, error code and failure_detail domain code."""
    blend = blend_text(getattr(result, "command_id", ""), getattr(result, "message", ""))
    if blend:
        return blend
    domain = ""
    for artifact in getattr(result, "artifacts", ()) or ():
        payload = getattr(artifact, "payload", None)
        if getattr(artifact, "kind", None) == "failure_detail" and isinstance(payload, dict):
            domain = str(payload.get("domain_code") or "")
    return user_text(getattr(result, "message", ""), getattr(result, "error_code", ""), domain,
                     command_id=getattr(result, "command_id", "") or "")
