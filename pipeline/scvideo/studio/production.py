from __future__ import annotations
import copy
import re
import secrets
import shutil
from pathlib import Path

from .store import *
from ..characters import writing_context, materialize_actor
from ..cast import load_cast, scene_context, capability_gaps
from ..project import load_project
from ..contracts import validate_native
from ..workflow import snapshot_episode

TEMPLATE=ROOT/'episodes/halloween-twins-native'


def catalog():
    status=read_json(ROOT/'characters/production-status.json')['characters'];characters={}
    for cid,c in status.items():
        preset=read_json(scoped(c['stage_template']))['actor'];cap=read_json(scoped(c['capabilities']))
        characters[cid]={'name':c['name'],'poses':list(preset['poses']),
                         'gestures':[n for n in ('yes','no') if n in cap['animations']],
                         'new_voice_review':c['new_voice_performance_review']}
    cast={}
    for cid,entry in load_cast().items():
        cast[cid]={'name':entry['display_name'],'kind':entry['kind'],
                   'production_registry':entry['production_registry'],
                   'writing':entry['writing']['status'],'visual':entry['visual']['status'],
                   'voice':entry['voice']['status'],
                   'capability_gaps':capability_gaps([cid])}
    return {'characters':characters,'cast':cast,'templates':['blank','halloween-final'],
            'reference_scene':read_json(TEMPLATE/'production/scene-state.json'),
            'reference_quote':(TEMPLATE/'reading.original.ja.txt').read_text(encoding='utf8').strip(),
            'backgrounds':['283-office'],'music':['air-usaf'],
            'capabilities':{'multiple_backgrounds':False,'fullscreen_still':False,'portrait_image_replacement':False,
                            'music_source_offset':False,'partial_native_render':False,
                            'writing_only_cast':True}}


