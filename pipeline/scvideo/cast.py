"""Directed cast capabilities and address lookup; no invented sheets or voices."""
from __future__ import annotations

from .project import ROOT, scoped, read_json
from .contracts import file_ref
from .characters import writing_context, checked_source
from .callnames import records_for


CAST_PATH = ROOT / 'characters/cast.json'


def load_cast():
    cast = read_json(CAST_PATH)
    if cast.get('schema') != 'scvideo.character-cast.v1':
        raise ValueError('Unsupported cast schema')
    return cast['characters']


def require_capability(character_id, capability):
    entry = load_cast().get(character_id)
    if not entry:
        raise ValueError('Unknown character ID: ' + character_id)
    record = entry.get(capability)
    if not isinstance(record, dict):
        raise ValueError(f'{character_id} has no {capability} record')
    status = record.get('status')
    if capability == 'voice' and status != 'registered_reference':
        raise ValueError(f'{character_id} has no registered voice')
    if capability == 'visual' and status != 'native_spine':
        raise ValueError(f'{character_id} has no verified native visual')
    if capability == 'writing' and status != 'available':
        raise ValueError(f'{character_id} has no dedicated writing sheet')
    return record


def capability_gaps(character_ids):
    cast = load_cast()
    gaps = []
    for cid in character_ids:
        entry = cast.get(cid)
        if not entry:
            raise ValueError('Unknown character ID: ' + cid)
        for capability, ready in (
            ('writing', ('available', 'scene_defined', 'staff_index_only', 'missing_dedicated_sheet')),
            ('visual', ('native_spine',)),
            ('voice', ('registered_reference',)),
        ):
            status = entry[capability]['status']
            if capability == 'writing':
                continue
            if status not in ready:
                gaps.append({
                    'character': cid,
                    'capability': capability,
                    'status': status,
                    'gap': entry[capability].get('gap') or entry.get('writing', {}).get('gap'),
                })
    return gaps


def address_lookup(speaker, target):
    """Return directed address evidence. Missing public forms are unknown, not forbidden."""
    cast = load_cast()
    if speaker not in cast:
        raise ValueError('Unknown speaker ID: ' + speaker)
    if target not in cast:
        raise ValueError('Unknown target ID: ' + target)
    speaker_entry = cast[speaker]
    records = records_for(speaker, target)
    result = {
        'speaker': speaker,
        'target': target,
        'forms': [],
        'variants': [],
        'status': 'undocumented',
        'context': [],
        'timeline': 'not_asserted',
        'confidence': 'undocumented',
        'pending': ['no_structured_form'],
        'evidence': [],
        'records': records,
        'note': 'A missing public form is not evidence that a form is forbidden.',
    }
    if records:
        record = records[0]
        profile_forms = []
        profile_path = speaker_entry.get('profile')
        if profile_path:
            profile_form = (read_json(scoped(profile_path)).get('addresses') or {}).get(target)
            if profile_form:
                profile_forms = [profile_form]
        primary = profile_forms or list(record['forms'])
        variants = [form for form in record['forms'] if form not in primary]
        if not profile_forms:
            variants = list(record['variants'])
        result.update({
            'forms': primary,
            'variants': variants,
            'status': 'structured_profile' if profile_forms else 'structured_writing',
            'context': list(record['context']),
            'timeline': record['timeline'],
            'confidence': record['confidence'],
            'pending': list(record['pending']),
            'evidence': list(record['evidence']),
        })
    writing_path = (speaker_entry.get('writing') or {}).get('path')
    if writing_path and writing_path.endswith('writing.json'):
        writing = read_json(scoped(writing_path))
        checked_source(writing['source'])
        section = (writing.get('sections') or {}).get('对他人的称呼')
        if section:
            if not any(item.get('kind') == 'writing_section' and item.get('text') == section.get('text') for item in result['evidence']):
                result['evidence'].append({
                    'kind': 'writing_section',
                    'path': writing_path,
                    'heading': '对他人的称呼',
                    'line': section.get('line'),
                    'trust': section.get('trust'),
                    'source': writing['source'],
                    'text': section.get('text'),
                })
            if result['status'] == 'undocumented':
                result['status'] = 'section_only'
    return result


def trace_address(speaker, target):
    """Show how a directed address moves from source files into a lookup record."""
    lookup = address_lookup(speaker, target)
    steps = [{
        'step': 'cast_ids',
        'speaker': speaker,
        'target': target,
    }]
    for item in lookup['evidence']:
        source = item.get('source') or {}
        steps.append({
            'step': 'source',
            'kind': item.get('kind'),
            'path': item.get('path'),
            'field': item.get('field') or item.get('heading'),
            'line': item.get('line'),
            'source_path': source.get('path') or item.get('path'),
            'source_sha256': source.get('sha256'),
        })
    steps.append({
        'step': 'lookup',
        'forms': lookup['forms'],
        'status': lookup['status'],
        'note': lookup['note'],
    })
    return {'lookup': lookup, 'trace': steps}


