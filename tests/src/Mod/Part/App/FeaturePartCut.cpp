// SPDX-License-Identifier: LGPL-2.1-or-later

#include <gtest/gtest.h>

#include "Mod/Part/App/FeaturePartCut.h"
#include "Mod/Part/App/FeaturePartCommon.h"
#include "Mod/Part/App/FeaturePartFuse.h"
#include <src/App/InitApplication.h>

#include "PartTestHelpers.h"

#include <algorithm>
#include <cstdlib>
#include <thread>
#include <vector>

#include <OSD_Parallel.hxx>
#include <OSD_ThreadPool.hxx>

#include <BRepCheck_Analyzer.hxx>
#include <BRep_Tool.hxx>
#include <Geom_Curve.hxx>
#include <Geom_Surface.hxx>
#include <TopExp_Explorer.hxx>
#include <TopLoc_Location.hxx>
#include <TopoDS.hxx>

class FeaturePartCutTest: public ::testing::Test, public PartTestHelpers::PartTestHelperClass
{
protected:
    static void SetUpTestSuite()
    {
        tests::initApplication();
    }

    void SetUp() override
    {
        createTestDoc();
        _cut = _doc->addObject<Part::Cut>();
    }

    void TearDown() override
    {}

    Part::Cut* _cut = nullptr;  // NOLINT Can't be private in a test framework
};

TEST_F(FeaturePartCutTest, testIntersecting)
{
    // Arrange
    _cut->Base.setValue(_boxes[0]);
    _cut->Tool.setValue(_boxes[1]);

    // Act
    _cut->execute();
    Part::TopoShape ts = _cut->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 3.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartCutTest, testNonIntersecting)
{
    // Arrange
    _cut->Base.setValue(_boxes[0]);
    _cut->Tool.setValue(_boxes[2]);

    // Act
    _cut->execute();
    Part::TopoShape ts = _cut->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 6.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 2.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartCutTest, testTouching)
{
    // Arrange
    _cut->Base.setValue(_boxes[0]);
    _cut->Tool.setValue(_boxes[3]);

    // Act
    _cut->execute();
    Part::TopoShape ts = _cut->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 6.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 2.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartCutTest, testAlmostTouching)
{
    // Arrange
    _cut->Base.setValue(_boxes[0]);
    _cut->Tool.setValue(_boxes[4]);

    // Act
    _cut->execute();
    Part::TopoShape ts = _cut->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    Base::BoundBox3d bb = ts.getBoundBox();

    // Assert
    EXPECT_DOUBLE_EQ(volume, 6.0);
    // double check using bounds:
    EXPECT_DOUBLE_EQ(bb.MinX, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinY, 0.0);
    EXPECT_DOUBLE_EQ(bb.MinZ, 0.0);
    EXPECT_DOUBLE_EQ(bb.MaxX, 1.0);
    EXPECT_DOUBLE_EQ(bb.MaxY, 2.0);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartCutTest, testBarelyIntersecting)
{
    // Arrange
    _cut->Base.setValue(_boxes[0]);
    _cut->Tool.setValue(_boxes[5]);  // NOLINT magic number

    // Act
    _cut->execute();
    Part::TopoShape ts = _cut->Shape.getValue();
    double volume = PartTestHelpers::getVolume(ts.getShape());
    double target = 6 - PartTestHelpers::minimalDistance * 3;  // NOLINT 3 dimensions in a Volume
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
    EXPECT_DOUBLE_EQ(bb.MaxY, 2.0 - PartTestHelpers::minimalDistance);
    EXPECT_DOUBLE_EQ(bb.MaxZ, 3.0);
}

TEST_F(FeaturePartCutTest, testMustExecute)
{
    // Assert initially we don't need to execute
    EXPECT_FALSE(_cut->mustExecute());
    // Act to change one property
    _cut->Base.setValue(_boxes[0]);
    // Assert we still can't execute
    EXPECT_FALSE(_cut->mustExecute());
    // Act to complete the properties we need
    _cut->Tool.setValue(_boxes[1]);
    // Assert that we now must execute
    EXPECT_TRUE(_cut->mustExecute());
    // Act to execute
    _doc->recompute();
    // Assert we don't need to execute anymore
    EXPECT_FALSE(_cut->mustExecute());
}

