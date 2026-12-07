# SPDX-License-Identifier: LGPL-2.1-or-later
"""Synthetic recorder qualification, explicitly not a human usability study."""
import json
import os
from pathlib import Path


def main():
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets
    from Gui import usability_session
    import tempfile
    output = Path(os.environ.get('FOAMCAD_USABILITY_OUT') or tempfile.mkdtemp(prefix='foamcad-usability-'))
    session = usability_session.start(output, evidence_kind='synthetic_harness')
    window = FoamGui.getMainWindow()
    probe = QtWidgets.QWidget(window)
    probe.setObjectName('UsabilityHarnessProbe')
    probe.resize(100, 100)
    probe.show()
    try:
        session.begin()
        events = ((QtCore.QEvent.Type.MouseButtonPress, 10, 10),
                  (QtCore.QEvent.Type.MouseMove, 30, 40),
                  (QtCore.QEvent.Type.MouseButtonRelease, 30, 40))
        for timestamp, (kind, x, y) in enumerate(events, 1):
            button = (QtCore.Qt.MouseButton.NoButton if kind == QtCore.QEvent.Type.MouseMove
                      else QtCore.Qt.MouseButton.LeftButton)
            buttons = (QtCore.Qt.MouseButton.NoButton if kind == QtCore.QEvent.Type.MouseButtonRelease
                       else QtCore.Qt.MouseButton.LeftButton)
            local = QtCore.QPointF(x, y)
            global_pos = QtCore.QPointF(probe.mapToGlobal(QtCore.QPoint(x, y)))
            event = QtGui.QMouseEvent(kind, local, global_pos, button, buttons,
                                     QtCore.Qt.KeyboardModifier.NoModifier)
            event.setTimestamp(timestamp)
            QtWidgets.QApplication.sendEvent(probe, event)
        assert session.metrics.clicks == 1 and session.metrics.drags == 1
        print('[PASS] application event filter counts one synthetic click and drag')
        session.finish()
        report = json.loads((output/session.filename).read_text())
        assert report['evidence_kind'] == 'synthetic_harness'
        assert report['records'][0]['metrics']['synthetic_events'] >= 3
        assert report['records'][0]['participant_ease'] is None
        print('[PASS] saved result separates synthetic input from human ratings')
        assert window.grab().save(str(output/'usability-recorder.png'))
        print('[PASS] recorder screenshot saved')
        session.close()
        assert usability_session._SESSION is None
        print('[PASS] closing recorder removes active session')
    finally:
        probe.close()
        probe.deleteLater()
        session.close()


if __name__ in ('__main__', 'usability_gui_check') or globals().get('__spec__') is None:
    main()
