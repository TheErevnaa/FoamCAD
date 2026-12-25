// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2007 Werner Mayer <wmayer[at]users.sourceforge.net>     *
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

#include <FCConfig.h>

#include <algorithm>
#include <chrono>
#include <cctype>
#include <cmath>
#include <cstring>
#include <future>
#include <memory>
#include <mutex>
#include <set>
#include <sstream>
#include <string>
#include <vector>

#include <Mod/Part/App/FCBRepAlgoAPI_BooleanOperation.h>
#include <BRepBndLib.hxx>
#include <BRepCheck_Analyzer.hxx>
#include <Bnd_Box.hxx>
#include <BRep_Tool.hxx>
#include <Standard_Failure.hxx>
#include <TopExp.hxx>
#include <TopExp_Explorer.hxx>
#include <TopTools_IndexedMapOfShape.hxx>
#include <TopoDS.hxx>
#include <gp_Trsf.hxx>

#include <App/Application.h>
#include <Base/Console.h>
#include <Base/Exception.h>
#include <Base/Parameter.h>

#include "FeaturePartBoolean.h"
#include "FuzzyHelper.h"
#include "OCCTProgressIndicator.h"
#include "TopoShapeOpCode.h"
#include "modelRefine.h"


using namespace Part;

namespace Part
{
// FoamCAD BUG-2497: BRepCheck is not frame-independent. 3A's vents50 pavilion body checks valid where it was built
// and Unorientable on 4-9 B-spline faces under Placement (1000,-2000,300) yaw 30, with the Placement as a location
// or baked into the geometry alike (2A r13 frame_gates.log). A Boolean's result sits in the world frame of its
// operands, so its gates judge it moved back by `frame`, the base operand's own Placement: the faces it keeps
// carry that same datum and come back exactly where the body was proven valid.
void throwIfInvalidIfCheckModel(const TopoDS_Shape& world, const TopLoc_Location& frame)
{
    const TopoDS_Shape shape = frame.IsIdentity() ? world : world.Moved(frame.Inverted());

    Base::Reference<ParameterGrp> hGrp = App::GetApplication()
                                             .GetUserParameter()
                                             .GetGroup("BaseApp")
                                             ->GetGroup("Preferences")
                                             ->GetGroup("Mod/Part/Boolean");

    if (hGrp->GetBool("CheckModel", true)) {
        auto check = [shape] { return FCBRepAlgoAPIHelper::isValid(shape); };
        bool valid = false;
        if (OCCTProgressIndicator::tickHook) {
            // FoamCAD BUG-2166: the check reports no progress and takes seconds on big results;
            // run it beside the GUI thread and keep the GUI ticking until it is done.
            auto pending = std::async(std::launch::async, check);
            while (pending.wait_for(std::chrono::milliseconds(20)) != std::future_status::ready) {
                OCCTProgressIndicator::tickHook();
            }
            valid = pending.get();
        }
        else {
            valid = check();
        }
        if (!valid) {
            throw Base::RuntimeError("Resulting shape is invalid");
        }
    }
}

bool getRefineModelParameter()
{
    Base::Reference<ParameterGrp> hGrp = App::GetApplication()
                                             .GetUserParameter()
                                             .GetGroup("BaseApp")
                                             ->GetGroup("Preferences")
                                             ->GetGroup("Mod/Part/Boolean");
    return hGrp->GetBool("RefineModel", true);
}

// FoamCAD BUG-2478: whether a boolean keeps its refined result. Core patch, because stock execute validates only the
// unrefined shape (throwIfInvalidIfCheckModel) and refines after that check, and a module cannot intercept a
// recompute. So a refine that breaks the solid was shown on every recompute the FoamCAD command path did not see:
// GUI Recompute, PARAM.REGENERATE, an undone edit. Example: a propeller fused at 40 deg blade twist came out invalid
// and 134 mm3 short.
// - With CheckModel off, nothing is checked, as before.
// - makeElementRefine refines a topology copy (geometry shared, copyGeom off), so no refined face IsSame an unrefined
//   one. A face refine did not merge still has the geometry signature of exactly one unrefined face: its surface and
//   the 3D curves of its edges, same handles and locations. Building those signatures is a walk over faces and edges.
// - When every face matches, refine merged nothing and the result is a copy of the shape just proven valid.
// - Otherwise only the unmatched (merged) faces and the shells/solids are checked: isValid with the matched refined
//   faces as `trusted` (BUG-2185), never a full scan.
namespace
{
std::vector<std::size_t> faceSignature(const TopoDS_Face& face)
{
    std::vector<std::size_t> key;
    TopLoc_Location loc;
    key.push_back(reinterpret_cast<std::size_t>(BRep_Tool::Surface(face, loc).get()));
    key.push_back(loc.HashCode());
    std::vector<std::size_t> edges;
    for (TopExp_Explorer it(face, TopAbs_EDGE); it.More(); it.Next()) {
        TopLoc_Location eloc;
        double first = 0.0;
        double last = 0.0;
        const TopoDS_Edge& edge = TopoDS::Edge(it.Current());
        edges.push_back(reinterpret_cast<std::size_t>(BRep_Tool::Curve(edge, eloc, first, last).get()));
        edges.push_back(eloc.HashCode());
    }
    std::sort(edges.begin(), edges.end());
    key.insert(key.end(), edges.begin(), edges.end());
    return key;
}

// FoamCAD BUG-2488: a Boolean result shares its operands' untouched faces and edges under their operands' top
// locations, and the feature's own Placement goes on top. On a chain of placed features every feature adds one
// genuine item to those chains (2A r13: longest 1, 2, ... 6 after six placed Part::Cut). Once the longest chain
// reaches this limit the result is baked (removeLocations), so a chain plus the feature's Placement stays below
// closure_health.CHAIN_LIMIT (8). Baking keeps the sub-shape order, so the element map stays valid.
constexpr int chainBakeLimit = 6;

int itemsOf(TopLoc_Location loc)
{
    int n = 0;
    for (; !loc.IsIdentity(); loc = loc.NextLocation()) {
        ++n;
    }
    return n;
}

// the chains sit on the kept faces and edges and their geometry, not on the vertices (a Boolean makes new ones:
// 2A r15, an explored vertex stayed at 1 while the faces reached 12), so the faces' surfaces and the edges'
// curves are measured, as the BRep records and closure_health see them
int longestLocationChain(const TopoDS_Shape& shape)
{
    int longest = 0;
    for (TopExp_Explorer it(shape, TopAbs_FACE); it.More(); it.Next()) {
        TopLoc_Location loc;
        BRep_Tool::Surface(TopoDS::Face(it.Current()), loc);
        longest = std::max(longest, itemsOf(loc));
    }
    for (TopExp_Explorer it(shape, TopAbs_EDGE); it.More(); it.Next()) {
        TopLoc_Location loc;
        double first = 0.0;
        double last = 0.0;
        BRep_Tool::Curve(TopoDS::Edge(it.Current()), loc, first, last);
        longest = std::max(longest, itemsOf(loc));
    }
    return longest;
}
}  // namespace

// shared with Part::MultiFuse and Part::MultiCommon, whose placed chains grow the same way (2A r15 multi_diag.log)
void bakeLongLocationChains(TopoShape& shape)
{
    if (longestLocationChain(shape.getShape()) >= chainBakeLimit) {
        // FoamCAD BUG-2511: the bake is a speed-up; a baked shape that is not as sound as the Boolean's own result
        // (validity, face count) is never handed on - the unbaked result is kept instead
        const TopoDS_Shape baked = shape.removeLocations();
        auto faces = [](const TopoDS_Shape& s) {
            TopTools_IndexedMapOfShape map;
            TopExp::MapShapes(s, TopAbs_FACE, map);
            return map.Extent();
        };
        if (faces(baked) == faces(shape.getShape())
            && (BRepCheck_Analyzer(baked).IsValid() || !BRepCheck_Analyzer(shape.getShape()).IsValid())) {
            shape.setShape(baked, false);
        }
    }
}

bool refineIsSound(const TopoDS_Shape& unrefined, const TopoDS_Shape& refined, const TopLoc_Location& frame)
{
    Base::Reference<ParameterGrp> hGrp = App::GetApplication()
                                             .GetUserParameter()
                                             .GetGroup("BaseApp")
                                             ->GetGroup("Preferences")
                                             ->GetGroup("Mod/Part/Boolean");
    if (!hGrp->GetBool("CheckModel", true)) {
        return true;
    }
    if (refined.IsNull()) {
        return false;
    }
    if (refined.IsSame(unrefined)) {
        return true;
    }
    TopTools_IndexedMapOfShape before;
    TopTools_IndexedMapOfShape after;
    TopExp::MapShapes(unrefined, TopAbs_FACE, before);
    TopExp::MapShapes(refined, TopAbs_FACE, after);
    std::multiset<std::vector<std::size_t>> kept;
    for (int i = 1; i <= before.Extent(); ++i) {
        kept.insert(faceSignature(TopoDS::Face(before(i))));
    }
    std::vector<TopoDS_Shape> trusted;
    for (int i = 1; i <= after.Extent(); ++i) {
        auto match = kept.find(faceSignature(TopoDS::Face(after(i))));
        if (match != kept.end()) {
            kept.erase(match);
            trusted.push_back(after(i));
        }
    }
    if (kept.empty() && static_cast<int>(trusted.size()) == after.Extent()) {
        return true;
    }
    if (!frame.IsIdentity()) {  // BUG-2497: in the base operand's own frame, as throwIfInvalidIfCheckModel
        const TopLoc_Location back = frame.Inverted();
        for (TopoDS_Shape& face : trusted) {
            face.Move(back);
        }
        return FCBRepAlgoAPIHelper::isValid(refined.Moved(back), trusted);
    }
    if (trusted.empty()) {
        return FCBRepAlgoAPIHelper::isValid(refined);
    }
    return FCBRepAlgoAPIHelper::isValid(refined, trusted);
}

bool elementRefineIsSound(const TopoShape& unrefined, const TopoShape& refined, const TopLoc_Location& frame)
{
    // FoamCAD BUG-2486: core patch; makeElementRefine's silent fallback (it returns its own input when the refined
    // copy is no longer closed) was taken as "refined soundly", so RefineSkipped stayed false on a skipped refine
    if (!unrefined.isNull() && refined.getShape().IsSame(unrefined.getShape())) {
        return false;
    }
    return refineIsSound(unrefined.getShape(), refined.getShape(), frame);
}

void reportRefineSkipped(const App::DocumentObject* feature)
{
    Base::Console().warning(
        "%s: refining made the shape invalid; the unrefined result is shown and Refine stays on\n",
        feature->getNameInDocument() ? feature->getNameInDocument() : "?"
    );
}

}  // namespace Part

