/***************************************************************************
 *   Copyright (c) 2004 Jürgen Riegel <juergen.riegel@web.de>              *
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


#include <memory>
#include <string>
#include <vector>
#include <QApplication>
#include <QKeyEvent>
#include <QEvent>
#include <QDropEvent>
#include <QDragEnterEvent>
#include <QDateTime>
#include <QDir>
#include <QElapsedTimer>
#include <QFileInfo>
#include <QLayout>
#include <QMdiSubWindow>
#include <QMessageBox>
#include <QMimeData>
#include <QOpenGLWidget>
#include <QPainter>
#include <QPointer>
#include <QPrinter>
#include <QPrintDialog>
#include <QPrintEngine>
#include <QPrintPreviewDialog>
#include <QStackedWidget>
#include <QStatusBar>
#include <QSurfaceFormat>
#include <QTimer>
#include <QUrl>
#include <QWindow>
#include <Inventor/actions/SoGetPrimitiveCountAction.h>
#include <Inventor/fields/SoSFString.h>
#include <Inventor/nodes/SoOrthographicCamera.h>
#include <Inventor/nodes/SoPerspectiveCamera.h>
#include <Inventor/nodes/SoSeparator.h>
#include <Inventor/SoPickedPoint.h>


#include <App/Application.h>
#include <App/Document.h>
#include <App/GeoFeature.h>
#include <Base/Builder3D.h>
#include <Base/Console.h>
#include <Base/Interpreter.h>

#include <Gui/PreferencePages/DlgSettingsPDF.h>

#include "View3DInventor.h"
#include "View3DSettings.h"
#include "Application.h"
#include "BitmapFactory.h"
#include "Camera.h"
#include "Document.h"
#include "FileDialog.h"
#include "MainWindow.h"
#include "NaviCube.h"
#include "Navigation/NavigationStyle.h"
#include "SoFCDB.h"
#include "SoFCSelectionAction.h"
#include "SoFCVectorizeSVGAction.h"
#include "View3DInventorViewer.h"
#include "View3DPy.h"
#include "ViewProvider.h"
#include "ViewProviderDocumentObject.h"
#include "WaitCursor.h"

#ifdef FC_OS_WIN32
# ifndef NOMINMAX
#  define NOMINMAX
# endif
# include <windows.h>
# include <winspool.h>
#endif

#include "Utilities.h"

using namespace Gui;

void GLOverlayWidget::paintEvent(QPaintEvent*)
{
    QPainter paint(this);
    paint.drawImage(0, 0, image);
    paint.end();
}

/* TRANSLATOR Gui::View3DInventor */

TYPESYSTEM_SOURCE_ABSTRACT(Gui::View3DInventor, Gui::MDIView)

View3DInventor::View3DInventor(
    Gui::Document* pcDocument,
    QWidget* parent,
    const QOpenGLWidget* sharewidget,
    Qt::WindowFlags wflags
)
    : MDIView(pcDocument, parent, wflags)
    , _viewerPy(nullptr)
{
    stack = new QStackedWidget(this);
    // important for highlighting
    setMouseTracking(true);
    // accept drops on the window, get handled in dropEvent, dragEnterEvent
    setAcceptDrops(true);

    // anti-aliasing settings
    bool smoothing = false;
    bool glformat = false;
    int samples = View3DInventorViewer::getNumSamples();
    QSurfaceFormat f;

    if (samples > 1) {
        glformat = true;
        f.setSamples(samples);
    }
    else if (samples > 0) {
        smoothing = true;
    }

    if (glformat) {
        _viewer = new View3DInventorViewer(f, this, sharewidget);
    }
    else {
        _viewer = new View3DInventorViewer(this, sharewidget);
    }

    if (smoothing) {
        _viewer->getSoRenderManager()->getGLRenderAction()->setSmoothing(true);
    }

    // create the inventor widget and set the defaults
    _viewer->setDocument(this->_pcDocument);
    stack->addWidget(_viewer->getWidget());
    // upstream forum thread 6055
    // describes a minor error but trying to fix it leads to a major issue
    // upstream forum thread 6085
    // so the change is commented out
    // By default, the wheel events are processed by the 3d view AND the mdi area.
    //_viewer->getGLWidget()->setAttribute(Qt::WA_NoMousePropagation);
    setCentralWidget(stack);

    // apply the user settings
    applySettings();

    stopSpinTimer = new QTimer(this);
    connect(stopSpinTimer, &QTimer::timeout, this, &View3DInventor::stopAnimating);

    setWindowIcon(Gui::BitmapFactory().pixmap("Document"));
}

void View3DInventor::adoptDocument(Gui::Document* pcDocument)
{
    MDIView::adoptDocument(pcDocument);
    if (_pcDocument == pcDocument) {
        _viewer->setDocument(_pcDocument);
    }
}

