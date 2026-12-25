# SPDX-License-Identifier: LGPL-2.1-or-later
"""Edit saved dimensions through the same transient panel and facade boundary."""


def open_dimension(obj, property_name='Distance'):
    import FoamGui
    from .commands import invoke, preview
    from .i18n import tr
    from .options_host import OptionField, show_options
    kind = obj.getTypeIdOfProperty(property_name)
    field_kind = 'angle' if kind == 'App::PropertyAngle' else 'length'
    value = getattr(obj, property_name)
    value = float(getattr(value, 'Value', value))
    FoamGui.Selection.clearSelection()
    source = getattr(obj, 'Source', None) or getattr(obj, 'Base', None)
    targets = list(getattr(obj, 'Targets', ()))
    if source is not None and targets:
        FoamGui.Selection.addSelection(source.Document.Name, source.Name, targets[0])
    else:
        FoamGui.Selection.addSelection(obj)
    return show_options('Edit dimension', obj.Label,
        (OptionField('value', property_name, field_kind, value),),
        lambda values: invoke('CAD.FEATURE.SET', object=obj.Name, property=property_name, **values),
        preview=lambda values: preview('CAD.FEATURE.SET', object=obj.Name, property=property_name, **values),
        instructions=tr('Drag or enter a value. Done updates this feature and its dependents; Cancel keeps the original.'),
        prompt=tr('Drag or enter a value.'))


class ViewProviderPullResult:
    def __init__(self, view):
        view.Proxy = self
        self.attach(view)

    def attach(self, view):
        self.Object = view.Object

    def doubleClicked(self, view):
        open_dimension(view.Object)
        return True

    def getDisplayModes(self, view):
        return []

    def getDefaultDisplayMode(self):
        return 'Flat Lines'

    def onDelete(self, view, subelements):
        target = getattr(view.Object, 'TargetBody', None)
        if target is not None:
            target.Visibility = True
        return True

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass
