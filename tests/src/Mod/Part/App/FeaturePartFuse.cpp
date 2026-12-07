// SPDX-License-Identifier: LGPL-2.1-or-later

#include <gtest/gtest.h>

#include "Mod/Part/App/FeaturePartFuse.h"
#include <src/App/InitApplication.h>
#include "Mod/Part/App/FeatureCompound.h"
#include "Mod/Part/App/FeaturePartImportBrep.h"
#include <BRepCheck_Analyzer.hxx>
#include <BRep_Tool.hxx>
#include <TopExp.hxx>
#include <TopoDS.hxx>
#include <TopTools_IndexedMapOfShape.hxx>

#include "PartTestHelpers.h"


class FeaturePartFuseTest: public ::testing::Test, public PartTestHelpers::PartTestHelperClass
{
protected:
    static void SetUpTestSuite()
    {
        tests::initApplication();
    }

    void SetUp() override
    {
        createTestDoc();
        _fuse = _doc->addObject<Part::Fuse>();
        _multiFuse = _doc->addObject<Part::MultiFuse>();
    }

    void TearDown() override
    {}

    Part::Fuse* _fuse = nullptr;            // NOLINT Can't be private in a test framework
    Part::MultiFuse* _multiFuse = nullptr;  // NOLINT Can't be private in a test framework
};

TEST_F(FeaturePartFuseTest, testIntersecting)
{
    // Arrange
    _fuse->Base.setValue(_boxes[0]);
    _fuse->Tool.setValue(_boxes[1]);

    // Act
    _fuse->execute();
    Part::TopoShape ts = _fuse->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 9.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 3.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartFuseTest, testCompound)
{
    // Arrange
    Part::Compound* _compound = nullptr;
    _compound = _doc->addObject<Part::Compound>();
    _compound->Links.setValues({_boxes[0], _boxes[1]});
    _multiFuse->Shapes.setValues({_compound});

    // Act
    _compound->execute();
    _multiFuse->execute();
    Part::TopoShape ts = _multiFuse->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 9.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 3.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}
TEST_F(FeaturePartFuseTest, testRecursiveCompound)
{
    // Arrange
    Part::Compound* _compound[3] = {nullptr};
    int t;
    for (t = 0; t < 3; t++) {
        _compound[t] = _doc->addObject<Part::Compound>();
    }
    _compound[0]->Links.setValues({_boxes[0], _boxes[1]});
    _compound[1]->Links.setValues({_compound[0]});
    _compound[2]->Links.setValues({_compound[1]});
    _multiFuse->Shapes.setValues({_compound[2]});

    // Act
    for (t = 0; t < 3; t++) {
        _compound[t]->execute();
    }
    _multiFuse->execute();
    Part::TopoShape ts = _multiFuse->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 9.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 3.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartFuseTest, testNonIntersecting)
{
    // Arrange
    _fuse->Base.setValue(_boxes[0]);
    _fuse->Tool.setValue(_boxes[2]);

    // Act
    _fuse->execute();
    Part::TopoShape ts = _fuse->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 12.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 5.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartFuseTest, testTouching)
{
    // Arrange
    _fuse->Base.setValue(_boxes[0]);
    _fuse->Tool.setValue(_boxes[3]);

    // Act
    _fuse->execute();
    Part::TopoShape ts = _fuse->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 12.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 4.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartFuseTest, testAlmostTouching)
{
    // Arrange
    _fuse->Base.setValue(_boxes[0]);
    _fuse->Tool.setValue(_boxes[4]);

    // Act
    _fuse->execute();
    Part::TopoShape ts = _fuse->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_FLOAT_EQ(volume, 12.0);  // Use FLOAT to limit precision to 1E07 rather than 1E15
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_FLOAT_EQ(bb.MaxY, 4.0);  // Use FLOAT to limit precision to 1E07 rather than 1E15
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartFuseTest, testBarelyIntersecting)
{
    // Arrange
    _fuse->Base.setValue(_boxes[0]);
    _fuse->Tool.setValue(_boxes[5]);  // NOLINT magic number

    // Act
    _fuse->execute();
    Part::TopoShape ts = _fuse->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    double target = 12 - PartTestHelpers::minimalDistance * 3;  // NOLINT 3 dimensions in a Volume
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    // Using FLOAT, not DOUBLE here so test library comparison is of reasonable precision 1e07
    // rather than 1e15 See
    // https://google.github.io/googletest/reference/assertions.html#floating-point
    EXPECT_FLOAT_EQ(volume, target);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 4.0 - PartTestHelpers::minimalDistance);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartFuseTest, testMustExecute)
{
    // Assert initially we don't need to execute
    EXPECT_FALSE(_fuse->mustExecute());
    // Act to change one property
    _fuse->Base.setValue(_boxes[0]);
    // Assert we still can't execute
    EXPECT_FALSE(_fuse->mustExecute());
    // Act to complete the properties we need
    _fuse->Tool.setValue(_boxes[1]);
    // Assert that we now must execute
    EXPECT_TRUE(_fuse->mustExecute());
    // Act to execute
    _doc->recompute();
    // Assert we don't need to execute anymore
    EXPECT_FALSE(_fuse->mustExecute());
}

