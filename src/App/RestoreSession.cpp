/***************************************************************************
 *   FoamCAD (PLAN-019 P6-OPEN): stepped document open.
 *
 *   This file is part of the FoamCAD CAx development system, a fork of the
 *   FreeCAD CAx development system.
 *
 *   This library is free software; you can redistribute it and/or
 *   modify it under the terms of the GNU Library General Public
 *   License as published by the Free Software Foundation; either
 *   version 2 of the License, or (at your option) any later version.
 *
 *   This library  is distributed in the hope that it will be useful,
 *   but WITHOUT ANY WARRANTY; without even the implied warranty of
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 *   GNU Library General Public License for more details.
 *
 *   You should have received a copy of the GNU Library General Public
 *   License along with this library; see the file COPYING.LIB. If not,
 *   write to the Free Software Foundation, Inc., 59 Temple Place,
 *   Suite 330, Boston, MA  02111-1307, USA
 *
 ***************************************************************************/

// Why this file exists: stock Document::restore() reads the whole archive in one call and its
// Sequencer pumps a nested event loop, so the GUI thread is held (or re-entered) for seconds
// (P0: asm2000 open stalls the GUI 1 to 2.7 s). Here the same work runs in slices of a few
// milliseconds on the calling thread; between slices the event loop is a normal, flat one.
//
// The stages mirror Document::restore / Document::Restore / readObjects / readFiles /
// afterRestore, which stay as they are and remain the synchronous path (partial documents,
// linked documents, scripts). The object loops and afterRestore are the same code in both paths
// (Document::readObjectsStep, Document::afterRestoreStep). Only the file loop is replicated here
// (Base::XMLReader::readFiles cannot be paused and src/Base is not patched), so keep it in step
// with src/Base/Reader.cpp.

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <functional>
#include <map>
#include <memory>
#include <sstream>
#include <string>
#include <vector>

#include <FCConfig.h>

#include <Base/Console.h>
#include <Base/Exception.h>
#include <Base/FileInfo.h>
#include <Base/Reader.h>
#include <Base/Stream.h>

#include "Document.h"
#include "private/DocumentP.h"
#include "Application.h"
#include "PropertyLinks.h"

#include <zipios++/zipios-config.h>
#include <zipios++/zipfile.h>
#include <zipios++/zipinputstream.h>
#include <zipios++/meta-iostreams.h>

using namespace App;

namespace App
{
struct RestoreSession
{
    enum class Stage
    {
        Header,
        ObjectsBegin,
        Objects,
        Tail,
        Gui,
        Files,
        Finalize,
        AfterBegin,
        After,
        Complete
    };

    Document* owner {nullptr};
    std::string filename;
    std::unique_ptr<std::istream> file;  // FoamCAD (F10): Document::openArchive
    std::unique_ptr<zipios::ZipInputStream> zip;
    std::unique_ptr<Base::XMLReader> reader;

    Stage stage {Stage::Header};
    long scheme {0};
    bool objectsBegun {false};
    bool openSignalled {false};
    bool running {false};  // inside stepRestore
    bool aborted {false};
    std::string reason;
    RestoreObjectsState objects;
    AfterRestoreState after;

    // the file loop (Base::XMLReader::readFiles, paused between slices)
    bool entryStarted {false};
    zipios::ConstEntryPointer entry;
    std::size_t itIdx {0};
    std::size_t jtIdx {0};
    bool inFile {false};
    bool fileFirst {true};
    std::unique_ptr<Base::Reader> fileReader;
    SteppedRestoreFile* stepped {nullptr};
    std::string fileBytes;  // BUG-4498/4499: a file read in chunks, restored once it is whole
    std::vector<std::string> failed;

    RestoreItemClock clock;  // BUG-4271: the slowest object or file of the running slice

    // FOAMCAD_OPEN_TRACE=1: per stage total and longest slice, logged when the open ends
    bool trace {false};
    struct StageTime
    {
        double total {0};
        double longest {0};
        int slices {0};
    };
    StageTime times[10];
};
}  // namespace App

