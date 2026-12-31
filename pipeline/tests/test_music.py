from array import array
import unittest
from pipeline.scvideo.music import add_cue,combine_stems

class MusicTests(unittest.TestCase):
    def test_bounded_stereo_cue_starts_at_source_zero(self):
        stem=array('h',[0])*20
        source=array('h',[100,-100,200,-200,300,-300])
        add_cue(stem,source,3,3,0)
        self.assertEqual(stem[:6],array('h',[0])*6)
        self.assertEqual(stem[6:12],source)
        self.assertEqual(stem[12:],array('h',[0])*8)
    def test_fades_end_in_silence(self):
        stem=array('h',[0])*20
        add_cue(stem,array('h',[1000])*20,0,10,0,4/48000,4/48000)
        self.assertEqual(list(stem[:2]),[0,0]);self.assertEqual(list(stem[-2:]),[0,0])
        self.assertEqual(list(stem[8:12]),[1000]*4)
    def test_mix_preserves_stems_and_rejects_overflow(self):
        voice=array('h',[32000,-32000]);music=array('h',[2000,-2000])
        with self.assertRaisesRegex(ValueError,'clips'):combine_stems(voice,music)
        mixed=combine_stems(voice,music,-1)
        self.assertTrue(30000<mixed[0]<31000)
        self.assertEqual(mixed[1],-mixed[0]);self.assertEqual(list(voice),[32000,-32000])
    def test_short_source_is_not_looped_or_padded(self):
        with self.assertRaisesRegex(ValueError,'duration'):add_cue(array('h',[0])*20,array('h',[1,1]),0,2,0)
