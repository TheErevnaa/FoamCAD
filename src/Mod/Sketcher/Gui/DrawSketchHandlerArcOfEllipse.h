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

#ifndef SKETCHERGUI_DrawSketchHandlerArcOfEllipse_H
#define SKETCHERGUI_DrawSketchHandlerArcOfEllipse_H

#include <cmath>

#include <Gui/BitmapFactory.h>
#include <Gui/Notifications.h>
#include <Gui/Command.h>
#include <Gui/CommandT.h>
#include <Gui/InputHint.h>

#include <Mod/Sketcher/App/SketchObject.h>

// FoamCAD (BUG-3488): Arc of ellipse runs on the controller pattern (on-view parameters + tool
// widget).
#include "DrawSketchDefaultWidgetController.h"
#include "DrawSketchControllableHandler.h"
#include "GeometryCreationMode.h"
#include "Utils.h"
#include "ViewProviderSketch.h"
#include "SnapManager.h"


namespace SketcherGui
{

extern GeometryCreationMode geometryCreationMode;  // defined in CommandCreateGeo.cpp

// FoamCAD (BUG-3488): controller types. First/Second: centre x/y. Third/Fourth: first semi-axis
// radius and its angle. Fifth/Sixth: second semi-axis radius and start angle. Seventh: end angle.
// The start/end angles are the ellipse parameter angles, measured from the first axis.
class DrawSketchHandlerArcOfEllipse;

using DSHArcOfEllipseController = DrawSketchDefaultWidgetController<
    DrawSketchHandlerArcOfEllipse,
    StateMachines::FourSeekEnd,
    /*PAutoConstraintSize =*/0,
    /*OnViewParametersT =*/OnViewParameters<7>,  // NOLINT
    /*WidgetParametersT =*/WidgetParameters<0>,
    /*WidgetCheckboxesT =*/WidgetCheckboxes<0>,
    /*WidgetComboboxesT =*/WidgetComboboxes<0>>;

using DSHArcOfEllipseControllerBase = DSHArcOfEllipseController::ControllerBase;

using DrawSketchHandlerArcOfEllipseBase = DrawSketchControllableHandler<DSHArcOfEllipseController>;

class DrawSketchHandlerArcOfEllipse: public DrawSketchHandlerArcOfEllipseBase
{
    Q_DECLARE_TR_FUNCTIONS(SketcherGui::DrawSketchHandlerArcOfEllipse)

    // FoamCAD (BUG-3488): the controller specialisations read the handler's state.
    friend DSHArcOfEllipseController;
    friend DSHArcOfEllipseControllerBase;

public:
    DrawSketchHandlerArcOfEllipse()
        : EditCurve(34)
        , startAngle(0)
        , endAngle(0)
        , arcAngle(0)
    {}

