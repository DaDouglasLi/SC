"""Synthesize adjacent same-speaker lines as one continuous performance."""
import re
import hashlib
import wave
from .project import load_project, read_json, write_json, digest, scoped
from .fish import synthesize


def jobs(project,name,candidates=1):
    folder,cfg,_,lines=load_project(project)
    group=read_json(folder/cfg.get('performances','performance.json'))[name]
    selected=[next(l for l in lines if l['id']==i) for i in group['lines']]
    positions=[lines.index(l) for l in selected]
    if positions!=list(range(positions[0],positions[0]+len(positions))):
        raise ValueError('Performance lines must be consecutive')
    if len({l['speaker'] for l in selected})!=1:raise ValueError('Performance must have one speaker')
    stripped=re.sub(r'\s+','',re.sub(r'\[[^\]]*\]','',group['text']))
    if stripped!=''.join(l['text_ja'] for l in selected):raise ValueError('Performance differs from source words')
    voices=read_json(folder/cfg['voices']);speaker=selected[0]['speaker']
    if not re.fullmatch(r'[A-Za-z0-9_-]+',name):raise ValueError('Unsafe performance name')
    tasks=[]
    for candidate in range(1,candidates+1):
        task={'id':'G_'+name,'speaker':speaker,'provider':'fish_audio','model':voices['model'],
              'reference_id':voices['actors'][speaker]['reference_id'],'text':group['text'],
              'voice_status':'continuous_performance_unreviewed','source_lines':group['lines'],
              'candidate':candidate,'temperature':voices.get('temperature',.7),'top_p':voices.get('top_p',.7),
              'cache_revision':voices.get('cache_revision',1)}
        task['key']=digest(task)[:20];task['path']=f"audio/takes/{task['id']}_{task['key']}.wav";tasks.append(task)
    write_json(folder/'.build/tts-plan.json',tasks)
    write_json(folder/f'.build/tts-performance-{name}.json',tasks)
    return folder,tasks


def run(project,name,candidates=1):
    folder,tasks=jobs(project,name,candidates)
    return synthesize(folder,tasks)


def prepare(project):
    """Losslessly split one reviewed source performance on explicit frame boundaries."""
    folder,cfg,_,source_lines=load_project(project)
    manifest=folder/cfg.get('performance_edits','performance-edits.json')
    if not manifest.exists():return []
    selections=read_json(folder/'selections.json');changed=[]
    for edit in read_json(manifest):
        source=scoped(edit['source'],folder)
        if hashlib.sha256(source.read_bytes()).hexdigest()!=edit['source_sha256']:
            raise ValueError('Performance source changed; realign cuts before rebuilding')
        metadata=read_json(source.with_suffix('.json'))
        if metadata['request'].get('source_lines')!=edit['lines']:
            raise ValueError('Performance source line list differs from cut plan')
        expected=''.join(next(l['text_ja'] for l in source_lines if l['id']==id) for id in edit['lines'])
        actual=re.sub(r'\s+','',re.sub(r'\[[^\]]*\]','',metadata['request']['text']))
        if actual!=expected:raise ValueError('Performance source words changed; resynthesize before preparing')
        with wave.open(str(source),'rb') as w:
            params=w.getparams();raw=w.readframes(w.getnframes())
        if params.framerate!=48000 or params.sampwidth!=2:raise ValueError('Use 48k PCM16 performance')
        cuts=[0]+[round(f*params.framerate/cfg['fps']) for f in edit['cut_frames']]+[params.nframes]
        if len(cuts)!=len(edit['lines'])+1 or any(a>=b for a,b in zip(cuts,cuts[1:])):
            raise ValueError('Invalid performance cuts')
        parts=[]
        for id,a,b in zip(edit['lines'],cuts,cuts[1:]):
            output=scoped(f"audio/prepared/{edit['name']}_{id}.wav",folder);output.parent.mkdir(parents=True,exist_ok=True)
            part=raw[a*params.nchannels*2:b*params.nchannels*2];parts.append(part)
            choice=selections.get(id,{})
            if choice.get('approved'):
                if (choice.get('source_sha256')==edit['source_sha256'] and choice.get('source_samples')==[a,b]
                    and choice.get('path')==output.relative_to(folder).as_posix() and output.exists()
                    and hashlib.sha256(output.read_bytes()).hexdigest()==choice.get('sha256')):
                    continue
                raise ValueError('Preserving a human-approved performance selection')
            with wave.open(str(output),'wb') as w:w.setparams(params);w.writeframes(part)
            selections[id]={'path':output.relative_to(folder).as_posix(),'approved':False,
                            'review_status':'technical_demo_selection','sha256':hashlib.sha256(output.read_bytes()).hexdigest(),
                            'performance_source':edit['source'],'source_sha256':edit['source_sha256'],'source_samples':[a,b]}
            changed.append(id)
        if b''.join(parts)!=raw:raise RuntimeError('Performance split changed PCM samples')
    write_json(folder/'selections.json',selections)
    return changed
