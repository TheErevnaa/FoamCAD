// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2002 Juergen Riegel <juergen.riegel@web.de>             *
 *                                                                         *
 *   This file is part of the FreeCAD CAx development system.              *
 *                                                                         *
 *   This program is free software; you can redistribute it and/or modify  *
 *   it under the terms of the GNU Lesser General Public License (LGPL)    *
 *   as published by the Free Software Foundation; either version 2 of     *
 *   the License, or (at your option) any later version.                   *
 *   for detail see the LICENCE text file.                                 *
 *                                                                         *
 *   FreeCAD is distributed in the hope that it will be useful,            *
 *   but WITHOUT ANY WARRANTY; without even the implied warranty of        *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the         *
 *   GNU Lesser General Public License for more details.                   *
 *                                                                         *
 *   You should have received a copy of the GNU Library General Public     *
 *   License along with FreeCAD; if not, write to the Free Software        *
 *   Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  *
 *   USA                                                                   *
 *                                                                         *
 ***************************************************************************/

#include <Base/Console.h>
#include <Base/Exception.h>
#include <Base/Interpreter.h>
#include <Base/PyObjectBase.h>
#include <Base/ServiceProvider.h>

#include <Gui/Application.h>
#include <Gui/BitmapFactory.h>
#include <Gui/Dialogs/DlgPreferencesImp.h>
#include <Gui/WidgetFactory.h>
#include <Gui/Language/Translator.h>
#include <Gui/ProgressBar.h>

#include <algorithm>
#include <chrono>
#include <limits>
#include <memory>
#include <optional>
#include <thread>

#include <BRepAdaptor_Surface.hxx>
#include <BRepBndLib.hxx>
#include <BRepLProp_SLProps.hxx>
#include <BRep_Tool.hxx>
#include <Bnd_Box.hxx>
#include <BndLib_AddSurface.hxx>
#include <GeomAbs_SurfaceType.hxx>
#include <Precision.hxx>
#include <Standard_Failure.hxx>
#include <TopExp.hxx>
#include <TopExp_Explorer.hxx>
#include <TopTools_IndexedMapOfShape.hxx>
#include <TopoDS.hxx>

#include <Mod/Part/App/DisplayMesh.h>
#include <Mod/Part/App/Tools.h>
#include <Mod/Part/App/TopoShapePy.h>
#include <Mod/Part/App/OCCTProgressIndicator.h>
#include <Mod/Part/App/PreviewExtension.h>

#include "AttacherTexts.h"
#include "DisplayApplyQueue.h"
#include "PropertyEnumAttacherItem.h"
#include "DlgSettings3DViewPartImp.h"
#include "DlgSettingsGeneral.h"
#include "DlgSettingsObjectColor.h"
#include "PreviewUpdateScheduler.h"
#include "SoBrepEdgeSet.h"
#include "SoBrepFaceSet.h"
#include "SoBrepPointSet.h"
#include "SoFCShapeObject.h"
#include "ViewProvider.h"
#include "ViewProvider2DObject.h"
#include "ViewProviderAttachExtension.h"
#include "ViewProviderDatum.h"
#include "ViewProviderGridExtension.h"
#include "ViewProviderBoolean.h"
#include "ViewProviderBox.h"
#include "ViewProviderCircleParametric.h"
#include "ViewProviderCompound.h"
#include "ViewProviderConeParametric.h"
#include "ViewProviderCurveNet.h"
#include "ViewProviderCylinderParametric.h"
#include "ViewProviderEllipseParametric.h"
#include "ViewProviderExt.h"
#include "ViewProviderExtrusion.h"
#include "ViewProviderScale.h"
#include "ViewProviderHelixParametric.h"
#include "ViewProviderPrimitive.h"
#include "ViewProviderPython.h"
#include "ViewProviderImport.h"
#include "ViewProviderLineParametric.h"
#include "ViewProviderMirror.h"
#include "ViewProviderPlaneParametric.h"
#include "ViewProviderPointParametric.h"
#include "ViewProviderPreviewExtension.h"
#include "ViewProviderPrism.h"
#include "ViewProviderProjectOnSurface.h"
#include "ViewProviderRegularPolygon.h"
#include "ViewProviderRuledSurface.h"
#include "ViewProviderSphereParametric.h"
#include "ViewProviderSpline.h"
#include "ViewProviderTorusParametric.h"
#include "Workbench.h"
#include "WorkbenchManipulator.h"


