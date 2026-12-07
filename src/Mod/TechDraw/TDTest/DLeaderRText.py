#!/usr/bin/env python3

# test script for TechDraw module
# creates a page and a view
# adds 1 leader to view1
# adds 1 RTA to leader1


import FoamApp
import os


def DLeaderTest():
    path = os.path.dirname(os.path.abspath(__file__))
    print("TDLead path: " + path)
    templateFileSpec = path + "/TestTemplate.svg"
    myHTMLText = """<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.0//EN" "http://www.w3.org/TR/REC-html40/strict.dtd">
<html><head><meta name="qrichtext" content="1" /><style type="text/css">
p, li { white-space: pre-wrap; }
</style></head><body style=" font-family:'Sans Serif'; font-size:9pt; font-weight:400; font-style:normal;">
<p style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px;"><span style=" font-size:14pt; color:#ff0000;">Some Rich Text for testing.</span></p></body></html>"""

    FoamApp.newDocument("TDLead")
    FoamApp.setActiveDocument("TDLead")
    FoamApp.ActiveDocument = FoamApp.getDocument("TDLead")

    # make source feature
    FoamApp.ActiveDocument.addObject("Part::Box", "Box")

    # make a page
    page = FoamApp.ActiveDocument.addObject("TechDraw::DrawPage", "Page")
    FoamApp.ActiveDocument.addObject("TechDraw::DrawSVGTemplate", "Template")
    FoamApp.ActiveDocument.Template.Template = templateFileSpec
    FoamApp.ActiveDocument.Page.Template = FoamApp.ActiveDocument.Template
    page.Scale = 5.0
    # page.ViewObject.show()   # unit tests run in console mode

    # make Views
    view1 = FoamApp.ActiveDocument.addObject("TechDraw::DrawViewPart", "View")
    FoamApp.ActiveDocument.View.Source = [FoamApp.ActiveDocument.Box]
    rc = page.addView(view1)
    view1.X = 148
    view1.Y = 105
    FoamApp.ActiveDocument.recompute()

    # make leader
    print("making leader")
    leaderObj = FoamApp.ActiveDocument.addObject(
        "TechDraw::DrawLeaderLine", "DrawLeaderLine"
    )
    leaderObj.LeaderParent = view1
    p0 = FoamApp.Vector(0.0, 0.0, 0.0)
    p1 = FoamApp.Vector(100.0, -100.0, 0.0)
    p2 = FoamApp.Vector(500.0, -100.0, 0.0)
    leaderObj.WayPoints = [p0, p1, p2]
    leaderObj.StartSymbol = 0
    leaderObj.EndSymbol = 4
    print("adding leader to page")
    page.addView(leaderObj)
    leaderObj.X = 5
    leaderObj.Y = 5
    print("finished leader")

    # make RTA
    print("making RTA")
    blockObj = FoamApp.ActiveDocument.addObject(
        "TechDraw::DrawRichAnno", "DrawRichAnno"
    )
    page.addView(blockObj)
    blockObj.AnnoParent = leaderObj
    blockObj.X = 5
    blockObj.Y = 5
    blockObj.AnnoText = myHTMLText

    FoamApp.ActiveDocument.recompute()

    rc = False
    if ("Up-to-date" in leaderObj.State) and ("Up-to-date" in blockObj.State):
        rc = True

    FoamApp.closeDocument("TDLead")
    return rc


if __name__ == "__main__":
    DLeaderTest()
