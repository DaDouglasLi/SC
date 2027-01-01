from __future__ import annotations
import copy
import subprocess
import time
import wave
import secrets
import shutil
from pathlib import Path

from .store import *
from .. import workflow
from ..timing import read_pcm
from ..project import local_env, load_project
from ..fish import jobs as line_jobs, synthesize
from ..performance import jobs as performance_jobs


def source_ready(run):
    if run.get('script_review') and run['script_review']['decision']=='rejected':raise ValueError('Script was rejected')
    if run.get('orchestration'):
        review=run.get('script_review')
        if not review or review['decision']!='approved' or review['subject']!=script_subject(run):
            raise ValueError('Current workflow requires authenticated script approval')
    if run['source_import']:
        approval=run['source_approval'];verify_refs([approval['final'],approval['script']])
        if file_ref(episode(run)/'episode.draft.json')['sha256']!=approval['script']['sha256']:
            raise ValueError('Imported reference script changed')
        expected=read_json(scoped(approval['final']['path']))['selected_audio_sha256']
        selected=read_json(episode(run)/'selections.json')
        if set(expected)!=set(selected) or any(selected[lid]['sha256']!=sha for lid,sha in expected.items()):raise ValueError('Imported completed-video voices changed')
        return
    review=run.get('script_review')
    if not review or review['decision']!='approved' or review['subject']!=script_subject(run):raise ValueError('Current script requires human approval')
    if not run.get('voice_plan_review') or run['voice_plan_review']['subject']!=voice_subject(run):raise ValueError('Voice plan changed; review again')


def enqueue(run_id,request,*,manual_only=False):
    contract('studio-task.v1',request)
    strict(request,{'operation','idempotency_key','group_id','candidates'},'task',('operation','idempotency_key'))
    op=request['operation']
    if op not in ('compile','render','mux','preview','build','verify_draft','tts-group'):raise ValueError('Operation is not allowed')
    if not isinstance(request['idempotency_key'],str) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',request['idempotency_key']):raise ValueError('Invalid idempotency key')
    with editing(run_id) as run:
        source_ready(run)
        gaps=run.get('capability_gaps')
        if gaps:
            raise ValueError('Production is blocked by capability gaps: '+', '.join(
                f"{item['character']}.{item['capability']}={item['status']}" for item in gaps))
        if op in ('render','build') and run.get('orchestration'):
            review=run.get('staging_review')
            if not review or review['decision']!='approved' or review['subject']!=fingerprint(run):
                raise ValueError('LangGraph production requires a current staging/preview approval')
        key=digest([run_id,request['idempotency_key']])[:32];directory=task_dir(key)
        input_hash=fingerprint(run);request_hash=digest(request)
        if (directory/'task.json').exists():
            old=read_json(directory/'task.json')
            if old['request_hash']!=request_hash or old['input_hash']!=input_hash:raise ValueError('Task key belongs to different inputs')
            if old['status']=='succeeded':verify_refs(old['artifacts'])
            return public_task(old)
        assert_idle(run)
        task={'schema':'scvideo.studio-task.v1','id':key,'run_id':run_id,'operation':op,'request':request,
              'dispatch':'manual' if manual_only else 'automatic',
              'request_hash':request_hash,'input_hash':input_hash,'status':'pending','created_at':stamp(),
              'updated_at':stamp(),'error':'','artifacts':[],'media':[],'input_refs':input_refs(run)}
        directory.mkdir(parents=True,exist_ok=True)
        if op=='tts-group':
            count=request.get('candidates',1)
            if isinstance(count,bool) or not isinstance(count,int) or not 1<=count<=4:raise ValueError('Use 1–4 candidates')
            if request.get('group_id') is None:raise ValueError('Explicit voice group required')
            if not run.get('voice_plan_review') or run['voice_plan_review']['decision']!='approved':raise ValueError('Review the voice plan before generating')
            if run['budget_usd']<=0:raise ValueError('Paid generation is disabled; explicit human budget review required')
            work=directory/'work';workflow.snapshot_episode(episode(run),work)
            groups=read_json(work/'production/performance-groups.json')['groups']
            group=next((g for g in groups if g['id']==request['group_id']),None)
            if not group:raise ValueError('Unknown performance group')
            if len(group['line_ids'])==1:_,requests=line_jobs(work,group['line_ids'],count)
            else:_,requests=performance_jobs(work,group['id'],count)
            task.update(work=work.relative_to(ROOT).as_posix(),group=group,voice_requests=requests,
                        snapshot_refs=[file_ref(p) for p in sorted(work.rglob('*')) if p.is_file()])
        elif 'group_id' in request or 'candidates' in request:raise ValueError('Voice options only apply to tts-group')
        elif op in ('compile','render','mux','preview','build'):
            folder,cfg,script,lines=load_project(episode(run));selected=read_json(folder/'selections.json')
            if set(selected)!={l['id'] for l in lines}:raise ValueError('Every line needs selected audio before compiling')
            if not run['source_import']:
                for lid,selection in selected.items():
                    if selection.get('approved') is True:continue
                    proof=run.get('inherited_voice_reviews',{}).get(lid)
                    if not proof or proof['sha256']!=selection['sha256']:raise ValueError('Every selected voice requires review or unchanged completed-video provenance')
                    verify_refs([proof['final']])
            legacy=workflow.submit({'schema':'scvideo.job-request.v1','episode':run['episode'],'operation':'compile' if op in ('build','preview') else op,
                                    'idempotency_key':'studio_'+key})
            task['legacy_job_id']=legacy['id']
        else:
            videos=[]
            for p in (STATE/'tasks').glob('*/task.json'):
                old=read_json(p)
                if old['run_id']==run_id and old['operation'] in ('mux','preview','build') and old['status']=='succeeded' and old['input_hash']==input_hash:
                    videos.extend(a for a in old['artifacts'] if a['kind']=='video')
            if not videos:raise ValueError('No successful current mux result to verify')
            task['video']=videos[-1]
        atomic(directory/'task.json',task)
        record(run,'task_submitted',{'task_id':key,'operation':op,'input_hash':input_hash})
        return public_task(task)


