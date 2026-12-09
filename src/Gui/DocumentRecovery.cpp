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

// Implement FileWriter which puts files into a directory
// write a property to file only when it has been modified
// implement xml meta file


#include <boost/interprocess/sync/file_lock.hpp>
#include <QApplication>
#include <QCloseEvent>
#include <QDateTime>
#include <QDebug>
#include <QDir>
#include <QDomDocument>
#include <QFileInfo>
#include <QHeaderView>
#include <QList>
#include <QMap>
#include <QMenu>
#include <QMessageBox>
#include <QSet>
#include <QTextStream>
#include <QTreeWidgetItem>
#include <QXmlStreamReader>
#include <QVector>
#include <memory>
#include <sstream>

#include <FCConfig.h>

#include <App/Application.h>
#include <App/Document.h>
#include <App/ProjectFile.h>
#include <Base/Exception.h>
#include <Base/FileInfo.h>
#include <Gui/Application.h>
#include <Gui/Command.h>
#include <Gui/Dialogs/DlgCheckableMessageBox.h>
#include <Gui/Document.h>
#include <Gui/MainWindow.h>

#include "DocumentRecovery.h"
#include "ui_DocumentRecovery.h"
#include "WaitCursor.h"


FC_LOG_LEVEL_INIT("Gui", true, true)

using namespace Gui;
using namespace Gui::Dialog;
namespace sp = std::placeholders;

// taken from the script doctools.py
std::string DocumentRecovery::doctools
    = "import os,sys,string\n"
      "from defusedxml import sax as defused_sax\n"
      "from xml.sax.handler import ContentHandler\n"
      "import zipfile\n"
      "\n"
      "# SAX handler to parse the Document.xml\n"
      "class DocumentHandler(ContentHandler):\n"
      "	def __init__(self, dirname):\n"
      "		self.files = []\n"
      "		self.dirname = dirname\n"
      "\n"
      "	def startElement(self, name, attributes):\n"
      "		if name == 'XLink':\n"
      "			return\n"
      "		item=attributes.get(\"file\")\n"
      "		if item:\n"
      "			self.files.append(os.path.join(self.dirname,str(item)))\n"
      "\n"
      "	def characters(self, data):\n"
      "		return\n"
      "\n"
      "	def endElement(self, name):\n"
      "		return\n"
      "\n"
      "def extractDocument(filename, outpath):\n"
      "	zfile=zipfile.ZipFile(filename)\n"
      "	files=zfile.namelist()\n"
      "\n"
      "	for i in files:\n"
      "		data=zfile.read(i)\n"
      "		dirs=i.split(\"/\")\n"
      "		if len(dirs) > 1:\n"
      "			dirs.pop()\n"
      "			curpath=outpath\n"
      "			for j in dirs:\n"
      "				curpath=curpath+\"/\"+j\n"
      "				os.mkdir(curpath)\n"
      "		output=open(outpath+\"/\"+i,'wb')\n"
      "		output.write(data)\n"
      "		output.close()\n"
      "\n"
      "def createDocument(filename, outpath):\n"
      "	files=getFilesList(filename)\n"
      "	dirname=os.path.dirname(filename)\n"
      "	guixml=os.path.join(dirname,\"GuiDocument.xml\")\n"
      "	if os.path.exists(guixml):\n"
      "		files.extend(getFilesList(guixml))\n"
      "	compress=zipfile.ZipFile(outpath,'w',zipfile.ZIP_DEFLATED)\n"
      "	for i in files:\n"
      "		dirs=os.path.split(i)\n"
      "		#print i, dirs[-1]\n"
      "		compress.write(i,dirs[-1],zipfile.ZIP_DEFLATED)\n"
      "	compress.close()\n"
      "\n"
      "def getFilesList(filename):\n"
      "	dirname=os.path.dirname(filename)\n"
      "	handler=DocumentHandler(dirname)\n"
      "	parser=defused_sax.make_parser()\n"
      "	parser.setContentHandler(handler)\n"
      "	parser.parse(filename)\n"
      "\n"
      "	files=[]\n"
      "	files.append(filename)\n"
      "	files.extend(iter(handler.files))\n"
      "	return files\n";


namespace Gui
{
namespace Dialog
{
class DocumentRecoveryPrivate
{
public:
    using XmlConfig = QMap<QString, QString>;

