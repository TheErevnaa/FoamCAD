/***************************************************************************
 *   Copyright (c) 2022 Abdullah Tahiri <abdullah.tahiri.yo@gmail.com>     *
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

#ifndef SKETCHERGUI_DrawSketchHandlerExtend_H
#define SKETCHERGUI_DrawSketchHandlerExtend_H

#include <optional>

#include <Gui/BitmapFactory.h>
#include <Gui/Notifications.h>
#include <Gui/Selection/SelectionFilter.h>
#include <Gui/Command.h>
#include <Gui/CommandT.h>
#include <Gui/InputHint.h>

#include <Mod/Sketcher/App/SketchObject.h>

// FoamCAD (BUG-3488): Extend runs on the controller pattern (on-view parameter + tool widget).
#include "DrawSketchDefaultWidgetController.h"
#include "DrawSketchControllableHandler.h"
#include "GeometryCreationMode.h"
#include "Utils.h"
#include "ViewProviderSketch.h"
#include "SnapManager.h"


namespace SketcherGui
{

extern GeometryCreationMode geometryCreationMode;  // defined in CommandCreateGeo.cpp

class ExtendSelection: public Gui::SelectionFilterGate
{
    App::DocumentObject* object;

public:
    explicit ExtendSelection(App::DocumentObject* obj)
        : Gui::SelectionFilterGate(nullPointer())
        , object(obj)
        , disabled(false)
    {}

    bool allow(App::Document* /*pDoc*/, App::DocumentObject* pObj, const char* sSubName) override
    {
        if (pObj != this->object) {
            return false;
        }
        if (Base::Tools::isNullOrEmpty(sSubName)) {
            return false;
        }
        if (disabled) {
            return true;
        }
        std::string element(sSubName);
        if (element.substr(0, 4) == "Edge") {
            int GeoId = std::atoi(element.substr(4, 4000).c_str()) - 1;
            Sketcher::SketchObject* Sketch = static_cast<Sketcher::SketchObject*>(object);
            const Part::Geometry* geom = Sketch->getGeometry(GeoId);
            if (geom->is<Part::GeomLineSegment>() || geom->is<Part::GeomArcOfCircle>()) {
                return true;
            }
        }
        return false;
    }

    void setDisabled(bool isDisabled)
    {
        disabled = isDisabled;
    }

protected:
    bool disabled;
};

// FoamCAD (BUG-3488): controller types. One on-view parameter, the extension (a length for a
// line, an angle in degrees for an arc), owned by the second step.
class DrawSketchHandlerExtend;

using DSHExtendController = DrawSketchDefaultWidgetController<
    DrawSketchHandlerExtend,
    StateMachines::TwoSeekEnd,
    /*PAutoConstraintSize =*/0,
    /*OnViewParametersT =*/OnViewParameters<1>,
    /*WidgetParametersT =*/WidgetParameters<0>,
    /*WidgetCheckboxesT =*/WidgetCheckboxes<0>,
    /*WidgetComboboxesT =*/WidgetComboboxes<0>>;

using DSHExtendControllerBase = DSHExtendController::ControllerBase;

using DrawSketchHandlerExtendBase = DrawSketchControllableHandler<DSHExtendController>;

class DrawSketchHandlerExtend: public DrawSketchHandlerExtendBase
{
    Q_DECLARE_TR_FUNCTIONS(SketcherGui::DrawSketchHandlerExtend)

    // FoamCAD (BUG-3488): the controller specialisations read the handler's state.
    friend DSHExtendController;
    friend DSHExtendControllerBase;

public:
    DrawSketchHandlerExtend()
        : EditCurve(2)
        , BaseGeoId(-1)
        , ExtendFromStart(false)
        , SavedExtendFromStart(false)
        , Increment(0)
    {}

    ~DrawSketchHandlerExtend() override
    {
        Gui::Selection().rmvSelectionGate();
    }