    ~DrawSketchHandlerArcOfEllipse() override = default;

private:
    // FoamCAD (BUG-3488): the former mouseMove body, run on the position the on-view parameters
    // enforce. The state machine is the base one (SeekFirst..SeekFourth, End).
    void updateDataAndDrawToPosition(Base::Vector2d onSketchPos) override
    {
        using std::numbers::pi;

        lastPosition = onSketchPos;

        if (state() == SelectMode::SeekFirst) {
            toolWidgetManager.drawPositionAtCursor(onSketchPos);
            seekAndRenderAutoConstraint(sugConstr1, onSketchPos, Base::Vector2d(0.f, 0.f));  // TODO:
                                                                                             // ellipse
                                                                                             // prio 1
        }
        else if (state() == SelectMode::SeekSecond) {
            double rx0 = onSketchPos.x - EditCurve[0].x;
            double ry0 = onSketchPos.y - EditCurve[0].y;
            for (int i = 0; i < 16; i++) {
                double angle = i * pi / 16.0;
                double rx1 = rx0 * cos(angle) + ry0 * sin(angle);
                double ry1 = -rx0 * sin(angle) + ry0 * cos(angle);
                EditCurve[1 + i] = Base::Vector2d(EditCurve[0].x + rx1, EditCurve[0].y + ry1);
                EditCurve[17 + i] = Base::Vector2d(EditCurve[0].x - rx1, EditCurve[0].y - ry1);
            }
            EditCurve[33] = EditCurve[1];

            // Display radius for user
            toolWidgetManager.drawDoubleAtCursor(onSketchPos, (onSketchPos - EditCurve[0]).Length());

            drawEdit(EditCurve);
            seekAndRenderAutoConstraint(
                sugConstr2,
                onSketchPos,
                onSketchPos - centerPoint,
                AutoConstraint::CURVE
            );
        }
        else if (state() == SelectMode::SeekThird) {
            Base::Vector2d delta12 = axisPoint - centerPoint;

            double a = delta12.Length();

            Base::Vector2d aDir = delta12.Normalize();
            Base::Vector2d bDir(-aDir.y, aDir.x);

            Base::Vector2d delta13 = onSketchPos - centerPoint;
            Base::Vector2d delta13Prime(
                delta13.x * aDir.x + delta13.y * aDir.y,
                delta13.x * bDir.x + delta13.y * bDir.y
            );

            double cosT = max(-1.0, min(1.0, delta13Prime.x / a));
            double sinT = sqrt(max(0.0, 1 - cosT * cosT));

            double b = abs(delta13Prime.y) / sinT;
            if (sinT == 0.0) {
                b = 0.0;
                a = 0.0;
            }

            // FoamCAD (BUG-3488): kept for the on-view parameters
            secondRadius = b;
            startAngle = (sinT == 0.0) ? 0.0 : atan2(delta13Prime.y / b, delta13Prime.x / a);

            for (int i = 1; i < 16; i++) {
                double angle = i * pi / 16.0;
                double rx1 = a * cos(angle) * aDir.x + b * sin(angle) * bDir.x;
                double ry1 = a * cos(angle) * aDir.y + b * sin(angle) * bDir.y;
                EditCurve[1 + i] = Base::Vector2d(EditCurve[0].x + rx1, EditCurve[0].y + ry1);
                EditCurve[17 + i] = Base::Vector2d(EditCurve[0].x - rx1, EditCurve[0].y - ry1);
            }
            EditCurve[33] = EditCurve[1];
            EditCurve[17] = EditCurve[16];

            // Display radius for user
            toolWidgetManager.drawDoubleAtCursor(onSketchPos, b);

            drawEdit(EditCurve);
            seekAndRenderAutoConstraint(sugConstr3, onSketchPos, Base::Vector2d(0.f, 0.f));
        }
        else if (state() == SelectMode::SeekFourth) {  // here we differ from ellipse creation
            Base::Vector2d delta12 = axisPoint - centerPoint;

            double a = delta12.Length();

            Base::Vector2d aDir = delta12.Normalize();
            Base::Vector2d bDir(-aDir.y, aDir.x);

            Base::Vector2d delta13 = startingPoint - centerPoint;
            Base::Vector2d delta13Prime(
                delta13.x * aDir.x + delta13.y * aDir.y,
                delta13.x * bDir.x + delta13.y * bDir.y
            );

            double cosT = max(-1.0, min(1.0, delta13Prime.x / a));
            double sinT = sqrt(max(0.0, 1 - cosT * cosT));

            double b = abs(delta13Prime.y) / sinT;

            startAngle = atan2(delta13Prime.y / b, delta13Prime.x / a);

            Base::Vector2d delta14 = onSketchPos - centerPoint;
            Base::Vector2d delta14Prime(
                delta14.x * aDir.x + delta14.y * aDir.y,
                delta14.x * bDir.x + delta14.y * bDir.y
            );
            double angle1 = atan2(delta14Prime.y / b, delta14Prime.x / a) - startAngle;
            double angle2 = angle1 + (angle1 < 0. ? 2 : -2) * pi;

            arcAngle = abs(angle1 - arcAngle) < abs(angle2 - arcAngle) ? angle1 : angle2;

            for (int i = 0; i < 34; i++) {
                double angle = startAngle + i * arcAngle / 33.0;
                double rx1 = a * cos(angle) * aDir.x + b * sin(angle) * bDir.x;
                double ry1 = a * cos(angle) * aDir.y + b * sin(angle) * bDir.y;
                EditCurve[i] = Base::Vector2d(centerPoint.x + rx1, centerPoint.y + ry1);
            }

            // Display angle for user
            toolWidgetManager.drawDoubleAtCursor(onSketchPos, arcAngle, Base::Unit::Angle);

            if (onSketchPos != centerPoint) {
                drawEdit(EditCurve);
            }
            else {
                drawEdit(std::vector<Base::Vector2d>());
            }
            seekAndRenderAutoConstraint(sugConstr4, onSketchPos, Base::Vector2d(0.f, 0.f));
        }
    }

