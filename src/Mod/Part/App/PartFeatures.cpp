// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2011 Werner Mayer <wmayer[at]users.sourceforge.net>     *
 *                                                                         *
 *   This file is part of the FreeCAD CAx development system.              *
 *                                                                         *
 *   This library is free software; you can redistribute it and/or         *
 *   modify it under the terms of the GNU Library General Public           *
 *   License as published by the Free Software Foundation; either          *
 *   version 2 of the License, or (at your option) any later version.      *
 *                                                                         *
 *   This library  is distributed in the hope that it will be useful,      *
 *   but WITHOUT ANY WARRANTY; without even the implied warranty of        *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the         *
 *   GNU Library General Public License for more details.                  *
 *                                                                         *
 *   You should have received a copy of the GNU Library General Public     *
 *   License along with this library; see the file COPYING.LIB. If not,    *
 *   write to the Free Software Foundation, Inc., 59 Temple Place,         *
 *   Suite 330, Boston, MA  02111-1307, USA                                *
 *                                                                         *
 ***************************************************************************/

#include <cmath>
#include <memory>
#include <BRepAdaptor_CompCurve.hxx>
#include <BRepAdaptor_Curve.hxx>
#include <BRepAdaptor_Surface.hxx>
#include <BRepBndLib.hxx>
#include <BRepBuilderAPI_Copy.hxx>
#include <BRepBuilderAPI_MakeWire.hxx>
#include <BRepFill.hxx>
#include <BRepGProp.hxx>
#include <BRepLib_MakeWire.hxx>
#include <BRepOffsetAPI_MakePipeShell.hxx>
#include <Bnd_Box.hxx>
#include <GProp_GProps.hxx>
#include <Geom_BSplineSurface.hxx>
#include <Precision.hxx>
#include <ShapeAnalysis.hxx>
#include <ShapeAnalysis_FreeBounds.hxx>
#include <Standard_Failure.hxx>
#include <TopExp_Explorer.hxx>
#include <TopoDS.hxx>
#include <TopoDS_Face.hxx>
#include <TopoDS_Iterator.hxx>
#include <TopoDS_Shell.hxx>
#include <TopTools_HSequenceOfShape.hxx>
#include <TopTools_ListOfShape.hxx>
#include <gp_XYZ.hxx>


#include <QtGlobal>

#include <App/Link.h>

#include <App/Document.h>
#include <Base/Console.h>
#include "PartFeatures.h"
#include "TopoShapeOpCode.h"

using namespace Part;

namespace Part
{
extern void throwIfInvalidIfCheckModel(const TopoDS_Shape& shape, const TopLoc_Location& frame);
}

PROPERTY_SOURCE(Part::RuledSurface, Part::Feature)

const char* RuledSurface::OrientationEnums[] = {"Automatic", "Forward", "Reversed", nullptr};

RuledSurface::RuledSurface()
{
    ADD_PROPERTY_TYPE(Curve1, (nullptr), "Ruled Surface", App::Prop_None, "Curve of ruled surface");
    ADD_PROPERTY_TYPE(Curve2, (nullptr), "Ruled Surface", App::Prop_None, "Curve of ruled surface");
    ADD_PROPERTY_TYPE(
        Orientation,
        ((long)0),
        "Ruled Surface",
        App::Prop_None,
        "Orientation of ruled surface"
    );
    Orientation.setEnums(OrientationEnums);
}

short RuledSurface::mustExecute() const
{
    if (Curve1.isTouched()) {
        return 1;
    }
    if (Curve2.isTouched()) {
        return 1;
    }
    if (Orientation.isTouched()) {
        return 1;
    }
    return 0;
}

void RuledSurface::onChanged(const App::Property* prop)
{
    Part::Feature::onChanged(prop);
}