    enum Status
    {
        Unknown = 0,   /*!< The file is not available */
        Created = 1,   /*!< The file was created but not processed so far*/
        Overage = 2,   /*!< The recovery file is older than the actual project file */
        Corrupted = 3, /*!< The original file is corrupted */
        Success = 4,   /*!< The file could be recovered */
        Failure = 5    /*!< The file could not be recovered */
    };
    struct Info
    {
        QString projectFile;
        QString xmlFile;
        QString label;
        QString fileName;
        QString tooltip;
        Status status = Unknown;
        bool deferred = false;  // BUG-3611: the user chose "Later" for this entry
    };
    Ui_DocumentRecovery ui;
    bool recovered;
    QList<Info> recoveryInfo;

    Info getRecoveryInfo(const QFileInfo&) const;
    bool isValidProject(const QFileInfo&) const;
    void writeRecoveryInfo(const Info&) const;
    XmlConfig readXmlFile(const QString& fn) const;
};

}  // namespace Dialog
}  // namespace Gui

DocumentRecovery::DocumentRecovery(const QList<QFileInfo>& dirs, QWidget* parent)
    : QDialog(parent)
    , d_ptr(new DocumentRecoveryPrivate())
{
    d_ptr->ui.setupUi(this);
    connect(d_ptr->ui.buttonCleanup, &QPushButton::clicked, this, &DocumentRecovery::onButtonCleanupClicked);
    d_ptr->ui.buttonBox->button(QDialogButtonBox::Ok)->setText(tr("Start Recovery"));
    // BUG-3970: a stray Enter must not restore every listed document; Enter and Esc both cancel.
    d_ptr->ui.buttonBox->button(QDialogButtonBox::Ok)->setAutoDefault(false);
    d_ptr->ui.buttonBox->button(QDialogButtonBox::Ok)->setDefault(false);
    d_ptr->ui.buttonBox->button(QDialogButtonBox::Cancel)->setDefault(true);
    // BUG-3611 (owner decision 2026-11-30): Cancel is "Later": the entries are kept and not offered
    // modally again; the "Recovery available" status button reopens this dialog.
    d_ptr->ui.buttonBox->button(QDialogButtonBox::Cancel)->setText(tr("Later"));
    d_ptr->ui.buttonBox->button(QDialogButtonBox::Cancel)->setToolTip(
        tr("Keep these documents for later. They stay available from \"Recovery available\" in the status bar.")
    );
    d_ptr->ui.treeWidget->header()->setSectionResizeMode(QHeaderView::Stretch);

    d_ptr->recovered = false;

    for (QList<QFileInfo>::const_iterator it = dirs.begin(); it != dirs.end(); ++it) {
        DocumentRecoveryPrivate::Info info = d_ptr->getRecoveryInfo(*it);

        if (info.status == DocumentRecoveryPrivate::Created
            || info.status == DocumentRecoveryPrivate::Corrupted) {
            d_ptr->recoveryInfo << info;

            auto item = new QTreeWidgetItem(d_ptr->ui.treeWidget);
            item->setText(0, info.label);
            item->setToolTip(0, info.tooltip);
            if (info.status == DocumentRecoveryPrivate::Corrupted) {
                item->setText(1, tr("Original file corrupted"));
                item->setForeground(1, QColor(170, 0, 0));  // TODO: Don't hardcode colors
            }
            else {
                item->setText(1, tr("Not yet recovered"));
            }
            item->setToolTip(1, info.projectFile);
            d_ptr->ui.treeWidget->addTopLevelItem(item);
        }
    }

    this->adjustSize();
}

DocumentRecovery::~DocumentRecovery() = default;

bool DocumentRecovery::foundDocuments() const
{
    Q_D(const DocumentRecovery);
    return (!d->recoveryInfo.isEmpty());
}

bool DocumentRecovery::foundNewDocuments() const
{
    Q_D(const DocumentRecovery);
    for (const auto& info : d->recoveryInfo) {
        if (!info.deferred) {
            return true;
        }
    }
    return false;
}

void DocumentRecovery::reject()
{
    Q_D(DocumentRecovery);
    // BUG-3611: "Later" keeps every listed entry and marks it deferred, so the next start does not
    // open this dialog for it again (a new crash still does, for its own entry).
    if (!d->recovered) {
        for (auto& info : d->recoveryInfo) {
            if (!info.deferred) {
                info.deferred = true;
                d->writeRecoveryInfo(info);
            }
        }
    }
    QDialog::reject();
}

QString DocumentRecovery::createProjectFile(const QString& documentXml)
{
    QString source = documentXml;
    QFileInfo fi(source);
    QString dest = fi.dir().absoluteFilePath(QStringLiteral("fc_recovery_file.foamcad"));

    std::stringstream str;
    str << doctools << "\n";
    str << "createDocument(\"" << (const char*)source.toUtf8() << "\", \""
        << (const char*)dest.toUtf8() << "\")";
    Gui::Command::runCommand(Gui::Command::App, str.str().c_str());

    return dest;
}

