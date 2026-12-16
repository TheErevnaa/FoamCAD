// SPDX-License-Identifier: LGPL-2.1-or-later
/***************************************************************************
 *   Copyright (c) 2008 Jürgen Riegel <juergen.riegel@web.de>              *
 *                                                                         *
 *   This file is part of the FreeCAD CAx development system.              *
 *                                                                         *
 *   This program is free software; you can redistribute it and/or modify  *
 *   it under the terms of the GNU Library General Public License (LGPL)   *
 *   as published by the Free Software Foundation; either version 2 of     *
 *   the License, or (at your option) any later version.                   *
 *   for detail see the LICENCE text file.                                 *
 *                                                                         *
 *   FreeCAD is distributed in the hope that it will be useful,            *
 *   but WITHOUT ANY WARRANTY; without even the implied warranty of        *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the         *
 *   GNU Library General Public License for more details.                  *
 *                                                                         *
 *   You should have received a copy of the GNU Library General Public     *
 *   License along with FreeCAD; if not, write to the Free Software        *
 *   Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  *
 *   USA                                                                   *
 *                                                                         *
 ***************************************************************************/

#include <FCConfig.h>

#if defined(_MSC_VER)
# include <windows.h>
# include <dbghelp.h>
# include <csignal>
# include <cstdlib>
# include <cstring>
# include <exception>
# include <intrin.h>
#endif

#if HAVE_CONFIG_H
# include <config.h>
#endif  // HAVE_CONFIG_H

#include <Build/Version.h>  // For FCCopyrightYear

#include <cstdio>
#include <map>
#include <stdexcept>

#include <QApplication>
#include <QLocale>
#include <QMessageBox>

// FoamCAD header
#include <App/Application.h>
#include <Base/ConsoleObserver.h>
#include <Base/Interpreter.h>
#include <Base/Parameter.h>
#include <Base/Exception.h>
#include <Gui/Application.h>


void PrintInitHelp();

const auto sBanner = fmt::format(
    "(C) 2001-{} FoamCAD contributors\n"
    "FoamCAD is free and open-source software licensed under the terms of LGPL2+ license.\n\n",
    FCCopyrightYear
);

#if defined(_MSC_VER)
void InitMiniDumpWriter(const std::string&);
int RunDumpHelper(unsigned long parentPid);
#endif

#if defined(FC_OS_WIN32)
// FoamCAD: on hybrid-GPU laptops the driver only switches a process to the
// discrete GPU when the executable exports these; otherwise the viewport runs
// on the integrated one (BUG-078). Windows' per-app graphics setting still wins.
extern "C" {
__declspec(dllexport) unsigned long NvOptimusEnablement = 1;
__declspec(dllexport) int AmdPowerXpressRequestHighPerformance = 1;
}
#endif

class Redirection
{
public:
    Redirection(FILE* f)
        : fi(Base::FileInfo::getTempFileName())
        , file(f)
    {
#ifdef WIN32
        FILE* ptr = _wfreopen(fi.toStdWString().c_str(), L"w", file);
#else
        FILE* ptr = freopen(fi.filePath().c_str(), "w", file);
#endif
        if (!ptr) {
            std::cerr << "Failed to reopen file" << std::endl;
        }
    }
    ~Redirection()
    {
        fclose(file);
        fi.deleteFile();
    }

private:
    Base::FileInfo fi;
    FILE* file;
};

static bool inGuiMode()
{
    // if console option is set then run in cmd mode
    if (App::Application::Config()["Console"] == "1") {
        return false;
    }
    return App::Application::Config()["RunMode"] == "Gui"
        || App::Application::Config()["RunMode"] == "Internal";
}

static void displayInfo(const QString& msg, bool preformatted = true)
{
    if (inGuiMode()) {
        QString appName = QString::fromStdString(App::Application::Config()["ExeName"]);
        QMessageBox msgBox;
        msgBox.setIcon(QMessageBox::Information);
        msgBox.setWindowTitle(appName);
        msgBox.setDetailedText(msg);
        msgBox.setText(preformatted ? QStringLiteral("<pre>%1</pre>").arg(msg) : msg);
        msgBox.exec();
    }
    else {
        std::cout << msg.toStdString();
    }
}

