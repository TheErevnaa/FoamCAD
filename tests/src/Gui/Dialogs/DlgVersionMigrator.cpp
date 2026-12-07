// SPDX-License-Identifier: LGPL-2.1-or-later
// SPDX-FileNotice: Part of the FreeCAD project.

/******************************************************************************
 *                                                                            *
 *   © 2026 The FreeCAD Project Association AISBL                             *
 *                                                                            *
 *   FreeCAD is free software: you can redistribute it and/or modify          *
 *   it under the terms of the GNU Lesser General Public License as           *
 *   published by the Free Software Foundation, either version 2.1            *
 *   of the License, or (at your option) any later version.                   *
 *                                                                            *
 *   FreeCAD is distributed in the hope that it will be useful,               *
 *   but WITHOUT ANY WARRANTY; without even the implied warranty              *
 *   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.                  *
 *   See the GNU Lesser General Public License for more details.              *
 *                                                                            *
 *   You should have received a copy of the GNU Lesser General Public         *
 *   License along with FreeCAD. If not, see https://www.gnu.org/licenses     *
 *                                                                            *
 ******************************************************************************/

#include <QAction>
#include <QApplication>
#include <QDebug>
#include <QMessageBox>
#include <QPushButton>
#include <QTest>
#include <QTimer>
#include <fstream>
#include <iostream>
#include <set>

#include <App/Application.h>
#include <App/Document.h>

#include "Gui/Dialogs/DlgVersionMigrator.h"

#include "App/ApplicationDirectories.h"

#include <src/App/InitApplication.h>


class TestablePathMigrationWorker: public Gui::Dialog::PathMigrationWorker
{
    using Gui::Dialog::PathMigrationWorker::PathMigrationWorker;

public:
    TestablePathMigrationWorker(std::string userConfigDir, std::string userAppDir, int major, int minor)
        : PathMigrationWorker(userConfigDir, userAppDir, major, minor)
        , testConfigDir(userConfigDir)
        , testUserAppDir(userAppDir) {};

    void testableReplaceOccurrencesInPreferences()
    {
        replaceOccurrencesInPreferences();
    }

    std::filesystem::path testableLocateNewPreferences()
    {
        return locateNewPreferences();
    }

    std::string testableGenerateNewUserAppPathString(const std::string& oldPath)
    {
        return generateNewUserAppPathString(oldPath);
    }

    static void testableReplaceInContents(
        std::string& contents,
        const std::string& oldString,
        const std::string& newString
    )
    {
        replaceInContents(contents, oldString, newString);
    }

    std::string getConfigDir()
    {
        return testConfigDir;
    }

    std::string getUserAppDir()
    {
        return testUserAppDir;
    }

private:
    std::string testConfigDir;
    std::string testUserAppDir;
};

class testPathMigrationWorker final: public QObject
{
    Q_OBJECT

public:
    testPathMigrationWorker()
    {
        // BUG-4463: the dialog tests below write markers and versioned directories into the user directories, so
        // they are a private temporary home, never the real profile
        migratorHome = std::filesystem::temp_directory_path() / "FoamCADMigratorTestHome";
        std::error_code ignored;
        std::filesystem::remove_all(migratorHome, ignored);
        std::filesystem::create_directories(migratorHome);
        qputenv("FOAMCAD_USER_HOME", QByteArray::fromStdString(Base::FileInfo::pathToString(migratorHome)));
        tests::initApplication();
    }

private Q_SLOTS:

    void init()  // NOLINT
    {}

    void cleanup()  // NOLINT
    {}