void DocumentRecovery::closeEvent(QCloseEvent* e)
{
    // Do not disable the X button in the title bar
    // #0004281: Close Document Recovery
    reject();  // BUG-3611: the title bar X is "Later" too
    e->accept();
}

void DocumentRecovery::accept()
{
    Q_D(DocumentRecovery);

    if (!d->recovered) {

        WaitCursor wc;
        int index = 0;
        std::vector<int> indices;
        std::vector<std::string> filenames, paths, labels, errs;
        for (auto& info : d->recoveryInfo) {
            QString errorInfo;
            QTreeWidgetItem* item = d_ptr->ui.treeWidget->topLevelItem(index);

            try {
                QString file = info.projectFile;
                QFileInfo fi(file);
                if (fi.fileName() == QLatin1String("Document.xml")) {
                    file = createProjectFile(info.projectFile);
                }

                paths.emplace_back(file.toUtf8().constData());
                filenames.emplace_back(info.fileName.toUtf8().constData());
                labels.emplace_back(info.label.toUtf8().constData());
                indices.push_back(index);
                ++index;
            }
            catch (const std::exception& e) {
                errorInfo = QString::fromLatin1(e.what());
            }
            catch (const Base::Exception& e) {
                errorInfo = QString::fromLatin1(e.what());
            }
            catch (...) {
                errorInfo = tr("Unknown problem occurred");
            }

            if (!errorInfo.isEmpty()) {
                info.status = DocumentRecoveryPrivate::Failure;
                if (item) {
                    item->setText(1, tr("Failed to recover"));
                    item->setToolTip(1, errorInfo);
                    item->setForeground(1, QColor(170, 0, 0));
                }
                d->writeRecoveryInfo(info);
            }
        }

        auto docs = App::GetApplication().openDocuments(filenames, &paths, &labels, &errs);

        for (size_t i = 0; i < docs.size(); ++i) {
            auto& info = d->recoveryInfo[indices[i]];
            QTreeWidgetItem* item = d_ptr->ui.treeWidget->topLevelItem(indices[i]);
            if (!docs[i] || !errs[i].empty()) {
                if (docs[i]) {
                    App::GetApplication().closeDocument(docs[i]->getName());
                }
                info.status = DocumentRecoveryPrivate::Failure;

                if (item) {
                    item->setText(1, tr("Failed to recover"));
                    item->setToolTip(1, QString::fromUtf8(errs[i].c_str()));
                    item->setForeground(1, QColor(170, 0, 0));
                }
                // write back current status
                d->writeRecoveryInfo(info);
            }
            else {
                auto gdoc = Application::Instance->getDocument(docs[i]);
                if (gdoc) {
                    gdoc->setModified(true);
                }

                info.status = DocumentRecoveryPrivate::Success;
                if (item) {
                    item->setText(1, tr("Successfully recovered"));
                    item->setForeground(1, QColor(0, 170, 0));
                }

                // BUG-3611: the meta file moves to the recovered document's folder; drop the
                // "Later" mark so a crash before its next autosave is offered again
                if (info.deferred) {
                    info.deferred = false;
                    d->writeRecoveryInfo(info);
                }

                QDir transDir(QString::fromUtf8(docs[i]->TransientDir.getValue()));

                QFileInfo xfi(info.xmlFile);
                QFileInfo fi(info.projectFile);
                bool res = false;

                if (fi.fileName() == QLatin1String("fc_recovery_file.foamcad")
                    || fi.fileName() == QLatin1String("fc_recovery_file.fcstd")) {
                    transDir.remove(fi.fileName());
                    res = transDir.rename(fi.absoluteFilePath(), fi.fileName());
                }
                else {
                    transDir.rmdir(fi.dir().dirName());
                    res = transDir.rename(fi.absolutePath(), fi.dir().dirName());
                }

                if (res) {
                    transDir.remove(xfi.fileName());
                    res = transDir.rename(xfi.absoluteFilePath(), xfi.fileName());
                }

                if (!res) {
                    FC_WARN(
                        "Failed to move recovery file of document '" << docs[i]->Label.getValue() << "'"
                    );
                }
                else {
                    DocumentRecoveryCleaner().clearDirectory(QFileInfo(xfi.absolutePath()));
                    QDir().rmdir(xfi.absolutePath());
                }

                // DO NOT write success into recovery info, in case the program
                // crash again before the user save the just recovered file.
            }
        }

        d->ui.buttonBox->button(QDialogButtonBox::Ok)->setText(tr("&Finish"));
        d->ui.buttonBox->button(QDialogButtonBox::Cancel)->setEnabled(false);
        d->recovered = true;
    }
    else {
        QDialog::accept();
    }
}