// use a different name to CreateCommand()
void CreatePartCommands();
void CreateSimplePartCommands();
void CreateParamPartCommands();
void CreatePartSelectCommands();

void loadPartResource()
{
    // add resources and reloads the translators
    Q_INIT_RESOURCE(Part);
    Q_INIT_RESOURCE(Part_translation);
    Gui::Translator::instance()->refresh();
}

namespace PartGui
{
class Module: public Py::ExtensionModule<Module>
{
public:
    Module()
        : Py::ExtensionModule<Module>("PartGui")
    {
        add_varargs_method(
            "displayStats",
            &Module::displayStats,
            "displayStats(reset=False) -> dict of the asynchronous display queue (PLAN-019 P4)"
        );
        add_varargs_method(
            "whenDisplayIdle",
            &Module::whenDisplayIdle,
            "whenDisplayIdle(callable) -- call it (GUI thread, never blocking) once no display mesh is pending"
        );
        add_varargs_method(
            "setFaceArrays",
            &Module::setFaceArrays,
            "setFaceArrays(on) -> bool, the previous setting: draw plain faces as vertex arrays (BUG-2226/4471, on by "
            "default); False restores the per-corner draw, for comparing the two pictures"
        );
        add_varargs_method(
            "faceFrames",
            &Module::faceFrames,
            "faceFrames(shape, first, last[, budget]) -> (count, rows): for faces first..last (1-based, the FaceN "
            "order) a row ((x, y, z), (nx, ny, nz), (xmin, ymin, zmin, xmax, ymax, zmax) or None) at the middle of the "
            "face's parameter range, as Face.valueAt/normalAt/BoundBox give it, or None where the normal is undefined "
            "(BUG-2243: the frame warmer reads big shapes in short calls, with no Python object per face). With a "
            "budget in ms the rows are ((x, y, z), (nx, ny, nz)) (faceBoxes gives the boxes) and the call stops early: "
            "at the budget, and before a face of 256+ edges unless that face comes first; count is -1 until the face "
            "map is complete (it is built across calls)"
        );
        add_varargs_method(
            "faceBoxes",
            &Module::faceBoxes,
            "faceBoxes(shape, first, last, budget) -> (count, boxes): the Face.BoundBox of faces first..last as "
            "(xmin, ymin, zmin, xmax, ymax, zmax), or None when void or unreadable, stopping early as faceFrames does"
        );
        add_varargs_method(
            "vertexPoints",
            &Module::vertexPoints,
            "vertexPoints(shape, first, last[, budget]) -> (count, [(x, y, z), ...]) of vertices first..last (the "
            "VertexN order); with a budget in ms the vertex map is built across calls, the points returned are those "
            "mapped so far and count is -1 until it is complete"
        );
        initialize("This module is the PartGui module.");  // register with Python
    }

private:
    // PLAN-019 P4: used by the gates (Test/async_display_gui_check.py) and by capture code
    Py::Object displayStats(const Py::Tuple& args)
    {
        PyObject* reset = nullptr;
        if (!PyArg_ParseTuple(args.ptr(), "|O", &reset)) {
            throw Py::Exception();
        }
        DisplayApplyQueue& queue = DisplayApplyQueue::instance();
        const DisplayStats s = queue.stats();
        const Part::DisplayMeshCache::Stats cache = Part::DisplayMeshCache::instance().stats();
        const auto number = [](unsigned long long v) { return Py::Long(static_cast<long>(v)); };
        Py::Dict d;
        d.setItem("pending", number(s.building + s.queued));
        // FoamCAD (BUG-4500): built jobs still adopting their triangulations; "pending" leaves them out, so
        // background work keyed on it ran inside the adopt steps at the end of a cold show
        d.setItem("adopting", number(queue.pending() - s.building - s.queued));
        d.setItem("building", number(s.building));
        d.setItem("queued", number(s.queued));
        d.setItem("builds", number(s.builds));
        d.setItem("applied", number(s.applied));
        d.setItem("dropped", number(s.dropped));
        d.setItem("failed", number(s.failed));
        d.setItem("cancels", number(s.cancels));
        d.setItem("hits", number(s.cacheHits));
        d.setItem("misses", number(cache.misses));
        d.setItem("cache_entries", number(cache.entries));
        d.setItem("cache_bytes", number(cache.bytes));
        d.setItem("last_apply_ms", Py::Float(s.lastApplyMs));
        d.setItem("max_apply_ms", Py::Float(s.maxApplyMs));
        d.setItem("max_slice_ms", Py::Float(s.maxSliceMs));
        d.setItem("last_cancel_latency_ms", Py::Float(s.lastCancelLatencyMs));
        Py::Dict stages;
        stages.setItem("copy_ms", Py::Float(s.lastBuild.copyMs));
        stages.setItem("bounds_ms", Py::Float(s.lastBuild.boundsMs));
        stages.setItem("mesh_ms", Py::Float(s.lastBuild.meshMs));
        stages.setItem("fill_ms", Py::Float(s.lastBuild.fillMs));
        d.setItem("stages_ms", stages);
        Py::List applyStages;
        for (double v : s.applyStageMaxMs) {
            applyStages.append(Py::Float(v));
        }
        d.setItem("apply_stages_max_ms", applyStages);
        d.setItem("max_adopt_step_ms", Py::Float(s.maxAdoptStepMs));
        d.setItem("max_adopt_face_ms", Py::Float(s.maxAdoptFaceMs));
        d.setItem("adopted", number(s.adopted));
        d.setItem("previews", number(s.previews));  // FoamCAD (BUG-3061)
        d.setItem("previews_applied", number(s.previewsApplied));
        d.setItem("moving_builds", number(s.movingBuilds));  // FoamCAD (BUG-4471)
        d.setItem("moving_applied", number(s.movingApplied));
        d.setItem("moving_draws", number(SoBrepFaceSet::movingDraws()));
        d.setItem("array_draws", number(SoBrepFaceSet::arrayDraws()));  // FoamCAD (BUG-2226/4471)
        Py::List slow;
        for (const auto& step : s.slow) {
            Py::Tuple entry(2);
            entry.setItem(0, Py::String(step.first));
            entry.setItem(1, Py::Float(step.second));
            slow.append(entry);
        }
        d.setItem("slow_steps", slow);
        if (reset && PyObject_IsTrue(reset)) {
            queue.resetMaxima();
        }
        return d;
    }

