// SPDX-License-Identifier: LGPL-2.1-or-later

#include <gtest/gtest.h>
#include <gmock/gmock.h>

#include <cerrno>
#include <cstring>
#include <filesystem>
#include <fstream>

#include "App/Application.h"
#include "App/Document.h"
#include "App/StringHasher.h"
#include "Base/Exception.h"
#include "Base/Interpreter.h"
#include "Base/Uuid.h"
#include "Base/Writer.h"
#include <src/App/InitApplication.h>

using ::testing::Eq;
using ::testing::Ne;

// NOLINTBEGIN(readability-magic-numbers)

class FakeWriter: public Base::Writer
{
    void writeFiles() override
    {}
    std::ostream& Stream() override
    {
        return std::cout;
    }
};

class DocumentTest: public ::testing::Test
{
protected:
    static void SetUpTestSuite()
    {
        tests::initApplication();
    }

    void SetUp() override
    {
        _docName = App::GetApplication().getUniqueDocumentName("test");
        _doc = App::GetApplication().newDocument(_docName.c_str(), "testUser");
    }

    void TearDown() override
    {
        App::GetApplication().closeDocument(_docName.c_str());
    }

    App::Document* doc()
    {
        return _doc;
    }

private:
    std::string _docName;
    App::Document* _doc {};
};


TEST_F(DocumentTest, addStringHasherIndicatesUnwrittenWhenNew)
{
    // Arrange
    App::StringHasherRef hasher(new App::StringHasher);

    // Act
    auto addResult = doc()->addStringHasher(hasher);

    // Assert
    EXPECT_TRUE(addResult.first);
    EXPECT_THAT(addResult.second, Ne(-1));
}

TEST_F(DocumentTest, addStringHasherIndicatesAlreadyWritten)
{
    // Arrange
    App::StringHasherRef hasher(new App::StringHasher);
    doc()->addStringHasher(hasher);

    // Act
    auto addResult = doc()->addStringHasher(hasher);

    // Assert
    EXPECT_FALSE(addResult.first);
}

TEST_F(DocumentTest, getStringHasherGivesExpectedHasher)
{
    // Arrange
    App::StringHasherRef hasher(new App::StringHasher);
    auto pair = doc()->addStringHasher(hasher);
    int index = pair.second;

    // Act
    auto foundHasher = doc()->getStringHasher(index);

    // Assert
    EXPECT_EQ(hasher, foundHasher);
}

namespace
{
namespace fs = std::filesystem;

// FoamCAD (BUG-4519): a folder of its own for each save test
fs::path freshFolder()
{
    auto folder = fs::temp_directory_path() / ("foamcad-save-" + Base::Uuid::createUuid().substr(0, 8));
    fs::create_directories(folder);
    return folder;
}

// the files saveToFile's temporaries would be: <name>.<8 hex>
std::vector<std::string> saveTemps(const fs::path& target)
{
    std::vector<std::string> found;
    const auto name = target.filename().string() + ".";
    for (const auto& entry : fs::directory_iterator(target.parent_path())) {
        const auto entryName = entry.path().filename().string();
        if (entryName.size() == name.size() + 8 && entryName.compare(0, name.size(), name) == 0) {
            found.push_back(entryName);
        }
    }
    return found;
}

void writeBytes(const fs::path& path, const std::string& bytes)
{
    std::ofstream(path, std::ios::binary) << bytes;
}
}  // namespace

TEST_F(DocumentTest, bug4519AShortWriteLeavesNoTemporaryFile)
{
    // Arrange: a full disk as Base::Writer sees it -- a write, then errno ENOSPC (Writer::checkErrNo)
    const auto folder = freshFolder();
    const auto target = folder / "Model.FCStd";
    writeBytes(target, "the last good save");
    auto shortWrite = doc()->signalSaveDocument.connect([](Base::Writer& writer) {
        writer.Stream() << "part of the document";
        errno = ENOSPC;
        writer.checkErrNo();
    });

    // Act: two attempts, as a user retrying would make
    for (int attempt = 0; attempt < 2; ++attempt) {
        EXPECT_THROW(doc()->saveCopy(target.string().c_str()), Base::FileException);
    }
    shortWrite.disconnect();

    // Assert: no temporary file left by either, and the last good save untouched
    EXPECT_TRUE(saveTemps(target).empty());
    std::ifstream kept(target, std::ios::binary);
    EXPECT_EQ(std::string(std::istreambuf_iterator<char>(kept), {}), "the last good save");
    kept.close();
    fs::remove_all(folder);
}

