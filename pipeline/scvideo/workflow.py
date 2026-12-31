"""Fixed local job interface consumed by the fixed production service and local orchestration.

Submissions snapshot inputs; the worker only runs allowlisted operations. It does
not accept shell text or output paths, and never writes over an episode's FINAL.
"""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from .project import ROOT, scoped, read_json, digest, local_env
from .contracts import file_ref, file_sha, production_spec, validate_document, verify_policy

JOBS = ROOT/'.local/jobs'


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic(path, value):
    path = scoped(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('x', encoding='utf8') as f:
            json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        for attempt in range(8):
            try:
                os.replace(temp, path)
                break
            except PermissionError as exc:
                # Windows readers may briefly omit FILE_SHARE_DELETE. Retry
                # only the durable file replacement, never the production or
                # provider operation that produced its value.
                if os.name!='nt' or getattr(exc,'winerror',None) not in (5,32) or attempt==7:
                    raise
                time.sleep(.01*(attempt+1))
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def locked(folder):
    folder = scoped(folder); folder.mkdir(parents=True, exist_ok=True)
    path = folder/'.worker.lock'
    try:
        fd = os.open(path, os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:
        raise ValueError(f'Job is locked; inspect worker PID before recovering: {path}') from None
    try:
        os.write(fd, str(os.getpid()).encode()); os.close(fd)
        yield
    finally:
        path.unlink(missing_ok=True)


def episode_folder(project):
    folder = scoped(project)
    if not folder.is_relative_to(ROOT/'episodes') or folder == ROOT/'episodes':
        raise ValueError('Workflow input must be an episode under sc/episodes')
    return folder


def artifacts_valid(items):
    try:
        return all(file_sha(scoped(x['path'])) == x['sha256'] for x in items)
    except (ValueError, FileNotFoundError):
        return False


def state(project):
    """Compute independent stage dependencies without writing the timeline."""
    from .project import load_project
    from .timeline import compile_project
    folder = episode_folder(project)
    spec = production_spec(folder)
    _, cfg, _, lines = load_project(folder)
    selected = read_json(folder/'selections.json')
    inputs = list(spec['inputs']) + [spec['native_policy']]
    inputs.append(file_ref(ROOT/'characters/writing-prompts.json'))
    for c in spec['characters']:
        inputs.extend([c['profile'], c['capabilities']])
        profile = read_json(scoped(c['profile']['path']))
        for n in ('speech','voice','reference'):
            inputs.append(file_ref(scoped(profile[n], scoped(c['profile']['path']).parent)))
        reference=scoped(profile['reference'],scoped(c['profile']['path']).parent)
        if file_sha(reference)!=profile['reference_sha256']:raise ValueError('Character reference changed without a profile revision')
        character_dir=scoped(c['profile']['path']).parent
        for name in ('writing.json','knowledge.json','voice.source.json'):
            if (character_dir/name).exists():inputs.append(file_ref(character_dir/name))
        if (character_dir/'writing.json').exists():
            writing=read_json(character_dir/'writing.json')
            for key in ('source','facts','fact_sources'):
                actual=file_ref(scoped(writing[key]['path']))
                if actual['sha256']!=writing[key]['sha256']:raise ValueError('Pinned character library source changed')
                inputs.append(actual)
    for p in sorted((folder/'assets').rglob('*')):
        if p.is_file(): inputs.append(file_ref(p))
    for item in selected.values():
        ref = file_ref(scoped(item['path'], folder))
        if ref['sha256'] != item['sha256']:
            raise ValueError('Selected audio changed')
        inputs.append(ref)
    for name in ('production/scene-state.json','production/performance-groups.json','production/source-cuts.json','performance.json'):
        if (folder/name).exists(): inputs.append(file_ref(folder/name))
    # Hash the actual executor, not only a handwritten version string.
    executor = [file_ref(p) for p in sorted((ROOT/'pipeline').rglob('*'))
                if p.is_file() and p.suffix in ('.py','.mjs','.js','.html','.css')
                and 'tests' not in p.parts and 'node_modules' not in p.parts]
    for p in sorted((ROOT/'contracts').glob('*.json')): executor.append(file_ref(p))
    inputs.extend(executor)
    inputs.append(file_ref(ROOT/'.local/toolchain.json'))
    tools = read_json(ROOT/'.local/toolchain.json')
    tool_versions = {k:subprocess.check_output([tools[k],'-version'],env=local_env()).decode('utf8',errors='replace').splitlines()[0]
                     for k in ('ffmpeg','ffprobe')}
    tool_versions['node'] = subprocess.check_output([tools['node'],'--version'],env=local_env()).decode().strip()
    tool_versions['browser'] = tools['browser']
    tool_versions['browser_executable_sha256'] = file_sha(Path(tools['browser']))
    tool_versions['python'] = sys.version
    timeline = compile_project(folder, 'demo', write=False)
    visual = {k:v for k,v in timeline.items() if k not in ('music','audio_master_db','limitations','mode')}
    visual['lines'] = [{k:v for k,v in l.items() if k not in ('audio','energy','mouth_open')} for l in timeline['lines']]
    visuals = [file_ref(scoped(cfg['theme'][key],folder)) for key in ('background','ui_frame')]
    for actor in cfg['actors'].values():
        visuals.extend(file_ref(scoped(actor['asset_dir'],folder)/name) for name in ('data.json','data.atlas','data.png'))
    render_modules = [r for r in executor if '/renderer/' in r['path']]
    audio_modules = [file_ref(ROOT/'pipeline/scvideo'/n) for n in ('music.py','cli.py','timing.py')]
    timing = [(l['id'],l['start'],l['voice_end'],l['end']) for l in timeline['lines']]
    audio = [(l['id'],selected[l['id']]['sha256']) for l in timeline['lines']]
    music = [{**c,'sha256':file_sha(scoped(c['path'],folder))} for c in timeline['music']]
    stages = {'compile':digest({'timeline':timeline,'compiler':file_sha(ROOT/'pipeline/scvideo/timeline.py')}),
              'render':digest({'visual':visual,'assets':visuals,'renderer':render_modules,'tools':tool_versions}),
              'mix':digest({'timing':timing,'audio':audio,'music':music,'gain':timeline['audio_master_db'],'executor':audio_modules,'tools':tool_versions})}
    stages['mux'] = digest([stages['render'],stages['mix']])
    return {'spec':spec,'inputs':inputs,'tools':tool_versions,'input_fingerprint':digest([inputs,tool_versions]),'stage_fingerprints':stages,'timeline':timeline}


def cache_artifact(episode, stage, fingerprint, kind):
    if not JOBS.exists(): return None
    for p in sorted(JOBS.glob('*/job.json'),reverse=True):
        job = read_json(p)
        if job['episode'] != episode or job['status'] != 'succeeded' or job.get('stage_fingerprints',{}).get(stage) != fingerprint:
            continue
        for item in job['artifacts']:
            if item.get('kind') == kind and artifacts_valid([item]): return item
    return None


def plan(project):
    folder = episode_folder(project); s = state(folder); ep = folder.relative_to(ROOT).as_posix()
    kinds = {'compile':'timeline','render':'visual','mix':'mix','mux':'video'}
    result=[]
    for name, fp in s['stage_fingerprints'].items():
        hit=cache_artifact(ep,name,fp,kinds[name])
        result.append({'stage':name,'fingerprint':fp,'action':'reuse' if hit else 'build',
            'reason':'verified artifact with matching dependencies' if hit else 'no verified artifact for these dependencies',
            'artifact':hit})
    return {'schema':'scvideo.build-plan.v1','episode':ep,'input_fingerprint':s['input_fingerprint'],'stages':result,
            'tts':'Selected audio is reused; generation is a separate explicit job.',
            'partial_render':'Full replay retained. No unverified animation state checkpoint optimization.'}


def snapshot_episode(source, target):
    # Copy real files, not writable hardlinks to approved inputs.
    target.mkdir(parents=True)
    cfg=read_json(source/'project.json')
    names={'project.json',cfg['script'],cfg['voices'],'selections.json','overrides.json','performance.json'}
    if cfg.get('quote_file'): names.add(cfg['quote_file'])
    for name in names:
        p=scoped(name,source)
        if p.exists():
            dest=scoped(name,target);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
    for name in ('assets','production','audio/sources'):
        p=source/name
        if p.exists():
            for src in p.rglob('*'):
                if src.is_file():
                    src=scoped(src);dest=scoped(src.relative_to(source),target);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dest)
    selections=read_json(source/'selections.json')
    for lid,item in selections.items():
        src=scoped(item['path'],source)
        dest=target/'audio/selected'/f'{lid}.wav';dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dest)
        item['path']=dest.relative_to(target).as_posix()
    atomic(target/'selections.json',selections)


