"""Offline outline, storyboard and asset contracts for P2.

This module does not submit work to the live studio service. New schema names
stay separate from studio-run.v1. Structure uses Draft 2020-12; semantic checks
are separate. The legacy restricted validator is not extended.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from .cast import capability_gaps, load_cast
from .contracts import file_sha, verify_policy
from .project import ROOT, scoped, read_json, write_json
from .timeline import compile_project

ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
CHAR_RE = re.compile(r'^[a-z0-9_-]+$')
SHA_RE = re.compile(r'^[0-9a-f]{64}$')
FORBIDDEN_KEYS = {
    'command', 'commands', 'code', 'shell', 'python', 'javascript', 'eval',
    'bones', 'bone', 'skeleton_edit', 'url', 'href',
}
FORBIDDEN_OUTLINE_KEYS = {
    'topic', 'topics', 'auto_synopsis', 'synopsis', 'expand_outline',
    'generate_outline', 'pick_topic',
}
BACKEND_EVENT_TYPES = {'pose', 'gesture', 'position'}
UNSUPPORTED_EVENT_TYPES = {'slot_image', 'fullscreen_still', 'background'}
ASSET_SUFFIX = {
    'image': {'.png', '.jpg', '.jpeg', '.webp'},
    'background': {'.png', '.jpg', '.jpeg', '.webp'},
    'ui': {'.png', '.jpg', '.jpeg', '.webp'},
    'audio': {'.wav'},
    'music': {'.mp3', '.wav', '.m4a'},
    'quote': {'.txt'},
    'spine_atlas': {'.atlas'},
    'spine_skeleton': {'.json'},
    'spine_texture': {'.png'},
}
LINE_KIND_TO_LEGACY = {
    'dialogue': 'original_dialogue',
    'original_dialogue': 'original_dialogue',
    'verbatim_reading': 'verbatim_reading',
}
COPY_NAMES = (
    'project.json', 'episode.draft.json', 'voices.json', 'selections.json',
    'overrides.json', 'reading.original.ja.txt',
)
COPY_DIRS = ('assets', 'audio/selected', 'production')


def validate_draft(name, value):
    from jsonschema import Draft202012Validator
    schema = read_json(ROOT / 'contracts' / f'{name}.schema.json')
    errors = list(Draft202012Validator(schema).iter_errors(value))
    if errors:
        error = errors[0]
        field = '.'.join(str(p) for p in error.absolute_path) or '$'
        raise ValueError(f'{name}: invalid {field} ({error.validator})')
    return value


def _walk_forbidden(value, path='$'):
    if isinstance(value, dict):
        for key, child in value.items():
            here = f'{path}.{key}'
            if key in FORBIDDEN_KEYS:
                raise ValueError(f'Forbidden field {here}')
            if isinstance(child, str) and _looks_remote_or_escape(child) and key in {
                'path', 'asset', 'background', 'audio', 'file', 'src',
            }:
                raise ValueError(f'Unconstrained path or remote address at {here}')
            _walk_forbidden(child, here)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            _walk_forbidden(child, f'{path}[{i}]')


def _looks_remote_or_escape(value):
    lowered = value.lower()
    return (
        '://' in lowered or lowered.startswith('http:') or lowered.startswith('https:')
        or value.startswith('/') or value.startswith('\\') or '..' in Path(value).parts
        or (len(value) >= 2 and value[1] == ':')
    )


def _require_id(value, label):
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValueError(f'Unsafe {label}: {value}')
    return value


def _unique(ids, label):
    seen = set()
    for item in ids:
        if item in seen:
            raise ValueError(f'Duplicate {label}: {item}')
        seen.add(item)
    return seen


def missing_outline_fields(value):
    missing = []
    if not isinstance(value, dict) or not value:
        return ['source', 'cast', 'beats', 'ending']
    source = value.get('source')
    if not isinstance(source, str) or not source.strip():
        missing.append('source')
    cast = value.get('cast')
    if not isinstance(cast, list) or not cast:
        missing.append('cast')
    beats = value.get('beats')
    if not isinstance(beats, list) or not [b for b in beats if isinstance(b, str) and b.strip()]:
        missing.append('beats')
    ending = value.get('ending')
    if not isinstance(ending, str) or not ending.strip():
        missing.append('ending')
    return missing


def accept_outline(value):
    """Preserve user outline text. Map fields only. Never invent plot."""
    if value is None or value == '' or value == {} or value == []:
        raise ValueError('Empty outline input is rejected')
    if isinstance(value, str):
        if not value.strip():
            raise ValueError('Empty outline input is rejected')
        raise ValueError('Outline is missing structured fields: cast, beats, ending')
    if not isinstance(value, dict):
        raise ValueError('Outline input must be an object')
    extra = sorted(set(value) & FORBIDDEN_OUTLINE_KEYS)
    if extra:
        raise ValueError('Outline intake does not accept topic or expansion fields: ' + ', '.join(extra))
    _walk_forbidden(value)
    missing = missing_outline_fields(value)
    if missing:
        raise ValueError('Outline is missing required fields: ' + ', '.join(missing))
    payload = dict(value)
    payload.setdefault('schema', 'scvideo.outline.v1')
    payload['source'] = value['source']
    validate_draft('outline.v1', payload)
    semantic_outline(payload)
    script = payload.get('script')
    result = {
        'schema': 'scvideo.outline.v1',
        'source': payload['source'],
        'source_reference': payload.get('source_reference'),
        'mapping': {
            'cast': list(payload['cast']),
            'beats': list(payload['beats']),
            'ending': payload['ending'],
            'locked_quotes': list(payload.get('locked_quotes') or []),
            'scenes': list(payload.get('scenes') or []),
        },
        'dialogue_source': 'existing' if script else 'write',
        'script': script,
        'missing': [],
    }
    if script:
        result['script'] = {
            'lines': [
                {
                    'id': line['id'],
                    'speaker': line['speaker'],
                    'kind': line.get('kind', 'dialogue'),
                    'text_ja': line['text_ja'],
                    'text_zh': line['text_zh'],
                }
                for line in script['lines']
            ]
        }
    return result


def semantic_outline(outline):
    cast = load_cast()
    for cid in outline['cast']:
        if cid not in cast:
            raise ValueError('Unknown character ID: ' + cid)
    if outline.get('script'):
        ids = []
        for line in outline['script']['lines']:
            ids.append(line['id'])
            if line['speaker'] not in outline['cast']:
                raise ValueError(f'Script speaker is not in outline cast: {line["speaker"]}')
        _unique(ids, 'script line ID')
        locked = ''.join(outline.get('locked_quotes') or [])
        if locked:
            body = ''.join(
                line['text_ja'] for line in outline['script']['lines']
                if line.get('kind') == 'verbatim_reading'
            )
            if locked != body and locked not in body:
                raise ValueError('Locked quote is not preserved in the supplied script')
    for scene in outline.get('scenes') or []:
        for cid in scene.get('present') or []:
            if cid not in outline['cast']:
                raise ValueError(f'Scene present is outside outline cast: {cid}')
    return outline


def resolve_asset(entry, root):
    path = entry['path']
    if _looks_remote_or_escape(path):
        raise ValueError(f'Unconstrained asset path: {entry["id"]}')
    target = scoped(path, root)
    if not target.is_relative_to(root.resolve()):
        raise ValueError(f'Asset escaped snapshot: {entry["id"]}')
    if not target.is_file():
        raise ValueError(f'Asset is not readable: {entry["id"]}')
    suffix = target.suffix.lower()
    allowed = ASSET_SUFFIX.get(entry['type'], set())
    if suffix not in allowed:
        raise ValueError(f'Asset type does not match file: {entry["id"]}')
    data = target.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != entry['sha256']:
        raise ValueError(f'Asset digest mismatch: {entry["id"]}')
    if len(data) != entry['bytes']:
        raise ValueError(f'Asset size mismatch: {entry["id"]}')
    return target


def validate_assets(assets, root, *, require_files=True):
    validate_draft('assets.v1', assets)
    _walk_forbidden(assets)
    ids = []
    paths = []
    resolved = {}
    for entry in assets['assets']:
        ids.append(entry['id'])
        paths.append(entry['path'])
        if not SHA_RE.fullmatch(entry['sha256']):
            raise ValueError(f'Invalid asset digest: {entry["id"]}')
        if require_files:
            resolved[entry['id']] = resolve_asset(entry, Path(root))
    _unique(ids, 'asset ID')
    _unique(paths, 'asset path')
    return resolved


def _line_index(storyboard):
    lines = []
    scenes = {}
    for scene in storyboard['scenes']:
        scenes[scene['id']] = scene
        for line in scene['lines']:
            lines.append((scene, line))
    return lines, scenes


def _anchor_key(anchor, order):
    line = anchor['line']
    if line not in order:
        raise ValueError('Unknown anchor line: ' + line)
    at = {'start': 0, 'voice_end': 1, 'end': 2}[anchor['at']]
    return (order[line], at, anchor.get('offset_frames', 0))


def semantic_storyboard(storyboard, assets=None, *, production=False):
    validate_draft('storyboard.v1', storyboard)
    _walk_forbidden(storyboard)
    cast_ids = set(storyboard['cast'])
    registered = load_cast()
    for cid in storyboard['cast']:
        if cid not in registered:
            raise ValueError('Unknown character ID: ' + cid)
    scene_ids = _unique([scene['id'] for scene in storyboard['scenes']], 'scene ID')
    line_pairs, _ = _line_index(storyboard)
    line_ids = _unique([line['id'] for _, line in line_pairs], 'line ID')
    order = {line['id']: i for i, (_, line) in enumerate(line_pairs)}
    asset_ids = {entry['id'] for entry in (assets or {}).get('assets', [])}
    group_ids = _unique([group['id'] for group in storyboard['groups']], 'group ID')
    grouped = {}
    for group in storyboard['groups']:
        for lid in group['line_ids']:
            if lid not in line_ids:
                raise ValueError(f'Group {group["id"]} references unknown line {lid}')
            if lid in grouped:
                raise ValueError(f'Line {lid} belongs to more than one group')
            grouped[lid] = group['id']
    event_ids = []
    until_graph = {}
    for scene in storyboard['scenes']:
        if assets is not None and scene['background'] not in asset_ids:
            raise ValueError('Unknown background asset: ' + scene['background'])
        for cid in scene['present']:
            if cid not in cast_ids:
                raise ValueError(f'Scene present is outside storyboard cast: {cid}')
        for cid in scene.get('visible') or []:
            if cid not in scene['present']:
                raise ValueError(f'Visible character is not present: {cid}')
        for line in scene['lines']:
            if line['speaker'] not in cast_ids:
                raise ValueError('Unknown speaker: ' + line['speaker'])
            if line['speaker'] not in scene['present'] and line.get('voice_source', line['speaker']) == line['speaker']:
                raise ValueError(f'Speaker is not present: {line["id"]}')
            addressed = line.get('addressed_to')
            if addressed and addressed not in cast_ids:
                raise ValueError('Unknown addressee: ' + addressed)
            for field in ('present', 'visible'):
                for cid in line.get(field) or []:
                    if cid not in cast_ids:
                        raise ValueError(f'Unknown {field} character on {line["id"]}: {cid}')
            voice = line.get('voice_source', line['speaker'])
            if voice not in registered:
                raise ValueError('Unknown voice source: ' + voice)
            group = line.get('performance_group')
            if group:
                if group not in group_ids:
                    raise ValueError(f'Unknown performance group: {group}')
                if grouped.get(line['id']) != group:
                    raise ValueError(f'Line {line["id"]} group does not match {group}')
            if line.get('audio') and assets is not None and line['audio'] not in asset_ids:
                raise ValueError('Unknown audio asset: ' + line['audio'])
        for event in scene.get('events') or []:
            event_ids.append(event['id'])
            if event['anchor']['line'] not in line_ids:
                raise ValueError('Event anchor line is missing: ' + event['id'])
            if event.get('actor') and event['actor'] not in cast_ids:
                raise ValueError('Unknown event actor: ' + event['actor'])
            if event.get('asset'):
                if assets is not None and event['asset'] not in asset_ids:
                    raise ValueError('Unknown event asset: ' + event['asset'])
            until = event.get('until') or {}
            if until.get('line') and until['line'] not in line_ids:
                raise ValueError('Event until line is missing: ' + event['id'])
            if until.get('event'):
                until_graph[event['id']] = until['event']
            if until.get('line'):
                start = _anchor_key(event['anchor'], order)
                end = _anchor_key({'line': until['line'], 'at': until.get('at', 'end'),
                                   'offset_frames': until.get('offset_frames', 0)}, order)
                if not start < end:
                    raise ValueError(f'Event interval is empty or reversed: {event["id"]}')
    _unique(event_ids, 'event ID')
    known_events = set(event_ids)
    for src, dst in until_graph.items():
        if dst not in known_events:
            raise ValueError(f'Event until target is missing: {src}')
    _detect_cycles(until_graph)
    for quote in storyboard.get('locked_quotes') or []:
        body = ''.join(
            line['text_ja'] for _, line in line_pairs
            if line['id'] in (quote.get('line_ids') or line_ids)
            and line.get('kind') == 'verbatim_reading'
        )
        if quote.get('line_ids'):
            body = ''.join(
                next(line['text_ja'] for _, line in line_pairs if line['id'] == lid)
                for lid in quote['line_ids']
            )
        if quote['text'] not in body and quote['text'] != body:
            raise ValueError('Locked quote is not preserved: ' + quote['id'])
        for lid in quote.get('line_ids') or []:
            if lid not in line_ids:
                raise ValueError('Locked quote references unknown line: ' + lid)
    for cue in storyboard.get('music') or []:
        if assets is not None and cue['asset'] not in asset_ids:
            raise ValueError('Unknown music asset: ' + cue['asset'])
        start = _anchor_key(cue['start'], order)
        end = _anchor_key(cue['end'], order)
        if not start < end:
            raise ValueError('Music interval is empty or reversed: ' + cue['id'])
        if cue.get('source_offset_seconds', 0):
            raise ValueError('Nonzero music source offset is not implemented')
    if production:
        gaps = capability_gaps(storyboard['cast'])
        speakers = {line['speaker'] for _, line in line_pairs}
        speaker_gaps = [gap for gap in gaps if gap['character'] in speakers]
        if speaker_gaps:
            names = ', '.join(f'{g["character"]}/{g["capability"]}' for g in speaker_gaps)
            raise ValueError('Production capability missing: ' + names)
    return {
        'scenes': len(storyboard['scenes']),
        'lines': len(line_pairs),
        'groups': len(storyboard['groups']),
        'events': len(event_ids),
        'scene_ids': sorted(scene_ids),
    }


def _detect_cycles(graph):
    visiting, visited = set(), set()

    def walk(node):
        if node in visiting:
            raise ValueError('Reference cycle: ' + node)
        if node in visited:
            return
        visiting.add(node)
        nxt = graph.get(node)
        if nxt:
            walk(nxt)
        visiting.remove(node)
        visited.add(node)

    for node in graph:
        walk(node)


def plan_backend(storyboard, assets=None):
    """Fail at planning time for capabilities the current compiler cannot execute."""
    semantic_storyboard(storyboard, assets, production=True)
    gaps = []
    if len(storyboard['scenes']) != 1:
        gaps.append({
            'capability': 'multiple_scenes',
            'detail': 'Current backend compiles one scene only',
        })
    backgrounds = {scene['background'] for scene in storyboard['scenes']}
    if len(backgrounds) > 1:
        gaps.append({
            'capability': 'multiple_backgrounds',
            'detail': 'Current backend uses one registered background',
        })
    for scene in storyboard['scenes']:
        for event in scene.get('events') or []:
            if event['type'] in UNSUPPORTED_EVENT_TYPES:
                gaps.append({
                    'capability': event['type'],
                    'event': event['id'],
                    'detail': 'Current compiler does not execute this event type',
                })
            elif event['type'] not in BACKEND_EVENT_TYPES:
                gaps.append({
                    'capability': event['type'],
                    'event': event['id'],
                    'detail': 'Unknown event type for current compiler',
                })
    if gaps:
        names = ', '.join(sorted({item['capability'] for item in gaps}))
        error = ValueError('Compiler capability missing: ' + names)
        error.gaps = gaps
        raise error
    return {'ok': True, 'scenes': 1, 'backend': 'legacy-single-scene'}


def load_snapshot(folder):
    folder = scoped(folder)
    outline = read_json(folder / 'outline.json')
    storyboard = read_json(folder / 'storyboard.json')
    assets = read_json(folder / 'assets.json')
    return folder, outline, storyboard, assets


def check_snapshot(folder, *, production=False):
    folder, outline, storyboard, assets = load_snapshot(folder)
    accept_outline(outline)
    resolved = validate_assets(assets, folder)
    semantic_storyboard(storyboard, assets, production=production)
    return {
        'folder': str(folder),
        'assets': len(resolved),
        'scenes': len(storyboard['scenes']),
        'lines': sum(len(scene['lines']) for scene in storyboard['scenes']),
    }


def _copy_file(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _asset_entry(asset_id, kind, path, source, owner=None):
    data = path.read_bytes()
    entry = {
        'id': asset_id,
        'type': kind,
        'path': path.as_posix(),
        'sha256': hashlib.sha256(data).hexdigest(),
        'source': source,
        'bytes': len(data),
    }
    if owner:
        entry['owner'] = owner
    return entry


def _legacy_kind(kind):
    return LINE_KIND_TO_LEGACY.get(kind or 'original_dialogue', 'original_dialogue')


def convert_legacy(project, dest):
    """Read a legacy episode and write a new snapshot. Never rewrite the source."""
    source = scoped(project)
    dest = scoped(dest)
    if dest == source or dest.is_relative_to(source):
        raise ValueError('Conversion output must be an independent directory')
    if dest.exists():
        raise ValueError('Conversion output already exists; discard it before retrying')
    verify_policy()
    cfg = read_json(source / 'project.json')
    episode = read_json(scoped(cfg['script'], source))
    groups_path = source / 'production' / 'performance-groups.json'
    groups_doc = read_json(groups_path) if groups_path.exists() else {'groups': []}
    scene_state = read_json(source / 'production' / 'scene-state.json') if (source / 'production' / 'scene-state.json').exists() else {}
    selections = read_json(source / 'selections.json') if (source / 'selections.json').exists() else {}
    voices = read_json(scoped(cfg['voices'], source)) if cfg.get('voices') else {}
    quote_text = ''
    if cfg.get('quote_file'):
        quote_text = scoped(cfg['quote_file'], source).read_text(encoding='utf-8').strip()
    dest.mkdir(parents=True)
    leftovers = []
    try:
        for name in COPY_NAMES:
            src = source / name
            if src.exists():
                _copy_file(src, dest / 'legacy' / name)
        for relative in COPY_DIRS:
            src = source / relative
            if src.exists():
                shutil.copytree(src, dest / relative, dirs_exist_ok=True)
        assets = []
        path_ids = {}

        def register(asset_id, kind, relative, source_label):
            src = scoped(relative, source)
            if not src.is_file():
                leftovers.append({'field': relative, 'reason': 'missing source file'})
                return None
            target_rel = Path(relative)
            _copy_file(src, dest / target_rel)
            entry = _asset_entry(asset_id, kind, dest / target_rel, source_label, owner=source.name)
            entry['path'] = target_rel.as_posix()
            assets.append(entry)
            path_ids[target_rel.as_posix()] = asset_id
            return asset_id

        theme = cfg.get('theme') or {}
        if theme.get('background'):
            register('background', 'background', theme['background'], 'legacy theme.background')
        if theme.get('ui_frame'):
            register('ui_frame', 'ui', theme['ui_frame'], 'legacy theme.ui_frame')
        for actor, settings in (cfg.get('actors') or {}).items():
            base = settings.get('asset_dir')
            if not base:
                continue
            register(f'{actor}_atlas', 'spine_atlas', f'{base}/data.atlas', f'legacy actor {actor}')
            register(f'{actor}_skeleton', 'spine_skeleton', f'{base}/data.json', f'legacy actor {actor}')
            register(f'{actor}_texture', 'spine_texture', f'{base}/data.png', f'legacy actor {actor}')
        for cue in cfg.get('music') or []:
            register(cue['id'], 'music', cue['path'], 'legacy music')
        if cfg.get('quote_file'):
            register('locked_quote', 'quote', cfg['quote_file'], 'legacy quote_file')
        line_audio = {}
        for scene in episode['scenes']:
            for line in scene['lines']:
                choice = selections.get(line['id'])
                relative = (choice or {}).get('path') or line.get('audio')
                if not relative:
                    leftovers.append({'field': line['id'], 'reason': 'no selected audio path'})
                    continue
                asset_id = f'audio_{line["id"]}'
                register(asset_id, 'audio', relative, 'legacy selected audio')
                line_audio[line['id']] = asset_id
                if choice and choice.get('sha256'):
                    actual = file_sha(scoped(relative, source))
                    if actual != choice['sha256']:
                        raise ValueError(f'Selected audio changed: {line["id"]}')

        groups = []
        grouped = {}
        for group in groups_doc.get('groups') or []:
            groups.append({'id': group['id'], 'line_ids': list(group['line_ids'])})
            for lid in group['line_ids']:
                grouped[lid] = group['id']
        scenes = []
        all_lines = []
        for scene in episode['scenes']:
            lines = []
            for line in scene['lines']:
                direction = dict(line.get('direction') or {})
                item = {
                    'id': line['id'],
                    'speaker': line['speaker'],
                    'addressed_to': direction.get('addressed_to'),
                    'present': list(direction.get('audience') or episode.get('actors') or []),
                    'visible': list(episode.get('actors') or []),
                    'voice_source': line['speaker'],
                    'kind': _legacy_kind(line.get('kind')),
                    'text_ja': line['text_ja'],
                    'text_zh': line['text_zh'],
                    'performance_group': grouped.get(line['id'], line['id']),
                    'locks': ['text_ja'] if line.get('kind') == 'verbatim_reading' else [],
                }
                if line.get('tts_text_ja'):
                    item['tts_text_ja'] = line['tts_text_ja']
                if line['id'] in line_audio:
                    item['audio'] = line_audio[line['id']]
                if 'pre_ms' in line:
                    item['pre_ms'] = line['pre_ms']
                if 'post_ms' in line:
                    item['post_ms'] = line['post_ms']
                if direction:
                    item['direction'] = {k: direction[k] for k in direction if k in {
                        'addressed_to', 'audience', 'importance', 'face_semantic',
                        'listener', 'notes', 'body_pose', 'listener_body',
                    }}
                if not item.get('addressed_to'):
                    item.pop('addressed_to', None)
                if not item['locks']:
                    item.pop('locks')
                lines.append(item)
                all_lines.append(line)
                if line['id'] not in grouped:
                    groups.append({'id': line['id'], 'line_ids': [line['id']]})
                    grouped[line['id']] = line['id']
            events = []
            if len(episode['scenes']) == 1:
                for event in cfg.get('events') or []:
                    mapped = {
                        'id': event['id'],
                        'type': event['type'],
                        'anchor': {
                            'line': event['line'],
                            'at': event.get('anchor', 'start'),
                            'offset_frames': event.get('offset_frames', 0),
                        },
                        'actor': event['actor'],
                    }
                    for key in ('pose', 'body_pose', 'animation', 'duration_frames',
                                'from_x', 'shift_x', 'transition_frames', 'easing'):
                        if key in event:
                            mapped[key] = event[key]
                    events.append(mapped)
            scenes.append({
                'id': scene['id'],
                'background': 'background',
                'present': list(scene_state.get('present') or episode.get('actors') or []),
                'visible': list(episode.get('actors') or []),
                'goal': scene_state.get('goal', ''),
                'knowledge': scene_state.get('knowledge') or {},
                'lines': lines,
                'events': events,
            })
        music = []
        for cue in cfg.get('music') or []:
            music.append({
                'id': cue['id'],
                'title': cue.get('title', cue['id']),
                'asset': cue['id'],
                'start': {'line': cue['start_line'], 'at': cue.get('start_anchor', 'start')},
                'end': {'line': cue['end_line'], 'at': cue.get('end_anchor', 'voice_end')},
                'gain_db': cue['gain_db'],
                'fade_in_seconds': cue.get('fade_in_seconds', 0),
                'fade_out_seconds': cue.get('fade_out_seconds', 0),
                'source_offset_seconds': cue.get('source_offset_seconds', 0),
            })
        quote_ids = [line['id'] for line in all_lines if line.get('kind') == 'verbatim_reading']
        storyboard = {
            'schema': 'scvideo.storyboard.v1',
            'id': source.name.replace('.', '_'),
            'title': cfg.get('title', source.name),
            'cast': list(episode.get('actors') or cfg.get('actors') or []),
            'scenes': scenes,
            'groups': groups,
        }
        if quote_text:
            storyboard['locked_quotes'] = [{
                'id': 'locked_quote',
                'text': quote_text,
                'line_ids': quote_ids,
            }]
        if music:
            storyboard['music'] = music
        outline_source = scene_state.get('source') or cfg.get('script_approval_source') or cfg.get('title') or source.name
        outline = {
            'schema': 'scvideo.outline.v1',
            'source': outline_source,
            'source_reference': source.relative_to(ROOT).as_posix(),
            'cast': list(storyboard['cast']),
            'beats': [scene_state.get('goal') or 'Preserve the existing episode plot'],
            'ending': scene_state.get('goal') or 'Preserve the existing episode ending',
            'locked_quotes': [quote_text] if quote_text else [],
            'scenes': [{
                'id': scene['id'],
                'goal': scene.get('goal') or scene_state.get('goal') or scene['id'],
                'present': scene['present'],
                'knowledge': scene.get('knowledge') or {},
            } for scene in scenes],
            'script': {
                'lines': [{
                    'id': line['id'],
                    'speaker': line['speaker'],
                    'kind': _legacy_kind(line.get('kind')),
                    'text_ja': line['text_ja'],
                    'text_zh': line['text_zh'],
                } for line in all_lines]
            },
        }
        sidecar = {
            'schema': 'scvideo.legacy-sidecar.v1',
            'source': source.relative_to(ROOT).as_posix(),
            'project': cfg,
            'episode_header': {k: episode[k] for k in episode if k != 'scenes'},
            'scene_headers': [{k: scene[k] for k in scene if k != 'lines'} for scene in episode['scenes']],
            'line_passthrough': {
                line['id']: {
                    key: line[key] for key in ('status', 'audio', 'target_start_frame', 'target_end_frame')
                    if key in line
                } for line in all_lines
            },
            'voices': voices,
            'selections': selections,
            'overrides': read_json(source / 'overrides.json') if (source / 'overrides.json').exists() else {},
            'scene_state': scene_state,
            'performance_groups': groups_doc,
            'unexpressed': leftovers + [
                {'field': 'episode.planning', 'reason': 'kept in sidecar only'},
                {'field': 'line.target_start_frame', 'reason': 'compiled storyboard budgets stay out of storyboard.json'},
                {'field': 'historical.cut_fps', 'reason': 'source cuts remain 30 fps evidence; output stays 60 fps'},
            ],
        }
        write_json(dest / 'outline.json', outline)
        write_json(dest / 'storyboard.json', storyboard)
        write_json(dest / 'assets.json', {'schema': 'scvideo.assets.v1', 'assets': assets})
        write_json(dest / 'context.json', {
            'source': outline['source'],
            'locked_quotes': outline.get('locked_quotes') or [],
            'scenes': outline.get('scenes') or [],
            'scene_state': scene_state,
        })
        write_json(dest / 'sidecar.json', sidecar)
        accept_outline(outline)
        validate_assets({'schema': 'scvideo.assets.v1', 'assets': assets}, dest)
        semantic_storyboard(storyboard, {'schema': 'scvideo.assets.v1', 'assets': assets})
        report = diff_report(source, dest)
        write_json(dest / 'diff-report.json', report)
        return report
    except Exception:
        if dest.exists():
            shutil.rmtree(dest)
        raise


def compile_storyboard(snapshot, dest):
    """Compile a validated snapshot back to existing backend inputs."""
    folder, outline, storyboard, assets = load_snapshot(snapshot)
    dest = scoped(dest)
    if dest.exists():
        raise ValueError('Compile output already exists; discard it before retrying')
    if dest == folder or dest.is_relative_to(folder):
        raise ValueError('Compile output must be an independent directory')
    accept_outline(outline)
    resolved = validate_assets(assets, folder)
    plan_backend(storyboard, assets)
    sidecar = read_json(folder / 'sidecar.json') if (folder / 'sidecar.json').exists() else {}
    cfg = dict(sidecar.get('project') or {})
    if not cfg:
        raise ValueError('Compile-back needs the legacy sidecar from conversion')
    dest.mkdir(parents=True)
    try:
        for relative, path in (
            (entry['path'], resolved[entry['id']]) for entry in assets['assets']
        ):
            _copy_file(path, dest / relative)
        scene = storyboard['scenes'][0]
        header = (sidecar.get('scene_headers') or [{'id': scene['id']}])[0]
        lines = []
        passthrough = sidecar.get('line_passthrough') or {}
        audio_paths = {entry['id']: entry['path'] for entry in assets['assets']}
        for line in scene['lines']:
            extra = passthrough.get(line['id'], {})
            item = {
                'id': line['id'],
                'speaker': line['speaker'],
                'status': extra.get('status', 'draft'),
                'kind': _legacy_kind(line.get('kind')),
                'text_ja': line['text_ja'],
                'text_zh': line['text_zh'],
            }
            if line.get('tts_text_ja'):
                item['tts_text_ja'] = line['tts_text_ja']
            audio_id = line.get('audio')
            if audio_id:
                item['audio'] = audio_paths[audio_id]
            elif extra.get('audio'):
                item['audio'] = extra['audio']
            for key in ('target_start_frame', 'target_end_frame'):
                if key in extra:
                    item[key] = extra[key]
            if 'pre_ms' in line:
                item['pre_ms'] = line['pre_ms']
            if 'post_ms' in line:
                item['post_ms'] = line['post_ms']
            if line.get('direction'):
                item['direction'] = line['direction']
            lines.append(item)
        episode = dict(sidecar.get('episode_header') or {})
        episode['scenes'] = [{**header, 'lines': lines}]
        events = []
        for event in scene.get('events') or []:
            mapped = {
                'id': event['id'],
                'type': event['type'],
                'line': event['anchor']['line'],
                'actor': event['actor'],
            }
            if event['anchor'].get('at') and event['anchor']['at'] != 'start':
                mapped['anchor'] = event['anchor']['at']
            if event['anchor'].get('offset_frames'):
                mapped['offset_frames'] = event['anchor']['offset_frames']
            for key in ('pose', 'body_pose', 'animation', 'duration_frames',
                        'from_x', 'shift_x', 'transition_frames', 'easing'):
                if key in event:
                    mapped[key] = event[key]
            events.append(mapped)
        music = []
        asset_paths = {entry['id']: entry['path'] for entry in assets['assets']}
        for cue in storyboard.get('music') or []:
            music.append({
                'id': cue['id'],
                'title': cue.get('title', cue['id']),
                'path': asset_paths[cue['asset']],
                'start_line': cue['start']['line'],
                'end_line': cue['end']['line'],
                'gain_db': cue['gain_db'],
                'fade_in_seconds': cue.get('fade_in_seconds', 0),
                'fade_out_seconds': cue.get('fade_out_seconds', 0),
                'source_offset_seconds': cue.get('source_offset_seconds', 0),
            })
            if cue['start'].get('at') and cue['start']['at'] != 'start':
                music[-1]['start_anchor'] = cue['start']['at']
            if cue['end'].get('at'):
                music[-1]['end_anchor'] = cue['end']['at']
        cfg['script'] = 'episode.draft.json'
        cfg['events'] = events
        cfg['music'] = music
        write_json(dest / 'project.json', cfg)
        write_json(dest / 'episode.draft.json', episode)
        if sidecar.get('voices'):
            write_json(dest / 'voices.json', sidecar['voices'])
        if sidecar.get('selections'):
            write_json(dest / 'selections.json', sidecar['selections'])
        if sidecar.get('overrides'):
            write_json(dest / 'overrides.json', sidecar['overrides'])
        if cfg.get('quote_file') and (folder / cfg['quote_file']).exists():
            _copy_file(folder / cfg['quote_file'], dest / cfg['quote_file'])
        production = dest / 'production'
        production.mkdir(parents=True, exist_ok=True)
        write_json(production / 'performance-groups.json', {
            'schema': 'scvideo.performance-groups.v1',
            'groups': storyboard['groups'],
        })
        if sidecar.get('scene_state'):
            write_json(production / 'scene-state.json', sidecar['scene_state'])
        source_cuts = folder / 'production' / 'source-cuts.json'
        if source_cuts.exists():
            _copy_file(source_cuts, production / 'source-cuts.json')
        return {
            'output': str(dest),
            'lines': len(lines),
            'events': len(events),
            'music': len(music),
        }
    except Exception:
        if dest.exists():
            shutil.rmtree(dest)
        raise


def _timeline_view(timeline):
    return {
        'total_frames': timeline['total_frames'],
        'fps': timeline['fps'],
        'lines': [
            {
                'id': line['id'],
                'speaker': line['speaker'],
                'text_ja': line['text_ja'],
                'text_zh': line['text_zh'],
                'start': line['start'],
                'voice_end': line['voice_end'],
                'end': line['end'],
            }
            for line in timeline['lines']
        ],
        'events': [
            {'id': event['id'], 'line': event['line'], 'frame': event['frame']}
            for event in timeline['events']
        ],
        'music': [
            {'id': cue['id'], 'start': cue['start'], 'end': cue['end']}
            for cue in timeline.get('music') or []
        ],
    }


def diff_report(source, snapshot):
    source = scoped(source)
    snapshot = scoped(snapshot)
    cfg = read_json(source / 'project.json')
    episode = read_json(scoped(cfg['script'], source))
    storyboard = read_json(snapshot / 'storyboard.json')
    original_lines = [line for scene in episode['scenes'] for line in scene['lines']]
    new_lines = [line for scene in storyboard['scenes'] for line in scene['lines']]
    selections = read_json(source / 'selections.json') if (source / 'selections.json').exists() else {}
    sidecar = read_json(snapshot / 'sidecar.json')
    preserved = {
        'line_ids': [line['id'] for line in original_lines] == [line['id'] for line in new_lines],
        'dialogue': [
            (line['id'], line['text_ja'], line['text_zh'], line['speaker'])
            for line in original_lines
        ] == [
            (line['id'], line['text_ja'], line['text_zh'], line['speaker'])
            for line in new_lines
        ],
        'selected_audio': len(selections),
        'events': [event['id'] for event in cfg.get('events') or []] == [
            event['id'] for scene in storyboard['scenes'] for event in scene.get('events') or []
        ],
        'music': [cue['id'] for cue in cfg.get('music') or []] == [
            cue['id'] for cue in storyboard.get('music') or []
        ],
    }
    source_hashes = {
        name: file_sha(source / name)
        for name in ('project.json', 'episode.draft.json', 'FINAL.json', 'selections.json')
        if (source / name).exists()
    }
    return {
        'schema': 'scvideo.p2-diff.v1',
        'source': source.relative_to(ROOT).as_posix(),
        'snapshot': snapshot.relative_to(ROOT).as_posix(),
        'preserved': preserved,
        'source_hashes': source_hashes,
        'unexpressed': sidecar.get('unexpressed') or [],
        'selected_ids': list(selections),
        'note': 'Original episode files were read only. Discard the snapshot to keep using the source.',
    }


def verify_roundtrip(source, snapshot, compiled):
    source = scoped(source)
    compiled = scoped(compiled)
    original = compile_project(source, 'demo', write=False)
    rebuilt = compile_project(compiled, 'demo', write=False)
    left = _timeline_view(original)
    right = _timeline_view(rebuilt)
    if left != right:
        raise ValueError('Roundtrip timeline differs from the original episode')
    selections = read_json(source / 'selections.json')
    rebuilt_sel = read_json(compiled / 'selections.json')
    if list(selections) != list(rebuilt_sel) or len(selections) != 19:
        raise ValueError('Selected voice IDs changed')
    for lid, choice in selections.items():
        if rebuilt_sel[lid]['sha256'] != choice['sha256']:
            raise ValueError('Selected audio hash changed: ' + lid)
        if file_sha(compiled / rebuilt_sel[lid]['path']) != choice['sha256']:
            raise ValueError('Compiled audio bytes changed: ' + lid)
    verify_policy()
    return {
        'frames': left['total_frames'],
        'lines': len(left['lines']),
        'selected_audio': len(selections),
        'music': left['music'],
        'events': left['events'],
        'protected': True,
    }