def address_findings(speaker, target, used_form=None, line_id=None):
    """Non-blocking address notes. Missing or unusual forms are not prohibitions."""
    lookup = address_lookup(speaker, target)
    findings = []
    if lookup['status'] in ('undocumented', 'section_only') and not lookup['forms']:
        findings.append({
            'character': speaker,
            'line': line_id,
            'evidence': lookup['evidence'],
            'severity': 'note',
            'explanation': f'No documented form for {speaker} addressing {target}. Missing public forms are not forbidden.',
        })
    if used_form and lookup['forms'] and used_form not in lookup['forms'] and used_form not in lookup['variants']:
        findings.append({
            'character': speaker,
            'line': line_id,
            'evidence': lookup['evidence'],
            'severity': 'note',
            'explanation': f'Used form {used_form} is not among documented candidates {lookup["forms"]}. This is a review note, not an automatic rewrite.',
        })
    return findings


def scene_context(actor_ids, scene, topics=None):
    """Build scene context for production idols and writing-only cast members."""
    cast = load_cast()
    if not actor_ids or len(set(actor_ids)) != len(actor_ids):
        raise ValueError('Unique explicit character IDs required')
    unknown = [cid for cid in actor_ids if cid not in cast]
    if unknown:
        raise ValueError('Unknown character ID: ' + ','.join(unknown))
    if not isinstance(scene, dict) or set(scene.get('present', [])) != set(actor_ids):
        raise ValueError('Scene present must explicitly match selected characters')
    if not scene.get('relationship') or not scene.get('goal') or not isinstance(scene.get('knowledge'), dict):
        raise ValueError('Explicit relationship, goal and character knowledge are required')
    if set(scene['knowledge']) != set(actor_ids):
        raise ValueError('Knowledge boundaries must cover every selected character')

    production_ids = [cid for cid in actor_ids if cast[cid]['production_registry']]
    writing_only = [cid for cid in actor_ids if not cast[cid]['production_registry']]
    result = {
        'schema': 'scvideo.scene-context.v1',
        'scene': scene,
        'characters': {},
        'addresses': [],
        'capability_gaps': [],
        'instruction_boundary': 'Reference text is attributed data. Scene determines addressee, knowledge and delivery.',
    }
    if production_ids:
        production_scene = {
            'present': production_ids,
            'relationship': scene['relationship'],
            'goal': scene['goal'],
            'knowledge': {cid: scene['knowledge'][cid] for cid in production_ids},
        }
        production_topics = None
        if topics:
            production_topics = {cid: topics[cid] for cid in production_ids if cid in topics}
        base = writing_context(production_ids, production_scene, production_topics)
        result['characters'].update(base['characters'])
    for cid in writing_only:
        entry = cast[cid]
        result['characters'][cid] = {
            'id': cid,
            'display_name': entry['display_name'],
            'kind': entry['kind'],
            'writing': entry['writing'],
            'visual': entry['visual'],
            'voice': entry['voice'],
            'knowledge': scene['knowledge'][cid],
        }
        if entry.get('source'):
            result['characters'][cid]['source'] = file_ref(scoped(entry['source']['path']))
        for capability in ('writing', 'visual', 'voice'):
            status = entry[capability]['status']
            if status not in ('available', 'native_spine', 'registered_reference'):
                result['capability_gaps'].append({
                    'character': cid,
                    'capability': capability,
                    'status': status,
                    'gap': entry[capability].get('gap') or entry.get('writing', {}).get('gap'),
                })
    for speaker in actor_ids:
        for target in actor_ids:
            if speaker == target:
                continue
            result['addresses'].append(address_lookup(speaker, target))
    delivery = scene.get('delivery')
    if delivery == 'reading':
        result['delivery'] = {
            'mode': 'reading',
            'rule': 'Reading is a scene delivery, not a production mode. Do not force everyday filler into quoted text.',
        }
        for cid in production_ids:
            speech = result['characters'][cid].get('speech') or {}
            if speech.get('reading_mode'):
                result['characters'][cid]['reading_mode'] = speech['reading_mode']
    if scene.get('audience') == 'private':
        result['audience'] = {
            'mode': 'private',
            'rule': 'Private conversation uses only the knowledge listed for present characters.',
        }
    return result