    // FoamCAD (BUG-2226/4471): Test/async_display_gui_check.py draws the same view both ways and compares the pixels
    Py::Object setFaceArrays(const Py::Tuple& args)
    {
        PyObject* on = nullptr;
        if (!PyArg_ParseTuple(args.ptr(), "O", &on)) {
            throw Py::Exception();
        }
        const bool previous = SoBrepFaceSet::faceArrays();
        SoBrepFaceSet::setFaceArrays(PyObject_IsTrue(on) != 0);
        return Py::Boolean(previous);
    }

    // FoamCAD (BUG-2243): the status-bar frame warmer read a shape through Part's Python API: one call built the
    // face or vertex map of the whole shape (17-80 ms on a 2,353-face shell) and every face became a Python object.
    // These read plain OCCT in short ranges; mapping the faces of that shell again per call takes well under 1 ms.
    static const TopoDS_Shape& pyShape(const Py::Tuple& args, int& first, int& last, double* budget = nullptr)
    {
        PyObject* object = nullptr;
        double ms = -1.0;
        if (!PyArg_ParseTuple(args.ptr(), "O!ii|d", &(Part::TopoShapePy::Type), &object, &first, &last, &ms)) {
            throw Py::Exception();
        }
        if (budget) {
            *budget = ms;
        }
        return static_cast<Part::TopoShapePy*>(object)->getTopoShapePtr()->getShape();
    }

