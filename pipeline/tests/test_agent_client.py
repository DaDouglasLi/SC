import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pipeline.scvideo.studio import client
from pipeline.scvideo.studio.store import ROOT,init_secrets


class AgentClientTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory(prefix='agent-client-',dir=ROOT/'.local/tmp')
        self.path=Path(self.directory.name)/'request.json';self.path.write_text('{}',encoding='utf8')
    def tearDown(self):self.directory.cleanup()

    def test_fixed_operations_and_explicit_review_provenance_fail_before_transport(self):
        with patch('pipeline.scvideo.studio.client.urllib.request.build_opener') as transport:
            for kwargs in (
                {'action':'arbitrary-shell'},
                {'action':'show','run':'../../outside'},
                {'action':'script-review','run':'a'*32,'request_path':self.path},
                {'action':'script-review','run':'a'*32,'request_path':self.path,'reviewer':True},
                {'action':'create','request_path':ROOT.parent/'outside.json'}):
                with self.assertRaises(ValueError):client.execute(**kwargs)
            transport.assert_not_called()

    def test_cli_uses_only_the_selected_credential_and_never_prints_it(self):
        class Reply:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return b'{"ok":true}'
        class Opener:
            def __init__(self):self.requests=[]
            def open(self,request,timeout):self.requests.append(request);return Reply()
        opener=Opener();stdout=io.StringIO()
        with patch('pipeline.scvideo.studio.client.urllib.request.build_opener',return_value=opener),contextlib.redirect_stdout(stdout):
            client.main(['catalog'])
        keys=init_secrets()
        self.assertEqual(opener.requests[0].full_url,'http://127.0.0.1:8766/v1/catalog')
        self.assertEqual(opener.requests[0].headers['Authorization'],'Bearer '+keys['workflow_token'])
        self.assertNotIn(keys['workflow_token'],stdout.getvalue());self.assertNotIn(keys['review_token'],stdout.getvalue())

    def test_invalid_output_path_prevents_a_mutating_request(self):
        with patch('pipeline.scvideo.studio.client.execute') as execute,contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):client.main(['create','--request',str(self.path),'--output',str(ROOT.parent/'outside.json')])
            execute.assert_not_called()

    def test_redirects_do_not_forward_credentials_and_timeouts_are_not_retried(self):
        self.assertIsNone(client.NoRedirect().redirect_request(None,None,302,'redirect',{},'https://example.com'))
        class Opener:
            def __init__(self):self.calls=0
            def open(self,*args,**kwargs):self.calls+=1;raise TimeoutError()
        opener=Opener()
        with patch('pipeline.scvideo.studio.client.urllib.request.build_opener',return_value=opener):
            with self.assertRaisesRegex(ValueError,'result unknown'):client.execute('create',request_path=self.path)
        self.assertEqual(opener.calls,1)
