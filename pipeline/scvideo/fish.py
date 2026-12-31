"""Fish Audio adapter using explicit public reference IDs; credentials never enter jobs/logs."""
from __future__ import annotations
import json
import os
import subprocess
import time
from datetime import datetime, timezone
import urllib.request
import urllib.error
from .project import ROOT, load_project, read_json, write_json, digest, scoped, local_env
from .timing import read_pcm


def api_key() -> str | None:
    key=os.environ.get('FISH_AUDIO_API_KEY') or os.environ.get('FISH_API_KEY')
    if key:return key.strip()
    secret=ROOT/'.local/secrets.env'
    if secret.exists():
        for raw in secret.read_text(encoding='utf-8-sig').splitlines():
            name,sep,value=raw.partition('=')
            if sep and name.strip() in ('FISH_AUDIO_API_KEY','FISH_API_KEY'):
                value=value.strip().strip('"').strip("'")
                if value:return value
    return None


def jobs(project,ids=None,candidates=1):
    folder,cfg,episode,lines=load_project(project)
    voices=read_json(folder/cfg['voices'])
    chosen=set(ids or [line['id'] for line in lines])
    if chosen-{line['id'] for line in lines}:raise ValueError('Unknown line ID')
    requests=[]
    for line in lines:
        if line['id'] not in chosen:continue
        voice=voices['actors'][line['speaker']]
        text=line.get('tts_text_ja',line['text_ja'])
        cue=voices.get('line_cues',{}).get(line['id'],'')
        suffix=voices.get('line_suffixes',{}).get(line['id'],'')
        for take in range(candidates):
            task={'id':line['id'],'speaker':line['speaker'],'provider':'fish_audio',
                  'model':voices['model'],'reference_id':voice['reference_id'],
                  'text':(cue+' '+text+suffix).strip(),'voice_status':'existing_character_voice_unreviewed',
                  'candidate':take+1,'temperature':voices.get('temperature',.7),'top_p':voices.get('top_p',.7),
                  'cache_revision':voices.get('cache_revision',1)}
            task['key']=digest(task)[:20]
            if line['id'] in voices.get('line_prosody',{}):
                task['prosody']=voices['line_prosody'][line['id']]
                task['key']=digest({k:v for k,v in task.items() if k!='key'})[:20]
            task['path']=f"audio/takes/{task['id']}_{task['key']}.wav"
            requests.append(task)
    write_json(folder/'.build/tts-plan.json',requests)
    return folder,requests


def run(project,ids,candidates=1):
    folder,requests=jobs(project,ids,candidates)
    return synthesize(folder,requests)


def reserve_paid_request(folder, task):
    """Explicit model allowlist and conservative, per-episode paid-attempt cap."""
    if task['model']=='s2.1-pro-free':return None
    if task['model']!='drama-3':raise ValueError('Unsupported Fish model; no implicit provider fallback')
    cfg=read_json(folder/'project.json')
    policy=read_json(folder/cfg['voices']).get('paid_usage',{})
    if not policy.get('enabled') or not policy.get('authorization'):
        raise ValueError('Paid Fish model requires explicit episode authorization')
    maximum=float(policy.get('max_usd',0))
    rate=max(50.0,float(policy.get('conservative_usd_per_million_bytes',50)))
    cost=len(task['text'].encode('utf-8'))*rate/1_000_000
    ledger_path=folder/'.build/paid-attempts.json'
    ledger=read_json(ledger_path) if ledger_path.exists() else []
    if maximum<=0 or sum(item['reserved_usd'] for item in ledger)+cost>maximum:
        raise ValueError('Paid attempt budget exceeded; preserving completed candidates')
    ledger.append({'key':task['key'],'model':task['model'],'id':task['id'],
                   'input_utf8_bytes':len(task['text'].encode('utf-8')),
                   'reserved_usd':cost,'at':datetime.now(timezone.utc).isoformat(),
                   'note':'Conservative attempt reservation, not a provider charge receipt'})
    write_json(ledger_path,ledger)
    return cost