TEST_F(FeaturePartCutTest, testGetProviderName)
{
    // Act
    _cut->execute();
    const char* name = _cut->getViewProviderName();
    // Assert
    EXPECT_STREQ(name, "PartGui::ViewProviderBoolean");
}

TEST_F(FeaturePartCutTest, testMapping)
{

    // Arrange
    _cut->Base.setValue(_boxes[0]);
    _cut->Tool.setValue(_boxes[1]);
    // Act
    _cut->execute();
    const Part::TopoShape& ts1 = _cut->Shape.getShape();
    // Assert
    EXPECT_EQ(ts1.getElementMap().size(), 26);
}

// FoamCAD BUG-2185: a recompute of the same feature that only toggles Refine reuses its last unrefined result;
// the Shape and element names are those of a fresh unrefined execute, and nothing is reused across features.
TEST_F(FeaturePartCutTest, testRefineToggleReusesUnrefinedResult)
{
    // Arrange
    _cut->Base.setValue(_boxes[0]);
    _cut->Tool.setValue(_boxes[1]);
    _cut->Refine.setValue(true);
    _cut->execute();
    _cut->Refine.setValue(false);
    _cut->execute();
    const Part::TopoShape first = _cut->Shape.getShape();
    // Act
    _cut->Refine.setValue(true);
    _cut->execute();
    _cut->Refine.setValue(false);
    _cut->execute();
    const Part::TopoShape again = _cut->Shape.getShape();
    auto fresh = _doc->addObject<Part::Cut>();
    fresh->Base.setValue(_boxes[0]);
    fresh->Tool.setValue(_boxes[1]);
    fresh->Refine.setValue(false);
    fresh->execute();
    const Part::TopoShape& expected = fresh->Shape.getShape();
    // Assert
    EXPECT_TRUE(again.getShape().IsPartner(first.getShape()));       // reused, not computed again
    EXPECT_FALSE(expected.getShape().IsPartner(first.getShape()));   // another feature computes its own
    EXPECT_EQ(again.dumpElementMap(), expected.dumpElementMap());
    EXPECT_DOUBLE_EQ(PartTestHelpers::getVolume(again.getShape()), 3.0);
    // a moved operand is a different input: computed again
    _boxes[1]->Placement.setValue(Base::Placement(Base::Vector3d(0.25, 0, 0), Base::Rotation()));
    _cut->execute();
    EXPECT_FALSE(_cut->Shape.getShape().getShape().IsPartner(first.getShape()));
}

// FoamCAD BUG-2461: a Part::Cut feature recompute runs on OCCT's default thread pool sized by the BUG-250 bound
// (FOAMCAD_OCCT_THREADS, else the logical cores clamped to 2..8), not on one thread per logical core.
TEST_F(FeaturePartCutTest, featureRecomputeUsesTheBoundedThreadPool)
{
    // Arrange
    int expected = 0;
    if (const char* text = std::getenv("FOAMCAD_OCCT_THREADS")) {
        expected = std::atoi(text);
    }
    if (expected <= 0) {
        const int logical = static_cast<int>(std::thread::hardware_concurrency());
        expected = std::max(2, std::min(logical > 0 ? logical : 4, 8));
    }
    _cut->Base.setValue(_boxes[0]);
    _cut->Tool.setValue(_boxes[1]);
    // Act
    _cut->execute();
    // Assert
    EXPECT_DOUBLE_EQ(PartTestHelpers::getVolume(_cut->Shape.getValue()), 3.0);
    EXPECT_EQ(OSD_ThreadPool::DefaultPool()->NbThreads(), expected);
    EXPECT_TRUE(OSD_Parallel::ToUseOcctThreads());
}

