/***************************************************************************
 *   Copyright (c) 2021 Abdullah Tahiri <abdullah.tahiri.yo@gmail.com>     *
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

#include <QCursor>
#include <QLocale>
#include <QRegularExpression>
#include <algorithm>

#include <App/Application.h>
#include <Base/Interpreter.h>
#include <Base/Quantity.h>
#include <Base/UnitsApi.h>
#include <Gui/Application.h>
#include <Gui/CommandT.h>
#include <Gui/Document.h>
#include <Gui/MainWindow.h>
#include <Gui/Notifications.h>
#include <Gui/Selection/Selection.h>
#include <Mod/Sketcher/App/GeometryFacade.h>
#include <Mod/Sketcher/App/SketchObject.h>

#include "DrawSketchHandler.h"
#include "Utils.h"
#include "ViewProviderSketch.h"


using namespace std;
using namespace SketcherGui;
using namespace Sketcher;

bool Sketcher::isCircle(const Part::Geometry& geom)
{
    return geom.is<Part::GeomCircle>();
}

bool Sketcher::isArcOfCircle(const Part::Geometry& geom)
{
    return geom.is<Part::GeomArcOfCircle>();
}

bool Sketcher::isEllipse(const Part::Geometry& geom)
{
    return geom.is<Part::GeomEllipse>();
}

bool Sketcher::isArcOfEllipse(const Part::Geometry& geom)
{
    return geom.is<Part::GeomArcOfEllipse>();
}

bool Sketcher::isLineSegment(const Part::Geometry& geom)
{
    return geom.is<Part::GeomLineSegment>();
}

bool Sketcher::isArcOfHyperbola(const Part::Geometry& geom)
{
    return geom.is<Part::GeomArcOfHyperbola>();
}

bool Sketcher::isArcOfParabola(const Part::Geometry& geom)
{
    return geom.is<Part::GeomArcOfParabola>();
}

bool Sketcher::isBSplineCurve(const Part::Geometry& geom)
{
    return geom.is<Part::GeomBSplineCurve>();
}

bool Sketcher::isPeriodicBSplineCurve(const Part::Geometry& geom)
{
    if (geom.is<Part::GeomBSplineCurve>()) {
        auto* spline = static_cast<const Part::GeomBSplineCurve*>(&geom);
        return spline->isPeriodic();
    }
    return false;
}

bool Sketcher::isPoint(const Part::Geometry& geom)
{
    return geom.is<Part::GeomPoint>();
}

bool Sketcher::isCircleOrArc(const Part::Geometry& geo)
{
    return isCircle(geo) || isArcOfCircle(geo);
};

std::tuple<double, Base::Vector3d> Sketcher::getRadiusCenterCircleArc(const Part::Geometry* geo)
{
    if (isArcOfCircle(*geo)) {
        auto arc = static_cast<const Part::GeomArcOfCircle*>(geo);  // NOLINT
        return std::tuple<double, Base::Vector3d>(arc->getRadius(), arc->getCenter());
    }
    else if (isCircle(*geo)) {
        auto circ = static_cast<const Part::GeomCircle*>(geo);  // NOLINT
        return std::tuple<double, Base::Vector3d>(circ->getRadius(), circ->getCenter());
    }

    THROWM(Base::TypeError, "getRadiusCenterCircleArc - Neither an arc nor a circle")
};

namespace
{
// FoamCAD BUG-4267: Auto Remove Redundants (on by default, D33) took a redundant new constraint or dimension out
// with no word; say what was removed and why.
void removeRedundantsAndSay(Sketcher::SketchObject* obj)
{
    const int removed = obj->autoRemoveRedundants();
    if (removed > 0) {
        Gui::TranslatedUserWarning(
            obj,
            QObject::tr("Redundant constraint removed"),
            QObject::tr("%n constraint(s) removed: they repeat what the other constraints already fix "
                        "(Auto remove redundants is on).",
                        nullptr,
                        removed)
        );
    }
}
}  // namespace

bool SketcherGui::tryAutoRecompute(Sketcher::SketchObject* obj, bool& autoremoveredundants)
{
    ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Sketcher"
    );
    bool autoRecompute = hGrp->GetBool("AutoRecompute", false);
    bool autoRemoveRedundants = hGrp->GetBool("AutoRemoveRedundants", false);

    // We need to make sure the solver has right redundancy information before trying to remove the
    // redundants. for example if a non-driving constraint has been added.
    if (autoRemoveRedundants && autoRecompute) {
        obj->solve();
    }

    if (autoRemoveRedundants) {
        removeRedundantsAndSay(obj);
    }

    if (autoRecompute) {
        Gui::Command::updateActive();
    }

    autoremoveredundants = autoRemoveRedundants;

    return autoRecompute;
}

bool SketcherGui::tryAutoRecompute(Sketcher::SketchObject* obj)
{
    bool autoremoveredundants;

    return tryAutoRecompute(obj, autoremoveredundants);
}

void SketcherGui::tryAutoRecomputeIfNotSolve(Sketcher::SketchObject* obj)
{
    bool autoremoveredundants;

    if (!tryAutoRecompute(obj, autoremoveredundants)) {
        obj->solve();

        if (autoremoveredundants) {
            removeRedundantsAndSay(obj);
        }
    }
}

// FoamCAD BUG-4257: about 40 constraint commands called commitCommand() and then tryAutoRecompute, whose Auto
// Remove Redundants deleted a redundant new constraint outside any transaction, so the committed undo step
// changed nothing. The edited sketch's constraint count is recorded when the document's transaction opens
// (before its first change); at the commit, redundant constraints are removed inside the command, and a
// command whose every new constraint is redundant is aborted and refused like a repeated dimension (BUG-4267).
namespace
{
struct TransactionSnapshot
{
    const App::Document* doc = nullptr;  // compared only, never dereferenced
    std::string sketch;
    int constraints = -1;
};

TransactionSnapshot& transactionSnapshot()
{
    static TransactionSnapshot snapshot;
    return snapshot;
}

void forgetSnapshot(const App::Document& doc)
{
    if (transactionSnapshot().doc == &doc) {
        transactionSnapshot() = TransactionSnapshot();
    }
}
}  // namespace

void SketcherGui::watchConstraintTransactions()
{
    static bool connected = false;
    if (connected) {
        return;
    }
    connected = true;
    App::GetApplication().signalOpenTransaction.connect([](const App::Document& doc, std::string) {
        forgetSnapshot(doc);
        Gui::Document* guiDoc = Gui::Application::Instance
            ? Gui::Application::Instance->getDocument(&doc) : nullptr;
        auto vp = guiDoc ? dynamic_cast<ViewProviderSketch*>(guiDoc->getInEdit()) : nullptr;
        Sketcher::SketchObject* sketch = vp ? vp->getSketchObject() : nullptr;
        if (sketch && sketch->getDocument() == &doc && sketch->isAttachedToDocument()) {
            transactionSnapshot() = {&doc, sketch->getNameInDocument(), sketch->Constraints.getSize()};
        }
    });
    App::GetApplication().signalCommitTransaction.connect(forgetSnapshot);
    App::GetApplication().signalAbortTransaction.connect(forgetSnapshot);
}

void SketcherGui::commitConstraintCommand(Sketcher::SketchObject* obj)
{
    ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Sketcher"
    );
    const TransactionSnapshot snapshot = transactionSnapshot();
    if (hGrp->GetBool("AutoRemoveRedundants", false) && Gui::Command::hasPendingCommand()
        && snapshot.doc == obj->getDocument() && obj->isAttachedToDocument()
        && snapshot.sketch == obj->getNameInDocument()) {
        obj->solve();
        const std::vector<int>& redundant = obj->getLastRedundant();  // 1-based
        const int before = snapshot.constraints;
        const int added = obj->Constraints.getSize() - before;
        const bool onlyNewOnes = !redundant.empty()
            && std::all_of(redundant.begin(), redundant.end(), [before](int i) { return i > before; });
        if (onlyNewOnes && added > 0 && static_cast<int>(redundant.size()) == added) {
            Gui::Command::abortCommand();
            obj->solve();
            tryAutoRecompute(obj);
            const QString text = QObject::tr(
                "The constraint was not added: it repeats what the other constraints already fix.");
            Gui::TranslatedUserWarning(obj, QObject::tr("Constraint not added"), text);
            if (auto window = Gui::getMainWindow()) {
                window->setProperty("foamcadRefusal", text);
            }
            return;
        }
        if (!redundant.empty()) {
            removeRedundantsAndSay(obj);  // inside the command: one undo step, undone with it
        }
    }
    Gui::Command::commitCommand();
    tryAutoRecompute(obj);
}

std::string SketcherGui::getStrippedPythonExceptionString(const Base::Exception& e)
{
    std::string msg = e.what();

    if (msg.length() > 26 && msg.substr(0, 26) == "FoamCAD exception thrown (") {
        return msg.substr(26, msg.length() - 27);
    }
    else {
        return msg;
    }
}

bool SketcherGui::ReleaseHandler(Gui::Document* doc)
{
    if (doc) {
        if (doc->getInEdit() && doc->getInEdit()->isDerivedFrom<SketcherGui::ViewProviderSketch>()) {
            SketcherGui::ViewProviderSketch* vp = static_cast<SketcherGui::ViewProviderSketch*>(
                doc->getInEdit()
            );

            if (static_cast<SketcherGui::ViewProviderSketch*>(doc->getInEdit())->getSketchMode()
                == ViewProviderSketch::STATUS_SKETCH_UseHandler) {

                vp->purgeHandler();
                return true;
            }
        }
    }
    return false;
}

void SketcherGui::getIdsFromName(
    const std::string& name,
    const Sketcher::SketchObject* Obj,
    int& GeoId,
    PointPos& PosId
)
{
    GeoId = GeoEnum::GeoUndef;
    PosId = Sketcher::PointPos::none;

    if (name.size() > 4 && name.substr(0, 4) == "Edge") {
        GeoId = std::atoi(name.substr(4, 4000).c_str()) - 1;
    }
    else if (name.size() == 9 && name.substr(0, 9) == "RootPoint") {
        GeoId = Sketcher::GeoEnum::RtPnt;
        PosId = Sketcher::PointPos::start;
    }
    else if (name.size() == 6 && name.substr(0, 6) == "H_Axis") {
        GeoId = Sketcher::GeoEnum::HAxis;
    }
    else if (name.size() == 6 && name.substr(0, 6) == "V_Axis") {
        GeoId = Sketcher::GeoEnum::VAxis;
    }
    else if (name.size() > 12 && name.substr(0, 12) == "ExternalEdge") {
        GeoId = Sketcher::GeoEnum::RefExt + 1 - std::atoi(name.substr(12, 4000).c_str());
    }
    else if (name.size() > 6 && name.substr(0, 6) == "Vertex") {
        int VtId = std::atoi(name.substr(6, 4000).c_str()) - 1;
        Obj->getGeoVertexIndex(VtId, GeoId, PosId);
    }
}

std::vector<int> SketcherGui::getGeoIdsOfEdgesFromNames(
    const Sketcher::SketchObject* Obj,
    const std::vector<std::string>& names
)
{
    std::vector<int> geoids;

    for (const auto& name : names) {
        if (name.size() > 4 && name.substr(0, 4) == "Edge") {
            geoids.push_back(std::atoi(name.substr(4, 4000).c_str()) - 1);
        }
        else if (name.size() > 12 && name.substr(0, 12) == "ExternalEdge") {
            geoids.push_back(Sketcher::GeoEnum::RefExt + 1 - std::atoi(name.substr(12, 4000).c_str()));
        }
        else if (name.size() > 6 && name.substr(0, 6) == "Vertex") {
            int VtId = std::atoi(name.substr(6, 4000).c_str()) - 1;
            int GeoId;
            Sketcher::PointPos PosId;
            Obj->getGeoVertexIndex(VtId, GeoId, PosId);
            const Part::Geometry* geo = Obj->getGeometry(GeoId);
            if (geo->is<Part::GeomPoint>()) {
                geoids.push_back(GeoId);
            }
        }
    }

    return geoids;
}

bool SketcherGui::checkBothExternal(int GeoId1, int GeoId2)
{
    if (GeoId1 == GeoEnum::GeoUndef || GeoId2 == GeoEnum::GeoUndef) {
        return false;
    }
    else {
        return (GeoId1 < 0 && GeoId2 < 0);
    }
}

bool SketcherGui::isPointOrSegmentFixed(const Sketcher::SketchObject* Obj, int GeoId)
{
    const std::vector<Sketcher::Constraint*>& vals = Obj->Constraints.getValues();

    if (GeoId == GeoEnum::GeoUndef) {
        return false;
    }
    else {
        return checkConstraint(vals, Sketcher::Block, GeoId, Sketcher::PointPos::none)
            || GeoId <= Sketcher::GeoEnum::RtPnt;
    }
}

bool SketcherGui::areBothPointsOrSegmentsFixed(const Sketcher::SketchObject* Obj, int GeoId1, int GeoId2)
{
    const std::vector<Sketcher::Constraint*>& vals = Obj->Constraints.getValues();

    if (GeoId1 == GeoEnum::GeoUndef || GeoId2 == GeoEnum::GeoUndef) {
        return false;
    }
    else {
        return (
            (checkConstraint(vals, Sketcher::Block, GeoId1, Sketcher::PointPos::none)
             || GeoId1 <= Sketcher::GeoEnum::RtPnt)
            && (checkConstraint(vals, Sketcher::Block, GeoId2, Sketcher::PointPos::none)
                || GeoId2 <= Sketcher::GeoEnum::RtPnt)
        );
    }
}

bool SketcherGui::areAllPointsOrSegmentsFixed(
    const Sketcher::SketchObject* Obj,
    int GeoId1,
    int GeoId2,
    int GeoId3
)
{
    const std::vector<Sketcher::Constraint*>& vals = Obj->Constraints.getValues();

    if (GeoId1 == GeoEnum::GeoUndef || GeoId2 == GeoEnum::GeoUndef || GeoId3 == GeoEnum::GeoUndef) {
        return false;
    }
    else {
        return (
            (checkConstraint(vals, Sketcher::Block, GeoId1, Sketcher::PointPos::none)
             || GeoId1 <= Sketcher::GeoEnum::RtPnt)
            && (checkConstraint(vals, Sketcher::Block, GeoId2, Sketcher::PointPos::none)
                || GeoId2 <= Sketcher::GeoEnum::RtPnt)
            && (checkConstraint(vals, Sketcher::Block, GeoId3, Sketcher::PointPos::none)
                || GeoId3 <= Sketcher::GeoEnum::RtPnt)
        );
    }
}

bool SketcherGui::isSimpleVertex(const Sketcher::SketchObject* Obj, int GeoId, PointPos PosId)
{
    if (PosId == Sketcher::PointPos::start
        && (GeoId == Sketcher::GeoEnum::HAxis || GeoId == Sketcher::GeoEnum::VAxis)) {
        return true;
    }
    const Part::Geometry* geo = Obj->getGeometry(GeoId);
    if (geo->is<Part::GeomPoint>()) {
        return true;
    }
    else if (PosId == Sketcher::PointPos::mid) {
        return true;
    }
    else {
        return false;
    }
}

bool SketcherGui::isBsplineKnot(const Sketcher::SketchObject* Obj, int GeoId)
{
    auto gf = Obj->getGeometryFacade(GeoId);
    return (gf && gf->getInternalType() == Sketcher::InternalType::BSplineKnotPoint);
}

bool SketcherGui::isBsplineKnotOrEndPoint(
    const Sketcher::SketchObject* Obj,
    int GeoId,
    Sketcher::PointPos PosId
)
{
    // check first using geometry facade
    if (isBsplineKnot(Obj, GeoId)) {
        return true;
    }

    const Part::Geometry* geo = Obj->getGeometry(GeoId);
    // end points of B-Splines are also knots
    if (geo && geo->is<Part::GeomBSplineCurve>()
        && (PosId == Sketcher::PointPos::start || PosId == Sketcher::PointPos::end)) {
        return true;
    }

    return false;
}

bool SketcherGui::IsPointAlreadyOnCurve(
    int GeoIdCurve,
    int GeoIdPoint,
    Sketcher::PointPos PosIdPoint,
    Sketcher::SketchObject* Obj
)
{
    // This func is a "smartness" behind three-element tangent-, perp.- and angle-via-point.
    // We want to find out, if the point supplied by user is already on
    //  both of the curves. If not, necessary point-on-object constraints
    //  are to be added automatically.
    // Simple geometric test seems to be the best, because a point can be
    //  constrained to a curve in a number of ways (e.g. it is an endpoint of an
    //  arc, or is coincident to endpoint of an arc, or it is an endpoint of an
    //  ellipse's major diameter line). Testing all those possibilities is way
    //  too much trouble, IMO(DeepSOIC).
    //  One exception: check for knots on their B-splines, at least until point on B-spline is
    //  implemented. (Ajinkya)
    if (isBsplineKnot(Obj, GeoIdPoint)) {
        const Part::Geometry* geoCurve = Obj->getGeometry(GeoIdCurve);
        if (geoCurve->is<Part::GeomBSplineCurve>()) {
            const std::vector<Constraint*>& constraints = Obj->Constraints.getValues();
            for (const auto& constraint : constraints) {
                if (constraint->Type == Sketcher::ConstraintType::InternalAlignment
                    && constraint->First == GeoIdPoint && constraint->Second == GeoIdCurve) {
                    return true;
                }
            }
        }
    }

    Base::Vector3d p = Obj->getPoint(GeoIdPoint, PosIdPoint);
    return Obj->isPointOnCurve(GeoIdCurve, p.x, p.y);
}

bool SketcherGui::isBsplinePole(const Part::Geometry* geo)
{
    auto gf = GeometryFacade::getFacade(geo);

    if (gf) {
        return gf->getInternalType() == InternalType::BSplineControlPoint;
    }

    THROWM(Base::ValueError, "Null geometry in isBsplinePole - please report")
}

bool SketcherGui::isBsplinePole(const Sketcher::SketchObject* Obj, int GeoId)
{

    auto geom = Obj->getGeometry(GeoId);

    return isBsplinePole(geom);
}

bool SketcherGui::checkConstraint(
    const std::vector<Sketcher::Constraint*>& vals,
    ConstraintType type,
    int geoid,
    PointPos pos
)
{
    for (std::vector<Sketcher::Constraint*>::const_iterator itc = vals.begin(); itc != vals.end();
         ++itc) {
        if ((*itc)->Type == type && (*itc)->First == geoid && (*itc)->FirstPos == pos) {
            return true;
        }
    }

    return false;
}

/* helper functions ======================================================*/