static void displayCritical(const QString& msg, bool preformatted = true)
{
    if (inGuiMode()) {
        QString appName = QString::fromStdString(App::Application::Config()["ExeName"]);
        QString title = QObject::tr("Initialization of %1 failed").arg(appName);
        QString text = preformatted ? QStringLiteral("<pre>%1</pre>").arg(msg) : msg;
        QMessageBox::critical(nullptr, title, text);
    }
    else {
        std::cerr << msg.toStdString();
    }
}

int main(int argc, char** argv)
{
#if defined(_MSC_VER)
    // FoamCAD (BUG-2070): the crash-dump helper is this executable started with
    // --foamcad-dump-helper <pid>. It must not construct any Qt/FoamCAD state.
    if (argc >= 3 && std::strcmp(argv[1], "--foamcad-dump-helper") == 0) {
        return RunDumpHelper(std::strtoul(argv[2], nullptr, 10));
    }
#endif
#if defined(FC_OS_LINUX) || defined(FC_OS_BSD)
    setlocale(LC_ALL, "");       // use native environment settings
    setlocale(LC_NUMERIC, "C");  // except for numbers to not break XML import

    // Make sure to setup the Qt locale system before setting LANG and LC_ALL to C.
    // which is needed to use the system locale settings.
    (void)QLocale::system();
    // See Gui::Application::runApplication()
    putenv("LC_NUMERIC=C");
    putenv("PYTHONPATH=");
#elif defined(FC_OS_MACOSX)
    (void)QLocale::system();
    putenv("PYTHONPATH=");
#elif defined(__MINGW32__)
    const char* mingw_prefix = getenv("MINGW_PREFIX");
    const char* py_home = getenv("PYTHONHOME");
    if (!py_home && mingw_prefix) {
        _putenv_s("PYTHONHOME", mingw_prefix);
    }
#else
    _putenv("PYTHONPATH=");
    const char* fc_py_home = getenv("FC_PYTHONHOME");
    if (fc_py_home) {
        _putenv_s("PYTHONHOME", fc_py_home);
    }
    else {
        _putenv("PYTHONHOME=");
    }
#endif

#if defined(FC_OS_WIN32)
    // we need to force Coin not to use Freetype in order to find installed fonts on Windows
    _putenv("COIN_FORCE_FREETYPE_OFF=1");

    int argc_ = argc;
    QVector<QByteArray> data;
    QVector<char*> argv_;

    // get the command line arguments as unicode string
    {
        QCoreApplication app(argc, argv);
        QStringList args = app.arguments();
        for (QStringList::iterator it = args.begin(); it != args.end(); ++it) {
            data.push_back(it->toUtf8());
            argv_.push_back(data.back().data());
        }
        argv_.push_back(0);  // 0-terminated string
    }
#endif

    // Name and Version of the Application
    App::Application::Config()["ExeName"] = "FoamCAD";
    App::Application::Config()["ExeVendor"] = "FoamCAD";
    App::Application::Config()["AppDataSkipVendor"] = "true";
    App::Application::Config()["MaintainerUrl"] = "https://github.com/foamcad/foamcad";

    // set the banner (for logging and console)
    App::Application::Config()["CopyrightInfo"] = sBanner;
    App::Application::Config()["AppIcon"] = "freecad";
    App::Application::Config()["SplashScreen"] = "freecadsplash";
    App::Application::Config()["AboutImage"] = App::Application::isDevelopmentVersion()
        ? "freecadaboutdev"
        : "freecadabout";
    // FoamCAD (PLAN-034 D4): the default workbench is FoamCAD Model, the one a Standard-mode user sees.
    // The stock default named Part Design, which Standard mode hides, so the Workbenches page showed it
    // as the default and a reset fell back to it. branding.xml names the same workbench.
    App::Application::Config()["StartWorkbench"] = "FoamCADModel";
    // App::Application::Config()["HiddenDockWindow"] = "Property editor";
    App::Application::Config()["SplashAlignment"] = "Bottom|Left";
    App::Application::Config()["SplashTextColor"] = "#418FDE";
    App::Application::Config()["SplashWarningColor"] = "#CA333B";
    App::Application::Config()["SplashInfoColor"] = "#000000";
    App::Application::Config()["SplashInfoPosition"] = "6,75";
    App::Application::Config()["DesktopFileName"] = "org.foamcad.FoamCAD";

    try {
        // Init phase ===========================================================
        // sets the default run mode for FC, starts with gui if not overridden in InitConfig...
        App::Application::Config()["RunMode"] = "Gui";
        App::Application::Config()["Console"] = "0";
        App::Application::Config()["LoggingConsole"] = "1";

        // Inits the Application
#if defined(FC_OS_WIN32)
        App::Application::init(argc_, argv_.data());
#else
        App::Application::init(argc, argv);
#endif
        // to set window icon on wayland, the desktop file has to be available to the compositor
        QGuiApplication::setDesktopFileName(
            QString::fromStdString(App::Application::Config()["DesktopFileName"])
        );

#if defined(_MSC_VER)
        // create a dump file when the application crashes
        // FoamCAD (BUG-100): one dump per crash in Diagnostics, beside fault.log
        std::string dmpfile = App::Application::getUserAppDataDir();
        dmpfile += "Diagnostics";
        InitMiniDumpWriter(dmpfile);
#endif
        std::map<std::string, std::string>::iterator it = App::Application::Config().find(
            "NavigationStyle"
        );
        if (it != App::Application::Config().end()) {
            ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
                "User parameter:BaseApp/Preferences/View"
            );
            // if not already defined do it now (for the very first start)
            std::string style = hGrp->GetASCII("NavigationStyle", it->second.c_str());
            hGrp->SetASCII("NavigationStyle", style.c_str());
        }

        Gui::Application::initApplication();

        // Only if 'RunMode' is set to 'Gui' do the replacement
        if (App::Application::Config()["RunMode"] == "Gui") {
            Base::Interpreter().replaceStdOutput();
        }
    }
    catch (const Base::UnknownProgramOption& e) {
        QApplication app(argc, argv);
        QString msg = QString::fromLatin1(e.what());
        displayCritical(msg);
        exit(1);
    }
    catch (const Base::ProgramInformation& e) {
        QApplication app(argc, argv);
        QString msg = QString::fromUtf8(e.what());
        if (msg == QLatin1String(App::Application::verboseVersionEmitMessage)) {
            QString data;
            QTextStream str(&data);
            const std::map<std::string, std::string> config = App::Application::Config();

            App::Application::getVerboseCommonInfo(str, config);
            Gui::Application::getVerboseDPIStyleInfo(str);
            App::Application::getVerboseAddOnsInfo(str, config);

            msg = data;
        }
        displayInfo(msg);
        exit(0);
    }
    catch (const Base::Exception& e) {
        // Popup an own dialog box instead of that one of Windows
        QApplication app(argc, argv);
        QString appName = QString::fromStdString(App::Application::Config()["ExeName"]);
        QString msg;
        msg = QObject::tr(
                  "While initializing %1 the following exception occurred: '%2'\n\n"
                  "Python is searching for its files in the following directories:\n%3\n\n"
                  "Python version information:\n%4\n"
        )
                  .arg(
                      appName,
                      QString::fromUtf8(e.what()),
                      QString::fromStdString(Base::Interpreter().getPythonPath()),
                      QString::fromLatin1(Py_GetVersion())
                  );
        const char* pythonhome = getenv("PYTHONHOME");
        if (pythonhome) {
            msg += QObject::tr("\nThe environment variable PYTHONHOME is set to '%1'.")
                       .arg(QString::fromUtf8(pythonhome));
            msg += QObject::tr(
                "\nSetting this environment variable might cause Python to fail. "
                "Please contact your administrator to unset it on your system.\n\n"
            );
        }
        else {
            msg += QObject::tr(
                "\nPlease contact the application's support team for more information.\n\n"
            );
        }

        displayCritical(msg, false);
        exit(100);
    }
    catch (...) {
        // Popup an own dialog box instead of that one of Windows
        QApplication app(argc, argv);
        QString appName = QString::fromStdString(App::Application::Config()["ExeName"]);
        QString msg = QObject::tr(
                          "Unknown runtime error occurred while initializing %1.\n\n"
                          "Please contact the application's support team for more information.\n\n"
        )
                          .arg(appName);
        displayCritical(msg, false);
        exit(101);
    }

    // Run phase ===========================================================
    Base::RedirectStdOutput stdcout;
    Base::RedirectStdLog stdclog;
    Base::RedirectStdError stdcerr;
    std::streambuf* oldcout = std::cout.rdbuf(&stdcout);
    std::streambuf* oldclog = std::clog.rdbuf(&stdclog);
    std::streambuf* oldcerr = std::cerr.rdbuf(&stdcerr);

    try {
        if (inGuiMode()) {
            Gui::Application::runApplication();
        }
        else {
            App::Application::runApplication();
        }
    }
    catch (const Base::SystemExitException& e) {
        exit(e.getExitCode());
    }
    catch (const Base::Exception& e) {
        e.reportException();
        exit(1);
    }
    catch (const std::exception& e) {
        Base::Console().error("Application unexpectedly terminated: %s\n", e.what());
        exit(1);
    }
    catch (...) {
        Base::Console().error("Application unexpectedly terminated\n");
        exit(1);
    }

    std::cout.rdbuf(oldcout);
    std::clog.rdbuf(oldclog);
    std::cerr.rdbuf(oldcerr);

    // Destruction phase ===========================================================
    Base::Console().log("%s terminating...\n", App::Application::Config()["ExeName"].c_str());

    // cleans up
    App::Application::destruct();

    Base::Console().log("%s completely terminated\n", App::Application::Config()["ExeName"].c_str());

    return 0;
}