void DocumentRecoveryPrivate::writeRecoveryInfo(const DocumentRecoveryPrivate::Info& info) const
{
    // Write recovery meta file
    QFile file(info.xmlFile);
    if (file.open(QFile::WriteOnly)) {
        QTextStream str(&file);
#if QT_VERSION < QT_VERSION_CHECK(6, 0, 0)
        str.setCodec("UTF-8");
#endif
        str << "<?xml version='1.0' encoding='utf-8'?>\n"
            << "<AutoRecovery SchemaVersion=\"1\">\n";
        switch (info.status) {
            case Created:
                str << "  <Status>Created</Status>\n";
                break;
            case Overage:
                str << "  <Status>Deprecated</Status>\n";
                break;
            case Corrupted:
                str << "  <Status>Corrupted</Status>\n";
                break;
            case Success:
                str << "  <Status>Success</Status>\n";
                break;
            case Failure:
                str << "  <Status>Failure</Status>\n";
                break;
            default:
                str << "  <Status>Unknown</Status>\n";
                break;
        }
        str << "  <Label>" << info.label << "</Label>\n";
        str << "  <FileName>" << info.fileName << "</FileName>\n";
        if (info.deferred) {
            str << "  <Deferred>1</Deferred>\n";
        }
        str << "</AutoRecovery>\n";
        file.close();
    }
}


DocumentRecoveryPrivate::Info DocumentRecoveryPrivate::getRecoveryInfo(const QFileInfo& fi) const
{
    DocumentRecoveryPrivate::Info info;
    info.status = DocumentRecoveryPrivate::Unknown;
    info.label = qApp->translate("StdCmdNew", "Unnamed");

    QString file;
    QDir doc_dir(fi.absoluteFilePath());
    QDir rec_dir(doc_dir.absoluteFilePath(QLatin1String("fc_recovery_files")));

    // compressed recovery file
    if (doc_dir.exists(QLatin1String("fc_recovery_file.foamcad"))) {
        file = doc_dir.absoluteFilePath(QLatin1String("fc_recovery_file.foamcad"));
    }
    else if (doc_dir.exists(QLatin1String("fc_recovery_file.fcstd"))) {
        file = doc_dir.absoluteFilePath(QLatin1String("fc_recovery_file.fcstd"));
    }
    // separate files for recovery
    else if (rec_dir.exists(QLatin1String("Document.xml"))) {
        file = rec_dir.absoluteFilePath(QLatin1String("Document.xml"));
    }

    info.status = DocumentRecoveryPrivate::Created;
    info.projectFile = file;
    info.tooltip = fi.fileName();

    // when the Xml meta exists get some relevant information
    info.xmlFile = doc_dir.absoluteFilePath(QLatin1String("fc_recovery_file.xml"));
    if (doc_dir.exists(QLatin1String("fc_recovery_file.xml"))) {
        XmlConfig cfg = readXmlFile(info.xmlFile);

        if (cfg.contains(QStringLiteral("Label"))) {
            info.label = cfg[QStringLiteral("Label")];
        }

        if (cfg.contains(QStringLiteral("FileName"))) {
            info.fileName = cfg[QStringLiteral("FileName")];
        }

        info.deferred = cfg.value(QStringLiteral("Deferred")) == QLatin1String("1");

        if (cfg.contains(QStringLiteral("Status"))) {
            QString status = cfg[QStringLiteral("Status")];
            // BUG-4289: a stored "Corrupted" is not trusted: isValidProject() checked a bare file name
            // against the working directory and wrote it for intact files; it is checked again below.
            if (status == QLatin1String("Deprecated")) {
                info.status = DocumentRecoveryPrivate::Overage;
            }
            else if (status == QLatin1String("Success")) {
                info.status = DocumentRecoveryPrivate::Success;
            }
            else if (status == QLatin1String("Failure")) {
                info.status = DocumentRecoveryPrivate::Failure;
            }
        }

        if (info.status == DocumentRecoveryPrivate::Created) {
            // compare the modification dates
            QFileInfo fileInfo(info.fileName);
            if (!info.fileName.isEmpty()) {
                if (isValidProject(fileInfo)) {
                    QDateTime dateRecv = QFileInfo(file).lastModified();
                    QDateTime dateProj = fileInfo.lastModified();
                    if (dateRecv < dateProj) {
                        info.status = DocumentRecoveryPrivate::Overage;
                        writeRecoveryInfo(info);
                        qWarning() << "Ignore recovery file " << file.toUtf8()
                                   << " because it is older than the project file"
                                   << info.fileName.toUtf8() << "\n";
                    }
                }
                else {
                    info.status = DocumentRecoveryPrivate::Corrupted;
                    writeRecoveryInfo(info);
                    qWarning() << "Original project file is corrupted: " << info.fileName << "\n";
                }
            }
        }
    }

    return info;
}