    std::list<Gui::InputHint> getToolHints() const override
    {
        using enum Gui::InputHint::UserInput;

        // FoamCAD (BUG-3488): hints follow the handler state machine.
        return Gui::lookupHints<SelectMode>(
            state(),
            {
                {.state = SelectMode::SeekFirst,
                 .hints =
                     {
                         {tr("%1 pick edge to extend", "Sketcher Extend: hint"), {MouseLeft}},
                     }},
                {.state = SelectMode::SeekSecond,
                 .hints =
                     {
                         {tr("%1 set extension length", "Sketcher Extend: hint"), {MouseLeft}},
                     }},
            });
    }

private:
    // FoamCAD (BUG-3488): the former mouseMove body, run on the position the on-view parameter
    // enforces. A typed value then replaces the computed increment exactly.
    void updateDataAndDrawToPosition(Base::Vector2d onSketchPos) override
    {
        using std::numbers::pi;

        if (state() != SelectMode::SeekSecond) {
            return;
        }

        const Part::Geometry* geom = sketchgui->getSketchObject()->getGeometry(BaseGeoId);
        if (!geom) {
            return;
        }
        if (geom->is<Part::GeomLineSegment>()) {
            const Part::GeomLineSegment* lineSeg = static_cast<const Part::GeomLineSegment*>(geom);
            // project point to the existing curve
            Base::Vector3d start3d = lineSeg->getStartPoint();
            Base::Vector3d end3d = lineSeg->getEndPoint();

            Base::Vector2d startPoint = Base::Vector2d(start3d.x, start3d.y);
            Base::Vector2d endPoint = Base::Vector2d(end3d.x, end3d.y);
            Base::Vector2d recenteredLine = endPoint - startPoint;
            Base::Vector2d recenteredPoint = onSketchPos - startPoint;
            Base::Vector2d projection;
            projection.ProjectToLine(recenteredPoint, recenteredLine);
            if (recenteredPoint.Length() < recenteredPoint.Distance(recenteredLine)) {
                EditCurve[0] = startPoint + projection;
                EditCurve[1] = endPoint;
            }
            else {
                EditCurve[0] = startPoint;
                EditCurve[1] = startPoint + projection;
            }
            /**
             * If in-curve, the intuitive behavior is for the line to shrink an amount from
             * the original click-point.
             *
             * If out-of-curve, the intuitive behavior is for the closest line endpoint to
             * expand.
             */
            bool inCurve
                = (projection.Length() < recenteredLine.Length()
                   && projection.GetAngle(recenteredLine) < 0.1);  // Two possible values here,
                                                                   // pi and 0, but 0.1 is to
                                                                   // avoid floating point
                                                                   // problems.
            if (inCurve) {
                Increment = SavedExtendFromStart ? -1 * projection.Length()
                                                 : projection.Length() - recenteredLine.Length();
                ExtendFromStart = SavedExtendFromStart;
            }
            else {
                ExtendFromStart = onSketchPos.Distance(startPoint) < onSketchPos.Distance(endPoint);
                Increment = ExtendFromStart ? projection.Length()
                                            : projection.Length() - recenteredLine.Length();
            }
            if (typedIncrement) {
                Increment = *typedIncrement;
            }
            drawEdit(EditCurve);
        }
        else if (geom->is<Part::GeomArcOfCircle>()) {
            const Part::GeomArcOfCircle* arc = static_cast<const Part::GeomArcOfCircle*>(geom);
            Base::Vector3d center = arc->getCenter();
            double radius = arc->getRadius();

            double start, end;
            arc->getRange(start, end, true);
            double arcAngle = end - start;

            Base::Vector2d angle = Base::Vector2d(onSketchPos.x - center.x, onSketchPos.y - center.y);
            Base::Vector2d startAngle = Base::Vector2d(cos(start), sin(start));
            Base::Vector2d endAngle = Base::Vector2d(cos(end), sin(end));

            Base::Vector2d arcHalf
                = Base::Vector2d(cos(start + arcAngle / 2.0), sin(start + arcAngle / 2.0));
            double angleToEndAngle = angle.GetAngle(endAngle);
            double angleToStartAngle = angle.GetAngle(startAngle);


            double modStartAngle = start;
            double modArcAngle = end - start;
            bool outOfArc = arcHalf.GetAngle(angle) * 2.0 > arcAngle;
            if (ExtendFromStart) {
                bool isCCWFromStart = crossProduct(angle, startAngle) < 0;
                if (outOfArc) {
                    if (isCCWFromStart) {
                        modStartAngle -= 2 * pi - angleToStartAngle;
                        modArcAngle += 2 * pi - angleToStartAngle;
                    }
                    else {
                        modStartAngle -= angleToStartAngle;
                        modArcAngle += angleToStartAngle;
                    }
                }
                else {
                    if (isCCWFromStart) {
                        modStartAngle += angleToStartAngle;
                        modArcAngle -= angleToStartAngle;
                    }
                    else {
                        modStartAngle += 2 * pi - angleToStartAngle;
                        modArcAngle -= 2 * pi - angleToStartAngle;
                    }
                }
            }
            else {
                bool isCWFromEnd = crossProduct(angle, endAngle) >= 0;
                if (outOfArc) {
                    if (isCWFromEnd) {
                        modArcAngle += 2 * pi - angleToEndAngle;
                    }
                    else {
                        modArcAngle += angleToEndAngle;
                    }
                }
                else {
                    if (isCWFromEnd) {
                        modArcAngle -= angleToEndAngle;
                    }
                    else {
                        modArcAngle -= 2 * pi - angleToEndAngle;
                    }
                }
            }
            Increment = modArcAngle - (end - start);
            if (typedIncrement) {
                Increment = *typedIncrement;
                modArcAngle = arcAngle + Increment;
                modStartAngle = ExtendFromStart ? start - Increment : start;
            }
            for (int i = 0; i < 31; i++) {
                double angle = modStartAngle + i * modArcAngle / 30.0;
                EditCurve[i] = Base::Vector2d(
                    center.x + radius * cos(angle),
                    center.y + radius * sin(angle)
                );
            }
            drawEdit(EditCurve);
        }
        int curveId = getPreselectCurve();
        if (BaseGeoId != curveId) {
            seekAndRenderAutoConstraint(SugConstr, onSketchPos, Base::Vector2d(0.f, 0.f));
        }
    }