#if defined(_MSC_VER)

typedef BOOL(__stdcall* tMDWD)(
    IN HANDLE hProcess,
    IN DWORD ProcessId,
    IN HANDLE hFile,
    IN MINIDUMP_TYPE DumpType,
    IN CONST PMINIDUMP_EXCEPTION_INFORMATION ExceptionParam,
    OPTIONAL IN CONST PMINIDUMP_USER_STREAM_INFORMATION UserStreamParam,
    OPTIONAL IN CONST PMINIDUMP_CALLBACK_INFORMATION CallbackParam OPTIONAL
);

static tMDWD s_pMDWD;
static HMODULE s_hDbgHelpMod;
// FoamCAD (BUG-100): stacks plus the memory they point at, thread and handle
// data; still a minidump (tens of MB), not a full-memory dump.
static MINIDUMP_TYPE s_dumpTyp = MINIDUMP_TYPE(
    MiniDumpWithIndirectlyReferencedMemory | MiniDumpWithThreadInfo | MiniDumpWithHandleData
    | MiniDumpWithUnloadedModules
);
static std::wstring s_szMiniDumpFileName;  // FoamCAD: the Diagnostics directory
static std::wstring s_szFaultLogName;      // FoamCAD: <Diagnostics>\fault.log
static volatile LONG s_dumpCount = 0;