// Return counter-clockwise angle from horizontal out of p1 to p2 in radians.
double SketcherGui::GetPointAngle(const Base::Vector2d& p1, const Base::Vector2d& p2)
{
    double dX = p2.x - p1.x;
    double dY = p2.y - p1.y;
    return dY >= 0 ? atan2(dY, dX) : atan2(dY, dX) + 2 * std::numbers::pi;
}

// Set the two points on circles at minimal distance
// in concentric case set points on relative X axis
void SketcherGui::GetCirclesMinimalDistance(
    const Part::Geometry* geom1,
    const Part::Geometry* geom2,
    Base::Vector3d& point1,
    Base::Vector3d& point2
)
{
    // This will throw if geom1 or geom2 are not circles or arcs
    auto [radius1, center1] = getRadiusCenterCircleArc(geom1);
    auto [radius2, center2] = getRadiusCenterCircleArc(geom2);

    point1 = center1;
    point2 = center2;

    Base::Vector3d v = point2 - point1;
    double length = v.Length();

    if (length == 0) {  // concentric case
        point1.x += radius1;
        point2.x += radius2;
    }
    else {
        v = v.Normalize();
        if (length <= std::max(radius1, radius2)) {  // inner case
            if (radius1 > radius2) {
                point1 += v * radius1;
                point2 += v * radius2;
            }
            else {
                point1 += -v * radius1;
                point2 += -v * radius2;
            }
        }
        else {  // outer case
            point1 += v * radius1;
            point2 += -v * radius2;
        }
    }
}