namespace
{
// FoamCAD BUG-2185: the unrefined result of the last Cut/Common/Fuse execute (one slot, process-wide). FoamCAD
// drops a refine that inflates tolerances (BUG-2164) by recomputing with Refine off, which ran the whole Boolean
// again (47 s on the pavilion Cut) for the result the first execute had already built and checked. The same
// feature's next execute with the same inputs (`sameInput`: shape, placement, Tag, hasher), operation and fuzzy value
// reuses it, so only Refine is applied again: the same Shape and element names as a fresh execute. Only a result
// with a hasher, or without child element maps, is kept, because Shape.setValue then leaves its element map
// untouched (it re-hashes child maps of a result without a hasher). The slot is released when
// its feature is destroyed, or replaced by the next execute of any Boolean.
struct UnrefinedResult
{
    const void* owner = nullptr;
    std::string op;
    TopoShape base, tool;
    double fuzzy = 0.0;
    bool checked = false;
    TopoShape result;
};
std::mutex unrefinedMutex;
UnrefinedResult unrefinedLast;

// The same operand as before: same TShape, orientation, Tag and hasher, at the same placement. Not
// TopoShape::isSame: Feature::getTopoShape builds a new TopLoc_Location on every call, so the operand of the next
// execute is never IsEqual to the last one even when nothing moved (PLAN-021 P1 round 4, identity_probe.py).
bool sameInput(const TopoShape& a, const TopoShape& b)
{
    const TopoDS_Shape& x = a.getShape();
    const TopoDS_Shape& y = b.getShape();
    if (a.Tag != b.Tag || a.Hasher != b.Hasher || !x.IsPartner(y) || x.Orientation() != y.Orientation()) {
        return false;
    }
    const gp_Trsf& s = x.Location().Transformation();
    const gp_Trsf& t = y.Location().Transformation();
    for (int row = 1; row <= 3; ++row) {
        for (int col = 1; col <= 4; ++col) {
            if (s.Value(row, col) != t.Value(row, col)) {
                return false;
            }
        }
    }
    return true;
}

// FoamCAD BUG-2503: the largest vertex or edge tolerance of an operand, and what counts as too large for its size
// (a thousandth of its bounding-box diagonal; healthy Boolean results stay under 0.1 mm on 30 m models). Used only
// to explain a failed Boolean.
double largestTolerance(const TopoDS_Shape& shape)
{
    double worst = 0.0;
    for (TopExp_Explorer xp(shape, TopAbs_VERTEX); xp.More(); xp.Next()) {
        worst = std::max(worst, BRep_Tool::Tolerance(TopoDS::Vertex(xp.Current())));
    }
    for (TopExp_Explorer xp(shape, TopAbs_EDGE); xp.More(); xp.Next()) {
        worst = std::max(worst, BRep_Tool::Tolerance(TopoDS::Edge(xp.Current())));
    }
    return worst;
}

double oversizedTolerance(const TopoDS_Shape& shape)
{
    Bnd_Box box;
    BRepBndLib::Add(shape, box, false);
    return box.IsVoid() ? 1.0 : 1e-3 * std::sqrt(box.SquareExtent());
}

bool checkModelParameter()
{
    return App::GetApplication()
        .GetUserParameter()
        .GetGroup("BaseApp")
        ->GetGroup("Preferences")
        ->GetGroup("Mod/Part/Boolean")
        ->GetBool("CheckModel", true);
}
}  // namespace

