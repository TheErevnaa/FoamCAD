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

#ifndef SKETCHERGUI_EditDatumDialog_H
#define SKETCHERGUI_EditDatumDialog_H

#include <QObject>
#include <QPointer>
#include <QString>
#include <memory>
#include <string>

namespace Gui
{
class QuantitySpinBox;
}


namespace Sketcher
{
class Constraint;
class SketchObject;
}  // namespace Sketcher

namespace SketcherGui
{
class ViewProviderSketch;
class Ui_InsertDatum;

bool checkConstraintName(const Sketcher::SketchObject* sketch, std::string constraintName);

class EditDatumDialog: public QObject
{
    Q_OBJECT

public:
    EditDatumDialog(ViewProviderSketch* vp, int ConstrNbr);
    EditDatumDialog(Sketcher::SketchObject* pcSketch, int ConstrNbr);
    ~EditDatumDialog() override;

    int exec(bool atCursor = true);
    bool isSuccess();

    // FoamCAD PLAN-021 A3-01: a non-modal value box at the cursor in the 3D view replaces the modal
    // dialog (core change: Sketcher offers no Python hook for it). It commits on Enter, Tab, focus-out,
    // a click anywhere else or the next pick; Esc keeps the dimension as placed (`placed`) or leaves an
    // existing one unchanged. No transaction is reopened afterwards (BUG-4267/4375): a tool that stays
    // armed opens its own at the next pick. Returns false when no 3D view can host it; the caller then
    // uses exec().
    static bool editInPlace(Sketcher::SketchObject* pcSketch, int ConstrNbr, bool placed);
    // FoamCAD BUG-4201: a tool that ends while its in-place box is still open finishes the box first, as
    // Esc in the box does (a placed dimension is kept as placed).
    static void finishOpenInPlace();

protected:
    bool eventFilter(QObject* watched, QEvent* event) override;

private:
    void startInPlace(QWidget* host, bool placed);
    void finishInPlace(bool apply);
    void applyInPlace();
    bool dropRedundantNewDimension();

    QPointer<Gui::QuantitySpinBox> inPlace;
    QString inPlaceStart;
    bool inPlacePlaced = false;
    bool inPlaceDone = false;
    bool formulaOpen = false;

private:
    Sketcher::SketchObject* sketch;
    Sketcher::Constraint* Constr;
    int ConstrNbr;
    bool success = false;  // FoamCAD BUG-2380: the SketchObject constructor (in-place edit) left it unset
    std::unique_ptr<Ui_InsertDatum> ui_ins_datum;

private Q_SLOTS:
    void accepted();
    void rejected();
    void drivingToggled(bool);
    void datumChanged();
    void formEditorOpened(bool);

private:
    void performAutoScale(double newDatum);
};

}  // namespace SketcherGui
#endif  // SKETCHERGUI_DrawSketchHandler_H