App::DocumentObjectExecReturn* RuledSurface::getShape(
    const App::PropertyLinkSub& link,
    TopoDS_Shape& shape
) const
{
    App::DocumentObject* obj = link.getValue();
    const Part::TopoShape part
        = Part::Feature::getTopoShape(obj, ShapeOption::ResolveLink | ShapeOption::Transform);
    if (part.isNull()) {
        return new App::DocumentObjectExecReturn("No shape linked.");
    }

    // if no explicit sub-shape is selected use the whole part
    const std::vector<std::string>& element = link.getSubValues();
    if (element.empty()) {
        shape = part.getShape();
        return nullptr;
    }
    else if (element.size() != 1) {
        return new App::DocumentObjectExecReturn("Not exactly one sub-shape linked.");
    }

    if (!part.getShape().IsNull()) {
        if (!element[0].empty()) {
            // shape = Part::Feature::getTopoShape(obj, element[0].c_str(), true /*need
            // element*/).getShape();
            shape = part.getSubShape(element[0].c_str());
        }
        else {
            // the sub-element is an empty string, so use the whole part
            shape = part.getShape();
        }
    }

    return nullptr;
}

App::DocumentObjectExecReturn* RuledSurface::execute()
{
    try {
        std::vector<TopoShape> shapes;
        std::array<App::PropertyLinkSub*, 2> links = {&Curve1, &Curve2};
        for (auto link : links) {
            App::DocumentObject* obj = link->getValue();
            const Part::TopoShape part
                = Part::Feature::getTopoShape(obj, ShapeOption::ResolveLink | ShapeOption::Transform);
            if (part.isNull()) {
                return new App::DocumentObjectExecReturn("No shape linked.");
            }
            // if no explicit sub-shape is selected use the whole part
            const auto& subs = link->getSubValues();
            if (subs.empty()) {
                shapes.push_back(part);
            }
            else if (subs.size() != 1) {
                return new App::DocumentObjectExecReturn("Not exactly one sub-shape linked.");
            }
            else {
                shapes.push_back(getTopoShape(
                    link->getValue(),
                    ShapeOption::NeedSubElement | ShapeOption::ResolveLink | ShapeOption::Transform,
                    subs.front().c_str()
                ));
            }
            if (shapes.back().isNull()) {
                return new App::DocumentObjectExecReturn("Invalid link.");
            }
        }
        TopoShape res(0, getDocument()->getStringHasher());
        res.makeElementRuledSurface(shapes, Orientation.getValue());
        this->Shape.setValue(res);
        return Part::Feature::execute();
    }
    catch (Standard_Failure& e) {

        return new App::DocumentObjectExecReturn(e.GetMessageString());
    }
    catch (...) {
        return new App::DocumentObjectExecReturn("General error in RuledSurface::execute()");
    }
}

// ----------------------------------------------------------------------------

App::PropertyIntegerConstraint::Constraints Loft::Degrees = {2, Geom_BSplineSurface::MaxDegree(), 1};

PROPERTY_SOURCE(Part::Loft, Part::Feature)

Loft::Loft()
{
    ADD_PROPERTY_TYPE(Sections, (nullptr), "Loft", App::Prop_None, "List of sections");
    Sections.setSize(0);
    ADD_PROPERTY_TYPE(Solid, (true), "Loft", App::Prop_None, "Create solid");
    ADD_PROPERTY_TYPE(Ruled, (false), "Loft", App::Prop_None, "Ruled surface");
    ADD_PROPERTY_TYPE(Closed, (false), "Loft", App::Prop_None, "Close Last to First Profile");
    ADD_PROPERTY_TYPE(MaxDegree, (5), "Loft", App::Prop_None, "Maximum Degree");
    ADD_PROPERTY_TYPE(
        Linearize,
        (false),
        "Loft",
        App::Prop_None,
        "Linearize the result shape by simplifying linear edge and planar face into line and plane"
    );
    MaxDegree.setConstraints(&Degrees);
    // FoamCAD BUG-2334: makeElementLoft hardcoded CheckCompatibility(True) and Python has no ThruSections, so a
    // loft whose twist sense flips under a later PARAM.SET could not be rebuilt valid; default true keeps old files.
    ADD_PROPERTY_TYPE(
        CheckCompatibility,
        (true),
        "Loft",
        App::Prop_None,
        "Align the sections' edge count, orientation and start (OCCT wire compatibility) before lofting"
    );
}