/// Rough check to see if the ZIP data is valid. No CRC calculation, just a fast iteration over the
/// contents to see if it seems basically OK.
bool zipDataIsValid(const QString& zipData)
{
    try {
        zipios::ZipFile zf(zipData.toStdString());
        auto entries = zf.entries();
        int n = 0;
        for (auto it = entries.begin(); it != entries.end(); ++it) {
            // getInputStream returns a new stream the caller owns (one open file each);
            // leaking it per entry filled the CRT stream table at start-up (BUG-4312).
            std::unique_ptr<std::istream> s(zf.getInputStream(*it));
            if (!s || !(*s)) {
                return false;
            }
            ++n;
        }
        if (n == 0) {
            return false;
        }
        return true;
    }
    catch (...) {
        return false;
    }
}

static zipios::ConstEntryPointer findEntry(zipios::ZipFile& zf, const std::string& name)
{
    auto entries = zf.entries();
    for (auto it = entries.begin(); it != entries.end(); ++it) {
        if ((*it)->getName() == name) {
            return *it;
        }
    }
    return {};
}

bool xmlFilesAreValid(const QString& fcstdFile)
{
    try {
        zipios::ZipFile zf(fcstdFile.toStdString());
        auto doc = findEntry(zf, "Document.xml");
        if (!doc) {
            return false;
        }
        {
            std::unique_ptr<std::istream> s(zf.getInputStream(doc));
            QByteArray bytes;
            bytes.resize(0);
            std::string tmp((std::istreambuf_iterator<char>(*s)), std::istreambuf_iterator<char>());
            QXmlStreamReader xr(QByteArray(tmp.data(), int(tmp.size())));
            while (!xr.atEnd()) {
                xr.readNext();
            }
            if (xr.hasError()) {
                return false;
            }
        }

        // GuiDocument.xml is optional, but if it's present it must be well-formed
        if (auto gui = findEntry(zf, "GuiDocument.xml")) {
            std::unique_ptr<std::istream> s(zf.getInputStream(gui));
            std::string tmp((std::istreambuf_iterator<char>(*s)), std::istreambuf_iterator<char>());
            QXmlStreamReader xr(QByteArray(tmp.data(), int(tmp.size())));
            while (!xr.atEnd()) {
                xr.readNext();
            }
            if (xr.hasError()) {
                return false;
            }
        }

        return true;
    }
    catch (...) {
        return false;
    }
}

bool DocumentRecoveryPrivate::isValidProject(const QFileInfo& fi) const
{
    if (!fi.exists()) {
        return false;
    }

    // BUG-4289: the full path; the bare file name was opened relative to the working directory, so every
    // intact project outside it read as "Original file corrupted".
    // FoamCAD (F10): an encrypted .foamcad is checked through a decrypted temporary copy; a refused one is invalid
    std::string plain;
    try {
        plain = App::Document::plainArchiveCopy(fi.absoluteFilePath().toUtf8().constData());
    }
    catch (const Base::Exception&) {
        return false;
    }
    struct DropCopy
    {
        std::string path;
        ~DropCopy()
        {
            if (!path.empty()) {
                Base::FileInfo(path).deleteFile();
            }
        }
    } dropCopy {plain};
    const QString zipPath = plain.empty() ? fi.absoluteFilePath() : QString::fromUtf8(plain.c_str());

    if (!zipDataIsValid(zipPath)) {
        return false;
    }

    if (!xmlFilesAreValid(zipPath)) {
        return false;
    }

    App::ProjectFile project(fi.absoluteFilePath().toStdString());
    return project.loadDocument();
}

DocumentRecoveryPrivate::XmlConfig DocumentRecoveryPrivate::readXmlFile(const QString& fn) const
{
    DocumentRecoveryPrivate::XmlConfig cfg;
    QDomDocument domDocument;
    QFile file(fn);
    if (!file.open(QFile::ReadOnly)) {
        return cfg;
    }

#if QT_VERSION >= QT_VERSION_CHECK(6, 5, 0)
    if (!domDocument.setContent(&file, QDomDocument::ParseOption::UseNamespaceProcessing)) {
        return cfg;
    }
#else
    QString errorStr;
    int errorLine;
    int errorColumn;

    if (!domDocument.setContent(&file, true, &errorStr, &errorLine, &errorColumn)) {
        return cfg;
    }
#endif

    QDomElement root = domDocument.documentElement();
    if (root.tagName() != QLatin1String("AutoRecovery")) {
        return cfg;
    }

    file.close();

    QVector<QString> filter;
    filter << QStringLiteral("Label");
    filter << QStringLiteral("FileName");
    filter << QStringLiteral("Status");
    filter << QStringLiteral("Deferred");

    QDomElement child;
    if (!root.isNull()) {
        child = root.firstChildElement();
        while (!child.isNull()) {
            QString name = child.localName();
            const QString value = child.text();
            if (filter.contains(name)) {
                cfg[name] = value;
            }
            child = child.nextSiblingElement();
        }
    }

    return cfg;
}

