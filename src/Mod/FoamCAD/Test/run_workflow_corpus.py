"""Generate inspectable native workflow fixtures: python script.py OUTPUT_DIRECTORY."""
import json
from pathlib import Path
import sys
import FoamApp
for module in tuple(sys.modules):
    if module == 'foamcad' or module.startswith('foamcad.'):
        del sys.modules[module]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.agent.examples import corpus
from foamcad.agent.workflow import WorkflowService
from foamcad.facade import Facade
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.capability import CapabilityRegistry
from foamcad.cad import register_all

output = Path(sys.argv[1]).resolve()
output.mkdir(parents=True, exist_ok=True)
records = []
for name, steps in corpus().items():
    doc = FoamApp.newDocument(name.replace(' ', ''))
    facade = Facade(graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_all(facade)
    directory = output / name.replace(' ', '-')
    service = WorkflowService(facade, output / (name.replace(' ', '-') + '-checkpoints'))
    before = service.checkpoint('Before creation')
    revision = str(facade.head)
    service.put(name, [step.to_dict() for step in steps], revision)
    result = service.run(name, revision)
    if not result['ok']:
        raise RuntimeError(result)
    service.checkpoint('Completed model')
    bundle = service.export_bundle(directory)
    final = doc.getObject(result['steps'][-1]['created'][-1]['identifier'])
    records.append({'name': name, 'result': result, 'bundle': bundle,
                    'final_shape_valid': final.Shape.isValid(), 'final_volume_mm3': final.Shape.Volume})
    FoamApp.closeDocument(doc.Name)
(output / 'results.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
print(json.dumps({'models': len(records), 'all_valid': all(r['final_shape_valid'] for r in records), 'directory': str(output)}))