void SketcherGui::ActivateHandler(Gui::Document* doc, std::unique_ptr<DrawSketchHandler> handler)
{
    if (doc) {
        if (doc->getInEdit() && doc->getInEdit()->isDerivedFrom<SketcherGui::ViewProviderSketch>()) {
            SketcherGui::ViewProviderSketch* vp = static_cast<SketcherGui::ViewProviderSketch*>(
                doc->getInEdit()
            );
            vp->purgeHandler();
            vp->activateHandler(std::move(handler));
        }
    }
}

bool SketcherGui::isSketchInEdit(Gui::Document* doc)
{
    if (doc) {
        // checks if a Sketch Viewprovider is in Edit and is in no special mode
        auto* vp = dynamic_cast<SketcherGui::ViewProviderSketch*>(doc->getInEdit());
        return (vp != nullptr && vp->isInEditMode());
    }
    return false;
}

bool SketcherGui::isCommandActive(Gui::Document* doc)
{
    if (isSketchInEdit(doc)) {
        auto mode = static_cast<SketcherGui::ViewProviderSketch*>(doc->getInEdit())->getSketchMode();

        if (mode == ViewProviderSketch::STATUS_NONE
            || mode == ViewProviderSketch::STATUS_SKETCH_UseHandler) {
            return true;
        }
    }

    return false;
}

