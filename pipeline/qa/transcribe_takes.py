"""Optional local ASR triage. Never marks a take human-approved."""
import json
import os
from pathlib import Path
import sys
import argparse

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from pipeline.scvideo.project import scoped,write_json,local_env
os.environ.update(local_env())
parser=argparse.ArgumentParser();parser.add_argument('project');parser.add_argument('ids',nargs='*');parser.add_argument('--plan',default='.build/tts-plan.json');args=parser.parse_args()
folder=scoped(args.project)
tasks=json.loads(scoped(args.plan,folder).read_text(encoding='utf-8'))
if args.ids:tasks=[t for t in tasks if t['id'] in args.ids]
if not tasks:raise ValueError('No ASR tasks matched the explicit plan')
from faster_whisper import WhisperModel
model_name=os.environ.get('SC_ASR_MODEL','small')
model=WhisperModel(model_name,device='cpu',compute_type='int8',cpu_threads=4,
                   download_root=str(ROOT/'.local/models/whisper'))
report_path=folder/'.build/asr-triage.json'
report=json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else []
for task in tasks:
    audio=scoped(task['path'],folder)
    segments,info=model.transcribe(str(audio),language='ja',beam_size=5,word_timestamps=True,vad_filter=False)
    chunks=[{'start':s.start,'end':s.end,'text':s.text,'words':[{'start':w.start,'end':w.end,'word':w.word} for w in (s.words or [])]} for s in segments]
    entry={'id':task['id'],'path':task['path'],'model':model_name,'expected':task['text'],'transcript':''.join(s['text'] for s in chunks),'segments':chunks,'limitation':'ASR triage only; not proof of naturalness, identity or laughter'}
    report=[r for r in report if r['id']!=task['id']]+[entry]
    print(task['id']+': '+entry['transcript'],flush=True)
    write_json(folder/'.build/asr-triage.json',report)
    write_json(folder/'.build/asr'/f'{audio.stem}.json',entry)
