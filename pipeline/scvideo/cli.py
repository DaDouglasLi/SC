from __future__ import annotations

import argparse
from array import array
import hashlib
import json
import shutil
import subprocess
import sys
import wave
from fractions import Fraction
from pathlib import Path
from .project import ROOT, scoped, load_project, read_json, write_json, local_env
from .timeline import compile_project


def inventory(project):
    folder,cfg,episode,lines=load_project(project)
    report={}
    for actor,settings in cfg["actors"].items():
        base=scoped(settings["asset_dir"],folder)
        data=read_json(base/"data.json")
        animations=list(data["animations"])
        missing=[]
        for semantic,mapping in settings["poses"].items():
            for track,candidates in mapping.items():
                if not any(a in animations for a in candidates):missing.append(f"{semantic}/{track}: {candidates}")
        report[actor]={"spine":data["skeleton"]["spine"],"animations":animations,"missing_mapping":missing,
                       "files":{name:hashlib.sha256((base/name).read_bytes()).hexdigest() for name in ('data.json','data.atlas','data.png')}}
        if not report[actor]["spine"].startswith('3.6.'):
            raise ValueError(f"Unsupported asset version for {actor}")
    write_json(folder/".build/asset-inventory.json",report)
    return report


def doctor():
    config=read_json(ROOT/".local/toolchain.json") if (ROOT/".local/toolchain.json").exists() else {}
    result={"root":str(ROOT),"python":sys.executable}
    for key in ('node','browser','ffmpeg','ffprobe','playwright_module'):
        value=config.get(key)
        result[key]={"path":value,"exists":bool(value and Path(value).exists())}
    from .fish import api_key
    result['fish_audio']={'models':['drama-3','s2.1-pro-free'],'credential_configured':bool(api_key())}
    from .contracts import verify_policy
    result['native_policy']=verify_policy()['id']
    return result


def fetch_assets(project):
    import urllib.request
    folder,*_=load_project(project)
    manifest=read_json(folder/'assets/sources.json')
    results=[]
    for entry in manifest['files']:
        target=scoped(entry['path'],folder)
        if not target.is_relative_to(folder):raise ValueError('Asset must stay in its episode')
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest()!=entry['sha256']:
                raise ValueError(f'Existing asset changed; preserving it: {target}')
            results.append({'path':entry['path'],'status':'cached'});continue
        if entry.get('local_source'):
            source=scoped(entry['local_source'])
            if not source.exists():raise FileNotFoundError(f'User-supplied local asset required: {source}')
            if hashlib.sha256(source.read_bytes()).hexdigest()!=entry['sha256']:
                raise ValueError('Local asset source checksum mismatch')
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target)
            results.append({'path':entry['path'],'status':'copied local source'});continue
        if not entry['url'].startswith('https://'):raise ValueError('Asset URLs must use HTTPS')
        target.parent.mkdir(parents=True,exist_ok=True)
        temporary=target.with_suffix(target.suffix+'.download')
        with urllib.request.urlopen(entry['url'],timeout=60) as response, temporary.open('wb') as output:
            shutil.copyfileobj(response,output)
        if hashlib.sha256(temporary.read_bytes()).hexdigest()!=entry['sha256']:
            temporary.unlink();raise ValueError(f'Asset checksum mismatch: {entry["path"]}')
        temporary.replace(target);results.append({'path':entry['path'],'status':'downloaded'})
    return results


def render(project,options):
    tools=read_json(ROOT/'.local/toolchain.json')
    command=[tools['node'],str(ROOT/'pipeline/renderer/render.mjs'),str(scoped(project)),*options]
    subprocess.run(command,check=True,env=local_env())