short Loft::mustExecute() const
{
    if (Sections.isTouched()) {
        return 1;
    }
    if (Solid.isTouched()) {
        return 1;
    }
    if (Ruled.isTouched()) {
        return 1;
    }
    if (Closed.isTouched()) {
        return 1;
    }
    if (MaxDegree.isTouched()) {
        return 1;
    }
    if (CheckCompatibility.isTouched()) {
        return 1;
    }
    return 0;
}

void Loft::onChanged(const App::Property* prop)
{
    Part::Feature::onChanged(prop);
}

App::DocumentObjectExecReturn* Loft::execute()
{
    if (Sections.getSize() == 0) {
        return new App::DocumentObjectExecReturn("No sections linked.");
    }

    try {
        std::vector<TopoShape> shapes;
        for (auto& obj : Sections.getValues()) {
            shapes.emplace_back(getTopoShape(obj, ShapeOption::ResolveLink | ShapeOption::Transform));
            if (shapes.back().isNull()) {
                return new App::DocumentObjectExecReturn("Invalid section link");
            }
        }
        IsSolid isSolid = Solid.getValue() ? IsSolid::solid : IsSolid::notSolid;
        IsRuled isRuled = Ruled.getValue() ? IsRuled::ruled : IsRuled::notRuled;
        IsClosed isClosed = Closed.getValue() ? IsClosed::closed : IsClosed::notClosed;
        int degMax = MaxDegree.getValue();
        TopoShape result(0, getDocument()->getStringHasher());
        result.makeElementLoft(  // FoamCAD BUG-2334: pass CheckCompatibility through
            shapes, isSolid, isRuled, isClosed, degMax, nullptr, CheckCompatibility.getValue()
        );
        if (Linearize.getValue()) {
            result.linearize(LinearizeFace::linearizeFaces, LinearizeEdge::noEdges);
        }
        this->Shape.setValue(result);
        return Part::Feature::execute();
    }
    catch (Standard_Failure& e) {

        return new App::DocumentObjectExecReturn(e.GetMessageString());
    }
}

// ----------------------------------------------------------------------------

const char* Part::Sweep::TransitionEnums[] = {"Transformed", "Right corner", "Round corner", nullptr};

PROPERTY_SOURCE(Part::Sweep, Part::Feature)

Sweep::Sweep()
{
    ADD_PROPERTY_TYPE(Sections, (nullptr), "Sweep", App::Prop_None, "List of sections");
    Sections.setSize(0);
    ADD_PROPERTY_TYPE(Spine, (nullptr), "Sweep", App::Prop_None, "Path to sweep along");
    ADD_PROPERTY_TYPE(Solid, (true), "Sweep", App::Prop_None, "Create solid");
    ADD_PROPERTY_TYPE(Frenet, (true), "Sweep", App::Prop_None, "Frenet");
    ADD_PROPERTY_TYPE(Transition, (long(1)), "Sweep", App::Prop_None, "Transition mode");
    ADD_PROPERTY_TYPE(
        Linearize,
        (false),
        "Sweep",
        App::Prop_None,
        "Linearize the result shape by simplifying linear edge and planar face into line and plane"
    );
    Transition.setEnums(TransitionEnums);
}

short Sweep::mustExecute() const
{
    if (Sections.isTouched()) {
        return 1;
    }
    if (Spine.isTouched()) {
        return 1;
    }
    if (Solid.isTouched()) {
        return 1;
    }
    if (Frenet.isTouched()) {
        return 1;
    }
    if (Transition.isTouched()) {
        return 1;
    }
    return 0;
}

void Sweep::onChanged(const App::Property* prop)
{
    Part::Feature::onChanged(prop);
}