    // FoamCAD (BUG-3488): the former releaseButton steps. The first click picks the edge, the
    // second (or a typed value, see computeNextDrawSketchHandlerMode) applies the extension.
    void onButtonPressed(Base::Vector2d onSketchPos) override
    {
        if (state() == SelectMode::SeekFirst) {
            BaseGeoId = getPreselectCurve();
            if (BaseGeoId > -1) {
                const Part::Geometry* geom = sketchgui->getSketchObject()->getGeometry(BaseGeoId);
                if (geom->is<Part::GeomLineSegment>()) {
                    const Part::GeomLineSegment* seg = static_cast<const Part::GeomLineSegment*>(geom);
                    Base::Vector3d start3d = seg->getStartPoint();
                    Base::Vector3d end3d = seg->getEndPoint();
                    Base::Vector2d start = Base::Vector2d(start3d.x, start3d.y);
                    Base::Vector2d end = Base::Vector2d(end3d.x, end3d.y);
                    SavedExtendFromStart = (onSketchPos.Distance(start) < onSketchPos.Distance(end));
                    ExtendFromStart = SavedExtendFromStart;
                }
                else if (geom->is<Part::GeomArcOfCircle>()) {
                    const Part::GeomArcOfCircle* arc = static_cast<const Part::GeomArcOfCircle*>(geom);
                    double start, end;
                    arc->getRange(start, end, true);

                    Base::Vector3d center = arc->getCenter();
                    Base::Vector2d angle
                        = Base::Vector2d(onSketchPos.x - center.x, onSketchPos.y - center.y);
                    double angleToStart = angle.GetAngle(Base::Vector2d(cos(start), sin(start)));
                    double angleToEnd = angle.GetAngle(Base::Vector2d(cos(end), sin(end)));
                    ExtendFromStart = (angleToStart < angleToEnd);  // move start point if closer to
                                                                    // angle than end point
                    EditCurve.resize(31);
                }
                else {
                    BaseGeoId = -1;  // neither a line nor an arc: keep waiting for an edge
                    return;
                }
                filterGate->setDisabled(true);
                // FoamCAD (BUG-3488): rebuild the on-view parameter for the picked edge (length
                // for a line, angle for an arc) before the second step shows it.
                toolWidgetManager.resetControls();
                moveToNextMode();
            }
        }
        else if (state() == SelectMode::SeekSecond) {
            if (fabs(Increment) > Precision::Confusion()) {
                moveToNextMode();  // End: finish() runs executeCommands()
            }
        }
    }

