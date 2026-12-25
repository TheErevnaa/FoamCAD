// SPDX-License-Identifier: LGPL-2.1-or-later

/****************************************************************************
 *   Copyright (c) 2020 Werner Mayer <wmayer[at]users.sourceforge.net>      *
 *                                                                          *
 *   This file is part of FreeCAD.                                          *
 *                                                                          *
 *   FreeCAD is free software: you can redistribute it and/or modify it     *
 *   under the terms of the GNU Lesser General Public License as            *
 *   published by the Free Software Foundation, either version 2.1 of the   *
 *   License, or (at your option) any later version.                        *
 *                                                                          *
 *   FreeCAD is distributed in the hope that it will be useful, but         *
 *   WITHOUT ANY WARRANTY; without even the implied warranty of             *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU       *
 *   Lesser General Public License for more details.                        *
 *                                                                          *
 *   You should have received a copy of the GNU Lesser General Public       *
 *   License along with FreeCAD. If not, see                                *
 *   <https://www.gnu.org/licenses/>.                                       *
 *                                                                          *
 ***************************************************************************/

#include <boost/algorithm/string/replace.hpp>
#include <boost/regex.hpp>
#include <cstring>
#include <filesystem>
#include <string>

#include <QCoreApplication>

#include <FCConfig.h>
#ifdef FC_OS_WIN32
# ifndef NOMINMAX
#  define NOMINMAX
# endif
# include <Windows.h>
# include <KtmW32.h>
# pragma comment(lib, "KtmW32.lib")
#endif

#include <Base/TimeInfo.h>
#include <Base/Console.h>
#include <Base/Exception.h>
#include <Base/FileInfo.h>
#include <Base/Interpreter.h>
#include <Base/Tools.h>
#include <Base/Uuid.h>
#include <Base/Writer.h>

#include "BackupPolicy.h"

using namespace App;

namespace
{
// FoamCAD (BUG-240): the backup used to be made by renaming the project file
// away and then renaming the temporary file into its place. A process killed
// between the two renames left no project file at all. The backup is now a
// hard link to (or, where links are unsupported, a copy of) the project file,
// and the temporary file then replaces the project file in one rename, so the
// project file name always holds a complete document.
bool keepAsBackup(const Base::FileInfo& fi, const std::string& newName)
{
    namespace fs = std::filesystem;
    const fs::path source = Base::FileInfo::stringToPath(fi.filePath());
    const fs::path target = Base::FileInfo::stringToPath(newName);
    std::error_code ec;
    fs::create_hard_link(source, target, ec);
    if (!ec) {
        return true;
    }
    ec.clear();
    fs::copy_file(source, target, fs::copy_options::none, ec);
    return !ec;
}

void putInPlace(const std::string& sourcename, const std::string& targetname)
{
    std::error_code ec;
    std::filesystem::rename(Base::FileInfo::stringToPath(sourcename), Base::FileInfo::stringToPath(targetname), ec);
    if (ec) {
        throw App::saveFailure(targetname, ec, true);
    }
}
}  // namespace