View3DInventor::~View3DInventor()
{
    if (_pcDocument) {
        SoCamera* Cam = _viewer->getSoRenderManager()->getCamera();
        if (Cam) {
            _pcDocument->saveCameraSettings(SoFCDB::writeNodesToString(Cam).c_str());
        }
    }

    viewSettings.reset();

    // If we destroy this viewer by calling 'delete' directly the focus proxy widget which is
    // defined by a widget in SoQtViewer isn't reset. This widget becomes a dangling pointer and
    // makes the application crash. (Probably it's better to destroy this viewer by calling
    // close().) See also Gui::Document::~Document().
    QWidget* foc = qApp->focusWidget();
    if (foc) {
        QWidget* par = foc->parentWidget();
        while (par) {
            if (par == this) {
                foc->setFocusProxy(nullptr);
                foc->clearFocus();
                break;
            }
            par = par->parentWidget();
        }
    }

    if (_viewerPy) {
        Base::PyGILStateLocker lock;
        Py_DECREF(_viewerPy);
    }

    // here is from time to time trouble!!!
    delete _viewer;
    _viewer = nullptr;  // FoamCAD BUG-4484: a print that runs while the view is torn down sees it is gone
}

void View3DInventor::deleteSelf()
{
    _viewer->setSceneGraph(nullptr);
    _viewer->setDocument(nullptr);
    MDIView::deleteSelf();
}

View3DInventor* View3DInventor::clone()
{
    auto mdiView = _pcDocument->createView(getClassTypeId(), CreateViewMode::Clone);
    auto view3D = static_cast<View3DInventor*>(mdiView);

    view3D->cloneFrom(*this);
    view3D->getViewer()->setAxisCross(getViewer()->hasAxisCross());

    // FIXME: Add parameter to define behaviour by the calling instance
    // View provider editing

    int editMode;
    ViewProvider* editViewProvider = _pcDocument->getInEdit(nullptr, nullptr, &editMode);
    if (editViewProvider) {
        getViewer()->resetEditingViewProvider();
        view3D->getViewer()->setEditingViewProvider(editViewProvider, editMode);
    }

    return view3D;
}

PyObject* View3DInventor::getPyObject()
{
    if (!_viewerPy) {
        _viewerPy = new View3DInventorPy(this);
    }

    Py_INCREF(_viewerPy);
    return _viewerPy;
}

void View3DInventor::applySettings()
{
    viewSettings = std::make_unique<View3DSettings>(
        App::GetApplication().GetParameterGroupByPath("User parameter:BaseApp/Preferences/View"),
        _viewer
    );
    naviSettings = std::make_unique<NaviCubeSettings>(
        App::GetApplication().GetParameterGroupByPath("User parameter:BaseApp/Preferences/NaviCube"),
        _viewer
    );
    viewSettings->applySettings();
    naviSettings->applySettings();
}

void View3DInventor::onRename(Gui::Document* pDoc)
{
    SoSFString name;
    name.setValue(pDoc->getDocument()->getName());
    SoFCDocumentAction cAct(name);
    cAct.apply(_viewer->getSceneGraph());
}

void View3DInventor::onUpdate()
{
#ifdef FC_LOGUPDATECHAIN
    Base::Console().log("Acti: Gui::View3DInventor::onUpdate()");
#endif
    update();
    _viewer->redraw();
}

void View3DInventor::viewAll()
{
    _viewer->viewAll();
}

const char* View3DInventor::getName() const
{
    return "View3DInventor";
}

namespace
{
// FoamCAD BUG-4467: whether the printer's driver asks where to write its output itself (the port "PORTPROMPT:":
// Microsoft Print to PDF, the XPS writer). Its own Save box picks a file FoamCAD never learns, so FoamCAD could not
// say where the print went nor see that it was written.
bool printerPromptsForFile(const QString& name)
{
#ifdef FC_OS_WIN32
    std::wstring wide = name.toStdWString();
    HANDLE handle = nullptr;
    if (!OpenPrinterW(wide.data(), &handle, nullptr)) {
        return false;
    }
    bool prompt = false;
    DWORD needed = 0;
    GetPrinterW(handle, 5, nullptr, 0, &needed);
    if (needed > 0) {
        std::vector<BYTE> buffer(needed);
        if (GetPrinterW(handle, 5, buffer.data(), needed, &needed)) {
            auto* info = reinterpret_cast<PRINTER_INFO_5W*>(buffer.data());
            prompt = info->pPortName
                && QString::fromWCharArray(info->pPortName)
                       .split(QLatin1Char(','))
                       .contains(QStringLiteral("PORTPROMPT:"), Qt::CaseInsensitive);
        }
    }
    ClosePrinter(handle);
    return prompt;
#else
    Q_UNUSED(name);
    return false;
#endif
}

// FoamCAD BUG-4467: the spooler hands the job to the driver after print() returns, so the file appears a little
// later. Look for it without holding the GUI thread: "Printed to <file>" once it is there and no longer growing,
// else say that no file was written.
void reportPrintedFile(const QString& file, const QDateTime& before)
{
    constexpr int pollMs = 100;
    constexpr qint64 giveUpMs = 60000;
    auto* timer = new QTimer(getMainWindow());
    auto clock = std::make_shared<QElapsedTimer>();
    clock->start();
    auto lastSize = std::make_shared<qint64>(-1);
    QObject::connect(timer, &QTimer::timeout, timer, [timer, file, before, clock, lastSize]() {
        QFileInfo info(file);
        if (info.exists() && info.size() > 0 && info.lastModified() != before) {
            if (info.size() == *lastSize) {
                timer->stop();
                timer->deleteLater();
                getMainWindow()->showMessage(View3DInventor::tr("Printed to %1").arg(file), 10000);
                return;
            }
            *lastSize = info.size();
        }
        if (clock->elapsed() > giveUpMs) {
            timer->stop();
            timer->deleteLater();
            getMainWindow()->showMessage(
                View3DInventor::tr("Printing to %1 failed: the printer wrote no file").arg(file),
                10000
            );
        }
    });
    timer->start(pollMs);
}
}  // namespace

