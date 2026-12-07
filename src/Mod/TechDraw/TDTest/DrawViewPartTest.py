#!/usr/bin/env python3

# basic test script for TechDraw module
# creates a page and 1 view


import FoamApp
import unittest
from .TechDrawTestUtilities import createPageWithSVGTemplate, wait_for_threads

class DrawViewPartTest(unittest.TestCase):
    def setUp(self):
        """Creates a page"""
        FoamApp.newDocument("TDPart")
        FoamApp.setActiveDocument("TDPart")
        FoamApp.ActiveDocument = FoamApp.getDocument("TDPart")

        FoamApp.ActiveDocument.addObject("Part::Box", "Box")

        self.page = createPageWithSVGTemplate()
        self.page.Scale = 5.0
        # page.ViewObject.show()    # unit tests run in console mode
        print("DrawViewPart test: page created")

    def tearDown(self):
        print("DrawViewPart test finished")
        FoamApp.closeDocument("TDPart")

    def testMakeDrawViewPart(self):
        """Tests if a view can be added to page"""
        print("testing DrawViewPart")
        view = FoamApp.ActiveDocument.addObject("TechDraw::DrawViewPart", "View")
        self.page.addView(view)
        FoamApp.ActiveDocument.View.Source = [FoamApp.ActiveDocument.Box]
        FoamApp.ActiveDocument.recompute()

        #wait for threads to complete before checking result
        wait_for_threads(2000)

        edges = view.getVisibleEdges()
        self.assertEqual(len(edges), 4, "DrawViewPart has wrong number of edges")
        self.assertTrue("Up-to-date" in view.State, "DrawViewPart is not Up-to-date")

    def testDecorateCosmeticLine(self):
        """Decorates a cosmetic edge and checks its format."""
        view = FoamApp.ActiveDocument.addObject("TechDraw::DrawViewPart", "View")
        self.page.addView(view)
        view.Source = [FoamApp.ActiveDocument.Box]
        FoamApp.ActiveDocument.recompute()
        wait_for_threads(2000)

        edgeName = f"Edge{len(view.getVisibleEdges())}"
        tag = view.makeCosmeticLine(FoamApp.Vector(0, 0, 0), FoamApp.Vector(10, 10, 0))
        self.assertEqual(view.getCosmeticEdgeBySelection(edgeName).Tag, tag)

        lineNumber = 8
        weight = 0.75
        color = (0.25, 0.5, 0.75, 0.5)
        visible = False
        view.decorateLine(edgeName, lineNumber, weight, color, visible)
        lineFormat = view.getCosmeticEdgeBySelection(edgeName).Format
        self.assertEqual(lineFormat["style"], 0)
        self.assertAlmostEqual(lineFormat["weight"], weight)
        self.assertEqual(lineFormat["color"], color)
        self.assertEqual(lineFormat["visible"], visible)
        self.assertEqual(len(view.GeomFormats), 0)

if __name__ == "__main__":
    unittest.main()
