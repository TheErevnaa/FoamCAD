# SPDX-License-Identifier: LGPL-2.1-or-later
"""Face focus (PLAN-016 §4.6): show only chosen faces, ghost or hide the rest.

Focus is *display-only session state* (Q14a): it never touches the model, makes
no undo step and is never written to the file.  Entering focus snapshots each
affected part's per-face look, then applies a mode to every face that is not in
the focus set; leaving restores the snapshot exactly (§4.6.4).

`FocusState` is plain Python and takes a *backend* that knows how to read and
change a part's look, so the state machine is unit-tested without FoamCAD.
`ViewBackend` is the real one (view-provider ``ShapeAppearance``).

Module API (the CK-focus interface other commands use)::

    active()                       -> bool
    is_ghosted(doc, obj, sub)      -> bool   # sub like "Face3"; pass-through picking
    add(doc, obj, sub)             -> bool   # Shift+click while focused
    remove(doc, obj, sub)          -> bool   # Ctrl+click while focused
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr, trn  # type: ignore[no-redef]

MODES = ("hidden", "wireframe", "transparent")   # "transparent" needs the SoBrepFaceSet two-pass fix (BUG-1291)
GHOST_TRANSPARENCY = 0.85
DEFAULT_MODE = "hidden"
SCOPE_ALL = "all"                     # F2: every visible part
SCOPE_PART = "part"                   # F4: only the parts that hold a focused face


def occurrence_refusal(name, type_id, source="") -> str:
    """Why the faces of *name* cannot be focused, or "" when they can (BUG-4623).

    An App::Link occurrence draws its source's scene nodes, which the source and every other occurrence share (one
    LinkInfo snapshot per source); the face set sits in the source's own flat group, reached there from two display
    modes. Swapping it for a private copy (BUG-1300) replaced the same child twice in that group, and Coin's release
    build wrote outside the child list: heap corruption, FoamCAD crashed later. Occurrences are never touched.
    """
    if type_id not in ("App::Link", "App::LinkElement"):
        return ""
    of = tr(" of {source}").format(source=source) if source else ""
    return tr("{name} is an occurrence{of}: its faces are drawn by the source, shared with every occurrence, so they "
              "cannot be focused on it. Focus on the source, or make {name} an independent copy first").format(
                  name=name, of=of)


def face_number(sub) -> int:
    """1-based face number of a sub-element name, 0 if it is not a face."""
    sub = str(sub or "")
    if sub.startswith("Face") and sub[4:].isdigit():
        return int(sub[4:])
    return 0


class FocusState:
    """The set of focused faces and the snapshots needed to leave focus."""

    def __init__(self, backend, notify=None):
        self._backend = backend
        self._notify = notify or (lambda text: None)
        self.reset()

    def reset(self):
        unwatch = getattr(self._backend, "unwatch", None)
        if unwatch is not None:
            unwatch()
        self.mode = DEFAULT_MODE
        self.scope = SCOPE_ALL
        self.doc = None
        self.faces = {}          # object name -> set of focused face numbers
        self._snaps = {}         # object name -> (snapshot, topology signature)
        self._listeners = []

    # ------------------------------------------------------------- queries
    def active(self) -> bool:
        return self.doc is not None

    def counts(self):
        """(focused faces, parts holding them)."""
        parts = [n for n, f in self.faces.items() if f]
        return sum(len(self.faces[n]) for n in parts), len(parts)

    def summary(self) -> str:
        faces, parts = self.counts()
        return tr("Focus: {faces} on {parts}").format(faces=trn("%d face", "%d faces", faces) % faces,
                                                      parts=trn("%d part", "%d parts", parts) % parts)

    def is_ghosted(self, doc, obj, sub) -> bool:
        number = face_number(sub)
        if not self.active() or not number or doc != self.doc or obj not in self._snaps:
            return False
        return number not in self.faces.get(obj, ())

    def on_change(self, callback):
        self._listeners.append(callback)

    def _changed(self):
        for callback in list(self._listeners):
            callback(self)

    # ------------------------------------------------------------ mutation
    def start(self, doc, picks, mode=DEFAULT_MODE, scope=SCOPE_ALL):
        """Enter focus on *picks* ``[(object, face_number), ...]``.

        Returns ``(ok, message)``; on refusal nothing changed.
        """
        if mode not in MODES:
            return False, "unknown focus mode %r" % (mode,)
        ok, reason = self._backend.supports(mode)
        if not ok:
            return False, reason
        wanted = {}
        for obj, number in picks:
            if int(number) >= 1:
                wanted.setdefault(obj, set()).add(int(number))
        if not wanted:
            return False, "Pick one or more faces first"
        for obj in wanted:
            reason = self._refusal(doc, obj)
            if reason:
                return False, reason
        if self.active():
            self.exit_focus(quiet=True)
        self.doc, self.mode, self.scope = doc, mode, scope
        parts = list(self._backend.visible_parts(doc)) if scope == SCOPE_ALL else []
        for obj in wanted:
            if obj not in parts:
                parts.append(obj)
        for obj in parts:
            self.faces.setdefault(obj, set()).update(wanted.get(obj, ()))
            self._snaps[obj] = (self._backend.snapshot(doc, obj), self._backend.signature(doc, obj))
        for obj in self._snaps:
            self._apply(obj)
        watch = getattr(self._backend, "watch", None)
        if watch is not None:
            watch(self.mesh_rebuilt)
        self._changed()
        return True, self.summary()

    def add(self, doc, obj, sub) -> bool:
        number = face_number(sub)
        if not self.active() or not number or doc != self.doc:
            return False
        reason = self._refusal(doc, obj)
        if reason:
            self._notify("[FoamCAD] Focus: " + reason)
            return False
        if obj not in self._snaps:
            self._snaps[obj] = (self._backend.snapshot(doc, obj), self._backend.signature(doc, obj))
        self.faces.setdefault(obj, set()).add(number)
        self._apply(obj)
        self._changed()
        return True

    def remove(self, doc, obj, sub) -> bool:
        number = face_number(sub)
        if not self.active() or not number or doc != self.doc or number not in self.faces.get(obj, ()):
            return False
        self.faces[obj].discard(number)
        if not self.counts()[0]:
            self.exit_focus()
            return True
        if self.scope == SCOPE_PART and not self.faces[obj]:
            self._release(obj)
        else:
            self._apply(obj)
        self._changed()
        return True

    def exit_focus(self, quiet=False) -> bool:
        """Restore every snapshot (Esc, "Exit focus", Show all)."""
        if not self.active():
            return False
        for obj in list(self._snaps):
            self._release(obj)
        self.reset_keep_listeners()
        if not quiet:
            self._changed()
        return True

    def reset_keep_listeners(self):
        listeners = self._listeners
        self.reset()
        self._listeners = listeners

    def revalidate(self, doc, obj) -> bool:
        """Call after *obj* recomputed: a part whose topology changed leaves focus."""
        if not self.active() or doc != self.doc or obj not in self._snaps:
            return False
        if self._backend.signature(doc, obj) == self._snaps[obj][1]:
            return False
        self._release(obj, topology_changed=True)
        self._notify("[FoamCAD] Focus: %s changed shape and left focus" % obj)
        if not self.counts()[0]:
            self.exit_focus(quiet=True)  # F-10-18: the other bodies come back too
        self._changed()
        return True

    def mesh_rebuilt(self, doc, obj) -> bool:
        """The view provider swapped in a new mesh for *obj* (PLAN-019 P4): its nodes are pristine again.

        The ghosting went with the old mesh, so take the new mesh as the thing to restore and ghost it again. A part
        whose topology changed is left to `revalidate`.
        """
        if not self.active() or doc != self.doc or obj not in self._snaps:
            return False
        fresh = getattr(self._backend, "rebuilt_snapshot", lambda *_a: None)(doc, obj)
        if fresh is None or self._backend.signature(doc, obj) != self._snaps[obj][1]:
            return False
        self._snaps[obj] = (fresh, self._snaps[obj][1])
        self._apply(obj)
        return True

    def forget(self, doc, obj):
        """A focused part was deleted: drop it; with the last one the other bodies come back (F-10-18)."""
        if self.active() and doc == self.doc and obj in self._snaps:
            self._snaps.pop(obj)
            self.faces.pop(obj, None)
            if not self.counts()[0]:
                self.exit_focus(quiet=True)
            self._changed()

    def prepare_save(self):
        """Put the real look back so the file holds no ghosting; `finish_save` re-applies."""
        if not self.active():
            return False
        for obj, (snap, _sig) in self._snaps.items():
            self._backend.restore(self.doc, obj, snap)
        return True

    def finish_save(self):
        if self.active():
            for obj in self._snaps:
                self._apply(obj)

    # ------------------------------------------------------------ internals
    def _refusal(self, doc, obj) -> str:
        refusal = getattr(self._backend, "refusal", None)
        return refusal(doc, obj) if refusal is not None else ""

    def _apply(self, obj):
        self._backend.apply(self.doc, obj, self.mode, set(self.faces.get(obj, ())), self._snaps[obj][0])

    def _release(self, obj, topology_changed=False):
        snap, _sig = self._snaps.pop(obj, (None, None))
        self.faces.pop(obj, None)
        if snap is not None:
            self._backend.restore(self.doc, obj, snap, topology_changed=topology_changed)


# --------------------------------------------------------------- real backend
class ViewBackend:  # pragma: no cover - needs a live GUI document
    """Takes ghosted faces out of the object's scene graph (display only, never saved).

    Gate G-FT failed (a face's transparency cannot be set on its own in this
    build), so there is no Transparent mode.  Gate G-FH passed: dropping a face's
    triangles from ``SoBrepFaceSet`` hides it exactly and makes it unpickable, so
    a click goes through to what lies behind (F6 / Q13a).  *hidden* also drops
    the edges that bound only ghosted faces; *wireframe* keeps every edge.
    """

    def supports(self, mode):
        return (mode in MODES, "unknown focus mode %r" % (mode,))

    def _object(self, doc, name):
        import FoamApp  # noqa: PLC0415

        d = FoamApp.getDocument(doc) if isinstance(doc, str) else doc
        return d.getObject(name) if d is not None else None

    @staticmethod
    def shape_of(obj):
        """The B-Rep a part shows: its own Shape, or for an App::Link (BUG-1300) the linked object's."""
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            try:
                linked = obj.getLinkedObject(True)
            except Exception:  # noqa: BLE001 - not a link
                linked = None
            if linked is not None and linked is not obj:
                shape = getattr(linked, "Shape", None)
        return shape

    @staticmethod
    def is_link(obj):
        # BUG-2602: by type alone; a link answers .Shape with the linked object's shape, so a test on its shape
        # took every link for a plain part and ghosted the shared nodes of the source (and of every occurrence)
        return getattr(obj, "TypeId", "") in ("App::Link", "App::LinkElement")

    def refusal(self, doc, name) -> str:
        obj = self._object(doc, name)
        if obj is None or not self.is_link(obj):
            return ""
        try:
            source = obj.getLinkedObject(True)
        except Exception:  # noqa: BLE001 - a broken link
            source = None
        label = getattr(source, "Label", "") if source is not None and source is not obj else ""
        return occurrence_refusal(getattr(obj, "Label", name), obj.TypeId, label)

    def _nodes(self, doc, name, type_name):
        """The scene nodes of *type_name* that draw *name*; none for a link (BUG-4623: its nodes are shared)."""
        from . import face_hide  # noqa: PLC0415

        obj = self._object(doc, name)
        if self.is_link(obj):
            return []
        return face_hide._nodes(obj.ViewObject, type_name)

    def visible_parts(self, doc):
        import FoamApp  # noqa: PLC0415

        d = FoamApp.getDocument(doc) if isinstance(doc, str) else doc
        out = []
        for obj in d.Objects:
            view = getattr(obj, "ViewObject", None)
            shape = self.shape_of(obj)
            if view is None or shape is None or shape.isNull() or not shape.countElement("Face") or self.is_link(obj):
                continue  # BUG-4623: an occurrence is left as drawn
            if getattr(view, "Visibility", False) and getattr(view, "RootNode", None) is not None:
                out.append(obj.Name)
        return out

    def signature(self, doc, name):
        shape = self.shape_of(self._object(doc, name))
        if shape is None or shape.isNull():
            return None
        # BUG-2582: the element counts, not len(Faces) + Area: Area integrated every face (1.9 s on the 2172-face
        # pavilion) on the GUI thread at each focus start; countElement builds no element cache either.
        return tuple(shape.countElement(kind) for kind in ("Face", "Edge", "Vertex"))

    def _node_snapshot(self, doc, name):
        from . import face_hide  # noqa: PLC0415

        vobj = self._object(doc, name).ViewObject
        return {"faces": [(face_hide._field(n, "coordIndex"), face_hide._field(n, "partIndex"))
                          for n in self._nodes(doc, name, "SoBrepFaceSet")],
                "edges": [face_hide._field(n, "coordIndex") for n in self._nodes(doc, name, "SoBrepEdgeSet")]}

    def snapshot(self, doc, name):
        snap = self._node_snapshot(doc, name)
        appearance = getattr(self._object(doc, name).ViewObject, "ShapeAppearance", None)
        if appearance is not None:  # the per-face look the transparent mode puts back
            snap["appearance"] = list(appearance)
        return snap

    def watch(self, callback):
        from . import face_hide  # noqa: PLC0415

        face_hide.watch_mesh("face_focus", callback)

    def unwatch(self):
        from . import face_hide  # noqa: PLC0415

        face_hide.unwatch_mesh("face_focus")

    def rebuilt_snapshot(self, doc, name):
        """The nodes' pristine state after a mesh swap; None while stale or while they still hold our own edit."""
        from . import face_hide  # noqa: PLC0415

        obj = self._object(doc, name)
        if obj is None or getattr(obj, "ViewObject", None) is None or face_hide.mesh_stale(obj.ViewObject):
            return None
        current = self._node_snapshot(doc, name)
        if current == getattr(self, "_written", {}).get((str(doc), name)):
            return None
        previous = getattr(self, "_taken", {}).get((str(doc), name), {})
        if "appearance" in previous:
            current["appearance"] = previous["appearance"]
        return current

    def apply(self, doc, name, mode, focus, snap):
        from . import face_hide  # noqa: PLC0415
        from foamcad.cad import face_visibility as hidden  # noqa: PLC0415

        obj = self._object(doc, name)
        vobj = obj.ViewObject
        if face_hide.mesh_stale(vobj):
            return  # the swap would overwrite this; `mesh_rebuilt` ghosts the new mesh
        shape = self.shape_of(obj)
        count = shape.countElement("Face")  # BUG-2582: no Faces list
        ghost = set(range(1, count + 1)) - set(focus)
        if not hasattr(self, "_taken"):
            self._taken = {}
        self._taken[(str(doc), name)] = snap
        if mode == "transparent":
            self._apply_transparent(obj, snap, count, focus)
            return
        face_sets = self._nodes(doc, name, "SoBrepFaceSet")
        edge_sets = self._nodes(doc, name, "SoBrepEdgeSet")
        for node, (coord, part) in zip(face_sets, snap["faces"]):
            if len(part) != count:
                continue  # not this object's per-face geometry
            edited = hidden.drop_faces(coord, part, ghost)
            face_hide._put(node, "coordIndex", edited[0])
            face_hide._put(node, "partIndex", edited[1])
        edges = hidden.hidden_only_edges(shape, ghost) if mode == "hidden" else []
        for node, coord in zip(edge_sets, snap["edges"]):
            face_hide._put(node, "coordIndex", hidden.drop_edges(coord, set(edges)) if edges else coord)
        if not hasattr(self, "_written"):
            self._written = {}
        self._written[(str(doc), name)] = self._node_snapshot(doc, name)

    @staticmethod
    def _set_look(obj, looks):
        """Set the per-face look without leaving the document touched (BUG-1303: focus is display only)."""
        touched = "Touched" in getattr(obj, "State", ())
        gui = ViewBackend._gui_document(obj)
        modified = getattr(gui, "Modified", True)
        obj.ViewObject.ShapeAppearance = looks
        if not touched and "Touched" in getattr(obj, "State", ()):
            obj.purgeTouched()
        if not modified and getattr(gui, "Modified", False):  # D-B069-3 / D-B068-5: nor marked as changed
            gui.Modified = False

    @staticmethod
    def _gui_document(obj):
        try:
            import FoamGui  # noqa: PLC0415

            return FoamGui.getDocument(obj.Document.Name)
        except Exception:  # noqa: BLE001 - no GUI document
            return None

    @staticmethod
    def _apply_transparent(obj, snap, count, focus):
        """Draw every non-focused face see-through (display only; `restore` puts the saved look back)."""
        import FoamApp  # noqa: PLC0415

        base = snap.get("appearance") or []
        if not base:
            return
        looks = []
        for number in range(1, count + 1):
            m = base[min(number - 1, len(base) - 1)]
            if number in focus:
                looks.append(m)
                continue
            looks.append(FoamApp.Material(DiffuseColor=m.DiffuseColor, AmbientColor=m.AmbientColor,
                                          SpecularColor=m.SpecularColor, EmissiveColor=m.EmissiveColor,
                                          Shininess=m.Shininess, Transparency=GHOST_TRANSPARENCY))
        ViewBackend._set_look(obj, looks)

    def restore(self, doc, name, snap, topology_changed=False):
        if topology_changed:
            return  # the view provider rebuilt its nodes; the saved indices are stale
        from . import face_hide  # noqa: PLC0415

        obj = self._object(doc, name)
        if obj is None or getattr(obj, "ViewObject", None) is None:
            return
        vobj = obj.ViewObject
        if snap.get("appearance"):
            self._set_look(obj, snap["appearance"])
        if self.is_link(obj):
            return  # BUG-4623: a link's nodes are never edited
        for node, (coord, part) in zip(self._nodes(doc, name, "SoBrepFaceSet"), snap["faces"]):
            face_hide._put(node, "coordIndex", coord)
            face_hide._put(node, "partIndex", part)
        for node, coord in zip(self._nodes(doc, name, "SoBrepEdgeSet"), snap["edges"]):
            face_hide._put(node, "coordIndex", coord)


# ------------------------------------------------------------------ module API
def _say(text):  # pragma: no cover - GUI
    try:
        import FoamApp  # noqa: PLC0415

        FoamApp.Console.PrintMessage(text + "\n")
    except Exception:  # noqa: BLE001
        pass


_STATE = FocusState(ViewBackend(), notify=_say)


def state() -> FocusState:
    return _STATE


def active() -> bool:
    return _STATE.active()


def is_ghosted(doc, obj, sub) -> bool:
    return _STATE.is_ghosted(_doc_name(doc), obj, sub)


def add(doc, obj, sub) -> bool:
    return _STATE.add(_doc_name(doc), obj, sub)


def remove(doc, obj, sub) -> bool:
    return _STATE.remove(_doc_name(doc), obj, sub)


def _doc_name(doc):
    return getattr(doc, "Name", doc)
