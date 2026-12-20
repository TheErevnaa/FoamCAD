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

#ifndef SKETCHERGUI_DrawSketchHandlerLineSet_H
#define SKETCHERGUI_DrawSketchHandlerLineSet_H

#include <algorithm>
#include <cmath>

#include <QApplication>

#include <Inventor/events/SoKeyboardEvent.h>
#include <boost/math/special_functions/fpclassify.hpp>

#include <Gui/BitmapFactory.h>
#include <Gui/Notifications.h>
#include <Gui/Command.h>
#include <Gui/CommandT.h>
#include <Gui/InputHint.h>
#include <Gui/MainWindow.h>

#include <Mod/Sketcher/App/SketchObject.h>

// FoamCAD (BUG-3488): Polyline runs on the controller pattern (on-view parameters + tool widget).
#include "DrawSketchDefaultWidgetController.h"
#include "DrawSketchControllableHandler.h"
#include "GeometryCreationMode.h"
#include "Utils.h"
#include "ViewProviderSketch.h"
#include "SnapManager.h"


namespace SketcherGui
{

extern GeometryCreationMode geometryCreationMode;  // defined in CommandCreateGeo.cpp

// FoamCAD (BUG-3488): controller types. First/Second: start point x/y. Third/Fourth: per segment,
// length/angle (line) or radius/sweep angle (arc).
class DrawSketchHandlerLineSet;

using DSHLineSetController = DrawSketchDefaultWidgetController<
    DrawSketchHandlerLineSet,
    StateMachines::TwoSeekEnd,
    /*PAutoConstraintSize =*/0,
    /*OnViewParametersT =*/OnViewParameters<4>,
    /*WidgetParametersT =*/WidgetParameters<0>,
    /*WidgetCheckboxesT =*/WidgetCheckboxes<0>,
    /*WidgetComboboxesT =*/WidgetComboboxes<0>>;

using DSHLineSetControllerBase = DSHLineSetController::ControllerBase;

using DrawSketchHandlerLineSetBase = DrawSketchControllableHandler<DSHLineSetController>;

class DrawSketchHandlerLineSet: public DrawSketchHandlerLineSetBase
{
    Q_DECLARE_TR_FUNCTIONS(SketcherGui::DrawSketchHandlerLineSet)

    // FoamCAD (BUG-3488): the controller specialisations read the handler's state.
    friend DSHLineSetController;
    friend DSHLineSetControllerBase;

public:
    DrawSketchHandlerLineSet()
        : SegmentMode(SEGMENT_MODE_Line)
        , TransitionMode(TRANSITION_MODE_Free)
        , SnapMode(SNAP_MODE_Free)
        , suppressTransition(false)
        , EditCurve(2)
        , firstCurve(-1)
        , previousCurve(-1)
        , firstPosId(Sketcher::PointPos::none)
        , previousPosId(Sketcher::PointPos::none)
        , startAngle(0)
        , endAngle(0)
        , arcRadius(0)
        , firstsegment(true)
    {}

    ~DrawSketchHandlerLineSet() override = default;

    enum SEGMENT_MODE
    {
        SEGMENT_MODE_Arc,
        SEGMENT_MODE_Line
    };

    enum TRANSITION_MODE
    {
        TRANSITION_MODE_Free,
        TRANSITION_MODE_Tangent,
        TRANSITION_MODE_Perpendicular_L,
        TRANSITION_MODE_Perpendicular_R
    };

    enum SNAP_MODE
    {
        SNAP_MODE_Free,
        SNAP_MODE_45Degree
    };