    // FoamCAD (BUG-3488): the old per-click checks of pressButton. Records the point of the
    // current step and returns true when the tool may go to the next step.
    bool acceptPoint(Base::Vector2d onSketchPos)
    {
        using std::numbers::pi;

        if (state() == SelectMode::SeekFirst) {
            EditCurve[0] = onSketchPos;
            centerPoint = onSketchPos;
            return true;
        }
        if (state() == SelectMode::SeekSecond
            && (centerPoint - onSketchPos).Length() >= Precision::Confusion()) {
            EditCurve[1] = onSketchPos;
            axisPoint = onSketchPos;
            return true;
        }
        if (state() == SelectMode::SeekThird && validThirdPoint(onSketchPos)) {
            startingPoint = onSketchPos;
            arcAngle = 0.;
            return true;
        }
        if (state() == SelectMode::SeekFourth && centerPoint != onSketchPos && arcAngle != 0
            && abs(arcAngle) != 2 * pi) {
            endPoint = onSketchPos;
            return true;
        }
        return false;
    }

    void onButtonPressed(Base::Vector2d onSketchPos) override
    {
        if (acceptPoint(onSketchPos)) {
            moveToNextMode();  // at End, finish() runs executeCommands()
        }
    }

    // FoamCAD (BUG-3488): the old releaseButton geometry code. The auto-constraints are added in
    // the same transaction (finish() keeps one undo step).
    void executeCommands() override
    {
        using std::numbers::pi;

        Base::Vector2d delta12 = axisPoint - centerPoint;

        double a = delta12.Length();

        Base::Vector2d aDir = delta12.Normalize();
        Base::Vector2d bDir(-aDir.y, aDir.x);

        Base::Vector2d delta13 = startingPoint - centerPoint;
        Base::Vector2d delta13Prime(
            delta13.x * aDir.x + delta13.y * aDir.y,
            delta13.x * bDir.x + delta13.y * bDir.y
        );

        double cosT = max(-1.0, min(1.0, delta13Prime.x / a));
        double sinT = sqrt(max(0.0, 1 - cosT * cosT));

        double b = abs(delta13Prime.y) / sinT;

        Base::Vector2d delta14 = endPoint - centerPoint;
        Base::Vector2d delta14Prime(
            delta14.x * aDir.x + delta14.y * aDir.y,
            delta14.x * bDir.x + delta14.y * bDir.y
        );
        double angle1 = atan2(delta14Prime.y / b, delta14Prime.x / a) - startAngle;
        double angle2 = angle1 + (angle1 < 0. ? 2 : -2) * pi;

        arcAngle = abs(angle1 - arcAngle) < abs(angle2 - arcAngle) ? angle1 : angle2;

        bool isOriginalArcCCW = true;

        if (arcAngle > 0) {
            endAngle = startAngle + arcAngle;
        }
        else {
            endAngle = startAngle;
            startAngle += arcAngle;
            isOriginalArcCCW = false;
        }

        Base::Vector2d majAxisDir, minAxisDir, minAxisPoint, majAxisPoint;
        // We always create a CCW ellipse, because we want our XY reference system to be in the
        // +X +Y direction Our normal will then always be in the +Z axis (local +Z axis of the
        // sketcher)

        if (a > b) {
            // force second semidiameter to be perpendicular to first semidiamater
            majAxisDir = axisPoint - centerPoint;
            Base::Vector2d perp(-majAxisDir.y, majAxisDir.x);
            perp.Normalize();
            perp.Scale(abs(b));
            minAxisPoint = centerPoint + perp;
            majAxisPoint = centerPoint + majAxisDir;
        }
        else {
            // force second semidiameter to be perpendicular to first semidiamater
            minAxisDir = axisPoint - centerPoint;
            Base::Vector2d perp(minAxisDir.y, -minAxisDir.x);
            perp.Normalize();
            perp.Scale(abs(b));
            majAxisPoint = centerPoint + perp;
            minAxisPoint = centerPoint + minAxisDir;
            endAngle += pi / 2;
            startAngle += pi / 2;
        }

        int currentgeoid = getHighestCurveIndex();

        try {
            Gui::Command::openCommand(QT_TRANSLATE_NOOP("Command", "Add sketch arc of ellipse"));

            Gui::cmdAppObjectArgs(
                sketchgui->getObject(),
                "addGeometry(Part.ArcOfEllipse"
                "(Part.Ellipse(App.Vector(%f,%f,0),App.Vector(%f,%f,0),App."
                "Vector(%f,%f,0)),%f,%f),%s)",
                majAxisPoint.x,
                majAxisPoint.y,
                minAxisPoint.x,
                minAxisPoint.y,
                centerPoint.x,
                centerPoint.y,
                startAngle,
                endAngle,
                constructionModeAsBooleanText()
            );

            currentgeoid++;

            Gui::cmdAppObjectArgs(sketchgui->getObject(), "exposeInternalGeometry(%d)", currentgeoid);
        }
        catch (const Base::Exception&) {
            Gui::NotifyError(
                sketchgui,
                QT_TRANSLATE_NOOP("Notifications", "Error"),
                QT_TRANSLATE_NOOP("Notifications", "Failed to add arc of ellipse")
            );
            Gui::Command::abortCommand();
            return;
        }

        // FoamCAD (BUG-3488): the auto-constraints join the geometry command.
        // add auto constraints for the center point
        if (!sugConstr1.empty()) {
            DrawSketchHandler::createAutoConstraints(
                sugConstr1,
                currentgeoid,
                Sketcher::PointPos::mid,
                /*createowncommand=*/false
            );
            sugConstr1.clear();
        }

        // add suggested constraints for arc
        if (!sugConstr2.empty()) {
            DrawSketchHandler::createAutoConstraints(
                sugConstr2,
                currentgeoid,
                Sketcher::PointPos::none,
                /*createowncommand=*/false
            );
            sugConstr2.clear();
        }

        // add suggested constraints for start of arc
        if (!sugConstr3.empty()) {
            DrawSketchHandler::createAutoConstraints(
                sugConstr3,
                currentgeoid,
                isOriginalArcCCW ? Sketcher::PointPos::start : Sketcher::PointPos::end,
                /*createowncommand=*/false
            );
            sugConstr3.clear();
        }

        // add suggested constraints for start of arc
        if (!sugConstr4.empty()) {
            DrawSketchHandler::createAutoConstraints(
                sugConstr4,
                currentgeoid,
                isOriginalArcCCW ? Sketcher::PointPos::end : Sketcher::PointPos::start,
                /*createowncommand=*/false
            );
            sugConstr4.clear();
        }

        Gui::Command::commitCommand();
    }

