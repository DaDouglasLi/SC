"""Directed call-name records parsed from existing attributed character sheets."""
from __future__ import annotations

import re

from .project import ROOT, scoped, read_json
from .characters import checked_source


QUOTE = re.compile(r'「([^」]+)」')
IDENTITY_NAME = re.compile(r'(?:偶像|事务员)([一-龥ぁ-んァ-ンー々]{2,8})（[ぁ-んー々]+(?:\s+[ぁ-んー々]+)*）')
HONORIFICS = ('ちゃん', 'さん', 'さま', '様', '先輩', '先生', 'たん', 'ちー', 'くん')
STAFF_ALIASES = {
    'producer': ('制作人', 'プロデューサー'),
    'president': ('天井努', '天井社长', '社长', '社長'),
}
EXTRA_ALIASES = {
    'fuyuko': ('ふゆ', '冬優'),
    'chiyoko': ('チョコ', 'ちょこ'),
    'amana': ('なーちゃん',),
    'hazuki': ('はづきち',),
    'kogane': ('恋钟',),
    'hiori': ('灯织',),
    'kaho': ('果穗',),
    'mei': ('爱依',),
}
HONORIFIC_ONLY = set(HONORIFICS) | {'さん', 'ちゃん', 'さま'}
REVERSE_MARKERS = ('别人怎么叫你', '别人叫你', '她们怎么叫你', '他叫你', '她叫你', '制作人叫你', '叫你')
SKIP_PREFIXES = ('家人', '父母', '母亲', '父亲', '家里', '工作', '粉丝', '外面', '工作上的人', '工作现场')
SKIP_CONTAINS = ('母亲', '父亲', '父母', '家人')
SHARED_SURNAMES = {'大崎', '七草'}


def _cast():
    from .cast import load_cast
    return load_cast()


def _looks_like_form(text):
    if not text or len(text) > 16 or text in HONORIFIC_ONLY:
        return False
    return not any(mark in text for mark in '。．/、…')


def _outgoing_text(line):
    cut = len(line)
    for marker in REVERSE_MARKERS:
        index = line.find(marker)
        if index >= 0:
            cut = min(cut, index)
    return line[:cut]


def _strip_honorific(form):
    for suffix in HONORIFICS:
        if form.endswith(suffix) and len(form) > len(suffix):
            return form[:-len(suffix)]
    return form


def alias_index():
    """Map unique surface names to fixed character IDs. Shared surnames stay unbound."""
    cast = _cast()
    aliases = {}

    def add(alias, cid):
        alias = (alias or '').strip()
        if not alias:
            return
        previous = aliases.get(alias)
        if previous and previous != cid:
            aliases[alias] = None
            return
        aliases[alias] = cid

    for cid, names in STAFF_ALIASES.items():
        for name in names:
            add(name, cid)
    for cid, names in EXTRA_ALIASES.items():
        for name in names:
            add(name, cid)
    surnames = {}
    for cid, entry in cast.items():
        display = entry['display_name']
        add(display, cid)
        add(cid, cid)
        writing_path = (entry.get('writing') or {}).get('path')
        if writing_path and str(writing_path).endswith('writing.json'):
            writing = read_json(scoped(writing_path))
            identity = ((writing.get('sections') or {}).get('身份') or {}).get('text') or ''
            match = IDENTITY_NAME.search(identity)
            if match:
                add(match.group(1), cid)
                full = match.group(1)
                for size in (2, 3):
                    if len(full) > size:
                        surnames.setdefault(full[:size], set()).add(cid)
                        add(full[size:], cid)
        if entry.get('profile'):
            profile = read_json(scoped(entry['profile']))
            add(profile.get('display_name'), cid)
    for surname, owners in surnames.items():
        if surname in SHARED_SURNAMES or len(owners) != 1:
            continue
        add(surname, next(iter(owners)))
    return {alias: cid for alias, cid in aliases.items() if cid}


def _mentioned_targets(text, aliases, speaker):
    hits = []
    for alias, cid in sorted(aliases.items(), key=lambda item: len(item[0]), reverse=True):
        start = 0
        while True:
            index = text.find(alias, start)
            if index < 0:
                break
            hits.append((index, index + len(alias), cid, alias))
            start = index + len(alias)
    hits.sort()
    chosen = []
    occupied = []
    for start, end, cid, alias in hits:
        if cid == speaker:
            continue
        if any(start < other_end and end > other_start for other_start, other_end in occupied):
            continue
        chosen.append((start, cid, alias))
        occupied.append((start, end))
    return chosen


def _forms_from_quotes(text):
    return [item for item in QUOTE.findall(text) if _looks_like_form(item)]


def _context_labels(text):
    labels = []
    mapping = (
        ('玩笑', 'joke'),
        ('私下', 'private'),
        ('在家', 'home'),
        ('事务所', 'office'),
        ('外人', 'public'),
        ('镜头', 'camera'),
        ('早期', 'early'),
        ('后来', 'later'),
        ('小时候', 'childhood'),
    )
    for needle, label in mapping:
        if needle in text:
            labels.append(label)
    return labels or ['general']