    void registerPressedKey(bool pressed, int key) override
    {
        if (state() == SelectMode::SeekSecond && key == SoKeyboardEvent::M && pressed
            && previousCurve != -1) {
            // loop through the following modes:
            // SEGMENT_MODE_Line, TRANSITION_MODE_Free / TRANSITION_MODE_Tangent
            // SEGMENT_MODE_Line, TRANSITION_MODE_Perpendicular_L
            // SEGMENT_MODE_Line, TRANSITION_MODE_Tangent / TRANSITION_MODE_Free
            // SEGMENT_MODE_Arc, TRANSITION_MODE_Tangent
            // SEGMENT_MODE_Arc, TRANSITION_MODE_Perpendicular_L
            // SEGMENT_MODE_Arc, TRANSITION_MODE_Perpendicular_R

            SnapMode = SNAP_MODE_Free;

            Base::Vector2d onSketchPos;
            if (SegmentMode == SEGMENT_MODE_Line) {
                onSketchPos = EditCurve[EditCurve.size() - 1];
            }
            else {
                onSketchPos = EditCurve[29];
            }

            const Part::Geometry* geom = sketchgui->getSketchObject()->getGeometry(previousCurve);

            if (SegmentMode == SEGMENT_MODE_Line) {
                switch (TransitionMode) {
                    case TRANSITION_MODE_Free:
                        if (geom->is<Part::GeomArcOfCircle>()) {  // 3rd mode
                            SegmentMode = SEGMENT_MODE_Arc;
                            TransitionMode = TRANSITION_MODE_Tangent;
                        }
                        else {  // 1st mode
                            TransitionMode = TRANSITION_MODE_Perpendicular_L;
                        }
                        break;
                    case TRANSITION_MODE_Perpendicular_L:  // 2nd mode
                        if (geom->is<Part::GeomArcOfCircle>()) {
                            TransitionMode = TRANSITION_MODE_Free;
                        }
                        else {
                            TransitionMode = TRANSITION_MODE_Tangent;
                        }
                        break;
                    case TRANSITION_MODE_Tangent:
                        if (geom->is<Part::GeomArcOfCircle>()) {  // 1st mode
                            TransitionMode = TRANSITION_MODE_Perpendicular_L;
                        }
                        else {  // 3rd mode
                            SegmentMode = SEGMENT_MODE_Arc;
                            TransitionMode = TRANSITION_MODE_Tangent;
                        }
                        break;
                    default:  // unexpected mode
                        TransitionMode = TRANSITION_MODE_Free;
                        break;
                }
            }
            else {
                switch (TransitionMode) {
                    case TRANSITION_MODE_Tangent:  // 4th mode
                        TransitionMode = TRANSITION_MODE_Perpendicular_L;
                        break;
                    case TRANSITION_MODE_Perpendicular_L:  // 5th mode
                        TransitionMode = TRANSITION_MODE_Perpendicular_R;
                        break;
                    default:  // 6th mode (Perpendicular_R) + unexpected mode
                        SegmentMode = SEGMENT_MODE_Line;
                        if (geom->is<Part::GeomArcOfCircle>()) {
                            TransitionMode = TRANSITION_MODE_Tangent;
                        }
                        else {
                            TransitionMode = TRANSITION_MODE_Free;
                        }
                        break;
                }
            }

            if (SegmentMode == SEGMENT_MODE_Line) {
                EditCurve.resize(TransitionMode == TRANSITION_MODE_Free ? 2 : 3);
            }
            else {
                EditCurve.resize(32);
            }
            // FoamCAD (BUG-3488): the segment's parameters change meaning (length/angle or
            // radius/sweep), so the on-view parameters are rebuilt for the new mode.
            toolWidgetManager.resetControls();
            auto snapHandle = std::make_unique<SnapManager::SnapHandle>(nullptr, onSketchPos);
            mouseMove(*snapHandle);  // trigger an update of EditCurve
        }
        else if (key == SoKeyboardEvent::ESCAPE && pressed) {
            // FoamCAD (BUG-4073, owner D31): Esc ends the polyline and keeps the segments placed
            // (one undo step, BUG-3141), as the right button does; the segment still following the
            // pointer is not placed. With nothing placed it leaves the tool.
            quit();
        }
        else if ((key == SoKeyboardEvent::RETURN || key == SoKeyboardEvent::ENTER
                  || key == SoKeyboardEvent::PAD_ENTER)
                 && pressed && state() == SelectMode::SeekSecond) {
            // FoamCAD (BUG-3499): Enter on the view finishes the polyline as the right button
            // does: the segments placed so far are committed as one undo step (BUG-3141) and the
            // tool restarts (continuous mode) or ends, so a later Esc has nothing to revert.
            // Enter in an on-view parameter never gets here: the field takes it for its value.
            quit();
        }
        else {
            // FoamCAD (BUG-3488): the controllable handler's key handling (Esc/right button, Tab
            // through the on-view parameters). Its own override is private, so it is restated.
            DrawSketchDefaultHandler::registerPressedKey(pressed, key);

            if (key == SoKeyboardEvent::TAB && !pressed) {
                toolWidgetManager.tabShortcut();
            }
        }
    }

    // FoamCAD (BUG-3488): right button finishes the polyline (the old quit()): with no segment
    // placed it leaves the tool, otherwise the polyline is committed as one undo step.
    void quit() override
    {
        if (firstsegment) {
            // user when right-clicking with no segment in really wants to exit
            DrawSketchHandler::quit();
        }
        else {
            setState(SelectMode::End);  // finish(): commit, then continuous reset or leave
        }
    }

    void rightButtonOrEsc() override
    {
        quit();
    }

