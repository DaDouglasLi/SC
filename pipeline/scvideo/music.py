"""Add bounded music stems without processing the selected dialogue PCM."""
from __future__ import annotations
from array import array
from fractions import Fraction
import math
from pathlib import Path
import subprocess
import sys
import wave
from .project import ROOT, local_env, read_json, scoped, write_json

RATE=48000

def read_stereo(path):
    with wave.open(str(path),'rb') as wav:
        if (wav.getframerate(),wav.getnchannels(),wav.getsampwidth())!=(RATE,2,2):
            raise ValueError('Music mixing requires 48k stereo PCM16 dialogue')
        values=array('h',wav.readframes(wav.getnframes()))
    if sys.byteorder!='little':values.byteswap()
    return values

def write_stereo(path,values):
    data=array('h',values)
    if sys.byteorder!='little':data.byteswap()
    with wave.open(str(path),'wb') as wav:
        wav.setparams((2,2,RATE,0,'NONE','not compressed'));wav.writeframes(data.tobytes())

def add_cue(stem,samples,start,count,gain_db,fade_in_seconds=0,fade_out_seconds=0):
    if start<0 or count<1 or (start+count)*2>len(stem) or len(samples)<count*2:
        raise ValueError('Music cue exceeds timeline or source duration')
    gain=10**(gain_db/20)
    fade_in=round(fade_in_seconds*RATE);fade_out=round(fade_out_seconds*RATE)
    for i in range(count):
        envelope=min(1,i/fade_in if fade_in else 1,(count-1-i)/fade_out if fade_out else 1)
        for channel in range(2):
            pos=(start+i)*2+channel
            value=stem[pos]+round(samples[i*2+channel]*gain*envelope)
            if not -32768<=value<=32767:raise ValueError('Music stem clips; lower cue gain')
            stem[pos]=value

def combine_stems(voice,stem,master_db=0):
    if len(voice)!=len(stem):raise ValueError('Stem lengths differ')
    gain=10**(master_db/20);mixed=array('h',[0])*len(voice)
    for i,(a,b) in enumerate(zip(voice,stem)):
        value=round((a+b)*gain)
        if not -32768<=value<=32767:raise ValueError('Dialogue + music clips; lower mix gain')
        mixed[i]=value
    return mixed

def mix_music(folder,timeline,dialogue):
    cues=timeline.get('music',[])
    if not cues:return dialogue
    fps=Fraction(timeline['fps']);voice=read_stereo(dialogue);stem=array('h',[0])*len(voice)
    ffmpeg=read_json(ROOT/'.local/toolchain.json')['ffmpeg'];details=[]
    for cue in cues:
        start=round(Fraction(cue['start']*RATE,1)/fps)
        count=round(Fraction((cue['end']-cue['start'])*RATE,1)/fps)
        source=scoped(cue['path'],folder)
        if cue.get('source_offset_seconds',0)!=0:raise ValueError('Only music starting at source time zero is supported')
        decoded=subprocess.run([ffmpeg,'-hide_banner','-loglevel','error','-i',str(source),'-t',str(count/RATE),'-ar',str(RATE),'-ac','2','-c:a','pcm_s16le','-f','s16le','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,env=local_env())
        samples=array('h',decoded.stdout)
        if sys.byteorder!='little':samples.byteswap()
        add_cue(stem,samples,start,count,cue['gain_db'],cue.get('fade_in_seconds',0),cue.get('fade_out_seconds',0))
        details.append({**cue,'start_seconds':start/RATE,'end_seconds':(start+count)/RATE,'source_start_seconds':0})
    master_db=timeline.get('audio_master_db',0)
    mixed=combine_stems(voice,stem,master_db)
    stem_path=folder/'.build/music.wav';output=folder/'.build/mix.wav'
    write_stereo(stem_path,stem);write_stereo(output,mixed)
    write_json(folder/'.build/music-mix.json',{'cues':details,'dialogue_stem_unchanged':True,'master_db':master_db,
        'music_peak_dbfs':20*math.log10(max(1,max(map(abs,stem)))/32768),
        'mix_peak_dbfs':20*math.log10(max(1,max(map(abs,mixed)))/32768),
        'clipped_samples':0,'mix_equals_scaled_dialogue_plus_music':True})
    return output
