# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native GUI regression for preview visibility restoration.

Run in the serialized FoamCAD GUI Python session. It creates two disposable
documents, makes no geometry commit, and closes both documents in ``finally``.
"""

import json
import uuid


def run():
    import FoamApp
    import FoamGui
    from pivy import coin
    from Gui import preview, preview_jobs

    original_cancel = preview_jobs.cancel
    original_overlay = preview._OVERLAY[0]
    manager = getattr(preview_jobs, '_MANAGER', None)
    if original_overlay is not None or (manager is not None and manager.current is not None):
        raise RuntimeError('Run overlay regression only after the current preview is cleared')
    documents = []
    root = node = None
    before_b = None
    b_switch = None
    try:
        # This fixture must not cancel a real preview job owned by the GUI.
        preview_jobs.cancel = lambda: None
        for suffix in ('A', 'B'):
            doc = FoamApp.newDocument('PreviewOverlay' + suffix + uuid.uuid4().hex[:8])
            documents.append(doc)
            doc.addObject('Part::Box', 'Visible')
            doc.addObject('Part::Box', 'Hidden')
            doc.recompute()
            doc.getObject('Hidden').ViewObject.Visibility = False

        a, b = documents
        FoamApp.setActiveDocument(b.Name)
        b_view = b.getObject('Visible').ViewObject
        b_switch = b_view.SwitchNode
        before_b = b_switch.whichChild.getValue()
        assert b_view.Visibility, 'Visible fixture must have Visibility=True'

        # A visible property can coexist with a hidden mode switch when the
        # native tree marks an object not showable. No FoamCAD overlay owns it.
        b_switch.whichChild = -1
        assert b_view.Visibility, 'Switch-only hiding must not alter Visibility'
        preview._OVERLAY[0] = None
        preview.clear()
        assert b_switch.whichChild.getValue() == -1, (
            'clear() changed an unowned, intentionally hidden switch'
        )

        FoamApp.setActiveDocument(a.Name)
        root = FoamGui.getDocument(a.Name).activeView().getSceneGraph()
        node = coin.SoSeparator()
        root.addChild(node)
        a_visible = a.getObject('Visible').ViewObject
        a_hidden = a.getObject('Hidden').ViewObject
        switches = [(view.SwitchNode, view.SwitchNode.whichChild.getValue())
                    for view in (a_visible, a_hidden)]
        assert switches[1][1] == -1 and not a_hidden.Visibility
        preview._OVERLAY[0] = (root, node, switches)
        for switch, _prior in switches:
            switch.whichChild = -1

        FoamApp.setActiveDocument(b.Name)
        preview.clear()
        assert preview._OVERLAY[0] is None
        assert all(switch.whichChild.getValue() == prior for switch, prior in switches), (
            'clear() failed to restore the exact visible/hidden prior mask in A'
        )
        assert b_switch.whichChild.getValue() == -1, (
            'clearing A overlay changed the current unrelated document B'
        )
        return {'status': 'PASS', 'checks': [
            'no-overlay unowned switch', 'cross-document isolation',
            'exact prior switch mask', 'intentionally hidden object',
        ]}
    finally:
        preview_jobs.cancel = original_cancel
        if root is not None and node is not None:
            try:
                root.removeChild(node)
            except Exception:
                pass
        preview._OVERLAY[0] = original_overlay
        if b_switch is not None and before_b is not None:
            try:
                b_switch.whichChild = before_b
            except Exception:
                pass
        for doc in reversed(documents):
            if doc.Name in FoamApp.listDocuments():
                FoamApp.closeDocument(doc.Name)


if __name__ in ('__main__', 'gui_preview_overlay_regression'):
    result = run()
    for label in result['checks']:
        print('[PASS] ' + label, flush=True)
    print(json.dumps(result, sort_keys=True), flush=True)
