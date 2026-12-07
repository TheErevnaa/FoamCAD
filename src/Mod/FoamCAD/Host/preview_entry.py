# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fixed native entry point for disposable exact previews. No user code.

The child starts before its first request exists (D-02): it imports
everything, marks ``tmp/ready`` and serves ``tmp/request-<n>/`` as the host
places each one, answering in ``tmp/result-<n>.json``. Every request opens and
closes its own snapshot document and builds its own facade. It exits after
the idle time without a request, or once its lifetime is over.
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))


def remove_inbox(path):
    """Delete a served request's directory without ever ending the child over it.

    The request is answered by now. On Windows a scanner or indexer can hold a file of it for a moment
    (PermissionError); the child used to die here and the next request handed to it failed (BUG-316).
    Whatever cannot be removed is left to the host, which deletes the whole workspace with the child."""
    for attempt in range(5):
        shutil.rmtree(path, ignore_errors=True)
        if not Path(path).exists():
            return
        time.sleep(0.05 * (attempt + 1))


def close_opened(before):
    """BUG-4245: close the documents a request's links opened (the parts of an assembly snapshot).

    Kept open, the next request of this long-lived child resolved its links to those copies: a part edited and saved
    since then previewed in its old state, and a component following the part's new body ("M5#Pull") resolved to
    nothing ("Housing has no resolved source")."""
    import FoamApp
    for name in list(FoamApp.listDocuments()):
        if name not in before:
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001 - a document another one still needs closes with that one
                pass


def section_caps(request, cache):
    """BUG-2377: the section view's caps, read-only and without a document or facade.

    *request* names each body's BREP file and its change stamp; *cache* keeps the shapes of the last request
    (stamp -> shape), so dragging the plane over an unchanged model reads no geometry again."""
    import Part
    from foamcad.cad.section_cap import cap_brep
    caps, errors, keep = {}, {}, {}
    for body in request['bodies']:
        try:
            shape = cache.get(body['stamp'])
            if shape is None:
                shape = Part.Shape()
                shape.read(body['brep'])
            keep[body['stamp']] = shape
            caps[body['name']] = cap_brep(shape, tuple(request['normal']), float(request['offset']))
        except Exception as exc:  # noqa: BLE001 - one body that cannot be capped is still clipped
            errors[body['name']] = str(exc)[:300]
    cache.clear()
    cache.update(keep)
    return {'status': 'PLANNED', 'kind': 'section_cap', 'caps': caps, 'errors': errors, 'tag': request.get('tag'),
            'artifacts': []}


def read_binary(path):
    """BUG-2653: one shape the GUI wrote with ``exportBinary``."""
    import Part
    shape = Part.Shape()
    shape.importBinary(path)
    return shape


def _answer(number, payload):
    staged = Path('tmp/.result-%d.json' % number)
    staged.write_text(json.dumps(payload, allow_nan=False), encoding='utf-8')
    os.replace(staged, Path('tmp/result-%d.json' % number))  # the host reads a whole file