void View3DInventor::print()
{
    // FoamCAD BUG-1075: window-modal and returning at once (open(), not exec()), so the event loop keeps running
    // and a GUI check or script can find "FoamCADPrintDialog" and answer it. The printer lives as long as the dialog.
    auto printer = std::make_shared<QPrinter>(QPrinter::ScreenResolution);
    printer->setFullPage(true);

    // FoamCAD BUG-4484: the native dialog runs its own modal loop inside open(); the view may be closed or
    // deleted before it is answered, so the answer checks the view is still there.
    QPointer<View3DInventor> view(this);
    auto accepted = [view, printer]() {
        if (!view) {
            getMainWindow()->showMessage(tr("Printing cancelled: the 3D view was closed"), 5000);
            return;
        }
        QString file = printer->outputFileName();
        if (file.isEmpty()) {
            file = printer->printEngine()->property(QPrintEngine::PPK_OutputFileName).toString();
        }
        if (!QDir::isAbsolutePath(file)) {
            file.clear();  // "FILE:" (the dialog's Print to file): the driver asks for the file itself
        }
        if (file.isEmpty() && printerPromptsForFile(printer->printerName())) {
            // FoamCAD BUG-4467: FoamCAD asks for the file in place of the driver's own Save box, so it can say
            // where the print went and check that it was written.
            const QString name = printer->printerName();
            const QString filter = name.contains(QLatin1String("PDF"), Qt::CaseInsensitive)
                ? QStringLiteral("%1 (*.pdf)").arg(tr("PDF file"))
                : name.contains(QLatin1String("XPS"), Qt::CaseInsensitive)
                ? QStringLiteral("%1 (*.xps *.oxps)").arg(tr("XPS file"))
                : QStringLiteral("%1 (*)").arg(tr("All files"));
            // BUG-4529: owned by the main window; a child of a view closed in its modal loop was deleted with it
            file = FileDialog::getSaveFileName(getMainWindow(), tr("Print to file"), QString(), filter);
            if (file.isEmpty()) {
                getMainWindow()->showMessage(tr("Printing cancelled"), 3000);
                return;
            }
            if (!view) {  // BUG-4484: the Save dialog runs a modal loop too
                getMainWindow()->showMessage(tr("Printing cancelled: the 3D view was closed"), 5000);
                return;
            }
            file = QDir::toNativeSeparators(file);
            // On the engine, not setOutputFileName: a ".pdf" name there switches to Qt's own PDF writer and
            // bypasses the printer; this way the chosen driver writes the file, with no Save box of its own.
            printer->printEngine()->setProperty(QPrintEngine::PPK_OutputFileName, file);
        }
        const QDateTime before = file.isEmpty() ? QDateTime() : QFileInfo(file).lastModified();
        QString why;
        {
            Gui::WaitCursor wc;
            // FoamCAD BUG-4467: the driver writes on this thread for a few seconds; the status line says so first.
            getMainWindow()->showMessage(tr("Printing to %1…").arg(file.isEmpty() ? printer->printerName() : file));
            getMainWindow()->statusBar()->repaint();
            why = view->printView(printer.get());
            if (view) {
                view->savePrinterSettings(printer.get());
            }
        }
        if (!why.isEmpty()) {
            getMainWindow()->showMessage(tr("Printing to %1 failed: %2").arg(printer->printerName(), why), 10000);
        }
        else if (printer->printerState() == QPrinter::Error || printer->printerState() == QPrinter::Aborted) {
            getMainWindow()->showMessage(
                tr("Printing to %1 failed").arg(file.isEmpty() ? printer->printerName() : file),
                10000
            );
        }
        else if (file.isEmpty()) {
            getMainWindow()->showMessage(tr("Printed to %1").arg(printer->printerName()), 5000);
        }
        else {
            reportPrintedFile(file, before);
        }
    };

    // FoamCAD BUG-4467: GUI checks only. On Windows the system print dialog is the native PrintDlgEx, which a check
    // cannot answer; this names the printer it would have chosen and runs everything after the dialog's Print.
    const QString chosen = QString::fromUtf8(qgetenv("FOAMCAD_PRINT_WITHOUT_DIALOG"));
    if (!chosen.isEmpty()) {
        printer->setPrinterName(chosen);
        restorePrinterSettings(printer.get());
        accepted();
        return;
    }
    restorePrinterSettings(printer.get());

    // FoamCAD BUG-4484 (run 3): the native dialog's modal loop runs inside open() and still delivers deferred
    // deletes, so a view closed in it is deleted there. A dialog parented to the view went with it, and Qt then
    // called done() on the freed dialog when PrintDlgEx returned (QWidget::setVisible, 0xC0000005). The main
    // window outlives the view; the answers live with the dialog, so a closed view is named, not silent.
    auto* dlg = new QPrintDialog(printer.get(), getMainWindow());
    dlg->setObjectName(QStringLiteral("FoamCADPrintDialog"));
    dlg->setAttribute(Qt::WA_DeleteOnClose);
    dlg->setWindowModality(Qt::WindowModal);
    connect(dlg, &QDialog::accepted, dlg, accepted);
    connect(dlg, &QDialog::rejected, dlg, []() {
        getMainWindow()->showMessage(tr("Printing cancelled"), 3000);
    });
    dlg->open();
}

