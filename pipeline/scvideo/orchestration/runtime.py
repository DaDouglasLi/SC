"""One local scheduler; OS-released leases and durable SQLite checkpoints.

No cloud tracing/server. A command can request routing, never grant approval.
"""
from __future__ import annotations
from contextlib import contextmanager
import os
import sqlite3
import threading

# Explicitly opt out even if the launching shell has unrelated tracing settings.
os.environ['LANGSMITH_TRACING'] = 'false'
os.environ['LANGCHAIN_TRACING_V2'] = 'false'

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command
from .graph import VERSION, build_graph
from .port import ProductionPort
from ..studio.store import (ROOT, episode, load_run, run_dir, read_json, scoped,
                            atomic, strict, identifier, stamp, digest, file_ref,
                            verify_refs, save_run, record, verify_policy, editing, contract)

STATE = ROOT/'.local/orchestration'
_mutex = threading.RLock()


def directory(run_id): return scoped(STATE/'runs'/identifier(run_id))
def manifest(run_id): return read_json(directory(run_id)/'flow.json')


@contextmanager
def lease(path):
    """Byte-range lock survives stale files and is released by OS on process exit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        if not path.stat().st_size: stream.write(b'0'); stream.flush()
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try: yield
        finally:
            stream.seek(0)
            if os.name == 'nt': msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def pins(run):
    paths = [ROOT/'contracts/native-policy.v1.json', ROOT/'workflows/models.json',ROOT/'workflows/production-flow.json',
             ROOT/'workflows/service-requirements.txt']
    paths += list((ROOT/'pipeline/scvideo/orchestration').glob('*.py'))
    for cid in run['characters']:
        paths += [ROOT/'characters'/cid/name for name in
                  ('profile.json', 'speech.json', 'voice.json', 'writing.json', 'knowledge.json', 'capabilities.json')
                  if (ROOT/'characters'/cid/name).exists()]
    return [file_ref(p) for p in sorted(paths)]


@contextmanager
def opened(run_id, factory=ProductionPort):
    folder = directory(run_id)
    conn = sqlite3.connect(str(folder/'checkpoints.sqlite'), check_same_thread=False)
    try:
        conn.execute('PRAGMA busy_timeout=5000')
        # Never deserialize pickle from checkpoints; graph state is JSON-like only.
        saver = SqliteSaver(conn, serde=JsonPlusSerializer(pickle_fallback=False))
        graph = build_graph(factory(folder), saver)
        config = {'configurable': {'thread_id': run_id}, 'recursion_limit': 1200,
                  'callbacks': [], 'tags': ['scvideo-local']}
        yield graph, config
    finally: conn.close()


def start(run_id, request, *, manual_only=False):
    contract('flow-start.v1',request)
    strict(request, {'mode', 'idempotency_key'}, 'workflow start', ('mode', 'idempotency_key'))
    if request['mode'] not in ('write', 'existing'): raise ValueError('Use write or existing mode')
    key = request['idempotency_key']
    if not isinstance(key, str) or not 1 <= len(key) <= 80: raise ValueError('Explicit bounded request key required')
    with _mutex, editing(run_id) as run:
        path = directory(run_id)/'flow.json'
        if path.exists():
            old = read_json(path)
            if old['request'] != request: raise ValueError('A workflow already exists; continue it or fork a revision')
            return status(run_id)
        ProductionPort(directory(run_id)).prepare({'run_id': run_id, 'mode': request['mode']})
        flow = {'schema': VERSION, 'run_id': run_id, 'request': request, 'status': 'queued',
                'dispatch': 'manual' if manual_only else 'automatic',
                'created_at': stamp(), 'updated_at': stamp(), 'pins': pins(run),
                'wait': None, 'pending_command': None, 'error': '', 'outcome': ''}
        atomic(path, flow)
        run['orchestration'] = {'engine': 'langgraph', 'version': VERSION}
        save_run(run); record(run, 'workflow_started', {'engine': 'langgraph', 'version': VERSION, 'mode': request['mode']})
        return status(run_id)


def status(run_id):
    path = directory(run_id)/'flow.json'
    if not path.exists(): return {'engine': 'langgraph', 'status': 'not_started', 'run_id': run_id}
    value = read_json(path)
    result={k:value[k] for k in ('schema','run_id','status','created_at','updated_at','wait','error','outcome')}
    result.update(engine='langgraph',mode=value['request']['mode'],packet_route='/v1/runs/'+run_id+'/review-packet')
    if value['schema']!=VERSION:
        result.update(status='needs_revision',wait=None,error='Historical workflow version retained; fork a new run for the agent interface. Pinned hashes were not rewritten.')
    return result


def command(run_id, request, source):
    contract('flow-command.v1',request)
    strict(request, {'idempotency_key', 'wait_id', 'action', 'feedback'}, 'workflow command',
           ('idempotency_key', 'wait_id', 'action'))
    if not isinstance(request['idempotency_key'], str) or not 1 <= len(request['idempotency_key']) <= 80:
        raise ValueError('Explicit bounded command key required')
    feedback = request.get('feedback', '')
    if not isinstance(feedback, str) or len(feedback) > 8000: raise ValueError('Feedback must be bounded text')
    with _mutex, lease(directory(run_id)/'drive.lock'):
        flow = manifest(run_id)
        if flow['schema']!=VERSION:raise ValueError('Historical workflow requires a new run/revision; no checkpoint or hash migration')
        path = directory(run_id)/'commands'/f'{digest(request["idempotency_key"])}.json'
        if path.exists():
            if read_json(path)['request'] != request: raise ValueError('Command key belongs to different inputs')
            return status(run_id)
        if flow['status'] != 'waiting' or not flow['wait'] or flow['wait']['id'] != request['wait_id']:
            raise ValueError('Workflow wait point changed; refresh before deciding')
        if request['action'] not in flow['wait']['actions']: raise ValueError('Action is not allowed at this wait point')
        if flow['pending_command']: raise ValueError('A workflow command is already queued')
        if request['action'] == 'revise' and not feedback.strip(): raise ValueError('Specific human feedback is required')
        if request['action'] == 'continue':
            with opened(run_id) as (graph, config): state = graph.get_state(config).values
            if not ProductionPort(directory(run_id)).can_wake(state, flow['wait']):
                raise ValueError('Required result or authenticated approval is not ready; refresh the review packet')
        receipt = {'request': request, 'source': source, 'at': stamp()}
        atomic(path, receipt)
        flow.update(pending_command={'action': request['action'], 'feedback': feedback,
                                     'receipt': file_ref(path)}, status='queued', updated_at=stamp())
        atomic(directory(run_id)/'flow.json', flow)
        return status(run_id)


def drive(run_id, factory=ProductionPort):
    with _mutex, lease(directory(run_id)/'drive.lock'):
        flow = manifest(run_id)
        if flow['schema']!=VERSION:return status(run_id)
        if flow['status'] not in ('queued', 'running', 'waiting'): return status(run_id)
        try:
            verify_policy(); verify_refs(flow['pins'])
            with opened(run_id, factory) as (graph, config):
                snapshot = graph.get_state(config)
                if not snapshot.values:
                    data = {'run_id': run_id, 'mode': flow['request']['mode'], 'draft_round': 0,
                            'feedback': '', 'voice_attempts': {}, 'outcome': ''}
                else:
                    interrupts = [i for task in snapshot.tasks for i in task.interrupts]
                    if interrupts:
                        pending = flow['pending_command']
                        if pending:
                            verify_refs([pending['receipt']])
                            original = read_json(scoped(pending['receipt']['path']))['request']
                            if original['wait_id'] != interrupts[0].id:
                                # The command committed before an interrupted manifest update.
                                # Never apply it again to the next human gate.
                                flow.update(pending_command=None, wait=dict(interrupts[0].value)|{'id': interrupts[0].id},
                                            status='waiting', updated_at=stamp())
                                atomic(directory(run_id)/'flow.json', flow)
                                pending = None
                        if pending:
                            verify_refs([pending['receipt']])
                            payload = {k: pending[k] for k in ('action', 'feedback')}
                        elif factory(directory(run_id)).can_wake(snapshot.values, interrupts[0].value):
                            payload = {'action': 'continue'}
                        else: return status(run_id)
                        data = Command(resume=payload)
                    elif not snapshot.next:
                        flow.update(status='completed', outcome=snapshot.values.get('outcome', 'stopped'), wait=None,
                                    pending_command=None)
                        atomic(directory(run_id)/'flow.json', flow); return status(run_id)
                    else: data = None
                flow.update(status='running', error='', updated_at=stamp())
                atomic(directory(run_id)/'flow.json', flow)
                graph.invoke(data, config=config, durability='sync')
                snapshot = graph.get_state(config)
                interruptions = [i for task in snapshot.tasks for i in task.interrupts]
                if interruptions:
                    wait = dict(interruptions[0].value)
                    wait['id'] = interruptions[0].id
                    flow.update(status='waiting', wait=wait)
                else: flow.update(status='completed', wait=None, outcome=snapshot.values.get('outcome', 'stopped'))
                flow.update(pending_command=None, updated_at=stamp())
                atomic(directory(run_id)/'flow.json', flow)
        except Exception as exc:
            # Pending commands/receipts remain available for explicit reconciliation.
            flow.update(status='needs_attention', error=str(exc)[:1500], updated_at=stamp())
            atomic(directory(run_id)/'flow.json', flow)
        return status(run_id)


def worker_once():
    for path in sorted((STATE/'runs').glob('*/flow.json')):
        flow = read_json(path)
        if flow['schema']!=VERSION:continue
        if flow.get('dispatch')=='manual':continue
        if flow['status'] not in ('queued', 'running', 'waiting'): continue
        if flow['status'] == 'waiting':
            try:
                with opened(flow['run_id']) as (graph, config):
                    state = graph.get_state(config).values
                if not ProductionPort(path.parent).can_wake(state, flow['wait']): continue
            except Exception:
                # drive persists the precise failure and stops automatic advancement.
                pass
        try: drive(flow['run_id'])
        except (BlockingIOError, PermissionError): continue
        return True
    return False