// FoamCAD (BUG-2070): MiniDumpWriteDump in the crashing process allocates, so when
// the fault is inside the heap allocator (heap lock held, or the heap damaged) it
// blocks forever and leaves a 0-byte .dmp. A helper process, started at init, writes
// the dump of this process instead: the crashing thread fills the shared request,
// signals the helper and waits. The helper uses only its own heap.
struct FoamCADDumpRequest
{
    DWORD threadId;
    DWORD dumpType;
    ULONG64 exceptionPointers;  // address in the crashing process
    LONG status;                // 0 pending, 1 written, -1 failed
    wchar_t path[MAX_PATH + 64];
};
static HANDLE s_hReq, s_hDone, s_hMap, s_hHelper;
static FoamCADDumpRequest* s_req;
static volatile LONG s_helperBusy = 0;

static void FoamCADDumpObjectName(wchar_t* out, size_t n, DWORD pid, const wchar_t* what)
{
    _snwprintf_s(out, n, _TRUNCATE, L"Local\\FoamCADDump%lu%ls", pid, what);
}

int RunDumpHelper(unsigned long parentPid)
{
    wchar_t name[96];
    FoamCADDumpObjectName(name, 96, parentPid, L"Req");
    HANDLE hReq = OpenEventW(EVENT_ALL_ACCESS, FALSE, name);
    FoamCADDumpObjectName(name, 96, parentPid, L"Done");
    HANDLE hDone = OpenEventW(EVENT_ALL_ACCESS, FALSE, name);
    FoamCADDumpObjectName(name, 96, parentPid, L"Map");
    HANDLE hMap = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, name);
    HANDLE hProc = OpenProcess(PROCESS_ALL_ACCESS, FALSE, DWORD(parentPid));
    if (!hReq || !hDone || !hMap || !hProc) {
        return 2;
    }
    FoamCADDumpRequest* req = static_cast<FoamCADDumpRequest*>(
        MapViewOfFile(hMap, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(FoamCADDumpRequest))
    );
    HMODULE hDbg = LoadLibraryA("dbghelp.dll");
    tMDWD write = hDbg ? (tMDWD)GetProcAddress(hDbg, "MiniDumpWriteDump") : nullptr;
    if (!req || !write) {
        return 3;
    }
    HANDLE waits[2] = {hReq, hProc};
    for (;;) {
        DWORD w = WaitForMultipleObjects(2, waits, FALSE, INFINITE);
        if (w != WAIT_OBJECT_0) {
            return 0;  // the parent exited (or the wait failed)
        }
        LONG status = -1;
        HANDLE hFile = CreateFileW(req->path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (hFile != INVALID_HANDLE_VALUE) {
            MINIDUMP_EXCEPTION_INFORMATION mei;
            mei.ThreadId = req->threadId;
            mei.ExceptionPointers = reinterpret_cast<PEXCEPTION_POINTERS>(static_cast<ULONG_PTR>(req->exceptionPointers));
            mei.ClientPointers = TRUE;
            if (write(hProc, DWORD(parentPid), hFile, MINIDUMP_TYPE(req->dumpType), &mei, NULL, NULL)) {
                status = 1;
            }
            CloseHandle(hFile);
            if (status != 1) {
                DeleteFileW(req->path);
            }
        }
        req->status = status;
        SetEvent(hDone);
    }
}

