// SPDX-License-Identifier: LGPL-2.1-or-later
/****************************************************************************
 *                                                                          *
 *   Copyright (c) 2024 The FreeCAD Project Association AISBL               *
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

#include <boost/algorithm/string/predicate.hpp>
#include <QByteArray>
#include <QFileInfo>
#include <QProcess>
#include <QTimeZone>
#include <QThreadPool>
#include <QUrl>


#include "DisplayedFilesModel.h"


#include "FileUtilities.h"
#include "ThumbnailSource.h"
#include <App/Application.h>
#include <App/ProjectFile.h>
#include <Base/FileInfo.h>
#include <Base/TimeInfo.h>
#include <Base/Stream.h>


using namespace Start;


/// Load the thumbnail image data (if any) that is stored in a document file.
/// \returns The image bytes, or an empty QByteArray (if no thumbnail was stored)
QByteArray loadDocumentThumbnail(const QString& pathToDocumentFile)
{
    // FoamCAD (BUG-3301): a cached thumbnail newer than the document is read without opening the
    // project (a zip open plus a Document.xml parse per file); the project is opened only to
    // refresh a missing or stale cache.
    try {
        const QString pathToCachedThumbnail = getPathToCachedThumbnail(pathToDocumentFile);
        if (useCachedThumbnail(pathToCachedThumbnail, pathToDocumentFile)) {
            if (QFile inputFile(pathToCachedThumbnail); inputFile.open(QIODevice::OpenModeFlag::ReadOnly)) {
                return inputFile.readAll();
            }
        }
    }
    catch (...) {
        // fall through to the full read below, which reports a failure
    }
    // FoamCAD (hang-64904, 2026-11-27): the thumbnail is read from the archive alone; parsing Document.xml first
    // (6 MB in an example) only checked that the file opens, which the archive read below reports itself.
    {
        App::ProjectFile proj(pathToDocumentFile.toStdString());
        try {
            const QString pathToCachedThumbnail = getPathToCachedThumbnail(pathToDocumentFile);
            if (!useCachedThumbnail(pathToCachedThumbnail, pathToDocumentFile)) {
                static const QString pathToThumbnail = defaultThumbnailPath;
                if (proj.containsFile(pathToThumbnail.toStdString())) {
                    createThumbnailsDir();
                    const Base::FileInfo fi(pathToCachedThumbnail.toStdString());
                    Base::ofstream stream(fi, std::ios::out | std::ios::binary);
                    proj.readInputFileDirect(pathToThumbnail.toStdString(), stream);
                    stream.close();
                }
            }

            if (auto inputFile = QFile(pathToCachedThumbnail); inputFile.exists()) {
                inputFile.open(QIODevice::OpenModeFlag::ReadOnly);
                return inputFile.readAll();
            }
        }
        catch (...) {
            Base::Console().log("Failed to load thumbnail for %s\n", pathToDocumentFile.toStdString());
        }
    }
    return {};
}

FileStats getFileInfo(const std::string& path)
{
    // FoamCAD (hang-64904, 2026-11-27): a project's statistics no longer parse its Document.xml. The Start page
    // built its Examples cards on the GUI thread by parsing every example's whole Document.xml (ArchDetail 6.3 MB,
    // BIMExample 5.8 MB) for author, company, licence and comment, which no card shows; the GUI thread stalled
    // past the 5 s hang dump at launch. A project now gets the file's own modification time like any other file.
    FileStats result;
    const Base::FileInfo file(path);
    result.insert(
        std::make_pair(DisplayedFilesModelRoles::modifiedTime, getLastModifiedAsString(file))
    );
    result.insert(std::make_pair(DisplayedFilesModelRoles::path, path));
    result.insert(std::make_pair(DisplayedFilesModelRoles::size, humanReadableSize(file.size())));
    result.insert(std::make_pair(DisplayedFilesModelRoles::baseName, file.fileName()));
    return result;
}

bool foamcadCanOpen(const QString& extension)
{
    std::string ext = extension.toStdString();
    auto importTypes = App::GetApplication().getImportTypes();
    return std::ranges::find_if(
               importTypes,
               [&ext](const auto& item) { return boost::iequals(item, ext); }
           )
        != importTypes.end();
}

DisplayedFilesModel::DisplayedFilesModel(QObject* parent)
    : QAbstractListModel(parent)
{}


int DisplayedFilesModel::rowCount(const QModelIndex& parent) const
{
    Q_UNUSED(parent);
    return static_cast<int>(_fileInfoCache.size());
}

QVariant DisplayedFilesModel::data(const QModelIndex& index, int role) const
{
    const int row = index.row();
    if (row < 0 || row >= static_cast<int>(_fileInfoCache.size())) {
        return {};
    }
    const auto mapEntry = _fileInfoCache.at(row);
    switch (const auto roleAsType = static_cast<DisplayedFilesModelRoles>(role)) {
        case DisplayedFilesModelRoles::author:  // NOLINT(bugprone-branch-clone)
            [[fallthrough]];
        case DisplayedFilesModelRoles::baseName:
            [[fallthrough]];
        case DisplayedFilesModelRoles::company:
            [[fallthrough]];
        case DisplayedFilesModelRoles::creationTime:
            [[fallthrough]];
        case DisplayedFilesModelRoles::description:
            [[fallthrough]];
        case DisplayedFilesModelRoles::license:
            [[fallthrough]];
        case DisplayedFilesModelRoles::modifiedTime:
            [[fallthrough]];
        case DisplayedFilesModelRoles::path:
            [[fallthrough]];
        case DisplayedFilesModelRoles::size:
            if (mapEntry.contains(roleAsType)) {
                return QString::fromStdString(mapEntry.at(roleAsType));
            }
            break;
        case DisplayedFilesModelRoles::image: {
            if (const auto path = QString::fromStdString(mapEntry.at(DisplayedFilesModelRoles::path));
                _imageCache.contains(path)) {
                return _imageCache[path];
            }
            break;
        }
        default:
            break;
    }
    switch (role) {
        case Qt::ItemDataRole::ToolTipRole:
            return QString::fromStdString(mapEntry.at(DisplayedFilesModelRoles::path));
        default:
            // No other role gets handled
            break;
    }
    return {};
}

void DisplayedFilesModel::addFile(const QString& filePath)
{
    const QFileInfo qfi(filePath);
    if (!qfi.isReadable()) {
        return;
    }

    if (!foamcadCanOpen(qfi.suffix())) {
        return;
    }

    // FoamCAD (BUG-3301): every reload (each change of the recent-files list) used to read each file
    // again: Document.xml for the statistics, then the project again for the thumbnail. A file whose
    // size and modification time are unchanged keeps its statistics and its thumbnail (_imageCache,
    // never cleared) from the last read; a file saved again is read again.
    const auto stamp = std::make_pair(qfi.size(), qfi.lastModified().toMSecsSinceEpoch());
    if (auto it = _statsCache.constFind(filePath); it != _statsCache.cend() && it->first == stamp) {
        _fileInfoCache.emplace_back(it->second);
        return;
    }
    auto stats = getFileInfo(filePath.toStdString());
    _statsCache.insert(filePath, std::make_pair(stamp, stats));
    _fileInfoCache.emplace_back(std::move(stats));
    const auto lowercaseExtension = qfi.suffix().toLower();
    const QStringList ignoredExtensions {
        QLatin1String("foammacro"),
        QLatin1String("fcmacro"),
        QLatin1String("py"),
        QLatin1String("pyi"),
        QLatin1String("csv"),
        QLatin1String("txt")
    };
    if (lowercaseExtension == QLatin1String("foamcad")
        || lowercaseExtension == QLatin1String("fcstd")) {
        if (const auto thumbnail = loadDocumentThumbnail(filePath); !thumbnail.isEmpty()) {
            _imageCache.insert(filePath, thumbnail);
        }
    }
    else if (ignoredExtensions.contains(lowercaseExtension)) {
        // Don't try to generate a thumbnail for things like this: FoamCAD can read them, but
        // there's not much point in showing anything besides a generic icon
    }
    else {
        const auto runner = new ThumbnailSource(filePath);
        connect(
            runner->signals(),
            &ThumbnailSourceSignals::thumbnailAvailable,
            this,
            &DisplayedFilesModel::processNewThumbnail
        );
        QThreadPool::globalInstance()->start(runner);
    }
}

void DisplayedFilesModel::clear()
{
    _fileInfoCache.clear();
}

QHash<int, QByteArray> DisplayedFilesModel::roleNames() const
{
    static QHash<int, QByteArray> nameMap {
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::author), "author"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::baseName), "baseName"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::company), "company"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::creationTime), "creationTime"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::description), "description"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::image), "image"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::license), "license"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::modifiedTime), "modifiedTime"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::path), "path"),
        std::make_pair(static_cast<int>(DisplayedFilesModelRoles::size), "size"),
    };
    return nameMap;
}

void DisplayedFilesModel::processNewThumbnail(const QString& file, const QByteArray& thumbnail)
{
    if (!thumbnail.isEmpty()) {
        _imageCache.insert(file, thumbnail);

        // Figure out the index of this file...
        auto it = std::ranges::find_if(_fileInfoCache, [file](const FileStats& row) {
            auto pathIt = row.find(DisplayedFilesModelRoles::path);
            return pathIt != row.end() && pathIt->second == file.toStdString();
        });
        if (it != _fileInfoCache.end()) {
            std::size_t index = std::distance(_fileInfoCache.begin(), it);
            QModelIndex qmi = createIndex(index, 0);
            Q_EMIT(dataChanged(qmi, qmi, {static_cast<int>(DisplayedFilesModelRoles::image)}));
        }
        else {
            Base::Console().log("Unrecognized path %s\n", file.toStdString());
        }
    }
}