def public_task(task):
    value={k:v for k,v in task.items() if k not in ('input_refs','snapshot_refs','voice_requests','work','artifacts','video')}
    if task['operation'] in ('build','preview','mux','verify_draft'):
        value['current_inputs']=task['input_hash']==fingerprint(load_run(task['run_id']))
    return value


def reject_voice(run_id,request,source):
    strict(request,{'candidate_id','note','decision_reference'},'voice rejection',('candidate_id',))
    with editing(run_id) as run:
        path=run_dir(run_id)/'candidates'/f'{identifier(request["candidate_id"])}.json'
        candidate=read_json(path)
        if candidate['run_id']!=run_id:raise ValueError('Candidate owner mismatch')
        if candidate['status']=='selected':raise ValueError('Choose a replacement instead of deleting an existing reviewed selection')
        candidate['status']='rejected';atomic(path,candidate)
        record(run,'voice_group_review',{'candidate_id':candidate['id'],'decision':'rejected','source':source,'note':request.get('note',''),
                                        'decision_reference':request.get('decision_reference')})
        return {'rejected':candidate['id']}


def verify_draft(run,task):
    verify_refs([task['video']]);tools=read_json(ROOT/'.local/toolchain.json');video=scoped(task['video']['path'])
    probe=json.loads(subprocess.check_output([tools['ffprobe'],'-v','error','-count_frames','-show_streams','-show_format','-of','json',str(video)],env=local_env()))
    streams=probe['streams'];visual=next((s for s in streams if s['codec_type']=='video'),None)
    audio=next((s for s in streams if s['codec_type']=='audio'),None)
    if not visual or not audio:raise ValueError('Draft must contain both video and audio')
    timeline=workflow.state(episode(run))['timeline']
    if (visual['width'],visual['height'])!=(1920,1080) or int(visual['nb_read_frames'])!=timeline['total_frames']:
        raise ValueError('Draft frame count or resolution differs from current timeline')
    from fractions import Fraction
    if Fraction(visual['r_frame_rate'])!=Fraction(timeline['fps']):raise ValueError('Draft FPS mismatch')
    expected=float(Fraction(timeline['total_frames'],1)/Fraction(timeline['fps']))
    if abs(float(probe['format']['duration'])-expected)>.12:raise ValueError('Draft duration mismatch')
    subprocess.run([tools['ffmpeg'],'-v','error','-i',str(video),'-f','null','-'],check=True,env=local_env(),capture_output=True)
    policy=verify_policy()
    report={'schema':'scvideo.draft-verification.v1','pass':True,'run_id':run['id'],'input_hash':task['input_hash'],
            'video':task['video'],'frames':timeline['total_frames'],'duration_seconds':expected,
            'resolution':[1920,1080],'full_decode':True,'protected_files':len(policy['protected_files']),
            'checks':['Video/audio present','Current frame count and FPS','Current full input fingerprint','Full media decode','Original protected control hashes'],
            'limits':['No automatic character/performance approval. Review actual playback.',
                      'Scene-specific visual QA is separate; this report does not claim every gesture or subtitle is visually correct.']}
    output=task_dir(task['id'])/'verification.json';atomic(output,report)
    return file_ref(output)|{'kind':'verification'}


