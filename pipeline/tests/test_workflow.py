from pathlib import Path
import copy
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from pipeline.scvideo.project import ROOT, read_json, write_json
from pipeline.scvideo.contracts import validate_native, validate_document, production_spec, file_sha
from pipeline.scvideo.timeline import compile_project
from pipeline.scvideo.workflow import state, submit, run, job_path, snapshot_episode, atomic

EP=ROOT/'episodes/halloween-twins-native'


@unittest.skipUnless(os.name=='nt','Windows sharing semantics')
class AtomicWriteTests(unittest.TestCase):
    def test_transient_reader_conflict_retries_only_replace_and_keeps_old_on_failure(self):
        with tempfile.TemporaryDirectory(prefix='atomic-test-',dir=ROOT/'.local/tmp') as folder:
            path=Path(folder)/'record.json';atomic(path,{'version':1})
            replace=os.replace;attempts=[];error=PermissionError('Isolated sharing-conflict fixture');error.winerror=32
            def conflict_then_replace(source,target):
                attempts.append(1)
                if len(attempts)<=2:raise error
                return replace(source,target)
            with patch('pipeline.scvideo.workflow.os.replace',side_effect=conflict_then_replace),patch('pipeline.scvideo.workflow.time.sleep'):
                atomic(path,{'version':2})
            self.assertEqual(len(attempts),3);self.assertEqual(read_json(path),{'version':2})
            with patch('pipeline.scvideo.workflow.os.replace',side_effect=error),patch('pipeline.scvideo.workflow.time.sleep'):
                with self.assertRaises(PermissionError):atomic(path,{'version':3})
            self.assertEqual(read_json(path),{'version':2});self.assertEqual(list(Path(folder).glob('*.tmp')),[])


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.folder=Path(tempfile.mkdtemp(prefix='workflow-test-',dir=ROOT/'episodes')).resolve()
        self.folder.rmdir()
        snapshot_episode(EP,self.folder)
        self.jobs=[]

    def tearDown(self):
        for p in [*self.jobs,self.folder]:
            if not p.resolve().is_relative_to(ROOT):raise ValueError('Test escaped sc')
            if p.exists():shutil.rmtree(p)

    def request(self,key):
        return {'schema':'scvideo.job-request.v1','episode':self.folder.relative_to(ROOT).as_posix(),
                'operation':'compile','idempotency_key':key}

    def test_dry_compile_preserves_approved_timeline(self):
        original=file_sha(EP/'.build/timeline.json')
        result=compile_project(EP,'demo',write=False)
        self.assertEqual(result,read_json(EP/'.build/timeline.json'))
        self.assertEqual(file_sha(EP/'.build/timeline.json'),original)
        with self.assertRaises(ValueError):compile_project(EP,'storyboard')
        self.assertEqual(file_sha(EP/'.build/timeline.json'),original)

    def test_unsupported_fields_and_missing_native_actions_stop(self):
        cfg=read_json(self.folder/'project.json');script=read_json(self.folder/cfg['script'])
        lines=[l for s in script['scenes'] for l in s['lines']]
        cfg['procedural_breathing']=True
        with self.assertRaisesRegex(ValueError,'unknown fields'):validate_native(self.folder,cfg,script,lines)
        del cfg['procedural_breathing']
        cfg['actors']['amana']['poses']['calm']['body']='invented_animation'
        with self.assertRaisesRegex(ValueError,'Missing native animation'):validate_native(self.folder,cfg,script,lines)
        with self.assertRaisesRegex(ValueError,'unknown field'):
            validate_document('job-request.v1',{**self.request('bad'),'shell':'anything'})

    def test_music_change_reuses_visual_dependencies(self):
        before=state(self.folder)
        cfg=read_json(self.folder/'project.json');cfg['music'][0]['gain_db']-=1;write_json(self.folder/'project.json',cfg)
        after=state(self.folder)
        self.assertEqual(before['stage_fingerprints']['render'],after['stage_fingerprints']['render'])
        self.assertNotEqual(before['stage_fingerprints']['mix'],after['stage_fingerprints']['mix'])

    def test_groups_must_partition_the_script(self):
        p=self.folder/'production/performance-groups.json';groups=read_json(p)
        groups['groups'][0]['line_ids'].append('R03');write_json(p,groups)
        with self.assertRaisesRegex(ValueError,'partition'):production_spec(self.folder)

    def test_job_idempotency_and_verified_artifacts(self):
        request=self.request('once');job=submit(request);self.jobs.append(job_path(job['id']))
        self.assertTrue((job_path(job['id'])/'writing-context.json').exists())
        self.assertFalse((ROOT/'characters/tenka/job.json').exists())
        self.assertIn('reference_sections',read_json(job_path(job['id'])/'writing-context.json')['characters']['tenka'])
        self.assertEqual(job['id'],submit(request)['id'])
        done=run(job['id']);self.assertEqual(done['status'],'succeeded')
        self.assertEqual(done['artifacts'],run(job['id'])['artifacts'])
        Path(ROOT/done['artifacts'][0]['path']).write_text('tampered')
        with self.assertRaisesRegex(ValueError,'artifacts changed'):submit(request)

    def test_pinned_snapshot_and_changed_input_rejected(self):
        request=self.request('pinned');job=submit(request);directory=job_path(job['id']);self.jobs.append(directory)
        p=directory/'work/episode.draft.json';p.write_text(p.read_text(encoding='utf8')+' ')
        with self.assertRaisesRegex(ValueError,'snapshot changed'):run(job['id'])
        p=self.folder/'episode.draft.json';p.write_text(p.read_text(encoding='utf8')+' ')
        with self.assertRaisesRegex(ValueError,'different request or inputs'):submit(request)

    def test_provider_timeout_is_not_retried_or_reserved_twice(self):
        from pipeline.scvideo.fish import synthesize
        folder=self.folder/'provider-test';folder.mkdir()
        write_json(folder/'project.json',{'voices':'voices.json'})
        write_json(folder/'voices.json',{'paid_usage':{'enabled':True,'authorization':'unit-test only','max_usd':.01}})
        task={'id':'L1','speaker':'tenka','model':'drama-3','reference_id':'test',
              'key':'network-test','path':'audio/takes/test.wav','text':'test','temperature':.7,'top_p':.7}
        with patch.dict(os.environ,{'FISH_AUDIO_API_KEY':'test-token'}),patch('urllib.request.urlopen',side_effect=urllib.error.URLError('test')) as net:
            with self.assertRaisesRegex(RuntimeError,'unknown'):synthesize(folder,[task])
            with self.assertRaisesRegex(ValueError,'pending/unknown'):synthesize(folder,[task])
            self.assertEqual(net.call_count,1)
        self.assertEqual(len(read_json(folder/'.build/paid-attempts.json')),1)
        self.assertEqual(read_json(folder/'production/provider-requests.json')['network-test']['status'],'unknown')


if __name__=='__main__':unittest.main()