namespace
{
// Elementary items of the longest location a face's surface or an edge's curve is used under: what
// BRep_Tool::Surface / Curve compose, and what every Boolean pays for (FoamCAD BUG-2488).
int itemsOf(TopLoc_Location loc)
{
    int items = 0;
    for (; !loc.IsIdentity(); loc = loc.NextLocation()) {
        items += std::abs(loc.FirstPower());
    }
    return items;
}

int longestChain(const TopoDS_Shape& shape)
{
    int longest = 0;
    for (TopExp_Explorer xp(shape, TopAbs_FACE); xp.More(); xp.Next()) {
        TopLoc_Location loc;
        BRep_Tool::Surface(TopoDS::Face(xp.Current()), loc);
        longest = std::max(longest, itemsOf(loc));
    }
    for (TopExp_Explorer xp(shape, TopAbs_EDGE); xp.More(); xp.Next()) {
        TopLoc_Location loc;
        double first = 0.0;
        double last = 0.0;
        BRep_Tool::Curve(TopoDS::Edge(xp.Current()), loc, first, last);
        longest = std::max(longest, itemsOf(loc));
    }
    return longest;
}
}  // namespace

// FoamCAD BUG-2488: a chain of Cut features at the identity Placement over placed tools (the pavilion's
// ShellPerf0..8) no longer adds two identity locations per feature to the faces and edges it passes on.
TEST_F(FeaturePartCutTest, chainedCutsDoNotGrowLocationChains)
{
    // Arrange
    auto slab = _doc->addObject<Part::Box>();
    slab->Length.setValue(200.0);
    slab->Width.setValue(100.0);
    slab->Height.setValue(10.0);
    App::DocumentObject* previous = slab;
    std::vector<Part::Cut*> cuts;
    for (int k = 0; k < 6; ++k) {
        auto tool = _doc->addObject<Part::Box>();
        tool->Length.setValue(5.0);
        tool->Width.setValue(5.0);
        tool->Height.setValue(30.0);
        tool->Placement.setValue(Base::Placement(
            Base::Vector3d(10.0 + 25.0 * k, 50.0, -5.0),
            Base::Rotation(Base::Vector3d(0.0, 0.0, 1.0), 0.5)
        ));
        auto cut = _doc->addObject<Part::Cut>();
        cut->Base.setValue(previous);
        cut->Tool.setValue(tool);
        cuts.push_back(cut);
        previous = cut;
    }
    // Act
    _doc->recompute({cuts.back()});
    // Assert
    const TopoDS_Shape result = cuts.back()->Shape.getValue();
    const int first = longestChain(cuts.front()->Shape.getValue());
    const int last = longestChain(result);
    EXPECT_LT(last, 8);       // closure_health.CHAIN_LIMIT; build 2 reached 12 here
    EXPECT_EQ(last, first);   // and no growth along the chain
    EXPECT_NEAR(PartTestHelpers::getVolume(result), 198500.0, 1e-6 * 198500.0);  // 200x100x10 - 6 x 5x5x10
    // the bake-free fix leaves the element map alone: Face1 keeps its mapped name and the chain stays put when the
    // first Cut is recomputed again
    const auto face1 = Data::IndexedName::fromConst("Face", 1);
    const Data::MappedName name = cuts.back()->Shape.getShape().getMappedName(face1);
    EXPECT_FALSE(name.empty());
    cuts.front()->touch();
    _doc->recompute({cuts.back()});
    EXPECT_EQ(cuts.back()->Shape.getShape().getMappedName(face1), name);
    EXPECT_EQ(longestChain(cuts.back()->Shape.getValue()), last);
}