// Start the helper. Called from InitMiniDumpWriter; on any failure the in-process
// writer below stays the fallback.
static void FoamCADStartDumpHelper()
{
    DWORD pid = GetCurrentProcessId();
    wchar_t name[96];
    FoamCADDumpObjectName(name, 96, pid, L"Req");
    s_hReq = CreateEventW(NULL, FALSE, FALSE, name);
    FoamCADDumpObjectName(name, 96, pid, L"Done");
    s_hDone = CreateEventW(NULL, FALSE, FALSE, name);
    FoamCADDumpObjectName(name, 96, pid, L"Map");
    s_hMap = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, sizeof(FoamCADDumpRequest), name);
    if (s_hMap) {
        s_req = static_cast<FoamCADDumpRequest*>(
            MapViewOfFile(s_hMap, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(FoamCADDumpRequest))
        );
    }
    if (!s_hReq || !s_hDone || !s_req) {
        s_req = nullptr;
        return;
    }
    wchar_t exe[MAX_PATH + 1];
    if (!GetModuleFileNameW(NULL, exe, MAX_PATH)) {
        s_req = nullptr;
        return;
    }
    wchar_t cmd[2 * MAX_PATH + 64];
    _snwprintf_s(cmd, _TRUNCATE, L"\"%ls\" --foamcad-dump-helper %lu", exe, pid);
    STARTUPINFOW si = {};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi = {};
    if (CreateProcessW(exe, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi)) {
        CloseHandle(pi.hThread);
        s_hHelper = pi.hProcess;
    }
    else {
        s_req = nullptr;
    }
}