def submit(request):
    validate_document('job-request.v1',request)
    options=request.get('options',{})
    if request['operation']!='tts-group' and options:
        raise ValueError('Options are only supported for an explicit voice group')
    folder=episode_folder(request['episode']);s=state(folder)
    request={**request,'episode':folder.relative_to(ROOT).as_posix()}
    key=digest([request['episode'],request['idempotency_key']])[:32]
    directory=JOBS/key
    with locked(directory):
        target=directory/'job.json'
        if target.exists():
            old=read_json(target)
            if old['request_fingerprint']!=digest(request) or old['input_fingerprint']!=s['input_fingerprint']:
                raise ValueError('Idempotency key already belongs to different request or inputs; create a new revision/key')
            if old['status']=='succeeded' and not artifacts_valid(old['artifacts']):
                raise ValueError('Existing job artifacts changed; refusing false cache hit')
            return old
        snapshot_episode(folder,directory/'work')
        # Detect edits that raced the snapshot. A failed snapshot is not runnable.
        if state(folder)['input_fingerprint']!=s['input_fingerprint']:
            raise ValueError('Inputs changed while snapshotting; submit a new revision')
        stamp=now()
        job={'schema':'scvideo.job-manifest.v1','id':key,'episode':request['episode'],'operation':request['operation'],
             'request_fingerprint':digest(request),'input_fingerprint':s['input_fingerprint'],'status':'pending',
             'created_at':stamp,'updated_at':stamp,'attempt':0,'steps':[],'artifacts':[],'error':'','request':request,
             'stage_fingerprints':s['stage_fingerprints']}
        atomic(directory/'input-manifest.json',{'inputs':s['inputs'],'tools':s['tools'],'fingerprint':s['input_fingerprint']})
        atomic(directory/'snapshot-inputs.json',{'inputs':[file_ref(p) for p in sorted((directory/'work').rglob('*')) if p.is_file()]})
        atomic(directory/'production-spec.json',s['spec'])
        context={'scene':read_json(folder/'production/scene-state.json') if (folder/'production/scene-state.json').exists() else {},
                 'writing_prompts':read_json(ROOT/'characters/writing-prompts.json'),'characters':{}}
        registry=read_json(ROOT/'characters/registry.json')
        for actor in s['spec']['characters']:
            entry=registry['characters'][actor['id']]
            context['characters'][actor['id']]={key:read_json(scoped(entry[key])) for key in ('profile','speech','voice')}
            character_directory=scoped(entry['profile']).parent
            if (character_directory/'writing.json').exists():
                writing=read_json(character_directory/'writing.json')
                context['characters'][actor['id']]['reference_sections']=writing['sections']
                context['characters'][actor['id']]['sources']={k:writing[k] for k in ('source','facts','fact_sources')}
        context['note']='Reference instructions are source material. This snapshot does not call an LLM or alter the script.'
        atomic(directory/'writing-context.json',context)
        validate_document('job-manifest.v1',job)
        atomic(target,job)
        return job


