"""Real SQLite graphs with isolated synthetic production facts; no paid calls."""
import copy
import secrets
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch
from langgraph.types import Command
from pipeline.scvideo.orchestration import runtime
from pipeline.scvideo.studio import production, tasks
from pipeline.scvideo.studio.store import ROOT, run_dir, episode, load_run, atomic, read_json


class FixturePort:
    def __init__(self, folder): self.folder = folder
    def data(self): return read_json(self.folder/'fixture.json')
    def save(self, value): atomic(self.folder/'fixture.json', value)
    def prepare(self, s): pass
    def model(self, s, role):
        d=self.data();key=role+str(s['draft_round'])
        if key not in d['calls']:d['calls'].append(key);self.save(d)
        if d.get('fail_model'):raise ValueError('Fixture provider result unknown')
    def script_info(self, s):
        d=self.data();return {'subject':'f'*64,'review':d.get('script_review'),'source_import':False,'ai_review':None}
    def voices(self, s):return {'missing':[] if self.data().get('voice_selected') else ['G1'],'subject':'v'*64}
    def voice_candidates(self, s):return []
    def voice_allowed(self,s):return self.data().get('voice_allowed',True)
    def submit(self, s, operation):
        d=self.data();key=operation+(str(s.get('voice_attempts',{}).get('G1',0)) if operation=='tts-group' else self.input_hash(s))
        if key not in d['tasks']:d['tasks'][key]={'id':secrets.token_hex(16),'operation':operation,'status':'pending','error':''}
        self.save(d);return d['tasks'][key]
    def task(self, s):return next(t for t in self.data()['tasks'].values() if t['id']==s['task_id'])
    def input_hash(self, s):return self.data().get('input_hash','a'*64)
    def stage_receipt(self, s):return self.data().get('stage_review')
    def final_receipt(self, s):return {'fixture':True} if self.data().get('final') else None
    def can_wake(self, s, wait):
        d=self.data()
        return {'script_review':bool(d.get('script_review')),'voice_review':bool(d.get('voice_selected')),
                'staging_review':bool(d.get('stage_review')) or self.input_hash(s)!=wait.get('subject'),
                'voice_budget':self.voice_allowed(s),'final_review':bool(d.get('final')),'task':any(t['id']==s.get('task_id') and t['status']=='succeeded' for t in d['tasks'].values())}[wait['kind']]


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        req={'schema':'scvideo.studio-run.v1','idempotency_key':'graph_test_'+secrets.token_hex(10),
             'title':'Isolated graph fixture, never a production approval','characters':['tenka'],'brief':'Synthetic workflow test',
             'scene':{'present':['tenka'],'relationship':'test','goal':'test','knowledge':{'tenka':[]}}}
        self.run=production.create_run(req);self.id=self.run['id'];self.folder=runtime.directory(self.id)
        runtime.start(self.id,{'mode':'write','idempotency_key':'fixture_start'},manual_only=True)
        self.port=FixturePort(self.folder);self.port.save({'calls':[],'tasks':{}})
    def tearDown(self):
        for path in (self.folder,run_dir(self.id),episode(load_run(self.id))):
            path=path.resolve()
            if not path.is_relative_to(ROOT) or path==ROOT:raise ValueError('Unsafe fixture cleanup')
            shutil.rmtree(path)
    def drive(self):return runtime.drive(self.id,FixturePort)
    def update(self,**values):
        d=self.port.data();d.update(values);self.port.save(d)
    def finish_tasks(self):
        d=self.port.data()
        for t in d['tasks'].values():t['status']='succeeded'
        self.port.save(d)
    def command(self,action,feedback=''):
        f=runtime.status(self.id)
        request={'idempotency_key':secrets.token_hex(8),'wait_id':f['wait']['id'],'action':action,'feedback':feedback}
        with patch.object(runtime,'ProductionPort',FixturePort):return runtime.command(self.id,request,'isolated_test')

    def test_full_graph_waits_for_each_independent_fact_and_survives_reopen(self):
        self.assertEqual(self.drive()['wait']['kind'],'script_review')
        self.assertEqual(self.drive()['wait']['kind'],'script_review')
        self.assertEqual(self.port.data()['calls'],['writer0','reviewer0'])
        with self.assertRaisesRegex(ValueError,'not ready'):self.command('continue')
        self.update(script_review={'decision':'approved','subject':'f'*64})
        self.assertEqual(self.drive()['wait']['kind'],'task')
        self.finish_tasks();self.assertEqual(self.drive()['wait']['kind'],'voice_review')
        self.update(voice_selected=True);self.assertEqual(self.drive()['wait']['kind'],'task')
        self.assertIn('director0',self.port.data()['calls'])
        self.finish_tasks();self.assertEqual(self.drive()['wait']['kind'],'staging_review')
        self.update(stage_review={'decision':'approved'});self.assertEqual(self.drive()['wait']['kind'],'task')
        self.finish_tasks();self.assertEqual(self.drive()['wait']['kind'],'final_review')
        self.update(final=True);self.assertEqual(self.drive()['outcome'],'final')
        self.assertEqual(len(self.port.data()['tasks']),3)

    def test_consumed_command_is_not_replayed_against_next_interrupt(self):
        self.drive();self.command('revise','Please revise one phrase')
        # Simulate graph checkpoint commit followed by process death before flow.json update.
        with runtime.opened(self.id,FixturePort) as (graph,config):
            graph.invoke(Command(resume={'action':'revise','feedback':'Please revise one phrase'}),config,durability='sync')
        f=self.drive()
        self.assertEqual(f['status'],'waiting');self.assertEqual(f['wait']['draft_round'],1)
        self.assertIsNone(runtime.manifest(self.id)['pending_command'])
        self.assertEqual(self.port.data()['calls'],['writer0','reviewer0','writer1','reviewer1'])

    def test_stale_wait_and_unknown_provider_never_trigger_automatic_retry(self):
        self.update(fail_model=True)
        self.assertEqual(self.drive()['status'],'needs_attention')
        self.drive();self.assertEqual(self.port.data()['calls'],['writer0'])
        self.assertIn('unknown',runtime.status(self.id)['error'])

    def test_changed_pins_stop_before_model_execution(self):
        f=runtime.manifest(self.id);f['pins'][0]['sha256']='0'*64;atomic(self.folder/'flow.json',f)
        self.assertEqual(self.drive()['status'],'needs_attention');self.assertEqual(self.port.data()['calls'],[])

    def test_historical_workflow_is_retained_without_repinning_or_executing(self):
        f=runtime.manifest(self.id);f['schema']='scvideo.langgraph.v1';atomic(self.folder/'flow.json',f)
        before=(self.folder/'flow.json').read_bytes()
        self.assertEqual(self.drive()['status'],'needs_revision')
        self.assertEqual((self.folder/'flow.json').read_bytes(),before)
        self.assertEqual(self.port.data()['calls'],[])

    def test_zero_budget_waits_without_submitting_a_paid_task(self):
        self.drive();self.update(script_review={'decision':'approved','subject':'f'*64},voice_allowed=False)
        self.assertEqual(self.drive()['wait']['kind'],'voice_budget');self.assertEqual(self.port.data()['tasks'],{})
        self.update(voice_allowed=True);self.assertEqual(self.drive()['wait']['kind'],'task')

    def test_voice_regeneration_is_explicit_and_bounded(self):
        self.drive();old_wait=runtime.status(self.id)['wait']['id']
        self.update(script_review={'decision':'approved','subject':'f'*64});self.drive();self.finish_tasks();self.drive()
        with self.assertRaisesRegex(ValueError,'changed'):
            runtime.command(self.id,{'idempotency_key':'stale','wait_id':old_wait,'action':'stop'},'test')
        for expected in (2,3):
            self.command('new_candidate');self.drive();self.finish_tasks();self.drive()
            self.assertEqual(len([x for x in self.port.data()['tasks'] if x.startswith('tts-group')]),expected)
        self.command('new_candidate');self.assertEqual(self.drive()['status'],'needs_attention')
        self.assertEqual(len([x for x in self.port.data()['tasks'] if x.startswith('tts-group')]),3)

    def test_staging_edit_returns_to_preview_without_repeating_paid_models(self):
        self.drive();self.update(script_review={'decision':'approved','subject':'f'*64},voice_selected=True)
        self.drive();self.finish_tasks();self.drive()
        before=list(self.port.data()['calls']);self.update(input_hash='b'*64)
        self.drive();self.assertEqual(self.port.data()['calls'],before)
        self.assertEqual(len([x for x in self.port.data()['tasks'] if x.startswith('preview')]),2)