bool SketcherGui::isCommandNeedingConstraintActive(Gui::Document* doc)
{
    if (!isCommandActive(doc)) {
        return false;
    }

    std::vector<Gui::SelectionObject> sel = Gui::Selection().getSelectionEx(
        doc->getDocument()->getName(),
        Sketcher::SketchObject::getClassTypeId()
    );
    if (sel.size() == 1) {
        for (const std::string& name : sel[0].getSubNames()) {
            if (name.starts_with("Constraint")) {
                return true;
            }
        }
    }
    return false;
}

bool SketcherGui::isCommandNeedingGeometryActive(Gui::Document* doc)
{
    if (!isCommandActive(doc)) {
        return false;
    }

    std::vector<Gui::SelectionObject> sel = Gui::Selection().getSelectionEx(
        doc->getDocument()->getName(),
        Sketcher::SketchObject::getClassTypeId()
    );
    if (sel.size() == 1) {
        auto* Obj = static_cast<Sketcher::SketchObject*>(sel[0].getObject());
        for (const std::string& name : sel[0].getSubNames()) {
            int geoId {GeoEnum::GeoUndef};
            PointPos posId {PointPos::none};
            getIdsFromName(name, Obj, geoId, posId);

            if (geoId != GeoEnum::GeoUndef) {
                return true;
            }
        }
    }
    return false;
}

