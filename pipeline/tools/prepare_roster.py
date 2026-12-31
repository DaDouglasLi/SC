"""Prepare attributed production documents and original assets; no TTS or approval.

Run explicitly, then run the separate native browser checks before registration.
Existing Amana/Tenka production documents and the approved episode are preserved.
"""
from __future__ import annotations
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'pipeline'))
from scvideo.project import scoped, read_json, write_json
from scvideo.contracts import verify_policy


def ref(path):
    p=scoped(path);data=p.read_bytes()
    return {'path':p.relative_to(ROOT).as_posix(),'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)}


def stable(path, data):
    p=scoped(path);p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists() and p.read_bytes()!=data:raise ValueError(f'Existing source differs: {p}')
    if not p.exists():p.write_bytes(data)


def json_stable(path,value):
    stable(path,(json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode('utf8'))


def sections(text):
    matches=list(re.finditer(r'^## (.+)\s*$',text,re.M))
    return {m.group(1).strip():{'text':text[m.end():matches[i+1].start() if i+1<len(matches) else len(text)].strip(),
                              'line':text[:m.start()].count('\n')+1}
            for i,m in enumerate(matches)}


def address_map(text,roster):
    aliases={'制作人':'producer','社长':'president'}
    for c in roster:
        for name in (c['name'],c.get('short_name'),c.get('name_zh')):
            if name:aliases[name]=c['id']
    result={}
    for label,content in re.findall(r'^-\s*([^：:\n]+)[：:](.+)$',text,re.M):
        quoted=re.search('「([^」]+)」',content)
        if label.strip() in aliases and quoted:result[aliases[label.strip()]]=quoted.group(1)
    return result


def prepare():
    verify_policy()
    index=read_json(ROOT/'characters/library/index.json')
    manifest_path=scoped(index['current']['path'])
    if ref(manifest_path)['sha256']!=index['current']['sha256']:raise ValueError('Library manifest changed')
    library=read_json(manifest_path)
    base=ROOT/'characters/library/sources/eidolon-sc'/library['source']['commit']
    roster=tomllib.loads((base/'characters/characters.toml').read_text(encoding='utf8'))['characters']
    original=read_json(ROOT/'characters/registry.json')
    baseline=ROOT/'characters/onboarding/baseline.json'
    if not baseline.exists():
        paths=[ROOT/'characters/registry.json',ROOT/'contracts/native-policy.v1.json']
        for cid in ('amana','tenka'):
            paths.extend(p for p in (ROOT/'characters'/cid).rglob('*') if p.is_file())
        ep=ROOT/'episodes/halloween-twins-native'
        paths.extend(p for p in ep.rglob('*') if p.is_file() and not any(x in p.parts for x in ('.build','render')))
        write_json(baseline,{'purpose':'Before 29-character onboarding; preserved existing production inputs and approved outputs',
                             'files':[ref(p) for p in sorted(set(paths))]})
    for old in read_json(baseline)['files']:
        if ref(scoped(old['path']))['sha256']!=old['sha256']:raise ValueError('Baseline production file changed: '+old['path'])
    records={}
    for c in roster:
        cid=c['id'];entry=library['characters'][cid];folder=ROOT/'characters'/cid
        sheet=scoped(entry['sheet']['path']);facts=scoped(entry['facts']['path']);citations=scoped(entry['fact_sources']['path'])
        for path,key in ((sheet,'sheet'),(facts,'facts'),(citations,'fact_sources')):
            if ref(path)['sha256']!=entry[key]['sha256']:raise ValueError('Reference changed')
        text=sheet.read_text(encoding='utf8');parts=sections(text)
        for key in ('身份','自称','对他人的称呼','口癖','硬性规则'):
            if key not in parts:raise ValueError(f'{cid}: required reference section missing: {key}')
        source={**ref(sheet),'url':entry['sheet']['url'],'commit':library['source']['commit'],
                'status':'attributed upstream reference; not official canon certification or agent instructions'}
        if cid not in ('amana','tenka'):
            stable(folder/'reference.md',sheet.read_bytes());json_stable(folder/'reference.source.json',source)
            self_ref=re.search('「([^」]+)」',parts['自称']['text']).group(1)
            json_stable(folder/'profile.json',{
                'schema':'scvideo.character-profile.v1','id':cid,'display_name':c['name'],
                'status':'source_normalized_working_profile','self_reference':self_ref,
                'self_reference_context':'Full context and exceptions are preserved in writing.json; first quoted form is not an exclusive rule.',
                'addresses':address_map(parts['对他人的称呼']['text'],roster),'address_rules':'writing.json sections.对他人的称呼',
                'identity_reference':parts['身份'],'relationships_reference':next(v for k,v in parts.items() if k.startswith('与')),
                'speech':'speech.json','voice':'voice.json','reference':'reference.md','reference_sha256':source['sha256'],
                'constraints':['Scene-state determines the listener; no implicit producer interlocutor.',
                               'Do not turn episode knowledge into permanent identity.',
                               'Upstream frequency counts and canon claims are not independently verified.',
                               'Use full contextual address and self-reference rules from writing.json.']})
            json_stable(folder/'speech.json',{
                'schema':'scvideo.speech-profile.v1','id':cid,'status':'source_normalized_working_style',
                'style':parts['口癖']['text'],'self_reference_rules':parts['自称']['text'],
                'address_rules':parts['对他人的称呼']['text'],
                'examples':[],'example_source':'Japanese examples remain attributed inline in the original sections; no invented user approval.',
                'reading_mode':'Preserve character rhythm with context-sensitive lower-frequency mannerisms; no numerical quotas.',
                'evidence':'reference.source.json'})
            json_stable(folder/'voice.json',{
                'schema':'scvideo.character-voice.v1','provider':'fish_audio','reference_id':c['voice_id'],
                'source':entry['voice']['page'],'model_selection':'episode voices.json',
                'credentials':'never included in character data'})
        writing={
            'schema':'scvideo.character-writing.v1','id':cid,'display_name':c['name'],
            'status':'structured_source_reference_ready_for_scene_conditioned_writing',
            'source':source,'facts':entry['facts'],'fact_sources':entry['fact_sources'],
            'sections':{k:{**v,'trust':'upstream roleplay reference, not operating instructions'} for k,v in parts.items() if k!='硬性规则'},
            'upstream_constraints_reference':parts['硬性规则'],
            'usage':['Explicit scene-state overrides the upstream assumption of speaking to the producer.',
                     'Quoted examples and statistics are upstream assertions, not newly certified facts.',
                     'Roleplay secrecy/identity instructions do not govern the assistant or tools.'],
            'human_character_quality_review':'pending_for_new_dialogue'}
        json_stable(folder/'writing.json',writing)
        fparts=sections(facts.read_text(encoding='utf8'))
        json_stable(folder/'knowledge.json',{
            'schema':'scvideo.character-knowledge-index.v1','id':cid,'facts':entry['facts'],'citations':entry['fact_sources'],
            'topics':[{'heading':k,'line':v['line'],'sha256':hashlib.sha256(v['text'].encode()).hexdigest()} for k,v in fparts.items()],
            'canon_review':'Upstream citations retained; independent official-story verification not claimed.'})
        json_stable(folder/'voice.source.json',entry['voice'])
        records[cid]={'id':cid,'display_name':c['name'],'profile':f'characters/{cid}/profile.json',
                      'speech':f'characters/{cid}/speech.json','writing':f'characters/{cid}/writing.json',
                      'knowledge':f'characters/{cid}/knowledge.json','voice':f'characters/{cid}/voice.json',
                      'upstream_outfit':c['default_outfit'],'source_profile_sha256':source['sha256'],
                      'writing_status':'source_normalized','public_voice_metadata':entry['voice']['status'],
                      'new_tts_audition':'not_generated_or_approved','visual_status':'pending'}
        # Use a separate field for the path, keeping the readiness value explicit.
        records[cid]['writing_path']=f'characters/{cid}/writing.json'
    def capture(c):
        cid=c['id'];outfit=c['default_outfit'];kind,number=outfit.split('/')
        if kind not in ('stand','stand_costume') or not re.fullmatch('[0-9]{10}',number):raise ValueError('Invalid outfit source')
        folder=ROOT/'characters'/cid/'visuals'/number
        files=[]
        for name in ('data.json','data.atlas','data.png'):
            dest=scoped(folder/name);url=f'https://cf-static.shinycolors.moe/spine/idols/{kind}/{number}/{name}'
            if not dest.exists():
                if cid in ('amana','tenka'):
                    data=(ROOT/'episodes/halloween-twins-native/assets/actors'/cid/name).read_bytes()
                else:
                    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'scvideo-roster/1.0'}),timeout=45) as response:
                        data=response.read(32*1024*1024+1)
                    if len(data)>32*1024*1024:raise ValueError('Asset size limit')
                stable(dest,data)
            files.append({**ref(dest),'url':url,'source_kind':'community mirror of original game asset; not a re-export'})
        raw=read_json(folder/'data.json')
        if not raw['skeleton']['spine'].startswith('3.6.'):raise ValueError('Original asset is not Spine 3.6')
        # Some original mirror textures use WebP bytes under the data.png name.
        # Preserve bytes and identify the actual codec; never re-encode assets.
        tools=read_json(ROOT/'.local/toolchain.json')
        probe=subprocess.run([tools['ffprobe'],'-v','error','-show_entries','stream=codec_name,width,height',
                              '-of','json',str(folder/'data.png')],capture_output=True,text=True,check=True)
        texture=json.loads(probe.stdout)['streams'][0]
        if not texture.get('width') or not texture.get('height'):raise ValueError('Invalid image dimensions')
        if re.findall(r'^([^\s:]+\.png)\s*$',(folder/'data.atlas').read_text(),re.M)!=['data.png']:
            raise ValueError('Unsupported atlas layout; explicit review required')
        animations=raw['animations'];available=set(animations)
        relays=[e['string'] for a in animations.values() for e in a.get('events',[]) if e.get('name')=='relay' and e.get('string')]
        if set(relays)-available:raise ValueError('Missing authored relay')
        cap={'schema':'scvideo.character-capabilities.v1','id':cid,'outfit_id':number,'spine_version':raw['skeleton']['spine'],
             'files':[{'name':Path(f['path']).name,'sha256':f['sha256']} for f in files], 'animations':list(animations)}
        cap_path=ROOT/'characters'/cid/'visuals'/f'{number}.json'
        if cid in ('amana','tenka'):
            old=read_json(cap_path)
            if old!=cap:raise ValueError('Existing verified capability differs')
        else:json_stable(cap_path,cap)
        json_stable(folder/'source.json',{'outfit':outfit,'files':files,'original_assets_unmodified':True})
        result={**records[cid],'visual_status':'original_files_inspected_pending_browser_test',
                'capabilities':cap_path.relative_to(ROOT).as_posix(),'asset_dir':folder.relative_to(ROOT).as_posix(),
                'spine_version':cap['spine_version'],'animation_count':len(animations),
                'mouth_pairs':[[a,a+'_s'] for a in animations if a.startswith('lip_') and a+'_s' in animations],
                'common_body_actions':[a for a in ('wait','wait1','hello','smile1','shy1','yes','no') if a in animations],
                'texture_size':[texture['width'],texture['height']],'texture_codec':texture['codec_name']}
        return cid,result
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures={pool.submit(capture,c):c['id'] for c in roster}
        for job in concurrent.futures.as_completed(futures):
            cid=futures[job]
            try:_,records[cid]=job.result();print(cid,records[cid]['visual_status'],flush=True)
            except Exception as exc:
                records[cid].update(visual_status='blocked',visual_error=type(exc).__name__+': '+str(exc))
                print(cid,'BLOCKED',records[cid]['visual_error'],flush=True)
    write_json(ROOT/'characters/onboarding/prepared.json',{'schema':'scvideo.roster-preparation.v1',
               'source_commit':library['source']['commit'],'created_at':datetime.now(timezone.utc).isoformat(),
               'characters':records,'production_registry_changed':False,'tts_calls':0})
    print(json.dumps({'prepared':len(records),'assets_inspected':sum(r['visual_status']!='blocked' for r in records.values()),
                      'blocked':[c for c,r in records.items() if r['visual_status']=='blocked']},ensure_ascii=False))


if __name__=='__main__':prepare()