void DocumentRecovery::contextMenuEvent(QContextMenuEvent* ev)
{
    QList<QTreeWidgetItem*> items = d_ptr->ui.treeWidget->selectedItems();
    if (!items.isEmpty()) {
        QMenu menu;
        menu.addAction(tr("Delete"), this, &DocumentRecovery::onDeleteSection);
        menu.exec(ev->globalPos());
    }
}

void DocumentRecovery::onDeleteSection()
{
    QMessageBox msgBox(this);
    msgBox.setIcon(QMessageBox::Warning);
    msgBox.setWindowTitle(tr("Cleanup"));
    msgBox.setText(tr("Delete the selected transient directories?"));
    msgBox.setInformativeText(
        tr("When deleting the selected transient directory it is not possible to recover any files "
           "afterwards.")
    );
    msgBox.setStandardButtons(QMessageBox::Yes | QMessageBox::No);
    msgBox.setDefaultButton(QMessageBox::No);
    int ret = msgBox.exec();
    if (ret == QMessageBox::No) {
        return;
    }

    QList<QTreeWidgetItem*> items = d_ptr->ui.treeWidget->selectedItems();
    QDir tmp = QString::fromUtf8(App::Application::getUserCachePath().c_str());
    for (QList<QTreeWidgetItem*>::iterator it = items.begin(); it != items.end(); ++it) {
        int index = d_ptr->ui.treeWidget->indexOfTopLevelItem(*it);
        QTreeWidgetItem* item = d_ptr->ui.treeWidget->takeTopLevelItem(index);

        QString projectFile = item->toolTip(0);
        DocumentRecoveryCleaner().clearDirectory(QFileInfo(tmp.filePath(projectFile)));
        tmp.rmdir(projectFile);
        delete item;
    }

    int numItems = d_ptr->ui.treeWidget->topLevelItemCount();
    if (numItems == 0) {
        d_ptr->ui.buttonBox->button(QDialogButtonBox::Ok)->setEnabled(false);
        d_ptr->ui.buttonBox->button(QDialogButtonBox::Cancel)->setEnabled(true);
    }
}

void DocumentRecovery::onButtonCleanupClicked()
{
    QMessageBox msgBox(this);
    msgBox.setIcon(QMessageBox::Warning);
    msgBox.setWindowTitle(tr("Cleanup"));
    msgBox.setText(tr("Delete all transient directories?"));
    msgBox.setInformativeText(tr("When deleting all transient directories it is not possible to recover any files afterwards."));
    msgBox.setStandardButtons(QMessageBox::Yes | QMessageBox::No);
    msgBox.setDefaultButton(QMessageBox::No);
    int ret = msgBox.exec();
    if (ret == QMessageBox::No) {
        return;
    }

    d_ptr->ui.treeWidget->clear();
    d_ptr->ui.buttonCleanup->setEnabled(false);
    d_ptr->ui.buttonBox->button(QDialogButtonBox::Ok)->setEnabled(false);
    d_ptr->ui.buttonBox->button(QDialogButtonBox::Cancel)->setEnabled(true);

    DocumentRecoveryHandler handler;
    handler.checkForPreviousCrashes(
        std::bind(&DocumentRecovery::cleanup, this, sp::_1, sp::_2, sp::_3)
    );
    DlgCheckableMessageBox::showMessage(tr("Delete"), tr("Transient directories deleted."));
    d_ptr->recoveryInfo.clear();  // BUG-3611: nothing left to mark deferred
    reject();
}

void DocumentRecovery::cleanup(QDir& tmp, const QList<QFileInfo>& dirs, const QString& lockFile)
{
    if (!dirs.isEmpty()) {
        for (QList<QFileInfo>::const_iterator jt = dirs.cbegin(); jt != dirs.cend(); ++jt) {
            DocumentRecoveryCleaner().clearDirectory(*jt);
            tmp.rmdir(jt->fileName());
        }
    }
    tmp.remove(lockFile);
}

// ----------------------------------------------------------------------------