// Ask the helper for the dump. Returns true when it answered (written is set),
// false when there is no live helper and the caller should write in-process.
static bool FoamCADHelperDump(const wchar_t* path, EXCEPTION_POINTERS* pEx, BOOL* written)
{
    if (!s_req || !s_hHelper || WaitForSingleObject(s_hHelper, 0) != WAIT_TIMEOUT) {
        return false;
    }
    if (InterlockedCompareExchange(&s_helperBusy, 1, 0) != 0) {
        *written = FALSE;  // another crashing thread is being dumped; that dump holds every thread
        return true;
    }
    wcsncpy_s(s_req->path, path, _TRUNCATE);
    s_req->threadId = GetCurrentThreadId();
    s_req->dumpType = DWORD(s_dumpTyp);
    s_req->exceptionPointers = static_cast<ULONG64>(reinterpret_cast<ULONG_PTR>(pEx));
    s_req->status = 0;
    SetEvent(s_hReq);
    // The helper loads dbghelp and writes tens of MB; 180 s bounds a stuck one.
    DWORD w = WaitForSingleObject(s_hDone, 180000);
    *written = (w == WAIT_OBJECT_0 && s_req->status == 1) ? TRUE : FALSE;
    InterlockedExchange(&s_helperBusy, 0);
    return true;
}

// FoamCAD (BUG-100): write crash-<pid>-<time>.dmp and one line in fault.log.
// Runs inside a crashing, possibly heap-corrupt process, so it uses only
// state prepared by InitMiniDumpWriter and stack buffers, and runs before the
// StackWalker below, which loads symbols and allocates. The startup code in
// Init.py keeps the newest dumps and deletes older ones.
static void WriteFoamCADMiniDump(EXCEPTION_POINTERS* pEx, const char* what)
{
    if (!s_pMDWD || s_szMiniDumpFileName.empty() || InterlockedIncrement(&s_dumpCount) > 4) {
        return;
    }
    SYSTEMTIME st;
    GetLocalTime(&st);
    wchar_t path[MAX_PATH + 64];
    _snwprintf_s(
        path,
        _TRUNCATE,
        L"%ls\\crash-%lu-%04u%02u%02uT%02u%02u%02u-%03u.dmp",
        s_szMiniDumpFileName.c_str(),
        GetCurrentProcessId(),
        st.wYear,
        st.wMonth,
        st.wDay,
        st.wHour,
        st.wMinute,
        st.wSecond,
        st.wMilliseconds
    );
    BOOL written = FALSE;
    HANDLE hFile = INVALID_HANDLE_VALUE;
    if (!FoamCADHelperDump(path, pEx, &written)) {
        hFile = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    }
    if (hFile != INVALID_HANDLE_VALUE) {
        MINIDUMP_EXCEPTION_INFORMATION stMDEI;
        stMDEI.ThreadId = GetCurrentThreadId();
        stMDEI.ExceptionPointers = pEx;
        stMDEI.ClientPointers = FALSE;
        written = s_pMDWD(GetCurrentProcess(), GetCurrentProcessId(), hFile, s_dumpTyp, &stMDEI, NULL, NULL);
        CloseHandle(hFile);
        if (!written) {
            DeleteFileW(path);
        }
    }
    char utf8[3 * (MAX_PATH + 64)];
    if (!WideCharToMultiByte(CP_UTF8, 0, path, -1, utf8, sizeof(utf8), NULL, NULL)) {
        utf8[0] = '\0';
    }
    char line[sizeof(utf8) + 160];
    int len = _snprintf_s(
        line,
        _TRUNCATE,
        "*** FoamCAD pid=%lu %s 0x%08lX at %p: minidump %s %s\n",
        GetCurrentProcessId(),
        what,
        pEx->ExceptionRecord->ExceptionCode,
        pEx->ExceptionRecord->ExceptionAddress,
        written ? "written" : "FAILED",
        utf8
    );
    HANDLE hLog = CreateFileW(
        s_szFaultLogName.c_str(),
        FILE_APPEND_DATA,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        NULL,
        OPEN_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        NULL
    );
    if (hLog != INVALID_HANDLE_VALUE) {
        DWORD done = 0;
        WriteFile(hLog, line, len > 0 ? DWORD(len) : 0, &done, NULL);
        CloseHandle(hLog);
    }
}

