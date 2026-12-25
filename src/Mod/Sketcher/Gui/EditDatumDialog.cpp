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


/// Qt Include Files
#include <Inventor/sensors/SoSensor.h>
#include <QApplication>
#include <QCursor>
#include <QDialog>
#include <QFocusEvent>
#include <QKeyEvent>
#include <QPointer>
#include <QTimer>
#include <algorithm>
#include <limits>


#include <Base/Tools.h>
#include <Gui/Application.h>
#include <Gui/CommandT.h>
#include <Gui/Document.h>
#include <Gui/MainWindow.h>
#include <Gui/Notifications.h>
#include <Gui/View3DInventor.h>
#include <Gui/View3DInventorViewer.h>
#include <Gui/Document.h>
#include <Mod/Part/App/Geometry.h>
#include <Mod/Sketcher/App/GeometryFacade.h>
#include <Mod/Sketcher/App/SketchObject.h>
#include <App/AutoTransaction.h>
#include <App/Datums.h>

#include "EditDatumDialog.h"
#include "CommandSketcherTools.h"
#include "Utils.h"
#include "ViewProviderSketch.h"
#include "SketcherSettings.h"
#include "ui_InsertDatum.h"

#include <numeric>


using namespace SketcherGui;

/* TRANSLATOR SketcherGui::EditDatumDialog */

bool SketcherGui::checkConstraintName(const Sketcher::SketchObject* sketch, std::string constraintName)
{
    if (constraintName != Base::Tools::getIdentifier(constraintName)) {
        Gui::NotifyUserError(
            sketch,
            QT_TRANSLATE_NOOP("Notifications", "Value Error"),
            QT_TRANSLATE_NOOP(
                "Notifications",
                "Invalid constraint name (must only contain alphanumericals and "
                "underscores, and must not start with digit)"
            )
        );
        return false;
    }

    return true;
}


EditDatumDialog::EditDatumDialog(ViewProviderSketch* vp, int ConstrNbr)
    : ConstrNbr(ConstrNbr)
    , success(false)
{
    sketch = vp->getSketchObject();
    const std::vector<Sketcher::Constraint*>& Constraints = sketch->Constraints.getValues();
    Constr = Constraints[ConstrNbr];
}

EditDatumDialog::EditDatumDialog(Sketcher::SketchObject* pcSketch, int ConstrNbr)
    : sketch(pcSketch)
    , ConstrNbr(ConstrNbr)
{
    const std::vector<Sketcher::Constraint*>& Constraints = sketch->Constraints.getValues();
    Constr = Constraints[ConstrNbr];
}

EditDatumDialog::~EditDatumDialog()
{}

