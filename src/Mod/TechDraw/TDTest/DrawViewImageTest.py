

import FoamApp
import os
import unittest
from .TechDrawTestUtilities import createPageWithSVGTemplate


class DrawViewImageTest(unittest.TestCase):
    def setUp(self):
        """Creates a page"""
        FoamApp.newDocument("TDAnno")
        FoamApp.setActiveDocument("TDAnno")
        FoamApp.ActiveDocument = FoamApp.getDocument("TDAnno")
        self.page = createPageWithSVGTemplate()

    def tearDown(self):
        FoamApp.closeDocument("TDAnno")

    def testMakeImage(self):
        """Tests if an image can be added to page"""
        path = os.path.dirname(os.path.abspath(__file__))
        imageFileSpec = path + "/TestImage.png"
        img = FoamApp.ActiveDocument.addObject("TechDraw::DrawViewImage", "TestImage")
        img.ImageFile = imageFileSpec
        self.page.addView(img)

        FoamApp.ActiveDocument.recompute()

        self.assertTrue("Up-to-date" in img.State)


if __name__ == "__main__":
    unittest.main()