    // BUG-2243 (R31): mapping the faces again per call cost 1.2 ms and the vertices 12 ms on the pavilion, five
    // vertex calls 60 ms. The map of the last shape read is kept and grown across calls by a resumable walk, which
    // gives TopExp::MapShapes' numbering (the explorer order, a shape seen again kept at its first place). It holds
    // the shape until the read reaches the end, or until another shape is read.
    struct ShapeMap
    {
        TopoDS_Shape shape;
        // run 6 (h24d): an explorer keeps its shape after Clear(), so release() left the shape held and the next
        // reader call on another shape freed it (47-63 ms on a meshed pavilion); reset() destroys it with its shape
        std::optional<TopExp_Explorer> walk;
        TopTools_IndexedMapOfShape map;
        bool done = true;
        // BUG-2243 (run 6): a heavy face's adaptor, built in one budgeted call and used in the next (h24b: building
        // it is 7-9 ms, and the face's frame and box each built their own, 8-10.6 ms a call), and the box made from it
        int adaptorFor = 0;
        std::unique_ptr<BRepAdaptor_Surface> adaptor;
        int boxFor = 0;
        Bnd_Box box;

        // grows the map to `last` entries (or to the end), until `deadline` when one is given; false when the
        // deadline stopped it
        bool reach(const TopoDS_Shape& of, TopAbs_ShapeEnum type, int last,
                   const std::chrono::steady_clock::time_point* deadline)
        {
            if (shape.IsNull() || !shape.IsEqual(of)) {
                // the parts go first, so a shape its owner dropped mid-read is freed off this thread whole
                map.Clear();
                dropFace();
                walk.reset();
                freeLater(shape);
                shape = of;
                done = of.IsNull();
                if (!done) {
                    walk.emplace(of, type);
                    done = !walk->More();
                }
            }
            while (!done && map.Extent() < last) {
                map.Add(walk->Current());
                walk->Next();
                done = !walk->More();
                if (deadline && std::chrono::steady_clock::now() >= *deadline) {
                    return done || map.Extent() >= last;
                }
            }
            return true;
        }

        int count() const
        {
            return done ? map.Extent() : -1;
        }

        void dropFace()
        {
            adaptorFor = boxFor = 0;
            adaptor.reset();
            box.SetVoid();
        }

        void release()
        {
            dropFace();
            shape.Nullify();
            walk.reset();
            map.Clear();
            done = true;
        }

        // run 6 (h24d): when the reader holds the last reference (the owner replaced the shape mid-read), freeing
        // it is 47-63 ms for a meshed 2,353-face shell; a worker thread does it (reference counts are atomic)
        static void freeLater(TopoDS_Shape& held)
        {
            if (!held.IsNull()) {
                // moved, not copied: no reference stays here for this thread to drop last
                std::thread([last = std::move(held)]() mutable { last.Nullify(); }).detach();
                held.Nullify();
            }
        }
    };

    static ShapeMap& faceMap()
    {
        static ShapeMap map;
        return map;
    }

    static ShapeMap& vertexMap()
    {
        static ShapeMap map;
        return map;
    }

    // BUG-2243 (R31): building a face's adaptor takes 7-8 ms on a BSpline face of about 1,000 edges (its parameter
    // range is the bound of every edge's curve on it); a budgeted call starts such a face only as its first face
    static bool heavyFace(const TopoDS_Shape& face)
    {
        int edges = 0;
        for (TopExp_Explorer walk(face, TopAbs_EDGE); walk.More(); walk.Next()) {
            if (++edges >= 256) {
                return true;
            }
        }
        return false;
    }

    static Py::Object boxOf(const TopoDS_Face& face)
    {
        Bnd_Box bounds;  // as TopoShape::getBoundBox
        BRepBndLib::Add(face, bounds);
        return boxOf(bounds);
    }