def main():
    import FoamApp
    # FoamCAD initialization can prepend an installed workbench and preload
    # its packages. This fixed worker must execute the requesting build.
    sys.path.insert(0, str(MODULE))
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]
    from foamcad.agent.codec import decode
    from foamcad.agent.persistence import restore
    from foamcad.revision.persistence import decode as decode_regions
    from foamcad.facade import Facade, Command, Actor, Source
    from foamcad.capability import CapabilityRegistry
    from foamcad.capability.modes import ModePolicy, BuildProfile, OperatingMode
    from foamcad.facade.preview import geometry_preview, GEOMETRY_COMMANDS, PLAN_COMMANDS
    from foamcad import cad, cfd, direct, naming, param, prep, publish
    capabilities = CapabilityRegistry.from_csv()
    # A process pays about 150 ms of one-time loading on its first document
    # open; pay it while waiting, on a throwaway document in tmp/.
    import Part
    warm = FoamApp.newDocument('FoamCADPreviewWarm', 'Warm', True, True)
    warm.addObject('Part::Feature', 'Warm').Shape = Part.makeBox(1, 1, 1)
    warm_path = str(Path('tmp/warm.foamcad').resolve())
    warm.saveAs(warm_path)
    FoamApp.closeDocument(warm.Name)
    FoamApp.closeDocument(FoamApp.openDocument(warm_path, True).Name)

    Path('tmp/ready').write_text('', encoding='utf-8')  # the host hands over only now
    born = last = time.monotonic()
    idle = float(os.environ.get('FOAMCAD_PREVIEW_IDLE_SECONDS', '30'))
    lifetime = float(os.environ.get('FOAMCAD_PREVIEW_LIFETIME_SECONDS', '300'))
    number = 0
    from foamcad.replica.spool import DirectoryWaiter
    waiter = DirectoryWaiter('tmp')  # BUG-2483: an idle child blocks in the OS until the host renames a request in
    caps = {}  # BUG-2377: section_cap shapes of the last request
    while True:
        inbox = Path('tmp/request-%d' % number)
        while not inbox.is_dir():  # the host renames a complete directory into place
            end = min(last+idle, born+lifetime)
            if time.monotonic() > end:
                return
            waiter.wait(min(1.0, end - time.monotonic() + 0.001) if waiter.os_wait else 0.002)
        started = time.monotonic()
        request = json.loads((inbox/'preview.json').read_text(encoding='utf-8'))
        if request.get('schema') == 1 and request.get('kind') == 'section_cap':
            payload = section_caps(request, caps)
            payload['compute_ms'] = (time.monotonic()-started)*1000
            _answer(number, payload)
            remove_inbox(inbox)
            last = time.monotonic()
            number += 1
            continue
        if request.get('schema') == 1 and request.get('kind') == 'shape_measure':
            from foamcad.query.measure_worker import measure  # BUG-2653: a query's measurements, off the GUI
            payload = measure(request, read_binary)
            payload['compute_ms'] = (time.monotonic()-started)*1000
            _answer(number, payload)
            remove_inbox(inbox)
            last = time.monotonic()
            number += 1
            continue
        if request.get('schema') != 1 or request['command_id'] not in GEOMETRY_COMMANDS | PLAN_COMMANDS:
            raise ValueError('Unsupported preview request')
        # The host admits one interactive worker at a time. Do not invent an
        # unrecognized FoamCAD preference for OCCT's internal thread count.
        graph, journal = restore(request['workflow'])
        policy_data = dict(request['policy'])
        policy_data['profile'] = BuildProfile(policy_data['profile'])
        policy_data['mode'] = OperatingMode(policy_data['mode'])
        policy_data['extensions'] = []
        before = set(FoamApp.listDocuments())
        doc = FoamApp.openDocument(str((inbox/'snapshot.foamcad').resolve()), True)
        opened = time.monotonic()
        try:
            facade = Facade(graph=graph, journal=journal, regions=decode_regions(request['regions']),
                            document=doc, capabilities=capabilities, policy=ModePolicy(**policy_data))
            for family in (cad, cfd, direct, naming, param, prep, publish):
                family.register_all(facade)
            result = geometry_preview(facade, Command(command_id=request['command_id'], actor=Actor.USER,
                                                     source=Source.GUI, expected_revision=facade.head,
                                                     idempotency_key='background-preview',
                                                     params=decode(request['params'])), _snapshot_owned=True)
            payload = {'status': result.status.value, 'command_id': result.command_id,
                       'message': result.message, 'warnings': result.warnings,
                       'artifacts': [{'kind': a.kind, 'path': a.path, 'payload': a.payload} for a in result.artifacts],
                       'compute_ms': (time.monotonic()-started)*1000, 'tag': request['tag'],
                       'idle_ms': (started-last)*1000, 'open_ms': (opened-started)*1000,
                       'runtime_module': str(MODULE)}
            # Transfer shared geometry once. The GUI builds one Coin node per key
            # and attaches it beneath each occurrence's independent transform.
            seen_geometry = set()
            for artifact in payload['artifacts']:
                data = artifact['payload']
                key = data.get('geometry_key')
                if artifact['kind'] == 'geometry-preview' and key:
                    if key in seen_geometry:
                        data.pop('inventor', None)
                    seen_geometry.add(key)
            staged = Path('tmp/.result-%d.json' % number)
            staged.write_text(json.dumps(payload, allow_nan=False), encoding='utf-8')
            os.replace(staged, Path('tmp/result-%d.json' % number))  # the host reads a whole file
        finally:
            FoamApp.closeDocument(doc.Name)
            close_opened(before)
        remove_inbox(inbox)
        last = time.monotonic()
        number += 1

if __name__ in ('__main__', 'preview_entry'):
    import traceback
    code = 0
    try:
        main()
    except Exception:
        traceback.print_exc()
        try:  # the host reads this into the failed preview's message: stderr is not kept
            Path('tmp/error.txt').write_text(traceback.format_exc(), encoding='utf-8')
        except OSError:
            pass
        code = 1
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
    if __name__ == 'preview_entry':
        os._exit(code)  # FoamCADCmd otherwise swallows script exceptions.
    raise SystemExit(code)