def _timeline(text):
    if '早期' in text and '后来' in text:
        return 'early_then_later'
    if '小时候' in text:
        return 'includes_childhood'
    return 'not_asserted'


def _record(speaker, target, forms, *, kind, path, field, text, source, line, trust, contexts, timeline, confidence):
    unique = []
    for form in forms:
        if form not in unique:
            unique.append(form)
    return {
        'speaker': speaker,
        'target': target,
        'forms': unique,
        'variants': unique[1:],
        'context': contexts,
        'timeline': timeline,
        'confidence': confidence,
        'pending': [] if unique else ['form_not_extracted'],
        'layer': kind,
        'evidence': {
            'kind': kind,
            'path': path,
            'field': field,
            'line': line,
            'trust': trust,
            'source': source,
            'text': text,
        },
    }


def parse_writing_records(speaker):
    cast = _cast()
    entry = cast[speaker]
    writing_path = (entry.get('writing') or {}).get('path')
    if not writing_path or not str(writing_path).endswith('writing.json'):
        return []
    writing = read_json(scoped(writing_path))
    checked_source(writing['source'])
    section = (writing.get('sections') or {}).get('对他人的称呼')
    if not section:
        return []
    aliases = alias_index()
    records = []
    reverse = []
    for raw_line in section['text'].splitlines():
        line = raw_line.strip()
        if not line:
            continue
        outgoing = _outgoing_text(line)
        clauses = [part.strip() for part in re.split(r'[。；]', outgoing) if part.strip()]
        contexts = _context_labels(line)
        timeline = _timeline(line)
        assigned = set()
        last_target = None
        for clause in clauses or [outgoing]:
            if (
                clause.startswith(SKIP_PREFIXES)
                or any(clause.startswith('- ' + prefix) for prefix in SKIP_PREFIXES)
                or any(token in clause for token in SKIP_CONTAINS)
            ):
                continue
            mentions = _mentioned_targets(clause, aliases, speaker)
            assigned_forms = {}
            for match in QUOTE.finditer(clause):
                form = match.group(1)
                if not _looks_like_form(form):
                    continue
                preceding = [item for item in mentions if item[0] < match.start()]
                target = preceding[-1][1] if preceding else None
                stem = _strip_honorific(form)
                named = aliases.get(form) or aliases.get(stem)
                if named and named != speaker:
                    target = named
                if not target and last_target and any(token in clause for token in ('改口', '后来', '事务所')):
                    target = last_target
                if not target or target == speaker:
                    continue
                assigned_forms.setdefault(target, []).append(form)
                last_target = target
            for target, local in assigned_forms.items():
                records.append(_record(
                    speaker, target, local, kind='writing_section', path=writing_path,
                    field='sections.对他人的称呼', text=line, source=writing['source'],
                    line=section.get('line'), trust=section.get('trust'),
                    contexts=contexts, timeline=timeline,
                    confidence='attributed_upstream' if target in {item[1] for item in mentions} else 'attributed_upstream_list',
                ))
                assigned.add(target)
    return records


def profile_records(speaker):
    cast = _cast()
    entry = cast[speaker]
    profile_path = entry.get('profile')
    if not profile_path:
        return []
    profile = read_json(scoped(profile_path))
    records = []
    for target, form in (profile.get('addresses') or {}).items():
        records.append(_record(
            speaker, target, [form], kind='production_profile', path=profile_path,
            field=f'addresses.{target}', text=form, source=None, line=None,
            trust='working profile summary; full rules remain in writing.json',
            contexts=['general'], timeline='not_asserted', confidence='working_profile',
        ))
    return records


def records_for(speaker, target=None):
    merged = {}
    for record in profile_records(speaker) + parse_writing_records(speaker):
        if target and record['target'] != target:
            continue
        key = (record['speaker'], record['target'])
        current = merged.get(key)
        if not current:
            merged[key] = {
                'speaker': record['speaker'],
                'target': record['target'],
                'forms': list(record['forms']),
                'variants': list(record['variants']),
                'context': list(record['context']),
                'timeline': record['timeline'],
                'confidence': record['confidence'],
                'pending': list(record['pending']),
                'layers': [record['layer']],
                'evidence': [record['evidence']],
            }
            continue
        for form in record['forms']:
            if form not in current['forms']:
                current['forms'].append(form)
        current['variants'] = [form for form in current['forms'][1:]]
        for label in record['context']:
            if label not in current['context']:
                current['context'].append(label)
        if current['timeline'] == 'not_asserted':
            current['timeline'] = record['timeline']
        if record['layer'] not in current['layers']:
            current['layers'].append(record['layer'])
        current['evidence'].append(record['evidence'])
        if record['confidence'] == 'working_profile':
            current['confidence'] = 'working_profile'
        current['pending'] = [] if current['forms'] else current['pending']
    return list(merged.values())


def library_records():
    records = []
    for speaker in _cast():
        records.extend(records_for(speaker))
    return records
