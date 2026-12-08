# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4617 / BUG-4618: Hide faces on an App::Link occurrence.

BUG-4617: an App::Link answers a read, and takes a write, of a property it lacks with its source's
(LinkBaseExtension::extensionGetPropertyByName), so with Source.Face1 hidden, hiding Occurrence1.Face6 read the
source's mask and wrote [1, 6] onto the source: every occurrence changed.
BUG-4618: an occurrence draws its source's scene nodes, shared with every other occurrence, so taking Face6 out
of Occurrence1's face set took it out of all of them.
Hidden faces are now read and written on the object's own property only; an occurrence's faces are not offered
for hiding (viewport menu), the facade refuses them with what to do instead, and the view never edits a link's
shared nodes.
"""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

from test_assembly_operations import FolderDoc, context  # noqa: E402

from foamcad.cad import face_visibility as fv  # noqa: E402
from foamcad.cad.assembly_operations import set_face_visibility  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from viewport_menu import Pick, hide_targets  # noqa: E402


class _Body:
    def __init__(self, name, hidden=()):
        self.Name, self.Label, self.TypeId = name, name, "Part::Feature"
        self.Shape = types.SimpleNamespace(Faces=[object()] * 6, Edges=[], Vertexes=[])
        self.PropertiesList, self.Group = ["Shape", "Label"], []
        if hidden:
            self.addProperty("App::PropertyIntegerList", fv.HIDDEN_FACES_PROPERTY)
            self.addProperty("App::PropertyString", fv.TOPOLOGY_PROPERTY)
            setattr(self, fv.HIDDEN_FACES_PROPERTY, list(hidden))
            setattr(self, fv.TOPOLOGY_PROPERTY, fv.topology_signature(self.Shape))

    def isDerivedFrom(self, kind):
        return kind == self.TypeId

    def addProperty(self, _type, name, *_args):
        self.PropertiesList.append(name)


class _Link(_Body):
    """Reads and writes of a property it does not hold go to its source, as App::Link does."""

    def __init__(self, name, source):
        object.__setattr__(self, "_source", source)
        super().__init__(name)
        self.TypeId = "App::Link"

    def getLinkedObject(self, _recursive=True):
        return self._source

    def __getattr__(self, name):
        if name.startswith("FoamCAD"):
            return getattr(self._source, name)
        raise AttributeError(name)

    def __setattr__(self, name, value):
        if name.startswith("FoamCAD") and name not in self.PropertiesList:
            setattr(self._source, name, value)
        else:
            object.__setattr__(self, name, value)


def _doc(*objects):
    doc = FolderDoc()
    doc.Objects.extend(objects)
    return doc


def _faces(doc, name, faces, visible):
    targets = [{"object": name, "faces": faces}] if faces else [{"object": name}]
    ctx = context(doc, "CAD.VISIBILITY.FACES", targets=targets, visible=visible)
    set_face_visibility(ctx)
    return ctx


class StoredMask(unittest.TestCase):
    def test_a_link_does_not_report_its_sources_hidden_faces(self):
        source = _Body("Source", hidden=[1])
        self.assertEqual(fv.hidden_faces(_Link("Occurrence1", source)), [])
        self.assertEqual(fv.hidden_faces(source), [1])

    def test_hiding_faces_of_an_occurrence_is_refused_and_leaves_the_source(self):
        source = _Body("Source", hidden=[1])
        occurrence = _Link("Occurrence1", source)
        with self.assertRaises(GeometryError) as caught:
            _faces(_doc(source, occurrence, _Link("Occurrence2", source)), "Occurrence1", [6], False)
        self.assertIn("Source", str(caught.exception))
        self.assertEqual(fv.hidden_faces(source), [1])

    def test_show_on_an_occurrence_does_not_clear_the_source(self):
        source = _Body("Source", hidden=[1])
        _faces(_doc(source, _Link("Occurrence1", source)), "Occurrence1", None, True)
        self.assertEqual(fv.hidden_faces(source), [1])

    def test_a_body_still_hides_its_faces(self):
        box = _Body("Box")
        _faces(_doc(box), "Box", [6], False)
        self.assertEqual(fv.hidden_faces(box), [6])


class MenuAndView(unittest.TestCase):
    def test_no_hide_faces_target_for_an_occurrence(self):
        picks = [Pick("Doc", "Occurrence1", "Face6", "App::Link", "Occurrence1", True),
                 Pick("Doc", "Box", "Face2", "Part::Feature", "Box", False)]
        self.assertEqual(hide_targets(picks), [{"object": "Box", "faces": [2]}])

    def test_the_view_never_edits_a_links_nodes(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "face_hide.py").read_text(encoding="utf-8")
        apply = source[source.index("    def apply(self, obj)"):source.index("    def _face_set(")]
        guard = apply.index("in _LINK_TYPES")
        self.assertLess(guard, apply.index('_nodes(vobj, "SoBrepFaceSet")'))
        self.assertIn('_LINK_TYPES = ("App::Link", "App::LinkElement")', source)


if __name__ == "__main__":
    unittest.main()