def synthesize(folder,requests, *, budget_folder=None):
    if (folder/'FINAL.json').exists():
        raise ValueError('Final episode is protected; generate candidates in a revision job')
    from .workflow import atomic, locked
    import shutil
    budget_folder=budget_folder or folder
    key=api_key()
    if not key:raise ValueError('Fish API key missing. Set FISH_AUDIO_API_KEY in sc/.local/secrets.env; never paste it into chat.')
    tools=read_json(ROOT/'.local/toolchain.json')
    for task in requests:
        if task['model'] not in ('s2.1-pro-free','drama-3'):
            raise ValueError('Unsupported Fish model; no implicit provider fallback')
        target=scoped(task['path'],folder);metadata=target.with_suffix('.json')
        if target.exists() and metadata.exists() and read_json(metadata).get('request')==task:
            expected=read_json(metadata).get('audio_sha256')
            if expected and hashlib.sha256(target.read_bytes()).hexdigest()!=expected:
                raise ValueError('Candidate cache changed; refusing reuse')
            print(f"cache {task['id']} {task['key']}",flush=True);continue
        payload={'text':task['text'],'reference_id':task['reference_id'],'format':'wav','sample_rate':44100,
                 'temperature':task['temperature'],'top_p':task['top_p'],'latency':'normal','normalize':True}
        if 'prosody' in task:payload['prosody']=task['prosody']
        with locked(budget_folder/'production/provider-lock'):
            ledger_path=budget_folder/'production/provider-requests.json'
            ledger=read_json(ledger_path) if ledger_path.exists() else {}
            previous=ledger.get(task['key'])
            if previous:
                if previous['status']!='succeeded':
                    raise ValueError('Provider request is pending/unknown; reconcile it before another charged attempt')
                source=scoped(previous['audio_path'])
                if not source.exists() or hashlib.sha256(source.read_bytes()).hexdigest()!=previous['sha256']:
                    raise ValueError('Previously generated source is unavailable; use an explicitly authorized new candidate/revision')
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(source,target);shutil.copy2(source.with_suffix('.json'),metadata)
                continue
            reserved=reserve_paid_request(budget_folder,task)
            ledger[task['key']]={'status':'running','model':task['model'],'reserved_usd':reserved,
                                 'started_at':datetime.now(timezone.utc).isoformat()}
            atomic(ledger_path,ledger)
            request=urllib.request.Request('https://api.fish.audio/v1/tts',data=json.dumps(payload,ensure_ascii=False).encode(),
                                          headers={'Authorization':'Bearer '+key,'Content-Type':'application/json','model':task['model']},method='POST')
            started=time.monotonic();print(f"Fish synthesize {task['id']} ({task['reference_id']})",flush=True)
            target.parent.mkdir(parents=True,exist_ok=True)
            raw=target.with_suffix('.raw.wav')
            try:
                try:
                    with urllib.request.urlopen(request,timeout=180) as response:
                        data=response.read()
                except urllib.error.HTTPError as error:
                    raise RuntimeError(f'Fish request failed with HTTP {error.code}; billing state unknown, no automatic retry.') from None
                except (urllib.error.URLError,TimeoutError):
                    raise RuntimeError('Fish network result unknown; reconcile before retry. Credentials omitted.') from None
                if not data.startswith(b'RIFF'):
                    raise RuntimeError('Fish did not return the requested WAV; provider result needs reconciliation.')
                raw.write_bytes(data)
                subprocess.run([tools['ffmpeg'],'-hide_banner','-loglevel','error','-y','-i',str(raw),'-ar','48000','-ac','1','-c:a','pcm_s16le',str(target)],check=True,env=local_env())
                rate,count,energy=read_pcm(target)
                audio_sha=hashlib.sha256(target.read_bytes()).hexdigest()
                atomic(metadata,{'request':task,'model_header':task['model'],'reserved_usd':reserved,'elapsed_seconds':time.monotonic()-started,'duration_seconds':count/rate,
                                'audio_sha256':audio_sha,'peak_energy':max(energy),'review_status':'unreviewed',
                                'warning':'New candidate; listening review required.'})
                ledger[task['key']].update(status='succeeded',audio_path=target.relative_to(ROOT).as_posix(),sha256=audio_sha)
                raw.unlink()
            except BaseException:
                ledger[task['key']]['status']='unknown'
                raise
            finally:
                atomic(ledger_path,ledger)
    return requests