TEST_F(DocumentTest, bug4519ASuccessfulSaveRemovesPartialTemporariesOnly)
{
    // Arrange: what failed saves of older builds left, a complete one an interrupted rename left
    // (interrupted_save offers it, BUG-240), and files that are not this document's temporaries
    const auto folder = freshFolder();
    const auto target = folder / "Model.FCStd";
    ASSERT_TRUE(doc()->saveCopy(target.string().c_str()));
    fs::copy_file(target, folder / "Model.FCStd.89abcdef");          // complete: kept
    writeBytes(folder / "Model.FCStd.0123abcd", "PK\x03\x04partial");  // partial: removed
    writeBytes(folder / "Model.FCStd.0badc0de", "");                    // empty: removed
    writeBytes(folder / "Model.FCStd.0123abcd.89abcdef", "PK\x03\x04");  // a worker's partial: removed
    writeBytes(folder / "Model.FCStd.old", "PK\x03\x04");         // not a temporary name
    writeBytes(folder / "Other.FCStd.0123abcd", "PK\x03\x04");         // another document's

    // Act
    ASSERT_TRUE(doc()->saveCopy(target.string().c_str()));

    // Assert
    EXPECT_EQ(saveTemps(target), std::vector<std::string> {"Model.FCStd.89abcdef"});
    EXPECT_FALSE(fs::exists(folder / "Model.FCStd.0123abcd.89abcdef"));
    EXPECT_TRUE(fs::exists(folder / "Model.FCStd.old"));
    EXPECT_TRUE(fs::exists(folder / "Other.FCStd.0123abcd"));
    fs::remove_all(folder);
}

TEST_F(DocumentTest, bug4519AFinishedWorkerSaveRemovesPartialTemporaries)
{
    // Arrange: a partial temporary beside the document; a worker save's archive (the GUI's Save)
    const auto folder = freshFolder();
    const auto target = folder / "Model.FCStd";
    ASSERT_TRUE(doc()->saveCopy(target.string().c_str()));
    writeBytes(folder / "Model.FCStd.0123abcd", "PK\x03\x04partial");
    const auto info = doc()->beginExternalSave(target.string().c_str());
    fs::copy_file(target, fs::path(info.tmp));

    // Act
    ASSERT_TRUE(doc()->finishExternalSave(info.tmp.c_str(), target.string().c_str()));

    // Assert: the archive is in place and the partial temporary is gone
    EXPECT_TRUE(saveTemps(target).empty());
    EXPECT_TRUE(fs::exists(target));
    fs::remove_all(folder);
}

TEST_F(DocumentTest, bug4520AFullDiskReachesPythonWithItsErrno)
{
    Base::PyGILStateLocker lock;
    const std::string text = std::string("Failed to write all data to file ") + std::strerror(ENOSPC);
    for (const bool full : {true, false}) {
        // Arrange
        Base::FileException error(full ? text : std::string("Failed to open file"), "Model.FCStd");

        // Act
        error.setPyException();
        PyObject* type {};
        PyObject* value {};
        PyObject* trace {};
        PyErr_Fetch(&type, &value, &trace);
        PyErr_NormalizeException(&type, &value, &trace);

        // Assert: an OSError either way; errno ENOSPC for the full disk, None otherwise
        ASSERT_NE(value, nullptr);
        EXPECT_TRUE(PyErr_GivenExceptionMatches(type, PyExc_OSError));
        PyObject* number = PyObject_GetAttrString(value, "errno");
        ASSERT_NE(number, nullptr);
        if (full) {
            EXPECT_EQ(PyLong_AsLong(number), ENOSPC);
        }
        else {
            EXPECT_EQ(number, Py_None);
        }
        PyObject* shown = PyObject_Str(value);
        ASSERT_NE(shown, nullptr);
        EXPECT_NE(std::string(PyUnicode_AsUTF8(shown)).find(full ? text : "Failed to open file"),
                  std::string::npos);
        Py_XDECREF(shown);
        Py_XDECREF(number);
        Py_XDECREF(type);
        Py_XDECREF(value);
        Py_XDECREF(trace);
    }
}

// NOLINTEND(readability-magic-numbers)
