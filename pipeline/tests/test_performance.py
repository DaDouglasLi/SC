import hashlib
from pathlib import Path
import shutil,tempfile,unittest,wave
from pipeline.scvideo.project import ROOT,write_json
from pipeline.scvideo.performance import jobs,prepare

class PerformanceTests(unittest.TestCase):
    def test_continuous_audio_and_word_guard(self):
        parent=ROOT/'.local/tests';parent.mkdir(parents=True,exist_ok=True)
        folder=Path(tempfile.mkdtemp(dir=parent)).resolve()
        try:
            write_json(folder/'project.json',{'script':'script.json','voices':'voices.json','fps':30,'actors':{'a':{}}})
            write_json(folder/'script.json',{'fps':30,'scenes':[{'lines':[{'id':'L1','speaker':'a','text_ja':'前半。'},{'id':'L2','speaker':'a','text_ja':'後半。'}]}]})
            write_json(folder/'voices.json',{'model':'s2.1-pro-free','actors':{'a':{'reference_id':'test'}}})
            write_json(folder/'performance.json',{'g':{'lines':['L1','L2'],'text':'[quiet]前半。[chuckling]後半。'}})
            _,tasks=jobs(folder,'g',1);self.assertEqual(tasks[0]['source_lines'],['L1','L2'])
            write_json(folder/'performance.json',{'g':{'lines':['L1','L2'],'text':'前半。別の台詞。'}})
            with self.assertRaisesRegex(ValueError,'source words'):jobs(folder,'g',1)
            source=folder/'source.wav';raw=(b'\x00\x01'*9600)+(b'\x00\x02'*9600)
            with wave.open(str(source),'wb') as w:w.setparams((1,2,48000,0,'NONE','not compressed'));w.writeframes(raw)
            write_json(source.with_suffix('.json'),{'request':{'source_lines':['L1','L2'],'text':'前半。後半。'}})
            write_json(folder/'selections.json',{})
            write_json(folder/'performance-edits.json',[{'name':'g','source':'source.wav','source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'lines':['L1','L2'],'cut_frames':[6]}])
            self.assertEqual(prepare(folder),['L1','L2'])
            parts=[]
            for id in ['L1','L2']:
                with wave.open(str(folder/f'audio/prepared/g_{id}.wav')) as w:parts.append(w.readframes(w.getnframes()))
            self.assertEqual(b''.join(parts),raw)
            source.write_bytes(source.read_bytes()+b'x')
            with self.assertRaisesRegex(ValueError,'source changed'):prepare(folder)
        finally:
            if not folder.is_relative_to(ROOT):raise RuntimeError('Cleanup escaped sc')
            shutil.rmtree(folder)
