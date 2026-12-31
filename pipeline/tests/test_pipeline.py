from __future__ import annotations

from array import array
from fractions import Fraction
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import wave

from pipeline.scvideo.project import ROOT, scoped, write_json
from pipeline.scvideo.timeline import distribute, compile_project
from pipeline.scvideo.timing import mouth_intervals,frame_envelope


class PipelineTests(unittest.TestCase):
    def test_scope(self):
        with self.assertRaises(ValueError):scoped(ROOT.parent/'outside')
        with self.assertRaises(ValueError):scoped(ROOT)

    def test_holds_and_conflicts(self):
        result=distribute(30,[3,3],[8,12],[20,20])
        self.assertEqual(sum(result),30)
        self.assertTrue(all(3<=n<=20 for n in result))
        with self.assertRaisesRegex(ValueError,'minimum'):distribute(5,[3,3],[8,12],[20,20])
        with self.assertRaisesRegex(ValueError,'surplus'):distribute(41,[3,3],[8,12],[20,20])

    def test_gate_closes_in_silence(self):
        rate=1000
        gates=mouth_intervals([0.0]*200+[.1]*300+[0.0]*500,rate,Fraction(30))
        self.assertEqual(gates,[[6,15]])

    def test_frame_energy_is_finite_and_decays_in_silence(self):
        envelope=frame_envelope([0.0]*200+[.04]*300+[0.0]*500,1000,Fraction(30))
        self.assertEqual(len(envelope),30)
        self.assertTrue(all(0<=x<=1 for x in envelope))
        self.assertEqual(envelope[0],0)
        self.assertGreater(max(envelope),.9)
        self.assertLess(envelope[-1],.04)

    def test_real_duration_and_approval(self):
        parent=scoped('.local/tests');parent.mkdir(parents=True,exist_ok=True)
        folder=Path(tempfile.mkdtemp(dir=parent)).resolve()
        try:
            with wave.open(str(folder/'a.wav'),'wb') as wav:
                wav.setparams((1,2,48000,0,'NONE','not compressed'));wav.writeframes(array('h',[1000]*48000).tobytes())
            episode={'fps':30,'scenes':[{'lines':[{'id':'L01','speaker':'a','text_ja':'test','text_zh':'测试','post_ms':100}]}]}
            cfg={'script':'episode.json','fps':30,'target_frames':45,'width':1920,'height':1080,'title':'test','theme':{},'actors':{'a':{}}}
            write_json(folder/'project.json',cfg);write_json(folder/'episode.json',episode)
            with self.assertRaisesRegex(ValueError,'draft'):compile_project(folder,'production')
            cfg['script_approved']=True;write_json(folder/'project.json',cfg)
            with self.assertRaisesRegex(ValueError,'approved selected'):compile_project(folder,'production')
            write_json(folder/'selections.json',{'L01':{'path':'a.wav','approved':True}})
            timeline=compile_project(folder,'production')
            self.assertEqual(timeline['lines'][0]['voice_end'],30)
            self.assertEqual(timeline['lines'][0]['end'],45)
            cfg['target_frames']=20;write_json(folder/'project.json',cfg)
            with self.assertRaisesRegex(ValueError,'duration_conflict'):compile_project(folder,'production')
            cfg['duration_mode']='natural';write_json(folder/'project.json',cfg)
            natural=compile_project(folder,'production')
            self.assertGreater(natural['total_frames'],20)
            self.assertEqual(natural['lines'][0]['voice_end'],30)
            self.assertEqual(natural['lines'][0]['end'],natural['total_frames'])
            cfg['preroll_frames']=60
            cfg['events']=[{'id':'enter','type':'position','line':'L01','offset_frames':-60}]
            write_json(folder/'project.json',cfg)
            entrance=compile_project(folder,'production')
            self.assertEqual(entrance['lines'][0]['start'],60)
            self.assertEqual(entrance['lines'][0]['voice_end'],90)
            self.assertEqual(entrance['total_frames'],natural['total_frames']+60)
            self.assertEqual(entrance['events'][0]['frame'],0)
            from pipeline.scvideo.cli import mix_dialogue
            mixed,_=mix_dialogue(folder)
            with wave.open(str(mixed),'rb') as wav:
                pcm=array('h',wav.readframes(wav.getnframes()))
            self.assertTrue(all(x==0 for x in pcm[:96000*2]))
            self.assertEqual(pcm[96000*2:96000*2+8],array('h',[1000]*8))
            cfg['preroll_frames']=-1;write_json(folder/'project.json',cfg)
            with self.assertRaisesRegex(ValueError,'preroll_frames'):compile_project(folder,'production')
        finally:
            if not folder.is_relative_to(ROOT):raise RuntimeError('Test cleanup escaped workspace')
            shutil.rmtree(folder)

    def test_pilot_quote_and_continuous_storyboard(self):
        result=compile_project('pipeline/tests/fixtures/legacy-v1','storyboard')
        self.assertEqual(result['total_frames'],1800)
        self.assertEqual(len(result['lines']),17)
        self.assertTrue(all(a['end']==b['start'] for a,b in zip(result['lines'],result['lines'][1:])))
        self.assertEqual({l['speaker'] for l in result['lines']},{'amana','tenka'})


if __name__=='__main__':unittest.main()