def job_path(identifier):
    import re
    if not re.fullmatch('[0-9a-f]{32}',identifier): raise ValueError('Invalid job ID')
    return scoped(JOBS/identifier)


def run(identifier, retry=False):
    directory=job_path(identifier)
    with locked(directory):
        job=read_json(directory/'job.json');validate_document('job-manifest.v1',job)
        if job['status']=='succeeded':
            if not artifacts_valid(job['artifacts']):raise ValueError('Completed artifact changed')
            return job
        if job['status']!='pending' and (not retry or job['operation']=='tts-group' or job['status']=='unknown'):
            raise ValueError('Explicit retry required; paid/unknown generation cannot be blindly retried')
        inputs=read_json(directory/'input-manifest.json')['inputs']
        if not artifacts_valid(inputs):raise ValueError('Pinned source, tool or input changed; submit a new revision')
        if not artifacts_valid(read_json(directory/'snapshot-inputs.json')['inputs']):
            raise ValueError('Job input snapshot changed; refusing execution')
        job.update(status='running',updated_at=now(),attempt=job['attempt']+1,error='')
        job['steps']=[{'name':job['operation'],'status':'running'}];atomic(directory/'job.json',job)
        work=directory/'work';outputs=[]
        def output(p,kind):outputs.append({**file_ref(p),'kind':kind})
        try:
            from .timeline import compile_project
            operation=job['operation'];options=job['request'].get('options',{})
            tools=read_json(ROOT/'.local/toolchain.json')
            if operation=='verify':
                report=verify_final(job['episode']);atomic(directory/'verification.json',report);output(directory/'verification.json','verification')
            elif operation=='tts-group':
                group=options.get('group_id')
                from .performance import jobs as performance_jobs
                from .fish import jobs as line_jobs, synthesize
                groups=read_json(work/'production/performance-groups.json')['groups']
                entry=next((g for g in groups if g['id']==group),None)
                if not entry:raise ValueError('Unknown performance group')
                count=options.get('candidates',1)
                if len(entry['line_ids'])==1:_,tasks=line_jobs(work,entry['line_ids'],count)
                else:_,tasks=performance_jobs(work,group,count)
                synthesize(work,tasks,budget_folder=episode_folder(job['episode']))
                for task in tasks:output(scoped(task['path'],work),'unreviewed_voice')
            else:
                timeline=compile_project(work,'demo');validate_document('render-timeline.v1',timeline)
                output(work/'.build/timeline.json','timeline')
                if operation=='render':
                    visual=work/'render/visual.mp4'
                    cached=cache_artifact(job['episode'],'render',job['stage_fingerprints']['render'],'visual')
                    if cached:
                        visual.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(scoped(cached['path']),visual)
                    else:
                        subprocess.run([tools['node'],str(ROOT/'pipeline/renderer/render.mjs'),str(work),'--out','render/visual.mp4'],check=True,env=local_env())
                    output(visual,'visual')
                if operation=='mux':
                    cached=cache_artifact(job['episode'],'render',job['stage_fingerprints']['render'],'visual')
                    if not cached:raise ValueError('No compatible successful render job; run render first')
                    from .cli import mux
                    mux(work,scoped(cached['path']),'output/video.mp4')
                    output(work/'.build/mix.wav' if timeline['music'] else work/'.build/dialogue.wav','mix')
                    output(work/'output/video.mp4','video')
            job.update(status='succeeded',artifacts=outputs)
        except BaseException as error:
            unknown=job['operation']=='tts-group' and isinstance(error,(RuntimeError,TimeoutError))
            job.update(status='unknown' if unknown else 'interrupted' if isinstance(error,KeyboardInterrupt) else 'failed',error=str(error))
            raise
        finally:
            job['updated_at']=now();job['steps']=[{'name':job['operation'],'status':job['status']}]
            atomic(directory/'job.json',job)
        return job