    void createAutoConstraints() override
    {
        // FoamCAD (BUG-3488): none here; executeCommands() adds them with the geometry.
    }

    // FoamCAD (BUG-3488): continuous mode returns to the centre pick, as the old code did.
    void onReset() override
    {
        startAngle = 0;
        endAngle = 0;
        arcAngle = 0;
        secondRadius = 0;
        sugConstr1.clear();
        sugConstr2.clear();
        sugConstr3.clear();
        sugConstr4.clear();
        EditCurve.clear();
        EditCurve.resize(34);
        toolWidgetManager.resetControls();
    }

    // FoamCAD (BUG-3488): angle snapping around the centre from the second step on (was set on
    // the first click and cleared on the last).
    void angleSnappingControl() override
    {
        if (state() == SelectMode::SeekSecond || state() == SelectMode::SeekThird
            || state() == SelectMode::SeekFourth) {
            setAngleSnapping(true, centerPoint);
        }
        else {
            setAngleSnapping(false);
        }
    }

    std::string getToolName() const override
    {
        return "DSH_ArcOfEllipse";
    }

    QString getCrosshairCursorSVGName() const override
    {
        return QStringLiteral("Sketcher_Pointer_Create_ArcOfEllipse");
    }

    // FoamCAD (BUG-3488): tool widget (stock icon of the Arc of ellipse command).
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
        return Gui::BitmapFactory().pixmap("Sketcher_CreateElliptical_Arc");
    }