namespace
{
RestoreSession* activeRestoreSession = nullptr;

using Clock = std::chrono::steady_clock;

double msSince(Clock::time_point t0)
{
    return std::chrono::duration<double, std::milli>(Clock::now() - t0).count();
}

/// BUG-4271: "file <name> (<object>)" for a data file of the archive
std::string fileItem(const Base::XMLReader::FileEntry& entry)
{
    std::string item = "file " + entry.FileName;
    if (auto prop = dynamic_cast<const Property*>(entry.Object)) {
        auto obj = dynamic_cast<const DocumentObject*>(prop->getContainer());
        if (obj && obj->getNameInDocument() && prop->getName()) {
            item += std::string(" (") + obj->getNameInDocument() + "." + prop->getName() + ")";
        }
    }
    return item;
}

/// FoamCAD BUG-4498/4499: append the next chunks of the current file to s.fileBytes, at least one per
/// call. Returns true at its end, false when the slice ran out of time first.
bool readFileChunks(RestoreSession& s, const std::function<bool()>& timeUp)
{
    constexpr std::size_t chunk = 256 * 1024;
    do {
        const std::size_t size = s.fileBytes.size();
        s.fileBytes.resize(size + chunk);
        s.fileReader->read(s.fileBytes.data() + size, static_cast<std::streamsize>(chunk));
        const auto got = static_cast<std::size_t>(s.fileReader->gcount());
        s.fileBytes.resize(size + got);
        if (s.fileReader->bad()) {
            throw Base::FileException("cannot read the embedded file", s.fileReader->getFileName());
        }
        if (got < chunk) {
            return true;
        }
    } while (!timeUp());
    return false;
}

/// readFiles, resumable. Returns true when every registered file has been read.
bool stepFiles(RestoreSession& s,
               const std::map<const Base::Persistence*, SteppedRestoreFile*>& steppedFiles,
               const std::function<bool()>& timeUp)
{
    Base::XMLReader& reader = *s.reader;
    zipios::ZipInputStream& zip = *s.zip;
    const auto& list = reader.FileList;

    if (!s.entryStarted) {
        s.entryStarted = true;
        try {
            s.entry = zip.getNextEntry();
        }
        catch (const std::exception&) {
            // no further file at all: the project file was created without GUI
            return true;
        }
    }
    bool progressed = false;
    while (s.entry->isValid() && s.itIdx < list.size()) {
        if (progressed && timeUp()) {
            return false;
        }
        progressed = true;
        if (!s.inFile) {
            // the current entry is registered, or else look for the next registered name that matches
            s.jtIdx = s.itIdx;
            while (s.jtIdx < list.size() && s.entry->getName() != list[s.jtIdx].FileName) {
                ++s.jtIdx;
            }
            if (s.jtIdx < list.size()) {
                s.inFile = true;
                s.fileFirst = true;
                s.fileReader = std::make_unique<Base::Reader>(zip,
                                                              list[s.jtIdx].FileName,
                                                              reader.FileVersion);
                const auto found = steppedFiles.find(list[s.jtIdx].Object);
                s.stepped = found != steppedFiles.end() ? found->second : nullptr;
            }
        }
        if (s.inFile) {
            const auto& fileEntry = list[s.jtIdx];
            s.clock.begin(fileItem(fileEntry));
            bool complete = false;
            try {
                std::shared_ptr<Base::XMLReader> local;
                if (s.stepped) {
                    complete = s.stepped->restoreDocFileStep(*s.fileReader, timeUp, s.fileFirst);
                    local = complete ? s.fileReader->getLocalReader() : nullptr;
                }
                else if (readFileChunks(s, timeUp)) {
                    // FoamCAD BUG-4498/4499: the file was inflated in chunks over the slices (a 9.7 MB
                    // .brp took 88 ms in one, a 37 MB string file more); only its own restore runs here
                    std::istringstream bytes(std::move(s.fileBytes), std::ios::in | std::ios::binary);
                    s.fileBytes.clear();
                    Base::Reader buffered(bytes, fileEntry.FileName, reader.FileVersion);
                    fileEntry.Object->RestoreDocFile(buffered);
                    local = buffered.getLocalReader();
                    complete = true;
                }
                s.fileFirst = false;
                if (complete) {
                    // a local reader with files of its own (read in one go: rare). Without files
                    // stock readFiles would only swallow the next entry, which nothing registered.
                    if (local && local->hasFilenames()) {
                        local->readFiles(zip);
                    }
                }
            }
            catch (...) {
                // like stock: for any exception go on with the next file and tell the user
                Base::Console().error("Reading failed from embedded file: %s\n",
                                      s.entry->toString().c_str());
                s.failed.push_back(fileEntry.FileName);
                if (s.stepped && !complete) {
                    s.stepped->restoreDocFileAbort();
                }
                s.fileBytes.clear();
                complete = true;
            }
            if (!complete) {
                return false;  // out of time inside a stepped or chunked file
            }
            s.itIdx = s.jtIdx + 1;
            s.inFile = false;
            s.fileReader.reset();
            s.stepped = nullptr;
        }
        try {
            s.entry = zip.getNextEntry();
        }
        catch (const std::exception&) {
            return true;  // there is no further entry
        }
    }
    return true;
}
}  // namespace