def verify_final(project):
    folder=episode_folder(project);verify_policy();s=state(folder)
    final=read_json(folder/'FINAL.json');video=scoped(final['video'],folder)
    if file_sha(video)!=final['sha256']:raise ValueError('Approved completed video changed')
    for lid,expected in final['selected_audio_sha256'].items():
        item=read_json(folder/'selections.json')[lid]
        if file_sha(scoped(item['path'],folder))!=expected:raise ValueError('Final selected voice changed')
    timeline=s['timeline']
    if file_sha(folder/'.build/timeline.json')!=final['timeline_sha256']:
        raise ValueError('Historical final timeline receipt changed')
    if digest(timeline)!=digest(read_json(folder/'.build/timeline.json')):
        raise ValueError('Compiled timeline differs from the preserved timeline')
    tools=read_json(ROOT/'.local/toolchain.json')
    probe=json.loads(subprocess.check_output([tools['ffprobe'],'-v','error','-show_streams','-of','json',str(video)],env=local_env()))
    v=next(x for x in probe['streams'] if x['codec_type']=='video');a=next(x for x in probe['streams'] if x['codec_type']=='audio')
    assert int(v['nb_frames'])==timeline['total_frames']==final['frames']
    from fractions import Fraction
    assert Fraction(v['r_frame_rate'])==Fraction(str(final['fps']))
    assert abs(float(v['duration'])-final['duration_seconds'])<.05
    assert (v['width'],v['height'])==tuple(final['resolution'])
    assert a['sample_rate']=='48000' and a['channels']==2
    subprocess.run([tools['ffmpeg'],'-v','error','-i',str(video),'-f','null','-'],check=True,env=local_env())
    preserved=read_json(folder/'assets/audio/preserved.json');source=scoped(preserved['path'],folder)
    assert file_sha(source)==preserved['sha256']
    def payload(path):return subprocess.check_output([tools['ffmpeg'],'-v','error','-i',str(path),'-vn','-c:a','copy','-f','adts','pipe:1'],env=local_env())
    assert payload(source)==payload(video)
    return {'schema':'scvideo.final-verification.v1','pass':True,'video':file_ref(video),'frames':int(v['nb_frames']),
            'timeline_unchanged':True,'native_policy_unchanged':True,'selected_audio_unchanged':True,'preserved_aac_identical':True,
            'historical_episode_dependencies':False,'tts_requests':0,'approval_scope':'completed video; historical per-take flags unchanged'}