int EditDatumDialog::exec(bool atCursor)
{
    // Return if constraint doesn't have editable value
    if (Constr->isDimensional()) {

        if (sketch->hasConflicts()) {
            Gui::TranslatedUserWarning(
                sketch,
                QObject::tr("Dimensional constraint"),
                QObject::tr(
                    "Not allowed to edit the datum because the "
                    "sketch contains conflicting constraints"
                )
            );
            return QDialog::Rejected;
        }

        Base::Quantity init_val;

        QDialog dlg(Gui::getMainWindow());
        if (!ui_ins_datum) {
            ui_ins_datum.reset(new Ui_InsertDatum);
            ui_ins_datum->setupUi(&dlg);
        }
        double datum = Constr->getValue();

        ui_ins_datum->labelEdit->setEntryName(QByteArray("DatumValue"));
        if (Constr->Type == Sketcher::Angle) {
            datum = Base::toDegrees<double>(datum);
            dlg.setWindowTitle(tr("Insert Angle"));
            init_val.setUnit(Base::Unit::Angle);
            ui_ins_datum->label->setText(tr("Angle:"));
            ui_ins_datum->labelEdit->setParamGrpPath(
                QByteArray("User parameter:BaseApp/History/SketcherAngle")
            );
        }
        else if (Constr->Type == Sketcher::Radius) {
            dlg.setWindowTitle(tr("Insert Radius"));
            init_val.setUnit(Base::Unit::Length);
            ui_ins_datum->label->setText(tr("Radius:"));
            ui_ins_datum->labelEdit->setParamGrpPath(
                QByteArray("User parameter:BaseApp/History/SketcherLength")
            );
        }
        else if (Constr->Type == Sketcher::Diameter) {
            dlg.setWindowTitle(tr("Insert Diameter"));
            init_val.setUnit(Base::Unit::Length);
            ui_ins_datum->label->setText(tr("Diameter:"));
            ui_ins_datum->labelEdit->setParamGrpPath(
                QByteArray("User parameter:BaseApp/History/SketcherLength")
            );
        }
        else if (Constr->Type == Sketcher::Weight) {
            dlg.setWindowTitle(tr("Insert Weight"));
            ui_ins_datum->label->setText(tr("Weight:"));
            ui_ins_datum->labelEdit->setParamGrpPath(
                QByteArray("User parameter:BaseApp/History/SketcherWeight")
            );
        }
        else if (Constr->Type == Sketcher::SnellsLaw) {
            dlg.setWindowTitle(tr("Refractive Index Ratio", "Constraint_SnellsLaw"));
            ui_ins_datum->label->setText(tr("Ratio n2/n1:", "Constraint_SnellsLaw"));
            ui_ins_datum->labelEdit->setParamGrpPath(
                QByteArray("User parameter:BaseApp/History/SketcherRefrIndexRatio")
            );
            ui_ins_datum->labelEdit->setSingleStep(0.05);
        }
        else {
            dlg.setWindowTitle(tr("Insert Length"));
            init_val.setUnit(Base::Unit::Length);
            ui_ins_datum->label->setText(tr("Length:"));
            ui_ins_datum->labelEdit->setParamGrpPath(
                QByteArray("User parameter:BaseApp/History/SketcherLength")
            );
        }

        init_val.setValue(datum);

        ui_ins_datum->labelEdit->setValue(init_val);
        ui_ins_datum->labelEdit->pushToHistory();
        ui_ins_datum->labelEdit->selectNumber();
        ui_ins_datum->labelEdit->bind(sketch->Constraints.createPath(ConstrNbr));
        ui_ins_datum->name->setText(QString::fromStdString(Constr->Name));

        ui_ins_datum->cbDriving->setChecked(!Constr->isDriving);

        connect(ui_ins_datum->cbDriving, &QCheckBox::toggled, this, &EditDatumDialog::drivingToggled);
        connect(
            ui_ins_datum->labelEdit,
            qOverload<const Base::Quantity&>(&Gui::QuantitySpinBox::valueChanged),
            this,
            &EditDatumDialog::datumChanged
        );
        connect(
            ui_ins_datum->labelEdit,
            &Gui::QuantitySpinBox::showFormulaDialog,
            this,
            &EditDatumDialog::formEditorOpened
        );
        connect(&dlg, &QDialog::accepted, this, &EditDatumDialog::accepted);
        connect(&dlg, &QDialog::rejected, this, &EditDatumDialog::rejected);

        if (atCursor) {
            dlg.show();  // Need to show the dialog so geometry is computed
            QRect pg = dlg.parentWidget()->geometry();
            int Xmin = pg.x() + 10;
            int Ymin = pg.y() + 10;
            int Xmax = pg.x() + pg.width() - dlg.geometry().width() - 10;
            int Ymax = pg.y() + pg.height() - dlg.geometry().height() - 10;
            int x = Xmax < Xmin ? (Xmin + Xmax) / 2
                                : std::min(std::max(QCursor::pos().x(), Xmin), Xmax);
            int y = Ymax < Ymin ? (Ymin + Ymax) / 2
                                : std::min(std::max(QCursor::pos().y(), Ymin), Ymax);
            dlg.setGeometry(x, y, dlg.geometry().width(), dlg.geometry().height());
        }

        return dlg.exec();
    }

    return QDialog::Rejected;
}

// FoamCAD BUG-4201: the in-place box that owns the open transaction, if any.
static QPointer<EditDatumDialog> openInPlaceBox;