    void replaceInContents_data()  // NOLINT
    {
        QTest::addColumn<QString>("contents");
        QTest::addColumn<QString>("oldString");
        QTest::addColumn<QString>("newString");
        QTest::addColumn<QString>("expected");

        // No-op / no matches
        QTest::newRow("empty-contents") << "" << "a" << "b" << "";
        QTest::newRow("no-match") << "abcdef" << "x" << "y" << "abcdef";

        // Single match
        QTest::newRow("single-match-middle") << "abcXYZdef" << "XYZ" << "Q" << "abcQdef";
        QTest::newRow("single-match-begin") << "XYZdef" << "XYZ" << "Q" << "Qdef";
        QTest::newRow("single-match-end") << "abcXYZ" << "XYZ" << "Q" << "abcQ";

        // Multiple matches
        QTest::newRow("multiple-separated") << "a1a2a3" << "a" << "b" << "b1b2b3";
        QTest::newRow("multiple-words") << "foo bar foo" << "foo" << "x" << "x bar x";

        // Adjacent / overlapping-looking cases (should replace non-overlapping occurrences)
        QTest::newRow("adjacent") << "aaaa" << "aa" << "b" << "bb";  // "aa" + "aa"
        QTest::newRow("pattern-repeats") << "ababab" << "ab" << "x" << "xxx";

        // oldString longer/shorter than newString
        QTest::newRow("shorten") << "abc123abc" << "abc" << "a" << "a123a";
        QTest::newRow("expand") << "a-b-a-b" << "a" << "LONG" << "LONG-b-LONG-b";

        // oldString == newString
        QTest::newRow("old-equals-new") << "same same" << "same" << "same" << "same same";

        // newString contains oldString (avoid infinite loop)
        // Expected behavior for a correct implementation: only original matches are replaced.
        QTest::newRow("new-contains-old") << "aa" << "a" << "aa" << "aaaa";

        // oldString empty: treat empty oldString as no-op.
        QTest::newRow("empty-oldString-noop") << "abc" << "" << "X" << "abc";

        // newString empty: delete occurrences
        QTest::newRow("delete-occurrences") << "bananas" << "na" << "" << "bas";
    }

    void replaceInContents()  // NOLINT
    {
        QFETCH(QString, contents);
        QFETCH(QString, oldString);
        QFETCH(QString, newString);
        QFETCH(QString, expected);

        std::string c = contents.toStdString();
        const std::string oldS = oldString.toStdString();
        const std::string newS = newString.toStdString();

        TestablePathMigrationWorker::testableReplaceInContents(c, oldS, newS);

        QCOMPARE(QString::fromStdString(c), expected);
    }

    void replaceInContents_idempotent_when_old_not_present()  // NOLINT
    {
        std::string c = "no matches here";
        const std::string oldS = "ZZZ";
        const std::string newS = "YYY";

        TestablePathMigrationWorker::testableReplaceInContents(c, oldS, newS);
        const std::string once = c;

        // run twice: should stay identical
        TestablePathMigrationWorker::testableReplaceInContents(c, oldS, newS);
        QCOMPARE(QString::fromStdString(c), QString::fromStdString(once));
    }

    std::unique_ptr<TestablePathMigrationWorker> makeWorker(int major, int minor)
    {
        std::string userConfigDir = Base::FileInfo::pathToString(
            std::filesystem::temp_directory_path() / "Config"
        );
        std::string userAppDataDir = Base::FileInfo::pathToString(
            std::filesystem::temp_directory_path() / "AppData"
        );
        return std::make_unique<TestablePathMigrationWorker>(userConfigDir, userAppDataDir, major, minor);
    }

    void generateNewUserAppPathString_no_version_now()
    {
        auto worker = makeWorker(1, 1);
        std::filesystem::path testPath = std::filesystem::temp_directory_path() / "foo" / "bar";
        std::string oldPath = Base::FileInfo::pathToString(testPath);
        std::string newPath = worker->testableGenerateNewUserAppPathString(oldPath);


        std::string expectedAddition = App::ApplicationDirectories::versionStringForPath(1, 1);

        std::string expectedPath = Base::FileInfo::pathToString(testPath / expectedAddition);
        QCOMPARE(newPath, expectedPath);
    }

    void generateNewUserAppPathString_version_in_current()
    {
        auto worker = makeWorker(1, 1);
        std::filesystem::path testPath = std::filesystem::temp_directory_path() / "foo" / "bar"
            / "v1-0";
        std::string oldPath = Base::FileInfo::pathToString(testPath);
        std::string newPath = worker->testableGenerateNewUserAppPathString(oldPath);

        std::string expectedAddition = App::ApplicationDirectories::versionStringForPath(1, 1);

        std::string expectedPath = Base::FileInfo::pathToString(
            testPath.parent_path() / expectedAddition
        );
        QCOMPARE(newPath, expectedPath);
    }

    void locateNewPreferences()
    {
        auto worker = makeWorker(1, 1);
        std::string configDir = worker->getConfigDir();
        std::filesystem::path expectedNewPreferences = Base::FileInfo::stringToPath(configDir);
        expectedNewPreferences = expectedNewPreferences / "v1-1" / "user.cfg";
        std::string expectedNewPreferencesString = Base::FileInfo::pathToString(expectedNewPreferences);
        std::string actualNewPreferencesString = Base::FileInfo::pathToString(
            worker->testableLocateNewPreferences()
        );
        QCOMPARE(actualNewPreferencesString, expectedNewPreferencesString);
    }