// FoamCAD BUG-2488 (2A r13): on a chain of placed Cut features every Placement is a genuine item that the next
// feature passes on (build 3: longest 1, 2, ... 6 after six). The result is baked once its chain reaches the
// limit, so twelve placed features stay below closure_health.CHAIN_LIMIT with the body unchanged.
TEST_F(FeaturePartCutTest, placedChainedCutsStayBounded)
{
    // Arrange
    auto slab = _doc->addObject<Part::Box>();
    slab->Length.setValue(400.0);
    slab->Width.setValue(100.0);
    slab->Height.setValue(10.0);
    App::DocumentObject* previous = slab;
    std::vector<Part::Cut*> cuts;
    for (int k = 0; k < 12; ++k) {
        auto tool = _doc->addObject<Part::Box>();
        tool->Length.setValue(5.0);
        tool->Width.setValue(5.0);
        tool->Height.setValue(30.0);
        tool->Placement.setValue(Base::Placement(
            Base::Vector3d(10.0 + 30.0 * k, 50.0, -5.0),
            Base::Rotation(Base::Vector3d(0.0, 0.0, 1.0), 0.5)
        ));
        auto cut = _doc->addObject<Part::Cut>();
        cut->Base.setValue(previous);
        cut->Tool.setValue(tool);
        cut->Placement.setValue(Base::Placement(Base::Vector3d(), Base::Rotation(Base::Vector3d(0.0, 0.0, 1.0), 1e-5 * (k + 1))));
        cuts.push_back(cut);
        previous = cut;
    }
    // Act
    _doc->recompute({cuts.back()});
    // Assert
    for (auto cut : cuts) {
        EXPECT_LT(longestChain(cut->Shape.getValue()), 8) << cut->getNameInDocument();
    }
    const TopoDS_Shape result = cuts.back()->Shape.getValue();
    EXPECT_NEAR(PartTestHelpers::getVolume(result), 400.0 * 100.0 * 10.0 - 12 * 250.0, 1e-6 * 400000.0);
    EXPECT_TRUE(BRepCheck_Analyzer(result).IsValid());
    EXPECT_FALSE(cuts.back()->Shape.getShape().getMappedName(Data::IndexedName::fromConst("Face", 1)).empty());
}

// FoamCAD BUG-2488 (2A r15): placed Part::MultiFuse and Part::MultiCommon chains grew the same way (1, 2, ... 10
// after ten); they share the Boolean's bake.
TEST_F(FeaturePartCutTest, placedChainedMultiFeaturesStayBounded)
{
    for (bool fuse : {true, false}) {
        // Arrange
        auto slab = _doc->addObject<Part::Box>();
        slab->Length.setValue(400.0);
        slab->Width.setValue(100.0);
        slab->Height.setValue(10.0);
        App::DocumentObject* previous = slab;
        std::vector<Part::Feature*> features;
        for (int k = 0; k < 12; ++k) {
            auto tool = _doc->addObject<Part::Box>();
            Part::Feature* feature = nullptr;
            if (fuse) {  // a post on the slab
                tool->Length.setValue(5.0);
                tool->Width.setValue(5.0);
                tool->Height.setValue(30.0);
                tool->Placement.setValue(Base::Placement(
                    Base::Vector3d(10.0 + 30.0 * k, 50.0, -5.0),
                    Base::Rotation(Base::Vector3d(0.0, 0.0, 1.0), 0.5)
                ));
                auto multi = _doc->addObject<Part::MultiFuse>();
                multi->Shapes.setValues({previous, tool});
                feature = multi;
            }
            else {  // the slab trimmed a little each time
                tool->Length.setValue(400.0 - 5.0 * (k + 1));
                tool->Width.setValue(120.0);
                tool->Height.setValue(30.0);
                tool->Placement.setValue(Base::Placement(Base::Vector3d(0.0, -10.0, -10.0), Base::Rotation()));
                auto multi = _doc->addObject<Part::MultiCommon>();
                multi->Shapes.setValues({previous, tool});
                feature = multi;
            }
            feature->Placement.setValue(
                Base::Placement(Base::Vector3d(), Base::Rotation(Base::Vector3d(0.0, 0.0, 1.0), 1e-5 * (k + 1)))
            );
            features.push_back(feature);
            previous = feature;
        }
        // Act
        _doc->recompute({features.back()});
        // Assert
        for (auto feature : features) {
            EXPECT_LT(longestChain(feature->Shape.getValue()), 8) << feature->getNameInDocument();
        }
        const TopoDS_Shape result = features.back()->Shape.getValue();
        const double expected = fuse ? 400.0 * 100.0 * 10.0 + 12 * 5.0 * 5.0 * 20.0 : 340.0 * 100.0 * 10.0;
        // the trims meet the slab turned by the Placements (7.8e-4 rad in all): first order, so 1e-3
        EXPECT_NEAR(PartTestHelpers::getVolume(result), expected, (fuse ? 1e-6 : 1e-3) * expected) << "fuse " << fuse;
        EXPECT_TRUE(BRepCheck_Analyzer(result).IsValid()) << "fuse " << fuse;
    }
}

// See FeaturePartCommon.cpp for a history test.  It would be exactly the same and redundant here.