Base::FileException App::saveFailure(const std::string& target, const std::error_code& why, bool replacing)
{
    enum class Reason
    {
        Full,
        Refused,
        Held,
        Kept,
        Gone,
        ReadOnly,
        Other
    } reason = Reason::Other;
    if (why == std::errc::no_space_on_device) {
        reason = Reason::Full;
    }
    else if (replacing && why == std::errc::operation_not_permitted) {
        reason = Reason::Kept;
    }
    else if (why == std::errc::permission_denied || why == std::errc::operation_not_permitted
             || why == std::errc::read_only_file_system) {
        // the folder took the new file, so it is the old one that cannot be replaced: a program has it open
        reason = replacing ? Reason::Held : Reason::Refused;
    }
    else if (why == std::errc::no_such_file_or_directory || why == std::errc::no_such_device
             || why == std::errc::io_error) {
        reason = Reason::Gone;
    }
#ifdef FC_OS_WIN32
    if (why.category() == std::system_category()) {  // what the standard library does not tell apart
        switch (why.value()) {
            case ERROR_HANDLE_DISK_FULL:
            case ERROR_DISK_FULL:
            case ERROR_DISK_QUOTA_EXCEEDED:
                reason = Reason::Full;
                break;
            case ERROR_SHARING_VIOLATION:
            case ERROR_LOCK_VIOLATION:
            case ERROR_USER_MAPPED_FILE:
                reason = Reason::Held;
                break;
            case ERROR_FILE_READ_ONLY:
                reason = Reason::ReadOnly;
                break;
            case ERROR_WRITE_PROTECT:
                reason = Reason::Refused;
                break;
            case ERROR_NOT_READY:
            case ERROR_DEV_NOT_EXIST:
            case ERROR_BAD_NETPATH:
            case ERROR_BAD_NET_NAME:
            case ERROR_NETNAME_DELETED:
            case ERROR_UNEXP_NET_ERR:
            case ERROR_NETWORK_UNREACHABLE:
            case ERROR_HOST_UNREACHABLE:
            case ERROR_DEVICE_NOT_CONNECTED:
            case ERROR_NO_SUCH_DEVICE:
                reason = Reason::Gone;
                break;
            default:
                break;
        }
    }
#endif
    QString text;
    switch (reason) {
        case Reason::Full:
            text = QCoreApplication::translate(
                "App::Document",
                "\"%1\" was not saved. The disk is full: free some space, or save to another drive"
            );
            break;
        case Reason::Refused:
            text = QCoreApplication::translate(
                "App::Document",
                "\"%1\" was not saved. You may not write in this folder: save to another one, or ask for permission"
            );
            break;
        case Reason::Held:
            text = QCoreApplication::translate(
                "App::Document",
                "\"%1\" was not saved. Another program holds it: close the file there, then save again"
            );
            break;
        case Reason::Kept:
            text = QCoreApplication::translate(
                "App::Document",
                "\"%1\" was not saved. You may not replace or delete files in the folder %2: save to another one, or ask for permission"
            );
            break;
        case Reason::Gone:
            text = QCoreApplication::translate(
                "App::Document",
                "\"%1\" was not saved. Its drive or folder cannot be reached: connect it again, or save to another one"
            );
            break;
        case Reason::ReadOnly:
            text = QCoreApplication::translate(
                "App::Document",
                "\"%1\" was not saved. The file is read-only: change that in its properties, or save under another name"
            );
            break;
        case Reason::Other:
            text = QCoreApplication::translate(
                "App::Document",
                "\"%1\" was not saved. It could not be written: try again, or save to another drive"
            );
            break;
    }
    const QString file = QString::fromStdString(target);
    text = reason == Reason::Kept ? text.arg(file, QString::fromStdString(Base::FileInfo(target).dirPath())) : text.arg(file);
    std::string message = text.toStdString();
    if (why) {
        // the system's own words stay in it: FileException::setPyException reads the errno from them (BUG-4520)
        const auto general = why.default_error_condition();
        message += " (";
        if (general.category() == std::generic_category()) {
            message += std::string(std::strerror(general.value())) + ", ";  // NOLINT(concurrency-mt-unsafe)
        }
        message += std::to_string(why.value()) + ")";
    }
    return Base::FileException(message);
}

std::string App::saveTemporary(const std::string& target, const std::string& privateDir)
{
    const std::string suffix = "." + Base::Uuid::createUuid().substr(0, 8);
    const std::string beside = target + suffix;
#ifdef FC_OS_WIN32
    constexpr DWORD shareAll = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;
    const auto mayDelete = [](const std::string& path) {
        HANDLE file = CreateFileW(Base::FileInfo::stringToPath(path).c_str(), DELETE, shareAll, nullptr, OPEN_EXISTING, 0, nullptr);
        if (file == INVALID_HANDLE_VALUE) {
            return GetLastError() != ERROR_ACCESS_DENIED;
        }
        CloseHandle(file);
        return true;
    };
    // whoever makes a file may delete it through the handle that made it, whatever the folder says: this one never stays.
    // Its name is not one of a temporary file, which others look for.
    std::string trial = beside;
    trial[target.size()] = '~';
    HANDLE probe = CreateFileW(Base::FileInfo::stringToPath(trial).c_str(),
                               GENERIC_WRITE | DELETE,
                               shareAll,
                               nullptr,
                               CREATE_NEW,
                               FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE,
                               nullptr);
    if (probe != INVALID_HANDLE_VALUE) {
        const bool may = mayDelete(trial) && mayDelete(target);
        CloseHandle(probe);
        if (!may) {
            return privateDir + "/Save" + suffix;
        }
    }
#endif
    return beside;
}