TEST_F(FeaturePartFuseTest, testGetProviderName)
{
    // Act
    _fuse->execute();
    const char* name = _fuse->getViewProviderName();
    // Assert
    EXPECT_STREQ(name, "PartGui::ViewProviderBoolean");
}

TEST_F(FeaturePartFuseTest, testRefine)
{
    // Arrange
    _fuse->Base.setValue(_boxes[0]);
    _fuse->Tool.setValue(_boxes[1]);
    _fuse->Refine.setValue(false);
    // Act
    _fuse->execute();
    Part::TopoShape ts = _fuse->Shape.getValue();
    std::vector<Part::TopoShape> subs = ts.getSubTopoShapes(TopAbs_FACE);  // TopAbs_WIRE alternate
                                                                           // approach
    // Assert two boxes, plus redundant faces at the joint.
    EXPECT_EQ(subs.size(), 14);
    // 14 Faces
    // 28 Edges
    // 16 Vertices
    // -----------
    // 58 Elements
    EXPECT_EQ(_fuse->Shape.getShape().getElementMapSize(), 58);
    // Act
    _fuse->Refine.setValue(true);
    _fuse->execute();
    ts = _fuse->Shape.getValue();
    subs = ts.getSubTopoShapes(TopAbs_FACE);
    // Assert we now just have one big box
    EXPECT_EQ(subs.size(), 6);
    // 6 Faces
    // 12 Edges
    // 8 Vertices
    // -----------
    // 58 Elements
    EXPECT_EQ(_fuse->Shape.getShape().getElementMapSize(), 26);
}

// See FeaturePartCommon.cpp for a history test.  It would be exactly the same and redundant here.

// FoamCAD BUG-2478: a propeller hub and its three 40-degree blades. Their fuse is valid (16 faces), but
// BRepBuilderAPI_RefineModel merges it into an invalid 15-face solid 133.5 mm3 short. With Refine on, the feature must
// keep the valid unrefined result, leave Refine on, and say so in RefineSkipped.
TEST_F(FeaturePartFuseTest, testRefineInvalidKeepsUnrefined)
{
    // Arrange
    std::string testPath = App::Application::getHomePath() + "/tests/brepfiles/";
    auto hub = _doc->addObject<Part::ImportBrep>();
    hub->FileName.setValue(testPath + "bug2478_hub.brep");
    hub->execute();
    auto blades = _doc->addObject<Part::ImportBrep>();
    blades->FileName.setValue(testPath + "bug2478_blades.brep");
    blades->execute();
    _multiFuse->Shapes.setValues(std::vector<App::DocumentObject*> {hub, blades});
    _multiFuse->Refine.setValue(false);
    // Act
    _multiFuse->execute();
    TopoDS_Shape unrefined = _multiFuse->Shape.getValue();
    // Assert
    EXPECT_TRUE(BRepCheck_Analyzer(unrefined).IsValid());
    EXPECT_EQ(_multiFuse->Shape.getShape().getSubTopoShapes(TopAbs_FACE).size(), 16);
    EXPECT_NEAR(PartTestHelpers::getVolume(unrefined), 23056.4918, 1e-3);
    EXPECT_FALSE(_multiFuse->RefineSkipped.getValue());
    // Act
    _multiFuse->Refine.setValue(true);
    _multiFuse->execute();
    TopoDS_Shape result = _multiFuse->Shape.getValue();
    // Assert: the unrefined result, still valid, Refine kept on and the skip reported
    EXPECT_TRUE(BRepCheck_Analyzer(result).IsValid());
    EXPECT_EQ(_multiFuse->Shape.getShape().getSubTopoShapes(TopAbs_FACE).size(), 16);
    EXPECT_NEAR(PartTestHelpers::getVolume(result), 23056.4918, 1e-3);
    EXPECT_TRUE(_multiFuse->Refine.getValue());
    EXPECT_TRUE(_multiFuse->RefineSkipped.getValue());
}

