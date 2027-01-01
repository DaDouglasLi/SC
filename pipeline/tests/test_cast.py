import unittest
from pipeline.scvideo.project import ROOT, read_json
from pipeline.scvideo.cast import (
    address_findings, address_lookup, load_cast, require_capability, scene_context, trace_address,
)
from pipeline.scvideo.callnames import library_records, parse_writing_records
from pipeline.scvideo.characters import writing_context


class CastCapabilityTests(unittest.TestCase):
    def scene(self, ids, **extra):
        body = {
            'present': list(ids),
            'relationship': extra.pop('relationship', 'explicit scene relationship'),
            'goal': extra.pop('goal', 'Prepare a short scene'),
            'knowledge': {cid: extra.pop(cid, []) for cid in ids},
        }
        body.update(extra)
        return body

    def test_cast_separates_writing_visual_and_voice(self):
        cast = load_cast()
        registry = read_json(ROOT / 'characters/registry.json')['characters']
        self.assertEqual(len(registry), 29)
        self.assertEqual(set(registry), {cid for cid, entry in cast.items() if entry['production_registry']})
        for cid in ('amana', 'tenka'):
            self.assertEqual(cast[cid]['writing']['status'], 'available')
            self.assertEqual(cast[cid]['visual']['status'], 'native_spine')
            self.assertEqual(cast[cid]['voice']['status'], 'registered_reference')
        for cid in ('producer', 'president', 'npc'):
            self.assertFalse(cast[cid]['production_registry'])
            self.assertNotEqual(cast[cid]['voice']['status'], 'registered_reference')
            self.assertNotEqual(cast[cid]['visual']['status'], 'native_spine')
            with self.assertRaisesRegex(ValueError, 'no registered voice'):
                require_capability(cid, 'voice')
            with self.assertRaisesRegex(ValueError, 'no verified native visual'):
                require_capability(cid, 'visual')

    def test_directed_twin_addresses_are_not_reversed(self):
        amana_to_tenka = address_lookup('amana', 'tenka')
        tenka_to_amana = address_lookup('tenka', 'amana')
        self.assertEqual(amana_to_tenka['forms'], ['甜花ちゃん'])
        self.assertEqual(tenka_to_amana['forms'], ['なーちゃん'])
        self.assertNotEqual(amana_to_tenka['forms'], tenka_to_amana['forms'])
        self.assertTrue(any(item['kind'] == 'writing_section' for item in amana_to_tenka['evidence']))
        source = next(item['source'] for item in amana_to_tenka['evidence'] if item['kind'] == 'writing_section')
        self.assertTrue((ROOT / source['path']).is_file())
        self.assertEqual(source['sha256'], read_json(ROOT / 'characters/amana/writing.json')['source']['sha256'])

    def test_unknown_address_is_not_treated_as_forbidden(self):
        lookup = address_lookup('mano', 'hiori')
        self.assertEqual(lookup['status'], 'section_only')
        self.assertEqual(lookup['forms'], [])
        self.assertIn('not evidence', lookup['note'])
        with self.assertRaisesRegex(ValueError, 'Unknown target'):
            address_lookup('amana', 'not-a-character')

    def test_private_reading_npc_and_unknown_knowledge(self):
        context = scene_context(
            ['amana', 'tenka'],
            self.scene(['amana', 'tenka'], relationship='sisters talking privately',
                       audience='private', delivery='reading',
                       amana=['knows the quoted flyer'], tenka=[]),
        )
        self.assertEqual(context['audience']['mode'], 'private')
        self.assertEqual(context['delivery']['mode'], 'reading')
        self.assertIn('reading_mode', context['characters']['amana'])
        self.assertEqual(context['characters']['amana']['facts'], {})
        pair = {(item['speaker'], item['target']): item['forms'] for item in context['addresses']}
        self.assertEqual(pair[('amana', 'tenka')], ['甜花ちゃん'])
        self.assertEqual(pair[('tenka', 'amana')], ['なーちゃん'])

        npc_scene = scene_context(
            ['amana', 'npc'],
            self.scene(['amana', 'npc'], relationship='idol speaking to a clerk',
                       npc=['works at the counter']),
        )
        self.assertEqual(npc_scene['characters']['npc']['visual']['status'], 'image_or_offscreen')
        gaps = {(item['character'], item['capability']) for item in npc_scene['capability_gaps']}
        self.assertIn(('npc', 'voice'), gaps)
        self.assertIn(('npc', 'visual'), gaps)
        with self.assertRaisesRegex(ValueError, 'Unknown factual topic'):
            writing_context(['amana'], self.scene(['amana']), {'amana': ['invented-topic']})

    def test_producer_and_president_remain_distinct_and_unsourced_for_voice(self):
        context = scene_context(
            ['amana', 'producer', 'president'],
            self.scene(['amana', 'producer', 'president'],
                       relationship='office conversation',
                       producer=['requested the reading'],
                       president=['is the agency president']),
        )
        self.assertEqual(context['characters']['producer']['display_name'], '制作人')
        self.assertEqual(context['characters']['president']['display_name'], '天井努')
        self.assertNotEqual(context['characters']['producer']['id'], context['characters']['president']['id'])
        producer_address = address_lookup('amana', 'producer')
        self.assertEqual(producer_address['forms'], ['プロデューサーさん'])
        with self.assertRaisesRegex(ValueError, 'no dedicated writing sheet'):
            require_capability('producer', 'writing')
        self.assertTrue((ROOT / 'characters/library/sources/eidolon-sc/50fdaf61dc41535cf8a9ac33c3ffc73cc73b3b16/characters/world.json').is_file())
        self.assertTrue(context['characters']['president']['source']['path'].endswith('world.json'))

    def test_library_callnames_are_parsed_from_existing_sheets(self):
        cast = load_cast()
        registry = read_json(ROOT / 'characters/registry.json')['characters']
        self.assertEqual(len(registry), 29)
        for cid in registry:
            self.assertTrue(parse_writing_records(cid), cid)
        pairs = {(item['speaker'], item['target']): item for item in library_records()}
        self.assertGreaterEqual(len(pairs), 29)
        self.assertIn(('amana', 'chiyuki'), pairs)
        self.assertEqual(address_lookup('amana', 'chiyuki')['forms'][0], '千雪さん')
        self.assertEqual(address_lookup('kaho', 'chiyoko')['forms'], ['ちょこ先輩'])
        self.assertEqual(address_lookup('yuika', 'kogane')['forms'], ['こがたん'])
        hazuki = address_lookup('tenka', 'hazuki')
        self.assertEqual(hazuki['timeline'], 'early_then_later')
        self.assertIn('七草さん', hazuki['forms'] + hazuki['variants'])
        self.assertIn('はづきさん', hazuki['forms'] + hazuki['variants'])
        nichika = address_lookup('nichika', 'hazuki')
        self.assertIn('home', nichika['context'])
        self.assertIn('office', nichika['context'])
        self.assertEqual(address_lookup('producer', 'amana')['status'], 'undocumented')
        self.assertEqual(cast['npc']['visual']['status'], 'image_or_offscreen')

    def test_address_trace_reaches_source_hash_and_scene_context(self):
        traced = trace_address('amana', 'tenka')
        self.assertEqual(traced['lookup']['forms'], ['甜花ちゃん'])
        source_hashes = [step.get('source_sha256') for step in traced['trace'] if step['step'] == 'source']
        self.assertIn(read_json(ROOT / 'characters/amana/writing.json')['source']['sha256'], source_hashes)
        context = scene_context(
            ['amana', 'tenka'],
            self.scene(['amana', 'tenka'], relationship='sisters', delivery='reading'),
        )
        pair = {(item['speaker'], item['target']): item for item in context['addresses']}
        self.assertEqual(pair[('amana', 'tenka')]['forms'], ['甜花ちゃん'])
        self.assertEqual(pair[('tenka', 'amana')]['forms'], ['なーちゃん'])
        findings = address_findings('mano', 'hiori', used_form='灯織ちゃん', line_id='M1')
        self.assertTrue(findings)
        self.assertTrue(all(item['severity'] == 'note' for item in findings))
        self.assertTrue(all('not' in item['explanation'] for item in findings))