    // FoamCAD (BUG-3488): the "Extend edge" command. BUG-3459 is kept: the auto-constraints join
    // the "Extend edge" transaction, so one Undo reverts the whole extend.
    void executeCommands() override
    {
        try {
            Gui::Command::openCommand(QT_TRANSLATE_NOOP("Command", "Extend edge"));
            Gui::cmdAppObjectArgs(
                sketchgui->getObject(),
                "extend(%d, %f, %d)\n",  // GeoId, increment, PointPos
                BaseGeoId,
                Increment,
                ExtendFromStart ? static_cast<int>(Sketcher::PointPos::start)
                                : static_cast<int>(Sketcher::PointPos::end)
            );

            // constrain chosen point
            // FoamCAD (BUG-3459): auto-constraints join the "Extend edge" transaction, so
            // one Undo reverts the whole extend.
            if (!SugConstr.empty()) {
                DrawSketchHandler::createAutoConstraints(
                    SugConstr,
                    BaseGeoId,
                    (ExtendFromStart) ? Sketcher::PointPos::start : Sketcher::PointPos::end,
                    /*createowncommand=*/false
                );
                SugConstr.clear();
            }
            Gui::Command::commitCommand();
        }
        catch (const Base::Exception&) {
            Gui::NotifyError(
                sketchgui,
                QT_TRANSLATE_NOOP("Notifications", "Error"),
                QT_TRANSLATE_NOOP("Notifications", "Failed to extend edge")
            );
            Gui::Command::abortCommand();
        }
    }

    void createAutoConstraints() override
    {
        // FoamCAD (BUG-3488): none here; executeCommands() adds them inside "Extend edge".
    }

    // FoamCAD (BUG-3488): continuous mode returns to the edge pick, as the old code did.
    void onReset() override
    {
        if (filterGate) {
            filterGate->setDisabled(false);
        }
        BaseGeoId = -1;
        Increment = 0;
        typedIncrement.reset();
        SugConstr.clear();
        EditCurve.clear();
        EditCurve.resize(2);
        toolWidgetManager.resetControls();
    }

    void activated() override
    {
        // FoamCAD (BUG-3488): base activation reads the continuous-mode preference.
        DrawSketchDefaultHandler::activated();
        Gui::Selection().clearSelection();
        Gui::Selection().rmvSelectionGate();
        filterGate = new ExtendSelection(sketchgui->getObject());
        Gui::Selection().addSelectionGate(filterGate);
    }

    std::string getToolName() const override
    {
        return "DSH_Extend";
    }

    QString getCrosshairCursorSVGName() const override
    {
        return QStringLiteral("Sketcher_Pointer_Extension");
    }

