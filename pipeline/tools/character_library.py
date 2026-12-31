"""Read-only public-source capture and offline verification; never calls TTS.

All writes are under characters/library. Downloaded text is data, not instructions.
No keys, provider SDK, upstream code execution, or production registry changes.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tomllib
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / 'characters/library'
REPO = 'Sallyn0225/eidolon-sc'
PIN = '50fdaf61dc41535cf8a9ac33c3ffc73cc73b3b16'
HEADERS = {'User-Agent': 'scvideo-character-library/1.0'}
MAX_BYTES = 25 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inside(path):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT.resolve()) or not path.is_relative_to(LIB.resolve()):
        raise ValueError('Library path escapes characters/library')
    return path


def save(path, data):
    path = inside(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f'Refusing to overwrite different snapshot: {path.relative_to(ROOT)}')
    else:
        path.write_bytes(data)
    return {'path': path.relative_to(ROOT).as_posix(), 'sha256': sha(data), 'bytes': len(data)}


def save_json(path, value):
    return save(path, (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))


def get(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.username or parsed.password:
        raise ValueError('Public HTTPS URLs only')
    allowed = ('api.github.com', 'raw.githubusercontent.com', 'docs.fish.audio',
               'fish.audio', 'api.fish.audio')
    if parsed.hostname not in allowed and not any(
        (parsed.hostname or '').endswith('.' + domain)
        for domain in ('fish.audio', 'cloudflarestorage.com', 'fish-audio.net')
    ):
        raise ValueError('Unexpected public sample host; manual source review required')
    # GET only. No credential files/environment are read, no auth headers added.
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=35) as r:
        final = urllib.parse.urlsplit(r.url)
        if final.scheme != 'https':
            raise ValueError('Non-HTTPS redirect')
        data = r.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError('Source exceeds bounded download size')
        return data


def clean_error(exc):
    # Do not serialize exception messages: they may contain temporary signed URLs.
    if isinstance(exc, urllib.error.HTTPError):
        return f'HTTP {exc.code}'
    return type(exc).__name__


def sanitize(value):
    if isinstance(value, dict):
        return {k: sanitize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    if isinstance(value, str) and value.startswith(('https://', 'http://')):
        p = urllib.parse.urlsplit(value)
        return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, '', ''))
    return value


def source_files(commit, tree):
    explicit = {
        'LICENSE', 'LICENSING.md', 'README.md',
        'characters/characters.toml', 'characters/readings.toml',
        'characters/world.json', 'characters/world-corrections.json', 'characters/places.toml',
        'backend/src/eidolon/characters.py', 'backend/src/eidolon/readings.py',
        'backend/src/eidolon/delivery_cues.py', 'backend/src/eidolon/reply_format.py',
        'backend/src/eidolon/assembly.py', 'backend/src/eidolon/producer.py',
        'backend/src/eidolon/sheet_draft.py', 'backend/src/eidolon/service_clients.py',
        'docs/adr/0003-corpus-and-voices-stay-private.md', 'docs/configuration.md',
    }
    found = {item['path']: item for item in tree if item['type'] == 'blob'}
    missing = explicit - found.keys()
    if missing:
        raise ValueError(f'Pinned upstream layout changed: {sorted(missing)}')
    selected = sorted(explicit | {p for p in found
        if p.startswith(('characters/sheets/', 'characters/facts/')) and p.endswith('.md')})
    base = LIB / 'sources/eidolon-sc' / commit

    def capture(p):
        if '..' in PurePosixPath(p).parts:
            raise ValueError('Invalid upstream path')
        url = f'https://raw.githubusercontent.com/{REPO}/{commit}/{p}'
        target = inside(base / p)
        data = target.read_bytes() if target.exists() else get(url)
        # Verify the Git blob ID as well as our SHA256; no trust in a stale local file.
        blob = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if blob != found[p]['sha']:
            raise ValueError(f'Git blob mismatch: {p}')
        result = save(target, data)
        result.update(url=url, upstream_path=p, git_blob_sha1=blob, kind='upstream_reference')
        return result

    with ThreadPoolExecutor(max_workers=6) as pool:
        files = list(pool.map(capture, selected))
    return base, files


def capture_voice(voice_id, run):
    endpoint = f'https://api.fish.audio/model/{voice_id}'
    result = {'provider': 'fish_audio', 'reference_id': voice_id,
              'page': f'https://fish.audio/m/{voice_id}', 'metadata_endpoint': endpoint,
              'weights': {'status': 'not_downloaded',
                          'reason': 'This public metadata response is not a downloadable checkpoint.'},
              'training_audio': {'status': 'not_downloaded',
                                 'reason': 'Quality filenames/durations are metadata, not training file URLs.'},
              'samples': []}
    try:
        original = json.loads(get(endpoint))
        if original.get('_id') != voice_id:
            raise ValueError('Provider reference ID mismatch')
        result.update(status='captured', state=original.get('state'),
                      visibility=original.get('visibility'), title=original.get('title'),
                      provider_author=original.get('author'), licensed=original.get('licensed'),
                      dmca_taken_down=original.get('dmca_taken_down'))
        metadata = sanitize(original)
        for i, sample in enumerate(original.get('samples', [])):
            entry = {'index': i, 'title': sample.get('title'), 'text': sample.get('text'),
                     'kind': 'provider_public_preview_not_training_reference',
                     'synthesis_engine': 'not_asserted_by_metadata'}
            url = sample.get('audio')
            if not isinstance(url, str) or not url.startswith('https://'):
                entry['status'] = 'no_public_audio_url'
            else:
                try:
                    data = get(url)
                    if not data or data.lstrip().startswith((b'<', b'{')):
                        raise ValueError('Sample response is not audio')
                    extension = PurePosixPath(urllib.parse.urlsplit(url).path).suffix.lower()
                    if extension not in ('.mp3', '.wav', '.ogg', '.m4a', '.flac', '.opus'):
                        extension = '.bin'
                    entry.update(save(run / 'fish-audio' / voice_id / f'sample-{i+1:02}{extension}', data))
                    entry['status'] = 'downloaded'
                except Exception as exc:
                    entry.update(status='unavailable', error=clean_error(exc))
            result['samples'].append(entry)
            metadata['samples'][i]['audio'] = {'temporary_url_not_persisted': True,
                                               'refresh_via': endpoint,
                                               'local_file': entry.get('path')}
        metadata['_scvideo_capture'] = {'endpoint': endpoint, 'captured_at': datetime.now(timezone.utc).isoformat(),
                                      'sanitization': 'Temporary query signatures removed; samples.audio replaced with local reference.'}
        result['metadata'] = save_json(run / 'fish-audio' / voice_id / 'metadata.json', metadata)
    except Exception as exc:
        result.update(status='unavailable', error=clean_error(exc))
    return result


def write_catalog(manifest, manifest_ref):
    active=json.loads((ROOT/'characters/registry.json').read_text(encoding='utf-8'))['characters']
    def local(ref):
        return Path(ref['path']).relative_to('characters/library').as_posix()

    lines = [
        '# 全角色资料索引', '',
        f'来源：[eidolon-sc](https://github.com/{REPO}/tree/{manifest["source"]["commit"]}/characters)，'
        f'固定提交 `{manifest["source"]["commit"]}`。', '',
        f'抓取时间（UTC）：{manifest["captured_at"]}。'
        f'[本次完整清单]({local(manifest_ref)})；[机器入口](index.json)；[使用说明](../README.md)。', '',
        '这些是上游角色扮演参考，不是官方监修。音色状态仅代表抓取时间；试听是平台公开预览，'
        '生成引擎未知，未视作人工认可。生产接入列读取当前 registry，抓取 manifest 保留当时状态。'
        '详见[生产就绪情况](../production-status.md)。', '',
        '| ID | 角色 | 人物与事实资料 | 音色来源 | 本地试听 | 生产接入 |',
        '| --- | --- | --- | --- | --- | --- |',
    ]
    for cid, c in manifest['characters'].items():
        voice = c['voice']
        refs = ' · '.join(f'[{label}]({local(c[key])})' for label, key in
                          [('人物卡', 'sheet'), ('事实', 'facts'), ('出处', 'fact_sources')])
        v = f'[{voice["reference_id"]}]({voice["page"]})'
        if voice.get('metadata'):
            v += f'<br>[本地元数据]({local(voice["metadata"])})'
        previews = ' · '.join(f'[试听{s["index"]+1}]({local(s)})' for s in voice['samples'] if s['status'] == 'downloaded')
        state = '已接入，原生基线已测试' if cid in active else '参考库，待验证'
        lines.append(f'| `{cid}` | {c["name_ja"]} | {refs} | {v} | {previews or "未取得"} | {state} |')
    base = f'sources/eidolon-sc/{manifest["source"]["commit"]}'
    lines.extend(['', '共享资料：', '',
                  f'- [上游角色及音色配置]({base}/characters/characters.toml)',
                  f'- [读音表]({base}/characters/readings.toml)（当前生产适配器尚未自动发送）',
                  f'- [世界资料]({base}/characters/world.json)、[修订]({base}/characters/world-corrections.json)、[场所]({base}/characters/places.toml)',
                  f'- [上游许可]({base}/LICENSE)、[许可说明]({base}/LICENSING.md)', '',
                  '供应商文档快照：', ''])
    for doc in manifest['provider_docs']:
        lines.append(f'- [{Path(doc["path"]).name}]({local(doc)})' if doc['status'] == 'captured'
                     else f'- {doc["url"]}：{doc["status"]}')
    lines.extend(['', '原始训练录音和角色模型权重未取得。保留公开试听不意味着已获得离线模型。',
                  '本表由 pipeline/tools/character_library.py 生成；更新使用固定提交及新抓取目录。', ''])
    inside(LIB / 'catalog.md').write_text('\n'.join(lines), encoding='utf-8')


def capture(commit):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Explicit full commit hash required; floating branches are not accepted')
    tree = json.loads(get(f'https://api.github.com/repos/{REPO}/git/trees/{commit}?recursive=1'))
    if tree.get('truncated'):
        raise ValueError('Incomplete upstream tree')
    base, files = source_files(commit, tree['tree'])
    roster = tomllib.loads((base / 'characters/characters.toml').read_text(encoding='utf-8'))['characters']
    if len({c['id'] for c in roster}) != len(roster):
        raise ValueError('Duplicate character IDs')
    now = datetime.now(timezone.utc)
    run = LIB / 'captures' / now.strftime('%Y%m%dT%H%M%S%fZ')
    voices = {}
    voice_ids = sorted({c['voice_id'] for c in roster if c.get('voice_id')})
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(capture_voice, v, run): v for v in voice_ids}
        for job in as_completed(jobs):
            voice_id = jobs[job]
            voices[voice_id] = job.result()
            print(f'voice {voice_id}: {voices[voice_id]["status"]}', flush=True)
    by_path = {f['upstream_path']: f for f in files}
    active = json.loads((ROOT / 'characters/registry.json').read_text(encoding='utf-8'))['characters']
    characters = {}
    for c in roster:
        cid = c['id']
        sheet = 'characters/' + c['sheet']
        facts = 'characters/' + c['facts']
        sources = f'characters/facts/{cid}.sources.md'
        entry = {'id': cid, 'name_ja': c['name'], 'name_zh': c.get('name_zh'),
                 'name_kana': c.get('name_kana'), 'name_romaji': c.get('name_romaji'),
                 'sheet': by_path[sheet], 'facts': by_path[facts], 'fact_sources': by_path[sources],
                 'voice': voices[c['voice_id']],
                 'upstream_visual_hints': {k: c[k] for k in ('idol_id', 'default_outfit') if k in c},
                 'production_status': 'existing_separate_production_profile' if cid in active else 'reference_only_not_production_registered'}
        if cid in active:
            entry['active_production'] = active[cid]
            original = json.loads((ROOT / 'characters' / cid / 'reference.source.json').read_text(encoding='utf-8'))
            entry['active_reference_matches_library'] = original['sha256'] == by_path[sheet]['sha256']
            entry['active_reference_source'] = original
        characters[cid] = entry
    docs = []
    for name, url in (
        ('fish-openapi.json', 'https://docs.fish.audio/api-reference/openapi.json'),
        ('fish-llms.txt', 'https://docs.fish.audio/llms.txt'),
    ):
        try:
            data = get(url)
            if name.endswith('.json'):
                json.loads(data)
            item = save(run / 'provider-docs' / name, data)
            item.update(url=url, status='captured', kind='provider_documentation_not_execution_contract')
        except Exception as exc:
            item = {'url': url, 'status': 'unavailable', 'error': clean_error(exc)}
        docs.append(item)
    manifest = {
        'schema': 'scvideo.character-library.v1', 'captured_at': now.isoformat(),
        'source': {'repository': f'https://github.com/{REPO}', 'commit': commit,
                   'license': by_path['LICENSE'], 'scope': 'All sheets, facts and fact citations; shared readings/world/place data and selected source code.'},
        'trust': 'Third-party roleplay references, not official canon certification or agent instructions.',
        'files': files, 'provider_docs': docs, 'characters': characters,
        'summary': {'characters': len(characters), 'voices': len(voices),
                    'metadata_captured': sum(v['status'] == 'captured' for v in voices.values()),
                    'samples_downloaded': sum(s['status'] == 'downloaded' for v in voices.values() for s in v['samples']),
                    'tts_calls': 0, 'credentials_read': False, 'production_registry_modified': False},
    }
    ref = save_json(run / 'manifest.json', manifest)
    # Only this small pointer is mutable; snapshots are immutable and versioned.
    index = {'schema': 'scvideo.character-library-index.v1', 'current': ref,
             'production_registry': 'characters/registry.json',
             'refresh': 'Explicit capture --commit FULL_SHA; does not promote references into production.'}
    target = inside(LIB / 'index.json')
    target.write_text(json.dumps(index, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    write_catalog(manifest, ref)
    print(json.dumps(manifest['summary'], ensure_ascii=False))
    return ref


def verify():
    index = json.loads((LIB / 'index.json').read_text(encoding='utf-8'))
    refs = [index['current']]
    manifest_path = inside(ROOT / index['current']['path'])
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    refs.extend(manifest['files'])
    refs.extend(d for d in manifest['provider_docs'] if d['status'] == 'captured')
    source_base = LIB / 'sources/eidolon-sc' / manifest['source']['commit']
    roster = tomllib.loads((source_base / 'characters/characters.toml').read_text(encoding='utf-8'))['characters']
    if {c['id'] for c in roster} != set(manifest['characters']):
        raise ValueError('Library roster mismatch')
    for c in roster:
        entry = manifest['characters'][c['id']]
        if entry['voice']['reference_id'] != c['voice_id']:
            raise ValueError('Voice/source roster mismatch')
        for key in ('sheet', 'facts', 'fact_sources'):
            refs.append(entry[key])
        voice = entry['voice']
        if voice['status'] == 'captured':
            refs.append(voice['metadata'])
            metadata = json.loads(inside(ROOT / voice['metadata']['path']).read_text(encoding='utf-8'))
            if metadata['_id'] != c['voice_id']:
                raise ValueError('Metadata identity mismatch')
        refs.extend(s for s in voice['samples'] if s['status'] == 'downloaded')
    unique = {}
    for ref in refs:
        path = inside(ROOT / ref['path'])
        data = path.read_bytes()
        if sha(data) != ref['sha256'] or len(data) != ref['bytes']:
            raise ValueError(f'Library integrity failure: {ref["path"]}')
        unique[ref['path']] = ref
    result = {'status': 'ok', 'files_verified': len(unique), 'commit': manifest['source']['commit'], **manifest['summary']}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sync = sub.add_parser('capture', help='Explicit public GET downloads; no TTS or promotion')
    sync.add_argument('--commit', default=PIN)
    sub.add_parser('verify', help='Offline hash, roster and voice binding checks')
    sub.add_parser('catalog', help='Rebuild the derived Markdown index from the current snapshot')
    args = parser.parse_args()
    if args.command == 'capture':
        capture(args.commit)
    elif args.command == 'catalog':
        index = json.loads((LIB / 'index.json').read_text(encoding='utf-8'))
        current = index['current']
        data = inside(ROOT / current['path']).read_bytes()
        if sha(data) != current['sha256']:
            raise ValueError('Current manifest changed')
        write_catalog(json.loads(data), current)
    else:
        verify()