    static void _writePreferencesTestData(std::ostream& stream, const std::string& pathToInject)
    {
        stream << "<FCParamGroup Name=\"Macro\">\n"
               << "  <FCBool Name=\"LocalEnvironment\" Value=\"1\"/>\n"
               << "  <FCText Name=\"MacroPath\">" << pathToInject << "</FCText>";
    }

    void replaceOccurrencesInPreferences()
    {
        auto worker = makeWorker(1, 1);
        std::string configDir = worker->getConfigDir();
        std::string userAppDir = worker->getUserAppDir();
        std::filesystem::path newPrefs = Base::FileInfo::stringToPath(configDir);
        newPrefs = newPrefs / "v1-1" / "user.cfg";
        std::filesystem::create_directories(newPrefs.parent_path());
        std::ofstream prefs(newPrefs);
        _writePreferencesTestData(prefs, userAppDir);
        prefs.close();
        worker->testableReplaceOccurrencesInPreferences();
        std::ifstream loadedPrefs(newPrefs, std::ios::in | std::ios::binary);
        std::string modifiedPrefsData {
            std::istreambuf_iterator<char>(loadedPrefs),
            std::istreambuf_iterator<char>()
        };
        loadedPrefs.close();
        auto expectedNewDir = Base::FileInfo::pathToString(
            Base::FileInfo::stringToPath(userAppDir) / "v1-1"
        );
        Q_ASSERT(modifiedPrefsData.find(expectedNewDir) != std::string::npos);
    }

    // -- BUG-4463: the dialog's share and reset variants, and no restart while a document is open ----------------
    // The actions are triggered (and the main button clicked) as a user would; every message box the dialog opens
    // is recorded by objectName / title and text, and the ones with a button are answered.

private:
    struct BoxLog
    {
        QStringList seen;
        QTimer timer;
    };

    static void answerBoxes(BoxLog& log)
    {
        log.timer.setInterval(50);
        QObject::connect(&log.timer, &QTimer::timeout, [&log]() {
            for (QWidget* widget : QApplication::topLevelWidgets()) {
                auto* box = qobject_cast<QMessageBox*>(widget);
                if (!box || !box->isVisible() || box->property("foamcadSeen").toBool()) {
                    continue;
                }
                box->setProperty("foamcadSeen", true);
                log.seen.append(box->objectName() + QStringLiteral("|") + box->windowTitle()
                                + QStringLiteral("|") + box->text());
                if (box->standardButtons() != QMessageBox::NoButton) {
                    box->accept();  // "Restart needed", a failure; the self-closing notices are left alone
                }
            }
        });
        log.timer.start();
    }

    static std::vector<std::filesystem::path> userDirs()
    {
        std::set<std::filesystem::path> paths = {
            App::Application::directories()->getUserAppDataDir(),
            App::Application::directories()->getUserConfigPath()
        };
        std::vector<std::filesystem::path> result;
        for (auto path : paths) {
            if (path.filename().empty()) {
                path = path.parent_path();
            }
            if (App::Application::directories()->isVersionedPath(path)) {
                path = path.parent_path();
            }
            result.push_back(path);
        }
        return result;
    }

    static std::string currentVersionName()
    {
        int major = std::stoi(App::Application::Config()["BuildVersionMajor"]);
        int minor = std::stoi(App::Application::Config()["BuildVersionMinor"]);
        return App::ApplicationDirectories::versionStringForPath(major, minor);
    }

    static void forgetMigration()
    {
        std::error_code ignored;
        for (const auto& dir : userDirs()) {
            std::filesystem::remove_all(dir / currentVersionName(), ignored);
            std::filesystem::remove(dir / (currentVersionName() + ".do_not_migrate"), ignored);
        }
    }

    static QAction* menuAction(QWidget& dialog, const QString& text)
    {
        for (QAction* action : dialog.findChildren<QAction*>()) {
            if (action->text() == text) {
                return action;
            }
        }
        return nullptr;
    }

    static int sawBox(const BoxLog& log, const QString& objectName)
    {
        int count = 0;
        for (const auto& entry : log.seen) {
            if (entry.startsWith(objectName + QStringLiteral("|"))) {
                ++count;
            }
        }
        return count;
    }

private Q_SLOTS:

