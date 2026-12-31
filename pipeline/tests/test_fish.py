import json
import os
import unittest
import tempfile
import shutil
from pathlib import Path
from unittest.mock import patch
from pipeline.scvideo.fish import jobs,api_key,reserve_paid_request
from pipeline.scvideo.project import ROOT,write_json,read_json


class FishTests(unittest.TestCase):
    def test_existing_character_ids_and_no_credentials_in_plan(self):
        _,tasks=jobs('pipeline/tests/fixtures/legacy-v1',['T01','A02'],1)
        self.assertEqual({t['speaker']:t['reference_id'] for t in tasks},{
            'tenka':'7f50c8ef897c402fa7967a11aa94261e',
            'amana':'d5a68fc022604b23b94e2a0b9f823b59'})
        self.assertTrue(all(t['provider']=='fish_audio' and t['model']=='s2.1-pro-free' for t in tasks))
        self.assertTrue(all('api_key' not in t and 'Authorization' not in t for t in tasks))

    def test_environment_credential_is_not_written_to_jobs(self):
        with patch.dict(os.environ,{'FISH_AUDIO_API_KEY':'test-only-token'}):
            self.assertEqual(api_key(),'test-only-token')
            _,tasks=jobs('pipeline/tests/fixtures/legacy-v1',['T01'],1)
            self.assertNotIn('test-only-token',json.dumps(tasks))

    def test_paid_model_requires_authorization_and_caps_attempts(self):
        parent=ROOT/'.local/tests';parent.mkdir(parents=True,exist_ok=True)
        folder=Path(tempfile.mkdtemp(dir=parent)).resolve()
        try:
            write_json(folder/'project.json',{'voices':'voices.json'})
            write_json(folder/'voices.json',{})
            task={'model':'drama-3','key':'x','id':'L1','text':'abcd'}
            with self.assertRaisesRegex(ValueError,'authorization'):reserve_paid_request(folder,task)
            write_json(folder/'voices.json',{'paid_usage':{'enabled':True,'authorization':'test','max_usd':.0003}})
            self.assertAlmostEqual(reserve_paid_request(folder,task),.0002)
            with self.assertRaisesRegex(ValueError,'budget exceeded'):reserve_paid_request(folder,task)
            self.assertEqual(len(read_json(folder/'.build/paid-attempts.json')),1)
            with self.assertRaisesRegex(ValueError,'Unsupported'):reserve_paid_request(folder,{**task,'model':'drama-3-typo'})
            self.assertIsNone(reserve_paid_request(folder,{**task,'model':'s2.1-pro-free'}))
        finally:
            if not folder.is_relative_to(ROOT):raise RuntimeError('Cleanup escaped sc')
            shutil.rmtree(folder)


if __name__=='__main__':unittest.main()