bool DocumentRecoveryFinder::checkForPreviousCrashes(bool requested)
{
    // NOLINTBEGIN
    DocumentRecoveryHandler handler;
    handler.checkForPreviousCrashes(
        std::bind(&DocumentRecoveryFinder::checkDocumentDirs, this, sp::_1, sp::_2, sp::_3)
    );
    // NOLINTEND
    removeOrphanedEmptyDirs();

    return showRecoveryDialogIfNeeded(requested);
}

void DocumentRecoveryFinder::removeOrphanedEmptyDirs()
{
    // BUG-4301: an empty {ExeName}_Doc_{UUID}_{HASH}_{PID} folder whose instance left no lock file
    // was never removed, because checkDocumentDirs() only sees folders of a lock it found.
    // Remove such a folder only when nothing can own it: not this instance, no lock file for its
    // pid (a running GUI instance holds one, a crashed one is handled above), no entry at all,
    // and untouched for a day (a headless instance writes no lock file).
    QDir tmp = QString::fromUtf8(App::Application::getUserCachePath().c_str());
    const QString exeName = QString::fromStdString(App::Application::getExecutableName());
    const QString ownPid = QString::number(App::Application::applicationPid());
    const QDateTime now = QDateTime::currentDateTime();
    constexpr qint64 minimumAgeSecs = 24 * 3600;

    tmp.setNameFilters(QStringList() << exeName + QStringLiteral("_Doc_*"));
    tmp.setFilter(QDir::Dirs | QDir::NoDotAndDotDot);
    const QList<QFileInfo> dirs = tmp.entryInfoList();
    for (const QFileInfo& it : dirs) {
        const QString pid = it.fileName().section(QLatin1Char('_'), -1);
        bool isNumber = false;
        pid.toLongLong(&isNumber);
        if (!isNumber || pid == ownPid) {
            continue;
        }
        if (tmp.exists(exeName + QLatin1Char('_') + pid + QStringLiteral(".lock"))) {
            continue;
        }
        QDir doc_dir(it.absoluteFilePath());
        doc_dir.setFilter(QDir::AllEntries | QDir::NoDotAndDotDot | QDir::Hidden | QDir::System);
        if (!doc_dir.entryList().isEmpty()) {
            continue;
        }
        const QDateTime modified = it.lastModified();
        if (!modified.isValid() || modified.secsTo(now) < minimumAgeSecs) {
            continue;
        }
        // rmdir() refuses a folder that is not empty, so an entry created meanwhile is kept
        if (tmp.rmdir(it.fileName())) {
            Base::Console().log("Removed empty transient directory %s\n", it.fileName().toUtf8().constData());
        }
    }
}

void DocumentRecoveryFinder::checkDocumentDirs(QDir& tmp, const QList<QFileInfo>& dirs, const QString& fn)
{
    if (dirs.isEmpty()) {
        // delete the lock file immediately if no transient directories are related
        tmp.remove(fn);
    }
    else {
        int countDeletedDocs = 0;
        QString recovery_files = QStringLiteral("fc_recovery_files");
        for (QList<QFileInfo>::const_iterator it = dirs.cbegin(); it != dirs.cend(); ++it) {
            QDir doc_dir(it->absoluteFilePath());
            doc_dir.setFilter(QDir::NoDotAndDotDot | QDir::AllEntries);
            uint entries = doc_dir.entryList().count();
            if (entries == 0) {
                // in this case we can delete the transient directory because
                // we cannot do anything
                if (tmp.rmdir(it->filePath())) {
                    countDeletedDocs++;
                }
            }
            // search for the existence of a recovery file
            else if (doc_dir.exists(QLatin1String("fc_recovery_file.xml"))) {
                // store the transient directory in case it's not empty
                restoreDocFiles << *it;
            }
            // search for the 'fc_recovery_files' sub-directory and check that it's the only entry
            else if (entries == 1 && doc_dir.exists(recovery_files)) {
                // if the sub-directory is empty delete the transient directory
                QDir rec_dir(doc_dir.absoluteFilePath(recovery_files));
                rec_dir.setFilter(QDir::NoDotAndDotDot | QDir::AllEntries);
                if (rec_dir.entryList().isEmpty()) {
                    doc_dir.rmdir(recovery_files);
                    if (tmp.rmdir(it->filePath())) {
                        countDeletedDocs++;
                    }
                }
            }
        }

        // all directories corresponding to the lock file have been deleted
        // so delete the lock file, too
        if (countDeletedDocs == dirs.size()) {
            tmp.remove(fn);
        }
    }
}