    // FoamCAD (BUG-3141): leaving the tool any other way keeps the segments already placed.
    void deactivate() override
    {
        if (polylineOpen) {
            Gui::Command::commitCommand();
            polylineOpen = false;
        }
        DrawSketchHandler::deactivate();
    }

private:
    // FoamCAD (BUG-3488): the former mouseMove body, run on the position the on-view parameters
    // enforce.
    void updateDataAndDrawToPosition(Base::Vector2d onSketchPos) override
    {
        using std::numbers::pi;

        lastPosition = onSketchPos;

        suppressTransition = false;
        if (state() == SelectMode::SeekFirst) {
            toolWidgetManager.drawPositionAtCursor(onSketchPos);
            seekAndRenderAutoConstraint(sugConstr1, onSketchPos, Base::Vector2d(0.f, 0.f));
        }
        else if (state() == SelectMode::SeekSecond) {
            if (SegmentMode == SEGMENT_MODE_Line) {
                EditCurve[EditCurve.size() - 1] = onSketchPos;
                if (TransitionMode == TRANSITION_MODE_Tangent) {
                    Base::Vector2d Tangent(dirVec.x, dirVec.y);
                    EditCurve[1].ProjectToLine(EditCurve[2] - EditCurve[0], Tangent);
                    if (EditCurve[1] * Tangent < 0) {
                        EditCurve[1] = EditCurve[2];
                        suppressTransition = true;
                    }
                    else {
                        EditCurve[1] = EditCurve[0] + EditCurve[1];
                    }
                }
                else if (TransitionMode == TRANSITION_MODE_Perpendicular_L
                         || TransitionMode == TRANSITION_MODE_Perpendicular_R) {
                    Base::Vector2d Perpendicular(-dirVec.y, dirVec.x);
                    EditCurve[1].ProjectToLine(EditCurve[2] - EditCurve[0], Perpendicular);
                    EditCurve[1] = EditCurve[0] + EditCurve[1];
                }

                drawEdit(EditCurve);

                toolWidgetManager.drawDirectionAtCursor(EditCurve[1], EditCurve[0]);

                if (TransitionMode == TRANSITION_MODE_Free) {
                    seekAndRenderAutoConstraint(sugConstr2, onSketchPos, onSketchPos - EditCurve[0]);
                }
                else if (!sugConstr2.empty()) {
                    // FoamCAD M7 D-R09-1: a tangent/perpendicular segment (M) is not sought, so
                    // the suggestions of the last free-mode position (Horizontal/Vertical from a
                    // near-zero direction, point on an axis) were kept and placeSegment() put
                    // them on this segment, turning the first segment. Drop them.
                    sugConstr2.clear();
                    applyCursor();
                }
            }
            else if (SegmentMode == SEGMENT_MODE_Arc) {

                if (QApplication::keyboardModifiers() == Qt::ControlModifier) {
                    SnapMode = SNAP_MODE_45Degree;
                }
                else {
                    SnapMode = SNAP_MODE_Free;
                }

                Base::Vector2d Tangent = arcTangent();

                double theta = Tangent.GetAngle(onSketchPos - EditCurve[0]);

                arcRadius = (onSketchPos - EditCurve[0]).Length() / (2.0 * sin(theta));

                // At this point we need a unit normal vector pointing towards
                // the center of the arc we are drawing. Derivation of the formula
                // used here can be found at
                // http://people.richland.edu/james/lecture/m116/matrices/area.html
                double x1 = EditCurve[0].x;
                double y1 = EditCurve[0].y;
                double x2 = x1 + Tangent.x;
                double y2 = y1 + Tangent.y;
                double x3 = onSketchPos.x;
                double y3 = onSketchPos.y;
                if ((x2 * y3 - x3 * y2) - (x1 * y3 - x3 * y1) + (x1 * y2 - x2 * y1) > 0) {
                    arcRadius *= -1;
                }
                if (boost::math::isnan(arcRadius) || boost::math::isinf(arcRadius)) {
                    arcRadius = 0.f;
                }

                CenterPoint = EditCurve[0]
                    + Base::Vector2d(arcRadius * Tangent.y, -arcRadius * Tangent.x);

                double rx = EditCurve[0].x - CenterPoint.x;
                double ry = EditCurve[0].y - CenterPoint.y;

                startAngle = atan2(ry, rx);

                double rxe = onSketchPos.x - CenterPoint.x;
                double rye = onSketchPos.y - CenterPoint.y;
                double arcAngle = atan2(-rxe * ry + rye * rx, rxe * rx + rye * ry);
                if (boost::math::isnan(arcAngle) || boost::math::isinf(arcAngle)) {
                    arcAngle = 0.f;
                }
                if (arcRadius >= 0 && arcAngle > 0) {
                    arcAngle -= 2 * pi;
                }
                if (arcRadius < 0 && arcAngle < 0) {
                    arcAngle += 2 * pi;
                }

                if (SnapMode == SNAP_MODE_45Degree) {
                    arcAngle = round(arcAngle / (pi / 4)) * pi / 4;
                }

                endAngle = startAngle + arcAngle;

                for (int i = 1; i <= 29; i++) {
                    double angle = i * arcAngle / 29.0;
                    double dx = rx * cos(angle) - ry * sin(angle);
                    double dy = rx * sin(angle) + ry * cos(angle);
                    EditCurve[i] = Base::Vector2d(CenterPoint.x + dx, CenterPoint.y + dy);
                }

                EditCurve[30] = CenterPoint;
                EditCurve[31] = EditCurve[0];

                drawEdit(EditCurve);

                toolWidgetManager.drawDoubleAtCursor(onSketchPos, std::abs(arcRadius));

                seekAndRenderAutoConstraint(sugConstr2, onSketchPos, Base::Vector2d(0.f, 0.f));
            }
        }
    }

    // FoamCAD (BUG-3488): the first click starts the polyline; every later click places a segment
    // and stays in the segment step until a close, a double click or the right button.
    void onButtonPressed(Base::Vector2d onSketchPos) override
    {
        if (state() == SelectMode::SeekFirst) {
            beginPolyline(onSketchPos);
            moveToNextMode();
        }
        else if (state() == SelectMode::SeekSecond) {
            if (placeSegment(onSketchPos)) {
                setState(SelectMode::End);  // finish(): no code after this line
            }
        }
    }

    // FoamCAD (BUG-3141): the whole polyline is one undo step, committed here when it ends.
    void executeCommands() override
    {
        if (polylineOpen) {
            Gui::Command::commitCommand();
            polylineOpen = false;
        }
    }

    void createAutoConstraints() override
    {
        // FoamCAD (BUG-3488): none here; placeSegment() adds them per segment.
    }

    // FoamCAD (BUG-3488): the old continuous-mode reset of the polyline state.
    void onReset() override
    {
        if (polylineOpen) {
            Gui::Command::commitCommand();
            polylineOpen = false;
        }
        SegmentMode = SEGMENT_MODE_Line;
        TransitionMode = TRANSITION_MODE_Free;
        SnapMode = SNAP_MODE_Free;
        suppressTransition = false;
        firstCurve = -1;
        previousCurve = -1;
        firstPosId = Sketcher::PointPos::none;
        previousPosId = Sketcher::PointPos::none;
        firstsegment = true;
        hasSegmentPress = false;
        sugConstr1.clear();
        sugConstr2.clear();
        virtualsugConstr1.clear();
        EditCurve.clear();
        drawEdit(EditCurve);
        EditCurve.resize(2);
        toolWidgetManager.resetControls();
    }

    std::string getToolName() const override
    {
        return "DSH_LineSet";
    }

    QString getCrosshairCursorSVGName() const override
    {
        return QStringLiteral("Sketcher_Pointer_Create_Lineset");
    }

