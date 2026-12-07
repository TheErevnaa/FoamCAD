// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   FoamCAD (PLAN-019 P6-OPEN): routes Std_Open and file drops of a       *
 *   FoamCAD document through the stepped-open driver (Gui/open_session)   *
 *   instead of the blocking Application::open.                            *
 ***************************************************************************/

#ifndef GUI_STEPPED_OPEN_H
#define GUI_STEPPED_OPEN_H

#include <QString>
#include <FCGlobal.h>

namespace Gui
{

class GuiExport SteppedOpen
{
public:
    /*!
     * Opens a .foamcad/.FCStd file in time slices (Mod/FoamCAD/Gui/open_session.py).
     * Returns true when the driver took the file; the caller then does nothing more.
     * Returns false - and the caller must use the stock synchronous open - when stepping is off
     * (FOAMCAD_STEPPED_OPEN=0, FOAMCAD_EXECUTION=inline), the module is not importable, the file is
     * not a FoamCAD document or is already open.
     * \param markClean the document is marked unmodified once open (file drops do this)
     */
    static bool tryOpen(const QString& file, bool markClean);
};

}  // namespace Gui

#endif  // GUI_STEPPED_OPEN_H