bool SketcherGui::isCommandNeedingBSplineActive(Gui::Document* doc)
{
    if (!isCommandActive(doc)) {
        return false;
    }

    std::vector<Gui::SelectionObject> sel = Gui::Selection().getSelectionEx(
        doc->getDocument()->getName(),
        Sketcher::SketchObject::getClassTypeId()
    );
    if (sel.size() == 1) {
        auto* Obj = static_cast<Sketcher::SketchObject*>(sel[0].getObject());
        for (const std::string& name : sel[0].getSubNames()) {

            int geoId {GeoEnum::GeoUndef};
            PointPos posId {PointPos::none};
            getIdsFromName(name, Obj, geoId, posId);

            if (geoId != GeoEnum::GeoUndef) {
                const Part::Geometry* geo = Obj->getGeometry(geoId);

                if (geo && geo->is<Part::GeomBSplineCurve>()) {
                    return true;
                }
            }
        }
    }
    return false;
}

SketcherGui::ViewProviderSketch* SketcherGui::getInactiveHandlerEditModeSketchViewProvider(
    Gui::Document* doc
)
{
    if (doc) {
        return dynamic_cast<SketcherGui::ViewProviderSketch*>(doc->getInEdit());
    }

    return nullptr;
}

SketcherGui::ViewProviderSketch* SketcherGui::getInactiveHandlerEditModeSketchViewProvider()
{
    Gui::Document* doc = Gui::Application::Instance->activeDocument();

    return getInactiveHandlerEditModeSketchViewProvider(doc);
}

void SketcherGui::removeRedundantHorizontalVertical(
    Sketcher::SketchObject* psketch,
    std::vector<AutoConstraint>& sug1,
    std::vector<AutoConstraint>& sug2
)
{
    if (sug1.empty() || sug2.empty()) {
        return;
    }

    bool rmvhorvert = false;

    // we look for:
    // 1. Coincident to external on both endpoints
    // 2. Coincident in one endpoint to origin and pointonobject/tangent to an axis on the other
    auto detectredundant =
        [psketch](std::vector<AutoConstraint>& sug, bool& ext, bool& orig, bool& axis) {
            ext = false;
            orig = false;
            axis = false;

            for (auto& it : sug) {
                if (it.Type == Sketcher::Coincident && !ext) {
                    const std::map<int, Sketcher::PointPos> coincidents
                        = psketch->getAllCoincidentPoints(it.GeoId, it.PosId);

                    if (!coincidents.empty()) {
                        // the keys are ordered, so if the first is negative, it is coincident
                        // with external
                        ext = coincidents.begin()->first < 0;

                        std::map<int, Sketcher::PointPos>::const_iterator geoId1iterator;

                        geoId1iterator = coincidents.find(-1);

                        if (geoId1iterator != coincidents.end()) {
                            if ((*geoId1iterator).second == Sketcher::PointPos::start) {
                                orig = true;
                            }
                        }
                    }
                    else {  // it may be that there is no constraint at all, but there is
                            // external geometry
                        ext = it.GeoId < 0;
                        orig = (it.GeoId == -1 && it.PosId == Sketcher::PointPos::start);
                    }
                }
                else if (it.Type == Sketcher::PointOnObject && !axis) {
                    axis
                        = ((it.GeoId == -1 && it.PosId == Sketcher::PointPos::none)
                           || (it.GeoId == -2 && it.PosId == Sketcher::PointPos::none));
                }
            }
        };

    bool firstext = false, secondext = false, firstorig = false, secondorig = false,
         firstaxis = false, secondaxis = false;

    detectredundant(sug1, firstext, firstorig, firstaxis);
    detectredundant(sug2, secondext, secondorig, secondaxis);


    rmvhorvert
        = ((firstext && secondext) ||    // coincident with external on both endpoints
           (firstorig && secondaxis) ||  // coincident origin and point on object on other
           (secondorig && firstaxis));

    if (rmvhorvert) {
        for (std::vector<AutoConstraint>::reverse_iterator it = sug2.rbegin(); it != sug2.rend();
             ++it) {
            if ((*it).Type == Sketcher::Horizontal || (*it).Type == Sketcher::Vertical) {
                sug2.erase(std::next(it).base());
                it = sug2.rbegin();  // erase invalidates the iterator
            }
        }
    }
}

void SketcherGui::ConstraintToAttachment(
    Sketcher::GeoElementId element,
    Sketcher::GeoElementId attachment,
    double distance,
    App::DocumentObject* obj
)
{
    if (distance == 0.) {

        if (attachment.isCurve()) {
            Gui::cmdAppObjectArgs(
                obj,
                "addConstraint(Sketcher.Constraint('PointOnObject',%d,%d,%d)) ",
                element.GeoId,
                element.posIdAsInt(),
                attachment.GeoId
            );
        }
        else {
            Gui::cmdAppObjectArgs(
                obj,
                "addConstraint(Sketcher.Constraint('Coincident',%d,%d,%d,%d)) ",
                element.GeoId,
                element.posIdAsInt(),
                attachment.GeoId,
                attachment.posIdAsInt()
            );
        }
    }
    else {
        if (attachment == Sketcher::GeoElementId::VAxis) {
            Gui::cmdAppObjectArgs(
                obj,
                "addConstraint(Sketcher.Constraint('DistanceX',%d,%d,%.17g)) ",
                element.GeoId,
                element.posIdAsInt(),
                distance
            );
        }
        else if (attachment == Sketcher::GeoElementId::HAxis) {
            Gui::cmdAppObjectArgs(
                obj,
                "addConstraint(Sketcher.Constraint('DistanceY',%d,%d,%.17g)) ",
                element.GeoId,
                element.posIdAsInt(),
                distance
            );
        }
    }
}