// FoamCAD (BUG-100): heap corruption (0xC0000374) is raised and handled inside
// ntdll, which then fails fast to WER, so the unhandled-exception filter never
// sees it. A vectored handler sees it first; it only dumps and lets dispatch
// continue. Other first-chance exceptions are ignored: OCCT and the SEH
// translator catch access violations on purpose.
static LONG __stdcall FoamCADHeapCorruptionHandler(EXCEPTION_POINTERS* pEx)
{
    if (pEx->ExceptionRecord->ExceptionCode == 0xC0000374L /* STATUS_HEAP_CORRUPTION */) {
        WriteFoamCADMiniDump(pEx, "heap corruption");
    }
    return EXCEPTION_CONTINUE_SEARCH;
}

// FoamCAD (BUG-1632/1751/1662): a process that dies with 0xC0000409 left no dump.
// abort(), an uncaught C++ exception (std::terminate -> abort) and an invalid CRT
// parameter all end in __fastfail, which never reaches the unhandled-exception
// filter or the vectored handler above. The CRT runs a SIGABRT handler before it
// fails fast, std::terminate and the invalid-parameter handler run before abort,
// so they route to abort() and the SIGABRT handler writes the dump. A fail-fast raised
// directly (a /GS stack cookie, a corrupt heap that ntdll terminates on) calls
// nothing in this process and still leaves no dump.
static void FoamCADWriteAbortDump(const char* what)
{
    CONTEXT ctx;
    RtlCaptureContext(&ctx);
    EXCEPTION_RECORD rec = {};
    rec.ExceptionCode = 0xC0000409L;  // STATUS_STACK_BUFFER_OVERRUN, the code a fail-fast ends with
    rec.ExceptionAddress = _ReturnAddress();
    EXCEPTION_POINTERS ep = {&rec, &ctx};
    WriteFoamCADMiniDump(&ep, what);
}

static void FoamCADAbortSignalHandler(int)
{
    FoamCADWriteAbortDump("abort (SIGABRT)");
}

// These two only route to abort(): the SIGABRT handler above writes the one dump, and its
// stack still contains the terminate / invalid-parameter frames. Dumping here as well wrote
// two dumps per death.
static void FoamCADTerminateHandler()
{
    std::abort();
}

static void FoamCADInvalidParameterHandler(const wchar_t*, const wchar_t*, const wchar_t*, unsigned int, uintptr_t)
{
    std::abort();
}

# include <Base/StackWalker.h>
class MyStackWalker: public StackWalker
{
    DWORD threadId;

public:
    MyStackWalker()
        : StackWalker()
        , threadId(GetCurrentThreadId())
    {
        std::string name = App::Application::Config()["UserAppData"] + "crash.log";
        Base::Console().attachObserver(new Base::ConsoleObserverFile(name.c_str()));
    }
    MyStackWalker(DWORD dwProcessId, HANDLE hProcess)
        : StackWalker(dwProcessId, hProcess)
    {}
    virtual void OnOutput(LPCSTR szText)
    {
        Base::Console().log("Id: %ld: %s", threadId, szText);
        // StackWalker::OnOutput(szText);
    }
};

