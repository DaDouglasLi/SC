"""Rebuild explicit episode edits without changing source takes."""
import hashlib
import subprocess
from .project import ROOT, load_project, read_json, scoped, write_json, local_env
from .timing import read_pcm


def prepare(project):
    folder, cfg, *_ = load_project(project)
    edits = read_json(folder / cfg.get('audio_edits', 'audio-edits.json'))
    tools = read_json(ROOT / '.local/toolchain.json')
    selections = read_json(folder / 'selections.json')
    result = []
    for edit in edits:
        source, target = (scoped(edit[k], folder) for k in ('source', 'output'))
        if not source.is_relative_to(folder) or not target.is_relative_to(folder / 'audio/prepared'):
            raise ValueError('Audio edit must read this episode and write audio/prepared')
        choice = selections[edit['id']]
        if choice.get('approved'):
            raise ValueError('Preserving a human-approved selection; make a separate candidate')
        rate, count, _ = read_pcm(source)
        end = edit['end_seconds']; fade = edit.get('fade_out_seconds', .04)
        if not 0 < fade < end <= count / rate:
            raise ValueError('Invalid explicit audio edit')
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([tools['ffmpeg'], '-hide_banner', '-loglevel', 'error', '-y',
                        '-i', str(source), '-t', str(end), '-af', f'afade=t=out:st={end-fade}:d={fade}',
                        '-ar', '48000', '-ac', '1', '-c:a', 'pcm_s16le', str(target)],
                       check=True, env=local_env())
        selections[edit['id']] = {'path': target.relative_to(folder).as_posix(), 'approved': False,
                                 'review_status': 'technical_demo_selection', 'edit': edit,
                                 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                                 'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}
        result.append(edit['id'])
    write_json(folder / 'selections.json', selections)
    from .performance import prepare as prepare_performances
    return result+prepare_performances(project)