void SketcherGui::ConstraintLineByAngle(int geoId, double angle, App::DocumentObject* obj)
{
    using std::numbers::pi;

    if (fabs(std::remainder(angle, pi)) < Precision::Confusion()) {
        Gui::cmdAppObjectArgs(obj, "addConstraint(Sketcher.Constraint('Horizontal',%d)) ", geoId);
    }
    else if (fabs(std::remainder(angle, pi / 2)) < Precision::Confusion()) {
        Gui::cmdAppObjectArgs(obj, "addConstraint(Sketcher.Constraint('Vertical',%d)) ", geoId);
    }
    else {
        Gui::cmdAppObjectArgs(
            obj,
            "addConstraint(Sketcher.Constraint('Angle',%d,%d,%.17g)) ",
            Sketcher::GeoEnum::HAxis,
            geoId,
            angle
        );
    }
}

void SketcherGui::Constraint2LinesByAngle(int geoId1, int geoId2, double angle, App::DocumentObject* obj)
{
    using std::numbers::pi;
    double angleModPi = std::fmod(angle, pi);
    double angleModHalfPi = std::fmod(angle, pi / 2);

    if (fabs(angleModPi) < Precision::Confusion()) {
        Gui::cmdAppObjectArgs(obj, "addConstraint(Sketcher.Constraint('Parallel',%d,%d)) ", geoId1, geoId2);
    }
    else if (fabs(angleModHalfPi) < Precision::Confusion()) {
        Gui::cmdAppObjectArgs(
            obj,
            "addConstraint(Sketcher.Constraint('Perpendicular',%d,%d)) ",
            geoId1,
            geoId2
        );
    }
    else {
        Gui::cmdAppObjectArgs(
            obj,
            "addConstraint(Sketcher.Constraint('Angle',%d,%d,%.17g)) ",
            geoId1,
            geoId2,
            angle
        );
    }
}

// convenience functions for cursor display
bool SketcherGui::hideUnits()
{
    Base::Reference<ParameterGrp> hGrp = App::GetApplication()
                                             .GetUserParameter()
                                             .GetGroup("BaseApp")
                                             ->GetGroup("Preferences")
                                             ->GetGroup("Mod/Sketcher");
    return hGrp->GetBool("HideUnits", false);
}

bool SketcherGui::showCursorCoords()
{
    Base::Reference<ParameterGrp> hGrp = App::GetApplication()
                                             .GetUserParameter()
                                             .GetGroup("BaseApp")
                                             ->GetGroup("Preferences")
                                             ->GetGroup("Mod/Sketcher");
    return hGrp->GetBool("ShowCursorCoords", true);  // true for testing. set to false for prod.
}

bool SketcherGui::useSystemDecimals()
{
    Base::Reference<ParameterGrp> hGrp = App::GetApplication()
                                             .GetUserParameter()
                                             .GetGroup("BaseApp")
                                             ->GetGroup("Preferences")
                                             ->GetGroup("Mod/Sketcher");
    return hGrp->GetBool("UseSystemDecimals", true);
}

// convert value to display format %0.[digits]f. Units are displayed if
// preference "ShowUnits" is true, or if the unit schema in effect uses
// multiple units (ex. Ft/In). Digits parameter is ignored for multi-unit
// schemata
// TODO:: if the user string is delivered in 1.23e45 format, this might not work
//        correctly.
std::string SketcherGui::lengthToDisplayFormat(double value, int digits)
{
    Base::Quantity asQuantity;
    asQuantity.setValue(value);
    asQuantity.setUnit(Base::Unit::Length);
    std::string userString = asQuantity.getUserString();
    if (Base::UnitsApi::isMultiUnitLength() || (!hideUnits() && useSystemDecimals())) {
        // just return the user string
        return userString;
    }

    // find the unit of measure
    double factor = 1.0;
    std::string unitString;
    std::string translate = Base::UnitsApi::schemaTranslate(asQuantity, factor, unitString);
    std::string unitPart = " " + unitString;

    // get the numeric part of the user string
    QRegularExpression rxNoUnits(QStringLiteral("(.*) \\D*$"));  // text before space + any non
                                                                 // digits at end of string
    QRegularExpressionMatch match = rxNoUnits.match(QString::fromStdString(userString));
    if (!match.hasMatch()) {
        // no units in userString?
        return userString;
    }
    QString matched = match.captured(1);  // matched is the numeric part of user string
    auto smatched = matched.toStdString();
    int dpPos = matched.indexOf(QLocale().decimalPoint());
    if (dpPos < 0) {
        // no decimal separator (ie an integer), return all the digits
        if (!hideUnits()) {
            smatched.append(unitPart);
        }
        return smatched;
    }

    // real number
    if (useSystemDecimals() && hideUnits()) {
        // return just the numeric part of the user string
        return smatched;
    }

    // real number and not using system decimals
    int requiredLength = dpPos + digits + 1;
    if (requiredLength > matched.size()) {
        // just take the whole thing
        requiredLength = matched.size();
    }
    auto numericPart = matched.left(requiredLength).toStdString();
    if (!hideUnits()) {
        numericPart.append(unitPart);
    }
    return numericPart;
}