void View3DInventor::printPdf()
{
    // FoamCAD BUG-4529: the file dialog's modal loop deletes a view closed in it; the dialog is not the view's
    // child, and the view is checked before it is printed.
    QPointer<View3DInventor> self(this);
    QString filename = FileDialog::getSaveFileName(
        getMainWindow(),
        tr("Export PDF"),
        QString(),
        QStringLiteral("%1 (*.pdf)").arg(tr("PDF file"))
    );
    if (!self) {
        getMainWindow()->showMessage(tr("Export cancelled: the 3D view was closed"), 5000);
        return;
    }
    if (!filename.isEmpty()) {
        Gui::WaitCursor wc;
        QPrinter printer(QPrinter::ScreenResolution);
        // setPdfVersion sets the printed PDF Version to what is chosen in
        // Preferences/Import-Export/PDF more details under:
        // https://www.kdab.com/creating-pdfa-documents-qt/
        printer.setPdfVersion(Gui::Dialog::DlgSettingsPDF::evaluatePDFVersion());
        printer.setOutputFormat(QPrinter::PdfFormat);
        printer.setPageOrientation(QPageLayout::Landscape);
        printer.setOutputFileName(filename);
        printer.setCreator(QString::fromStdString(App::Application::getNameWithVersion()));
        print(&printer);
    }
}

void View3DInventor::printPreview()
{
    // FoamCAD BUG-1075: non-blocking like print(); the settings are saved when the dialog closes.
    auto printer = std::make_shared<QPrinter>(QPrinter::ScreenResolution);
    printer->setFullPage(true);
    restorePrinterSettings(printer.get());

    // FoamCAD BUG-4510: owned by the main window; the preview's Print opens the native dialog as its child, and a view
    // closed in that loop took both with it. The connections below end with the view.
    auto* dlg = new QPrintPreviewDialog(printer.get(), getMainWindow());
    dlg->setObjectName(QStringLiteral("FoamCADPrintPreviewDialog"));
    dlg->setAttribute(Qt::WA_DeleteOnClose);
    dlg->setWindowModality(Qt::WindowModal);
    connect(
        dlg,
        &QPrintPreviewDialog::paintRequested,
        this,
        qOverload<QPrinter*>(&View3DInventor::print)
    );
    connect(dlg, &QDialog::finished, this, [this, printer](int) { savePrinterSettings(printer.get()); });
    // FoamCAD BUG-4529: the printer must live as long as the dialog, not the view. Its only owner was the lambda
    // above, which goes with the view: a view closed under the preview freed the printer and its preview pages,
    // and the preview's next repaint played a freed QPicture (Qt6Core, 0xC0000005).
    connect(dlg, &QObject::destroyed, [printer]() {});
    dlg->open();
}

void View3DInventor::print(QPrinter* printer)
{
    const QString why = printView(printer);
    if (!why.isEmpty()) {
        getMainWindow()->showMessage(tr("Printing failed: %1").arg(why), 5000);
    }
}

QString View3DInventor::printView(QPrinter* printer)
{
    // FoamCAD BUG-4484 (R29 pid 10248): a view that is closed or being torn down has no viewer or no GL context
    // to render from; imageFromFramebuffer read the deleted viewer and faulted. Nothing is drawn then.
    auto* gl = _viewer ? qobject_cast<QOpenGLWidget*>(_viewer->viewport()) : nullptr;
    if (!gl || !gl->isValid()) {
        return tr("the 3D view is closed");
    }
    // Starting the job (QPainter::begin -> StartDoc) can run the driver's own modal dialog, such as the Save
    // dialog of a PDF printer, in which the view may be closed; it is checked again after it.
    QPointer<View3DInventor> self(this);
    QPainter p(printer);
    if (!self || !_viewer || !gl->isValid()) {
        if (p.isActive()) {
            p.end();
        }
        return tr("the 3D view was closed while printing");
    }
    if (!p.isActive()) {
        if (!printer->outputFileName().isEmpty()) {
            qApp->setOverrideCursor(Qt::ArrowCursor);
            QMessageBox::critical(
                getMainWindow(),  // BUG-4529: not this view, which its modal loop may delete
                tr("Opening file failed"),
                tr("Can't open file '%1' for writing.").arg(printer->outputFileName())
            );
            qApp->restoreOverrideCursor();
            return tr("can't open file '%1' for writing").arg(printer->outputFileName());
        }
        // FoamCAD BUG-4484: the printer refused the job (QWin32PrintEngine: StartDoc failed, e.g. its Save dialog
        // was cancelled); painting on the inactive painter went on to the faulting framebuffer read.
        return tr("the printer did not start the job");
    }
    p.setRenderHints(QPainter::Antialiasing);

    QRect rect = printer->pageLayout().paintRectPixels(printer->resolution());
    QImage img;
    _viewer->imageFromFramebuffer(rect.width(), rect.height(), 8, QColor(255, 255, 255), img);
    p.drawImage(0, 0, img);
    p.end();
    return {};
}