    QString getToolWidgetText() const override
    {
        return QString(tr("Arc of Ellipse Parameters"));
    }

protected:
    std::vector<Base::Vector2d> EditCurve;
    Base::Vector2d centerPoint, axisPoint, startingPoint, endPoint;
    double startAngle, endAngle, arcAngle;
    std::vector<AutoConstraint> sugConstr1, sugConstr2, sugConstr3, sugConstr4;
    // FoamCAD (BUG-3488): second semi-axis while it is picked, and the last drawn position.
    double secondRadius = 0;
    Base::Vector2d lastPosition;

private:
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
                         {tr("%1 pick ellipse center"), {MouseLeft}},
                     }},
                {.state = SelectMode::SeekSecond,
                 .hints =
                     {
                         {tr("%1 pick axis point"), {MouseLeft}},
                     }},
                {.state = SelectMode::SeekThird,
                 .hints =
                     {
                         {tr("%1 pick arc start point"), {MouseLeft}},
                     }},
                {.state = SelectMode::SeekFourth,
                 .hints =
                     {
                         {tr("%1 pick arc end point"), {MouseLeft}},
                     }},
            });
    }

    bool validThirdPoint(Base::Vector2d onSketchPos)
    {
        Base::Vector2d delta12 = axisPoint - centerPoint;

        double a = delta12.Length();

        Base::Vector2d aDir = delta12.Normalize();
        Base::Vector2d bDir(-aDir.y, aDir.x);

        Base::Vector2d delta13 = onSketchPos - centerPoint;
        Base::Vector2d delta13Prime(
            delta13.x * aDir.x + delta13.y * aDir.y,
            delta13.x * bDir.x + delta13.y * bDir.y
        );

        double cosT = max(-1.0, min(1.0, delta13Prime.x / a));
        return cosT != -1.0 && cosT != 1.0 && delta13Prime.y != 0;
    }

    // FoamCAD (BUG-3488): point of the ellipse (first semi-axis a along the axis point, second
    // semi-axis b) at parameter angle t.
    Base::Vector2d ellipsePoint(double b, double t) const
    {
        Base::Vector2d delta12 = axisPoint - centerPoint;
        double a = delta12.Length();
        Base::Vector2d aDir = delta12.Normalize();
        Base::Vector2d bDir(-aDir.y, aDir.x);
        return centerPoint + aDir * (a * cos(t)) + bDir * (b * sin(t));
    }

    // FoamCAD (BUG-3488): second semi-axis given by the start point (as SeekFourth computes it).
    double startPointSecondRadius() const
    {
        Base::Vector2d delta12 = axisPoint - centerPoint;
        double a = delta12.Length();
        Base::Vector2d aDir = delta12.Normalize();
        Base::Vector2d bDir(-aDir.y, aDir.x);
        Base::Vector2d delta13 = startingPoint - centerPoint;
        double x = delta13.x * aDir.x + delta13.y * aDir.y;
        double y = delta13.x * bDir.x + delta13.y * bDir.y;
        double cosT = max(-1.0, min(1.0, x / a));
        double sinT = sqrt(max(0.0, 1 - cosT * cosT));
        return abs(y) / sinT;
    }
};