bool DocumentRecoveryFinder::showRecoveryDialogIfNeeded(bool requested)
{
    bool foundRecoveryFiles = false;
    if (!restoreDocFiles.isEmpty()) {
        Gui::Dialog::DocumentRecovery dlg(restoreDocFiles, Gui::getMainWindow());
        // BUG-3611: a request (the status button, File > Settings > Document Recovery) shows every
        // entry. BUG-4653 (owner 2026-12-09): start-up never stops on this dialog; a new entry is
        // kept as "Later" would keep it, and FoamCAD's "Recovery available" status button offers it.
        if (dlg.foundDocuments() && requested) {
            foundRecoveryFiles = true;
            dlg.exec();
        }
        else if (dlg.foundDocuments()) {
            foundRecoveryFiles = true;  // the cache-size check after this must not clear them
            if (dlg.foundNewDocuments()) {
                dlg.reject();
            }
        }
    }

    return foundRecoveryFiles;
}

// ----------------------------------------------------------------------------

void DocumentRecoveryHandler::checkForPreviousCrashes(
    const std::function<void(QDir&, const QList<QFileInfo>&, const QString&)>& callableFunc
) const
{
    QDir tmp = QString::fromUtf8(App::Application::getUserCachePath().c_str());
    tmp.setNameFilters(QStringList() << QStringLiteral("*.lock"));
    tmp.setFilter(QDir::Files);

    QString exeName = QString::fromStdString(App::Application::getExecutableName());
    QList<QFileInfo> locks = tmp.entryInfoList();
    for (const QFileInfo& it : locks) {
        QString bn = it.baseName();
        // ignore the lock file for this instance
        QString pid = QString::number(App::Application::applicationPid());
        // BUG-4300: compare the parsed pid exactly; a substring test skipped a crashed instance's
        // lock whose pid contains this pid (running 4729, lock FoamCAD_472903.lock)
        const QString lockPrefix = exeName + QLatin1Char('_');
        if (bn.startsWith(lockPrefix) && bn.mid(lockPrefix.length()) != pid) {
            QString fn = it.absoluteFilePath();

#if !defined(FC_OS_WIN32) || (BOOST_VERSION < 107600)
            boost::interprocess::file_lock flock(fn.toUtf8());
#else
            boost::interprocess::file_lock flock(fn.toStdWString().c_str());
#endif
            if (flock.try_lock()) {
                // OK, this file is a leftover from a previous crash
                QString crashed_pid = bn.mid(exeName.length() + 1);
                // search for transient directories with this PID
                QString filter;
                QTextStream str(&filter);
                str << exeName << "_Doc_*_" << crashed_pid;
                tmp.setNameFilters(QStringList() << filter);
                tmp.setFilter(QDir::Dirs);
                QList<QFileInfo> dirs = tmp.entryInfoList();

                callableFunc(tmp, dirs, it.fileName());
            }
            else {
                Base::Console().log("Failed to lock file %s\n", fn.toUtf8().constData());
            }
        }
    }
}

// ----------------------------------------------------------------------------

void DocumentRecoveryCleaner::clearDirectory(const QFileInfo& dir)
{
    QDir qThisDir(dir.absoluteFilePath());
    if (!qThisDir.exists()) {
        return;
    }

    // Remove all files in this directory
    qThisDir.setFilter(QDir::Files);
    QStringList files = qThisDir.entryList();
    subtractFiles(files);
    for (QStringList::iterator it = files.begin(); it != files.end(); ++it) {
        QString file = *it;
        qThisDir.remove(file);
    }

    // Clear this directory of any sub-directories
    qThisDir.setFilter(QDir::Dirs | QDir::NoDotAndDotDot);
    QFileInfoList subdirs = qThisDir.entryInfoList();
    subtractDirs(subdirs);
    for (QFileInfoList::iterator it = subdirs.begin(); it != subdirs.end(); ++it) {
        clearDirectory(*it);
        qThisDir.rmdir(it->fileName());
    }
}

void DocumentRecoveryCleaner::subtractFiles(QStringList& files)
{
    if (!ignoreFiles.isEmpty() && !files.isEmpty()) {
        auto set1 = QSet<QString>(files.begin(), files.end());
        auto set2 = QSet<QString>(ignoreFiles.begin(), ignoreFiles.end());
        set1.subtract(set2);
        files = QList<QString>(set1.begin(), set1.end());
    }
}

void DocumentRecoveryCleaner::subtractDirs(QFileInfoList& dirs)
{
    if (!ignoreDirs.isEmpty() && !dirs.isEmpty()) {
        for (const auto& it : std::as_const(ignoreDirs)) {
            dirs.removeOne(it);
        }
    }
}

void DocumentRecoveryCleaner::setIgnoreFiles(const QStringList& list)
{
    ignoreFiles = list;
}

void DocumentRecoveryCleaner::setIgnoreDirectories(const QFileInfoList& list)
{
    ignoreDirs = list;
}

#include "moc_DocumentRecovery.cpp"