def execute(task_id):
    directory=task_dir(task_id)
    with locked(directory/'execute-lock'):
        task=read_json(directory/'task.json')
        if task['status']=='succeeded':verify_refs(task['artifacts']);return public_task(task)
        if task['status']!='pending':raise ValueError('No automatic retry of failed/interrupted/unknown tasks')
        run=load_run(task['run_id']);verify_refs(task['input_refs'])
        if fingerprint(run)!=task['input_hash']:raise ValueError('Production changed after submission')
        source_ready(run)
        task.update(status='running',updated_at=stamp(),pid=os.getpid());atomic(directory/'task.json',task)
        try:
            if task['operation']=='tts-group':
                verify_refs(task['snapshot_refs'])
                work=scoped(task['work']);synthesize(work,task['voice_requests'],budget_folder=episode(run))
                for request in task['voice_requests']:
                    path=scoped(request['path'],work);metadata=read_json(path.with_suffix('.json'));audio=file_ref(path)
                    candidate_id=digest([task_id,request['key'],audio['sha256']])[:32]
                    candidate={'id':candidate_id,'run_id':run['id'],'task_id':task_id,'group':task['group'],
                               'voice_subject':voice_subject(run),'audio':audio,'model':request['model'],
                               'reference_id':request['reference_id'],'text':request['text'],
                               'metadata':file_ref(path.with_suffix('.json')),'status':'unreviewed'}
                    atomic(run_dir(run['id'])/'candidates'/f'{candidate_id}.json',candidate)
                    task['artifacts'].extend([audio|{'kind':'unreviewed_voice'},candidate['metadata']|{'kind':'voice_metadata'}])
                    task['media'].append(media(run['id'],path,'voice',candidate_id))
            elif task['operation']=='verify_draft':
                artifact=verify_draft(run,task);task['artifacts']=[artifact]
                task['media']=[media(run['id'],scoped(artifact['path']),'verification')]
            elif task['operation'] in ('build','preview'):
                task['steps']=[]
                for op in ('compile','render','mux'):
                    source_ready(load_run(run['id']))
                    if fingerprint(load_run(run['id']))!=task['input_hash']:raise ValueError('Build inputs changed between stages')
                    task['stage']=op;task['updated_at']=stamp();atomic(directory/'task.json',task)
                    if op=='compile':legacy_id=task['legacy_job_id']
                    else:
                        legacy_id=workflow.submit({'schema':'scvideo.job-request.v1','episode':run['episode'],'operation':op,
                                                   'idempotency_key':'studio_'+task_id+'_'+op})['id']
                    completed=workflow.run(legacy_id);task['artifacts'].extend(completed['artifacts'])
                    task['steps'].append({'operation':op,'legacy_job_id':legacy_id,'status':'succeeded'})
                    atomic(directory/'task.json',task)
                video=next(a for a in reversed(task['artifacts']) if a['kind']=='video')
                task['video']=video;task['stage']='verify_draft';atomic(directory/'task.json',task)
                task['artifacts'].append(verify_draft(run,task))
                task['media']=[media(run['id'],scoped(a['path']),a['kind']) for a in task['artifacts']]
            else:
                legacy=workflow.run(task['legacy_job_id']);task['artifacts']=legacy['artifacts']
                task['media']=[media(run['id'],scoped(a['path']),a['kind']) for a in task['artifacts']]
            task.update(status='succeeded')
        except BaseException as exc:
            task.update(status='unknown' if task['operation']=='tts-group' else 'interrupted' if isinstance(exc,KeyboardInterrupt) else 'failed',
                        error='Provider result unknown; reconcile before a new paid attempt.' if task['operation']=='tts-group' else str(exc)[:1200])
            raise
        finally:
            task['updated_at']=stamp();atomic(directory/'task.json',task)
        return public_task(task)


