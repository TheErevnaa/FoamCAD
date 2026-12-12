// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2023 Werner Mayer <wmayer[at]users.sourceforge.net>     *
 *                                                                         *
 *   This file is part of FreeCAD.                                         *
 *                                                                         *
 *   FreeCAD is free software: you can redistribute it and/or modify it    *
 *   under the terms of the GNU Lesser General Public License as           *
 *   published by the Free Software Foundation, either version 2.1 of the  *
 *   License, or (at your option) any later version.                       *
 *                                                                         *
 *   FreeCAD is distributed in the hope that it will be useful, but        *
 *   WITHOUT ANY WARRANTY; without even the implied warranty of            *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU      *
 *   Lesser General Public License for more details.                       *
 *                                                                         *
 *   You should have received a copy of the GNU Lesser General Public      *
 *   License along with FreeCAD. If not, see                               *
 *   <https://www.gnu.org/licenses/>.                                      *
 *                                                                         *
 **************************************************************************/


#include <QApplication>
#include <QKeyEvent>
#include <QGuiApplication>


#include <chrono>

#include "PythonTracing.h"
#include "GuiApplication.h"
#include <App/Application.h>
#include <Base/Interpreter.h>

using namespace Gui;

using Clock = std::chrono::steady_clock;
using TimePoint = std::chrono::time_point<Clock>;


struct PythonTracing::Private
{
    bool active {false};
    int timeout {200};  // NOLINT

    // NOLINTBEGIN
    static int profilerInterval;
    static bool profilerDisabled;
    static int deliveryDepth;  // FoamCAD BUG-4687: the deliveries on the stack when the traced command started
    // NOLINTEND
};

// NOLINTBEGIN
int PythonTracing::Private::profilerInterval = 200;
bool PythonTracing::Private::profilerDisabled = false;
int PythonTracing::Private::deliveryDepth = 0;
// NOLINTEND

PythonTracing::PythonTracing()
    : d {std::make_unique<Private>()}
{}

PythonTracing::~PythonTracing() = default;

bool PythonTracing::isActive() const
{
    return d->active;
}

void PythonTracing::activate()
{
    d->active = true;
    setPythonTraceEnabled(true);
}

void PythonTracing::deactivate()
{
    d->active = false;
    setPythonTraceEnabled(false);
}

void PythonTracing::fetchFromSettings()
{
    const long defaultTimeout = 200;

    auto parameterGroup = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/PythonConsole"
    );
    int interval = static_cast<int>(parameterGroup->GetInt("ProfilerInterval", defaultTimeout));
    setTimeout(interval);
}

bool PythonTracing::interrupt() const
{
    if (isActive()) {
        PyErr_SetInterrupt();
        return true;
    }

    return false;
}

void PythonTracing::setTimeout(int ms)
{
    d->timeout = ms;
}

int PythonTracing::timeout() const
{
    return d->timeout;
}

void PythonTracing::setPythonTraceEnabled(bool enabled) const
{
    Py_tracefunc trace = nullptr;
    if (enabled && timeout() > 0) {
        Private::profilerInterval = timeout();
        Private::deliveryDepth = GUIApplication::deliveryDepth();
        trace = &tracer_callback;
    }
    else {
        Private::profilerDisabled = true;
    }

    Base::PyGILStateLocker lock;
    PyEval_SetTrace(trace, nullptr);
}

/*
 * This callback ensures that Qt runs its event loop (i.e. updates the GUI, processes keyboard and
 * mouse events, etc.) at least every 200 ms, even when there is long-running Python code on the
 * main thread. It is registered as the global trace function of the Python environment.
 *
 * WARNING! THIS IS PERFORMANCE-CRITICAL CODE!
 * This callback is even called for per-opcode events in the Python code, so unoptimized code could
 * dramatically slow down the execution of Python code and FoamCAD macros.
 */
int PythonTracing::tracer_callback(PyObject* obj, PyFrameObject* frame, int what, PyObject* arg)
{
    Q_UNUSED(obj)
    Q_UNUSED(frame)
    Q_UNUSED(what)
    Q_UNUSED(arg)

    // no need to check the time at every single Python opcode execution
    static int skipCounter = 0;
    if (++skipCounter < 1000) {
        return 0;
    }
    skipCounter = 0;

    static TimePoint lastCalledTime = Clock::now();
    TimePoint currTime = Clock::now();

    // if previous code object was executed
    if (Private::profilerDisabled) {
        Private::profilerDisabled = false;
        lastCalledTime = currTime;
    }

    const std::chrono::duration<double> duration = currTime - lastCalledTime;
    // FoamCAD BUG-4438: Python also runs inside a paint (Python event filters, paint handlers) while a
    // console command is traced, e.g. when the command's recompute pumps events. Pumping there paints
    // the window again inside its own paint ("Recursive repaint detected"), which crashed in Qt6Gui.
    // Wait for the paint to end; the next traced event pumps.
    // BUG-4687/4695: and only for the traced command's own Python, or Python a timer or a queued call runs
    // (a check waiting inside a menu or dialog). Leaving a sketch deletes its task panel; the events that
    // sends ran a Python event filter, the pump ran timers there, and their widget walks met the half-deleted
    // panel (crashes in Qt6Core, in the ribbon's and the start page's findChildren).
    if (1000.0 * duration.count() >= static_cast<double>(Private::profilerInterval)
        && !GUIApplication::isPainting()
        && (GUIApplication::deliveryDepth() <= Private::deliveryDepth
            || GUIApplication::inTimerDelivery())) {
        lastCalledTime = currTime;
        QGuiApplication::processEvents();
    }

    return 0;
}

// ------------------------------------------------------------------------------------------------

PythonTracingLocker::PythonTracingLocker(PythonTracing& trace)
    : trace {trace}
{
    trace.activate();
}

PythonTracingLocker::~PythonTracingLocker()
{
    trace.deactivate();
}

// ------------------------------------------------------------------------------------------------

PythonTracingWatcher::PythonTracingWatcher(QObject* parent)
    : QObject(parent)
{
    qApp->installEventFilter(this);
}

PythonTracingWatcher::~PythonTracingWatcher()
{
    qApp->removeEventFilter(this);
}

bool PythonTracingWatcher::eventFilter(QObject* object, QEvent* event)
{
    if (event && event->type() == QEvent::ShortcutOverride) {
        auto kevent = static_cast<QKeyEvent*>(event);
        if (kevent->key() == Qt::Key_C && kevent->modifiers() == Qt::ControlModifier) {
            if (trace.interrupt()) {
                return true;
            }
        }
    }

    return QObject::eventFilter(object, event);
}

PythonTracing& PythonTracingWatcher::getTrace()
{
    trace.fetchFromSettings();
    return trace;
}