def create_run(request,parent=None):
    safe_json(request)
    contract('studio-run.v1',request)
    strict(request,{'schema','idempotency_key','title','characters','scene','brief','locked_quotes','template'},'run',
           ('schema','idempotency_key','title','characters','scene','brief'))
    if request['schema']!='scvideo.studio-run.v1':raise ValueError('Unsupported run schema')
    if not re.fullmatch('[A-Za-z0-9_-]{1,80}',request['idempotency_key']):raise ValueError('Invalid idempotency key')
    if not isinstance(request['title'],str) or not 1<=len(request['title'])<=120:raise ValueError('Title required')
    if not isinstance(request['brief'],str) or not 1<=len(request['brief'])<=12000:raise ValueError('Brief required')
    ids=request['characters']
    if not isinstance(ids,list) or not 1<=len(ids)<=4:raise ValueError('Select 1–4 explicit characters')
    cast=load_cast()
    unknown=[cid for cid in ids if cid not in cast]
    if unknown:raise ValueError('Unknown character ID: '+','.join(unknown))
    scene_context(ids,request['scene'])
    production_ids=[cid for cid in ids if cast[cid]['production_registry']]
    gaps=capability_gaps(ids)
    quotes=request.get('locked_quotes',[])
    if not isinstance(quotes,list) or any(not isinstance(q,str) or not q or len(q)>12000 for q in quotes):raise ValueError('Invalid locked quotations')
    kind=request.get('template','blank')
    if kind not in ('blank','halloween-final'):raise ValueError('Unknown template')
    key=digest(['studio',request['idempotency_key']])[:32];directory=run_dir(key)
    request_hash=digest([request,parent['id'] if parent else None])
    with locked(directory/'create-lock'):
        if (directory/'run.json').exists():
            old=load_run(key)
            if old['request_fingerprint']!=request_hash:raise ValueError('Idempotency key belongs to different run inputs')
            return public_run(old)
        folder=scoped(EPISODES/key)
        if folder.exists():raise ValueError('Partial creation exists; inspect before recovery')
        source=episode(parent) if parent else TEMPLATE if kind=='halloween-final' else None
        if source:
            source_cfg=read_json(source/'project.json')
            if gaps:raise ValueError('Template production requires registered voice and native visual for every character')
            if set(source_cfg['actors'])!=set(ids):raise ValueError('Template cast differs; start a blank project for a new cast')
            if source==TEMPLATE:
                final=read_json(source/'FINAL.json')
                if file_ref(scoped(final['video'],source))['sha256']!=final['sha256']:raise ValueError('Approved template changed')
                if request['scene']!=read_json(TEMPLATE/'production/scene-state.json'):raise ValueError('Approved reference requires its original scene; fork to change it')
            snapshot_episode(source,folder)
            # Historical approval and provider accounting belong to the source.
            for name in ('final-review.json','cleanup-migration.json','provider-requests.json'):
                (folder/'production'/name).unlink(missing_ok=True)
            cfg=read_json(folder/'project.json');cfg.update(title=request['title'],output_name='workflow-draft',script_approved=False)
            cfg.pop('script_approval_source',None)
            source_import=source==TEMPLATE
            if source_import:
                quotes=[(TEMPLATE/'reading.original.ja.txt').read_text(encoding='utf8').strip()]
            has_draft=True
        else:
            cfg=read_json(TEMPLATE/'project.json')
            cfg.update(title=request['title'],actors={},events=[],music=[],script_approved=False,preroll_frames=0,
                       target_frames=60,output_name='workflow-draft')
            cfg.pop('quote_file',None);cfg.pop('script_approval_source',None)
            for name in ('assets/283background.jpeg','assets/ui/text-frame-001.png'):
                dest=scoped(name,folder);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(TEMPLATE/name,dest)
            for i,cid in enumerate(production_ids):
                cfg['actors'][cid]=materialize_actor(cid,folder,stage_x=568 if len(production_ids)==1 else 250+636*i/max(1,len(production_ids)-1))
                cfg['actors'][cid]['color']='#a080b0'
            atomic(folder/'selections.json',{});atomic(folder/'overrides.json',{});atomic(folder/'performance.json',{})
            atomic(folder/'production/performance-groups.json',{'schema':'scvideo.performance-groups.v1','groups':[]})
            has_draft=False;source_import=False
        voices=read_json(folder/'voices.json') if (folder/'voices.json').exists() else {
            'schema':'scvideo.voices.v1','provider':'fish_audio','model':'drama-3','temperature':.7,'top_p':.7,'cache_revision':1,
            'actors':{cid:{'reference_id':read_json(ROOT/'characters'/cid/'voice.json')['reference_id'],
                           'status':'registered_unreviewed_for_new_performance','source':'registered attributed voice'} for cid in production_ids}}
        voices['paid_usage']={'enabled':False,'authorization':'No new paid synthesis authorized','max_usd':0,
                              'conservative_usd_per_million_bytes':50}
        atomic(folder/'voices.json',voices);atomic(folder/'project.json',cfg)
        if not source_import:atomic(folder/'production/scene-state.json',request['scene'])
        run={'schema':'scvideo.studio-record.v1','id':key,'request_fingerprint':request_hash,'title':request['title'],
             'characters':ids,'brief':request['brief'],'locked_quotes':quotes,'episode':folder.relative_to(ROOT).as_posix(),
             'created_at':stamp(),'updated_at':stamp(),'version':1,'status':'draft' if has_draft else 'needs_script',
             'has_draft':has_draft,'source_import':source_import,'script_review':None,'voice_plan_review':None,
             'ai_review':None,'parent':parent['id'] if parent else None,'budget_usd':0,
             'capability_gaps':gaps,'production_ready':not gaps}
        run['inherited_voice_reviews']=copy.deepcopy(parent.get('inherited_voice_reviews',{})) if parent else {}
        if source_import:
            run['source_approval']={'scope':'unchanged script and selected voices in an approved completed-video reference',
                                    'final':file_ref(TEMPLATE/'FINAL.json'),'script':file_ref(folder/'episode.draft.json')}
            final_ref=file_ref(TEMPLATE/'FINAL.json')
            run['inherited_voice_reviews']={lid:{'kind':'source_completed_video','final':final_ref,'sha256':sha}
                                            for lid,sha in final['selected_audio_sha256'].items()}
        atomic(directory/'brief.json',request);atomic(directory/'run.json',run)
        if has_draft:load_project(folder)
        record(run,'created',{'template':kind,'source_import':source_import,'parent':run['parent']})
        return public_run(run)