def mix_dialogue(project):
    folder,cfg,episode,source=load_project(project)
    timeline=read_json(folder/'.build/timeline.json')
    if timeline['mode'] not in ('production','demo'):raise ValueError('Cannot mux voice from a storyboard timeline')
    fps=Fraction(timeline['fps']);rate=48000
    total=round(Fraction(timeline['total_frames']*rate,1)/fps)
    stereo=array('h',[0])*(total*2)
    previous_end=0
    for line in timeline['lines']:
        audio=scoped(line['audio'],folder)
        with wave.open(str(audio),'rb') as wav:
            if wav.getframerate()!=rate or wav.getsampwidth()!=2:raise ValueError('Mux input must be 48k PCM16')
            channels=wav.getnchannels();values=array('h',wav.readframes(wav.getnframes()))
        if sys.byteorder!='little':values.byteswap()
        if channels not in (1,2):raise ValueError('Unsupported channel count')
        start=round(Fraction(line['start']*rate,1)/fps)
        count=len(values)//channels
        if start<previous_end or start+count>total:raise ValueError('Audio overlap or truncation')
        if channels==2:stereo[start*2:(start+count)*2]=values
        else:
            for i,sample in enumerate(values):stereo[(start+i)*2]=sample;stereo[(start+i)*2+1]=sample
        previous_end=start+count
    mix=folder/'.build/dialogue.wav'
    if sys.byteorder!='little':stereo.byteswap()
    with wave.open(str(mix),'wb') as wav:wav.setparams((2,2,rate,0,'NONE','not compressed'));wav.writeframes(stereo.tobytes())
    return mix,total


def mux(project,visual,output):
    folder,*_=load_project(project)
    timeline=read_json(folder/'.build/timeline.json');fps=Fraction(timeline['fps'])
    mix,total=mix_dialogue(project)
    from .music import mix_music
    mix=mix_music(folder,timeline,mix)
    tools=read_json(ROOT/'.local/toolchain.json');target=scoped(output,folder);target.parent.mkdir(parents=True,exist_ok=True)
    if (folder/'FINAL.json').exists() and target==scoped(read_json(folder/'FINAL.json')['video'],folder):
        raise ValueError('Preserving the approved final video; use a separate output or revision')
    subprocess.run([tools['ffmpeg'],'-hide_banner','-loglevel','error','-y','-i',str(scoped(visual,folder)),'-i',str(mix),'-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-b:a','192k','-t',str(float(Fraction(timeline['total_frames'],1)/fps)),'-movflags','+faststart',str(target)],check=True,env=local_env())
    return {'output':str(target),'audio_samples':total}