    // FoamCAD (BUG-3488): tool widget (stock icon of the Polyline command).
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
        return Gui::BitmapFactory().pixmap("Sketcher_CreatePolyline");
    }

    QString getToolWidgetText() const override
    {
        return QString(tr("Polyline Parameters"));
    }

    std::list<Gui::InputHint> getToolHints() const override
    {
        using enum Gui::InputHint::UserInput;

        // clang-format off
        // FoamCAD (BUG-3488): hints follow the handler state machine.
        return Gui::lookupHints<SelectMode>(
            state(),
            {
                {.state = SelectMode::SeekFirst,
                 .hints =
                     {
                         {tr("%1 pick first point"), {MouseLeft}},
                     }},
                {.state = SelectMode::SeekSecond,
                 .hints =
                     {
                         {tr("%1 pick next point"), {MouseLeft}},
                         {tr("%1 finish"), {MouseRight}},
                         {tr("%1 finish"), {KeyReturn}},  // FoamCAD (BUG-3499)
                         {tr("%1 switch mode"), {KeyM}},
                     }},
            });
        // clang-format on
    }

    // FoamCAD (BUG-3488): the old first-click code (STATUS_SEEK_First of pressButton), shared by
    // the mouse and the typed start point.
    void beginPolyline(Base::Vector2d onSketchPos)
    {
        EditCurve[0] = onSketchPos;  // this may be overwritten if previousCurve is found

        virtualsugConstr1 = sugConstr1;  // store original autoconstraints.

        // here we check if there is a preselected point and
        // we set up a transition from the neighbouring segment.
        // (peviousCurve, previousPosId, dirVec, TransitionMode)
        for (unsigned int i = 0; i < sugConstr1.size(); i++) {
            if (sugConstr1[i].Type == Sketcher::Coincident) {
                const Part::Geometry* geom = sketchgui->getSketchObject()->getGeometry(
                    sugConstr1[i].GeoId
                );
                if ((geom->is<Part::GeomLineSegment>() || geom->is<Part::GeomArcOfCircle>())
                    && (sugConstr1[i].PosId == Sketcher::PointPos::start
                        || sugConstr1[i].PosId == Sketcher::PointPos::end)) {
                    previousCurve = sugConstr1[i].GeoId;
                    previousPosId = sugConstr1[i].PosId;
                    updateTransitionData(previousCurve,
                                         previousPosId);  // -> dirVec, EditCurve[0]
                    if (geom->is<Part::GeomArcOfCircle>()) {
                        TransitionMode = TRANSITION_MODE_Tangent;
                        SnapMode = SNAP_MODE_Free;
                    }
                    sugConstr1.erase(sugConstr1.begin() + i);  // actually we should clear the
                                                               // vector completely
                    break;
                }
            }
        }

        // remember our first point (even if we are doing a transition from a previous curve)
        firstCurve = getHighestCurveIndex() + 1;
        firstPosId = Sketcher::PointPos::start;

        if (SegmentMode == SEGMENT_MODE_Line) {
            EditCurve.resize(TransitionMode == TRANSITION_MODE_Free ? 2 : 3);
        }
        else if (SegmentMode == SEGMENT_MODE_Arc) {
            EditCurve.resize(32);
        }
    }

    // FoamCAD (BUG-4073): whether a click is on the point the last segment ended at, so a double
    // click ends the polyline. The second press of a double click snaps to that vertex, whose
    // position comes back in single precision, so the exact comparison above never matched.
    bool onLastPoint(Base::Vector2d onSketchPos)
    {
        if (firstsegment) {
            return false;
        }
        if (previousCurve != -1 && getPreselectPoint() != -1) {
            int GeoId;
            Sketcher::PointPos PosId;
            sketchgui->getSketchObject()->getGeoVertexIndex(getPreselectPoint(), GeoId, PosId);
            if (GeoId == previousCurve && PosId == previousPosId) {
                return true;
            }
        }
        double scale = std::max({1.0, std::abs(EditCurve[0].x), std::abs(EditCurve[0].y)});
        if (hasSegmentPress && (onSketchPos - segmentPress).Length() <= 1e-6 * scale) {
            // FoamCAD M7 D-R09-1: a press where the last segment was placed (the second press of
            // a double click) ends the polyline too. A perpendicular/tangent segment ends at the
            // projection of that press, not at it, so the vertex test above misses it.
            return true;
        }
        return (onSketchPos - EditCurve[0]).Length() <= 1e-6 * scale;
    }