    static Py::Object boxOf(Bnd_Box bounds)
    {
        bounds.SetGap(0.0);
        if (bounds.IsVoid()) {
            return Py::None();
        }
        double x0, y0, z0, x1, y1, z1;
        bounds.Get(x0, y0, z0, x1, y1, z1);
        Py::Tuple box(6);
        box.setItem(0, Py::Float(x0));
        box.setItem(1, Py::Float(y0));
        box.setItem(2, Py::Float(z0));
        box.setItem(3, Py::Float(x1));
        box.setItem(4, Py::Float(y1));
        box.setItem(5, Py::Float(z1));
        return box;
    }

    // the face rows of faceFrames (frames) or faceBoxes (!frames)
    static Py::Object readFaces(const Py::Tuple& args, bool frames)
    {
        int first = 0;
        int last = 0;
        double budget = -1.0;
        const TopoDS_Shape& shape = pyShape(args, first, last, &budget);
        if (!frames && budget < 0.0) {
            throw Py::TypeError("faceBoxes(shape, first, last, budget)");
        }
        const auto start = std::chrono::steady_clock::now();
        const auto deadline = start + std::chrono::microseconds(static_cast<long long>(std::max(budget, 0.0) * 1000.0));
        const bool budgeted = budget >= 0.0;
        ShapeMap& faces = faceMap();
        // unbudgeted: the whole map, so count is known as before
        const bool mapped = budgeted ? faces.reach(shape, TopAbs_FACE, std::max(last, 0), &deadline)
                                     : faces.reach(shape, TopAbs_FACE, std::numeric_limits<int>::max(), nullptr);
        Py::List rows;
        int index = std::max(first, 1);
        const int end = std::min(last, faces.map.Extent());
        if (mapped && !(budgeted && std::chrono::steady_clock::now() >= deadline)) {
            for (; index <= end; ++index) {
                if (budgeted && rows.size() > 0
                    && (std::chrono::steady_clock::now() >= deadline || heavyFace(faces.map(index)))) {
                    break;
                }
                try {
                    const TopoDS_Face& face = TopoDS::Face(faces.map(index));
                    if (!frames) {
                        if (faces.boxFor == index) {  // made with the face's frame (run 6)
                            rows.append(boxOf(faces.box));
                            faces.boxFor = 0;
                        }
                        else {
                            rows.append(boxOf(face));
                        }
                        continue;
                    }
                    // BUG-2243 (run 6): a heavy face first in a budgeted call only gets its adaptor built; the next
                    // call evaluates it, and makes its box with it as BRepBndLib::Add does for a curved face
                    // without a triangulation (BRepAdaptor_Surface(F), then BndLib_AddSurface::Add with the face
                    // tolerance), so its faceBoxes call does not build it again
                    if (budgeted && rows.size() == 0 && faces.adaptorFor != index && heavyFace(face)) {
                        faces.dropFace();
                        faces.adaptor = std::make_unique<BRepAdaptor_Surface>(face);
                        faces.adaptorFor = index;
                        break;
                    }
                    std::unique_ptr<BRepAdaptor_Surface> built;
                    if (faces.adaptorFor == index) {
                        built = std::move(faces.adaptor);
                        faces.adaptorFor = 0;
                        TopLoc_Location where;
                        if (built->GetType() != GeomAbs_Plane && BRep_Tool::Triangulation(face, where).IsNull()) {
                            try {  // a failure leaves the box to faceBoxes' own BRepBndLib::Add
                                faces.box.SetVoid();
                                BndLib_AddSurface::Add(*built, BRep_Tool::Tolerance(face), faces.box);
                                faces.boxFor = index;
                            }
                            catch (const Standard_Failure&) {
                                faces.boxFor = 0;
                            }
                        }
                    }
                    else {
                        built = std::make_unique<BRepAdaptor_Surface>(face);
                    }
                    const BRepAdaptor_Surface& adapt = *built;  // as Face.ParameterRange, valueAt and normalAt
                    const double u = (adapt.FirstUParameter() + adapt.LastUParameter()) / 2;
                    const double v = (adapt.FirstVParameter() + adapt.LastVParameter()) / 2;
                    BRepLProp_SLProps prop(adapt, u, v, 0, Precision::Confusion());
                    const gp_Pnt& point = prop.Value();
                    gp_Dir dir;
                    Standard_Boolean done = Standard_False;
                    Part::Tools::getNormal(adapt, face, u, v, Precision::Confusion(), dir, done);
                    if (!done) {
                        rows.append(Py::None());
                        continue;
                    }
                    Py::Tuple row(budgeted ? 2 : 3);
                    row.setItem(0, xyz(point.X(), point.Y(), point.Z()));
                    row.setItem(1, xyz(dir.X(), dir.Y(), dir.Z()));
                    if (!budgeted) {
                        row.setItem(2, boxOf(face));
                    }
                    rows.append(row);
                }
                catch (const Standard_Failure&) {
                    rows.append(Py::None());
                }
            }
        }
        const int count = faces.count();
        // the read is over once the boxes (or the unbudgeted rows) reach the last face, or a budgeted frames call
        // finds none left
        if (count >= 0 && (!frames || !budgeted || rows.size() == 0)
            && std::max(first, 1) + static_cast<int>(rows.size()) > count) {
            faces.release();
        }
        Py::Tuple result(2);
        result.setItem(0, Py::Long(count));
        result.setItem(1, rows);
        return result;
    }