// FoamCAD (BUG-3488): controller specialisations for Arc of ellipse.
template<>
auto DSHArcOfEllipseControllerBase::getState(int labelindex) const
{
    switch (labelindex) {
        case OnViewParameter::First:
        case OnViewParameter::Second:
            return SelectMode::SeekFirst;
            break;
        case OnViewParameter::Third:
        case OnViewParameter::Fourth:
            return SelectMode::SeekSecond;
            break;
        case OnViewParameter::Fifth:
        case OnViewParameter::Sixth:
            return SelectMode::SeekThird;
            break;
        case OnViewParameter::Seventh:
            return SelectMode::SeekFourth;
            break;
        default:
            THROWM(Base::ValueError, "Label index without an associated machine state")
    }
}

template<>
void DSHArcOfEllipseController::configureToolWidget()
{
    onViewParameters[OnViewParameter::First]->setLabelType(Gui::SoDatumLabel::DISTANCEX);
    onViewParameters[OnViewParameter::Second]->setLabelType(Gui::SoDatumLabel::DISTANCEY);
    onViewParameters[OnViewParameter::Third]->setLabelType(
        Gui::SoDatumLabel::DISTANCE,
        Gui::EditableDatumLabel::Function::Dimensioning
    );
    onViewParameters[OnViewParameter::Fourth]->setLabelType(
        Gui::SoDatumLabel::ANGLE,
        Gui::EditableDatumLabel::Function::Dimensioning
    );
    onViewParameters[OnViewParameter::Fifth]->setLabelType(
        Gui::SoDatumLabel::DISTANCE,
        Gui::EditableDatumLabel::Function::Dimensioning
    );
    onViewParameters[OnViewParameter::Sixth]->setLabelType(
        Gui::SoDatumLabel::ANGLE,
        Gui::EditableDatumLabel::Function::Dimensioning
    );
    onViewParameters[OnViewParameter::Seventh]->setLabelType(
        Gui::SoDatumLabel::ANGLE,
        Gui::EditableDatumLabel::Function::Dimensioning
    );
}

