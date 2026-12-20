// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   FoamCAD (M7 hosted start-up, 2026-12-19): start in place when another *
 *   program (Erevnaa.AI) shows FoamCAD in one of its tabs.                *
 ***************************************************************************/

#include <FCConfig.h>

#ifdef FC_OS_WIN32
# include <windows.h>
#endif

#include <QCursor>
#include <QEventLoop>
#include <QGuiApplication>
#include <QList>
#include <QScreen>
#include <QTimer>
#include <QWidget>
#include <QWindow>

#include "HostedStartup.h"

namespace Gui::HostedStartup
{

namespace
{

// A screen's device-independent geometry keeps its native top-left; only the extent is scaled.
QRect nativeGeometry(const QScreen* screen)
{
    const QRect g = screen->geometry();
    return {g.topLeft(), (QSizeF(g.size()) * screen->devicePixelRatio()).toSize()};
}

QRect toLogical(const QRect& native)
{
    const auto screens = QGuiApplication::screens();
    for (const QScreen* screen : screens) {
        if (nativeGeometry(screen).contains(native.center())) {
            const QPointF origin = screen->geometry().topLeft();
            const qreal dpr = screen->devicePixelRatio();
            const QPointF topLeft = origin + QPointF(native.topLeft() - origin.toPoint()) / dpr;
            return {topLeft.toPoint(), (QSizeF(native.size()) / dpr).toSize()};
        }
    }
    return native;
}

}  // namespace

bool isHosted()
{
    return !qgetenv("EREVNAA_HOSTED").trimmed().isEmpty();
}

std::optional<QRect> parseRect(const QByteArray& text)
{
    const QList<QByteArray> parts = text.trimmed().split(',');
    if (parts.size() != 4) {
        return std::nullopt;
    }
    int values[4];
    for (int i = 0; i < 4; ++i) {
        bool ok = false;
        values[i] = parts[i].trimmed().toInt(&ok);
        if (!ok) {
            return std::nullopt;
        }
    }
    if (values[2] <= 0 || values[3] <= 0) {
        return std::nullopt;
    }
    return QRect(values[0], values[1], values[2], values[3]);
}

std::optional<QRect> hostRect()
{
    if (!isHosted()) {
        return std::nullopt;
    }
    const auto native = parseRect(qgetenv("EREVNAA_HOST_RECT"));
    if (!native) {
        return std::nullopt;
    }
    return toLogical(*native);
}

QRect hostArea()
{
    if (const auto rect = hostRect()) {
        return *rect;
    }
#ifdef FC_OS_WIN32
    // No rect: the host is the window in front (the user just opened FoamCAD from it). Take the work area
    // of the monitor that holds the most of it.
    if (HWND front = GetForegroundWindow()) {
        DWORD pid = 0;
        GetWindowThreadProcessId(front, &pid);
        MONITORINFO info {};
        info.cbSize = sizeof(info);
        if (pid != GetCurrentProcessId()
            && GetMonitorInfoW(MonitorFromWindow(front, MONITOR_DEFAULTTONEAREST), &info)) {
            const RECT& r = info.rcWork;
            return toLogical(QRect(r.left, r.top, r.right - r.left, r.bottom - r.top));
        }
    }
#endif
    QScreen* screen = QGuiApplication::screenAt(QCursor::pos());
    if (!screen) {
        screen = QGuiApplication::primaryScreen();
    }
    return screen ? screen->availableGeometry() : QRect();
}

std::optional<QRect> mainWindowFrame(const QSize& defaultSize)
{
    if (!isHosted()) {
        return std::nullopt;
    }
    if (const auto rect = hostRect()) {
        return *rect;
    }
    const QRect area = hostArea();
    QRect frame(QPoint(), defaultSize.boundedTo(area.size()));
    frame.moveCenter(area.center());
    return frame;
}

Qt::WindowFlags windowFlags(Qt::WindowFlags flags)
{
    if (!isHosted()) {
        return flags;
    }
    // inside a tab minimise means nothing: title, system menu, maximise/restore and close (the host's tab
    // closes FoamCAD through it) only
    return (flags & ~Qt::WindowMinimizeButtonHint) | Qt::CustomizeWindowHint | Qt::WindowTitleHint
        | Qt::WindowSystemMenuHint | Qt::WindowMaximizeButtonHint | Qt::WindowCloseButtonHint;
}

void showCentredOnHost(QWidget* widget)
{
    const QRect area = hostArea();
    if (!area.isEmpty()) {
        widget->move(area.center() - QRect(QPoint(), widget->frameGeometry().size()).center());
    }
    widget->show();
}

void waitForProperty(QObject* object, const char* name, int timeoutMs)
{
    if (object->property(name).toBool()) {
        return;
    }
    QEventLoop loop;
    QTimer poll;
    QObject::connect(&poll, &QTimer::timeout, &loop, [&]() {
        if (object->property(name).toBool()) {
            loop.quit();
        }
    });
    poll.start(10);
    QTimer::singleShot(timeoutMs, &loop, &QEventLoop::quit);
    loop.exec();
}

void hideHelperWindow(QWindow* window)
{
    window->setFlags(Qt::Tool | Qt::FramelessWindowHint);
    window->setGeometry(-32000, -32000, 1, 1);
}

}  // namespace Gui::HostedStartup
