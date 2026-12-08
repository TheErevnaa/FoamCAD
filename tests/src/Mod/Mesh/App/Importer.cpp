// SPDX-License-Identifier: LGPL-2.1-or-later

#include <gtest/gtest.h>
#include <Base/FileInfo.h>
#include <Mod/Mesh/App/Core/IO/Reader3MF.h>
#include <Mod/Mesh/App/Core/IO/ReaderOBJ.h>
#include <xercesc/util/PlatformUtils.hpp>
#include <zipios++/fcoll.h>

class ImporterTest: public ::testing::Test
{
protected:
    static void SetUpTestSuite()
    {
        XERCES_CPP_NAMESPACE::XMLPlatformUtils::Initialize();
    }
};

// NOLINTBEGIN(cppcoreguidelines-*,readability-*)
TEST_F(ImporterTest, Test3MF)
{
    std::string file(DATADIR);
    file.append("/tests/mesh.3mf");

    MeshCore::Reader3MF reader(file);
    EXPECT_EQ(reader.Load(), true);

    std::vector<int> ids = reader.GetMeshIds();
    std::sort(ids.begin(), ids.end());

    EXPECT_EQ(ids.size(), 2);

    const MeshCore::MeshKernel& mesh1 = reader.GetMesh(ids[0]);
    EXPECT_EQ(mesh1.CountPoints(), 8);
    EXPECT_EQ(mesh1.CountEdges(), 18);
    EXPECT_EQ(mesh1.CountFacets(), 12);

    const MeshCore::MeshKernel& mesh2 = reader.GetMesh(ids[1]);
    EXPECT_EQ(mesh2.CountPoints(), 652);
    EXPECT_EQ(mesh2.CountEdges(), 1950);
    EXPECT_EQ(mesh2.CountFacets(), 1300);
}

// BUG-4610: a 1 x 2 x 3 inch box placed 1 inch along x reads as 25.4 x 50.8 x 76.2 mm from x = 25.4 mm.
TEST_F(ImporterTest, Test3MFModelUnit)
{
    std::string file(DATADIR);
    file.append("/tests/mesh-unit-inch.3mf");

    MeshCore::Reader3MF reader(file);
    EXPECT_EQ(reader.Load(), true);
    std::vector<int> ids = reader.GetMeshIds();
    ASSERT_EQ(ids.size(), 1);

    MeshCore::MeshKernel mesh = reader.GetMesh(ids[0]);
    mesh.Transform(reader.GetTransform(ids[0]));
    Base::BoundBox3f box = mesh.GetBoundBox();
    EXPECT_NEAR(box.MinX, 25.4F, 1e-4F);
    EXPECT_NEAR(box.MaxX, 50.8F, 1e-4F);
    EXPECT_NEAR(box.MaxY, 50.8F, 1e-4F);
    EXPECT_NEAR(box.MaxZ, 76.2F, 1e-4F);
}

// BUG-4611: Core elements under an explicit prefix (ns0:mesh) read like the default namespace.
TEST_F(ImporterTest, Test3MFPrefixedCoreNamespace)
{
    std::string file(DATADIR);
    file.append("/tests/mesh-ns-prefix.3mf");

    MeshCore::Reader3MF reader(file);
    EXPECT_EQ(reader.Load(), true);
    std::vector<int> ids = reader.GetMeshIds();
    ASSERT_EQ(ids.size(), 1);

    const MeshCore::MeshKernel& mesh = reader.GetMesh(ids[0]);
    EXPECT_EQ(mesh.CountPoints(), 8);
    EXPECT_EQ(mesh.CountFacets(), 12);
    Base::BoundBox3f box = mesh.GetBoundBox();
    EXPECT_NEAR(box.MaxX - box.MinX, 40.0F, 1e-4F);
    EXPECT_NEAR(box.MaxY - box.MinY, 30.0F, 1e-4F);
    EXPECT_NEAR(box.MaxZ - box.MinZ, 20.0F, 1e-4F);
}

TEST_F(ImporterTest, TestOBJ)
{
    std::string file(DATADIR);
    file.append("/tests/mesh.obj");

    MeshCore::MeshKernel kernel;
    MeshCore::ReaderOBJ reader(kernel, nullptr);
    EXPECT_EQ(reader.Load(file), true);

    EXPECT_EQ(kernel.CountPoints(), 8);
    EXPECT_EQ(kernel.CountFacets(), 12);
}
// NOLINTEND(cppcoreguidelines-*,readability-*)