def context(run_id):
    run=load_run(run_id);scene=read_json(episode(run)/'production/scene-state.json')
    result=scene_context(run['characters'],scene)
    result.update(brief=run['brief'],locked_quotes=run['locked_quotes'],version=run['version'],
                  writing_prompts=read_json(ROOT/'characters/writing-prompts.json'),capabilities=catalog()['capabilities'],
                  capability_gaps=run.get('capability_gaps',capability_gaps(run['characters'])))
    return result


def document(run):
    if not run['has_draft']:return None
    folder=episode(run)
    return {'script':read_json(folder/'episode.draft.json'),'groups':read_json(folder/'production/performance-groups.json'),
            'performances':read_json(folder/'performance.json'),'selections':read_json(folder/'selections.json'),
            'voices':{k:v for k,v in read_json(folder/'voices.json').items() if k!='paid_usage'},
            'project':read_json(folder/'project.json')}


def save_draft(run_id,request):
    contract('studio-draft.v1',request)
    strict(request,{'base_version','document'},'draft',('base_version','document'))
    with editing(run_id) as run:
        assert_idle(run)
        if request['base_version']!=run['version']:raise ValueError('Stale draft version')
        if run['script_review'] and run['script_review']['decision']=='approved':raise ValueError('Approved script is immutable; fork a revision')
        doc=request['document'];strict(doc,{'lines','groups','state_after'},'writing document',('lines',))
        lines=doc['lines']
        if not isinstance(lines,list) or not 1<=len(lines)<=200:raise ValueError('Use 1–200 lines')
        cfg=read_json(episode(run)/'project.json');converted=[];line_ids=[]
        old_doc=document(run)
        old_lines={l['id']:l for s in old_doc['script']['scenes'] for l in s['lines']} if old_doc else {}
        for line in lines:
            strict(line,{'id','speaker','status','text_ja','text_zh','kind','direction','cue','pre_ms','post_ms'},'line',('id','speaker','text_ja','text_zh'))
            lid=line['id']
            if not isinstance(lid,str) or not re.fullmatch('[A-Za-z0-9_-]{1,60}',lid) or lid in line_ids:raise ValueError('Invalid/duplicate line ID')
            line_ids.append(lid)
            if line['speaker'] not in run['characters']:raise ValueError('Unknown speaker')
            if line['speaker'] not in cfg['actors']:
                raise ValueError(line['speaker']+' has no verified native visual; writing-only characters cannot enter production staging')
            for field in ('text_ja','text_zh'):
                if not isinstance(line[field],str) or not 1<=len(line[field])<=3000:raise ValueError('Invalid dialogue text')
            if any(mark in line['text_ja'] for mark in ('[',']','<','>')):raise ValueError('Voice tags belong in cues, not spoken dialogue')
            kind=line.get('kind','dialogue')
            if kind not in ('dialogue','verbatim_reading'):raise ValueError('Unsupported line kind')
            direction=line.get('direction',{})
            strict(direction,{'addressed_to','audience','intent','importance'},'creative direction')
            if direction.get('addressed_to') and direction['addressed_to'] not in run['characters']+['audience']:
                raise ValueError('Addressee not in explicit scene')
            if any(cid not in run['characters'] for cid in direction.get('audience',[])):raise ValueError('Unknown audience member')
            previous=old_lines.get(lid,{})
            d=copy.deepcopy(previous.get('direction',{})) if previous.get('speaker')==line['speaker'] else {}
            d.update({k:v for k,v in direction.items() if k!='intent'})
            if 'intent' in direction:d['notes']=str(direction['intent'])[:1000]
            actor=cfg['actors'][line['speaker']];d.setdefault('face_semantic',actor['initial_pose']);d.setdefault('body_pose',actor['initial_body'])
            converted.append({'id':lid,'speaker':line['speaker'],'status':'draft','text_ja':line['text_ja'],
                              'text_zh':line['text_zh'],'kind':kind,'direction':d,
                              'pre_ms':bounded(line.get('pre_ms',0),'pre_ms',0,3000),
                              'post_ms':bounded(line.get('post_ms',180),'post_ms',0,3000)})
            if previous.get('text_ja')==line['text_ja'] and 'tts_text_ja' in previous:converted[-1]['tts_text_ja']=previous['tts_text_ja']
        if sum(len(l['text_ja']) for l in converted)>40000:raise ValueError('Script exceeds bounded size')
        quoted=''.join(l['text_ja'] for l in converted if l['kind']=='verbatim_reading')
        if quoted!=''.join(run['locked_quotes']):raise ValueError('Locked reading differs from the requested original')
        groups=doc.get('groups',[{'id':l['id'],'line_ids':[l['id']]} for l in converted])
        if not isinstance(groups,list) or not groups:raise ValueError('Performance groups required')
        covered=[];group_ids=[];performances={}
        for group in groups:
            strict(group,{'id','line_ids','text'},'performance group',('id','line_ids'))
            gid=group['id']
            if not isinstance(gid,str) or not re.fullmatch('[A-Za-z0-9_-]{1,60}',gid) or gid in group_ids:raise ValueError('Invalid/duplicate group ID')
            group_ids.append(gid);members=group['line_ids']
            if not isinstance(members,list) or not members or any(lid not in line_ids for lid in members):raise ValueError('Unknown group line')
            indexes=[line_ids.index(lid) for lid in members]
            if indexes!=list(range(indexes[0],indexes[0]+len(indexes))):raise ValueError('Group lines must be consecutive')
            chosen=[converted[i] for i in indexes]
            if len({l['speaker'] for l in chosen})!=1:raise ValueError('A performance group must use one speaker')
            body=''.join(l['text_ja'] for l in chosen);text=group.get('text',body)
            if not isinstance(text,str) or len(text)>50000:raise ValueError('Invalid group text')
            stripped=re.sub(r'\s+','',re.sub(r'\[[^\]]*\]','',text))
            if stripped!=re.sub(r'\s+','',body):raise ValueError('Group performance changes spoken words')
            performances[gid]={'lines':members,'text':text};covered+=members
        if len(covered)!=len(set(covered)) or set(covered)!=set(line_ids):raise ValueError('Groups must partition the script')
        folder=episode(run);selections=read_json(folder/'selections.json')
        old_groups=read_json(folder/'performance.json');keep={}
        if old_doc:
            for group in old_doc['groups']['groups']:
                if group['id'] not in old_groups:
                    old_groups[group['id']]={'lines':group['line_ids'],'text':''.join(old_lines[lid]['text_ja'] for lid in group['line_ids'])}
        cues={}
        for l in lines:
            cue=l.get('cue','')
            if not isinstance(cue,str) or len(cue)>240 or '[' in cue or ']' in cue:raise ValueError('Use plain concise voice direction')
            if cue:cues[l['id']]='['+cue+']'
        old_voice=read_json(folder/'voices.json')
        for gid,group in performances.items():
            same=old_groups.get(gid)==group and all(
                lid in old_lines and old_lines[lid]['text_ja']==next(l['text_ja'] for l in converted if l['id']==lid)
                and old_lines[lid]['speaker']==next(l['speaker'] for l in converted if l['id']==lid)
                and old_voice.get('line_cues',{}).get(lid,'')==cues.get(lid,'') for lid in group['lines'])
            if same:keep.update({lid:selections[lid] for lid in group['lines'] if lid in selections})
        # Preserve valid authored staging; dangling anchors must be fixed explicitly.
        if any(e['line'] not in line_ids for e in cfg.get('events',[])) or any(c['start_line'] not in line_ids or c['end_line'] not in line_ids for c in cfg.get('music',[])):
            raise ValueError('Existing staging references removed lines; clear staging explicitly before replacing the script')
        cfg['script_approved']=False;cfg.pop('script_approval_source',None)
        if run['locked_quotes']:cfg['quote_file']='reading.original.ja.txt'
        else:cfg.pop('quote_file',None)
        script={'schema':'sc.pilot.script.draft.v1','fps':cfg['fps'],'actors':run['characters'],
                'planning':{'status':'workflow writing intermediate converted; no automatic approval','state_after':doc.get('state_after','')},
                'scenes':[{'id':'scene1','lines':converted}]}
        if run['locked_quotes']:(folder/'reading.original.ja.txt').write_text(quoted,encoding='utf8')
        atomic(folder/'episode.draft.json',script);atomic(folder/'project.json',cfg);atomic(folder/'selections.json',keep)
        atomic(folder/'overrides.json',{});atomic(folder/'performance.json',performances)
        atomic(folder/'production/performance-groups.json',{'schema':'scvideo.performance-groups.v1','groups':[{'id':g['id'],'line_ids':g['line_ids']} for g in groups]})
        old_voice['line_cues']=cues;atomic(folder/'voices.json',old_voice)
        load_project(folder)
        run.update(has_draft=True,source_import=False,status='needs_ai_review',ai_review=None,script_review=None,voice_plan_review=None,version=run['version']+1)
        run['inherited_voice_reviews']={lid:proof for lid,proof in run.get('inherited_voice_reviews',{}).items() if lid in keep and proof['sha256']==keep[lid]['sha256']}
        save_run(run);record(run,'draft_saved',{'subject':script_subject(run),'reused_selected_lines':list(keep)})
        return public_run(run)