    // FoamCAD (BUG-3488): tool widget (stock icon of the Extend command).
    std::unique_ptr<QWidget> createWidget() const override
    {
        return std::make_unique<SketcherToolDefaultWidget>();
    }

    bool isWidgetVisible() const override
    {
        ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
            "User parameter:BaseApp/Preferences/Mod/Sketcher/Tools"
        );
        auto index = hGrp->GetInt("OnViewParameterVisibility", 1);
        return index != 0;
    };

    QPixmap getToolIcon() const override
    {
        return Gui::BitmapFactory().pixmap("Sketcher_Extend");
    }

    QString getToolWidgetText() const override
    {
        return QString(tr("Extend Parameters"));
    }

    // FoamCAD (BUG-3488): true when the picked edge is an arc (the parameter is an angle).
    bool isArcBase() const
    {
        if (BaseGeoId < 0) {
            return false;
        }
        const Part::Geometry* geom = sketchgui->getSketchObject()->getGeometry(BaseGeoId);
        return geom && geom->is<Part::GeomArcOfCircle>();
    }

protected:
    std::vector<Base::Vector2d> EditCurve;
    int BaseGeoId;
    ExtendSelection* filterGate = nullptr;
    bool ExtendFromStart;  // if true, extend from start, else extend from end (circle only)
    bool SavedExtendFromStart;
    double Increment;
    std::vector<AutoConstraint> SugConstr;
    // FoamCAD (BUG-3488): the typed extension (radians for an arc), when the parameter is set.
    std::optional<double> typedIncrement;

private:
    int crossProduct(Base::Vector2d& vec1, Base::Vector2d& vec2)
    {
        return vec1.x * vec2.y - vec1.y * vec2.x;
    }
};

// FoamCAD (BUG-3488): controller specialisations for Extend.
template<>
auto DSHExtendControllerBase::getState(int labelindex) const
{
    switch (labelindex) {
        case OnViewParameter::First:
            return SelectMode::SeekSecond;
            break;
        default:
            THROWM(Base::ValueError, "Label index without an associated machine state")
    }
}

template<>
void DSHExtendController::configureToolWidget()
{
    if (handler->isArcBase()) {
        onViewParameters[OnViewParameter::First]->setLabelType(
            Gui::SoDatumLabel::ANGLE,
            Gui::EditableDatumLabel::Function::Dimensioning
        );
    }
    else {
        onViewParameters[OnViewParameter::First]->setLabelType(
            Gui::SoDatumLabel::DISTANCE,
            Gui::EditableDatumLabel::Function::Dimensioning
        );
    }
}

template<>
void DSHExtendControllerBase::doEnforceControlParameters(Base::Vector2d& onSketchPos)
{
    handler->typedIncrement.reset();

    if (handler->state() != SelectMode::SeekSecond || handler->BaseGeoId < 0) {
        return;
    }

    auto& firstParam = onViewParameters[OnViewParameter::First];
    if (!firstParam->isSet) {
        return;
    }

    const Part::Geometry* geom = handler->sketchgui->getSketchObject()->getGeometry(
        handler->BaseGeoId
    );
    if (!geom) {
        return;
    }

    double value = firstParam->getValue();

    if (geom->is<Part::GeomLineSegment>()) {
        auto* seg = static_cast<const Part::GeomLineSegment*>(geom);
        Base::Vector2d start(seg->getStartPoint().x, seg->getStartPoint().y);
        Base::Vector2d end(seg->getEndPoint().x, seg->getEndPoint().y);
        double length = (end - start).Length();
        if (length < Precision::Confusion()) {
            return;
        }
        Base::Vector2d u = (end - start) / length;

        // zero, or a shrink that would consume the whole line, is refused
        if (fabs(value) < Precision::Confusion() || value <= -length + Precision::Confusion()) {
            if (firstParam->hasFinishedEditing) {
                unsetOnViewParameter(firstParam.get());
            }
            return;
        }

        if (value >= 0) {
            onSketchPos = handler->ExtendFromStart ? start - u * value : end + u * value;
        }
        else {
            // shrink from the end that was picked, as the pointer does inside the line
            onSketchPos = handler->SavedExtendFromStart ? start - u * value : end + u * value;
        }
        handler->typedIncrement = value;
    }
    else if (geom->is<Part::GeomArcOfCircle>()) {
        auto* arc = static_cast<const Part::GeomArcOfCircle*>(geom);
        double start, end;
        arc->getRange(start, end, true);
        double arcAngle = end - start;
        double inc = Base::toRadians(value);

        // the extended arc must keep a positive sweep below a full turn
        if (fabs(inc) < Precision::Confusion() || arcAngle + inc <= Precision::Confusion()
            || arcAngle + inc >= 2 * std::numbers::pi - Precision::Confusion()) {
            if (firstParam->hasFinishedEditing) {
                unsetOnViewParameter(firstParam.get());
            }
            return;
        }

        Base::Vector3d center = arc->getCenter();
        double radius = arc->getRadius();
        double a = handler->ExtendFromStart ? start - inc : end + inc;
        onSketchPos = Base::Vector2d(center.x + radius * cos(a), center.y + radius * sin(a));
        handler->typedIncrement = inc;
    }
}