App::DocumentObjectExecReturn* Sweep::execute()
{
    if (Sections.getSize() == 0) {
        return new App::DocumentObjectExecReturn("No sections linked.");
    }
    if (!Spine.getValue()) {
        return new App::DocumentObjectExecReturn("No spine");
    }
    TopoShape spine = getTopoShape(Spine.getValue(), ShapeOption::ResolveLink | ShapeOption::Transform);
    const auto& subs = Spine.getSubValues();
    if (spine.isNull()) {
        return new App::DocumentObjectExecReturn("Invalid spine");
    }
    if (subs.size()) {
        std::vector<TopoShape> spineShapes;
        for (auto sub : subs) {
            auto shape = spine.getSubTopoShape(sub.c_str());
            if (shape.isNull()) {
                return new App::DocumentObjectExecReturn("Invalid spine");
            }
            spineShapes.push_back(shape);
        }
        spine = TopoShape(0).makeElementCompound(
            spineShapes,
            0,
            TopoShape::SingleShapeCompoundCreationPolicy::returnShape
        );
    }
    std::vector<TopoShape> shapes;
    shapes.push_back(spine);
    for (auto& obj : Sections.getValues()) {
        shapes.emplace_back(getTopoShape(obj, ShapeOption::ResolveLink | ShapeOption::Transform));
        if (shapes.back().isNull()) {
            return new App::DocumentObjectExecReturn("Invalid section link");
        }
    }
    MakeSolid isSolid = Solid.getValue() ? MakeSolid::makeSolid : MakeSolid::noSolid;
    Standard_Boolean isFrenet = Frenet.getValue() ? Standard_True : Standard_False;
    auto transMode = static_cast<TransitionMode>(Transition.getValue());
    try {
        TopoShape result(0, getDocument()->getStringHasher());
        result.makeElementPipeShell(shapes, isSolid, isFrenet, transMode, Part::OpCodes::Sweep);
        if (Linearize.getValue()) {
            result.linearize(LinearizeFace::linearizeFaces, LinearizeEdge::noEdges);
        }
        this->Shape.setValue(result);
        return App::DocumentObject::StdReturn;
    }
    catch (Standard_Failure& e) {

        return new App::DocumentObjectExecReturn(e.GetMessageString());
    }
    catch (...) {
        return new App::DocumentObjectExecReturn("A fatal error occurred when making the sweep");
    }
}

// ----------------------------------------------------------------------------

const char* Part::Thickness::ModeEnums[] = {"Skin", "Pipe", "RectoVerso", nullptr};
const char* Part::Thickness::JoinEnums[] = {"Arc", "Tangent", "Intersection", nullptr};

PROPERTY_SOURCE(Part::Thickness, Part::Feature)

Thickness::Thickness()
{
    ADD_PROPERTY_TYPE(Faces, (nullptr), "Thickness", App::Prop_None, "Faces to be removed");
    ADD_PROPERTY_TYPE(Value, (1.0), "Thickness", App::Prop_None, "Thickness value");
    ADD_PROPERTY_TYPE(Mode, (long(0)), "Thickness", App::Prop_None, "Mode");
    Mode.setEnums(ModeEnums);
    ADD_PROPERTY_TYPE(Join, (long(0)), "Thickness", App::Prop_None, "Join type");
    Join.setEnums(JoinEnums);
    ADD_PROPERTY_TYPE(Intersection, (false), "Thickness", App::Prop_None, "Intersection");
    ADD_PROPERTY_TYPE(SelfIntersection, (false), "Thickness", App::Prop_None, "Self Intersection");

    // Value should have length as unit
    Value.setUnit(Base::Unit::Length);
}

short Thickness::mustExecute() const
{
    if (Faces.isTouched()) {
        return 1;
    }
    if (Value.isTouched()) {
        return 1;
    }
    if (Mode.isTouched()) {
        return 1;
    }
    if (Join.isTouched()) {
        return 1;
    }
    if (Intersection.isTouched()) {
        return 1;
    }
    if (SelfIntersection.isTouched()) {
        return 1;
    }
    return 0;
}

void Thickness::handleChangedPropertyType(
    Base::XMLReader& reader,
    const char* TypeName,
    App::Property* prop
)
{
    if (prop == &Value && strcmp(TypeName, "App::PropertyFloat") == 0) {
        App::PropertyFloat v;

        v.Restore(reader);

        Value.setValue(v.getValue());
    }
    else {
        Part::Feature::handleChangedPropertyType(reader, TypeName, prop);
    }
}