def save_ai_review(run_id,request):
    strict(request,{'subject','issues','model','summary'},'AI review',('subject','issues','model'))
    with editing(run_id) as run:
        if request['subject']!=script_subject(run):raise ValueError('Review targets a stale script')
        lines={l['id'] for s in document(run)['script']['scenes'] for l in s['lines']}
        if not isinstance(request['issues'],list) or len(request['issues'])>200:raise ValueError('Invalid issues')
        for issue in request['issues']:
            strict(issue,{'line_id','problem','evidence','severity','suggested_ja','suggested_zh','meaning_changed'},'issue',('line_id','problem','evidence','severity'))
            if issue['line_id'] not in lines|{'global'} or issue['severity'] not in ('blocking','warning','note'):raise ValueError('Invalid issue target/severity')
        report=record(run,'ai_review',request)
        run.update(ai_review={'id':report['id'],'subject':request['subject'],'blocking':sum(i['severity']=='blocking' for i in request['issues'])},status='needs_script_review')
        save_run(run);return public_run(run)


def review_script(run_id,request,source):
    strict(request,{'subject','decision','note','override_ai','max_tts_usd','decision_reference'},'script review',('subject','decision'))
    with editing(run_id) as run:
        assert_idle(run)
        if request['subject']!=script_subject(run):raise ValueError('Approval targets a stale script')
        if request['decision'] not in ('approved','rejected'):raise ValueError('Unknown decision')
        if request['decision']=='approved':
            if not run['source_import'] and (not run['ai_review'] or run['ai_review']['subject']!=request['subject']):raise ValueError('Independent AI review required')
            if run['ai_review'] and run['ai_review']['blocking'] and not (request.get('override_ai') is True and request.get('note')):raise ValueError('Resolve AI issues or explicitly explain human override')
        maximum=bounded(request.get('max_tts_usd',run['budget_usd']),'TTS budget',0,100)
        if maximum<run['budget_usd']:raise ValueError('Budget cap cannot be lowered below its prior authorization in the same run')
        folder=episode(run);cfg=read_json(folder/'project.json');cfg['script_approved']=request['decision']=='approved'
        cfg['script_approval_source']='Explicit studio review bound to script hash';atomic(folder/'project.json',cfg)
        voice=read_json(folder/'voices.json')
        voice['paid_usage']={'enabled':maximum>0,'authorization':source+' script/voice-plan review' if maximum else 'Paid generation disabled',
                             'max_usd':maximum,'conservative_usd_per_million_bytes':50}
        atomic(folder/'voices.json',voice)
        event=record(run,'script_review',{'subject':request['subject'],'decision':request['decision'],'note':request.get('note',''),'source':source,'max_tts_usd':maximum,
                     'decision_reference':request.get('decision_reference')})
        run.update(script_review=event,voice_plan_review={'subject':voice_subject(run),'decision':request['decision']},budget_usd=maximum,
                   status='ready_for_voice' if request['decision']=='approved' else 'script_rejected')
        save_run(run);return public_run(run)