// FoamCAD BUG-2478: a refine that is sound is still applied, and RefineSkipped stays false.
TEST_F(FeaturePartFuseTest, testRefineSoundIsApplied)
{
    // Arrange
    _multiFuse->Shapes.setValues(std::vector<App::DocumentObject*> {_boxes[0], _boxes[1]});
    _multiFuse->Refine.setValue(true);
    // Act
    _multiFuse->execute();
    // Assert one big box
    EXPECT_EQ(_multiFuse->Shape.getShape().getSubTopoShapes(TopAbs_FACE).size(), 6);
    EXPECT_FALSE(_multiFuse->RefineSkipped.getValue());
}

// FoamCAD BUG-2535: MultiFuse refined its fuse result in place. That result shares the operands' untouched edges and
// vertices, and the face uniter's ShapeFix rewrote their tolerances, so recomputing a MultiFuse damaged its input
// bodies (a healed pavilion body went 0.0102 -> 4.07e7 mm). The refine now runs on a topology copy: no edge or vertex
// of the refined result is an operand's, and the operands keep their tolerances.
TEST_F(FeaturePartFuseTest, testRefineLeavesOperandsUntouched)
{
    // Arrange
    _multiFuse->Shapes.setValues(std::vector<App::DocumentObject*> {_boxes[0], _boxes[1]});
    _multiFuse->Refine.setValue(true);
    TopTools_IndexedMapOfShape operands;
    std::vector<double> before;
    for (auto* box : {_boxes[0], _boxes[1]}) {
        TopExp::MapShapes(box->Shape.getValue(), TopAbs_EDGE, operands);
        TopExp::MapShapes(box->Shape.getValue(), TopAbs_VERTEX, operands);
    }
    for (int i = 1; i <= operands.Extent(); ++i) {
        const TopoDS_Shape& s = operands(i);
        before.push_back(
            s.ShapeType() == TopAbs_EDGE ? BRep_Tool::Tolerance(TopoDS::Edge(s))
                                         : BRep_Tool::Tolerance(TopoDS::Vertex(s))
        );
    }
    // Act
    _multiFuse->execute();
    // Assert: refined (one box), sharing nothing with the operands, which kept their tolerances
    const TopoDS_Shape result = _multiFuse->Shape.getValue();
    EXPECT_EQ(_multiFuse->Shape.getShape().getSubTopoShapes(TopAbs_FACE).size(), 6);
    EXPECT_FALSE(_multiFuse->RefineSkipped.getValue());
    TopTools_IndexedMapOfShape mine;
    TopExp::MapShapes(result, TopAbs_EDGE, mine);
    TopExp::MapShapes(result, TopAbs_VERTEX, mine);
    for (int i = 1; i <= mine.Extent(); ++i) {
        EXPECT_FALSE(operands.Contains(mine(i))) << "result sub-shape " << i << " is an operand's";
    }
    for (int i = 1; i <= operands.Extent(); ++i) {
        const TopoDS_Shape& s = operands(i);
        const double now = s.ShapeType() == TopAbs_EDGE ? BRep_Tool::Tolerance(TopoDS::Edge(s))
                                                        : BRep_Tool::Tolerance(TopoDS::Vertex(s));
        EXPECT_EQ(now, before[i - 1]) << "operand sub-shape " << i;
    }
}
