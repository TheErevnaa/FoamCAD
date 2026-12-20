// SPDX-License-Identifier: LGPL-2.1-or-later

// M7 hosted start-up (2026-12-19, handover check 4): with EREVNAA_HOSTED and EREVNAA_HOST_RECT set, the
// splash is centred on the rect before it is first shown, and the main window gets the host rect instead of
// the saved geometry. Tab behaviour (check 5): hosted, the main window has no minimise button, while maximise
// and close stay. Without EREVNAA_HOSTED nothing changes.

#include <FCConfig.h>

#ifdef FC_OS_WIN32
# include <windows.h>
#endif

#include <QEvent>
#include <QMainWindow>
#include <QGuiApplication>
#include <QPixmap>
#include <QScreen>
#include <QSplashScreen>
#include <QTest>

#include "Gui/HostedStartup.h"

using namespace Gui;

namespace
{

// Records the widget's geometry at the moment it is shown.
class ShowSpy: public QObject
{
public:
    bool eventFilter(QObject* watched, QEvent* event) override
    {
        if (event->type() == QEvent::Show && !shown) {
            shown = true;
            atShow = static_cast<QWidget*>(watched)->frameGeometry();
        }
        return false;
    }
    bool shown = false;
    QRect atShow;
};

// The main window's buttons as shown: Qt's flags, and on Windows the native title bar's style.
struct Buttons
{
    bool minimise;
    bool maximise;
    bool close;
};

Buttons shownButtons(Qt::WindowFlags flags)
{
    QMainWindow window;
    window.setWindowFlags(flags);
    window.resize(400, 300);
    window.show();
    const Qt::WindowFlags shown = window.windowFlags();
    Buttons buttons {shown.testFlag(Qt::WindowMinimizeButtonHint),
                     shown.testFlag(Qt::WindowMaximizeButtonHint),
                     shown.testFlag(Qt::WindowCloseButtonHint)};
#ifdef FC_OS_WIN32
    if (QGuiApplication::platformName() == QLatin1String("windows")) {
        const LONG style = GetWindowLongW(reinterpret_cast<HWND>(window.winId()), GWL_STYLE);
        buttons.minimise = buttons.minimise && (style & WS_MINIMIZEBOX);
        buttons.maximise = buttons.maximise && (style & WS_MAXIMIZEBOX);
        buttons.close = buttons.close && (style & WS_SYSMENU);
    }
#endif
    window.close();
    return buttons;
}

}  // namespace

class testHostedStartup: public QObject
{
    Q_OBJECT

private:
    // A rect inside the first screen, away from its centre, in native pixels.
    QRect hostNative() const
    {
        QScreen* screen = QGuiApplication::primaryScreen();
        const QRect g = screen->geometry();
        const qreal dpr = screen->devicePixelRatio();
        const QRect native(g.topLeft(), (QSizeF(g.size()) * dpr).toSize());
        return {native.x() + 10, native.y() + 20, native.width() / 2, native.height() / 2};
    }
    static QByteArray text(const QRect& r)
    {
        return QByteArray::number(r.x()) + ',' + QByteArray::number(r.y()) + ','
            + QByteArray::number(r.width()) + ',' + QByteArray::number(r.height());
    }

private Q_SLOTS:

    void cleanup()
    {
        qunsetenv("EREVNAA_HOSTED");
        qunsetenv("EREVNAA_HOST_RECT");
    }

    void test_ParseRect()  // NOLINT
    {
        QCOMPARE(HostedStartup::parseRect("2560,40,1920,992").value_or(QRect()), QRect(2560, 40, 1920, 992));
        QCOMPARE(HostedStartup::parseRect(" -1900 , 10,800,600 ").value_or(QRect()), QRect(-1900, 10, 800, 600));
        QVERIFY(!HostedStartup::parseRect(""));
        QVERIFY(!HostedStartup::parseRect("1,2,3"));
        QVERIFY(!HostedStartup::parseRect("1,2,0,4"));
        QVERIFY(!HostedStartup::parseRect("a,2,3,4"));
    }

    void test_NotHostedChangesNothing()  // NOLINT
    {
        qputenv("EREVNAA_HOST_RECT", text(hostNative()));
        QVERIFY(!HostedStartup::isHosted());
        QVERIFY(!HostedStartup::hostRect());
        QVERIFY(!HostedStartup::mainWindowFrame(QSize(1800, 1000)));  // saved geometry applies
    }

    void test_SplashCentredOnHostRectBeforeShown()  // NOLINT
    {
        qputenv("EREVNAA_HOSTED", "Erevnaa.AI");
        qputenv("EREVNAA_HOST_RECT", text(hostNative()));
        const auto rect = HostedStartup::hostRect();
        QVERIFY(rect);

        QPixmap pixmap(200, 100);
        pixmap.fill(Qt::darkBlue);
        QSplashScreen splash(pixmap);
        ShowSpy spy;
        splash.installEventFilter(&spy);
        QVERIFY(!splash.isVisible());

        HostedStartup::showCentredOnHost(&splash);

        QVERIFY(spy.shown);
        QVERIFY(qAbs(spy.atShow.center().x() - rect->center().x()) <= 1);
        QVERIFY(qAbs(spy.atShow.center().y() - rect->center().y()) <= 1);
        QCOMPARE(splash.frameGeometry().topLeft(), spy.atShow.topLeft());  // not moved after it was shown
        splash.close();
    }

    void test_MainWindowAtHostRectNotSavedGeometry()  // NOLINT
    {
        qputenv("EREVNAA_HOSTED", "Erevnaa.AI");
        qputenv("EREVNAA_HOST_RECT", text(hostNative()));
        const auto frame = HostedStartup::mainWindowFrame(QSize(1800, 1000));
        QVERIFY(frame);
        QCOMPARE(*frame, *HostedStartup::hostRect());
    }

    void test_HostedMainWindowMaximiseOnlyButtons()  // NOLINT
    {
        const Qt::WindowFlags standalone = QMainWindow().windowFlags();
        const Buttons own = shownButtons(HostedStartup::windowFlags(standalone));
        QVERIFY(own.minimise);  // not hosted: all three, as before
        QVERIFY(own.maximise);
        QVERIFY(own.close);

        qputenv("EREVNAA_HOSTED", "Erevnaa.AI");
        const Buttons hosted = shownButtons(HostedStartup::windowFlags(standalone));
        QVERIFY(!hosted.minimise);
        QVERIFY(hosted.maximise);
        QVERIFY(hosted.close);  // the host's tab closes FoamCAD through the window's own close
    }

    void test_NoRectFallsBackToDefaultSizeOnHostScreen()  // NOLINT
    {
        qputenv("EREVNAA_HOSTED", "Erevnaa.AI");
        qputenv("EREVNAA_HOST_RECT", "not a rect");
        QVERIFY(!HostedStartup::hostRect());
        const QRect area = HostedStartup::hostArea();
        QVERIFY(!area.isEmpty());
        const auto frame = HostedStartup::mainWindowFrame(QSize(100, 80));
        QVERIFY(frame);
        QCOMPARE(frame->size(), QSize(100, 80));
        QCOMPARE(frame->center(), area.center());
    }
};

QTEST_MAIN(testHostedStartup)

#include "HostedStartup.moc"