def staging(run_id,request):
    strict(request,{'base_version','events','music'},'staging',('base_version',))
    with editing(run_id) as run:
        assert_idle(run)
        if request['base_version']!=run['version']:raise ValueError('Stale staging version')
        folder=episode(run);cfg=read_json(folder/'project.json');new=copy.deepcopy(cfg)
        if 'events' in request:new['events']=request['events']
        if 'music' in request:
            cues=[]
            for cue in request['music']:
                strict(cue,{'id','asset_id','start_line','end_line','start_anchor','end_anchor','gain_db','fade_in_seconds','fade_out_seconds'},'music request',('id','asset_id','start_line','end_line'))
                if cue['asset_id']!='air-usaf':raise ValueError('Unknown music asset')
                bounded(cue.get('gain_db',-24),'music gain',-60,0)
                for field in ('fade_in_seconds','fade_out_seconds'):bounded(cue.get(field,0),field,0,10)
                cues.append({k:v for k,v in cue.items() if k!='asset_id'}|{'path':'assets/music/air-usaf.mp3','source_offset_seconds':0})
            new['music']=cues
        script=read_json(folder/'episode.draft.json') if run['has_draft'] else None
        if not script and (new.get('events') or new.get('music')):raise ValueError('Write a script before adding staging')
        if script:
            lines=[l for s in script['scenes'] for l in s['lines']];validate_native(folder,new,script,lines)
        if new.get('music') and not (folder/'assets/music/air-usaf.mp3').exists():
            dest=folder/'assets/music/air-usaf.mp3';dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(TEMPLATE/'assets/music/air-usaf.mp3',dest)
        atomic(folder/'project.json',new);run.update(version=run['version']+1,status='staging_updated');save_run(run)
        record(run,'staging_saved',{'project':file_ref(folder/'project.json')});return public_run(run)