// FoamCAD BUG-4201: the Dimension tool reset itself after the placing click and left the open "Dimension"
// transaction (with the new dimension) to the box; Esc on the view then ended the tool, whose deactivated()
// aborted that transaction and took the placed dimension out. The tool finishes the box first.
void EditDatumDialog::finishOpenInPlace()
{
    EditDatumDialog* box = openInPlaceBox.data();
    if (box && box->inPlace && !box->inPlaceDone) {
        box->finishInPlace(false);
    }
    openInPlaceBox.clear();
}

// FoamCAD PLAN-021 A3-01: in-place value box instead of the modal dialog (no Python hook in Sketcher).
bool EditDatumDialog::editInPlace(Sketcher::SketchObject* pcSketch, int ConstrNbr, bool placed)
{
    const auto& constraints = pcSketch->Constraints.getValues();
    if (ConstrNbr < 0 || ConstrNbr >= static_cast<int>(constraints.size())
        || !constraints[ConstrNbr]->isDimensional() || pcSketch->hasConflicts()) {
        return false;  // exec() reports the conflict, as before
    }
    auto view = qobject_cast<Gui::View3DInventor*>(Gui::getMainWindow()->activeWindow());
    if (!view) {
        return false;
    }
    auto editor = new EditDatumDialog(pcSketch, ConstrNbr);
    editor->startInPlace(view, placed);
    openInPlaceBox = editor;  // BUG-4201
    // FoamCAD BUG-2928: the box owns the open command until Enter, Esc or a click away. Called from a
    // command's activated() (Constrain Distance/Radius/Angle... on a selection), Gui::Command::_invoke's
    // AutoTransaction would otherwise commit it on return, and the typed value (with the first
    // dimension's auto-scale) became a second undo step. No-op outside an AutoTransaction.
    if (placed && Gui::Command::hasPendingCommand()) {
        App::AutoTransaction::setEnable(false);
    }
    return true;
}

// FoamCAD BUG-3578: give the in-place box the keyboard back on the next event-loop turn when something
// other than the person moved it away (the view taking the focus at the end of the double-click that opened
// the box, a selection refresh, a window reactivation). Nothing typed yet: the first key replaces the number.
static void reclaimInPlaceFocus(QObject* context, Gui::QuantitySpinBox* inPlace, const QString& start)
{
    QPointer<Gui::QuantitySpinBox> box(inPlace);
    QTimer::singleShot(0, context, [box, start]() {
        if (box && box->isVisible() && !box->hasFocus()) {
            box->setFocus(Qt::ActiveWindowFocusReason);  // the typed text goes on where it was
            if (box->text() == start) {
                box->selectNumber();
            }
        }
    });
}