bool App::writeOver(const std::string& source, const std::string& target, bool backupWanted)
{
    const std::filesystem::path from = Base::FileInfo::stringToPath(source);
    const std::filesystem::path to = Base::FileInfo::stringToPath(target);
    if (from.parent_path() == to.parent_path()) {
        return false;
    }
#ifdef FC_OS_WIN32
    const bool there = Base::FileInfo(target).exists();
    // a transaction of the file system: a crash or a power cut before the commit leaves the old file whole
    HANDLE transaction = CreateTransaction(nullptr, nullptr, 0, 0, 0, 0, nullptr);
    // Over the network the same calls succeed without a transaction. So look first: a file made in a true one is not seen
    // from outside. It goes with its handle.
    const std::wstring probeName = to.wstring() + L"~" + from.extension().wstring().substr(1);
    HANDLE probe = CreateFileTransactedW(probeName.c_str(),
                                         GENERIC_WRITE | DELETE,
                                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                         nullptr,
                                         CREATE_NEW,
                                         FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE,
                                         nullptr,
                                         transaction,
                                         nullptr,
                                         nullptr);
    DWORD why = GetLastError();
    bool real = false;
    if (probe != INVALID_HANDLE_VALUE) {
        real = GetFileAttributesW(probeName.c_str()) == INVALID_FILE_ATTRIBUTES;
        why = ERROR_TRANSACTIONS_UNSUPPORTED_REMOTE;
        CloseHandle(probe);
    }
    bool done = false;
    if (real) {
        done = CopyFileTransactedW(from.c_str(), to.c_str(), nullptr, nullptr, nullptr, 0, transaction)
            && CommitTransaction(transaction);
        why = done ? ERROR_SUCCESS : GetLastError();
    }
    if (transaction != INVALID_HANDLE_VALUE) {
        CloseHandle(transaction);
    }
    // without an old file there is nothing a break could damage
    const bool unsupported = why == ERROR_INVALID_FUNCTION || why == ERROR_NOT_SUPPORTED || why == ERROR_ACCESS_DENIED
        || (why >= ERROR_INVALID_TRANSACTION && why <= ERROR_TRANSACTIONS_NOT_FROZEN);
    if (unsupported && !there) {
        done = CopyFileW(from.c_str(), to.c_str(), TRUE) != 0;
        why = done ? ERROR_SUCCESS : GetLastError();
    }
    Base::FileInfo(source).deleteFile();
    if (!done) {
        throw saveFailure(target,
                          unsupported && there ? std::make_error_code(std::errc::operation_not_permitted)
                                               : std::error_code(static_cast<int>(why), std::system_category()),
                          there);
    }
    if (there && backupWanted) {
        Base::Console().warning("No backup made: files in this folder cannot be deleted\n");
    }
#endif
    return true;
}

void BackupPolicy::setPolicy(const Policy p)
{
    policy = p;
}
void BackupPolicy::setNumberOfFiles(const int count)
{
    numberOfFiles = count;
}
void BackupPolicy::useBackupExtension(const bool on)
{
    useFCBakExtension = on;
}
void BackupPolicy::setDateFormat(const std::string& fmt)
{
    saveBackupDateFormat = fmt;
}
void BackupPolicy::apply(const std::string& sourcename, const std::string& targetname)
{
    switch (policy) {
        case Standard:
            applyStandard(sourcename, targetname);
            break;
        case TimeStamp:
            applyTimeStamp(sourcename, targetname);
            break;
    }
}

void BackupPolicy::applyStandard(const std::string& sourcename, const std::string& targetname) const
{
    // if saving the project data succeeded rename to the actual file name
    if (Base::FileInfo fi(targetname); fi.exists()) {
        if (numberOfFiles > 0) {
            int nSuff = 0;
            std::string fn = fi.fileName();
            Base::FileInfo di(fi.dirPath());
            std::vector<Base::FileInfo> backup;
            std::vector<Base::FileInfo> files = di.getDirectoryContent();
            for (const Base::FileInfo& it : files) {
                if (std::string file = it.fileName(); file.substr(0, fn.length()) == fn) {
                    // starts with the same file name
                    std::string suf(file.substr(fn.length()));
                    if (!suf.empty()) {
                        std::string::size_type nPos = suf.find_first_not_of("0123456789");
                        if (nPos == std::string::npos) {
                            // store all backup files
                            backup.push_back(it);
                            nSuff =
                                std::max<int>(nSuff, static_cast<int>(std::atol(suf.c_str())));
                        }
                    }
                }
            }

            if (!backup.empty() && static_cast<int>(backup.size()) >= numberOfFiles) {
                // delete the oldest backup file we found
                Base::FileInfo del = backup.front();
                for (const Base::FileInfo& it : backup) {
                    if (it.lastModified() < del.lastModified()) {
                        del = it;
                    }
                }

                del.deleteFile();
                fn = del.filePath();
            }
            else {
                // create a new backup file
                std::stringstream str;
                str << fi.filePath() << (nSuff + 1);
                fn = str.str();
            }

            if (!keepAsBackup(fi, fn)) {
                Base::Console().warning("No backup made: cannot rename project file to backup "
                                        "file; saving without a backup\n");
            }
        }
        // FoamCAD (BUG-240): no backup wanted -- the rename below replaces the
        // project file, so it is never deleted first.
    }

    putInPlace(sourcename, targetname);
}

