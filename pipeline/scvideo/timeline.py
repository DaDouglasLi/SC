from __future__ import annotations

from fractions import Fraction
import hashlib
import math
import json
from .project import load_project, scoped, read_json, write_json
from .timing import read_pcm, mouth_intervals, srt_time, frame_envelope


def distribute(total: int, minima: list[int], preferred: list[int], maxima: list[int]) -> list[int]:
    if sum(minima) > total:
        raise ValueError(f"duration_conflict: minimum holds exceed budget by {sum(minima)-total} frames")
    if sum(maxima) < total:
        raise ValueError(f"duration_conflict: {total-sum(maxima)} surplus frames need creative review")
    result = minima.copy()
    remaining = total - sum(result)
    # First approach preferred holds, then spread extra frames within explicit maxima.
    for limits in (preferred, maxima):
        while remaining:
            changed = False
            for i in range(len(result)):
                if result[i] < limits[i] and remaining:
                    result[i] += 1
                    remaining -= 1
                    changed = True
            if not changed:
                break
    return result


def compile_project(project, mode="storyboard", *, write=True):
    folder, cfg, episode, source = load_project(project)
    fps = Fraction(str(cfg["fps"]))
    target = cfg["target_frames"]
    selection_path = folder / "selections.json"
    selections = read_json(selection_path) if selection_path.exists() else {}
    overrides = read_json(folder / "overrides.json") if (folder / "overrides.json").exists() else {}
    if mode == "production" and not cfg.get("script_approved"):
        raise ValueError("Script is still draft; production requires explicit script approval")
    lengths, waves, gates, envelopes = [], [], [], []
    for line in source:
        if mode == "storyboard":
            lengths.append(line["target_end_frame"]-line["target_start_frame"])
            waves.append(None)
            gates.append([])
            envelopes.append([])
            continue
        choice = selections.get(line["id"])
        if not choice or (mode=='production' and not choice.get("approved")):
            raise ValueError(f"No approved selected take: {line['id']}")
        audio = scoped(choice["path"], folder)
        if choice.get('sha256') and hashlib.sha256(audio.read_bytes()).hexdigest()!=choice['sha256']:
            raise ValueError(f"Approved audio changed: {line['id']}")
        rate, count, energy = read_pcm(audio)
        lengths.append(math.ceil(Fraction(count, rate)*fps))
        waves.append(audio.relative_to(folder).as_posix())
        gates.append(mouth_intervals(energy, rate, fps))
        envelopes.append(frame_envelope(energy,rate,fps))
    if mode == "storyboard":
        if source[0]["target_start_frame"] != 0 or source[-1]["target_end_frame"] != target:
            raise ValueError("Storyboard must span the complete target")
        if any(a["target_end_frame"] != b["target_start_frame"] for a,b in zip(source,source[1:])):
            raise ValueError("Storyboard has gaps or overlaps")
        holds = [0]*len(source)
    else:
        minima, pref, maxima = [], [], []
        for i, line in enumerate(source):
            setting = overrides.get(line["id"], {})
            minimum = setting.get("hold_min_frames", 3 if i < len(source)-1 else 10)
            preference = setting.get("hold_preferred_frames", max(minimum, math.ceil(line.get("post_ms",100)*float(fps)/1000)))
            maximum = setting.get("hold_max_frames", 45)
            if not all(isinstance(n,int) and not isinstance(n,bool) for n in (minimum,preference,maximum)) or not 0 <= minimum <= preference <= maximum:
                raise ValueError(f"Invalid hold bounds: {line['id']}")
            minima.append(minimum); pref.append(preference); maxima.append(maximum)
        if cfg.get('duration_mode')=='natural':
            holds=pref
            target=sum(lengths)+sum(holds)
        else:
            holds = distribute(target-sum(lengths), minima, pref, maxima)
    preroll = cfg.get('preroll_frames', 0)
    if not isinstance(preroll,int) or isinstance(preroll,bool) or preroll < 0:
        raise ValueError('preroll_frames must be a nonnegative integer')
    target += preroll
    cursor = preroll
    lines = []
    for i, line in enumerate(source):
        direction = dict(line.get("direction", {}))
        direction.update(overrides.get(line["id"], {}).get("direction", {}))
        entry = {"id":line["id"], "speaker":line["speaker"],"text_ja":line["text_ja"],
                 "text_zh":overrides.get(line["id"],{}).get("text_zh",line["text_zh"]),
                 "start":cursor,"voice_end":cursor+lengths[i],"end":cursor+lengths[i]+holds[i],
                 "audio":waves[i],"mouth_open":[[cursor+a,cursor+b] for a,b in gates[i]],"energy":envelopes[i],"direction":direction}
        lines.append(entry); cursor=entry["end"]
    if cursor != target:
        raise ValueError("Timeline did not reach exact target frame count")
    lookup = {line["id"]:line for line in lines}
    events = []
    for event in cfg.get("events", []):
        anchor = lookup[event["line"]]
        at = anchor[event.get("anchor","start")] + event.get("offset_frames",0)
        if not 0 <= at < target:
            raise ValueError(f"Event out of bounds: {event['id']}")
        events.append({**event,"frame":at})
    music=[]
    master_db=cfg.get('audio_master_db',0)
    if not math.isfinite(master_db) or not -30<=master_db<=0:raise ValueError('Invalid master audio gain')
    render_options=cfg.get('render_options',{})
    pixel_ratio=render_options.get('pixel_ratio',1)
    if not isinstance(pixel_ratio,(int,float)) or isinstance(pixel_ratio,bool) or not 1<=pixel_ratio<=3:
        raise ValueError('Render pixel ratio must be between 1 and 3')
    if render_options.get('output_filter','bilinear') not in ('bilinear','lanczos'):
        raise ValueError('Unsupported output scaling filter')
    for cue in cfg.get('music',[]):
        begin=lookup[cue['start_line']][cue.get('start_anchor','start')]
        end=lookup[cue['end_line']][cue.get('end_anchor','voice_end')]
        if not 0<=begin<end<=target:raise ValueError('Invalid music cue interval')
        asset=scoped(cue['path'],folder)
        if not asset.is_file() or not asset.is_relative_to(folder):raise ValueError('Music asset must exist inside episode')
        if not math.isfinite(cue['gain_db']) or not -80<=cue['gain_db']<=0:raise ValueError('Invalid music gain')
        for key in ('fade_in_seconds','fade_out_seconds'):
            if not 0<=cue.get(key,0)<=float(Fraction(end-begin,1)/fps):raise ValueError('Invalid music fade')
        music.append({**cue,'start':begin,'end':end})
    result = {"schema":"scvideo.timeline.v1", "mode":mode,"fps":str(fps),"total_frames":target,
              "width":cfg["width"],"height":cfg["height"],"title":cfg["title"],"theme":cfg["theme"],
              "actors":cfg["actors"],"render_backend":cfg.get('render_backend','spine-webgl'),"render_options":render_options,"music":music,"audio_master_db":master_db,"lines":lines,"events":sorted(events,key=lambda e:e["frame"]),
              "limitations":["Storyboard mode has no generated voice and its mouth cues are illustrative"] if mode=="storyboard" else ["Demo uses technically reviewed takes; newly generated lines await final human performance review"] if mode=='demo' else []}
    if write:
        final_path=folder/'FINAL.json'
        if final_path.exists():
            expected=read_json(final_path)['timeline_sha256']
            encoded=(json.dumps(result,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
            if hashlib.sha256(encoded).hexdigest()!=expected:
                raise ValueError('Final timeline is protected; compile changed inputs in a revision job')
        write_json(folder / ".build/timeline.json",result)
        srt = "\n".join(f"{i}\n{srt_time(l['start'],fps)} --> {srt_time(l['end'],fps)}\n{l['text_zh']}\n" for i,l in enumerate(lines,1))
        (folder/".build/subtitles.zh.srt").write_text(srt,encoding="utf-8-sig")
    return result
