#!/usr/bin/env python3

# test script for DrawViewDetail
# creates a page, a view and a detail view


import FoamApp
import unittest
from .TechDrawTestUtilities import createPageWithSVGTemplate, wait_for_threads

class DrawViewDetailTest(unittest.TestCase):
    def setUp(self):
        """Creates a page"""
        FoamApp.newDocument("TDPart")
        FoamApp.setActiveDocument("TDPart")
        FoamApp.ActiveDocument = FoamApp.getDocument("TDPart")

        FoamApp.ActiveDocument.addObject("Part::Box", "Box")

        self.page = createPageWithSVGTemplate()
        self.page.Scale = 5.0
        # page.ViewObject.show()    # unit tests run in console mode
        print("DrawViewDetail test: page created")

        self.view = FoamApp.ActiveDocument.addObject("TechDraw::DrawViewPart", "View")
        self.page.addView(self.view)
        FoamApp.ActiveDocument.View.Source = [FoamApp.ActiveDocument.Box]
        FoamApp.ActiveDocument.recompute()

        #wait for threads to complete before checking result
        wait_for_threads(2000)
        print("DrawViewDetail test: view created")

    def tearDown(self):
        print("DrawViewDetail test finished")
        FoamApp.closeDocument("TDPart")

    def testMakeDrawViewPart(self):
        """Tests if a view can be added to page"""
        print("testing DrawViewDetail")

        detail = FoamApp.ActiveDocument.addObject(
            "TechDraw::DrawViewDetail", "Detail"
        )
        detail.BaseView = self.view
        detail.Direction = self.view.Direction
        detail.XDirection = self.view.XDirection
        self.page.addView(detail)
        FoamApp.ActiveDocument.recompute()
        print("DrawViewDetail test: Detail created")

        #wait for threads to complete before checking result
        wait_for_threads(2000)

        edges = detail.getVisibleEdges()

        self.assertEqual(len(edges), 4, "DrawViewDetail has wrong number of edges")
        self.assertTrue("Up-to-date" in detail.State, "DrawViewDetail is not Up-to-date")

if __name__ == "__main__":
    unittest.main()