    void migratorUsesThePrivateHome()  // NOLINT
    {
        for (const auto& dir : userDirs()) {
            QVERIFY2(
                Base::FileInfo::pathToString(dir).find("FoamCADMigratorTestHome") != std::string::npos,
                Base::FileInfo::pathToString(dir).c_str()
            );
            QVERIFY(!App::Application::directories()->usingCurrentVersionConfig(dir));
        }
    }

    void reset_with_a_document_open_creates_the_directory_and_does_not_restart()  // NOLINT
    {
        forgetMigration();
        App::Document* doc = App::GetApplication().newDocument("MigratorOpenDoc");
        BoxLog log;
        answerBoxes(log);
        Gui::Dialog::DlgVersionMigrator dialog(nullptr);
        dialog.open();
        QAction* reset = menuAction(dialog, QStringLiteral("Use a new default configuration"));
        QVERIFY(reset);
        reset->trigger();  // returns only because the process stays (a restart ends it)
        QCoreApplication::processEvents();
        App::GetApplication().closeDocument(doc->getName());
        for (const auto& dir : userDirs()) {
            QVERIFY(std::filesystem::is_directory(dir / currentVersionName()));
        }
        QVERIFY2(!sawBox(log, QStringLiteral("FoamCADMigratorRestarting")), qPrintable(log.seen.join("; ")));
        QVERIFY2(sawBox(log, QStringLiteral("FoamCADMigratorRestartLater")) == 1, qPrintable(log.seen.join("; ")));
        QVERIFY2(log.seen.join("; ").contains(QStringLiteral("New default configuration created")),
                 qPrintable(log.seen.join("; ")));
        QVERIFY2(!log.seen.join("; ").contains(QStringLiteral("copied")), qPrintable(log.seen.join("; ")));
        QVERIFY2(!dialog.isVisible(), "the dialog stays open after a reset that does not restart");
        forgetMigration();
    }

    void share_marks_the_version_and_closes_without_a_restart()  // NOLINT
    {
        forgetMigration();
        BoxLog log;
        answerBoxes(log);
        Gui::Dialog::DlgVersionMigrator dialog(nullptr);
        dialog.open();
        QAction* share = menuAction(dialog, QStringLiteral("Share configuration with previous version"));
        QVERIFY(share);
        share->trigger();
        QCoreApplication::processEvents();
        for (const auto& dir : userDirs()) {
            QVERIFY(std::filesystem::exists(dir / (currentVersionName() + ".do_not_migrate")));
            QVERIFY(!std::filesystem::exists(dir / currentVersionName()));
        }
        QVERIFY(!dialog.isVisible());
        QVERIFY2(log.seen.isEmpty(), qPrintable(log.seen.join("; ")));
        forgetMigration();
    }

    void copy_with_a_document_open_copies_and_does_not_restart()  // NOLINT
    {
        forgetMigration();
        {
            std::ofstream marker(userDirs().front() / "migrator-test-file.txt");
            marker << "copied by the migrator";
        }
        App::Document* doc = App::GetApplication().newDocument("MigratorOpenDoc");
        BoxLog log;
        answerBoxes(log);
        Gui::Dialog::DlgVersionMigrator dialog(nullptr);
        dialog.open();
        QPushButton* copy = nullptr;
        for (QPushButton* button : dialog.findChildren<QPushButton*>()) {
            if (button->text() == QStringLiteral("Copy Configuration (Recommended)")) {
                copy = button;
            }
        }
        QVERIFY(copy);
        copy->click();  // Migrating (worker thread), then the restart decision; once (the click was wired twice)
        QCoreApplication::processEvents();
        App::GetApplication().closeDocument(doc->getName());
        QVERIFY2(
            std::filesystem::exists(userDirs().front() / currentVersionName() / "migrator-test-file.txt"),
            qPrintable(log.seen.join("; "))
        );
        QVERIFY2(!sawBox(log, QStringLiteral("FoamCADMigratorRestarting")), qPrintable(log.seen.join("; ")));
        QVERIFY2(sawBox(log, QStringLiteral("FoamCADMigratorRestartLater")) == 1, qPrintable(log.seen.join("; ")));
        QVERIFY2(log.seen.join("; ").contains(QStringLiteral("Migration complete")), qPrintable(log.seen.join("; ")));
        QVERIFY(!dialog.isVisible());
        forgetMigration();
    }

private:
    std::filesystem::path migratorHome;
};


QTEST_MAIN(testPathMigrationWorker)

#include "DlgVersionMigrator.moc"