void EditDatumDialog::startInPlace(QWidget* host, bool placed)
{
    inPlacePlaced = placed;
    Base::Quantity init_val;
    double datum = Constr->getValue();
    if (Constr->Type == Sketcher::Angle) {
        datum = Base::toDegrees<double>(datum);
        init_val.setUnit(Base::Unit::Angle);
    }
    else if (Constr->Type != Sketcher::Weight && Constr->Type != Sketcher::SnellsLaw) {
        init_val.setUnit(Base::Unit::Length);
    }
    init_val.setValue(datum);

    inPlace = new Gui::QuantitySpinBox(host);
    inPlace->setObjectName(QStringLiteral("SketcherInPlaceDatum"));
    inPlace->setButtonSymbols(QAbstractSpinBox::NoButtons);
    inPlace->setMinimum(-std::numeric_limits<int>::max());
    inPlace->setMaximum(std::numeric_limits<int>::max());
    inPlace->setValue(init_val);
    inPlace->bind(sketch->Constraints.createPath(ConstrNbr));
    inPlace->adjustSize();
    inPlace->resize(
        std::max(inPlace->width(), inPlace->fontMetrics().horizontalAdvance(inPlace->text()) + 24),
        inPlace->height());
    // FoamCAD BUG-4655: the box takes the place of the dimension's own label, so it never hides half of
    // it. The pointer stands on the label when it is not drawn yet (a dimension placed by a click).
    QPoint label = QCursor::pos();
    if (auto vp = dynamic_cast<ViewProviderSketch*>(
            Gui::Application::Instance->getViewProvider(sketch))) {
        vp->getDatumLabelScreenPos(ConstrNbr, label);
    }
    QPoint at = host->mapFromGlobal(label) - QPoint(inPlace->width() / 2, inPlace->height() / 2);
    at.setX(std::clamp(at.x(), 0, std::max(0, host->width() - inPlace->width())));
    at.setY(std::clamp(at.y(), 0, std::max(0, host->height() - inPlace->height())));
    inPlace->move(at);
    inPlaceStart = inPlace->text();
    connect(inPlace, &Gui::QuantitySpinBox::showFormulaDialog, this, [this](bool open) {
        formulaOpen = open;
    });
    connect(inPlace, &QObject::destroyed, this, [this]() {
        if (!inPlaceDone) {  // the view closed under the box: nothing to apply to
            inPlaceDone = true;
            qApp->removeEventFilter(this);
            deleteLater();
        }
    });
    inPlace->installEventFilter(this);
    qApp->installEventFilter(this);
    inPlace->show();
    inPlace->setFocus(Qt::OtherFocusReason);
    inPlace->selectNumber();
    // BUG-3578: the double-click that opened the box is still being handled; the view takes the focus back
    // when it ends, and the typed digits went to the view's shortcuts (0 = isometric).
    reclaimInPlaceFocus(this, inPlace, inPlaceStart);
}

bool EditDatumDialog::eventFilter(QObject* watched, QEvent* event)
{
    if (!inPlace || inPlaceDone || formulaOpen) {
        return QObject::eventFilter(watched, event);
    }
    if (watched == inPlace && event->type() == QEvent::KeyPress) {
        int key = static_cast<QKeyEvent*>(event)->key();
        if (key == Qt::Key_Return || key == Qt::Key_Enter || key == Qt::Key_Tab) {
            finishInPlace(true);
            return true;
        }
        if (key == Qt::Key_Escape) {
            finishInPlace(false);
            return true;
        }
    }
    else if (watched == inPlace && event->type() == QEvent::FocusOut) {
        // FoamCAD BUG-3105: commit only when the person moved the focus (Tab, a click, a shortcut).
        // Leaving the window and coming back (Alt+Tab, another application in front) deactivates
        // the window and, on reactivation, MainWindow::setActiveWindow gives the 3D view the focus
        // (OtherFocusReason); that is not the person leaving the box, so it neither commits the
        // start value nor ends the edit. The box takes the focus back below.
        auto reason = static_cast<QFocusEvent*>(event)->reason();
        if (reason == Qt::TabFocusReason || reason == Qt::BacktabFocusReason
            || reason == Qt::MouseFocusReason || reason == Qt::ShortcutFocusReason) {
            finishInPlace(true);
        }
        else if (reason != Qt::ActiveWindowFocusReason && reason != Qt::PopupFocusReason) {
            reclaimInPlaceFocus(this, inPlace, inPlaceStart);  // BUG-3578: taken by code, not the person
        }
    }
    else if (event->type() == QEvent::ApplicationActivate
             || (event->type() == QEvent::WindowActivate && watched == inPlace->window())) {
        reclaimInPlaceFocus(this, inPlace, inPlaceStart);
    }
    else if ((event->type() == QEvent::MouseButtonPress
              || event->type() == QEvent::MouseButtonDblClick)
             && !QApplication::activePopupWidget()) {
        auto widget = qobject_cast<QWidget*>(watched);
        if (widget && widget != inPlace && !inPlace->isAncestorOf(widget)) {
            finishInPlace(true);  // click-away or the next pick: commit first, then let the click through
        }
    }
    return QObject::eventFilter(watched, event);
}

