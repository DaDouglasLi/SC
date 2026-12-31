"""Read-only final verification, independent of historical episodes/videos."""
from pathlib import Path
import json
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from pipeline.scvideo.workflow import verify_final

print(json.dumps(verify_final(Path(__file__).resolve().parents[1]),ensure_ascii=False,indent=2))
