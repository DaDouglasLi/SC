from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import threading

from ..project import ROOT, scoped, read_json, digest
from ..contracts import file_ref, verify_policy, strict
from ..workflow import atomic, locked

STATE=ROOT/'.local/studio'
EPISODES=ROOT/'episodes/workflow'
_mutex=threading.RLock()


def stamp():return datetime.now(timezone.utc).isoformat()


def identifier(value):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{32}',value):raise ValueError('Invalid identifier')
    return value


def safe_json(value):
    """Reject non-JSON values/nonfinite numbers before hashing or persistence."""
    json.dumps(value,ensure_ascii=False,allow_nan=False)
    return value


def contract(name,value):
    """Full validator for new studio protocols; legacy validator stays intact."""
    from jsonschema import Draft202012Validator
    schema=read_json(ROOT/'contracts'/f'{name}.schema.json')
    errors=list(Draft202012Validator(schema).iter_errors(value))
    if errors:
        error=errors[0];field='.'.join(str(p) for p in error.absolute_path) or '$'
        raise ValueError(f'{name}: invalid {field} ({error.validator})')
    return value


def bounded(value,name,minimum,maximum):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not minimum<=value<=maximum:
        raise ValueError(f'{name}: expected finite value in [{minimum}, {maximum}]')
    return value


def run_dir(run_id):return scoped(STATE/'runs'/identifier(run_id))
def task_dir(task_id):return scoped(STATE/'tasks'/identifier(task_id))


def load_run(run_id):
    value=read_json(run_dir(run_id)/'run.json')
    if value['id']!=run_id:raise ValueError('Run identity changed')
    return value


def episode(run):
    path=scoped(run['episode'])
    if not path.is_relative_to(EPISODES) or path==EPISODES:raise ValueError('Run episode escaped workflow workspace')
    return path


@contextmanager
def editing(run_id):
    with _mutex,locked(run_dir(run_id)/'edit-lock'):
        value=load_run(run_id)
        if (episode(value)/'FINAL.json').exists():raise ValueError('Completed video is protected; fork a revision')
        yield value


def save_run(run):
    run['updated_at']=stamp()
    atomic(run_dir(run['id'])/'run.json',safe_json(run))


def record(run,kind,payload):
    item={'id':secrets.token_hex(16),'kind':kind,'at':stamp(),**payload}
    atomic(run_dir(run['id'])/'history'/f'{item["at"].replace(":", "-")}_{item["id"]}.json',item)
    return item


def assert_idle(run):
    for p in (STATE/'tasks').glob('*/task.json'):
        task=read_json(p)
        if task['run_id']==run['id'] and task['status'] in ('pending','running'):
            raise ValueError('A task is pending/running; wait before changing production inputs')


def input_refs(run):
    folder=episode(run);paths=[]
    for name in ('project.json','episode.draft.json','voices.json','selections.json','overrides.json','performance.json',
                 'reading.original.ja.txt','production/scene-state.json','production/performance-groups.json'):
        p=folder/name
        if p.exists():paths.append(p)
    paths.extend(p for p in (folder/'assets').rglob('*') if p.is_file())
    selections=read_json(folder/'selections.json')
    paths.extend(scoped(s['path'],folder) for s in selections.values())
    paths.append(ROOT/'characters/cast.json')
    for cid in run['characters']:
        for name in ('profile.json','speech.json','voice.json','writing.json','knowledge.json'):
            path=ROOT/'characters'/cid/name
            if path.exists():paths.append(path)
    paths.append(ROOT/'contracts/native-policy.v1.json')
    return [file_ref(p) for p in sorted(set(paths))]


def verify_refs(refs):
    for ref in refs:
        actual=file_ref(scoped(ref['path']))
        if actual['sha256']!=ref['sha256'] or actual['bytes']!=ref['bytes']:raise ValueError('Pinned input or artifact changed')


def fingerprint(run):return digest(input_refs(run))


def script_subject(run):
    folder=episode(run)
    return digest({'script':file_ref(folder/'episode.draft.json'),
                   'scene':file_ref(folder/'production/scene-state.json'),
                   'brief':run['brief'],'characters':run['characters'],
                   'profiles':[file_ref(path) for cid in run['characters']
                               for name in ('profile.json','speech.json','writing.json')
                               for path in [ROOT/'characters'/cid/name] if path.exists()],
                   'cast':file_ref(ROOT/'characters/cast.json')})


def voice_subject(run):
    folder=episode(run);voice=read_json(folder/'voices.json')
    voice.pop('paid_usage',None)
    return digest({'script':script_subject(run),'voices':voice,
                   'groups':read_json(folder/'production/performance-groups.json'),
                   'performances':read_json(folder/'performance.json')})


def media(run_id,path,kind,label=''):
    run=load_run(run_id);p=scoped(path)
    allowed=[episode(run),run_dir(run_id),STATE/'tasks',ROOT/'.local/jobs']
    if not any(p.is_relative_to(a) for a in allowed):raise ValueError('Unregistered media scope')
    ref=file_ref(p);key=digest([run_id,ref,kind])[:32]
    value={'id':key,'run_id':run_id,'kind':kind,'label':label,'file':ref}
    atomic(run_dir(run_id)/'media'/f'{key}.json',value)
    return {k:v for k,v in value.items() if k!='file'}|{'url':f'/media/{run_id}/{key}'}


def media_record(run_id,key):
    result=read_json(run_dir(run_id)/'media'/f'{identifier(key)}.json')
    if result['run_id']!=run_id:raise ValueError('Media owner mismatch')
    verify_refs([result['file']])
    return result


def public_run(run):
    value={k:v for k,v in run.items() if k not in ('episode',)}
    value.update(script_subject=script_subject(run) if run.get('has_draft') else None,
                 voice_subject=voice_subject(run) if run.get('has_draft') else None)
    return value


def init_secrets():
    """Only our two service credentials; provider keys stay in existing secrets.env."""
    p=STATE/'secrets.json'
    if not p.exists():
        atomic(p,{'workflow_token':secrets.token_urlsafe(32),'review_token':secrets.token_urlsafe(32)})
    value=read_json(p)
    if any(not isinstance(value.get(k),str) or len(value[k])<32 for k in ('workflow_token','review_token')):
        raise ValueError('Invalid studio secrets')
    return value
