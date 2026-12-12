/***************************************************************************
 *   Copyright (c) 2015 Werner Mayer <wmayer[at]users.sourceforge.net>     *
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


#ifndef GUI_APPLICATION_H
#define GUI_APPLICATION_H

#include "GuiApplicationNativeEventAware.h"
#include <Base/Interpreter.h>  // For Base::SystemExitException
#include <QList>
#include <memory>

class QSessionManager;

namespace Gui
{
/** Override QCoreApplication::notify() to fetch exceptions in Qt widgets
 * properly that are not handled in the event handler or slot.
 */
class GUIApplication: public GUIApplicationNativeEventAware
{
    Q_OBJECT

public:
    explicit GUIApplication(int& argc, char** argv);
    ~GUIApplication() override;

    /**
     * Make forwarding events exception-safe and get more detailed information
     * where an unhandled exception comes from.
     */
    bool notify(QObject* receiver, QEvent* event) override;

    /**
     * FoamCAD BUG-4438: true while this thread delivers a paint or an update request (the window's
     * backing store is being painted). Pumping events then (processEvents) paints the window again
     * inside that paint: Qt warns "Recursive repaint detected" and the outer painter is left on a
     * finished backing store, which crashed in Qt6Gui.
     */
    static bool isPainting();

    /// FoamCAD BUG-4687: how many event deliveries are on this thread's stack.
    static int deliveryDepth();
    /// FoamCAD BUG-4695: the innermost delivery on this thread is a timer or a queued call, where a waiting
    /// script runs; never a widget being taken apart.
    static bool inTimerDelivery();

    /**
     * FoamCAD BUG-4489: pumps events for a progress indicator (processEvents). Inside a document
     * restore (App::Application::isRestoring) user input and socket notifiers wait for the restore
     * to end and isRestorePumping() is true meanwhile: a timer that fires in that pump must not run
     * commands against the half-restored document (Command::invoke defers itself, testActive and
     * CommandPy.isActive answer from the action's current state). Outside a restore it is a plain
     * processEvents().
     */
    static void pumpEvents();
    static bool isRestorePumping();

    /// Pointer to exceptions caught in Qt event handler
    std::shared_ptr<Base::SystemExitException> caughtException;

public Q_SLOTS:
    void commitData(QSessionManager& manager);

protected:
    bool event(QEvent* event) override;
};

class GUISingleApplication: public GUIApplication
{
    Q_OBJECT

public:
    explicit GUISingleApplication(int& argc, char** argv);
    ~GUISingleApplication() override;

    bool isRunning() const;
    bool sendMessage(const QString& message, int timeout = 5000);

private Q_SLOTS:
    void receiveConnection();
    void processMessages();
    void readFromSocket();

Q_SIGNALS:
    void messageReceived(const QList<QString>&);

private:
    class Private;
    QScopedPointer<Private> d_ptr;
};

class WheelEventFilter: public QObject
{
    Q_OBJECT

public:
    explicit WheelEventFilter(QObject* parent);
    bool eventFilter(QObject* obj, QEvent* ev) override;
};

}  // namespace Gui

#endif  // GUI_APPLICATION_H