template<>
void DSHExtendController::adaptParameters(Base::Vector2d onSketchPos)
{
    Q_UNUSED(onSketchPos);

    if (handler->state() != SelectMode::SeekSecond || handler->BaseGeoId < 0) {
        return;
    }

    const Part::Geometry* geom = handler->sketchgui->getSketchObject()->getGeometry(
        handler->BaseGeoId
    );
    if (!geom) {
        return;
    }

    auto& firstParam = onViewParameters[OnViewParameter::First];

    if (geom->is<Part::GeomLineSegment>()) {
        auto* seg = static_cast<const Part::GeomLineSegment*>(geom);
        Base::Vector2d start(seg->getStartPoint().x, seg->getStartPoint().y);
        Base::Vector2d end(seg->getEndPoint().x, seg->getEndPoint().y);
        double length = (end - start).Length();
        if (length < Precision::Confusion()) {
            return;
        }
        Base::Vector2d u = (end - start) / length;

        if (!firstParam->isSet) {
            setOnViewParameterValue(OnViewParameter::First, handler->Increment);
        }

        Base::Vector2d from = handler->ExtendFromStart ? start : end;
        Base::Vector2d to = handler->ExtendFromStart ? start - u * handler->Increment
                                                     : end + u * handler->Increment;
        firstParam->setPoints(toVector3d(from), toVector3d(to));
    }
    else if (geom->is<Part::GeomArcOfCircle>()) {
        auto* arc = static_cast<const Part::GeomArcOfCircle*>(geom);
        double start, end;
        arc->getRange(start, end, true);

        if (!firstParam->isSet) {
            setOnViewParameterValue(
                OnViewParameter::First,
                Base::toDegrees(handler->Increment),
                Base::Unit::Angle
            );
        }

        double inc = handler->Increment;
        // the label spans the added (or removed) part of the arc
        double from = handler->ExtendFromStart ? start - inc : end;
        if (inc < 0) {
            from = handler->ExtendFromStart ? start : end + inc;
        }
        firstParam->setPoints(arc->getCenter(), Base::Vector3d());
        firstParam->setLabelStartAngle(from);
        firstParam->setLabelRange(fabs(inc));
    }
}

template<>
void DSHExtendController::computeNextDrawSketchHandlerMode()
{
    if (handler->state() == SelectMode::SeekSecond) {
        auto& firstParam = onViewParameters[OnViewParameter::First];

        if (firstParam->hasFinishedEditing && handler->typedIncrement) {
            handler->setNextState(SelectMode::End);
        }
    }
}

}  // namespace SketcherGui

#endif  // SKETCHERGUI_DrawSketchHandlerExtend_H