def candidates(run_id):
    run=load_run(run_id);result=[];selected=read_json(episode(run)/'selections.json')
    for p in (run_dir(run_id)/'candidates').glob('*.json'):
        c=read_json(p);verify_refs([c['audio']]);rate,count,_=read_pcm(scoped(c['audio']['path']))
        result.append({k:v for k,v in c.items() if k not in ('audio','metadata')}|{
            'sample_rate':rate,'samples':count,'duration_seconds':count/rate,
            'current_selection':all(selected.get(lid,{}).get('source_sha256')==c['audio']['sha256'] for lid in c['group']['line_ids']),
            'media':media(run_id,scoped(c['audio']['path']),'voice',c['id'])})
    return result


def select_voice(run_id,request,source):
    strict(request,{'candidate_id','cuts','note','decision_reference'},'voice review',('candidate_id',))
    with editing(run_id) as run:
        assert_idle(run);source_ready(run)
        c=read_json(run_dir(run_id)/'candidates'/f'{identifier(request["candidate_id"])}.json')
        if c['run_id']!=run_id or c['voice_subject']!=voice_subject(run):raise ValueError('Candidate belongs to different voice inputs')
        if c['status']=='rejected':raise ValueError('Rejected candidate cannot be silently selected')
        verify_refs([c['audio'],c['metadata']]);path=scoped(c['audio']['path']);rate,count,_=read_pcm(path)
        with wave.open(str(path),'rb') as wav:params=wav.getparams();pcm=wav.readframes(count)
        if rate!=48000 or params.sampwidth!=2 or params.nchannels!=1:raise ValueError('Use 48k PCM16 mono candidates')
        ids=c['group']['line_ids'];cuts=request.get('cuts')
        if len(ids)==1 and cuts is None:cuts=[{'line_id':ids[0],'start_sample':0,'end_sample':count}]
        if not isinstance(cuts,list) or len(cuts)!=len(ids):raise ValueError('Explicit sample cuts required for every group line')
        end=0
        for lid,cut in zip(ids,cuts):
            strict(cut,{'line_id','start_sample','end_sample'},'sample cut',('line_id','start_sample','end_sample'))
            if cut['line_id']!=lid or type(cut['start_sample']) is not int or type(cut['end_sample']) is not int or cut['start_sample']!=end or not end<cut['end_sample']<=count:
                raise ValueError('Cuts must cover ordered continuous samples without gaps or overlap')
            end=cut['end_sample']
        if end!=count:raise ValueError('Cut plan must preserve the whole original performance')
        folder=episode(run);selections=read_json(folder/'selections.json');outputs=[]
        original=folder/'audio/sources'/f'{c["id"]}.wav';original.parent.mkdir(parents=True,exist_ok=True)
        if original.exists() and file_ref(original)['sha256']!=c['audio']['sha256']:raise ValueError('Preserved source differs')
        if not original.exists():shutil.copy2(path,original)
        pieces=[]
        for cut in cuts:
            lid=cut['line_id'];a=cut['start_sample'];b=cut['end_sample'];part=pcm[a*2:b*2];pieces.append(part)
            output=folder/'audio/selected'/f'{lid}_{c["id"]}.wav';output.parent.mkdir(parents=True,exist_ok=True)
            if output.exists():
                with wave.open(str(output),'rb') as w:
                    if w.readframes(w.getnframes())!=part:raise ValueError('Reviewed audio file changed')
            else:
                with wave.open(str(output),'wb') as w:w.setparams(params);w.writeframes(part)
            selections[lid]={'path':output.relative_to(folder).as_posix(),'sha256':file_ref(output)['sha256'],'approved':True,
                             'review_status':'human_selected','model':c['model'],'approval_source':source,
                             'performance_source':original.relative_to(folder).as_posix(),'source_sha256':c['audio']['sha256'],'source_samples':[a,b]}
            outputs.append(file_ref(output))
        if b''.join(pieces)!=pcm:raise ValueError('Sample split did not preserve original audio')
        atomic(folder/'selections.json',selections)
        event=record(run,'voice_group_review',{'candidate_id':c['id'],'decision':'approved','source':source,
                      'subject':c['audio'],'cut_plan':cuts,'outputs':outputs,'note':request.get('note',''),
                      'decision_reference':request.get('decision_reference')})
        c.update(status='selected',review_id=event['id']);atomic(run_dir(run_id)/'candidates'/f'{c["id"]}.json',c)
        run.update(status='voices_selected',version=run['version']+1);save_run(run)
        return public_run(run)


