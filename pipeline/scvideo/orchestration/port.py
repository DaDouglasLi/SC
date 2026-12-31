"""The graph's explicit production capabilities. No approval or code executor.

Production JSON/receipts are authoritative; checkpoint values are only cursors.
Persist call arguments before invocation so replay uses the same request key.
"""
from __future__ import annotations
from ..studio import production, tasks, llm
from ..studio.store import (ROOT, episode, run_dir, load_run, read_json, atomic,
                            digest, script_subject, voice_subject, fingerprint,
                            file_ref, verify_refs, verify_policy, scoped)


class ProductionPort:
    def __init__(self, directory):
        self.directory = directory

    def run(self, state):
        return load_run(state['run_id'])

    def prepare(self, state):
        run = self.run(state)
        verify_policy()
        production.context(run['id'])
        if (episode(run)/'FINAL.json').exists():
            raise ValueError('Finalized run requires a new revision')
        if state['mode'] == 'existing' and not run['has_draft']:
            raise ValueError('Existing-script mode requires a saved draft')

    def once(self, name, request, callback):
        path = self.directory/'calls'/f'{name}.json'
        if path.exists():
            request = read_json(path)
        else:
            atomic(path, request)
        return callback(request)

    def model(self, state, role):
        run = self.run(state)
        name = f'{role}_{state["draft_round"]}'
        request = {'idempotency_key': f'lg_{state["run_id"]}_{name}'}
        if role == 'reviewer':
            request['subject'] = script_subject(run)
        else:
            request.update(base_version=run['version'], feedback=state.get('feedback', ''))
        return self.once(name, request, lambda value: llm.invoke(run['id'], value, role))

    def script_info(self, state):
        run = self.run(state)
        if not run['has_draft']:
            raise ValueError('No draft')
        return {'subject': script_subject(run), 'review': run.get('script_review'),
                'ai_review': run.get('ai_review'), 'source_import': run['source_import']}

    def voices(self, state):
        run = self.run(state)
        tasks.source_ready(run)
        folder = episode(run)
        groups = read_json(folder/'production/performance-groups.json')['groups']
        selected = read_json(folder/'selections.json')
        missing = []
        for group in groups:
            for lid in group['line_ids']:
                value = selected.get(lid)
                if not value:
                    missing.append(group['id']); break
                actual = file_ref(scoped(value['path'], folder))
                if actual['sha256'] != value['sha256']:
                    raise ValueError('Selected voice bytes changed')
                proof = run.get('inherited_voice_reviews', {}).get(lid)
                if value.get('approved') is not True:
                    if not proof or proof['sha256'] != actual['sha256']:
                        missing.append(group['id']); break
                    verify_refs([proof['final']])
        return {'missing': missing, 'subject': voice_subject(run)}

    def voice_candidates(self, state):
        run = self.run(state)
        return [c for c in tasks.candidates(run['id'])
                if c['group']['id'] == state['group_id']
                and c['voice_subject'] == voice_subject(run)
                and c['status'] != 'rejected']

    def voice_allowed(self, state):
        run=self.run(state)
        tasks.source_ready(run)
        return run['budget_usd']>0 and (run.get('voice_plan_review') or {}).get('decision')=='approved'

    def submit(self, state, operation):
        suffix = (state['group_id']+'_'+str(state['voice_attempts'][state['group_id']])
                  if operation == 'tts-group' else state.get('build_subject', self.input_hash(state))[:20])
        name = operation+'_'+suffix
        request = {'operation': operation, 'idempotency_key': 'lg_'+state['run_id']+'_'+digest(name)[:24]}
        if operation == 'tts-group':
            request.update(group_id=state['group_id'], candidates=1)
        return self.once(name, request, lambda value: tasks.enqueue(state['run_id'], value))

    def task(self, state):
        value = read_json(tasks.task_dir(state['task_id'])/'task.json')
        if value['run_id'] != state['run_id']:
            raise ValueError('Task belongs to another production')
        return tasks.public_task(value)

    def input_hash(self, state):
        return fingerprint(self.run(state))

    def stage_receipt(self, state):
        run = self.run(state)
        review = run.get('staging_review')
        return review if review and review['subject'] == fingerprint(run) else None

    def final_receipt(self, state):
        run = self.run(state)
        path = episode(run)/'FINAL.json'
        if not path.exists():
            return None
        final = read_json(path)
        if final['input_hash'] != state['build_subject']:
            raise ValueError('Final receipt targets different production inputs')
        actual = file_ref(scoped(final['video'], episode(run)))
        if actual['sha256'] != final['sha256']:
            raise ValueError('Final video changed')
        task=read_json(tasks.task_dir(state['task_id'])/'task.json')
        verification=next(a for a in task['artifacts'] if a['kind']=='verification')
        verify_refs([verification])
        expected=read_json(scoped(verification['path']))['video']
        if final['sha256']!=expected['sha256']:
            raise ValueError('Final approval targets a different video than the workflow result')
        return {'final': file_ref(path), 'video': actual}

    def can_wake(self, state, wait):
        kind = wait['kind']
        if kind == 'task':
            return self.task(state)['status'] not in ('pending', 'running')
        if kind == 'script_review':
            info = self.script_info(state); r = info['review']
            return bool(r and r['decision'] == 'approved' and r['subject'] == wait['subject'])
        if kind == 'voice_review':
            return state['group_id'] not in self.voices(state)['missing']
        if kind == 'voice_budget':
            return self.voice_allowed(state)
        if kind == 'staging_review':
            r = self.stage_receipt(state)
            return self.input_hash(state) != wait['subject'] or bool(r and r['decision'] == 'approved')
        if kind == 'final_review':
            return self.final_receipt(state) is not None
        return False