void BackupPolicy::applyTimeStamp(const std::string& sourcename, const std::string& targetname)
{
    Base::FileInfo fi(targetname);

    std::string fn = sourcename;
    std::string ext = fi.extension();
    std::string bn;   // full path with no extension but with "."
    std::string pbn;  // base name of the project + "."
    if (!ext.empty()) {
        bn = fi.filePath().substr(0, fi.filePath().length() - ext.length());
        pbn = fi.fileName().substr(0, fi.fileName().length() - ext.length());
    }
    else {
        bn = fi.filePath() + ".";
        pbn = fi.fileName() + ".";
    }

    bool backupManagementError = false;  // Note error and report at the end
    if (fi.exists()) {
        if (numberOfFiles > 0) {
            // replace . by - in format to avoid . between base name and extension
            boost::replace_all(saveBackupDateFormat, ".", "-");
            {
                // Remove all extra backups
                std::string filename = fi.fileName();
                Base::FileInfo di(fi.dirPath());
                std::vector<Base::FileInfo> backup;
                std::vector<Base::FileInfo> files = di.getDirectoryContent();
                for (const Base::FileInfo& it : files) {
                    if (it.isFile()) {
                        std::string file = it.fileName();
                        std::string fext = it.extension();
                        std::string fextUp = fext;
                        std::transform(fextUp.begin(),
                                       fextUp.end(),
                                       fextUp.begin(),
                                       static_cast<int (*)(int)>(toupper));
                        std::string fileUp = file;
                        std::transform(fileUp.begin(),
                                       fileUp.end(),
                                       fileUp.begin(),
                                       static_cast<int (*)(int)>(toupper));
                        const std::string newBakSuffix = ".FOAMCAD.BAK";
                        const bool isNewBak =
                            fileUp.length() > newBakSuffix.length()
                            && fileUp.compare(fileUp.length() - newBakSuffix.length(),
                                              newBakSuffix.length(),
                                              newBakSuffix)
                                == 0;
                        // re-enforcing identification of the backup file


                        // old case : the name starts with the full name of the project and
                        // follows with numbers
                        if ((startsWith(file, filename) && (file.length() > filename.length())
                             && checkDigits(file.substr(filename.length())))
                            ||
                            // .foamcad.bak case : The name starts with the base name of the
                            // project + "." + complement with no "." + ".foamcad.bak"
                            (isNewBak && startsWith(file, pbn)
                             && (checkValidComplement(file, pbn, "foamcad.bak")))
                            ||
                            // old .FCBak case, still recognised so existing backups are managed
                            ((fextUp == "FCBAK") && startsWith(file, pbn)
                             && (checkValidComplement(file, pbn, fext)))) {
                            backup.push_back(it);
                        }
                    }
                }

                if (!backup.empty() && static_cast<int>(backup.size()) >= numberOfFiles) {
                    std::sort(backup.begin(), backup.end(), fileComparisonByDate);
                    // delete the oldest backup file we found
                    // Base::FileInfo del = backup.front();
                    int nb = 0;
                    for (Base::FileInfo& it : backup) {
                        nb++;
                        if (nb >= numberOfFiles) {
                            try {
                                if (!it.deleteFile()) {
                                    backupManagementError = true;
                                    Base::Console().warning("Cannot remove backup file : %s\n",
                                                            it.fileName().c_str());
                                }
                            }
                            catch (...) {
                                backupManagementError = true;
                                Base::Console().warning("Cannot remove backup file : %s\n",
                                                        it.fileName().c_str());
                            }
                        }
                    }
                }
            }  // end remove backup

            // create a new backup file
            {
                int ext2 = 1;
                if (useFCBakExtension) {
                    std::stringstream str;
                    Base::TimeInfo ti = fi.lastModified();
                    time_t s = ti.getTime_t();
                    std::tm local_tm {};
#if defined(_WIN32)
                    localtime_s(&local_tm, &s);  // Windows
#else
                    localtime_r(&s, &local_tm);  // POSIX
#endif
                    constexpr size_t bufferLength = 128;
                    std::array<char, bufferLength> buffer {};
                    if (size_t bytes = std::strftime(buffer.data(),
                                                     bufferLength,
                                                     saveBackupDateFormat.c_str(),
                                                     &local_tm);
                        bytes == 0) {
                        // An error here is typically that we over-ran the maximum buffer length (
                        // which should be a *very* unusual condition).
                        Base::Console().error("Failed to create valid backup file name from format string:\n");
                        Base::Console().error(saveBackupDateFormat.c_str());
                        const auto knownGoodFormat {"%Y-%m-%d_%H-%M-%S"};
                        std::strftime(buffer.data(), bufferLength, knownGoodFormat, &local_tm);
                    }
                    str << bn << buffer.data();

                    fn = str.str();
                    bool done = false;

                    if ((fn.empty()) || (fn[fn.length() - 1] == ' ')
                        || (fn[fn.length() - 1] == '-')) {
                        if (fn[fn.length() - 1] == ' ') {
                            fn = fn.substr(0, fn.length() - 1);
                        }
                    }
                    else {
                        if (!renameFileNoErase(fi, fn + ".foamcad.bak")) {
                            fn = fn + "-";
                        }
                        else {
                            done = true;
                        }
                    }

                    if (!done) {
                        while (ext2 < numberOfFiles + 10) {
                            if (renameFileNoErase(fi, fn + std::to_string(ext2) + ".foamcad.bak")) {
                                break;
                            }
                            ext2++;
                        }
                    }
                }
                else {
                    // changed but simpler and solves also the delay sometimes introduced by
                    // google drive
                    while (ext2 < numberOfFiles + 10) {
                        // linux just replace the file if exists, and then the existence is to
                        // be tested before rename
                        if (renameFileNoErase(fi, fi.filePath() + std::to_string(ext2))) {
                            break;
                        }
                        ext2++;
                    }
                }

                if (ext2 >= numberOfFiles + 10) {
                    // FoamCAD (BUG-248): the save continues below; only the backup is missing
                    Base::Console().warning(
                        "No backup made: cannot rename project file to backup file; saving "
                        "without a backup\n");
                    // throw Base::FileException("File not saved: Cannot rename project file to
                    // backup file", fi);
                }
            }
        }
        // FoamCAD (BUG-240): with no backup wanted the project file is not
        // deleted first; the rename below replaces it.
    }

    putInPlace(sourcename, targetname);

    if (backupManagementError) {
        throw Base::FileException(
            "Warning: Save complete, but error while managing backup history.",
            fi);
    }
}