void Document::registerSteppedRestoreFile(const Base::Persistence* file, SteppedRestoreFile* stepped)
{
    d->steppedRestoreFiles[file] = stepped;
}

void Document::beginRestore(const char* filename)
{
    if (d->restoreSession) {
        throw Base::RuntimeError("A stepped open is already running for this document");
    }
    if (activeRestoreSession) {
        throw Base::RuntimeError("Another document is being opened in steps");
    }
    if (!d->objectArray.empty() || d->saveSession) {
        throw Base::RuntimeError("A stepped open needs a new, empty document");
    }
    if (!filename || !*filename) {
        throw Base::ValueError("No file to open");
    }
    Application& app = GetApplication();
    if (app.isRestoring()) {
        throw Base::RuntimeError("Another document is being opened");
    }
    Base::FileInfo fi(filename);
    if (!fi.exists()) {
        std::stringstream str;
        str << "File '" << filename << "' does not exist!";
        throw Base::FileSystemError(str.str().c_str());
    }

    auto session = std::make_shared<RestoreSession>();
    RestoreSession& s = *session;
    s.owner = this;
    s.filename = fi.filePath();
    s.trace = std::getenv("FOAMCAD_OPEN_TRACE") != nullptr;
    s.objects.clock = &s.clock;
    s.after.clock = &s.clock;
    d->lastRestoreReason.clear();
    d->lastRestoreItem.clear();
    d->lastRestoreItemMs = 0;

    FileName.setValue(s.filename);  // as Application::openDocumentPrivate does
    clearUndos();
    d->activeObject = nullptr;

    // FoamCAD (F10): a plain archive or the decrypted encrypted container; a refused file throws here
    s.file = Document::openArchive(s.filename.c_str());
    s.zip = std::make_unique<zipios::ZipInputStream>(*s.file);
    s.reader = std::make_unique<Base::XMLReader>(s.filename.c_str(), *s.zip);
    if (!s.reader->isValid()) {
        throw Base::FileException("Error reading compression file", s.filename.c_str());
    }

    // the application-level state Application::openDocuments sets up for a main document
    app._pendingDocs.clear();
    app._pendingDocsReopen.clear();
    app._pendingDocMap.clear();
    app._docReloadAttempts.clear();
    auto hGrp = app.GetParameterGroupByPath("User parameter:BaseApp/Preferences/Document");
    app._allowPartial = !hGrp->GetBool("NoPartialLoading", false);
    app.signalStartOpenDocument();
    s.openSignalled = true;

    d->partialLoadObjects.clear();
    try {
        app.signalStartRestoreDocument(*this);
    }
    catch (...) {
        app.signalFinishOpenDocument();
        throw;
    }
    setStatus(Document::Restoring, true);
    setStatus(Document::PartialDoc, false);

    d->restoreSession = session;
    activeRestoreSession = &s;
}