def main():
    if len(sys.argv)>1 and sys.argv[1]=='agent':
        from .studio.client import main as agent_main
        return agent_main(sys.argv[2:])
    parser=argparse.ArgumentParser(description='Reusable, local-only visual-novel video tools')
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('agent',help='Fixed agent JSON interface; use agent --help')
    sub.add_parser('doctor')
    p=sub.add_parser('plan');p.add_argument('project')
    p=sub.add_parser('spec');p.add_argument('project')
    p=sub.add_parser('verify-final');p.add_argument('project')
    p=sub.add_parser('job-submit');p.add_argument('request',help='Request JSON inside sc')
    p=sub.add_parser('job-run');p.add_argument('id');p.add_argument('--retry',action='store_true')
    p=sub.add_parser('job-status');p.add_argument('id')
    p=sub.add_parser('outline-check');p.add_argument('request',help='Outline JSON inside sc')
    p=sub.add_parser('storyboard-check');p.add_argument('snapshot',help='Offline storyboard snapshot inside sc')
    p=sub.add_parser('plan-storyboard');p.add_argument('snapshot',help='Offline storyboard snapshot inside sc')
    p=sub.add_parser('convert-legacy');p.add_argument('project');p.add_argument('--out',required=True)
    p=sub.add_parser('compile-storyboard');p.add_argument('snapshot');p.add_argument('--out',required=True)
    for name in ('validate','assets','fetch-assets','prepare-audio','compile','render','tts-plan','tts','tts-performance','select','mix','mux','probe'):
        p=sub.add_parser(name);p.add_argument('project',help='Episode directory inside sc')
        if name=='compile':p.add_argument('--mode',choices=['storyboard','demo','production'],default='storyboard')
        if name=='render':
            p.add_argument('--capture-format',choices=['png','jpeg'],default='png')
            p.add_argument('--screenshot',action='store_true');p.add_argument('--start',type=int,default=0)
            p.add_argument('--frames',type=int,default=0);p.add_argument('--scale',type=float,default=1)
            p.add_argument('--out')
        if name in ('tts','tts-plan'):p.add_argument('--ids',nargs='+');p.add_argument('--candidates',type=int,default=1)
        if name=='tts-performance':p.add_argument('--name',required=True);p.add_argument('--candidates',type=int,default=1)
        if name=='select':p.add_argument('--id',required=True);p.add_argument('--take',required=True);p.add_argument('--approve',action='store_true')
        if name in ('mux','probe'):p.add_argument('--video',required=True)
        if name=='mux':p.add_argument('--out',default='output/final.mp4')
    args=parser.parse_args()
    try:
        if args.command=='doctor':result=doctor()
        elif args.command in ('plan','verify-final'):
            from .workflow import plan,verify_final
            result=(plan if args.command=='plan' else verify_final)(args.project)
        elif args.command=='spec':
            from .contracts import production_spec
            result=production_spec(args.project)
        elif args.command=='job-submit':
            from .workflow import submit
            result=submit(read_json(scoped(args.request)))
        elif args.command=='job-run':
            from .workflow import run
            result=run(args.id,args.retry)
        elif args.command=='job-status':
            from .workflow import job_path
            result=read_json(job_path(args.id)/'job.json')
        elif args.command=='outline-check':
            from .storyboard import accept_outline
            result=accept_outline(read_json(scoped(args.request)))
        elif args.command=='storyboard-check':
            from .storyboard import check_snapshot
            result=check_snapshot(args.snapshot)
        elif args.command=='plan-storyboard':
            from .storyboard import load_snapshot,plan_backend,validate_assets,accept_outline
            folder,outline,storyboard,assets=load_snapshot(args.snapshot)
            accept_outline(outline);validate_assets(assets,folder)
            result=plan_backend(storyboard,assets)
        elif args.command=='convert-legacy':
            from .storyboard import convert_legacy
            result=convert_legacy(args.project,args.out)
        elif args.command=='compile-storyboard':
            from .storyboard import compile_storyboard
            result=compile_storyboard(args.snapshot,args.out)
        elif args.command=='validate':
            folder,cfg,episode,lines=load_project(args.project)
            result={'project':str(folder),'lines':len(lines),'actors':list(cfg['actors']),'script_approved':cfg.get('script_approved',False)}
        elif args.command=='assets':result=inventory(args.project)
        elif args.command=='fetch-assets':result=fetch_assets(args.project)
        elif args.command=='prepare-audio':
            from .audio import prepare
            result=prepare(args.project)
        elif args.command=='compile':
            result=compile_project(args.project,args.mode)
            result={k:result[k] for k in ('mode','total_frames','fps','limitations')}
        elif args.command=='render':
            options=['--start',str(args.start),'--frames',str(args.frames),'--scale',str(args.scale),'--capture-format',args.capture_format]
            if args.screenshot:options.append('--screenshot')
            if args.out:options+=['--out',args.out]
            render(args.project,options);return
        elif args.command=='tts-performance':
            from .performance import run
            if not 1<=args.candidates<=4:raise ValueError('Use 1–4 sequential candidates')
            result=run(args.project,args.name,args.candidates)
        elif args.command in ('tts','tts-plan'):
            from .speech import jobs,run
            if args.candidates<1 or args.candidates>4:raise ValueError('Use 1–4 sequential candidates')
            if args.command=='tts':result=run(args.project,args.ids,args.candidates)
            else:_,result=jobs(args.project,args.ids,args.candidates)
        elif args.command=='select':
            folder,cfg,episode,lines=load_project(args.project)
            if (folder/'FINAL.json').exists():
                raise ValueError('Final episode selections are protected; create a revision first')
            if args.id not in {l['id'] for l in lines}:raise ValueError('Unknown line ID')
            take=scoped(args.take,folder)
            from .timing import read_pcm
            read_pcm(take)
            selections=read_json(folder/'selections.json') if (folder/'selections.json').exists() else {}
            selections[args.id]={'path':take.relative_to(folder).as_posix(),'approved':args.approve,'sha256':hashlib.sha256(take.read_bytes()).hexdigest()}
            write_json(folder/'selections.json',selections);result=selections[args.id]
        elif args.command=='mix':
            path,samples=mix_dialogue(args.project);result={'output':str(path),'audio_samples':samples}
        elif args.command=='mux':result=mux(args.project,args.video,args.out)
        elif args.command=='probe':
            folder,*_=load_project(args.project);tools=read_json(ROOT/'.local/toolchain.json')
            raw=subprocess.check_output([tools['ffprobe'],'-v','error','-count_frames','-show_streams','-show_format','-of','json',str(scoped(args.video,folder))],env=local_env())
            result=json.loads(raw);write_json(folder/'.build/media-probe.json',result)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (ValueError,FileNotFoundError,RuntimeError,subprocess.CalledProcessError) as error:
        parser.exit(1,f'{error}\n')
