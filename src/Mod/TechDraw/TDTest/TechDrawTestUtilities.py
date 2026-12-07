import FoamApp
import os

from PySide import QtCore


def createPageWithSVGTemplate(doc=None):
    """Returns a page with an SVGTemplate added on the ActiveDocument"""
    path = os.path.dirname(os.path.abspath(__file__))
    templateFileSpec = path + "/TestTemplate.svg"

    if not doc:
        doc = FoamApp.ActiveDocument

    page = doc.addObject("TechDraw::DrawPage", "Page")
    doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    doc.Template.Template = templateFileSpec
    doc.Page.Template = doc.Template
    return page


def wait_for_threads(ms):
    """Let a view's hidden-line thread finish (up to *ms*) before a test reads its result.

    BUG-4151: in the console (FoamCADCmd) there is no Qt application, so no event loop runs: QEventLoop.exec never
    returns and the timer meant to end it never starts. The views compute in the calling thread there (see
    DrawViewPart::buildGeometryObject), so there is nothing to wait for."""
    if QtCore.QCoreApplication.instance() is None:
        return
    loop = QtCore.QEventLoop()
    timer = QtCore.QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(ms)
    loop.exec_()
