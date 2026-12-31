"""Read-only, hash-bound review material for agents and ordinary media players."""
from . import production,tasks
from .store import (ROOT,episode,load_run,public_run,run_dir,read_json,scoped,
                    fingerprint,script_subject,voice_subject,verify_refs)


def local_file(ref):
    try:
        verify_refs([ref]);path=scoped(ref['path'])
        return dict(ref,absolute_path=str(path),valid=True)
    except (ValueError,FileNotFoundError):
        return {'path':ref['path'],'valid':False,'error':'Artifact is unavailable or changed; do not approve it'}


def review_packet(run_id):
    from ..orchestration.runtime import status
    run=load_run(run_id);flow=status(run_id);doc=production.document(run)
    subject=script_subject(run) if run['has_draft'] else None
    history=[read_json(p) for p in sorted((run_dir(run_id)/'history').glob('*.json'))]
    review=next((r for r in reversed(history) if r['kind']=='ai_review' and r['subject']==subject),None)
    task_list=[]
    for path in (tasks.STATE/'tasks').glob('*/task.json'):
        task=read_json(path)
        if task['run_id']!=run_id:continue
        item=tasks.public_task(task)
        item['files']=[local_file(ref) for ref in task['artifacts']]
        task_list.append(item)
    task_list.sort(key=lambda t:t['created_at'],reverse=True)
    candidates=[]
    if run['has_draft']:
        for item in tasks.candidates(run_id):
            original=read_json(run_dir(run_id)/'candidates'/f'{item["id"]}.json')
            candidates.append(dict(item,file=local_file(original['audio'])))
    selected=[]
    for lid,selection in (doc['selections'] if doc else {}).items():
        path=scoped(selection['path'],episode(run))
        ref={'path':path.relative_to(ROOT).as_posix(),'sha256':selection['sha256'],'bytes':path.stat().st_size if path.exists() else 0}
        selected.append({'line_id':lid,'selection':selection,'file':local_file(ref)})
    wait=flow.get('wait') or {};kind=wait.get('kind');request=None;action=None
    if kind in ('script_review','voice_budget'):
        action='script-review';request={'subject':subject,'decision':None,'max_tts_usd':run['budget_usd'],'note':'','decision_reference':None}
    elif kind=='voice_review':
        action='voice-review';request={'candidate_id':None,'cuts':None,'note':'','decision_reference':None}
    elif kind=='staging_review':
        action='staging-review';request={'subject':wait['subject'],'preview_task_id':wait['preview_task_id'],
                                         'decision':None,'note':'','decision_reference':None}
    elif kind=='final_review':
        action='video-review';request={'verification_task_id':wait['task_id'],'decision':None,'note':'','decision_reference':None}
    return {'schema':'scvideo.agent-review-packet.v1','run':public_run(run),'flow':flow,
            'subjects':{'script':subject,'voice_plan':voice_subject(run) if doc else None,'production':fingerprint(run)},
            'document':doc,'current_ai_review':review,'candidates':candidates,'selected_audio':selected,'tasks':task_list,
            'next_review':{'action':action,'request_template':request},
            'instructions':['Show the actual relevant script/audio/video to the user before relaying their decision.',
                            'Local file paths are inside sc; invalid artifacts must not be presented as verified.',
                            'A reviewer token and decision reference record authorization/provenance, not proof that a human watched or listened.',
                            'Agent assessments are advisory and must not be relabeled as human approvals.']}