static LONG __stdcall MyCrashHandlerExceptionFilter(EXCEPTION_POINTERS* pEx)
{
    // FoamCAD (BUG-2141): symbol walking/logging below can fault in a damaged heap.
    // The first entry already wrote the dump; do not recursively allocate, walk,
    // or print it again. Interlocked state works without the faulting allocator.
    static volatile LONG handling = 0;
    if (InterlockedCompareExchange(&handling, 1, 0) != 0) {
        TerminateProcess(GetCurrentProcess(), pEx->ExceptionRecord->ExceptionCode);
        return EXCEPTION_EXECUTE_HANDLER;
    }
# ifdef _M_IX86
    if (pEx->ExceptionRecord->ExceptionCode == EXCEPTION_STACK_OVERFLOW) {
        // be sure that we have enough space...
        static char MyStack[1024 * 128];
        // it assumes that DS and SS are the same!!! (this is the case for Win32)
        // change the stack only if the selectors are the same (this is the case for Win32)
        //__asm push offset MyStack[1024*128];
        //__asm pop esp;
        __asm mov eax, offset MyStack[1024 * 128];
        __asm mov esp, eax;
    }
# endif
    // FoamCAD (BUG-100): dump first. The StackWalker below allocates and loads
    // symbols; in a heap-corrupt process it died before the dump was written
    // (crash.log stopped after "SymInit"), so no crash.dmp was ever kept.
    WriteFoamCADMiniDump(pEx, "unhandled exception");

    // FoamCAD (BUG-2070): the StackWalker below allocates; when the fault was in the
    // heap it would block forever and the process would look hung. The dump is
    // already on disk, so end the process if the walk has not finished in 20 s.
    struct Watchdog
    {
        static DWORD WINAPI run(LPVOID code)
        {
            Sleep(20000);
            TerminateProcess(GetCurrentProcess(), UINT(reinterpret_cast<ULONG_PTR>(code)));
            return 0;
        }
    };
    HANDLE hWatchdog = CreateThread(
        NULL, 0, Watchdog::run, reinterpret_cast<LPVOID>(static_cast<ULONG_PTR>(pEx->ExceptionRecord->ExceptionCode)), 0, NULL
    );
    if (hWatchdog) {
        CloseHandle(hWatchdog);
    }

    MyStackWalker sw;
    sw.ShowCallstack(GetCurrentThread(), pEx->ContextRecord);
    Base::Console().log("*** Unhandled Exception!\n");
    Base::Console().log("   ExpCode: 0x%8.8X\n", pEx->ExceptionRecord->ExceptionCode);
    Base::Console().log("   ExpFlags: %d\n", pEx->ExceptionRecord->ExceptionFlags);
    // FoamCAD: %p -- "0x%8.8X" with a pointer threw a format error here.
    Base::Console().log("   ExpAddress: %p\n", pEx->ExceptionRecord->ExceptionAddress);

    // Optional display an error message
    // FatalAppExit(-1, ("Application failed!"));


    // FoamCAD (BUG-2299): the dump, fault.log line and call stack are written, so the process has
    // nothing left to do. Returning EXCEPTION_CONTINUE_SEARCH handed it to Windows Error
    // Reporting, which kept a dead GUI alive for many minutes (holding GUI.lock and the
    // window) when no one was there to dismiss its dialog. End it here with the fault's own
    // exit code, as the watchdog above and the re-entry path already do.
    TerminateProcess(GetCurrentProcess(), pEx->ExceptionRecord->ExceptionCode);
    return EXCEPTION_EXECUTE_HANDLER;
}

void InitMiniDumpWriter(const std::string& filename)
{
    if (s_hDbgHelpMod != NULL) {
        return;
    }
    Base::FileInfo fi(filename);
    s_szMiniDumpFileName = fi.toStdWString();
    s_szFaultLogName = s_szMiniDumpFileName + L"\\fault.log";
    CreateDirectoryW(s_szMiniDumpFileName.c_str(), NULL);

    // Initialize the member, so we do not load the dll after the exception has occurred
    // which might be not possible anymore...
    s_hDbgHelpMod = LoadLibraryA(("dbghelp.dll"));
    if (s_hDbgHelpMod != NULL) {
        s_pMDWD = (tMDWD)GetProcAddress(s_hDbgHelpMod, "MiniDumpWriteDump");
    }

    FoamCADStartDumpHelper();

    // Register Unhandled Exception-Filter:
    SetUnhandledExceptionFilter(MyCrashHandlerExceptionFilter);
    AddVectoredExceptionHandler(1, FoamCADHeapCorruptionHandler);
    std::signal(SIGABRT, FoamCADAbortSignalHandler);
    std::set_terminate(FoamCADTerminateHandler);
    _set_invalid_parameter_handler(FoamCADInvalidParameterHandler);

    // Additional call "PreventSetUnhandledExceptionFilter"...
    // See also: "SetUnhandledExceptionFilter" and VC8 (and later)
    // http://blog.kalmbachnet.de/?postid=75
}
#endif
