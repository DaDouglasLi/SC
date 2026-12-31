"""Versioned execution contracts and the adapter for the existing episode format.

No generated code or arbitrary commands are accepted. The schema validator below
implements only the documented keywords used by our bundled schemas.
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from .project import ROOT, scoped, read_json, digest


def file_sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def file_ref(path):
    p = scoped(path)
    return {'path': p.relative_to(ROOT).as_posix(), 'sha256': file_sha(p), 'bytes': p.stat().st_size}


def strict(value, allowed, label, required=()):
    if not isinstance(value, dict):
        raise ValueError(f'{label}: expected object')
    if set(value) - set(allowed):
        raise ValueError(f'{label}: unknown fields {sorted(set(value)-set(allowed))}')
    if set(required) - set(value):
        raise ValueError(f'{label}: missing fields {sorted(set(required)-set(value))}')


def validate_schema(value, schema, label='$'):
    """Small strict validator; unsupported schema keywords fail, never disappear."""
    supported = {'$schema', 'title', 'description', 'type', 'const', 'enum', 'properties',
                 'required', 'additionalProperties', 'items', 'minItems', 'minLength',
                 'minimum', 'maximum', 'pattern'}
    if set(schema) - supported:
        raise ValueError(f'Unsupported schema keywords: {set(schema)-supported}')
    kind = schema.get('type')
    checks = {'object': lambda: isinstance(value, dict), 'array': lambda: isinstance(value, list),
              'string': lambda: isinstance(value, str), 'boolean': lambda: isinstance(value, bool),
              'integer': lambda: isinstance(value, int) and not isinstance(value, bool),
              'number': lambda: isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value),
              'null': lambda: value is None}
    if kind and (kind not in checks or not checks[kind]()):
        raise ValueError(f'{label}: expected {kind}')
    if 'const' in schema and value != schema['const']:
        raise ValueError(f'{label}: wrong contract version/value')
    if 'enum' in schema and value not in schema['enum']:
        raise ValueError(f'{label}: unsupported value {value}')
    if isinstance(value, dict):
        props = schema.get('properties', {})
        if set(schema.get('required', [])) - set(value):
            raise ValueError(f'{label}: missing required fields')
        for key, child in value.items():
            rule = props.get(key, schema.get('additionalProperties', {}))
            if rule is False:
                raise ValueError(f'{label}: unknown field {key}')
            if isinstance(rule, dict):
                validate_schema(child, rule, f'{label}.{key}')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0):
            raise ValueError(f'{label}: array too short')
        for i, child in enumerate(value):
            validate_schema(child, schema.get('items', {}), f'{label}[{i}]')
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or ('pattern' in schema and not re.fullmatch(schema['pattern'], value)):
            raise ValueError(f'{label}: invalid string')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(value) or value < schema.get('minimum', -math.inf) or value > schema.get('maximum', math.inf):
            raise ValueError(f'{label}: number out of bounds')


def validate_document(name, value):
    validate_schema(value, read_json(ROOT / 'contracts' / f'{name}.schema.json'))
    return value


def verify_policy():
    policy = read_json(ROOT / 'contracts/native-policy.v1.json')
    for item in policy['protected_files']:
        if file_sha(scoped(item['path'])) != item['sha256']:
            raise ValueError(f'Protected native implementation changed: {item["path"]}')
    return policy


PROJECT_KEYS = {'schema','title','script','quote_file','voices','script_approved','fps','width','height',
    'target_frames','theme','actors','events','script_approval_source','duration_mode','variant_of',
    'render_backend','preroll_frames','output_name','music','audio_master_db','render_options'}
ACTOR_KEYS = {'poses','name','color','asset_dir','stage_x','stage_y','stage_scale','initial_pose','initial_body'}
DIRECTION_KEYS = {'addressed_to','audience','importance','face_semantic','listener','notes','body_pose','listener_body'}
LINE_KEYS = {'audio','direction','id','kind','post_ms','pre_ms','speaker','status','target_end_frame',
    'target_start_frame','text_ja','text_zh','tts_text_ja'}


def validate_native(folder, cfg, script, lines):
    strict(cfg, PROJECT_KEYS, 'project')
    if cfg.get('schema') != 'scvideo.project.v1':
        raise ValueError('Unsupported project contract')
    verify_policy()
    strict(cfg['theme'], {'background','ui_frame','ui_layout_reference','background_rotation_deg','show_rec'}, 'theme')
    strict(cfg.get('render_options', {}), {'pixel_ratio','output_filter'}, 'render_options')
    strict(script, {'schema','fps','actors','planning','scenes'}, 'script')
    if script.get('schema') != 'sc.pilot.script.draft.v1':
        raise ValueError('Unsupported legacy script version')
    for scene in script['scenes']:
        strict(scene, {'id','layout','background','pre_ms','post_ms','lines'}, 'scene')
    for field in ('background','ui_frame'):
        asset=scoped(cfg['theme'][field],folder)
        if not asset.is_relative_to(folder) or not asset.is_file():
            raise ValueError('Scene assets must exist inside the episode')
    voices=read_json(scoped(cfg['voices'],folder))
    strict(voices, {'schema','provider','model','temperature','top_p','cache_revision','paid_usage','actors','line_cues','line_suffixes','line_prosody'}, 'voices')
    if voices.get('schema')!='scvideo.voices.v1' or voices.get('provider')!='fish_audio' or voices.get('model') not in ('drama-3','s2.1-pro-free'):
        raise ValueError('Unsupported voice contract/provider/model')
    strict(voices.get('paid_usage',{}), {'enabled','authorization','max_usd','conservative_usd_per_million_bytes'}, 'paid_usage')
    registry = read_json(ROOT / 'characters/registry.json')
    capabilities = {}
    for actor, settings in cfg['actors'].items():
        strict(settings, ACTOR_KEYS, f'actor {actor}')
        if actor not in registry['characters']:
            raise ValueError(f'No verified character capability: {actor}')
        cap = read_json(scoped(registry['characters'][actor]['capabilities']))
        validate_document('character-capabilities.v1', cap)
        base = scoped(settings['asset_dir'], folder)
        for item in cap['files']:
            if file_sha(scoped(item['name'], base)) != item['sha256']:
                raise ValueError(f'Original character asset changed: {actor}/{item["name"]}')
        raw = read_json(base/'data.json')
        if not raw['skeleton']['spine'].startswith('3.6.'):
            raise ValueError('Native policy requires matching original 3.6 assets')
        available = set(raw['animations'])
        if available != set(cap['animations']):
            raise ValueError('Capability inventory differs from original asset')
        for name, pose in settings['poses'].items():
            strict(pose, {'body','face','mouth','mouth_closed','eye'}, f'pose {actor}/{name}', ('body','face','mouth','mouth_closed'))
            if any(not isinstance(a, str) or a not in available for a in pose.values()):
                raise ValueError(f'Missing native animation in {actor}/{name}; no fallback')
        for name in ('initial_pose','initial_body'):
            if settings.get(name) not in settings['poses']:
                raise ValueError(f'Unknown {name}: {actor}')
        capabilities[actor] = available
        strict(voices['actors'][actor], {'reference_id','status','source'}, f'voice {actor}')
        expected_voice=read_json(scoped(registry['characters'][actor]['voice']))
        if voices['actors'][actor]['reference_id']!=expected_voice['reference_id']:
            raise ValueError('Voice identity changed; register a reviewed voice revision first')
    ids = {l['id'] for l in lines}
    for line in lines:
        strict(line, LINE_KEYS, f'line {line["id"]}')
        direction = line.get('direction', {})
        strict(direction, DIRECTION_KEYS, f'direction {line["id"]}')
        pairs = [(line['speaker'], direction.get('face_semantic')), (line['speaker'], direction.get('body_pose'))]
        for field in ('listener', 'listener_body'):
            pairs.extend(direction.get(field, {}).items())
        for actor, pose in pairs:
            if actor not in cfg['actors'] or (pose and pose not in cfg['actors'][actor]['poses']):
                raise ValueError(f'Unknown actor/pose: {actor}/{pose}')
    event_ids = set()
    for event in cfg.get('events', []):
        common = {'id','type','line','anchor','offset_frames','duration_frames','actor'}
        fields = {'pose': {'pose','body_pose'}, 'gesture': {'animation'},
                  'position': {'from_x','shift_x','transition_frames','easing'}}
        if event.get('type') not in fields:
            raise ValueError(f'Unsupported native event: {event.get("type")}')
        strict(event, common | fields[event['type']], 'event', ('id','type','line','actor'))
        if event['id'] in event_ids or event['line'] not in ids or event['actor'] not in cfg['actors']:
            raise ValueError('Duplicate event ID or unknown line/actor')
        event_ids.add(event['id'])
        if event.get('anchor', 'start') not in ('start','voice_end','end'):
            raise ValueError('Unsupported event anchor')
        for name in ('offset_frames','duration_frames','transition_frames'):
            value=event.get(name,0)
            if not isinstance(value,int) or isinstance(value,bool) or (name!='offset_frames' and value<0):
                raise ValueError('Event timing requires integer frames')
        for name in ('from_x','shift_x'):
            if name in event and (not isinstance(event[name],(int,float)) or isinstance(event[name],bool) or not math.isfinite(event[name])):
                raise ValueError('Position requires a finite number')
        if event.get('easing','smooth') not in ('linear','smooth'):
            raise ValueError('Unsupported position easing')
        if event['type'] == 'gesture' and event['animation'] not in capabilities[event['actor']]:
            raise ValueError('Missing native gesture')
        if event['type'] == 'pose':
            for field in ('pose','body_pose'):
                if field in event and event[field] not in cfg['actors'][event['actor']]['poses']:
                    raise ValueError('Missing native event pose')
    for cue in cfg.get('music', []):
        strict(cue, {'id','title','path','start_line','end_line','start_anchor','end_anchor','source_offset_seconds','gain_db','fade_in_seconds','fade_out_seconds'}, 'music')
        if cue.get('source_offset_seconds', 0) != 0:
            raise ValueError('Nonzero music source offset is not implemented')
    for name in ('overrides.json','selections.json'):
        path=folder/name
        if not path.exists():continue
        values=read_json(path)
        if set(values)-ids:raise ValueError(f'{name}: unknown line IDs')
        fields={'hold_min_frames','hold_preferred_frames','hold_max_frames','direction','text_zh'} if name=='overrides.json' else {'path','sha256','approved','review_status','model','approval_source','performance_source','source_samples','source_sha256'}
        for lid,item in values.items():
            strict(item,fields,f'{name}/{lid}')
            if 'direction' in item:strict(item['direction'],DIRECTION_KEYS,'override direction')
    return capabilities


def production_spec(project):
    from .project import load_project
    folder, cfg, script, lines = load_project(project)
    if cfg.get('render_backend') != 'enza-native':
        raise ValueError('Workflow contract supports only the verified native backend')
    registry = read_json(ROOT/'characters/registry.json')
    refs = [file_ref(folder/name) for name in [cfg['script'], cfg['voices'], 'project.json', 'selections.json', 'overrides.json'] if (folder/name).exists()]
    characters = []
    for actor in cfg['actors']:
        record = registry['characters'][actor]
        characters.append({'id': actor, 'profile': file_ref(scoped(record['profile'])),
                           'capabilities': file_ref(scoped(record['capabilities']))})
    groups_path = folder/'production/performance-groups.json'
    groups = read_json(groups_path)['groups'] if groups_path.exists() else [{'id': l['id'], 'line_ids': [l['id']]} for l in lines]
    covered = [lid for g in groups for lid in g['line_ids']]
    if len(covered) != len(set(covered)) or set(covered) != {l['id'] for l in lines}:
        raise ValueError('Performance groups must partition the script exactly')
    spec = {'schema':'scvideo.production-spec.v1','episode_id':folder.name,'inputs':refs,
            'characters':characters,'groups':groups,'line_ids':[l['id'] for l in lines],
            'native_policy':file_ref(ROOT/'contracts/native-policy.v1.json')}
    validate_document('production-spec.v1', spec)
    return spec