    // FoamCAD (BUG-3488/BUG-3141): the old second-click and release code. Places the segment
    // ending at onSketchPos inside the one polyline transaction. Returns true when the polyline
    // is finished (closed, or double click); the caller then moves to End and touches nothing.
    bool placeSegment(Base::Vector2d onSketchPos)
    {
        // exit on clicking at the same position (e.g. double click)
        if (onSketchPos == EditCurve[0] || onLastPoint(onSketchPos)) {
            return true;
        }

        bool closing = false;
        if (getPreselectPoint() != -1 && firstPosId != Sketcher::PointPos::none) {
            int GeoId;
            Sketcher::PointPos PosId;
            sketchgui->getSketchObject()->getGeoVertexIndex(getPreselectPoint(), GeoId, PosId);
            if (sketchgui->getSketchObject()->arePointsCoincident(GeoId, PosId, firstCurve, firstPosId)) {
                closing = true;
            }
        }
        else if (getPreselectCross() == 0 && firstPosId != Sketcher::PointPos::none) {
            // close line started at root point
            if (sketchgui->getSketchObject()
                    ->arePointsCoincident(-1, Sketcher::PointPos::start, firstCurve, firstPosId)) {
                closing = true;
            }
        }

        if (SegmentMode == SEGMENT_MODE_Arc && !boost::math::isnormal(arcRadius)) {
            return false;
        }

        // FoamCAD (BUG-3141): one transaction from the first segment to the end of the polyline
        // (was one "Add line/arc to sketch polyline" step per segment).
        if (!polylineOpen) {
            if (!Gui::Command::hasPendingCommand()) {
                Gui::Command::openCommand(QT_TRANSLATE_NOOP("Command", "Add sketch polyline"));
            }
            polylineOpen = true;
        }

        if (SegmentMode == SEGMENT_MODE_Line) {
            // issue the geometry
            try {
                Gui::cmdAppObjectArgs(
                    sketchgui->getObject(),
                    "addGeometry(Part.LineSegment(App.Vector(%f,%f,0),App.Vector(%f,%f,0)),%s)",
                    EditCurve[0].x,
                    EditCurve[0].y,
                    EditCurve[1].x,
                    EditCurve[1].y,
                    constructionModeAsBooleanText()
                );
            }
            catch (const Base::Exception&) {
                Gui::NotifyError(
                    sketchgui,
                    QT_TRANSLATE_NOOP("Notifications", "Error"),
                    QT_TRANSLATE_NOOP("Notifications", "Failed to add line")
                );
                return false;  // the segments already placed stay in the open transaction
            }
        }
        else if (SegmentMode == SEGMENT_MODE_Arc) {  // We're dealing with an Arc
            try {
                Gui::cmdAppObjectArgs(
                    sketchgui->getObject(),
                    "addGeometry(Part.ArcOfCircle"
                    "(Part.Circle(App.Vector(%f,%f,0),App.Vector(0,0,1),%f),%f,%f),%s)",
                    CenterPoint.x,
                    CenterPoint.y,
                    std::abs(arcRadius),
                    std::min(startAngle, endAngle),
                    std::max(startAngle, endAngle),
                    constructionModeAsBooleanText()
                );
            }
            catch (const Base::Exception&) {
                Gui::NotifyError(
                    sketchgui,
                    QT_TRANSLATE_NOOP("Notifications", "Error"),
                    QT_TRANSLATE_NOOP("Notifications", "Failed to add arc")
                );
                return false;
            }
        }
        firstsegment = false;

        int lastCurve = getHighestCurveIndex();
        // issue the constraint
        if (previousPosId != Sketcher::PointPos::none) {
            Sketcher::PointPos lastStartPosId = (SegmentMode == SEGMENT_MODE_Arc
                                                 && startAngle > endAngle)
                ? Sketcher::PointPos::end
                : Sketcher::PointPos::start;
            Sketcher::PointPos lastEndPosId = (SegmentMode == SEGMENT_MODE_Arc
                                               && startAngle > endAngle)
                ? Sketcher::PointPos::start
                : Sketcher::PointPos::end;
            // in case of a tangency constraint, the coincident constraint is redundant
            std::string constrType = "Coincident";
            if (!suppressTransition && previousCurve != -1) {
                if (TransitionMode == TRANSITION_MODE_Tangent) {
                    constrType = "Tangent";
                }
                else if (TransitionMode == TRANSITION_MODE_Perpendicular_L
                         || TransitionMode == TRANSITION_MODE_Perpendicular_R) {
                    constrType = "Perpendicular";
                }
            }
            Gui::cmdAppObjectArgs(
                sketchgui->getObject(),
                "addConstraint(Sketcher.Constraint('%s',%i,%i,%i,%i)) ",
                constrType.c_str(),
                previousCurve,
                static_cast<int>(previousPosId),
                lastCurve,
                static_cast<int>(lastStartPosId)
            );

            if (SnapMode == SNAP_MODE_45Degree && !closing) {
                // -360, -315, -270, -225, -180, -135, -90, -45,  0, 45,  90, 135, 180, 225,
                // 270, 315, 360
                //  N/A,    a, perp,    a,  par,    a,perp,   a,N/A,  a,perp,   a, par, a,perp,
                //  a, N/A

                // #3974: if in radians, the printf %f defaults to six decimals, which leads to
                // loss of precision
                double arcAngle
                    = abs(round((endAngle - startAngle) / (std::numbers::pi / 4)) * 45);  // in degrees

                Gui::cmdAppObjectArgs(
                    sketchgui->getObject(),
                    "addConstraint(Sketcher.Constraint('Angle',%i,App.Units."
                    "Quantity('%f deg'))) ",
                    lastCurve,
                    arcAngle
                );
            }
            if (closing) {
                // close the loop by constrain to the first curve point
                Gui::cmdAppObjectArgs(
                    sketchgui->getObject(),
                    "addConstraint(Sketcher.Constraint('Coincident',%i,%i,%i,%i)) ",
                    lastCurve,
                    static_cast<int>(lastEndPosId),
                    firstCurve,
                    static_cast<int>(firstPosId)
                );
            }

            tryAutoRecomputeIfNotSolve(sketchgui->getObject<Sketcher::SketchObject>());
        }

        bool avoidredundant = sketchgui->AvoidRedundant.getValue()
            && sketchgui->Autoconstraints.getValue();

        if (closing) {

            if (avoidredundant) {
                if (SegmentMode == SEGMENT_MODE_Line) {  // avoid redundant constraints.
                    if (sugConstr1.size() > 0) {
                        removeRedundantHorizontalVertical(
                            sketchgui->getObject<Sketcher::SketchObject>(),
                            sugConstr1,
                            sugConstr2
                        );
                    }
                    else {
                        removeRedundantHorizontalVertical(
                            sketchgui->getObject<Sketcher::SketchObject>(),
                            virtualsugConstr1,
                            sugConstr2
                        );
                    }
                }
            }

            if (!sugConstr2.empty()) {
                // exclude any coincidence constraints
                std::vector<AutoConstraint> sugConstr;
                for (unsigned int i = 0; i < sugConstr2.size(); i++) {
                    if (sugConstr2[i].Type != Sketcher::Coincident) {
                        sugConstr.push_back(sugConstr2[i]);
                    }
                }
                // FoamCAD (BUG-3141): inside the polyline transaction
                DrawSketchHandler::createAutoConstraints(
                    sugConstr,
                    getHighestCurveIndex(),
                    Sketcher::PointPos::end,
                    /*createowncommand=*/false
                );
                sugConstr2.clear();
            }

            tryAutoRecomputeIfNotSolve(sketchgui->getObject<Sketcher::SketchObject>());
            return true;
        }

        // Add auto constraints
        if (!sugConstr1.empty()) {  // this is relevant only to the very first point
            // FoamCAD (BUG-3141): inside the polyline transaction
            DrawSketchHandler::createAutoConstraints(
                sugConstr1,
                getHighestCurveIndex(),
                Sketcher::PointPos::start,
                /*createowncommand=*/false
            );
            sugConstr1.clear();
        }

        if (avoidredundant) {
            if (SegmentMode == SEGMENT_MODE_Line) {  // avoid redundant constraints.
                if (sugConstr1.size() > 0) {
                    removeRedundantHorizontalVertical(
                        sketchgui->getObject<Sketcher::SketchObject>(),
                        sugConstr1,
                        sugConstr2
                    );
                }
                else {
                    removeRedundantHorizontalVertical(
                        sketchgui->getObject<Sketcher::SketchObject>(),
                        virtualsugConstr1,
                        sugConstr2
                    );
                }
            }
        }

        virtualsugConstr1 = sugConstr2;  // these are the initial constraints for the next
                                         // iteration.

        if (!sugConstr2.empty()) {
            // FoamCAD (BUG-3141): inside the polyline transaction
            DrawSketchHandler::createAutoConstraints(
                sugConstr2,
                getHighestCurveIndex(),
                (SegmentMode == SEGMENT_MODE_Arc && startAngle > endAngle)
                    ? Sketcher::PointPos::start
                    : Sketcher::PointPos::end,
                /*createowncommand=*/false
            );
            sugConstr2.clear();
        }

        tryAutoRecomputeIfNotSolve(sketchgui->getObject<Sketcher::SketchObject>());

        // remember the vertex for the next rounds constraint..
        previousCurve = getHighestCurveIndex();
        previousPosId = (SegmentMode == SEGMENT_MODE_Arc && startAngle > endAngle)
            ? Sketcher::PointPos::start
            : Sketcher::PointPos::end;  // cw arcs are rendered in reverse

        // setup for the next line segment
        // calculate dirVec and EditCurve[0]
        updateTransitionData(previousCurve, previousPosId);

        applyCursor();
        if (SegmentMode == SEGMENT_MODE_Arc) {
            TransitionMode = TRANSITION_MODE_Tangent;
            EditCurve.resize(3);
            EditCurve[2] = EditCurve[0];
        }
        else {
            TransitionMode = TRANSITION_MODE_Free;
            EditCurve.resize(2);
        }
        SegmentMode = SEGMENT_MODE_Line;
        SnapMode = SNAP_MODE_Free;
        EditCurve[1] = EditCurve[0];

        segmentPress = onSketchPos;  // FoamCAD M7 D-R09-1, see onLastPoint()
        hasSegmentPress = true;

        // FoamCAD (BUG-3488): fresh on-view parameters for the next segment.
        toolWidgetManager.resetControls();
        auto snapHandle = std::make_unique<SnapManager::SnapHandle>(nullptr, onSketchPos);
        mouseMove(*snapHandle);  // trigger an update of EditCurve
        updateHint();
        return false;
    }