template<>
void DSHArcOfEllipseControllerBase::doEnforceControlParameters(Base::Vector2d& onSketchPos)
{
    const Base::Vector2d center = handler->centerPoint;

    switch (handler->state()) {
        case SelectMode::SeekFirst: {
            auto& firstParam = onViewParameters[OnViewParameter::First];
            auto& secondParam = onViewParameters[OnViewParameter::Second];

            if (firstParam->isSet) {
                onSketchPos.x = firstParam->getValue();
            }

            if (secondParam->isSet) {
                onSketchPos.y = secondParam->getValue();
            }
        } break;
        case SelectMode::SeekSecond: {
            // first semi-axis: length and angle from the centre, as the Line tool
            auto& thirdParam = onViewParameters[OnViewParameter::Third];
            auto& fourthParam = onViewParameters[OnViewParameter::Fourth];

            Base::Vector2d dir = onSketchPos - center;
            if (dir.Length() < Precision::Confusion()) {
                dir = Base::Vector2d(1.0, 0.0);
            }
            else {
                dir.Normalize();
            }
            if (fourthParam->isSet) {
                const double angle = Base::toRadians(fourthParam->getValue());
                dir = Base::Vector2d(cos(angle), sin(angle));
            }

            if (thirdParam->isSet) {
                double radius = thirdParam->getValue();
                if (radius < Precision::Confusion()) {
                    if (thirdParam->hasFinishedEditing) {
                        unsetOnViewParameter(thirdParam.get());
                    }
                    return;
                }
                onSketchPos = center + radius * dir;
            }
            else if (fourthParam->isSet) {
                onSketchPos.ProjectToLine(onSketchPos - center, dir);
                onSketchPos += center;
            }
        } break;
        case SelectMode::SeekThird: {
            // second semi-axis and start angle
            auto& fifthParam = onViewParameters[OnViewParameter::Fifth];
            auto& sixthParam = onViewParameters[OnViewParameter::Sixth];

            if (!fifthParam->isSet && !sixthParam->isSet) {
                return;
            }

            Base::Vector2d delta12 = handler->axisPoint - center;
            double a = delta12.Length();
            Base::Vector2d aDir = delta12.Normalize();
            Base::Vector2d bDir(-aDir.y, aDir.x);
            Base::Vector2d delta13 = onSketchPos - center;
            double x = delta13.x * aDir.x + delta13.y * aDir.y;
            double y = delta13.x * bDir.x + delta13.y * bDir.y;

            double b = 0.0;
            if (fifthParam->isSet) {
                b = fifthParam->getValue();
                if (b < Precision::Confusion()) {
                    if (fifthParam->hasFinishedEditing) {
                        unsetOnViewParameter(fifthParam.get());
                    }
                    return;
                }
            }
            else {
                double cosT = std::max(-1.0, std::min(1.0, x / a));
                double sinT = std::sqrt(std::max(0.0, 1 - cosT * cosT));
                if (sinT < Precision::Confusion()) {
                    return;
                }
                b = std::abs(y) / sinT;
            }

            double t = 0.0;
            if (sixthParam->isSet) {
                t = Base::toRadians(sixthParam->getValue());
                // on the first axis the second semi-axis is undefined
                if (std::abs(sin(t)) < Precision::Confusion()) {
                    if (sixthParam->hasFinishedEditing) {
                        unsetOnViewParameter(sixthParam.get());
                    }
                    return;
                }
            }
            else {
                t = atan2(y / b, x / a);
            }

            onSketchPos = handler->ellipsePoint(b, t);
        } break;
        case SelectMode::SeekFourth: {
            auto& seventhParam = onViewParameters[OnViewParameter::Seventh];

            if (seventhParam->isSet) {
                double b = handler->startPointSecondRadius();
                if (!std::isfinite(b)) {
                    return;
                }
                // FoamCAD (BUG-3488): a typed end angle fixes the sweep as end - start (positive
                // counter-clockwise, negative clockwise), not the side the pointer came from.
                double sweep = Base::toRadians(seventhParam->getValue()) - handler->startAngle;
                if (std::abs(sweep) < Precision::Confusion()
                    || std::abs(sweep) > 2 * std::numbers::pi - Precision::Confusion()) {
                    if (seventhParam->hasFinishedEditing) {
                        unsetOnViewParameter(seventhParam.get());
                    }
                    return;
                }
                handler->arcAngle = sweep;
                onSketchPos = handler->ellipsePoint(b, handler->startAngle + sweep);
            }
        } break;
        default:
            break;
    }
}