bool View3DInventor::containsViewProvider(const ViewProvider* vp) const
{
    return _viewer->containsViewProvider(vp);
}

// **********************************************************************************

bool View3DInventor::onMsg(const char* pMsg, const char** ppReturn)
{
    if (strcmp("ViewFit", pMsg) == 0) {
        _viewer->viewAll();
        return true;
    }
    else if (strcmp("ViewVR", pMsg) == 0) {
        // call the VR portion of the viewer
        _viewer->viewVR();
        return true;
    }
    else if (strcmp("ViewSelection", pMsg) == 0) {
        _viewer->viewSelection();
        return true;
    }
    else if (strcmp("SetStereoRedGreen", pMsg) == 0) {
        _viewer->setStereoMode(Quarter::SoQTQuarterAdaptor::ANAGLYPH);
        return true;
    }
    else if (strcmp("SetStereoQuadBuff", pMsg) == 0) {
        _viewer->setStereoMode(Quarter::SoQTQuarterAdaptor::QUAD_BUFFER);
        return true;
    }
    else if (strcmp("SetStereoInterleavedRows", pMsg) == 0) {
        _viewer->setStereoMode(Quarter::SoQTQuarterAdaptor::INTERLEAVED_ROWS);
        return true;
    }
    else if (strcmp("SetStereoInterleavedColumns", pMsg) == 0) {
        _viewer->setStereoMode(Quarter::SoQTQuarterAdaptor::INTERLEAVED_COLUMNS);
        return true;
    }
    else if (strcmp("SetStereoOff", pMsg) == 0) {
        _viewer->setStereoMode(Quarter::SoQTQuarterAdaptor::MONO);
        return true;
    }
    else if (strcmp("GetCamera", pMsg) == 0) {
        SoCamera* Cam = _viewer->getSoRenderManager()->getCamera();
        if (!Cam) {
            return false;
        }
        *ppReturn = SoFCDB::writeNodesToString(Cam).c_str();
        return true;
    }
    else if (strncmp("SetCamera", pMsg, 9) == 0) {
        return setCamera(pMsg + 10);
    }
    else if (strncmp("Dump", pMsg, 4) == 0) {
        dump(pMsg + 5);
        return true;
    }
    else if (strcmp("ViewBottom", pMsg) == 0) {
        _viewer->setCameraOrientation(Camera::rotation(Camera::Bottom));
        _viewer->viewAll();
        return true;
    }
    else if (strcmp("ViewFront", pMsg) == 0) {
        _viewer->setCameraOrientation(Camera::rotation(Camera::Front));
        _viewer->viewAll();
        return true;
    }
    else if (strcmp("ViewLeft", pMsg) == 0) {
        _viewer->setCameraOrientation(Camera::rotation(Camera::Left));
        _viewer->viewAll();
        return true;
    }
    else if (strcmp("ViewRear", pMsg) == 0) {
        _viewer->setCameraOrientation(Camera::rotation(Camera::Rear));
        _viewer->viewAll();
        return true;
    }
    else if (strcmp("ViewRight", pMsg) == 0) {
        _viewer->setCameraOrientation(Camera::rotation(Camera::Right));
        _viewer->viewAll();
        return true;
    }
    else if (strcmp("ViewTop", pMsg) == 0) {
        _viewer->setCameraOrientation(Camera::rotation(Camera::Top));
        _viewer->viewAll();
        return true;
    }
    else if (strcmp("ViewAxo", pMsg) == 0) {
        _viewer->setCameraOrientation(Camera::rotation(Camera::Isometric));
        _viewer->viewAll();
        return true;
    }
    else if (strcmp("OrthographicCamera", pMsg) == 0) {
        _viewer->setCameraType(SoOrthographicCamera::getClassTypeId());
        return true;
    }
    else if (strcmp("PerspectiveCamera", pMsg) == 0) {
        _viewer->setCameraType(SoPerspectiveCamera::getClassTypeId());
        return true;
    }
    else if (strcmp("Undo", pMsg) == 0) {
        getGuiDocument()->requestUndo(this);
        return true;
    }
    else if (strcmp("Redo", pMsg) == 0) {
        getGuiDocument()->requestRedo(this);
        return true;
    }
    else if (strcmp("Save", pMsg) == 0) {
        getGuiDocument()->save();
        return true;
    }
    else if (strcmp("SaveAs", pMsg) == 0) {
        getGuiDocument()->saveAs();
        return true;
    }
    else if (strcmp("SaveCopy", pMsg) == 0) {
        getGuiDocument()->saveCopy();
        return true;
    }
    else if (strcmp("AlignToSelection", pMsg) == 0) {
        _viewer->alignToSelection();
        return true;
    }
    else if (strcmp("ZoomIn", pMsg) == 0) {
        View3DInventorViewer* viewer = getViewer();
        viewer->navigationStyle()->zoomIn();
        return true;
    }
    else if (strcmp("ZoomOut", pMsg) == 0) {
        View3DInventorViewer* viewer = getViewer();
        viewer->navigationStyle()->zoomOut();
        return true;
    }

    return false;
}

