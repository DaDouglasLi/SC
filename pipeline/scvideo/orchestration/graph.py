"""Bounded, deterministic routing. Interrupt nodes contain no paid requests."""
from __future__ import annotations
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt
from ..studio.store import ROOT, read_json, strict, bounded

VERSION = 'scvideo.langgraph.v2'


class FlowState(TypedDict, total=False):
    run_id: str
    mode: str
    draft_round: int
    feedback: str
    script_subject: str
    group_id: str
    voice_attempts: dict[str, int]
    task_id: str
    task_operation: str
    preview_task_id: str
    build_subject: str
    route: str
    outcome: str


def build_graph(port, checkpointer):
    policy=read_json(ROOT/'workflows/production-flow.json')
    strict(policy,{'schema','engine','graph_version','max_script_revisions','max_voice_attempts_per_group',
                   'auto_director_for_new_script','automatic_retry','checkpoint_backend','scheduler_processes'},'flow policy')
    if (policy['graph_version']!=VERSION or policy['engine']!='langgraph' or policy['automatic_retry'] is not False
        or policy['checkpoint_backend']!='sqlite' or policy['scheduler_processes']!=1):
        raise ValueError('Unsupported flow execution policy')
    for field,minimum,maximum in (('max_script_revisions',0,5),('max_voice_attempts_per_group',1,4)):
        if type(policy[field]) is not int:raise ValueError('Flow limits must be integers')
        bounded(policy[field],field,minimum,maximum)
    if type(policy['auto_director_for_new_script']) is not bool:raise ValueError('Invalid director policy')
    def prepare(s):
        port.prepare(s)
        return {'route': 'write' if s['mode'] == 'write' else 'review'}

    def write(s):
        port.model(s, 'writer')
        return {}

    def review(s):
        info = port.script_info(s)
        if not info['source_import']:
            port.model(s, 'reviewer')
        return {'script_subject': port.script_info(s)['subject']}

    def script_gate(s):
        info = port.script_info(s)
        if info['subject'] != s['script_subject']:
            raise ValueError('Script changed outside the workflow; fork a revision or inspect before recovery')
        receipt = info['review']
        if receipt and receipt['subject'] == info['subject'] and receipt['decision'] == 'approved':
            return {'route': 'voices'}
        command = interrupt({'kind': 'script_review', 'subject': info['subject'],
                             'packet_route': '/v1/runs/'+s['run_id']+'/review-packet',
                             'actions': ['continue', 'revise', 'stop'], 'draft_round': s['draft_round']})
        if command.get('action') == 'stop': return {'route': 'stop', 'outcome': 'stopped'}
        if command.get('action') == 'revise':
            if s['draft_round'] >= policy['max_script_revisions']: raise ValueError('Script revision limit used; create a new revision explicitly')
            if not command.get('feedback'): raise ValueError('Revision requires specific human feedback')
            return {'route': 'write', 'feedback': command['feedback'], 'draft_round': s['draft_round']+1}
        info = port.script_info(s); r = info['review']
        if not r or r['decision'] != 'approved' or r['subject'] != s['script_subject']:
            raise ValueError('A current authenticated script/voice-plan approval receipt is required')
        return {'route': 'voices'}

    def voices(s):
        info = port.voices(s)
        if not info['missing']: return {'route': 'director'}
        group = info['missing'][0]
        new = {**s, 'group_id': group}
        if port.voice_candidates(new): return {'group_id': group, 'route': 'voice_gate'}
        attempts = dict(s.get('voice_attempts', {}))
        attempts[group] = attempts.get(group, 0)+1
        if attempts[group] > policy['max_voice_attempts_per_group']: raise ValueError('Voice attempt limit used for this group; inspect before a new revision')
        return {'group_id': group, 'voice_attempts': attempts, 'route': 'voice_submit'}

    def voice_submit(s):
        task = port.submit(s, 'tts-group')
        return {'task_id': task['id'], 'task_operation': 'tts-group'}

    def voice_authorize(s):
        if port.voice_allowed(s):return {'route':'submit'}
        command=interrupt({'kind':'voice_budget','group_id':s['group_id'],
                           'actions':['continue','stop'],'packet_route':'/v1/runs/'+s['run_id']+'/review-packet'})
        if command.get('action')=='stop':return {'route':'stop','outcome':'stopped'}
        if not port.voice_allowed(s):raise ValueError('Positive human-approved voice budget required')
        return {'route':'submit'}

    def wait_task(s):
        task = port.task(s)
        if task['status'] in ('pending', 'running'):
            command = interrupt({'kind': 'task', 'task_id': task['id'], 'operation': task['operation'],
                                 'actions': ['continue', 'stop']})
            if command.get('action') == 'stop': return {'route': 'stop', 'outcome': 'stopped'}
            task = port.task(s)
        if task['status'] != 'succeeded':
            raise ValueError('Task '+task['id']+' is '+task['status']+'; no automatic retry: '+task.get('error', ''))
        if task['operation'] in ('preview', 'build') and not task.get('current_inputs', True):
            raise ValueError('Task result belongs to stale inputs')
        return {'route': {'tts-group': 'voice_gate', 'preview': 'stage_gate', 'build': 'final_gate'}[s['task_operation']]}

    def voice_gate(s):
        if s['group_id'] not in port.voices(s)['missing']: return {'route': 'voices'}
        command = interrupt({'kind': 'voice_review', 'group_id': s['group_id'],
                             'actions': ['continue', 'new_candidate', 'stop'], 'packet_route': '/v1/runs/'+s['run_id']+'/review-packet'})
        if command.get('action') == 'stop': return {'route': 'stop', 'outcome': 'stopped'}
        if command.get('action') == 'new_candidate':
            attempts = dict(s.get('voice_attempts', {})); group = s['group_id']
            attempts[group] = attempts.get(group, 0)+1
            if attempts[group] > policy['max_voice_attempts_per_group']: raise ValueError('Voice attempt limit used; create a new revision explicitly')
            return {'voice_attempts': attempts, 'route': 'voice_submit'}
        if s['group_id'] in port.voices(s)['missing']:
            raise ValueError('Select reviewed audio and complete sample cuts before continuing')
        return {'route': 'voices'}

    def director(s):
        # Existing accepted staging is preserved in reference/revision mode.
        if s['mode'] == 'write' and policy['auto_director_for_new_script']: port.model(s, 'director')
        return {}

    def preview_submit(s):
        task = port.submit(s, 'preview')
        return {'task_id': task['id'], 'preview_task_id': task['id'], 'task_operation': 'preview',
                'build_subject': port.input_hash(s)}

    def stage_gate(s):
        current = port.input_hash(s)
        if current != s['build_subject']: return {'route': 'preview'}
        receipt = port.stage_receipt(s)
        if receipt and receipt['decision'] == 'approved': return {'route': 'build'}
        command = interrupt({'kind': 'staging_review', 'subject': current, 'preview_task_id': s['preview_task_id'],
                             'actions': ['continue', 'stop'],
                             'packet_route': '/v1/runs/'+s['run_id']+'/review-packet'})
        if command.get('action') == 'stop': return {'route': 'stop', 'outcome': 'stopped'}
        if port.input_hash(s) != current: return {'route': 'preview'}
        receipt = port.stage_receipt(s)
        if not receipt or receipt['decision'] != 'approved':
            raise ValueError('A current authenticated staging/preview approval receipt is required')
        return {'route': 'build'}

    def build_submit(s):
        task = port.submit(s, 'build')
        return {'task_id': task['id'], 'task_operation': 'build'}

    def final_gate(s):
        if port.final_receipt(s): return {'outcome': 'final', 'route': 'done'}
        if port.input_hash(s) != s['build_subject']:
            raise ValueError('Inputs changed after build; create or inspect a revision')
        command = interrupt({'kind': 'final_review', 'task_id': s['task_id'],
                             'subject': s['build_subject'], 'actions': ['continue', 'stop'],
                             'packet_route': '/v1/runs/'+s['run_id']+'/review-packet'})
        if command.get('action') == 'stop': return {'route': 'stop', 'outcome': 'stopped'}
        if not port.final_receipt(s): raise ValueError('An authenticated final-video receipt is required')
        return {'outcome': 'final', 'route': 'done'}

    graph = StateGraph(FlowState)
    nodes = {'prepare': prepare, 'write': write, 'review': review, 'script_gate': script_gate,
             'voices': voices, 'voice_authorize':voice_authorize,'voice_submit': voice_submit, 'wait_task': wait_task, 'voice_gate': voice_gate,
             'director': director, 'preview': preview_submit, 'stage_gate': stage_gate,
             'build': build_submit, 'final_gate': final_gate}
    for name, callback in nodes.items(): graph.add_node(name, callback)
    graph.add_edge(START, 'prepare')
    graph.add_conditional_edges('prepare', lambda s: s['route'], {'write': 'write', 'review': 'review'})
    graph.add_edge('write', 'review'); graph.add_edge('review', 'script_gate')
    graph.add_conditional_edges('script_gate', lambda s: s['route'], {'write': 'write', 'voices': 'voices', 'stop': END})
    graph.add_conditional_edges('voices', lambda s: s['route'],
                                {'voice_submit': 'voice_authorize', 'voice_gate': 'voice_gate', 'director': 'director'})
    graph.add_conditional_edges('voice_authorize',lambda s:s['route'],{'submit':'voice_submit','stop':END})
    graph.add_edge('voice_submit', 'wait_task')
    graph.add_conditional_edges('wait_task', lambda s: s['route'],
                                {'voice_gate': 'voice_gate', 'stage_gate': 'stage_gate', 'final_gate': 'final_gate', 'stop': END})
    graph.add_conditional_edges('voice_gate', lambda s: s['route'],
                                {'voices': 'voices', 'voice_submit': 'voice_authorize', 'stop': END})
    graph.add_edge('director', 'preview'); graph.add_edge('preview', 'wait_task')
    graph.add_conditional_edges('stage_gate', lambda s: s['route'], {'preview': 'preview', 'build': 'build', 'stop': END})
    graph.add_edge('build', 'wait_task')
    graph.add_conditional_edges('final_gate', lambda s: s['route'], {'done': END, 'stop': END})
    return graph.compile(checkpointer=checkpointer)