void EditDatumDialog::finishInPlace(bool apply)
{
    inPlaceDone = true;
    qApp->removeEventFilter(this);
    inPlace->removeEventFilter(this);
    inPlace->hide();
    inPlace->deleteLater();
    deleteLater();

    if (!apply || (inPlace->text() == inPlaceStart && !inPlace->hasExpression())) {
        if (inPlacePlaced && dropRedundantNewDimension()) {
            // BUG-4267: a repeated dimension is not added (no undo step)
        }
        else if (inPlacePlaced) {
            Gui::Command::commitCommand();  // keep the new dimension at the value it was placed with
            tryAutoRecompute(sketch);
        }
        else {
            Gui::Command::abortCommand();  // an existing dimension stays as it was
            sketch->recomputeFeature();
        }
    }
    else {
        applyInPlace();
    }
    // FoamCAD BUG-4267/4375: no transaction is reopened for the armed Dimension tool. Its next pick opens its own
    // (restartCommand), but an idle "Dimension" transaction took the first write after a refused dimension (a solve
    // rewrites Geometry while Constraints is touched) and was then committed by the next transaction opened
    // elsewhere: an undo step that changed nothing, which Esc did not remove.
}

// FoamCAD BUG-4267/4192 (R12-B): the C++ notification reached only the notification area, and FoamCAD's solver
// feedback then reported the dropped dimension as "redundant constraint(s) removed (Auto remove redundants)". The
// refusal also goes to FoamCAD's prompt zone and Notices through the main-window property FoamCAD's status bar
// watches (Mod/FoamCAD/Gui/statusbar.py, REFUSAL_PROPERTY), as refuseHorVer does.
static void refuseDimension(
    Sketcher::SketchObject* sketch,
    const QString& text,
    const QString& title = QObject::tr("Dimension not added")
)
{
    Gui::TranslatedUserWarning(sketch, title, text);
    if (auto window = Gui::getMainWindow()) {
        window->setProperty("foamcadRefusal", text);
    }
}

// FoamCAD BUG-4267 (R12-B): the abort rolls the sketch back but leaves it touched, so the next recompute ran inside
// the tool's reopened "Dimension" transaction and left an undo step that changed nothing. Settle it before reopening.
static void settleAfterAbort(Sketcher::SketchObject* sketch)
{
    if (sketch->isTouched() && !sketch->noRecomputes) {
        sketch->recomputeFeature();
    }
}

// FoamCAD BUG-4267: a new dimension that repeats what the sketch already fixes was committed and then taken out
// by Auto Remove Redundants (on by default, D33): an undo step that changed nothing, and no word. With the
// preference on, the placing command is aborted instead (no step) and the user is told why.
bool EditDatumDialog::dropRedundantNewDimension()
{
    ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Sketcher"
    );
    if (!hGrp->GetBool("AutoRemoveRedundants", false)) {
        return false;
    }
    sketch->solve();
    const std::vector<int>& redundant = sketch->getLastRedundant();  // 1-based
    if (std::find(redundant.begin(), redundant.end(), ConstrNbr + 1) == redundant.end()) {
        return false;
    }
    Gui::Command::abortCommand();
    sketch->solve();
    settleAfterAbort(sketch);
    refuseDimension(
        sketch,
        QObject::tr("The new dimension repeats what the other constraints already fix, so it was not added. "
                    "Make it a reference (K, X) to keep it as a measurement.")
    );
    success = false;
    return true;
}