// convert value to display format %0.[digits]f. Units are always displayed for
// angles - 123.456° or 12°34'56". Digits parameter is ignored for multi-unit
// schemata. Note small differences between this method and lengthToDisplyFormat
// TODO:: if the user string is delivered in 1.23e45 format, this might not work
//        correctly.
std::string SketcherGui::angleToDisplayFormat(double value, int digits)
{
    Base::Quantity asQuantity;
    asQuantity.setValue(value);
    asQuantity.setUnit(Base::Unit::Angle);
    QString qUserString = QString::fromStdString(asQuantity.getUserString());
    if (Base::UnitsApi::isMultiUnitAngle()) {
        // just return the user string
        // Coin SbString doesn't handle utf8 well, so we convert to ascii
        QString schemeMinute = QStringLiteral("\xE2\x80\xB2");  // prime symbol
        QString schemeSecond = QStringLiteral("\xE2\x80\xB3");  // double prime symbol
        QString escapeMinute = QStringLiteral("\'");            // substitute ascii single quote
        QString escapeSecond = QStringLiteral("\"");            // substitute ascii double quote
        QString displayString = qUserString.replace(schemeMinute, escapeMinute);
        displayString = displayString.replace(schemeSecond, escapeSecond);
        return displayString.toStdString();
    }

    // we always use use U+00B0 (°) as the unit of measure for angles in
    // single unit schema.  Will need a change to support rads or grads.
    std::string unitString = "°";
    auto decimalSep = QLocale().decimalPoint();

    // get the numeric part of the user string
    QRegularExpression rxNoUnits(
        QStringLiteral("(\\d*\\%1?\\d*)(\\D*)$").arg(decimalSep)
    );  // number + non digits at end of string
    QRegularExpressionMatch match = rxNoUnits.match(qUserString);
    if (!match.hasMatch()) {
        // no units in userString?
        return qUserString.toStdString();
    }
    QString matched = match.captured(1);  // matched is the numeric part of user string
    int dpPos = matched.indexOf(decimalSep);
    if (dpPos < 0 || useSystemDecimals()) {
        // just the numeric part of the user string + degree symbol
        auto angle = matched.toStdString();
        angle.append(unitString);
        return angle;
    }

    // real number and not using system decimals
    int requiredLength = dpPos + digits + 1;
    if (requiredLength > matched.size()) {
        // just take the whole thing
        requiredLength = matched.size();
    }
    auto numericPart = matched.left(requiredLength).toStdString();
    numericPart.append(unitString);
    return numericPart;
}


bool SketcherGui::areCollinear(
    const Base::Vector2d& p1,
    const Base::Vector2d& p2,
    const Base::Vector2d& p3
)
{
    Base::Vector2d u = p2 - p1;
    Base::Vector2d v = p3 - p2;
    Base::Vector2d w = p1 - p3;

    double uu = u * u;
    double vv = v * v;
    double ww = w * w;

    double eps2 = Precision::SquareConfusion();
    if (uu < eps2 || vv < eps2 || ww < eps2) {
        return true;
    }

    double uv = -(u * v);
    double vw = -(v * w);
    double uw = -(u * w);

    double w0 = (2 * sqrt(abs(uu * ww - uw * uw)) * uw / (uu * ww));
    double w1 = (2 * sqrt(abs(uu * vv - uv * uv)) * uv / (uu * vv));
    double w2 = (2 * sqrt(abs(vv * ww - vw * vw)) * vw / (vv * ww));

    double wx = w0 + w1 + w2;

    if (abs(wx) < Precision::Confusion()) {
        return true;
    }

    return false;
}

int SketcherGui::indexOfGeoId(const std::vector<int>& vec, int elem)
{
    if (elem == GeoEnum::GeoUndef) {
        return GeoEnum::GeoUndef;
    }
    for (size_t i = 0; i < vec.size(); i++) {
        if (vec[i] == elem) {
            return static_cast<int>(i);
        }
    }
    return -1;
}

// FoamCAD (owner decision D33, BUG-3590): first label place for a new dimension.
namespace
{
// The two points a distance label is drawn between, as EditModeConstraintCoinManager takes them.
bool dimensionSpan(const Sketcher::SketchObject* obj,
                   const Sketcher::Constraint* constr,
                   Base::Vector3d& p1,
                   Base::Vector3d& p2)
{
    if (constr->First == GeoEnum::GeoUndef) {
        return false;
    }
    if (constr->SecondPos != PointPos::none) {  // point to point
        p1 = obj->getPoint(constr->First, constr->FirstPos);
        p2 = obj->getPoint(constr->Second, constr->SecondPos);
    }
    else if (constr->Second != GeoEnum::GeoUndef) {  // point to line; circles are left alone
        const Part::Geometry* geo = obj->getGeometry(constr->Second);
        if (constr->FirstPos == PointPos::none || !geo || !isLineSegment(*geo)) {
            return false;
        }
        auto* line = static_cast<const Part::GeomLineSegment*>(geo);
        p1 = obj->getPoint(constr->First, constr->FirstPos);
        p2.ProjectToLine(p1 - line->getStartPoint(), line->getEndPoint() - line->getStartPoint());
        p2 += p1;
    }
    else if (constr->FirstPos != PointPos::none) {  // one point, from the origin
        p1 = Base::Vector3d(0., 0., 0.);
        p2 = obj->getPoint(constr->First, constr->FirstPos);
    }
    else {  // a line's length
        const Part::Geometry* geo = obj->getGeometry(constr->First);
        if (!geo || !isLineSegment(*geo)) {
            return false;
        }
        auto* line = static_cast<const Part::GeomLineSegment*>(geo);
        p1 = line->getStartPoint();
        p2 = line->getEndPoint();
    }
    return true;
}

// Direction of the dimension line, as SoDatumLabel::calculateDistanceGeometry takes it.
bool dimensionDirection(Sketcher::ConstraintType type,
                        const Base::Vector3d& p1,
                        const Base::Vector3d& p2,
                        Base::Vector3d& dir)
{
    if (type == DistanceX) {
        dir = Base::Vector3d(p2.x - p1.x >= 0. ? 1. : -1., 0., 0.);
    }
    else if (type == DistanceY) {
        dir = Base::Vector3d(0., p2.y - p1.y >= 0. ? 1. : -1., 0.);
    }
    else {
        dir = p2 - p1;
        if (dir.Length() < Precision::Confusion()) {
            return false;
        }
        dir.Normalize();
    }
    return true;
}
}  // namespace