template<>
void DSHArcOfEllipseController::adaptParameters(Base::Vector2d onSketchPos)
{
    const Base::Vector3d center = toVector3d(handler->centerPoint);

    switch (handler->state()) {
        case SelectMode::SeekFirst: {
            auto& firstParam = onViewParameters[OnViewParameter::First];
            auto& secondParam = onViewParameters[OnViewParameter::Second];

            if (!firstParam->isSet) {
                setOnViewParameterValue(OnViewParameter::First, onSketchPos.x);
            }

            if (!secondParam->isSet) {
                setOnViewParameterValue(OnViewParameter::Second, onSketchPos.y);
            }

            bool sameSign = onSketchPos.x * onSketchPos.y > 0.;
            firstParam->setLabelAutoDistanceReverse(!sameSign);
            secondParam->setLabelAutoDistanceReverse(sameSign);
            firstParam->setPoints(Base::Vector3d(), toVector3d(onSketchPos));
            secondParam->setPoints(Base::Vector3d(), toVector3d(onSketchPos));
        } break;
        case SelectMode::SeekSecond: {
            auto& thirdParam = onViewParameters[OnViewParameter::Third];
            auto& fourthParam = onViewParameters[OnViewParameter::Fourth];

            Base::Vector2d vec = onSketchPos - handler->centerPoint;

            if (!thirdParam->isSet) {
                setOnViewParameterValue(OnViewParameter::Third, vec.Length());
            }

            double range = vec.Angle();
            if (!fourthParam->isSet) {
                setOnViewParameterValue(OnViewParameter::Fourth, Base::toDegrees(range), Base::Unit::Angle);
            }

            thirdParam->setPoints(center, toVector3d(onSketchPos));
            fourthParam->setPoints(center, Base::Vector3d());
            fourthParam->setLabelRange(range);
        } break;
        case SelectMode::SeekThird: {
            auto& fifthParam = onViewParameters[OnViewParameter::Fifth];
            auto& sixthParam = onViewParameters[OnViewParameter::Sixth];

            Base::Vector2d delta12 = handler->axisPoint - handler->centerPoint;
            double axisAngle = delta12.Angle();
            Base::Vector2d aDir = delta12.Normalize();
            Base::Vector2d bDir(-aDir.y, aDir.x);

            if (!fifthParam->isSet) {
                setOnViewParameterValue(OnViewParameter::Fifth, handler->secondRadius);
            }

            if (!sixthParam->isSet) {
                setOnViewParameterValue(
                    OnViewParameter::Sixth,
                    Base::toDegrees(handler->startAngle),
                    Base::Unit::Angle
                );
            }

            fifthParam->setPoints(center, toVector3d(handler->centerPoint + bDir * handler->secondRadius));
            sixthParam->setPoints(center, Base::Vector3d());
            sixthParam->setLabelStartAngle(axisAngle);
            sixthParam->setLabelRange(handler->startAngle);
        } break;
        case SelectMode::SeekFourth: {
            auto& seventhParam = onViewParameters[OnViewParameter::Seventh];

            double axisAngle = (handler->axisPoint - handler->centerPoint).Angle();
            double end = handler->startAngle + handler->arcAngle;

            if (!seventhParam->isSet) {
                setOnViewParameterValue(OnViewParameter::Seventh, Base::toDegrees(end), Base::Unit::Angle);
            }

            seventhParam->setPoints(center, Base::Vector3d());
            seventhParam->setLabelStartAngle(axisAngle + handler->startAngle);
            seventhParam->setLabelRange(handler->arcAngle);
        } break;
        default:
            break;
    }
}

template<>
void DSHArcOfEllipseController::computeNextDrawSketchHandlerMode()
{
    auto finished = [this](OnViewParameter i, OnViewParameter j) {
        return onViewParameters[i]->hasFinishedEditing && onViewParameters[j]->hasFinishedEditing;
    };

    switch (handler->state()) {
        case SelectMode::SeekFirst: {
            if (finished(OnViewParameter::First, OnViewParameter::Second)
                && handler->acceptPoint(handler->lastPosition)) {
                handler->setNextState(SelectMode::SeekSecond);
            }
        } break;
        case SelectMode::SeekSecond: {
            if (finished(OnViewParameter::Third, OnViewParameter::Fourth)
                && handler->acceptPoint(handler->lastPosition)) {
                handler->setNextState(SelectMode::SeekThird);
            }
        } break;
        case SelectMode::SeekThird: {
            if (finished(OnViewParameter::Fifth, OnViewParameter::Sixth)
                && handler->acceptPoint(handler->lastPosition)) {
                handler->setNextState(SelectMode::SeekFourth);
            }
        } break;
        case SelectMode::SeekFourth: {
            if (onViewParameters[OnViewParameter::Seventh]->hasFinishedEditing
                && handler->acceptPoint(handler->lastPosition)) {
                handler->setNextState(SelectMode::End);
            }
        } break;
        default:
            break;
    }
}

}  // namespace SketcherGui


#endif  // SKETCHERGUI_DrawSketchHandlerArcOfEllipse_H