def approve_video(run_id,request,source):
    strict(request,{'verification_task_id','decision','note','decision_reference'},'completed-video review',('verification_task_id','decision'))
    with editing(run_id) as run:
        assert_idle(run);task=read_json(task_dir(request['verification_task_id'])/'task.json')
        if request['decision']=='approved' and run.get('orchestration'):
            source_ready(run)
            stage=run.get('staging_review')
            if not stage or stage['decision']!='approved' or stage['subject']!=fingerprint(run):
                raise ValueError('Current workflow preview approval is required before finalizing')
        if task['run_id']!=run_id or task['operation'] not in ('verify_draft','build') or task['status']!='succeeded':raise ValueError('Successful draft verification required')
        if task['input_hash']!=fingerprint(run):raise ValueError('Video review targets stale inputs')
        verify_refs(task['artifacts']);verification=next(a for a in task['artifacts'] if a['kind']=='verification')
        report=read_json(scoped(verification['path']))
        if request['decision'] not in ('approved','rejected'):raise ValueError('Unknown decision')
        event=record(run,'completed_video_review',{'decision':request['decision'],'subject':report['video'],
                      'source':source,'note':request.get('note',''),'verification':verification,
                      'decision_reference':request.get('decision_reference')})
        if request['decision']=='approved':
            folder=episode(run);dest=folder/'output/workflow-final.mp4';dest.parent.mkdir(parents=True,exist_ok=True)
            verify_refs([report['video']])
            if dest.exists():raise ValueError('Final destination exists; inspect instead of overwriting')
            shutil.copy2(scoped(report['video']['path']),dest)
            atomic(folder/'FINAL.json',{'schema':'scvideo.studio-final.v1','status':'final','user_approved':True,
                   'video':dest.relative_to(folder).as_posix(),'sha256':file_ref(dest)['sha256'],
                   'frames':report['frames'],'duration_seconds':report['duration_seconds'],'resolution':report['resolution'],
                   'approval':event,'verification':verification,'input_hash':task['input_hash']})
            run.update(status='final',final_media=media(run_id,dest,'video','Final'))
        else:run['status']='video_rejected'
        save_run(run);return public_run(run)


def worker_once():
    for path in sorted((STATE/'tasks').glob('*/task.json')):
        task=read_json(path)
        if task.get('dispatch')=='manual':continue
        if task['status']!='pending':continue
        try:execute(task['id'])
        except Exception:
            # Details are persisted in task.json; no provider secrets in logs.
            current=read_json(path)
            if current['status']=='pending':
                current.update(status='failed',error='Preflight rejected; inspect pinned inputs',updated_at=stamp());atomic(path,current)
        return True
    return False
