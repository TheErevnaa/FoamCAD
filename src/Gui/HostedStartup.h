// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   FoamCAD (M7 hosted start-up, 2026-12-19): start in place when another *
 *   program (Erevnaa.AI) shows FoamCAD in one of its tabs.                *
 ***************************************************************************/

#pragma once

#include <optional>

#include <FCGlobal.h>
#include <QRect>
#include <Qt>

class QByteArray;
class QObject;
class QWidget;
class QWindow;

namespace Gui::HostedStartup
{

// Start-up inside another program's tab (FoamCAD core patch, stated reason: the splash and the main window
// are placed by C++ start-up code before any FoamCAD module runs). The host (Erevnaa.AI) starts FoamCAD with
// EREVNAA_HOSTED=<name> and EREVNAA_HOST_RECT=x,y,w,h, the tab in physical desktop pixels (empty while the tab
// is not laid out yet). Without EREVNAA_HOSTED nothing here changes how FoamCAD starts.

/// EREVNAA_HOSTED is set and not empty.
GuiExport bool isHosted();
/// "x,y,w,h" with w, h > 0; nullopt when it cannot be read.
GuiExport std::optional<QRect> parseRect(const QByteArray& text);
/// EREVNAA_HOST_RECT mapped to Qt (device-independent) coordinates; nullopt when unset or unreadable.
GuiExport std::optional<QRect> hostRect();
/// The area to centre on: the host rect, else the available area of the screen holding the most of the
/// host's (foreground) window, else of the screen under the cursor.
GuiExport QRect hostArea();
/// Hosted: the frame rect the main window is first shown at, normal (never maximised, never the saved
/// geometry): the host rect, else `defaultSize` centred on hostArea(). Not hosted: nullopt.
GuiExport std::optional<QRect> mainWindowFrame(const QSize& defaultSize);
/// Hosted: the main window's flags without minimise (title, system menu, maximise/restore and close stay).
/// Not hosted: `flags` unchanged.
GuiExport Qt::WindowFlags windowFlags(Qt::WindowFlags flags);
/// Moves the not yet shown widget so it is centred on hostArea(), then shows it.
GuiExport void showCentredOnHost(QWidget* widget);
/// Runs the event loop until `object`'s property `name` is true, for at most `timeoutMs`.
GuiExport void waitForProperty(QObject* object, const char* name, int timeoutMs);
/// A start-up helper window that is never shown: a tool window, off every screen.
GuiExport void hideHelperWindow(QWindow* window);

}  // namespace Gui::HostedStartup