def review_staging(run_id,request,source):
    strict(request,{'subject','decision','note','preview_task_id','decision_reference'},'staging review',
           ('subject','decision','preview_task_id'))
    with editing(run_id) as run:
        assert_idle(run)
        if request['decision'] not in ('approved','rejected'):raise ValueError('Unknown staging decision')
        if request['subject']!=fingerprint(run):raise ValueError('Staging review targets stale inputs')
        from .tasks import task_dir,source_ready
        source_ready(run)
        task=read_json(task_dir(request['preview_task_id'])/'task.json')
        if task['run_id']!=run_id or task['operation']!='preview' or task['status']!='succeeded' or task['input_hash']!=request['subject']:
            raise ValueError('Successful current video preview required')
        verify_refs(task['artifacts'])
        report=next(a for a in task['artifacts'] if a['kind']=='verification')
        if read_json(scoped(report['path'])).get('pass') is not True:raise ValueError('Verified preview required')
        event=record(run,'staging_review',{'subject':request['subject'],'decision':request['decision'],
                    'source':source,'note':request.get('note',''),'preview_task_id':task['id'],
                    'decision_reference':request.get('decision_reference')})
        run.update(staging_review=event,status='staging_approved' if request['decision']=='approved' else 'staging_rejected')
        save_run(run);return public_run(run)