    static Py::Tuple xyz(double x, double y, double z)
    {
        Py::Tuple t(3);
        t.setItem(0, Py::Float(x));
        t.setItem(1, Py::Float(y));
        t.setItem(2, Py::Float(z));
        return t;
    }

    Py::Object faceFrames(const Py::Tuple& args)
    {
        return readFaces(args, true);
    }

    Py::Object faceBoxes(const Py::Tuple& args)
    {
        return readFaces(args, false);
    }

    Py::Object vertexPoints(const Py::Tuple& args)
    {
        int first = 0;
        int last = 0;
        double budget = -1.0;
        const TopoDS_Shape& shape = pyShape(args, first, last, &budget);
        const auto deadline = std::chrono::steady_clock::now()
            + std::chrono::microseconds(static_cast<long long>(std::max(budget, 0.0) * 1000.0));
        ShapeMap& vertices = vertexMap();
        if (budget >= 0.0) {
            vertices.reach(shape, TopAbs_VERTEX, std::max(last, 0), &deadline);
        }
        else {
            vertices.reach(shape, TopAbs_VERTEX, std::numeric_limits<int>::max(), nullptr);
        }
        Py::List points;
        for (int index = std::max(first, 1); index <= std::min(last, vertices.map.Extent()); ++index) {
            const gp_Pnt point = BRep_Tool::Pnt(TopoDS::Vertex(vertices.map(index)));
            points.append(xyz(point.X(), point.Y(), point.Z()));
        }
        const int count = vertices.count();
        if (count >= 0 && std::max(first, 1) + static_cast<int>(points.size()) > count) {
            vertices.release();
        }
        Py::Tuple result(2);
        result.setItem(0, Py::Long(count));
        result.setItem(1, points);
        return result;
    }

    Py::Object whenDisplayIdle(const Py::Tuple& args)
    {
        PyObject* callable;
        if (!PyArg_ParseTuple(args.ptr(), "O", &callable) || !PyCallable_Check(callable)) {
            throw Py::TypeError("a callable is expected");
        }
        // the Python reference is released under the GIL, wherever the std::function dies
        std::shared_ptr<Py::Object> holder(new Py::Object(callable), [](Py::Object* object) {
            Base::PyGILStateLocker lock;
            delete object;
        });
        DisplayApplyQueue::instance().whenIdle([holder] {
            Base::PyGILStateLocker lock;
            try {
                Py::Callable(*holder).apply(Py::Tuple());
            }
            catch (Py::Exception&) {
                Base::PyException e;
                e.reportException();
            }
        });
        return Py::None();
    }
};

PyObject* initModule()
{
    return Base::Interpreter().addModule(new Module);
}

}  // namespace PartGui