namespace
{
enum class Wall
{
    Right,
    Wrong,
    CannotTell
};

// FoamCAD BUG-5116: core patch. OCCT's thick solid reports success also for a wall that is none: the body itself, not
// hollowed, a broken solid, or a shape far outside the body (BUG-152). CAD.SHELL looks at the wall it makes, but a
// module cannot refuse a recompute, so after an edit of the body such a wall was shown as up to date. Only what is
// surely no wall is Wrong: a good one must never be refused.
Wall judgeWall(
    const TopoDS_Shape& body,
    const TopoDS_Shape& wall,
    const std::vector<TopoShape>& opened,
    double thickness,
    bool skin,
    bool arcs
)
{
    auto volume = [](const TopoDS_Shape& shape) {
        GProp_GProps props;
        BRepGProp::VolumeProperties(shape, props);
        return props.Mass();
    };
    auto area = [](const TopoDS_Shape& shape) {
        GProp_GProps props;
        BRepGProp::SurfaceProperties(shape, props);
        return props.Mass();
    };
    auto count = [](const TopoDS_Shape& shape, TopAbs_ShapeEnum type) {
        int found = 0;
        for (TopExp_Explorer it(shape, type); it.More(); it.Next()) {
            ++found;
        }
        return found;
    };
    auto box = [](const TopoDS_Shape& shape) {
        Bnd_Box bounds;  // without the display mesh: a curved body reaches further than its mesh
        BRepBndLib::AddOptimal(shape, bounds, Standard_False, Standard_False);
        return bounds;
    };
    auto valid = [&body](const TopoDS_Shape& shape) {
        try {
            throwIfInvalidIfCheckModel(shape, body.Location());
            return true;
        }
        catch (const Base::RuntimeError&) {
            return false;
        }
    };
    // No room for a cavity behind one flat opened face. A line through the body along that face ends on two closed
    // faces, any other line on one at least, so no point is as far as the thickness from all of them.
    auto tooThick = [&](const Bnd_Box& room) {
        if (opened.size() != 1 || room.IsVoid()) {
            return false;
        }
        const BRepAdaptor_Surface face(TopoDS::Face(opened.front().getShape()), Standard_False);
        if (face.GetType() != GeomAbs_Plane) {
            return false;
        }
        const gp_XYZ across = face.Plane().Axis().Direction().XYZ();
        const gp_XYZ size = room.CornerMax().XYZ() - room.CornerMin().XYZ();
        for (int axis = 1; axis <= 3; ++axis) {
            const int walls = std::fabs(across.Coord(axis)) < 1e-9 ? 2 : 1;
            if (walls * -thickness > size.Coord(axis) * (1 + 1e-6)) {
                return true;
            }
        }
        return false;
    };
    try {
        if (wall.IsNull() || count(wall, TopAbs_SOLID) == 0) {
            return Wall::Wrong;
        }
        const bool hollowed = skin && thickness < 0.0;
        const double full = hollowed ? volume(body) : 0.0;
        const double left = hollowed ? volume(wall) : 0.0;
        if (hollowed) {
            if (full <= 0.0) {
                return Wall::CannotTell;  // a body that is inside out: OCCT builds its inward wall outside
            }
            if (std::fabs(left - full) <= 1e-6 * full && count(wall, TopAbs_FACE) <= count(body, TopAbs_FACE)) {
                return Wall::Wrong;  // the body itself
            }
            if (tooThick(box(body))) {
                return Wall::Wrong;
            }
        }
        if (!valid(wall)) {
            // BRepCheck also rejects walls that are as they should be (a hollowed cone), so the volume has to be far
            // off too: a wall holds about its area times its thickness
            return hollowed && valid(body) && left > 1.5 * area(body) * -thickness ? Wall::Wrong : Wall::CannotTell;
        }
        const Bnd_Box taken = box(wall);
        Bnd_Box room = box(body);
        if (taken.IsVoid() || room.IsVoid()) {
            return Wall::CannotTell;
        }
        const double size = std::sqrt(room.SquareExtent());
        room.Enlarge(1.1 * std::fabs(thickness) + (arcs ? 1e-3 : 1.0) * size);
        if (room.IsOut(taken.CornerMin()) || room.IsOut(taken.CornerMax())) {
            return arcs ? Wall::Wrong : Wall::CannotTell;  // a sharp corner can reach out any distance
        }
        if (hollowed && left > full) {
            return left > full * 1.01 ? Wall::Wrong : Wall::CannotTell;
        }
        return Wall::Right;
    }
    catch (const Standard_Failure&) {
        return Wall::CannotTell;
    }
}
}  // namespace