namespace
{
/// BUG-4271: the item name of a stage that is not split per object or file
const char* stageItem(RestoreSession::Stage stage)
{
    using Stage = RestoreSession::Stage;
    switch (stage) {
        case Stage::Header:
            return "header";
        case Stage::ObjectsBegin:
            return "objects begin";
        case Stage::Objects:
            return "objects";
        case Stage::Tail:
            return "tail";
        case Stage::Gui:
            return "gui document";
        case Stage::Files:
            return "files";
        case Stage::Finalize:
            return "links";
        case Stage::AfterBegin:
            return "after begin";
        case Stage::After:
            return "after";
        default:
            return "done";
    }
}

const char* stageName(RestoreSession::Stage stage)
{
    using Stage = RestoreSession::Stage;
    switch (stage) {
        case Stage::Header:
            return "header";
        case Stage::ObjectsBegin:
        case Stage::Objects:
        case Stage::Tail:
            return "objects";
        case Stage::Gui:
        case Stage::Files:
        case Stage::Finalize:
            return "files";
        case Stage::AfterBegin:
        case Stage::After:
            return "after";
        default:
            return "done";
    }
}
}  // namespace

Document::RestoreState Document::stepRestore(double budgetMs)
{
    auto session = d->restoreSession;
    if (!session) {
        return RestoreState::Idle;
    }
    RestoreSession& s = *session;
    if (s.running) {
        // re-entered from an observer inside a slice: the outer call owns the reader
        return RestoreState::Running;
    }
    using Stage = RestoreSession::Stage;
    Application& app = GetApplication();

    // end the session: success or not, the application is not "opening" any more
    auto finish = [&](bool restoreOk) {
        if (!restoreOk) {
            d->partialLoadObjects.clear();
            if (s.objectsBegun && s.objects.phase == 0) {
                setStatus(Document::KeepTrailingDigits, s.objects.keepDigits);
            }
            setStatus(Document::Restoring, false);
            if (s.stepped) {
                s.stepped->restoreDocFileAbort();
                s.stepped = nullptr;
            }
        }
        if (s.trace) {
            for (int i = 0; i < 10; ++i) {
                if (s.times[i].slices > 0) {
                    Base::Console().message(
                        "open trace: stage %d: %d slices, total %.1f ms, longest %.1f ms\n",
                        i,
                        s.times[i].slices,
                        s.times[i].total,
                        s.times[i].longest);
                }
            }
        }
        d->restoreSession.reset();
        activeRestoreSession = nullptr;
        app._pendingDocs.clear();
        app._pendingDocsReopen.clear();
        app._pendingDocMap.clear();
        app._isRestoring = false;
        if (s.openSignalled) {
            s.openSignalled = false;
            app.signalFinishOpenDocument();
        }
    };

    if (s.aborted) {
        d->lastRestoreReason = s.reason;
        finish(false);
        return RestoreState::Aborted;
    }

    const auto t0 = Clock::now();
    const auto deadline = t0
        + std::chrono::duration_cast<Clock::duration>(
            std::chrono::duration<double, std::milli>(budgetMs));
    const std::function<bool()> timeUp = [&deadline]() {
        return Clock::now() >= deadline;
    };

    struct Running
    {
        RestoreSession& s;
        Application& app;
        explicit Running(RestoreSession& session, Application& application)
            : s(session)
            , app(application)
        {
            s.running = true;
            app._isRestoring = true;  // PropertyXLink::addPendingDocument needs it during the slice
        }
        ~Running()
        {
            s.running = false;
            app._isRestoring = false;
        }
    };

    auto xmlFailed = [&](const Base::Exception& e) {
        // as Document::restore: an unreadable Document.xml is reported, the files are still tried
        Base::Console().error("Invalid Document.xml: %s\n", e.what());
        setStatus(Document::RestoreError, true);
        s.stage = Stage::Gui;
    };

    auto linksPending = [&app]() {
        return !app._pendingDocs.empty() || !app._pendingDocsReopen.empty();
    };
    // linked documents: opened by the synchronous path, which handles the chain
    auto handOver = [&]() {
        d->lastRestoreReason = "the file links other documents";
        finish(false);
        return RestoreState::Linked;
    };

    RestoreState result = RestoreState::Running;
    s.clock.reset();
    try {
        Running running(s, app);
        StepRestoringScope restoring;
        bool progressed = false;
        while (s.stage != Stage::Complete) {
            if (s.aborted) {
                d->lastRestoreReason = s.reason;
                finish(false);
                return RestoreState::Aborted;
            }
            if (progressed && timeUp()) {
                break;
            }
            progressed = true;
            const Stage stageNow = s.stage;
            const auto tStage = Clock::now();
            // BUG-4271: the stage itself is the item until its loop names one
            s.clock.begin(std::string("<") + stageItem(s.stage) + ">");
            switch (s.stage) {
                case Stage::Header:
                    try {
                        s.scheme = restoreHeader(*s.reader);
                        if (s.scheme >= 3) {
                            s.stage = Stage::ObjectsBegin;
                        }
                        else {
                            restoreBody(*s.reader, s.scheme);  // legacy schema: not worth slicing
                            s.stage = Stage::Gui;
                        }
                    }
                    catch (const Base::Exception& e) {
                        xmlFailed(e);
                    }
                    break;
                case Stage::ObjectsBegin:
                    try {
                        readObjectsBegin(*s.reader, s.objects);
                        s.objectsBegun = true;
                        s.stage = Stage::Objects;
                    }
                    catch (const Base::Exception& e) {
                        xmlFailed(e);
                    }
                    break;
                case Stage::Objects:
                    try {
                        if (readObjectsStep(*s.reader, s.objects, timeUp)) {
                            // BUG-4772: the links are known now; hand over before the data files
                            // (shapes) are read, which the synchronous open reads again
                            if (linksPending()) {
                                return handOver();
                            }
                            s.stage = Stage::Tail;
                        }
                    }
                    catch (const Base::Exception& e) {
                        xmlFailed(e);
                    }
                    break;
                case Stage::Tail:
                    try {
                        // tip object handling, then the end of the document element (Restore)
                        Tip.setValue(getObject(TipName.getValue()));
                        s.reader->readEndElement("Document");
                        s.stage = Stage::Gui;
                    }
                    catch (const Base::Exception& e) {
                        xmlFailed(e);
                    }
                    break;
                case Stage::Gui:
                    d->partialLoadObjects.clear();
                    d->programVersion = s.reader->ProgramVersion;
                    // Special handling for the Gui document: it registers GuiDocument.xml
                    signalRestoreDocument(*s.reader);
                    s.stage = Stage::Files;
                    break;
                case Stage::Files:
                    if (stepFiles(s, d->steppedRestoreFiles, timeUp)) {
                        s.stage = Stage::Finalize;
                    }
                    break;
                case Stage::Finalize: {
                    if (std::find(s.failed.begin(), s.failed.end(), "StringHasher.Table.txt")
                        != s.failed.end()) {
                        DocumentP::reportStringHasherFailed();
                    }
                    if (s.reader->testStatus(Base::XMLReader::ReaderStatus::PartialRestore)) {
                        setStatus(Document::PartialRestore, true);
                        Base::Console().error(
                            "There were errors while loading the file. Some data might have been "
                            "modified or not recovered at all. Look above for more specific "
                            "information about the objects involved.\n");
                    }
                    if (linksPending()) {  // a link in a data file, or an unreadable Document.xml
                        return handOver();
                    }
                    // Notify PropertyXLink to attach newly opened documents and restore links
                    PropertyXLink::restoreDocument(*this);
                    s.stage = Stage::AfterBegin;
                    break;
                }
                case Stage::AfterBegin:
                    afterRestoreBegin(s.after, d->objectArray, true);
                    s.stage = Stage::After;
                    break;
                case Stage::After:
                    if (afterRestoreStep(s.after, timeUp)) {
                        if (s.after.reload) {
                            d->lastRestoreReason = "the document needs a full reload";
                            finish(false);
                            return RestoreState::Aborted;
                        }
                        s.stage = Stage::Complete;
                    }
                    break;
                default:
                    break;
            }
            s.clock.end();
            if (s.trace) {
                auto& t = s.times[static_cast<int>(stageNow)];
                const double ms = msSince(tStage);
                t.total += ms;
                t.longest = std::max(t.longest, ms);
                ++t.slices;
            }
        }
        if (s.stage == Stage::Complete) {
            s.clock.begin("<finish>");
            // Document::afterRestore(bool) and the rest of Application::openDocuments
            app.signalFinishRestoreDocument(*this);
            setStatus(Document::Restoring, false);
            journalReset();  // the restored state is the change journal baseline
            if (!app.DocFileMap.empty()) {
                app.DocFileMap[Base::FileInfo(FileName.getValue()).filePath()] = this;
            }
            app.setActiveDocument(this);
            PropertyLinkBase::updateAllElementReferences();
            result = RestoreState::Done;
        }
        s.clock.end();
        d->lastRestoreItem = s.clock.slowest;
        d->lastRestoreItemMs = s.clock.slowestMs;
    }
    catch (...) {
        finish(false);
        throw;
    }
    if (result == RestoreState::Done) {
        finish(true);
    }
    return result;
}