PROPERTY_SOURCE_ABSTRACT(Part::Boolean, Part::Feature)


Boolean::~Boolean()
{
    std::lock_guard<std::mutex> lock(unrefinedMutex);
    if (unrefinedLast.owner == this) {
        unrefinedLast = UnrefinedResult();
    }
}

Boolean::Boolean()
{
    ADD_PROPERTY(Base, (nullptr));
    ADD_PROPERTY(Tool, (nullptr));
    ADD_PROPERTY_TYPE(
        History,
        (ShapeHistory()),
        "Boolean",
        (App::PropertyType)(App::Prop_Output | App::Prop_Transient | App::Prop_Hidden),
        "Shape history"
    );
    History.setSize(0);

    ADD_PROPERTY_TYPE(
        Refine,
        (0),
        "Boolean",
        (App::PropertyType)(App::Prop_None),
        "Refine shape (clean up redundant edges) after this boolean operation"
    );

    this->Refine.setValue(getRefineModelParameter());
    ADD_PROPERTY_TYPE(
        RefineSkipped,
        (false),
        "Boolean",
        (App::PropertyType)(App::Prop_Output | App::Prop_ReadOnly),
        "True when Refine is on but refining made the shape invalid, so the unrefined result is shown"
    );
}

short Boolean::mustExecute() const
{
    if (Base.getValue() && Tool.getValue()) {
        if (Base.isTouched()) {
            return 1;
        }
        if (Tool.isTouched()) {
            return 1;
        }
    }
    return 0;
}