// FoamCAD F-4-2: a size below this collapses the curve (the Pad on it had no volume and read "Up-to-date"). The same
// floor and rule as MIN_SIZE and datum_problem() in Mod/FoamCAD/foamcad/cad/sketch_datum.py. A DistanceX/Y may be 0
// or negative, but not 0 between the ends of a line that has no other extent. Returns the reason, or "".
static QString collapses(
    const Sketcher::SketchObject* sketch,
    const Sketcher::Constraint* constr,
    double value,
    const QString& typed
)
{
    constexpr double minSize = 1e-6;
    switch (constr->Type) {
        case Sketcher::Distance:
        case Sketcher::Radius:
        case Sketcher::Diameter:
            if (value >= minSize) {
                return {};
            }
            break;
        case Sketcher::DistanceX:
        case Sketcher::DistanceY: {
            const bool whole = constr->Second == Sketcher::GeoEnum::GeoUndef
                && constr->FirstPos == Sketcher::PointPos::none;
            const bool ends = constr->Second == constr->First
                && constr->FirstPos != constr->SecondPos
                && constr->FirstPos != Sketcher::PointPos::mid
                && constr->SecondPos != Sketcher::PointPos::mid;
            if (std::abs(value) >= minSize || constr->First < 0 || !(whole || ends)) {
                return {};
            }
            const Part::Geometry* geo = sketch->getGeometry(constr->First);
            if (!geo || !geo->is<Part::GeomLineSegment>()) {
                return {};
            }
            const Base::Vector3d across = sketch->getPoint(constr->First, Sketcher::PointPos::end)
                - sketch->getPoint(constr->First, Sketcher::PointPos::start);
            if (std::abs(constr->Type == Sketcher::DistanceX ? across.y : across.x) >= minSize) {
                return {};
            }
            break;
        }
        default:
            return {};
    }
    return QObject::tr("%1 is too small for a sketch size, which must be at least 1e-06 mm").arg(typed);
}

void EditDatumDialog::applyInPlace()
{
    QString refusal;
    try {
        if (inPlace->hasExpression()) {
            inPlace->apply();
        }
        else {
            Base::Quantity newQuant = inPlace->value();
            refusal = collapses(sketch, sketch->Constraints[ConstrNbr], newQuant.getValue(), inPlace->text());
            if (!refusal.isEmpty()) {
                throw Base::ValueError(refusal.toStdString());
            }
            auto unitString = Base::Tools::escapeQuotesFromString(newQuant.getUnit().getString());
            performAutoScale(newQuant.getValue());
            Gui::cmdAppObjectArgs(
                sketch,
                "setDatum(%i,App.Units.Quantity('%.17g %s'))",
                ConstrNbr,
                newQuant.getValue(),
                unitString
            );
        }
        if (inPlacePlaced && dropRedundantNewDimension()) {
            return;  // BUG-4267: a repeated dimension is not added (no undo step)
        }
        Gui::Command::commitCommand();
        sketch->ExpressionEngine.execute();  // as accepted() does
        sketch->solve();
        tryAutoRecompute(sketch);
        success = true;
    }
    catch (const Base::Exception& e) {
        // FoamCAD BUG-4192/4267 (R12-B): read why before the abort resets the solver's last result.
        const bool conflicts = refusal.isEmpty()
            && (sketch->getLastHasConflicts() || sketch->getLastDoF() < 0);
        const bool repeats = refusal.isEmpty() && !conflicts && !sketch->getLastRedundant().empty();
        Gui::Command::abortCommand();
        if (sketch->noRecomputes) {
            sketch->solve();
        }
        if (!inPlacePlaced) {
            // FoamCAD F-4-2: the refusal of an existing dimension's value was not shown at all
            refuseDimension(
                sketch,
                conflicts ? QObject::tr("%1 conflicts with the constraints already on the sketch. The dimension "
                                        "keeps its value.")
                                .arg(inPlace->text())
                          : QObject::tr("%1. The dimension keeps its value.").arg(QString::fromUtf8(e.what())),
                QObject::tr("Dimension not changed")
            );
        }
        else {
            settleAfterAbort(sketch);
            // FoamCAD BUG-4192: the abort above takes the new dimension out; say so and why.
            QString why;
            if (conflicts) {
                why = QObject::tr("The new dimension (%1) conflicts with the constraints already on the sketch, "
                                  "so it was not added. Change or delete the other dimension, or make this one "
                                  "a reference (K, X).")
                          .arg(inPlace->text());
            }
            else if (repeats) {
                why = QObject::tr("The new dimension repeats what the other constraints already fix, so it was "
                                  "not added. Make it a reference (K, X) to keep it as a measurement.");
            }
            else {
                why = QObject::tr("The new dimension was removed: %1. Make it a reference (K, X) to keep "
                                  "it as a measurement.")
                          .arg(QString::fromUtf8(e.what()));
            }
            refuseDimension(sketch, why);
        }
    }
}