    // FoamCAD (BUG-3488): tangent direction of the arc segment for the transition mode.
    Base::Vector2d arcTangent() const
    {
        if (TransitionMode == TRANSITION_MODE_Perpendicular_L) {
            return Base::Vector2d(-dirVec.y, dirVec.x);
        }
        if (TransitionMode == TRANSITION_MODE_Perpendicular_R) {
            return Base::Vector2d(dirVec.y, -dirVec.x);
        }
        return Base::Vector2d(dirVec.x, dirVec.y);  // Tangent
    }

protected:
    SEGMENT_MODE SegmentMode;
    TRANSITION_MODE TransitionMode;
    SNAP_MODE SnapMode;
    bool suppressTransition;

    std::vector<Base::Vector2d> EditCurve;
    int firstCurve;
    int previousCurve;
    Sketcher::PointPos firstPosId;
    Sketcher::PointPos previousPosId;
    // the latter stores those constraints that a first point would have been given in absence of
    // the transition mechanism
    std::vector<AutoConstraint> sugConstr1, sugConstr2, virtualsugConstr1;

    Base::Vector2d CenterPoint;
    Base::Vector3d dirVec;
    double startAngle, endAngle, arcRadius;

    bool firstsegment;

    // FoamCAD (BUG-3141): true while the polyline transaction is open.
    bool polylineOpen = false;
    // FoamCAD (BUG-3488): last position drawn (the enforced one), used by typed values.
    Base::Vector2d lastPosition;
    // FoamCAD M7 D-R09-1: the press that placed the last segment (onLastPoint()).
    Base::Vector2d segmentPress;
    bool hasSegmentPress = false;

    void updateTransitionData(int GeoId, Sketcher::PointPos PosId)
    {

        // Use updated startPoint/endPoint as autoconstraints can modify the position
        const Part::Geometry* geom = sketchgui->getSketchObject()->getGeometry(GeoId);
        if (geom->is<Part::GeomLineSegment>()) {
            const Part::GeomLineSegment* lineSeg = static_cast<const Part::GeomLineSegment*>(geom);
            dirVec.Set(
                lineSeg->getEndPoint().x - lineSeg->getStartPoint().x,
                lineSeg->getEndPoint().y - lineSeg->getStartPoint().y,
                0.f
            );
            if (PosId == Sketcher::PointPos::start) {
                dirVec *= -1;
                EditCurve[0] = Base::Vector2d(lineSeg->getStartPoint().x, lineSeg->getStartPoint().y);
            }
            else {
                EditCurve[0] = Base::Vector2d(lineSeg->getEndPoint().x, lineSeg->getEndPoint().y);
            }
        }
        else if (geom->is<Part::GeomArcOfCircle>()) {
            const Part::GeomArcOfCircle* arcSeg = static_cast<const Part::GeomArcOfCircle*>(geom);
            if (PosId == Sketcher::PointPos::start) {
                EditCurve[0] = Base::Vector2d(
                    arcSeg->getStartPoint(/*emulateCCW=*/true).x,
                    arcSeg->getStartPoint(/*emulateCCW=*/true).y
                );
                dirVec = Base::Vector3d(0.f, 0.f, -1.0)
                    % (arcSeg->getStartPoint(/*emulateCCW=*/true) - arcSeg->getCenter());
            }
            else {
                EditCurve[0] = Base::Vector2d(
                    arcSeg->getEndPoint(/*emulateCCW=*/true).x,
                    arcSeg->getEndPoint(/*emulateCCW=*/true).y
                );
                dirVec = Base::Vector3d(0.f, 0.f, 1.0)
                    % (arcSeg->getEndPoint(/*emulateCCW=*/true) - arcSeg->getCenter());
            }
        }
        dirVec.Normalize();
    }
};

// FoamCAD (BUG-3488): controller specialisations for Polyline.
template<>
auto DSHLineSetControllerBase::getState(int labelindex) const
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
        default:
            THROWM(Base::ValueError, "Label index without an associated machine state")
    }
}

template<>
void DSHLineSetController::configureToolWidget()
{
    onViewParameters[OnViewParameter::First]->setLabelType(Gui::SoDatumLabel::DISTANCEX);
    onViewParameters[OnViewParameter::Second]->setLabelType(Gui::SoDatumLabel::DISTANCEY);

    if (handler->SegmentMode == DrawSketchHandlerLineSet::SEGMENT_MODE_Arc) {
        onViewParameters[OnViewParameter::Third]->setLabelType(
            Gui::SoDatumLabel::RADIUS,
            Gui::EditableDatumLabel::Function::Dimensioning
        );
    }
    else {
        onViewParameters[OnViewParameter::Third]->setLabelType(
            Gui::SoDatumLabel::DISTANCE,
            Gui::EditableDatumLabel::Function::Dimensioning
        );
    }
    onViewParameters[OnViewParameter::Fourth]->setLabelType(
        Gui::SoDatumLabel::ANGLE,
        Gui::EditableDatumLabel::Function::Dimensioning
    );
}

