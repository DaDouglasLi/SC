import copy
import json
from pathlib import Path
import secrets
import shutil
import unittest
import wave
from unittest.mock import patch
import urllib.error
from fastapi.testclient import TestClient
from pipeline.scvideo.studio.server import create_app
from pipeline.scvideo.studio import production,tasks
from pipeline.scvideo.studio.store import ROOT,STATE,EPISODES,init_secrets,run_dir,task_dir,load_run,episode,voice_subject,atomic,read_json
from pipeline.scvideo.contracts import file_ref


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(create_app(False));self.client.__enter__()
        keys=init_secrets();self.workflow={'Authorization':'Bearer '+keys['workflow_token']}
        self.review={'Authorization':'Bearer '+keys['review_token']}
        self.ids=[];self.tasks=[];self.jobs=[]
        self.request={'schema':'scvideo.studio-run.v1','idempotency_key':'test_'+secrets.token_hex(12),
                      'title':'Automated isolated fixture','characters':['amana','tenka'],'brief':'A test scene, not a user-approved production.',
                      'scene':{'present':['amana','tenka'],'relationship':'twin sisters','goal':'Discuss pudding',
                               'knowledge':{'amana':[],'tenka':['There is pudding.']}}}
        response=self.client.post('/v1/runs',json=self.request,headers=self.workflow)
        self.assertEqual(response.status_code,200,response.text)
        self.run=response.json();self.ids.append(self.run['id'])
        self.doc={'lines':[{'id':'T1','speaker':'tenka','text_ja':'なーちゃん。','text_zh':'甘奈。'},
                           {'id':'T2','speaker':'tenka','text_ja':'プリン、食べる？','text_zh':'吃布丁吗？'},
                           {'id':'A1','speaker':'amana','text_ja':'うん。','text_zh':'嗯。'}],
                  'groups':[{'id':'reading','line_ids':['T1','T2']},{'id':'answer','line_ids':['A1']}]}

    def tearDown(self):
        self.client.__exit__(None,None,None)
        paths=[*(run_dir(i) for i in self.ids),*(EPISODES/i for i in self.ids),*(task_dir(i) for i in self.tasks),*(ROOT/'.local/jobs'/i for i in self.jobs)]
        for path in paths:
            p=path.resolve()
            if not p.is_relative_to(ROOT) or p in (ROOT,STATE,EPISODES):raise ValueError('Unsafe test cleanup')
            if p.exists():shutil.rmtree(p)

    def post(self,suffix,body,review=False):
        if review and suffix in ('/script-review','/voice-review','/voice-reject','/staging-review','/video-review'):
            body={**body,'decision_reference':'Isolated automated fixture; not a production human approval'}
        return self.client.post('/v1/runs/'+self.run['id']+suffix,json=body,headers=self.review if review else self.workflow)

    def draft(self):
        r=self.post('/draft',{'base_version':self.run['version'],'document':self.doc})
        self.assertEqual(r.status_code,200,r.text);self.run=r.json()

    def reference(self):
        request={**self.request,'idempotency_key':'reference_'+secrets.token_hex(8),'characters':['amana','tenka'],
                 'template':'halloween-final','scene':production.catalog()['reference_scene']}
        ref=production.create_run(request);self.ids.append(ref['id']);return ref

    def approve(self,budget=0):
        r=self.post('/ai-review',{'subject':self.run['script_subject'],'issues':[],'model':'mock-test-only'})
        self.assertEqual(r.status_code,200,r.text);self.run=r.json()
        r=self.post('/script-review',{'subject':self.run['script_subject'],'decision':'approved','max_tts_usd':budget,'note':'Automated isolated test; not production approval'},True)
        self.assertEqual(r.status_code,200,r.text);self.run=r.json()

    def test_auth_idempotency_and_fixed_boundaries(self):
        self.assertEqual(self.client.get('/v1/catalog').status_code,401)
        self.assertEqual(self.client.post('/session',json={'token':'invalid'}).status_code,404)
        same=self.client.post('/v1/runs',json=self.request,headers=self.workflow)
        self.assertEqual(same.json()['id'],self.run['id'])
        bad=self.client.post('/v1/runs',json={**self.request,'title':'different'},headers=self.workflow)
        self.assertEqual(bad.status_code,409)
        self.assertEqual(self.client.post('/v1/runs',json={**self.request,'shell':'arbitrary'},headers=self.workflow).status_code,409)
        self.draft()
        self.assertEqual(self.post('/script-review',{'subject':self.run['script_subject'],'decision':'approved'}).status_code,401)
        self.assertEqual(self.post('/script-review',{'subject':self.run['script_subject'],'decision':'approved'},True).status_code,409)
        self.assertEqual(self.post('/staging',{'base_version':self.run['version'],'procedural_breathing':True}).status_code,409)
        self.assertEqual(self.post('/flow/start',{'mode':'write','idempotency_key':'not_an_owner'}).status_code,401)
        self.assertEqual(self.post('/flow/command',{'action':'continue'}).status_code,401)
        self.assertEqual(self.post('/staging-review',{'decision':'approved'}).status_code,401)

    def test_stale_review_and_paid_generation_gate(self):
        self.draft();old=self.run['script_subject'];version=self.run['version']
        changed=copy.deepcopy(self.doc);changed['lines'][2]['text_zh']='好。'
        r=self.post('/draft',{'base_version':version,'document':changed});self.assertEqual(r.status_code,200,r.text);self.run=r.json()
        self.assertEqual(self.post('/ai-review',{'subject':old,'issues':[],'model':'mock'}).status_code,409)
        self.approve()
        r=self.post('/tasks',{'operation':'tts-group','idempotency_key':'no_budget','group_id':'reading','candidates':1})
        self.assertEqual(r.status_code,409);self.assertIn('disabled',r.json()['error'])
        self.assertEqual(self.post('/draft',{'base_version':self.run['version'],'document':self.doc}).status_code,409)

    def test_locked_reading_and_group_integrity(self):
        self.doc['lines'][0]['kind']='verbatim_reading'
        r=self.post('/draft',{'base_version':1,'document':self.doc});self.assertEqual(r.status_code,409)
        self.doc['lines'][0].pop('kind');self.doc['groups'][0]['line_ids']=['T1','A1']
        r=self.post('/draft',{'base_version':1,'document':self.doc});self.assertEqual(r.status_code,409)
        self.assertFalse(load_run(self.run['id'])['has_draft'])

    def test_continuous_voice_selection_preserves_all_samples(self):
        self.draft();self.approve()
        run=load_run(self.run['id']);tid=secrets.token_hex(16);self.tasks.append(tid)
        path=task_dir(tid)/'work/audio/fixture.wav';path.parent.mkdir(parents=True)
        pcm=b'\x10\x01'*9600
        with wave.open(str(path),'wb') as w:w.setparams((1,2,48000,0,'NONE','not compressed'));w.writeframes(pcm)
        meta=path.with_suffix('.json');atomic(meta,{'test_fixture':True,'no_provider_request':True})
        cid=secrets.token_hex(16)
        atomic(run_dir(run['id'])/'candidates'/f'{cid}.json',{'id':cid,'run_id':run['id'],'task_id':tid,
            'group':{'id':'reading','line_ids':['T1','T2']},'voice_subject':voice_subject(run),'audio':file_ref(path),
            'metadata':file_ref(meta),'model':'drama-3','reference_id':'fixture','text':'test fixture','status':'unreviewed'})
        self.assertEqual(self.post('/voice-review',{'candidate_id':cid},True).status_code,409)
        cuts=[{'line_id':'T1','start_sample':0,'end_sample':4800},{'line_id':'T2','start_sample':4800,'end_sample':9600}]
        r=self.post('/voice-review',{'candidate_id':cid,'cuts':cuts,'note':'Isolated synthetic fixture'},True)
        self.assertEqual(r.status_code,200,r.text)
        selected=json.loads((episode(run)/'selections.json').read_text(encoding='utf8'));parts=[]
        for lid in ('T1','T2'):
            self.assertTrue(selected[lid]['approved'])
            with wave.open(str(episode(run)/selected[lid]['path']),'rb') as w:parts.append(w.readframes(w.getnframes()))
        self.assertEqual(b''.join(parts),pcm)

    def test_registered_media_cannot_be_read_unauthenticated(self):
        self.assertEqual(self.client.get('/media/'+self.run['id']+'/'+secrets.token_hex(16)).status_code,401)

    def test_web_pages_sessions_and_cookie_authorization_are_removed(self):
        for url in ('/','/review/'+self.run['id'],'/preview/'+self.run['id']+'/'+secrets.token_hex(16),'/docs','/redoc','/api/timeline'):
            r=self.client.get(url,headers=self.review);self.assertEqual(r.status_code,404,url)
            self.assertNotIn('text/html',r.headers.get('content-type',''))
        self.client.cookies.set('scvideo_review','old-browser-cookie')
        self.assertEqual(self.client.get('/v1/catalog').status_code,401)

    def test_review_packet_has_local_files_and_no_browser_routes_or_implicit_decision(self):
        ref=self.reference()
        r=self.client.get('/v1/runs/'+ref['id']+'/review-packet',headers=self.workflow)
        self.assertEqual(r.status_code,200,r.text);packet=r.json()
        self.assertEqual(len(packet['selected_audio']),19)
        for item in packet['selected_audio']:
            self.assertTrue(item['file']['valid'])
            self.assertTrue(Path(item['file']['absolute_path']).is_relative_to(ROOT))
        self.assertNotIn('review_url',r.text);self.assertNotIn('preview_url',r.text)
        body={'subject':ref['script_subject'],'decision':'approved'}
        self.assertEqual(self.client.post('/v1/runs/'+ref['id']+'/script-review',json=body,headers=self.review).status_code,409)

    def preview_fixture(self,ref):
        """Actual compile/mux/decode; replace only frame rendering with existing verified footage."""
        from pipeline.scvideo import workflow
        task=tasks.enqueue(ref['id'],{'operation':'preview','idempotency_key':'video_preview_fixture'},manual_only=True)
        self.tasks.append(task['id']);real_run=workflow.run
        visual=ROOT/'episodes/halloween-twins-native/output/halloween-native-sharp.mp4'
        def execute_stage(job_id):
            if job_id not in self.jobs:self.jobs.append(job_id)
            path=workflow.job_path(job_id)/'job.json';job=json.loads(path.read_text())
            if job['operation']=='render':
                output=workflow.job_path(job_id)/'work/render/visual.mp4';output.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(visual,output)
                job.update(status='succeeded',artifacts=[file_ref(output)|{'kind':'visual'}]);atomic(path,job);return job
            return real_run(job_id)
        with patch('pipeline.scvideo.studio.tasks.workflow.run',side_effect=execute_stage):tasks.execute(task['id'])
        return read_json(task_dir(task['id'])/'task.json')

    def test_workflow_enforces_script_and_current_preview_receipts(self):
        ref=self.reference();run=load_run(ref['id']);run['orchestration']={'engine':'langgraph'}
        atomic(run_dir(ref['id'])/'run.json',run)
        with self.assertRaisesRegex(ValueError,'script approval'):
            tasks.enqueue(ref['id'],{'operation':'compile','idempotency_key':'before_script'},manual_only=True)
        from pipeline.scvideo.studio.store import script_subject,fingerprint
        production.review_script(ref['id'],{'subject':script_subject(run),'decision':'approved',
                                 'note':'Isolated automated fixture, not production approval'},'test_fixture')
        with self.assertRaisesRegex(ValueError,'staging/preview approval'):
            tasks.enqueue(ref['id'],{'operation':'build','idempotency_key':'before_preview'},manual_only=True)
        compile_task=tasks.enqueue(ref['id'],{'operation':'compile','idempotency_key':'approved_script'},manual_only=True)
        self.tasks.append(compile_task['id']);self.jobs.append(compile_task['legacy_job_id']);tasks.execute(compile_task['id'])
        run=load_run(ref['id'])
        with self.assertRaisesRegex(ValueError,'video preview'):
            production.review_staging(ref['id'],{'subject':fingerprint(run),'decision':'approved',
                                     'preview_task_id':compile_task['id']},'test_fixture')
        task=self.preview_fixture(ref)
        self.assertEqual(task['status'],'succeeded');self.assertIn('verification',[a['kind'] for a in task['artifacts']])
        production.review_staging(ref['id'],{'subject':fingerprint(run),'decision':'approved',
                                 'preview_task_id':task['id'],'note':'Isolated automated fixture'},'test_fixture')
        production.staging(ref['id'],{'base_version':load_run(ref['id'])['version'],'events':[]})
        with self.assertRaisesRegex(ValueError,'staging/preview approval'):
            tasks.enqueue(ref['id'],{'operation':'build','idempotency_key':'stale_preview'},manual_only=True)

    def test_director_cannot_add_offsets_and_valid_output_preserves_original_controls(self):
        from pipeline.scvideo.studio.llm import invoke
        ref=self.reference();cfg=json.loads((episode(load_run(ref['id']))/'project.json').read_text())
        music=[{k:v for k,v in c.items() if k not in ('path','title','source_offset_seconds')}|{'asset_id':'air-usaf'} for c in cfg['music']]
        class Reply:
            def __init__(self,doc):self.doc=doc
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return json.dumps({'status':'completed','model':'gpt-6.1-terra','output':[
                {'type':'message','content':[{'type':'output_text','text':json.dumps(self.doc)}]}]}).encode()
        bad={'events':[{'id':'invented','type':'position','actor':'tenka','line':'T01','shift_x':123}],'music':music}
        with patch('pipeline.scvideo.studio.llm.provider_key',return_value='test-private-key'),patch('pipeline.scvideo.studio.llm.urllib.request.urlopen',return_value=Reply(bad)):
            with self.assertRaisesRegex(ValueError,'position offsets'):
                invoke(ref['id'],{'idempotency_key':'bad_director','base_version':1},'director')
        self.assertEqual(json.loads((episode(load_run(ref['id']))/'project.json').read_text()),cfg)
        good={'events':cfg['events'],'music':music}
        with patch('pipeline.scvideo.studio.llm.provider_key',return_value='test-private-key'),patch('pipeline.scvideo.studio.llm.urllib.request.urlopen',return_value=Reply(good)):
            result=invoke(ref['id'],{'idempotency_key':'good_director','base_version':1},'director')
        self.assertEqual(result['role'],'director');self.assertFalse(load_run(ref['id']).get('staging_review'))

    def test_model_gateway_caches_success_and_keeps_keys_out_of_receipts(self):
        from pipeline.scvideo.studio.llm import invoke
        class Reply:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return json.dumps({'id':'mock-response','status':'completed','model':'gpt-6.1-terra',
                'usage':{'input_tokens':10,'output_tokens':10},
                'output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(self.doc)}]}]}).encode()
        reply=Reply();reply.doc=self.doc
        request={'idempotency_key':'writer_once','base_version':1}
        with patch('pipeline.scvideo.studio.llm.provider_key',return_value='test-private-key'),patch('pipeline.scvideo.studio.llm.urllib.request.urlopen',return_value=reply) as transport:
            result=invoke(self.run['id'],request,'writer')
            self.assertEqual(result,invoke(self.run['id'],request,'writer'))
            self.assertEqual(transport.call_count,1)
        self.assertFalse(load_run(self.run['id'])['script_review'])
        for p in (run_dir(self.run['id'])/'llm').rglob('*.json'):
            self.assertNotIn('test-private-key',p.read_text(encoding='utf8'))

    def test_writing_only_cast_is_accepted_and_production_reports_gaps(self):
        catalog=self.client.get('/v1/catalog',headers=self.workflow).json()
        self.assertIn('producer',catalog['cast'])
        self.assertIn('president',catalog['cast'])
        self.assertIn('npc',catalog['cast'])
        self.assertEqual(catalog['cast']['amana']['voice'],'registered_reference')
        self.assertTrue(catalog['cast']['npc']['capability_gaps'])
        request={'schema':'scvideo.studio-run.v1','idempotency_key':'writing_only_'+secrets.token_hex(8),
                 'title':'Writing-only fixture','characters':['amana','npc'],
                 'brief':'A clerk scene for writing context only.','scene':{
                     'present':['amana','npc'],'relationship':'idol speaking to a clerk','goal':'Ask for a receipt',
                     'knowledge':{'amana':[],'npc':['works at the counter']}}}
        created=self.client.post('/v1/runs',json=request,headers=self.workflow)
        self.assertEqual(created.status_code,200,created.text)
        run=created.json();self.ids.append(run['id'])
        self.assertFalse(run['production_ready'])
        self.assertTrue(any(item['character']=='npc' and item['capability']=='voice' for item in run['capability_gaps']))
        context=self.client.get('/v1/runs/'+run['id']+'/context',headers=self.workflow)
        self.assertEqual(context.status_code,200,context.text)
        body=context.json()
        self.assertEqual(body['characters']['npc']['visual']['status'],'image_or_offscreen')
        self.assertTrue(any(item['speaker']=='amana' and item['target']=='npc' for item in body['addresses']))
        draft=self.client.post('/v1/runs/'+run['id']+'/draft',headers=self.workflow,json={
            'base_version':run['version'],
            'document':{'lines':[{'id':'N1','speaker':'npc','text_ja':'はい。','text_zh':'好的。'}]}})
        self.assertEqual(draft.status_code,409)
        self.assertIn('writing-only',draft.json()['error'])

    def test_model_unknown_result_blocks_new_attempt_without_fallback(self):
        from pipeline.scvideo.studio.llm import invoke
        with patch('pipeline.scvideo.studio.llm.provider_key',return_value='test-private-key'),patch('pipeline.scvideo.studio.llm.urllib.request.urlopen',side_effect=urllib.error.URLError('lost response')) as transport:
            with self.assertRaisesRegex(ValueError,'unknown'):invoke(self.run['id'],{'idempotency_key':'once','base_version':1},'writer')
            with self.assertRaisesRegex(ValueError,'unresolved'):invoke(self.run['id'],{'idempotency_key':'twice','base_version':1},'writer')
            self.assertEqual(transport.call_count,1)