void SketcherGui::placeNewDimensionLabel(Sketcher::SketchObject* obj,
                                         int constrId,
                                         float base,
                                         float step)
{
    const std::vector<Sketcher::Constraint*>& constraints = obj->Constraints.getValues();
    if (constrId < 0 || constrId >= static_cast<int>(constraints.size()) || step <= 0.F) {
        return;
    }
    Sketcher::Constraint* constr = constraints[constrId];

    if (constr->Type == Radius || constr->Type == Diameter) {
        constr->LabelDistance = base;
        const Part::Geometry* geo = obj->getGeometry(constr->First);
        if (!geo || !isCircleOrArc(*geo)) {
            return;
        }
        Base::Vector3d centre = std::get<1>(Sketcher::getRadiusCenterCircleArc(geo));
        std::vector<float> taken;
        for (int i = 0; i < constrId; ++i) {
            const Sketcher::Constraint* other = constraints[i];
            if (other->Type != Radius && other->Type != Diameter) {
                continue;
            }
            const Part::Geometry* otherGeo = obj->getGeometry(other->First);
            if (otherGeo && isCircleOrArc(*otherGeo)
                && (std::get<1>(Sketcher::getRadiusCenterCircleArc(otherGeo)) - centre).Length()
                    < Precision::Confusion()) {
                taken.push_back(other->LabelPosition);
            }
        }
        constexpr float turn = 0.35F;  // about 20 degrees between concentric labels
        float angle = constr->LabelPosition;
        for (int tries = 0; tries < 18; ++tries, angle += turn) {
            bool free = true;
            for (float t : taken) {
                float d = std::remainder(angle - t, 2.F * std::numbers::pi_v<float>);
                if (std::fabs(d) < turn * 0.5F) {
                    free = false;
                    break;
                }
            }
            if (free) {
                break;
            }
        }
        constr->LabelPosition = angle;
        return;
    }

    if (constr->Type != Distance && constr->Type != DistanceX && constr->Type != DistanceY) {
        constr->LabelDistance = base;
        return;
    }
    Base::Vector3d p1, p2, dir;
    if (!dimensionSpan(obj, constr, p1, p2) || !dimensionDirection(constr->Type, p1, p2, dir)) {
        constr->LabelDistance = base;
        return;
    }
    Base::Vector3d normal(-dir.y, dir.x, 0.);
    double lo = std::min(p1 * dir, p2 * dir);
    double hi = std::max(p1 * dir, p2 * dir);

    // Lines of the earlier overlapping parallel dimensions, measured along this one's normal.
    std::vector<double> lines;
    for (int i = 0; i < constrId; ++i) {
        const Sketcher::Constraint* other = constraints[i];
        Base::Vector3d q1, q2, otherDir;
        if (other->Type != constr->Type || !dimensionSpan(obj, other, q1, q2)
            || !dimensionDirection(other->Type, q1, q2, otherDir)
            || std::fabs(otherDir.x * dir.y - otherDir.y * dir.x) > 1e-6) {
            continue;
        }
        double otherLo = std::min(q1 * dir, q2 * dir);
        double otherHi = std::max(q1 * dir, q2 * dir);
        if (std::min(hi, otherHi) - std::max(lo, otherLo) <= Precision::Confusion()) {
            continue;  // side by side (a chain) or apart: no clash
        }
        Base::Vector3d otherNormal(-otherDir.y, otherDir.x, 0.);
        double otherLine = q2 * otherNormal + other->LabelDistance;
        lines.push_back((otherNormal * normal) > 0. ? otherLine : -otherLine);
    }

    double origin = p2 * normal;
    float label = base;
    for (int lane = 0; lane < 32; ++lane) {
        label = base + static_cast<float>(lane) * step;
        bool free = true;
        for (double line : lines) {
            if (std::fabs(origin + label - line) < step * 0.5) {
                free = false;
                break;
            }
        }
        if (free) {
            break;
        }
    }
    constr->LabelDistance = label;
}

void SketcherGui::placeNewDimensionLabels(ViewProviderSketch* vp, int first, int last)
{
    Sketcher::SketchObject* obj = vp->getSketchObject();
    if (!obj || first > last) {
        return;
    }
    std::vector<bool> placed(static_cast<size_t>(last - first + 1), false);
    double unitsPerPixel = 0.;
    double fontPixels = 0.;
    vp->getLabelMetrics(unitsPerPixel, fontPixels);
    if (unitsPerPixel > 0. && fontPixels > 0.) {
        // Reason for the Sketcher hook (thin core patch): the label place is written here, inside the
        // draw/dimension tool's own undo step; the layout itself is FoamCAD product logic in Python.
        Base::PyGILStateLocker lock;
        try {
            PyObject* module = PyImport_ImportModule("foamcad.cad.sketch_dimension_layout");
            if (!module) {
                throw Py::Exception();
            }
            Py::Module layout(module, true);
            Py::Tuple args(5);
            args.setItem(0, Py::asObject(obj->getPyObject()));
            args.setItem(1, Py::Long(first));
            args.setItem(2, Py::Long(last));
            args.setItem(3, Py::Float(unitsPerPixel));
            args.setItem(4, Py::Float(fontPixels));
            Py::List places(layout.callMemberFunction("place_new_labels", args));
            const std::vector<Sketcher::Constraint*>& constraints = obj->Constraints.getValues();
            for (const auto& item : places) {
                Py::Tuple place(item);
                int index = static_cast<int>(Py::Long(place[0]));
                if (index < 0 || index >= static_cast<int>(constraints.size())) {
                    continue;
                }
                constraints[index]->LabelDistance = static_cast<float>(Py::Float(place[1]));
                constraints[index]->LabelPosition = static_cast<float>(Py::Float(place[2]));
                if (index >= first && index <= last) {
                    placed[index - first] = true;
                }
            }
        }
        catch (Py::Exception&) {
            Base::PyException e;
            e.reportException();
        }
    }
    const float scale = vp->getScaleFactor();
    const std::vector<Sketcher::Constraint*>& constraints = obj->Constraints.getValues();
    for (int i = first; i <= last && i < static_cast<int>(constraints.size()); ++i) {
        if (!placed[i - first] && constraints[i]->isDimensional()) {
            placeNewDimensionLabel(obj, i, 2.F * scale, 1.5F * scale);
        }
    }
}