void Document::abortRestore(const char* reason)
{
    auto session = d->restoreSession;
    if (!session) {
        return;
    }
    d->lastRestoreReason = reason && *reason ? reason : "aborted by caller";
    if (session->running) {
        // called by an observer inside a slice: stop at the next stage boundary
        session->aborted = true;
        session->reason = d->lastRestoreReason;
        return;
    }
    RestoreSession& s = *session;
    d->partialLoadObjects.clear();
    if (s.objectsBegun && s.objects.phase == 0) {
        setStatus(Document::KeepTrailingDigits, s.objects.keepDigits);
    }
    setStatus(Document::Restoring, false);
    if (s.stepped) {
        s.stepped->restoreDocFileAbort();
        s.stepped = nullptr;
    }
    d->restoreSession.reset();
    activeRestoreSession = nullptr;
    Application& app = GetApplication();
    app._pendingDocs.clear();
    app._pendingDocsReopen.clear();
    app._pendingDocMap.clear();
    app._isRestoring = false;
    if (s.openSignalled) {
        s.openSignalled = false;
        app.signalFinishOpenDocument();
    }
}

bool Document::isRestoringStepped() const
{
    return d->restoreSession != nullptr;
}

std::string Document::restoreAbortReason() const
{
    return d->lastRestoreReason;
}