bool View3DInventor::onHasMsg(const char* pMsg) const
{
    if (strcmp("CanPan", pMsg) == 0) {
        return true;
    }
    else if (strcmp("Save", pMsg) == 0) {
        return true;
    }
    else if (strcmp("SaveAs", pMsg) == 0) {
        return true;
    }
    else if (strcmp("SaveCopy", pMsg) == 0) {
        return true;
    }
    else if (strcmp("Undo", pMsg) == 0) {
        App::Document* doc = getAppDocument();
        return doc && (doc->getAvailableUndos() > 0 || !getGuiDocument()->getUndoVectorInFlight().empty());
    }
    else if (strcmp("Redo", pMsg) == 0) {
        App::Document* doc = getAppDocument();
        return doc && doc->getAvailableRedos() > 0;
    }
    else if (strcmp("Print", pMsg) == 0) {
        return true;
    }
    else if (strcmp("PrintPreview", pMsg) == 0) {
        return true;
    }
    else if (strcmp("PrintPdf", pMsg) == 0) {
        return true;
    }
    else if (strcmp("SetStereoRedGreen", pMsg) == 0) {
        return true;
    }
    else if (strcmp("SetStereoQuadBuff", pMsg) == 0) {
        return true;
    }
    else if (strcmp("SetStereoInterleavedRows", pMsg) == 0) {
        return true;
    }
    else if (strcmp("SetStereoInterleavedColumns", pMsg) == 0) {
        return true;
    }
    else if (strcmp("SetStereoOff", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewFit", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewVR", pMsg) == 0) {
#ifdef BUILD_VR
        return true;
#else
        return false;
#endif
    }
    else if (strcmp("ViewSelection", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewBottom", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewFront", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewLeft", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewRear", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewRight", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewTop", pMsg) == 0) {
        return true;
    }
    else if (strcmp("ViewAxo", pMsg) == 0) {
        return true;
    }
    else if (strcmp("GetCamera", pMsg) == 0) {
        return true;
    }
    else if (strncmp("SetCamera", pMsg, 9) == 0) {
        return true;
    }
    else if (strncmp("Dump", pMsg, 4) == 0) {
        return true;
    }
    else if (strcmp("AlignToSelection", pMsg) == 0) {
        return true;
    }
    if (strcmp("ZoomIn", pMsg) == 0) {
        return true;
    }
    if (strcmp("ZoomOut", pMsg) == 0) {
        return true;
    }
    if (strcmp("AllowsOverlayOnHover", pMsg) == 0) {
        return true;
    }

    return false;
}

bool View3DInventor::setCamera(const char* pCamera)
{
    SoCamera* CamViewer = _viewer->getSoRenderManager()->getCamera();
    if (!CamViewer) {
        throw Base::RuntimeError("No camera set so far…");
    }

    SoInput in;
    in.setBuffer((void*)pCamera, std::strlen(pCamera));

    SoNode* Cam;
    SoDB::read(&in, Cam);

    if (!Cam || !Cam->isOfType(SoCamera::getClassTypeId())) {
        throw Base::RuntimeError("Camera settings failed to read");
    }

    // this is to make sure to reliably delete the node
    CoinPtr<SoNode> camPtr {Cam};

    // toggle between perspective and orthographic camera
    if (Cam->getTypeId() != CamViewer->getTypeId()) {
        _viewer->setCameraType(Cam->getTypeId());
        CamViewer = _viewer->getSoRenderManager()->getCamera();
    }

    SoPerspectiveCamera* CamViewerP = nullptr;
    SoOrthographicCamera* CamViewerO = nullptr;

    if (CamViewer->getTypeId() == SoPerspectiveCamera::getClassTypeId()) {
        CamViewerP = static_cast<SoPerspectiveCamera*>(CamViewer);  // safe downward cast, knows the type
    }
    else if (CamViewer->getTypeId() == SoOrthographicCamera::getClassTypeId()) {
        CamViewerO = static_cast<SoOrthographicCamera*>(CamViewer);  // safe downward cast, knows
                                                                     // the type
    }

    if (Cam->getTypeId() == SoPerspectiveCamera::getClassTypeId()) {
        if (CamViewerP) {
            CamViewerP->position = static_cast<SoPerspectiveCamera*>(Cam)->position;
            CamViewerP->orientation = static_cast<SoPerspectiveCamera*>(Cam)->orientation;
            CamViewerP->nearDistance = static_cast<SoPerspectiveCamera*>(Cam)->nearDistance;
            CamViewerP->farDistance = static_cast<SoPerspectiveCamera*>(Cam)->farDistance;
            CamViewerP->focalDistance = static_cast<SoPerspectiveCamera*>(Cam)->focalDistance;
        }
        else {
            throw Base::TypeError("Camera type mismatch");
        }
    }
    else if (Cam->getTypeId() == SoOrthographicCamera::getClassTypeId()) {
        if (CamViewerO) {
            CamViewerO->viewportMapping = static_cast<SoOrthographicCamera*>(Cam)->viewportMapping;
            CamViewerO->position = static_cast<SoOrthographicCamera*>(Cam)->position;
            CamViewerO->orientation = static_cast<SoOrthographicCamera*>(Cam)->orientation;
            CamViewerO->nearDistance = static_cast<SoOrthographicCamera*>(Cam)->nearDistance;
            CamViewerO->farDistance = static_cast<SoOrthographicCamera*>(Cam)->farDistance;
            CamViewerO->focalDistance = static_cast<SoOrthographicCamera*>(Cam)->focalDistance;
            CamViewerO->aspectRatio = static_cast<SoOrthographicCamera*>(Cam)->aspectRatio;
            CamViewerO->height = static_cast<SoOrthographicCamera*>(Cam)->height;
        }
        else {
            throw Base::TypeError("Camera type mismatch");
        }
    }

    return true;
}