PyMOD_INIT_FUNC(PartGui)
{
    if (!Gui::Application::Instance) {
        PyErr_SetString(PyExc_ImportError, "Cannot load Gui module in console application.");
        PyMOD_Return(nullptr);
    }

    // load needed modules
    try {
        Base::Interpreter().runString("import Part");
        Base::Interpreter().runString("import MatGui");
    }
    catch (const Base::Exception& e) {
        PyErr_SetString(PyExc_ImportError, e.what());
        PyMOD_Return(nullptr);
    }

    PyObject* partGuiModule = PartGui::initModule();

    // BUG-2166: keep 3D view navigation alive during long OCCT operations.
    Part::OCCTProgressIndicator::tickHook = [] { Gui::SequencerBar::instance()->keepAlive(); };

    Base::Console().log("Loading GUI of Part module… done\n");

    Gui::BitmapFactory().addPath(QStringLiteral(":/icons/booleans"));
    Gui::BitmapFactory().addPath(QStringLiteral(":/icons/create"));
    Gui::BitmapFactory().addPath(QStringLiteral(":/icons/parametric"));
    Gui::BitmapFactory().addPath(QStringLiteral(":/icons/tools"));

    // clang-format off
    static struct PyModuleDef pAttachEngineTextsModuleDef = {
        PyModuleDef_HEAD_INIT,
        "AttachEngineResources",
        "AttachEngineResources",
        -1,
        AttacherGui::AttacherGuiPy::Methods,
        nullptr, nullptr, nullptr, nullptr
    };
    // clang-format on

    PyObject* pAttachEngineTextsModule = PyModule_Create(&pAttachEngineTextsModuleDef);

    Py_INCREF(pAttachEngineTextsModule);
    PyModule_AddObject(partGuiModule, "AttachEngineResources", pAttachEngineTextsModule);

    // clang-format off
    PartGui::PropertyEnumAttacherItem               ::init();
    PartGui::SoBrepFaceSet                          ::initClass();
    PartGui::SoBrepEdgeSet                          ::initClass();
    PartGui::SoBrepPointSet                         ::initClass();
    PartGui::SoFCControlPoints                      ::initClass();
    PartGui::SoFCShape                              ::initClass();
    PartGui::SoPreviewShape                         ::initClass();
    PartGui::ViewProviderAttachExtension            ::init();
    PartGui::ViewProviderAttachExtensionPython      ::init();
    PartGui::ViewProviderGridExtension              ::init();
    PartGui::ViewProviderGridExtensionPython        ::init();
    PartGui::ViewProviderPreviewExtension           ::init();
    PartGui::ViewProviderPreviewExtensionPython     ::init();
    PartGui::ViewProviderSplineExtension            ::init();
    PartGui::ViewProviderSplineExtensionPython      ::init();
    PartGui::ViewProviderLine                       ::init();
    PartGui::ViewProviderPlane                      ::init();
    PartGui::ViewProviderPoint                      ::init();
    PartGui::ViewProviderLCS                        ::init();
    PartGui::ViewProviderPartExt                    ::init();
    PartGui::ViewProviderPart                       ::init();
    PartGui::ViewProviderPrimitive                  ::init();
    PartGui::ViewProviderEllipsoid                  ::init();
    PartGui::ViewProviderPython                     ::init();
    PartGui::ViewProviderBox                        ::init();
    PartGui::ViewProviderPrism                      ::init();
    PartGui::ViewProviderRegularPolygon             ::init();
    PartGui::ViewProviderWedge                      ::init();
    PartGui::ViewProviderImport                     ::init();
    PartGui::ViewProviderCurveNet                   ::init();
    PartGui::ViewProviderExtrusion                  ::init();
    PartGui::ViewProviderScale                      ::init();
    PartGui::ViewProvider2DObject                   ::init();
    PartGui::ViewProvider2DObjectPython             ::init();
    PartGui::ViewProvider2DObjectGrid               ::init();
    PartGui::ViewProviderMirror                     ::init();
    PartGui::ViewProviderFillet                     ::init();
    PartGui::ViewProviderChamfer                    ::init();
    PartGui::ViewProviderRevolution                 ::init();
    PartGui::ViewProviderLoft                       ::init();
    PartGui::ViewProviderSweep                      ::init();
    PartGui::ViewProviderOffset                     ::init();
    PartGui::ViewProviderOffset2D                   ::init();
    PartGui::ViewProviderThickness                  ::init();
    PartGui::ViewProviderRefine                     ::init();
    PartGui::ViewProviderReverse                    ::init();
    PartGui::ViewProviderCustom                     ::init();
    PartGui::ViewProviderCustomPython               ::init();
    PartGui::ViewProviderBoolean                    ::init();
    PartGui::ViewProviderMultiFuse                  ::init();
    PartGui::ViewProviderMultiCommon                ::init();
    PartGui::ViewProviderCompound                   ::init();
    PartGui::ViewProviderSpline                     ::init();
    PartGui::ViewProviderCircleParametric           ::init();
    PartGui::ViewProviderLineParametric             ::init();
    PartGui::ViewProviderPointParametric            ::init();
    PartGui::ViewProviderEllipseParametric          ::init();
    PartGui::ViewProviderHelixParametric            ::init();
    PartGui::ViewProviderSpiralParametric           ::init();
    PartGui::ViewProviderPlaneParametric            ::init();
    PartGui::ViewProviderSphereParametric           ::init();
    PartGui::ViewProviderCylinderParametric         ::init();
    PartGui::ViewProviderConeParametric             ::init();
    PartGui::ViewProviderTorusParametric            ::init();
    PartGui::ViewProviderRuledSurface               ::init();
    PartGui::ViewProviderFace                       ::init();
    PartGui::ViewProviderProjectOnSurface           ::init();

    PartGui::Workbench                              ::init();
    auto manip = std::make_shared<PartGui::WorkbenchManipulator>();
    Gui::WorkbenchManipulator::installManipulator(manip);

    Base::registerServiceImplementation<Part::PreviewUpdateScheduler>(new PartGui::QtPreviewUpdateScheduler);

    // instantiating the commands
    CreatePartCommands();
    CreateSimplePartCommands();
    CreateParamPartCommands();
    CreatePartSelectCommands();
    try {
        const char* cmd = "__import__('AttachmentEditor.Commands').Commands";
        Py::Object ae = Base::Interpreter().runStringObject(cmd);
        Py::Module(partGuiModule).setAttr(std::string("AttachmentEditor"), ae);
    }
    catch (Base::PyException& err) {
        err.reportException();
    }

    // register preferences pages
    Gui::Dialog::DlgPreferencesImp::setGroupData("Part/Part Design", "Part design", QObject::tr("Part and Part Design workbench"));
    (void)new Gui::PrefPageProducer<PartGui::DlgSettingsGeneral>(QT_TRANSLATE_NOOP("QObject", "Part/Part Design"));
    (void)new Gui::PrefPageProducer<PartGui::DlgSettings3DViewPart>(QT_TRANSLATE_NOOP("QObject", "Part/Part Design"));
    (void)new Gui::PrefPageProducer<PartGui::DlgSettingsObjectColor>(QT_TRANSLATE_NOOP("QObject", "Part/Part Design"));
    (void)new Gui::PrefPageProducer<PartGui::DlgImportExportIges>(QT_TRANSLATE_NOOP("QObject", "Import-Export"));
    (void)new Gui::PrefPageProducer<PartGui::DlgImportExportStep>(QT_TRANSLATE_NOOP("QObject", "Import-Export"));
    Gui::ViewProviderBuilder::add(Part::PropertyPartShape::getClassTypeId(),
                                  PartGui::ViewProviderPart::getClassTypeId());
    // clang-format on

    // add resources and reloads the translators
    loadPartResource();

    PyMOD_Return(partGuiModule);
}
