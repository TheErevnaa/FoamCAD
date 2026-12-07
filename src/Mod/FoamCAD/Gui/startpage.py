# SPDX-License-Identifier: LGPL-2.1-or-later
"""A quiet FoamCAD landing page within the native Start view lifecycle."""

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def install(window):  # pragma: no cover - GUI integration
    from PySide import QtCore, QtWidgets
    import FoamGui
    from .native_tasks import run_command
    if hasattr(window, '_foamcad_start_page_timer'):
        return window._foamcad_start_page_timer
    import os
    try:
        from . import onboarding
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import onboarding  # type: ignore[no-redef]
    onboarding.install(window)  # D-06 open observer, D-07 first-run maximise

    def decorate():
        view = window.findChild(QtWidgets.QWidget, 'StartView')
        if view is None or getattr(view, '_foamcad_welcome', None) is not None:
            return
        stack = view.findChild(QtWidgets.QStackedWidget)
        if stack is None:
            return
        page = QtWidgets.QWidget(stack)
        page.setObjectName('FoamCADWelcome')
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(48, 36, 48, 36)
        layout.addStretch()
        heading = QtWidgets.QLabel(tr('FoamCAD'), page)
        font = heading.font()
        font.setPointSize(28)
        heading.setFont(font)
        layout.addWidget(heading)
        description = QtWidgets.QLabel(tr('Create and edit models. Prepare clean fluid domains.'), page)
        description.setWordWrap(True)
        layout.addWidget(description)
        actions = QtWidgets.QHBoxLayout()
        for label, command in (('New project', 'FoamCAD_DocCreate'), ('Open model', 'Std_Open')):
            button = QtWidgets.QPushButton(tr(label), page)
            button.clicked.connect(lambda _checked=False, name=command: run_command(name))
            actions.addWidget(button)
        recent = QtWidgets.QPushButton(tr('Recent files'), page)
        recent.clicked.connect(lambda: stack.setCurrentIndex(1))
        actions.addWidget(recent)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addWidget(QtWidgets.QLabel(tr('Select a face to draw on it, or choose a modeling tool.'), page))
        # D-07: learning links and FoamCAD's own sample models.
        learn = QtWidgets.QHBoxLayout()
        learn.setObjectName('FoamCADWelcomeLearn')
        for label, command in (('Quick start', 'FoamCAD_QuickStart'), ('Find command (S)', 'FoamCAD_CommandSearch'),
                               ('Keyboard shortcuts', 'FoamCAD_KeyboardShortcuts')):
            button = QtWidgets.QPushButton(tr(label), page)
            button.clicked.connect(lambda _checked=False, name=command: FoamGui.runCommand(name))
            learn.addWidget(button)
        news = QtWidgets.QPushButton(tr("What's new"), page)
        news.clicked.connect(lambda: onboarding.show_whats_new(window))
        learn.addWidget(news)
        learn.addStretch()
        layout.addLayout(learn)
        found = onboarding.samples(onboarding.examples_dir())
        if found:
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel(tr('Samples:'), page))
            for path in found:
                button = QtWidgets.QPushButton(os.path.basename(path), page)
                button.setFlat(True)
                button.clicked.connect(lambda _checked=False, p=path: onboarding.open_sample(p))
                row.addWidget(button)
            row.addStretch()
            layout.addLayout(row)
        layout.addStretch()
        attribution = QtWidgets.QLabel(tr('FoamCAD is a modified distribution based on FreeCAD.'), page)
        attribution.setWordWrap(True)
        layout.addWidget(attribution)
        index = stack.addWidget(page)
        documents = stack.widget(1)
        if documents is not None and isinstance(documents.layout(), QtWidgets.QBoxLayout):
            back = QtWidgets.QPushButton(tr('Back to FoamCAD'), documents)
            back.clicked.connect(lambda: stack.setCurrentIndex(index))
            documents.layout().insertWidget(0, back)
        stack.setCurrentIndex(index)
        view._foamcad_welcome = page

    timer = QtCore.QTimer(window)
    timer.timeout.connect(decorate)
    timer.start(250)
    from .idle_gate import manage  # BUG-2525: asleep while idle; the Start view opening is activity
    manage(timer)
    window._foamcad_start_page_timer = timer
    decorate()
    return timer