const char* Boolean::opCode() const
{
    return Part::OpCodes::Boolean;
}

App::DocumentObjectExecReturn* Boolean::execute()
{
    try {
#if defined(__GNUC__) && defined(FC_OS_LINUX)
        Base::SignalException se;
#endif
        auto base = Base.getValue();
        auto tool = Tool.getValue();

        if (!base || !tool) {
            return new App::DocumentObjectExecReturn("Linked object is not a Part object");
        }
        std::vector<TopoShape> shapes;
        shapes.reserve(2);
        // Now, let's get the TopoDS_Shape
        shapes.push_back(
            Feature::getTopoShape(Base.getValue(), ShapeOption::ResolveLink | ShapeOption::Transform)
        );
        auto BaseShape = shapes[0].getShape();
        if (BaseShape.IsNull()) {
            throw NullShapeException("Base shape is null");
        }
        shapes.push_back(
            Feature::getTopoShape(Tool.getValue(), ShapeOption::ResolveLink | ShapeOption::Transform)
        );
        auto ToolShape = shapes[1].getShape();
        if (ToolShape.IsNull()) {
            throw NullShapeException("Tool shape is null");
        }

        // Section's result also depends on its Approximation property, so it is never reused.
        const bool reusable = std::strcmp(opCode(), Part::OpCodes::Section) != 0;
        const double fuzzy = FuzzyHelper::getBooleanFuzzy();
        const bool checkModel = checkModelParameter();
        TopoShape res(0);
        bool reused = false;
        if (reusable) {
            std::lock_guard<std::mutex> lock(unrefinedMutex);
            reused = unrefinedLast.owner == this && unrefinedLast.op == opCode() && unrefinedLast.fuzzy == fuzzy
                && (unrefinedLast.checked || !checkModel) && sameInput(unrefinedLast.base, shapes[0])
                && sameInput(unrefinedLast.tool, shapes[1]);
            if (reused) {
                res = unrefinedLast.result;
            }
        }
        if (!reused) {
            std::unique_ptr<BRepAlgoAPI_BooleanOperation> mkBool(makeOperation(BaseShape, ToolShape));
            if (!mkBool->IsDone()) {
                // FoamCAD BUG-2503: a Compound of solids (a MultiFuse, a Cut result) is a valid operand; "is not a
                // solid" sent the user to the operands when the kernel failed. Name an operand only when it holds
                // no solid at all, and pass on what the kernel reported.
                std::stringstream error;
                error << "Boolean operation failed";
                std::ostringstream kernel;
                mkBool->DumpErrors(kernel);
                std::string reason = kernel.str();
                while (!reason.empty() && std::isspace(static_cast<unsigned char>(reason.back()))) {
                    reason.pop_back();
                }
                if (!reason.empty()) {
                    error << " (" << reason << ")";
                }
                // FoamCAD BUG-2503: the holed swept skin that failed is valid to BRepCheck, but its first Cut left a
                // vertex with a tolerance of 7977 mm (the sweep folds over itself: the profile reaches 3100 mm inward
                // where the ellipse's radius of curvature is 2500 mm); every later Cut fails on it with only
                // "BOPAlgo_AlertBuilderFailed". Name an operand whose tolerance is out of proportion to its size.
                for (const auto& [shape, owner] : {std::pair(BaseShape, base), std::pair(ToolShape, tool)}) {
                    const double worst = largestTolerance(shape);
                    if (worst > oversizedTolerance(shape)) {
                        error << std::endl << owner->Label.getValue() << " has a vertex or edge tolerance of "
                              << worst << " mm, too large for its size (Check Geometry shows where)";
                    }
                }
                if (!TopExp_Explorer(BaseShape, TopAbs_SOLID).More()) {
                    error << std::endl << base->Label.getValue() << " holds no solid";
                }
                if (!TopExp_Explorer(ToolShape, TopAbs_SOLID).More()) {
                    error << std::endl << tool->Label.getValue() << " holds no solid";
                }
                return new App::DocumentObjectExecReturn(error.str());
            }
            TopoDS_Shape resShape = mkBool->Shape();
            if (resShape.IsNull()) {
                return new App::DocumentObjectExecReturn("Resulting shape is null");
            }

            throwIfInvalidIfCheckModel(resShape, BaseShape.Location());

            res.makeElementShape(*mkBool, shapes, opCode());
            bakeLongLocationChains(res);
            // FoamCAD BUG-2185: a result of operands without a hasher (plain primitives) has none either; it is
            // kept as long as it has no child element map, since Shape.setValue then also leaves its map untouched
            if (reusable && (res.Hasher || !res.hasChildElementMap())) {
                std::lock_guard<std::mutex> lock(unrefinedMutex);
                unrefinedLast = UnrefinedResult {this, opCode(), shapes[0], shapes[1], fuzzy, checkModel, res};
            }
        }
        bool skipped = false;
        if (this->Refine.getValue()) {
            // FoamCAD BUG-5120: as MultiFuse; in full the names doubled at every cut that made a groove wider
            if (!res.Hasher) {
                res.Hasher = getDocument()->getStringHasher();
            }
            TopoShape refined = res.makeElementRefine();
            if (elementRefineIsSound(res, refined, BaseShape.Location())) {
                res = refined;
            }
            else {
                skipped = true;  // BUG-2478: the unrefined result, proven valid above
                reportRefineSkipped(this);
            }
        }
        RefineSkipped.setValue(skipped);
        this->Shape.setValue(res);
        copyMaterial(base);
        return Part::Feature::execute();
    }
    catch (const Base::Exception& e) {
        return new App::DocumentObjectExecReturn(e.what());
    }
    catch (...) {
        return new App::DocumentObjectExecReturn(
            "A fatal error occurred when running boolean operation"
        );
    }
}