void View3DInventor::toggleClippingPlane()
{
    _viewer->toggleClippingPlane();
}

bool View3DInventor::hasClippingPlane() const
{
    return _viewer->hasClippingPlane();
}

void View3DInventor::setOverlayWidget(QWidget* widget)
{
    removeOverlayWidget();
    stack->addWidget(widget);
    stack->setCurrentIndex(1);
}

void View3DInventor::removeOverlayWidget()
{
    stack->setCurrentIndex(0);
    QWidget* overlay = stack->widget(1);
    if (overlay) {
        stack->removeWidget(overlay);
    }
}

void View3DInventor::setOverrideCursor(const QCursor& aCursor)
{
    _viewer->getWidget()->setCursor(aCursor);
}

void View3DInventor::restoreOverrideCursor()
{
    _viewer->getWidget()->setCursor(QCursor(Qt::ArrowCursor));
}

// defined in SoFCDB.cpp
extern SoNode* replaceSwitchesInSceneGraph(SoNode*);

void View3DInventor::dump(const char* filename, bool onlyVisible)
{
    SoGetPrimitiveCountAction action;
    action.setCanApproximate(true);
    action.apply(_viewer->getSceneGraph());

    SoNode* node = _viewer->getSceneGraph();
    if (onlyVisible) {
        node = replaceSwitchesInSceneGraph(node);
        node->ref();
    }

    if (action.getTriangleCount() > 100000 || action.getPointCount() > 30000
        || action.getLineCount() > 10000) {
        _viewer->dumpToFile(node, filename, true);
    }
    else {
        _viewer->dumpToFile(node, filename, false);
    }

    if (onlyVisible) {
        node->unref();
    }
}

void View3DInventor::windowStateChanged(QWidget* view)
{
    bool canStartTimer = false;
    if (this != view) {
        // If both views are child widgets of the workspace and view is maximized this view
        // must be hidden, hence we can start the timer.
        // Note: If view is top-level or fullscreen it doesn't necessarily hide the other view
        // e.g. if it is on a second monitor.
        canStartTimer = (!this->isWindow() && !view->isWindow() && view->isMaximized());
    }
    else if (isMinimized()) {
        // I am the active view but minimized
        canStartTimer = true;
    }

    if (canStartTimer) {
        int msecs = viewSettings->stopAnimatingIfDeactivated();
        if (!stopSpinTimer->isActive() && msecs >= 0) {  // if < 0 do not stop rotation
            stopSpinTimer->setSingleShot(true);
            stopSpinTimer->start(msecs);
        }
    }
    else if (stopSpinTimer->isActive()) {
        // If this view may be visible again we can stop the timer
        stopSpinTimer->stop();
    }
}

void View3DInventor::stopAnimating()
{
    _viewer->stopAnimating();
}

/**
 * Drops the event \a e and writes the right Python command.
 */
void View3DInventor::dropEvent(QDropEvent* e)
{
    const QMimeData* data = e->mimeData();
    if (data->hasUrls()) {
        getMainWindow()->loadUrls(getAppDocument(), data->urls());
    }
    else {
        MDIView::dropEvent(e);
    }
}

void View3DInventor::dragEnterEvent(QDragEnterEvent* e)
{
    // Here we must allow uri drags and check them in dropEvent
    const QMimeData* data = e->mimeData();
    if (data->hasUrls()) {
        e->accept();
    }
    else {
        e->ignore();
    }
}

void View3DInventor::setCurrentViewMode(ViewMode mode)
{
    ViewMode oldmode = currentViewMode();
    if (mode == oldmode) {
        return;
    }

    if (mode == Child) {
        // Fix in two steps:
        // The mdi view got a QWindow when it became a top-level widget and when resetting it to a
        // child widget the QWindow must be deleted because it has an impact on resize events and
        // may break the layout of mdi view inside the QMdiSubWindow. In the second step below the
        // layout must be invalidated after it's again a child widget to make sure the mdi view fits
        // into the QMdiSubWindow.
        QWindow* winHandle = this->windowHandle();
        if (winHandle) {
            winHandle->destroy();
        }
    }

    MDIView::setCurrentViewMode(mode);

    // This widget becomes the focus proxy of the embedded GL widget if we leave
    // the 'Child' mode. If we reenter 'Child' mode the focus proxy is reset to 0.
    // If we change from 'TopLevel' mode to 'Fullscreen' mode or vice versa nothing
    // happens.
    // Grabbing keyboard when leaving 'Child' mode (as done in a recent version) should
    // be avoided because when two or more windows are either in 'TopLevel' or 'Fullscreen'
    // mode only the last window gets all key event even if it is not the active one.
    //
    // It is important to set the focus proxy to get all key events otherwise we would lose
    // control after redirecting the first key event to the GL widget.

    if (oldmode == Child) {
        _viewer->getGLWidget()->setFocusProxy(this);
    }
    else if (mode == Child) {
        _viewer->getGLWidget()->setFocusProxy(nullptr);

        // Step two
        auto mdi = qobject_cast<QMdiSubWindow*>(parentWidget());
        if (mdi && mdi->layout()) {
            mdi->layout()->invalidate();
        }
    }
}

