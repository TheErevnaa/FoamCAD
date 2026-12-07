"""Native feature edits and checkpoint restoration on all six MCP models.

This exercises model/history behavior, not physical GUI input.
"""
import json
import sys
from pathlib import Path
import FoamApp
for name in tuple(sys.modules):
    if name == 'foamcad' or name.startswith('foamcad.') or name == 'Gui' or name.startswith('Gui.'):
        del sys.modules[name]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.history_observer import HistoryObserver
from foamcad.agent.persistence import load_from_document, save_to_document
from foamcad.agent.workflow import WorkflowService
from foamcad.facade import Facade
from foamcad.capability import CapabilityRegistry
from foamcad.semantic import RegionTable

root = Path(sys.argv[1])
output = root / (sys.argv[2] if len(sys.argv) > 2 else 'human-edit-models')
output.mkdir(exist_ok=False)
records = []
edits = [('B01-House', 'Base'), ('B02-Airplane', 'Fuselage'), ('B03-Car-fluid-domain', 'Cabin'),
         ('B04-T-manifold', 'Block'), ('B05-Transition-duct', 'Outer0'), ('B06-Project-housing', 'Blank')]
for name, feature in edits:
    source = root / 'mcp-six-models' / name / 'bundle/model.foamcad'
    doc = FoamApp.openDocument(str(source))
    graph, journal = load_from_document(doc)
    facade = Facade(document=doc, graph=graph, journal=journal, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    service = WorkflowService(facade, output / name / 'checkpoints')
    before = service.checkpoint('Before human edit')
    final_name = doc.Objects[-1].Name
    original_volume = doc.Objects[-1].Shape.Volume
    observer = HistoryObserver(lambda _: facade, persist=save_to_document)
    observer.state(doc)
    FoamApp.addDocumentObserver(observer)
    try:
        doc.UndoMode = 1
        history_count = len(journal)
        doc.openTransaction('Human dimension edit')
        obj = doc.getObject(feature)
        if feature == 'Outer0':
            obj.setDatum(8, FoamApp.Units.Quantity('42 mm'))
        elif feature == 'Cabin':
            obj.Height = obj.Height.Value + 1
        else:
            obj.Length = obj.Length.Value + 1
        doc.recompute()
        doc.commitTransaction()
        shape = doc.getObject(final_name).Shape
        assert shape.isValid() and len(shape.Solids) == 1, 'Invalid downstream geometry'
        edited_volume = shape.Volume
        assert abs(edited_volume-original_volume) > 1e-5, 'Downstream result did not change'
        assert len(journal) == history_count + 1, 'Native edit not recorded exactly once'
        path = output / name / 'human-edit.FCStd'
        doc.saveAs(str(path))
        service.restore_checkpoint(before['id'])
        restored = service.facade.document
        assert restored is not doc and abs(restored.getObject(final_name).Shape.Volume-original_volume) < 1e-6
        assert abs(doc.getObject(final_name).Shape.Volume-edited_volume) < 1e-6
        records.append({'model': name, 'status': 'PASS', 'native_edit_recorded': True,
            'before_volume_mm3': original_volume, 'after_volume_mm3': edited_volume,
            'restored_original': True, 'edited_branch_preserved': True, 'native': str(path)})
        FoamApp.closeDocument(restored.Name)
    finally:
        FoamApp.removeDocumentObserver(observer)
        FoamApp.closeDocument(doc.Name)
    (output / 'results.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
    print(json.dumps(records[-1]), flush=True)
    print('  [PASS] %s: native edit recorded, checkpoint restored' % name, flush=True)