void EditDatumDialog::accepted()
{
    Base::Quantity newQuant = ui_ins_datum->labelEdit->value();
    if (Constr->Type == Sketcher::SnellsLaw || Constr->Type == Sketcher::Weight
        || !newQuant.isDimensionless()) {

        // save the value for the history
        ui_ins_datum->labelEdit->pushToHistory();

        double newDatum = newQuant.getValue();

        try {
            const QString refusal = ui_ins_datum->cbDriving->isChecked() || ui_ins_datum->labelEdit->hasExpression()
                ? QString()
                : collapses(sketch, Constr, newDatum, ui_ins_datum->labelEdit->text());
            if (!refusal.isEmpty()) {
                throw Base::ValueError(refusal.toStdString());
            }

            /*if (ui_ins_datum->cbDriving->isChecked() == Constr->isDriving) {
                Gui::cmdAppObjectArgs(sketch, "toggleDriving(%i)", ConstrNbr);
            }*/

            if (!ui_ins_datum->cbDriving->isChecked()) {
                if (ui_ins_datum->labelEdit->hasExpression()) {
                    ui_ins_datum->labelEdit->apply();
                }
                else {
                    auto unitString = newQuant.getUnit().getString();
                    unitString = Base::Tools::escapeQuotesFromString(unitString);

                    performAutoScale(newDatum);

                    Gui::cmdAppObjectArgs(
                        sketch,
                        "setDatum(%i,App.Units.Quantity('%.17g %s'))",
                        ConstrNbr,
                        newDatum,
                        unitString
                    );
                }
            }

            std::string constraintName = ui_ins_datum->name->text().trimmed().toStdString();
            std::string currConstraintName = sketch->Constraints[ConstrNbr]->Name;

            if (constraintName != currConstraintName) {
                if (!SketcherGui::checkConstraintName(sketch, constraintName)) {
                    constraintName = currConstraintName;
                }

                Gui::cmdAppObjectArgs(
                    sketch,
                    "renameConstraint(%d, u'%s')",
                    ConstrNbr,
                    Base::Tools::escapeEncodeString(constraintName).c_str()
                );
            }

            Gui::Command::commitCommand();

            // THIS IS A WORK-AROUND NOT TO DELAY 0.19 RELEASE
            //
            // depsAreTouched is not returning true in this case.
            //
            // It appears related to a drastic change in how dependencies are calculated.
            //
            // This is NOT the solution, as there is no point in systematically executing the
            // ExpressionEngine on every dimensional constraint change. Just a quick fix to avoid
            // clearly unwanted behaviour in absence of time to actually fix the root cause.

            // if (sketch->noRecomputes && sketch->ExpressionEngine.depsAreTouched()) {
            sketch->ExpressionEngine.execute();
            sketch->solve();
            //}

            tryAutoRecompute(sketch);
            success = true;
        }
        catch (const Base::Exception& e) {
            Gui::NotifyUserError(sketch, QT_TRANSLATE_NOOP("Notifications", "Value Error"), e.what());

            Gui::Command::abortCommand();

            if (sketch->noRecomputes) {  // if setdatum failed, it is highly likely that solver
                                         // information is invalid.
                sketch->solve();
            }
        }
    }
}

void EditDatumDialog::rejected()
{
    Gui::Command::abortCommand();
    sketch->recomputeFeature();
}

bool EditDatumDialog::isSuccess()
{
    return success;
}

void EditDatumDialog::drivingToggled(bool state)
{
    if (state) {
        ui_ins_datum->labelEdit->setToLastUsedValue();
    }
    sketch->setDriving(ConstrNbr, !state);
    if (!sketch->noRecomputes) {  // if noRecomputes, solve() is already done by setDriving()
        sketch->solve();
    }
}

void EditDatumDialog::datumChanged()
{
    if (ui_ins_datum->labelEdit->text() != std::as_const(ui_ins_datum->labelEdit)->getHistory()[0]) {
        ui_ins_datum->cbDriving->setChecked(false);
    }
}

void EditDatumDialog::formEditorOpened(bool state)
{
    if (state) {
        ui_ins_datum->cbDriving->setChecked(false);
    }
}