RayPickInfo View3DInventor::getObjInfoRay(Base::Vector3d* startvec, Base::Vector3d* dirvec)
{
    double vsx, vsy, vsz;
    double vdx, vdy, vdz;
    vsx = startvec->x;
    vsy = startvec->y;
    vsz = startvec->z;
    vdx = dirvec->x;
    vdy = dirvec->y;
    vdz = dirvec->z;
    // near plane clipping is required to avoid false intersections
    float nearClippingPlane = 0.1F;

    RayPickInfo ret = {false, Base::Vector3d(), "", "", std::nullopt, std::nullopt, std::nullopt};
    SoRayPickAction action(getViewer()->getSoRenderManager()->getViewportRegion());
    action.setRay(SbVec3f(vsx, vsy, vsz), SbVec3f(vdx, vdy, vdz), nearClippingPlane);
    action.apply(getViewer()->getSoRenderManager()->getSceneGraph());
    SoPickedPoint* Point = action.getPickedPoint();

    if (!Point) {
        return ret;
    }

    ret.point = Base::convertTo<Base::Vector3d>(Point->getPoint());
    ViewProvider* vp = getViewer()->getViewProviderByPath(Point->getPath());
    if (vp && vp->isDerivedFrom<ViewProviderDocumentObject>()) {
        if (!vp->isSelectable()) {
            return ret;
        }
        auto vpd = static_cast<ViewProviderDocumentObject*>(vp);
        if (vp->useNewSelectionModel()) {
            std::string subname;
            if (!vp->getElementPicked(Point, subname)) {
                return ret;
            }
            auto obj = vpd->getObject();
            if (!obj) {
                return ret;
            }
            if (!subname.empty()) {
                App::ElementNamePair elementName;
                auto sobj = App::GeoFeature::resolveElement(obj, subname.c_str(), elementName);
                if (!sobj) {
                    return ret;
                }
                if (sobj != obj) {
                    ret.parentObject = obj->getExportName();
                    ret.subName = subname;
                    obj = sobj;
                }
                subname = !elementName.oldName.empty() ? elementName.oldName : elementName.newName;
            }
            ret.document = obj->getDocument()->getName();
            ret.object = obj->getNameInDocument();
            ret.component = subname;
            ret.isValid = true;
        }
        else {
            ret.document = vpd->getObject()->getDocument()->getName();
            ret.object = vpd->getObject()->getNameInDocument();
            // search for a SoFCSelection node
            SoFCDocumentObjectAction objaction;
            objaction.apply(Point->getPath());
            if (objaction.isHandled()) {
                ret.component = objaction.componentName.getString();
            }
        }
        // ok, found the node of interest
        ret.isValid = true;
    }
    else {
        // custom nodes not in a VP: search for a SoFCSelection node
        SoFCDocumentObjectAction objaction;
        objaction.apply(Point->getPath());
        if (objaction.isHandled()) {
            ret.document = objaction.documentName.getString();
            ret.object = objaction.objectName.getString();
            ret.component = objaction.componentName.getString();
            // ok, found the node of interest
            ret.isValid = true;
        }
    }
    return ret;
}

void View3DInventor::keyPressEvent(QKeyEvent* e)
{
    // See StdViewDockUndockFullscreen::activated()
    // With Qt5 one cannot directly use 'setCurrentViewMode'
    // of an MDI view because it causes rendering problems.
    // The only reliable solution is to clone the MDI view,
    // set its view mode and close the original MDI view.

    QMainWindow::keyPressEvent(e);
}

void View3DInventor::keyReleaseEvent(QKeyEvent* e)
{
    QMainWindow::keyReleaseEvent(e);
}

void View3DInventor::focusInEvent(QFocusEvent*)
{
    _viewer->getGLWidget()->setFocus();
}

void View3DInventor::contextMenuEvent(QContextMenuEvent* e)
{
    MDIView::contextMenuEvent(e);
}

void View3DInventor::customEvent(QEvent* e)
{
    if (e->type() == QEvent::User) {
        auto se = static_cast<NavigationStyleEvent*>(e);
        ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
            "User parameter:BaseApp/Preferences/View"
        );
        if (hGrp->GetBool("SameStyleForAllViews", true)) {
            hGrp->SetASCII("NavigationStyle", se->style().getName());
        }
        else {
            _viewer->setNavigationType(se->style());
        }
    }
}


#include "moc_View3DInventor.cpp"
