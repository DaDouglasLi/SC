"""Rebuild into a separate file using the independently preserved AAC stream."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from pipeline.scvideo.project import read_json,scoped,local_env
from pipeline.scvideo.contracts import file_sha

EP=Path(__file__).resolve().parents[1]
reference=read_json(EP/'assets/audio/preserved.json')
source=scoped(reference['path'],EP)
assert file_sha(source)==reference['sha256']
cfg=read_json(EP/'project.json');tools=read_json(ROOT/'.local/toolchain.json')
visual=EP/'render'/f'{cfg["output_name"]}.visual.mp4'
output=EP/'output/rebuild-preserved.mp4'
subprocess.run([tools['ffmpeg'],'-v','error','-y','-i',str(visual),'-i',str(source),
    '-map','0:v:0','-map','1:a:0','-c','copy','-map_metadata','-1','-movflags','+faststart',str(output)],check=True,env=local_env())
def payload(p):return subprocess.check_output([tools['ffmpeg'],'-v','error','-i',str(p),'-vn','-c:a','copy','-f','adts','pipe:1'],env=local_env())
assert payload(output)==payload(source)
print(json.dumps({'output':str(output),'sha256':file_sha(output),'audio_reencoded':False,
    'audio_adts_sha256':hashlib.sha256(payload(output)).hexdigest(),'approved_final_overwritten':False},indent=2))
