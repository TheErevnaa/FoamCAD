#!/usr/bin/env python3


import FoamApp
import os
import unittest


class DrawHatchTest(unittest.TestCase):
    def setUp(self):
        """Creates a page and view"""
        self.path = os.path.dirname(os.path.abspath(__file__))
        print("TDHatch path: " + self.path)
        templateFileSpec = self.path + "/TestTemplate.svg"

        FoamApp.newDocument("TDHatch")
        FoamApp.setActiveDocument("TDHatch")
        FoamApp.ActiveDocument = FoamApp.getDocument("TDHatch")

        # make source feature
        box = FoamApp.ActiveDocument.addObject("Part::Box", "Box")

        # make a page
        self.page = FoamApp.ActiveDocument.addObject("TechDraw::DrawPage", "Page")
        FoamApp.ActiveDocument.addObject("TechDraw::DrawSVGTemplate", "Template")
        FoamApp.ActiveDocument.Template.Template = templateFileSpec
        FoamApp.ActiveDocument.Page.Template = FoamApp.ActiveDocument.Template
        self.page.Scale = 5.0
        # page.ViewObject.show()  #unit tests run in console mode

        # make Views
        self.view = FoamApp.ActiveDocument.addObject("TechDraw::DrawViewPart", "View")
        FoamApp.ActiveDocument.View.Source = [box]
        self.page.addView(self.view)
        FoamApp.ActiveDocument.recompute()

    def tearDown(self):
        FoamApp.closeDocument("TDHatch")

    def testMakeHatchCase(self):
        """Tests if hatch area can be added to view"""
        # make hatch
        print("making hatch")
        hatch = FoamApp.ActiveDocument.addObject("TechDraw::DrawHatch", "Hatch")
        hatch.Source = (self.view, ["Face0"])
        hatchFileSpec = self.path + "/TestHatch.svg"
        # comment out to use default from preferences
        hatch.HatchPattern = (
            hatchFileSpec
        )
        print("finished hatch")
        FoamApp.ActiveDocument.recompute()

        self.assertTrue("Up-to-date" in hatch.State)


if __name__ == "__main__":
    unittest.main()
