# SPDX-License-Identifier: LGPL-2.1-or-later
"""Durable, one-step-at-a-time execution on the CAD document owner thread.

Only an atomically replaced head manifest makes a candidate durable. A killed
worker's unacknowledged in-memory change is discarded on resume; receipts and
geometry always come from the same native file. No live GUI thread is driven.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import uuid
from .codec import decode, encode, resolve_step
from .errors import StaleRevision
from .job import JobManager, JobStep, append_run
from .persistence import PROPERTY, save_to_document


class HostLocked(ValueError):
    """BUG-2908: another MCP server holds this checkpoint directory."""


def acquire_host_lock(directory):
    """Hold one OS-released writer lease for a dedicated MCP checkpoint root."""
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    handle = (root / '.mcp-writer.lock').open('a+b')
    try:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise HostLocked(f'Another MCP host owns this checkpoint directory ({root}); stop that server, or start '
                         'this one with a different --checkpoints folder') from exc
    return handle


class Execution:
    def __init__(self, service):
        self.service = service

    def state(self):
        payload = getattr(self.service.facade.document, PROPERTY, '')
        return json.loads(payload).get('execution', {}) if payload else {}

    @property
    def root(self):
        if self.service.checkpoint_directory is None:
            raise ValueError('Durable execution requires a checkpoint directory')
        return self.service.checkpoint_directory / 'execution'

    def _commit(self, state):
        service = self.service
        from ..facade.dispatch import refuse_if_restoring
        refuse_if_restoring(service.facade.document, "execution checkpoint")  # BUG-086
        root = self.root
        root.mkdir(parents=True, exist_ok=True)
        save_to_document(service.facade, service.recipes)
        payload = json.loads(getattr(service.facade.document, PROPERTY))
        payload['execution'] = state
        setattr(service.facade.document, PROPERTY, json.dumps(payload, allow_nan=False))
        filename = uuid.uuid4().hex + '.foamcad'
        path = root / filename
        service.facade.document.saveCopy(str(path))
        with path.open('r+b') as handle:
            os.fsync(handle.fileno())
        receipt = {'file': filename, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                   'revision': str(service.facade.head), 'run_id': state['run_id']}
        temporary = root / (uuid.uuid4().hex + '.json')
        with temporary.open('w', encoding='utf-8') as handle:
            json.dump(receipt, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, root / 'head.json')

    def resume(self):
        root = self.root
        if not (root / 'head.json').is_file():  # BUG-3419: say so, not a raw "No such file" INTERNAL_FAILURE
            from .errors import CadApiError, ErrorCode
            raise CadApiError(ErrorCode.MISSING_REFERENCE, 'No durable execution to resume: none was begun with '
                              'this checkpoint directory (start one with execution_begin)')
        head = json.loads((root / 'head.json').read_text(encoding='utf-8'))
        path = (root / head['file']).resolve()
        if path.parent != root.resolve() or path.suffix not in ('.foamcad', '.FCStd'):
            raise ValueError('Invalid execution checkpoint path')
        if hashlib.sha256(path.read_bytes()).hexdigest() != head['sha256']:
            raise ValueError('Execution checkpoint checksum mismatch')
        self.service._open_native(path, label='Resumed workflow')
        return self.state()

    def begin(self, name, expected_revision):
        service = self.service
        recipe = service.recipe(name)
        if str(service.facade.head) != expected_revision or recipe['base_revision'] != expected_revision:
            # BUG-2905: the same STALE_REVISION code as every other stale expected_revision
            raise StaleRevision('Workflow revision conflict', expected_revision=expected_revision,
                                current_revision=str(service.facade.head), recipe_base=recipe['base_revision'])
        if self.state().get('status') in ('paused', 'ready'):
            raise ValueError('Finish or cancel the current execution before starting another')
        record = service.checkpoint('Before durable workflow')
        service.store.update(name, lambda latest: {**latest, 'checkpoints': latest.get('checkpoints', []) + [record]})
        state = {'run_id': str(uuid.uuid4()), 'name': name, 'steps': copy.deepcopy(recipe['steps']),
                 'next_step': 0, 'status': 'ready', 'revision': expected_revision,
                 'outputs': {}, 'receipts': {}, 'outcomes': []}
        self._commit(state)
        return state

    def control(self, action):
        state = self.state()
        if not state:
            raise ValueError('No execution is active')
        if action not in ('pause', 'continue', 'cancel'):
            raise ValueError('Control must be pause, continue or cancel')
        if state['status'] not in ('ready', 'paused'):
            raise ValueError('Execution has already stopped')
        state['status'] = {'pause': 'paused', 'continue': 'ready', 'cancel': 'cancelled'}[action]
        self._commit(state)
        return state

    def step(self, request_id, expected_revision):
        if not isinstance(request_id, str) or not request_id.strip():
            raise ValueError('A non-empty request_id is required')
        state = self.state()
        fingerprint = hashlib.sha256(json.dumps({'run_id': state.get('run_id'),
            'expected_revision': expected_revision}, sort_keys=True).encode()).hexdigest()
        old = state.get('receipts', {}).get(request_id)
        if old:
            if old['fingerprint'] != fingerprint:
                raise ValueError('Request ID reused with different inputs')
            return copy.deepcopy(old['result'])
        if state.get('status') != 'ready':
            raise ValueError('Execution is not ready; inspect its status')
        if expected_revision != state['revision'] or expected_revision != str(self.service.facade.head):
            raise StaleRevision('Workflow revision conflict', expected_revision=expected_revision,
                                current_revision=str(self.service.facade.head))
        index = state['next_step']
        step = JobStep.from_dict(state['steps'][index])
        step.params = resolve_step(step.command_id, step.params, decode(state['outputs']))
        result = JobManager(self.service.facade).run([step], expected_revision=expected_revision,
            job_id=state['run_id'] + '-' + str(index)).to_dict()
        state['outcomes'].append(result)
        self.service.store.update(state['name'], lambda latest: append_run(dict(latest), result))
        state['revision'] = str(self.service.facade.head)
        if result['ok']:
            state['outputs'][step.step_id or str(index + 1)] = result['steps'][0]['created']
            state['next_step'] += 1
            if state['next_step'] == len(state['steps']):
                state['status'] = 'completed'
        else:
            state['status'] = 'failed'
        receipt = {'run_id': state['run_id'], 'index': index, 'status': state['status'],
                   'revision': state['revision'], 'result': result}
        if not result['ok']:  # BUG-291: the refusal's typed code at the top of the receipt too
            receipt['error_code'] = next((s['error_code'] for s in result['steps'] if s.get('error_code')), '')
        state['receipts'][request_id] = {'fingerprint': fingerprint, 'result': receipt}
        try:
            self._commit(state)
        except Exception:
            # A failed publication must not leave this process eligible to
            # retry against its unacknowledged in-memory geometry.
            self.resume()
            raise
        return receipt