template<>
void DSHLineSetControllerBase::doEnforceControlParameters(Base::Vector2d& onSketchPos)
{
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
            auto& thirdParam = onViewParameters[OnViewParameter::Third];
            auto& fourthParam = onViewParameters[OnViewParameter::Fourth];
            const Base::Vector2d start = handler->EditCurve[0];

            if (handler->SegmentMode == DrawSketchHandlerLineSet::SEGMENT_MODE_Line) {
                if (thirdParam->isSet) {
                    double length = thirdParam->getValue();
                    if (length < Precision::Confusion() && thirdParam->hasFinishedEditing) {
                        unsetOnViewParameter(thirdParam.get());
                        // FoamCAD BUG-3587 (R717): say why the typed 0 is taken back, as the
                        // single Line tool does (the ribbon's Line is this tool, D31). The
                        // status bar shows the main-window property as a refusal.
                        Gui::NotifyUserError(
                            handler->sketchgui->getSketchObject(),
                            QT_TRANSLATE_NOOP("Notifications", "Invalid Value"),
                            QT_TRANSLATE_NOOP("Notifications", "The length of a line can't be 0.")
                        );
                        if (auto* window = Gui::getMainWindow()) {
                            window->setProperty(
                                "foamcadRefusal",
                                QCoreApplication::translate(
                                    "Notifications",
                                    "The length of a line can't be 0."
                                )
                            );
                        }
                        return;
                    }
                }

                if (handler->TransitionMode == DrawSketchHandlerLineSet::TRANSITION_MODE_Free) {
                    // free line: length and angle, as the Line tool
                    Base::Vector2d dir = onSketchPos - start;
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
                        onSketchPos = start + thirdParam->getValue() * dir;
                    }
                    else if (fourthParam->isSet) {
                        onSketchPos.ProjectToLine(onSketchPos - start, dir);
                        onSketchPos += start;
                    }
                }
                else if (thirdParam->isSet) {
                    // tangent / perpendicular line: the direction comes from the previous
                    // segment, only the length is typed
                    Base::Vector2d dir(handler->dirVec.x, handler->dirVec.y);
                    if (handler->TransitionMode != DrawSketchHandlerLineSet::TRANSITION_MODE_Tangent) {
                        Base::Vector2d perp(-dir.y, dir.x);
                        dir = ((onSketchPos - start) * perp) < 0 ? perp * -1.0 : perp;
                    }
                    onSketchPos = start + thirdParam->getValue() * dir;
                }
            }
            else {
                // arc: radius and sweep angle, the start tangent comes from the transition
                if (!thirdParam->isSet && !fourthParam->isSet) {
                    return;
                }

                Base::Vector2d tangent = handler->arcTangent();
                Base::Vector2d rel = onSketchPos - start;
                double cross = tangent.x * rel.y - tangent.y * rel.x;

                double radius = 0.0;  // signed as in the handler (negative: counter-clockwise)
                if (thirdParam->isSet) {
                    double r = thirdParam->getValue();
                    if (r < Precision::Confusion()) {
                        if (thirdParam->hasFinishedEditing) {
                            unsetOnViewParameter(thirdParam.get());
                        }
                        return;
                    }
                    radius = cross > 0 ? -r : r;
                }
                else {
                    radius = rel.Length() / (2.0 * sin(tangent.GetAngle(rel)));
                    if (cross > 0) {
                        radius = -radius;
                    }
                    if (!std::isfinite(radius) || fabs(radius) < Precision::Confusion()) {
                        return;
                    }
                }

                Base::Vector2d center = start + Base::Vector2d(radius * tangent.y, -radius * tangent.x);
                Base::Vector2d rs = start - center;

                if (fourthParam->isSet) {
                    double sweep = Base::toRadians(fabs(fourthParam->getValue()));
                    if (sweep < Precision::Confusion()
                        || sweep > 2 * std::numbers::pi - Precision::Confusion()) {
                        if (fourthParam->hasFinishedEditing) {
                            unsetOnViewParameter(fourthParam.get());
                        }
                        return;
                    }
                    if (radius >= 0) {
                        sweep = -sweep;  // clockwise, as the handler draws it
                    }
                    onSketchPos = center
                        + Base::Vector2d(
                                      rs.x * cos(sweep) - rs.y * sin(sweep),
                                      rs.x * sin(sweep) + rs.y * cos(sweep)
                        );
                }
                else {
                    Base::Vector2d rp = onSketchPos - center;
                    if (rp.Length() < Precision::Confusion()) {
                        return;
                    }
                    onSketchPos = center + rp * (fabs(radius) / rp.Length());
                }
            }
        } break;
        default:
            break;
    }
}

template<>
void DSHLineSetController::adaptParameters(Base::Vector2d onSketchPos)
{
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
            Base::Vector3d start = toVector3d(handler->EditCurve[0]);

            if (handler->SegmentMode == DrawSketchHandlerLineSet::SEGMENT_MODE_Line) {
                Base::Vector2d vec = handler->EditCurve[1] - handler->EditCurve[0];

                if (!thirdParam->isSet) {
                    setOnViewParameterValue(OnViewParameter::Third, vec.Length());
                }

                double range = vec.Angle();
                if (!fourthParam->isSet) {
                    setOnViewParameterValue(OnViewParameter::Fourth, Base::toDegrees(range), Base::Unit::Angle);
                }

                thirdParam->setPoints(start, toVector3d(handler->EditCurve[1]));
                fourthParam->setPoints(start, Base::Vector3d());
                fourthParam->setLabelRange(range);
            }
            else {
                double sweep = handler->endAngle - handler->startAngle;

                if (!thirdParam->isSet) {
                    setOnViewParameterValue(OnViewParameter::Third, std::abs(handler->arcRadius));
                }

                if (!fourthParam->isSet) {
                    setOnViewParameterValue(
                        OnViewParameter::Fourth,
                        Base::toDegrees(std::abs(sweep)),
                        Base::Unit::Angle
                    );
                }

                Base::Vector3d center = toVector3d(handler->CenterPoint);
                thirdParam->setPoints(center, start);
                fourthParam->setPoints(center, Base::Vector3d());
                fourthParam->setLabelStartAngle(std::min(handler->startAngle, handler->endAngle));
                fourthParam->setLabelRange(std::abs(sweep));
            }
        } break;
        default:
            break;
    }
}

template<>
void DSHLineSetController::computeNextDrawSketchHandlerMode()
{
    switch (handler->state()) {
        case SelectMode::SeekFirst: {
            auto& firstParam = onViewParameters[OnViewParameter::First];
            auto& secondParam = onViewParameters[OnViewParameter::Second];

            if (firstParam->hasFinishedEditing && secondParam->hasFinishedEditing) {
                handler->beginPolyline(handler->lastPosition);
                handler->setNextState(SelectMode::SeekSecond);
            }
        } break;
        case SelectMode::SeekSecond: {
            bool lengthDone = onViewParameters[OnViewParameter::Third]->hasFinishedEditing;
            bool angleDone = onViewParameters[OnViewParameter::Fourth]->hasFinishedEditing;

            // a tangent/perpendicular line only needs its length; others need both values
            bool lengthOnly = handler->SegmentMode == DrawSketchHandlerLineSet::SEGMENT_MODE_Line
                && handler->TransitionMode != DrawSketchHandlerLineSet::TRANSITION_MODE_Free;
            bool ready = lengthOnly ? lengthDone : (lengthDone && angleDone);

            // placeSegment() rebuilds the on-view parameters for the next segment, so nothing
            // here touches them after the call.
            if (ready && handler->placeSegment(handler->lastPosition)) {
                handler->setNextState(SelectMode::End);
            }
        } break;
        default:
            break;
    }
}

}  // namespace SketcherGui


#endif  // SKETCHERGUI_DrawSketchHandlerLineSet_H