bool BackupPolicy::fileComparisonByDate(const Base::FileInfo& i, const Base::FileInfo& j)
{
    return (i.lastModified() > j.lastModified());
}

bool BackupPolicy::startsWith(const std::string& st1, const std::string& st2) const
{
    return st1.substr(0, st2.length()) == st2;
}

bool BackupPolicy::checkValidString(const std::string& cmpl, const boost::regex& e) const
{
    boost::smatch what;
    const bool res = boost::regex_search(cmpl, what, e);
    return res;
}

bool BackupPolicy::checkValidComplement(const std::string& file,
                          const std::string& pbn,
                          const std::string& ext) const
{
    const std::string cmpl =
        file.substr(pbn.length(), file.length() - pbn.length() - ext.length() - 1);
    const boost::regex e(R"(^[^.]*$)");
    return checkValidString(cmpl, e);
}

bool BackupPolicy::checkDigits(const std::string& cmpl) const
{
    const boost::regex e(R"(^[0-9]*$)");
    return checkValidString(cmpl, e);
}

bool BackupPolicy::renameFileNoErase(Base::FileInfo fi, const std::string& newName)
{
    // linux just replaces the file if it exists, so the existence is to be tested before rename
    const Base::FileInfo nf(newName);
    if (!nf.exists()) {
        return keepAsBackup(fi, newName);  // FoamCAD (BUG-240): not a rename
    }
    return false;
}
