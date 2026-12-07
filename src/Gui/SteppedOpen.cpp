// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   FoamCAD (PLAN-019 P6-OPEN): see SteppedOpen.h                         *
 ***************************************************************************/

#include <QApplication>
#include <QByteArray>
#include <QDir>
#include <QFileInfo>
#include <QMessageBox>
#include <QTimer>
#include <string>

#include <App/Application.h>
#include <App/Document.h>
#include <Base/Console.h>
#include <Base/Interpreter.h>

#include "SteppedOpen.h"
#include "Application.h"
#include "Document.h"
#include "FileDialog.h"
#include "MainWindow.h"


using namespace Gui;

namespace
{

// requests handed to the driver and not yet finished; the UserInitiatedOpenDocument status
// (which the synchronous Std_Open sets around its call) covers all of them
int pendingOpens = 0;

// A python string literal for a path, free of quoting problems: bytes.fromhex(...).decode(...)
std::string pathExpr(const QString& file)
{
    const QByteArray hex = QDir::toNativeSeparators(file).toUtf8().toHex();
    return std::string("bytes.fromhex('") + hex.constData() + "').decode('utf-8')";
}

const char* const kModule = "__import__('Gui.open_session', fromlist=['open_session'])";

bool callBool(const std::string& expression)
{
    try {
        // the lock outlives `result`: its Py_DECREF without the GIL crashed the GUI (open-190 lane G)
        Base::PyGILStateLocker lock;
        Py::Object result = Base::Interpreter().runStringObject(expression.c_str());
        return PyObject_IsTrue(result.ptr()) == 1;
    }
    catch (...) {
        // the driver module is missing or raised: leave the open to the stock path
        return false;
    }
}

struct Outcome
{
    std::string state;
    std::string name;
    std::string reason;
};

Outcome query(const QString& file, const char* function)
{
    Outcome outcome {"failed", "", "the stepped-open driver is not available"};
    try {
        const std::string expression =
            std::string(kModule) + "." + function + "(" + pathExpr(file) + ")";
        // the lock outlives `result`: its Py_DECREF without the GIL crashed the GUI (open-190 lane G)
        Base::PyGILStateLocker lock;
        Py::Object result = Base::Interpreter().runStringObject(expression.c_str());
        if (PyUnicode_Check(result.ptr())) {
            outcome.state = Py::String(result).as_std_string("utf-8");
            outcome.reason.clear();
        }
        else if (PyTuple_Check(result.ptr()) && PyTuple_Size(result.ptr()) == 3) {
            Py::Tuple tuple(result);
            outcome.state = Py::String(tuple[0]).as_std_string("utf-8");
            outcome.name = Py::String(tuple[1]).as_std_string("utf-8");
            outcome.reason = Py::String(tuple[2]).as_std_string("utf-8");
        }
    }
    catch (...) {
    }
    return outcome;
}

void finish(const QString& file, bool markClean)
{
    const Outcome outcome = query(file, "take_request");
    if (--pendingOpens <= 0) {
        pendingOpens = 0;
        Gui::Application::Instance->setStatus(Gui::Application::UserInitiatedOpenDocument, false);
    }

    if (outcome.state == "done") {
        App::Document* doc = App::GetApplication().getDocument(outcome.name.c_str());
        // what Gui::Application::open / importFrom do after the synchronous open
        Gui::Application::Instance->checkPartialRestore(doc);
        Gui::Application::Instance->checkRestoreError(doc);
        // FoamCAD BUG-3744: the stepped open ends after the restore-finished signal cleared the modified
        // flag; the element-reference update that follows it (RestoreSession.cpp) could set it again, so an
        // unedited file reopened flagged modified. Unless the file asks for a migration recompute (whose
        // result is a real change) the flag is put back to what the restore left.
        const bool migrate = doc && doc->testStatus(App::Document::RecomputeOnRestore);
        Gui::Application::checkForRecomputes();
        Gui::Document* gui = doc ? Gui::Application::Instance->getDocument(doc) : nullptr;
        if (gui && markClean) {
            gui->setModified(false);
        }
        else if (gui && !migrate && doc->getAvailableUndos() == 0) {
            gui->setModified(doc->testStatus(App::Document::LinkStampChanged));
        }
        getMainWindow()->appendRecentFile(file);
        FileDialog::setWorkingDirectory(file);
    }
    else if (outcome.state == "failed") {
        Base::Console().error(
            "Cannot open '%s': %s\n",
            file.toUtf8().constData(),
            outcome.reason.c_str()
        );
        QMessageBox::critical(
            getMainWindow(),
            QObject::tr("Cannot open file"),
            QObject::tr("Opening %1 failed: %2").arg(file, QString::fromUtf8(outcome.reason.c_str()))
        );
    }
    // "cancelled": the user pressed Cancel in the status bar; nothing to report
}

void poll(const QString& file, bool markClean)
{
    QTimer::singleShot(50, qApp, [file, markClean]() {
        if (query(file, "request_state").state == "pending") {
            poll(file, markClean);
        }
        else {
            finish(file, markClean);
        }
    });
}

}  // namespace

bool SteppedOpen::tryOpen(const QString& file, bool markClean)
{
    if (!callBool(std::string(kModule) + ".open_from_gui(" + pathExpr(file) + ")")) {
        return false;
    }
    if (pendingOpens++ == 0) {
        Gui::Application::Instance->setStatus(Gui::Application::UserInitiatedOpenDocument, true);
    }
    poll(file, markClean);
    return true;
}
