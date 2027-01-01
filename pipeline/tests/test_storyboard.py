from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from pipeline.scvideo.contracts import file_sha, verify_policy
from pipeline.scvideo.project import ROOT, scoped, read_json
from pipeline.scvideo.storyboard import (
    accept_outline, check_snapshot, compile_storyboard, convert_legacy,
    diff_report, plan_backend, semantic_storyboard, validate_assets,
    validate_draft, verify_roundtrip,
)

FIXTURES = ROOT / 'pipeline/tests/fixtures/p2'
HALLOWEEN = ROOT / 'episodes/halloween-twins-native'
PROTECTED = {
    'FINAL.json': '3562cfe49b8d1a7d2776c24eca82e52955fc7655b3c7ca6a00c0205e6d477dcb',
    'video': '79cbdef20f7f392f834bb85af9815ee1c533689d6db6b8fb9e83abd3f72a548a',
}


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


class StoryboardTests(unittest.TestCase):
    def setUp(self):
        parent = scoped('.local/tests')
        parent.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(dir=parent)).resolve()

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def snapshot_from_fixtures(self):
        dest = self.folder / 'sample'
        dest.mkdir()
        shutil.copytree(FIXTURES / 'media', dest / 'media')
        for name, target in (
            ('outline.valid.json', 'outline.json'),
            ('storyboard.valid.json', 'storyboard.json'),
            ('assets.valid.json', 'assets.json'),
        ):
            shutil.copy2(FIXTURES / name, dest / target)
        return dest

    def test_valid_fixtures_pass_draft_and_semantics(self):
        outline = accept_outline(load_fixture('outline.valid.json'))
        self.assertEqual(outline['source'], load_fixture('outline.valid.json')['source'])
        self.assertEqual(outline['dialogue_source'], 'write')
        assets = load_fixture('assets.valid.json')
        validate_assets(assets, FIXTURES)
        storyboard = load_fixture('storyboard.valid.json')
        report = semantic_storyboard(storyboard, assets)
        self.assertEqual(report['scenes'], 2)
        self.assertEqual(report['lines'], 4)
        self.assertEqual(len(storyboard['cast']), 2)
        self.assertEqual(storyboard['locked_quotes'][0]['text'], '测试引文一句。')
        self.assertEqual(storyboard['groups'][0]['line_ids'], ['R01', 'R02'])
        self.assertEqual(storyboard['scenes'][0]['events'][0]['type'], 'slot_image')

    def test_invalid_schema_fixtures_fail(self):
        with self.assertRaises(ValueError):
            validate_draft('outline.v1', load_fixture('outline.missing.json'))
        with self.assertRaises(ValueError):
            validate_draft('assets.v1', load_fixture('assets.remote.json'))
        with self.assertRaises(ValueError):
            validate_draft('assets.v1', load_fixture('assets.path-escape.json'))
        with self.assertRaises(ValueError):
            validate_draft('storyboard.v1', load_fixture('storyboard.code.json'))
        with self.assertRaises(ValueError):
            validate_draft('storyboard.v1', load_fixture('storyboard.bone.json'))

    def test_semantic_rejects_unknown_character_and_cycles(self):
        assets = load_fixture('assets.valid.json')
        with self.assertRaisesRegex(ValueError, 'Unknown character'):
            semantic_storyboard(load_fixture('storyboard.unknown-character.json'), assets)
        with self.assertRaisesRegex(ValueError, 'cycle'):
            semantic_storyboard(load_fixture('storyboard.cycle.json'), assets)

    def test_outline_preserves_script_and_rejects_empty_or_missing(self):
        accepted = accept_outline(load_fixture('outline.with-script.json'))
        original = load_fixture('outline.with-script.json')
        self.assertEqual(accepted['source'], original['source'])
        self.assertEqual(accepted['dialogue_source'], 'existing')
        self.assertEqual(accepted['script']['lines'][0]['text_ja'], '测试引文一句。')
        self.assertEqual(accepted['script']['lines'][1]['text_ja'], 'これは何の文章？')
        with self.assertRaisesRegex(ValueError, 'Empty outline'):
            accept_outline({})
        with self.assertRaisesRegex(ValueError, 'Empty outline'):
            accept_outline('   ')
        with self.assertRaisesRegex(ValueError, 'missing required fields: source'):
            accept_outline(load_fixture('outline.empty.json'))
        with self.assertRaisesRegex(ValueError, 'missing required fields: ending'):
            accept_outline(load_fixture('outline.missing.json'))
        banned = load_fixture('outline.valid.json')
        banned['topic'] = 'auto pick'
        with self.assertRaisesRegex(ValueError, 'topic or expansion'):
            accept_outline(banned)

    def test_two_scene_and_image_fail_at_planning(self):
        assets = load_fixture('assets.valid.json')
        storyboard = load_fixture('storyboard.valid.json')
        semantic_storyboard(storyboard, assets)
        with self.assertRaisesRegex(ValueError, 'Compiler capability missing') as raised:
            plan_backend(storyboard, assets)
        gaps = {item['capability'] for item in raised.exception.gaps}
        self.assertIn('multiple_scenes', gaps)
        self.assertIn('slot_image', gaps)

    def test_writing_only_speaker_fails_planning(self):
        assets = load_fixture('assets.valid.json')
        storyboard = load_fixture('storyboard.valid.json')
        storyboard['cast'] = ['amana', 'producer']
        storyboard['scenes'] = [storyboard['scenes'][0]]
        storyboard['scenes'][0]['present'] = ['amana', 'producer']
        storyboard['scenes'][0]['visible'] = ['amana', 'producer']
        storyboard['scenes'][0]['events'] = []
        for line in storyboard['scenes'][0]['lines']:
            line['present'] = ['amana', 'producer']
            line['visible'] = ['amana', 'producer']
            if line['speaker'] == 'tenka':
                line['speaker'] = 'producer'
                line['voice_source'] = 'producer'
            if line.get('addressed_to') == 'tenka':
                line['addressed_to'] = 'producer'
        storyboard['groups'] = [group for group in storyboard['groups'] if group['id'] != 'T02']
        semantic_storyboard(storyboard, assets)
        with self.assertRaisesRegex(ValueError, 'Production capability missing'):
            plan_backend(storyboard, assets)

    def test_asset_digest_and_ownership_root(self):
        assets = load_fixture('assets.valid.json')
        broken = copy.deepcopy(assets)
        broken['assets'][0]['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            validate_assets(broken, FIXTURES)
        snapshot = self.snapshot_from_fixtures()
        checked = check_snapshot(snapshot)
        self.assertEqual(checked['scenes'], 2)

    def test_halloween_roundtrip_keeps_invariants(self):
        before = {
            'final': file_sha(HALLOWEEN / 'FINAL.json'),
            'project': file_sha(HALLOWEEN / 'project.json'),
            'script': file_sha(HALLOWEEN / 'episode.draft.json'),
            'selections': file_sha(HALLOWEEN / 'selections.json'),
            'video': file_sha(HALLOWEEN / 'output/halloween-native-sharp.mp4'),
        }
        self.assertEqual(before['final'], PROTECTED['FINAL.json'])
        self.assertEqual(before['video'], PROTECTED['video'])
        snapshot = self.folder / 'twins-snapshot'
        compiled = self.folder / 'twins-compiled'
        report = convert_legacy(HALLOWEEN, snapshot)
        self.assertTrue(report['preserved']['line_ids'])
        self.assertTrue(report['preserved']['dialogue'])
        self.assertEqual(report['preserved']['selected_audio'], 19)
        self.assertTrue(report['preserved']['events'])
        self.assertTrue(report['preserved']['music'])
        compile_storyboard(snapshot, compiled)
        verified = verify_roundtrip(HALLOWEEN, snapshot, compiled)
        self.assertEqual(verified['frames'], 5853)
        self.assertEqual(verified['lines'], 19)
        self.assertEqual(verified['selected_audio'], 19)
        self.assertEqual(verified['music'], [{'id': 'reading-air', 'start': 733, 'end': 3979}])
        original_events = read_json(HALLOWEEN / '.build/timeline.json')['events']
        self.assertEqual(
            [{'id': event['id'], 'line': event['line'], 'frame': event['frame']} for event in original_events],
            verified['events'],
        )
        self.assertEqual(file_sha(HALLOWEEN / 'FINAL.json'), before['final'])
        self.assertEqual(file_sha(HALLOWEEN / 'project.json'), before['project'])
        self.assertEqual(file_sha(HALLOWEEN / 'episode.draft.json'), before['script'])
        self.assertEqual(file_sha(HALLOWEEN / 'selections.json'), before['selections'])
        self.assertEqual(file_sha(HALLOWEEN / 'output/halloween-native-sharp.mp4'), before['video'])
        verify_policy()
        shutil.rmtree(snapshot)
        shutil.rmtree(compiled)
        self.assertTrue((HALLOWEEN / 'episode.draft.json').exists())
        self.assertEqual(file_sha(HALLOWEEN / 'FINAL.json'), before['final'])

    def test_failed_conversion_leaves_source_and_discards_snapshot(self):
        before = file_sha(HALLOWEEN / 'project.json')
        dest = HALLOWEEN / 'p2-should-not-write'
        with self.assertRaisesRegex(ValueError, 'independent directory'):
            convert_legacy(HALLOWEEN, dest)
        self.assertFalse(dest.exists())
        self.assertEqual(file_sha(HALLOWEEN / 'project.json'), before)
        broken = self.folder / 'broken-out'
        with self.assertRaises((ValueError, FileNotFoundError)):
            convert_legacy(self.folder / 'missing-episode', broken)
        self.assertFalse(broken.exists())
