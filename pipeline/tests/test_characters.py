from pathlib import Path
import tempfile
import shutil
import unittest
from pipeline.scvideo.project import ROOT, read_json
from pipeline.scvideo.characters import writing_context, materialize_actor
from pipeline.scvideo.contracts import file_sha


class CharacterProductionTests(unittest.TestCase):
    def test_all_profiles_have_source_bound_scene_conditioned_context(self):
        registry=read_json(ROOT/'characters/registry.json')['characters']
        self.assertEqual(len(registry),29)
        for cid in registry:
            scene={'present':[cid],'relationship':'speaking to an explicitly identified staff member',
                   'goal':'Prepare a short scene','knowledge':{cid:[]}}
            context=writing_context([cid],scene)
            char=context['characters'][cid]
            self.assertIn('自称',char['reference_sections'])
            self.assertIn('对他人的称呼',char['reference_sections'])
            self.assertEqual(char['sources']['source']['sha256'],read_json(ROOT/registry[cid]['profile'])['reference_sha256'])
            self.assertEqual(char['voice']['reference_id'],read_json(ROOT/'characters'/cid/'voice.source.json')['reference_id'])
        with self.assertRaises(ValueError):writing_context(['tenka'],{})
        with self.assertRaises(ValueError):writing_context(['tenka'],{'present':['tenka'],'relationship':'sisters','goal':'read','knowledge':{'tenka':[]}},{'tenka':['invented-topic']})

    def test_actor_materialization_preserves_original_assets_and_final(self):
        final=ROOT/'episodes/halloween-twins-native'
        with self.assertRaises(ValueError):materialize_actor('mano',final)
        with self.assertRaises(ValueError):materialize_actor('mano',ROOT/'episodes')
        folder=Path(tempfile.mkdtemp(prefix='character-test-',dir=ROOT/'episodes')).resolve()
        try:
            actor=materialize_actor('mano',folder,stage_x=380)
            self.assertEqual(actor['stage_x'],380)
            cap=read_json(ROOT/read_json(ROOT/'characters/registry.json')['characters']['mano']['capabilities'])
            for f in cap['files']:self.assertEqual(file_sha(folder/actor['asset_dir']/f['name']),f['sha256'])
            (folder/actor['asset_dir']/'data.atlas').write_text('different source',encoding='utf8')
            with self.assertRaises(ValueError):materialize_actor('mano',folder)
        finally:
            if not folder.is_relative_to(ROOT/'episodes'):raise ValueError('Test cleanup outside workspace')
            shutil.rmtree(folder)
