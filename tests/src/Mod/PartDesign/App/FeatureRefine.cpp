// SPDX-License-Identifier: LGPL-2.1-or-later

// FoamCAD BUG-2486: PartDesign::FeatureRefine applies Part::refineIsSound before it uses a refined shape. A sound
// refine is applied and RefineSkipped stays false; with Refine off nothing is refined or skipped. (The unsound path
// is covered below with the BUG-2478 propeller shape handed to the feature's refine step.)

#include <gtest/gtest.h>
#include "src/App/InitApplication.h"

#include <TopExp.hxx>
#include <TopTools_IndexedMapOfShape.hxx>

#include <App/Application.h>
#include <App/Document.h>
#include <Base/Placement.h>
#include <BRepCheck_Analyzer.hxx>
#include <Mod/PartDesign/App/Body.h>
#include <Mod/PartDesign/App/FeaturePrimitive.h>
#include <Mod/Part/App/FeaturePartFuse.h>
#include <Mod/Part/App/FeaturePartImportBrep.h>
#include <string>
#include <vector>

// NOLINTBEGIN(readability-magic-numbers,cppcoreguidelines-avoid-magic-numbers)

namespace
{
int faceCount(const TopoDS_Shape& shape)
{
    TopTools_IndexedMapOfShape faces;
    TopExp::MapShapes(shape, TopAbs_FACE, faces);
    return faces.Extent();
}
}  // namespace

class FeatureRefineTest: public ::testing::Test
{
protected:
    static void SetUpTestSuite()
    {
        tests::initApplication();
    }

    void SetUp() override
    {
        _doc = App::GetApplication().newDocument("FeatureRefine_test", "testUser");
        _body = _doc->addObject<PartDesign::Body>();
        _first = _doc->addObject<PartDesign::AdditiveBox>("First");
        _body->addObject(_first);
        // A second cube sharing the first one's +X face: fused, its faces split in two, which refining merges.
        _second = _doc->addObject<PartDesign::AdditiveBox>("Second");
        _body->addObject(_second);
        _second->Placement.setValue(Base::Placement(Base::Vector3d(10.0, 0.0, 0.0), Base::Rotation()));
    }

    void TearDown() override
    {
        App::GetApplication().closeDocument(_doc->getName());
    }

    App::Document* _doc = nullptr;
    PartDesign::Body* _body = nullptr;
    PartDesign::AdditiveBox* _first = nullptr;
    PartDesign::AdditiveBox* _second = nullptr;
};

TEST_F(FeatureRefineTest, testSoundRefineIsAppliedAndNotSkipped)
{
    _second->Refine.setValue(true);
    _doc->recompute();

    const TopoDS_Shape& shape = _second->Shape.getValue();
    EXPECT_TRUE(BRepCheck_Analyzer(shape).IsValid());
    EXPECT_EQ(faceCount(shape), 6);
    EXPECT_FALSE(_second->RefineSkipped.getValue());
}

TEST_F(FeatureRefineTest, testRefineOffRefinesNothingAndSkipsNothing)
{
    _second->Refine.setValue(false);
    _doc->recompute();

    const TopoDS_Shape& shape = _second->Shape.getValue();
    EXPECT_TRUE(BRepCheck_Analyzer(shape).IsValid());
    EXPECT_EQ(faceCount(shape), 10);
    EXPECT_FALSE(_second->RefineSkipped.getValue());
}

namespace
{
// refineShapeIfActive is protected: a member pointer taken through a derived class reaches it without a new type
struct RefineAccess: PartDesign::FeatureRefine
{
    static Part::TopoShape refine(const PartDesign::FeatureRefine& feature, const Part::TopoShape& shape)
    {
        return (feature.*(&RefineAccess::refineShapeIfActive))(shape, RefineErrorPolicy::Warn);
    }
};
}  // namespace

// FoamCAD BUG-2486: the unsound path. The BUG-2478 propeller (hub + 40-degree blades, Part's fixture files) fused by
// Part::MultiFuse is a valid 16-face solid whose refined copy is no longer closed, so makeElementRefine hands back its
// input unchanged (build 5: it did so silently and RefineSkipped stayed false). A PartDesign feature handed that shape
// with Refine on keeps it unrefined, leaves Refine on and sets RefineSkipped; with Refine off the flag clears again.
// The shape is given to the feature's refine step directly.
TEST_F(FeatureRefineTest, testUnsoundRefineKeepsTheUnrefinedShape)
{
    // Arrange
    const std::string path = App::Application::getHomePath() + "/tests/brepfiles/";
    auto hub = _doc->addObject<Part::ImportBrep>();
    hub->FileName.setValue(path + "bug2478_hub.brep");
    hub->execute();
    auto blades = _doc->addObject<Part::ImportBrep>();
    blades->FileName.setValue(path + "bug2478_blades.brep");
    blades->execute();
    auto fuse = _doc->addObject<Part::MultiFuse>();
    fuse->Shapes.setValues(std::vector<App::DocumentObject*> {hub, blades});
    fuse->Refine.setValue(false);
    fuse->execute();
    const Part::TopoShape unrefined = fuse->Shape.getShape();
    ASSERT_TRUE(BRepCheck_Analyzer(unrefined.getShape()).IsValid());
    ASSERT_EQ(faceCount(unrefined.getShape()), 16);
    _second->Refine.setValue(true);
    // Act
    const Part::TopoShape result = RefineAccess::refine(*_second, unrefined);
    // Assert
    EXPECT_TRUE(result.getShape().IsSame(unrefined.getShape()));
    EXPECT_TRUE(BRepCheck_Analyzer(result.getShape()).IsValid());
    EXPECT_EQ(faceCount(result.getShape()), 16);
    EXPECT_TRUE(_second->Refine.getValue());
    EXPECT_TRUE(_second->RefineSkipped.getValue());
    // Act: Refine off clears the flag
    _second->Refine.setValue(false);
    RefineAccess::refine(*_second, unrefined);
    EXPECT_FALSE(_second->RefineSkipped.getValue());
}

// NOLINTEND(readability-magic-numbers,cppcoreguidelines-avoid-magic-numbers)