App::DocumentObjectExecReturn* Thickness::execute()
{
    std::vector<TopoShape> shapes;
    auto base = getTopoShape(Faces.getValue(), ShapeOption::ResolveLink | ShapeOption::Transform);
    if (base.isNull()) {
        return new App::DocumentObjectExecReturn("Invalid source shape");
    }
    if (base.countSubShapes(TopAbs_SOLID) != 1) {
        return new App::DocumentObjectExecReturn("Source shape is not single solid.");
    }
    for (auto& sub : Faces.getSubValues(true)) {
        shapes.push_back(base.getSubTopoShape(sub.c_str()));
        if (shapes.back().getShape().ShapeType() != TopAbs_FACE) {
            return new App::DocumentObjectExecReturn("Invalid face selection");
        }
    }
    double thickness = Value.getValue();
    double tol = Precision::Confusion();
    bool inter = Intersection.getValue();
    bool self = SelfIntersection.getValue();
    short mode = (short)Mode.getValue();
    short join = (short)Join.getValue();

    TopoShape wall(0, getDocument()->getStringHasher());
    wall.makeElementThickSolid(base, shapes, thickness, tol, inter, self, mode, static_cast<JoinType>(join));
    if (std::fabs(thickness) > 2 * tol) {  // thinner than that, makeElementThickSolid gives the body itself
        const Wall is = judgeWall(base.getShape(), wall.getShape(), shapes, thickness, mode == 0, join == 0);
        if (is == Wall::Wrong) {
            return new App::DocumentObjectExecReturn(
                "The wall did not come out right on the body as it is now. "
                "Undo the change, or delete this shell and shell the body again."
            );
        }
        if (is == Wall::CannotTell) {
            Base::Console().warning(
                this->getFullLabel(),
                QT_TRANSLATE_NOOP(
                    "Notifications",
                    "Whether the wall came out right could not be checked. Please look at it."
                ) "\n"
            );
        }
    }
    this->Shape.setValue(wall);
    return Part::Feature::execute();
}

// ----------------------------------------------------------------------------

PROPERTY_SOURCE(Part::Refine, Part::Feature)

Refine::Refine()
{
    ADD_PROPERTY_TYPE(Source, (nullptr), "Refine", App::Prop_None, "Source shape");
}

App::DocumentObjectExecReturn* Refine::execute()
{
    Part::Feature* source = Source.getValue<Part::Feature*>();
    if (!source) {
        return new App::DocumentObjectExecReturn("No part object linked.");
    }

    try {
        TopoShape myShape = source->Shape.getShape();
        this->Shape.setValue(myShape.removeSplitter());
        return App::DocumentObject::StdReturn;
    }
    catch (Standard_Failure& e) {
        return new App::DocumentObjectExecReturn(e.GetMessageString());
    }
}

// ----------------------------------------------------------------------------

PROPERTY_SOURCE(Part::Reverse, Part::Feature)

Reverse::Reverse()
{
    ADD_PROPERTY_TYPE(Source, (nullptr), "Reverse", App::Prop_None, "Source shape");
}

App::DocumentObjectExecReturn* Reverse::execute()
{
    App::DocumentObject* source = Source.getValue<App::DocumentObject*>();
    Part::TopoShape topoShape
        = Part::Feature::getTopoShape(source, ShapeOption::ResolveLink | ShapeOption::Transform);
    if (topoShape.isNull()) {
        return new App::DocumentObjectExecReturn("No part object linked.");
    }

    try {
        TopoDS_Shape myShape = topoShape.getShape();
        if (!myShape.IsNull()) {
            this->Shape.setValue(myShape.Reversed());
            Base::Placement p;
            p.fromMatrix(topoShape.getTransform());
            this->Placement.setValue(p);
            return App::DocumentObject::StdReturn;
        }
        return new App::DocumentObjectExecReturn("Shape is null.");
    }
    catch (Standard_Failure& e) {
        return new App::DocumentObjectExecReturn(e.GetMessageString());
    }
}
