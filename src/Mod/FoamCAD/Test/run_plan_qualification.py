"""Reproducible CAD-only qualification, without desktop control or meshing.

python run_plan_qualification.py OUTPUT [--quick]
Normal campaign: ten repeats B01-B03, three B04-B06, each fresh native document.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time
import FoamApp
import Part
for module in tuple(sys.modules):
    if module == 'foamcad' or module.startswith('foamcad.'):
        del sys.modules[module]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.agent.examples import qualification_corpus
from foamcad.agent.workflow import WorkflowService
from foamcad.facade import Facade
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.capability import CapabilityRegistry
from foamcad.cad import register_all


def expected_volumes():
    segment = 9 * math.acos(2 / 3) - 2 * math.sqrt(5)
    car = 19200 + 17640 + 4480 + 2 * (math.pi * 9 * 42 + math.pi * 100 * 12
          - math.pi * 9 * 10 - 30 * (9 * math.pi - segment))
    return {'B01 House': 263775, 'B02 Airplane': 21396,
            'B03 Car fluid domain': 1800000 - car,
            'B06 Project housing': 192000 - 68 * 48 * 34 - 4 * math.pi * 40}


def run(output, quick=False, only=''):
    output.mkdir(parents=True, exist_ok=False)
    results = []
    golden = expected_volumes()
    for number, (name, steps) in enumerate(qualification_corpus().items()):
        if only and not name.startswith(only):
            continue
        repeats = 1 if quick else (10 if number < 3 else 3)
        baseline = None
        for repeat in range(repeats):
            record = {'model': name, 'repeat': repeat + 1, 'status': 'FAIL'}
            started = time.perf_counter()
            doc = FoamApp.newDocument('Qualification')
            doc.Label = name
            doc.UndoMode = 1
            directory = output / name.replace(' ', '-') / str(repeat + 1)
            directory.mkdir(parents=True)
            try:
                facade = Facade(graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=doc)
                register_all(facade)
                service = WorkflowService(facade, directory / 'checkpoints')
                revision = str(facade.head)
                service.put(name, [s.to_dict() for s in steps], revision)
                result = service.run(name, revision)
                record['execution'] = result
                if not result['ok']:
                    raise AssertionError(result['steps'][-1]['message'])
                final = doc.getObject(result['steps'][-1]['created'][-1]['identifier'])
                final_name = final.Name
                shape = final.Shape
                assert shape.isValid() and len(shape.Solids) == 1, 'Invalid final solid topology'
                volume = shape.Volume
                if name in golden:
                    assert abs(volume - golden[name]) < 1e-4, (volume, golden[name])
                if baseline is not None:
                    assert abs(volume - baseline) < 1e-6, 'Replay geometry drift'
                baseline = volume
                if number == 2:
                    # A real cavity: obstacle retained, intersection empty, volume balance exact.
                    assert final.Tool.Name == 'Car'
                    assert shape.common(doc.Car.Shape).Volume < 1e-6
                    assert abs(volume + doc.Car.Shape.Volume - doc.Enclosure.Shape.Volume) < 1e-5
                native = directory / 'model.foamcad'
                doc.saveAs(str(native))
                exchange = directory / 'model.step'
                Part.export([final], str(exchange))
                imported = Part.Shape()
                imported.read(str(exchange))
                # STEP reparameterizes trimmed analytic intersections. Check
                # at one part per million, with an absolute floor for tiny parts.
                tolerance = max(1e-4, abs(volume) * 1e-6)
                assert imported.isValid(), 'Invalid STEP round-trip topology'
                assert abs(imported.Volume - volume) < tolerance, ('STEP volume drift', imported.Volume, volume, tolerance)
                service.export_bundle(directory / 'bundle')
                record.update(status='PASS', volume_mm3=volume, solids=1, steps=len(steps),
                    native=str(native), step_roundtrip=True, step_volume_error_mm3=abs(imported.Volume-volume),
                    step_volume_tolerance_mm3=tolerance, native_sha256=hashlib.sha256(native.read_bytes()).hexdigest())
            except Exception as exc:
                record['error'] = str(exc)
            finally:
                FoamApp.closeDocument(doc.Name)
            if record['status'] == 'PASS':
                reopened = FoamApp.openDocument(record['native'])
                try:
                    restored = reopened.getObject(final_name)
                    assert restored.Shape.isValid() and abs(restored.Shape.Volume - record['volume_mm3']) < 1e-5
                    assert getattr(reopened, 'FoamCADWorkflow', ''), 'Missing saved authoring history'
                    record['native_reopen'] = True
                except Exception as exc:
                    record.update(status='FAIL', error=str(exc))
                finally:
                    FoamApp.closeDocument(reopened.Name)
            record['seconds'] = time.perf_counter() - started
            results.append(record)
            (output / 'results.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
            print(json.dumps({k: v for k, v in record.items() if k != 'execution'}), flush=True)
            if record['status'] != 'PASS':
                break
    return all(r['status'] == 'PASS' for r in results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    parser.add_argument('--quick', action='store_true')
    parser.add_argument('--only', default='')
    args = parser.parse_args()
    sys.exit(0 if run(args.output.resolve(), args.quick, args.only) else 1)