std::string Document::restoreStage() const
{
    if (!d->restoreSession) {
        return {};
    }
    return stageName(d->restoreSession->stage);
}

std::string Document::restoreItem() const
{
    return d->lastRestoreItem;
}

double Document::restoreItemMs() const
{
    return d->lastRestoreItemMs;
}

double Document::restoreProgress() const
{
    const auto& s = d->restoreSession;
    if (!s) {
        return 0.0;
    }
    using Stage = RestoreSession::Stage;
    auto fraction = [](double done, double total) {
        return total > 0.0 ? std::min(1.0, done / total) : 1.0;
    };
    switch (s->stage) {
        case Stage::Header:
        case Stage::ObjectsBegin:
            return 0.02;
        case Stage::Objects: {
            const double total = 2.0 * s->objects.count;
            const double done = (s->objects.phase == 0 ? 0.0 : s->objects.count) + s->objects.index;
            return 0.02 + 0.30 * fraction(done, total);
        }
        case Stage::Tail:
        case Stage::Gui:
            return 0.32;
        case Stage::Files:
        case Stage::Finalize:
            return 0.32
                + 0.38 * fraction(static_cast<double>(s->itIdx),
                                  static_cast<double>(s->reader->FileList.size()));
        case Stage::AfterBegin:
            return 0.70;
        case Stage::After: {
            // phase 0 and phase 2 are the per-object loops
            const double total = 2.0 * s->after.objArray.size();
            double done = 0.0;
            if (s->after.phase == 0) {
                done = static_cast<double>(s->after.index);
            }
            else if (s->after.phase >= 1) {
                done = static_cast<double>(s->after.objArray.size())
                    + (s->after.phase == 2 ? static_cast<double>(s->after.index) : 0.0);
            }
            return 0.70 + 0.30 * fraction(done, total);
        }
        default:
            return 1.0;
    }
}