// This function checks an object's visible flag recursively in a Gui::Document
// assuming that lastParent (if provided) is visible
bool isVisibleUpTo(App::DocumentObject* obj, Gui::Document* doc, App::DocumentObject* lastParent)
{
    while (obj && obj != lastParent) {
        auto parentviewprovider = doc->getViewProvider(obj);

        if (!parentviewprovider || !parentviewprovider->isVisible()) {
            return false;
        }
        obj = obj->getFirstParent();
    }
    return true;
}
bool hasVisualFeature(App::DocumentObject* obj, App::DocumentObject* rootObj, Gui::Document* doc)
{
    auto docObjects = doc->getDocument()->getObjects();
    for (auto object : docObjects) {

        // Presumably, the sketch that is being edited has visual features, but
        // that's not interesting
        if (object == obj) {
            continue;
        }

        // No need to continue analysis if the object's visible flag is down
        bool visible = isVisibleUpTo(object, doc, rootObj);
        if (!visible) {
            continue;
        }

        App::DocumentObject* link = object->getLinkedObject();
        if (link->getDocument() != doc->getDocument()) {
            Gui::Document* linkDoc = Gui::Application::Instance->getDocument(link->getDocument());
            if (linkDoc && hasVisualFeature(link, link, linkDoc)) {
                return true;
            }
            continue;
        }

        // Skip objects that are not of geometric nature
        if (!object->isDerivedFrom<App::GeoFeature>()) {
            continue;
        }

        // Skip datum objects
        if (object->isDerivedFrom<App::DatumElement>()) {
            continue;
        }

        // Skip container objects because getting their bounging box might
        // return a valid bounding box around annotations or datums
        if (object->hasExtension(App::GeoFeatureGroupExtension::getExtensionClassTypeId())) {
            continue;
        }

        // Get the bounding box of the object
        auto viewProvider = doc->getViewProvider(object);
        if (viewProvider && viewProvider->getBoundingBox().IsValid()) {
            return true;
        }
    }
    return false;
}

void EditDatumDialog::performAutoScale(double newDatum)
{
    ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Sketcher/dimensioning"
    );
    long autoScaleMode
        = hGrp->GetInt("AutoScaleMode", static_cast<int>(SketcherGui::AutoScaleMode::Always));

    // There is a single constraint in the sketch so it can
    // be used as a reference to scale the geometries around the origin
    // if there are external geometries, it is safe to assume that the sketch
    // was drawn with these geometries as scale references (use <= 2 because
    // the sketch axis are considered as external geometries)
    // if the sketch has blocked geometries, it is considered a scale indicator
    // and autoscale is not performed either
    if ((autoScaleMode == static_cast<int>(SketcherGui::AutoScaleMode::Always)
         || (autoScaleMode == static_cast<int>(SketcherGui::AutoScaleMode::WhenNoScaleFeatureIsVisible)
             && !hasVisualFeature(sketch, nullptr, Gui::Application::Instance->activeDocument())))
        && sketch->getExternalGeometryCount() <= 2 && !sketch->hasBlockConstraint()) {
        try {
            // Handle the case where multiple datum constraints are present but only one is scale
            // defining e.g. a bunch of angle constraints and a single length constraint
            int scaleDefiningConstraint = sketch->getSingleScaleDefiningConstraint();
            if (scaleDefiningConstraint != ConstrNbr) {
                return;
            }

            double oldDatum = sketch->getDatum(ConstrNbr);
            double scaleFactor = newDatum / oldDatum;
            if (scaleFactor <= 0) {
                return;  // FoamCAD F-4-2: 0 or a turned DistanceX/Y is no scale; the solver takes or refuses it
            }
            centerScale(scaleFactor);

            // Some constraints cannot be scaled so the actual datum constraint
            // might change index
            ConstrNbr = sketch->getSingleScaleDefiningConstraint();
        }
        catch (const Base::Exception& e) {
            Base::Console().error("Exception performing autoscale: %s\n", e.what());
        }
    }
}

#include "moc_EditDatumDialog.cpp"
