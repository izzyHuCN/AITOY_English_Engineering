"""EN-HOLIDAY-001 silent mechanical/native regression. No audio devices opened."""
from pathlib import Path
import os
import contextlib,ctypes as C,hashlib,io,json,random,tempfile,threading,time,unittest
import numpy as np
from engines import Engines,ROOT,read_wav
from bounded_tts import BoundedTTS,SLOT_BYTES,SynthesisCancelled
from holiday_controls import ButtonDebouncer,Controller
from holiday_dialogue import HolidayDialogue,FALLBACKS
from holiday_cards import validate_card
from content_preflight import sentence_segments,preflight_story
from speech_pipeline import SpeechPipeline,SilentTimingSink
# 004 user-approved600ms boundaries; old001/003tests preserved unchanged.
REPORT_DIR=Path(os.environ.get('AITOY_VERIFY_OUTPUT',str(ROOT/'reports'))).resolve()
REPORT_DIR.mkdir(parents=True,exist_ok=True)

class ChecksumSink:
    def __init__(self):self.count=0;self.hashes=[];self.flushed=0
    def play(self,slot,n,cancel):
        if not cancel.is_set():self.count+=1;self.hashes.append(hashlib.sha256(memoryview(slot).cast('B')[:n*2]).hexdigest())
    def flush(self):self.flushed+=1

class HolidayChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=Engines();cls.evidence={'scope':'silent native/code tests; no microphone, speaker or window; no human or S3 acceptance'}
    @classmethod
    def tearDownClass(cls):
        cls.engine.close();(REPORT_DIR/'EN-HOLIDAY-001-checks.json').write_text(json.dumps(cls.evidence,indent=2)+'\n')
    def test_01_button_thresholds_edges_and_no_short_after_long(self):
        for duration,expect in [(29,[]),(30,['TalkShort']),(599,['TalkShort']),(600,['TalkLong']),(601,['TalkLong'])]:
            b=ButtonDebouncer();self.assertEqual(b.press('Talk',0),[]);self.assertEqual(b.release('Talk',duration),expect)
        b=ButtonDebouncer();b.press('Music',0);self.assertEqual(b.poll(599),[]);self.assertEqual(b.poll(600),['MusicLong']);self.assertEqual(b.poll(5000),[]);self.assertEqual(b.release('Music',5001),[])
        b.press('Music',5010);self.assertEqual(b.release('Music',5050),[])
    def test_02_exclusive_last_operation_generation_and_silence(self):
        c=Controller();self.assertEqual(c.handle('TalkShort'),[])
        c.handle('MusicShort');self.assertEqual(c.mode,'music');self.assertFalse(c.talk)
        old=c.generation;c.handle('TalkLong');self.assertTrue(c.talk);self.assertEqual(c.mode,'listening');self.assertFalse(c.accept(old))
        c.context={'holiday':'christmas'};generation=c.generation;c.silence_timeout();self.assertTrue(c.talk);self.assertEqual(c.generation,generation);self.assertFalse(c.context)
        self.assertEqual(c.handle('MusicLong'),[]);self.assertTrue(c.talk)
        self.assertEqual(c.handle('TalkShort'),['submit_recording']);self.assertEqual(c.mode,'processing')
        c.handle('TalkShort');self.assertEqual(c.mode,'listening');c.handle('MusicShort');self.assertFalse(c.talk);self.assertEqual(c.mode,'music')
        c.handle('MusicLong');self.assertEqual(c.mode,'idle');c.handle('TalkLong');c.handle('Goodbye');self.assertFalse(c.talk)
    def test_03_sentence_integrity_and_empty_rejection(self):
        self.assertEqual([s['text'] for s in sentence_segments('The road is 1.5 miles long. We stop here.')],['The road is 1.5 miles long.','We stop here.'])
        for value in ['', '...', 'Dr. Fox is here.','Mr. Green smiles.']:
            with self.subTest(value=value),self.assertRaises(ValueError):sentence_segments(value)
    def test_04_fixed_native_capacity_canaries_cancel_recovery(self):
        tts=BoundedTTS(self.engine);array=np.full(SLOT_BYTES//2+32,12345,np.int16);slot=array[16:-16];token=tts.token()
        n,stats=tts.synthesize_into('The moon is bright.',slot,token);self.assertGreater(n,0);self.assertTrue(np.all(array[:16]==12345));self.assertTrue(np.all(array[-16:]==12345));self.assertEqual(stats['clipped_samples'],0)
        token=tts.token();token.cancel()
        with self.assertRaises(SynthesisCancelled):tts.synthesize_into('The moon is bright.',slot,token)
        token=tts.token();timer=threading.Timer(.001,token.cancel);timer.start();start=time.perf_counter()
        try:
            with self.assertRaises(SynthesisCancelled):tts.synthesize_into('The little bear carries a light across the garden.',slot,token)
        finally:timer.join()
        recovery,_=tts.synthesize_into('The moon is bright.',slot,tts.token());self.assertEqual(n,recovery)
        self.evidence['fixed_sink']={'bytes_per_slot':SLOT_BYTES,'guard_canaries_intact':True,'native_cooperative_cancel_and_recovery':True,'cancel_return_ms':(time.perf_counter()-start)*1000,'audible_stop_latency':'pending'}
    def test_05_real_native_pipeline_slots_order_backpressure_and_cancel(self):
        sink=ChecksumSink();events=[];p=SpeechPipeline(self.engine,sink,lambda event,**fields:events.append({'event':event,**fields}))
        segments=[{'text':x,'pause_ms':100} for x in ['The moon is bright.','The little bear smiles.','A blue bird sings.','The garden is quiet.']]
        p.start(segments,11);self.assertTrue(p.join(10));self.assertIsNone(p.error);self.assertEqual(sink.count,4);self.assertEqual([x['number'] for x in p.records],[0,1,2,3]);self.assertEqual(p.free.qsize(),3)
        self.assertEqual(sum(s.nbytes for s in p.slots),3*SLOT_BYTES)
        silent=SilentTimingSink();q=SpeechPipeline(self.engine,silent,lambda *a,**k:None);q.start(segments*3,12);time.sleep(.15);start=time.perf_counter();q.cancel();self.assertTrue(q.join(5));self.assertEqual(q.free.qsize(),3)
        self.evidence['pipeline']={'real_native_segments':4,'ordered':True,'pool_bytes':sum(s.nbytes for s in p.slots),'cancel_and_join_ms':(time.perf_counter()-start)*1000,'output_sink':'checksum; separate cancellation sink is silent real-wall-time','not_audible_playback':True,'events':events}
    def test_06_pipeline_failure_releases_all_slots_and_recovers(self):
        sink=ChecksumSink();p=SpeechPipeline(self.engine,sink);original=p.tts.synthesize_into
        def failed(*args):raise OSError('injected card/synthesis failure')
        p.tts.synthesize_into=failed;p.start([{'text':'The moon is bright.'}],21);self.assertTrue(p.join(5));self.assertIsNotNone(p.error);self.assertEqual(p.free.qsize(),3)
        p.tts.synthesize_into=original;p.start([{'text':'The moon is bright.'}],22);self.assertTrue(p.join(5));self.assertIsNone(p.error);self.assertEqual(sink.count,1)
    def test_07_holiday_facets_and_topic_switch(self):
        d=HolidayDialogue(rng=random.Random(1));self.assertIn('December 25',d.route('What is Christmas?',0)['text'])
        self.assertIn('December 25',d.route('When is it?',1)['text']);self.assertIn('music',d.route('What do people usually do?',2)['text']);self.assertIn('not everyone',d.route('Does everyone celebrate it?',3)['text'])
        d=HolidayDialogue();d.route('What is Halloween?',0);self.assertIn('October 31',d.route('When is it?',1)['text']);d.route('What about Christmas?',2);self.assertIn('December 25',d.route('When is it?',3)['text'])
        d.route('What is Halloween?',10);d.route('When is it?',131);self.assertIsNone(d.state['holiday'])
    def test_08_six_four_turn_groups_per_holiday(self):
        d=HolidayDialogue();count=0
        for holiday,groups in d.groups.items():
            self.assertEqual(len(groups),6)
            for group in groups:
                d.clear();first=d.route(group['triggers'][0],0);self.assertEqual(first['state']['topic'],group['topic'])
                for i,q in enumerate(['yes','tell me more','what else'],2):self.assertIn('.'+str(i),d.route(q,i)['decision'])
                count+=1
        self.evidence['holiday_groups']={'groups':count,'turns':count*4,'contextual_facets_separately_tested':True}
    def test_09_story_names_another_courtesy_and_boundaries(self):
        d=HolidayDialogue(rng=random.Random(2));a=d.route('Can I hear The Blue Scarf?',0);self.assertEqual(a['story_id'],'blue_scarf')
        d.route('Thank you, Buddy.',1);self.assertEqual(d.state['last_story'],'blue_scarf');b=d.route('Another one, please.',2);self.assertNotEqual(a['story_id'],b['story_id'])
        d=HolidayDialogue();self.assertEqual(d.route('Read "The Blue Scarf".',0)['story_id'],'blue_scarf');self.assertEqual(d.route('The Owl Bridge',1)['story_id'],'owl_bridge')
        for q in ['Do not tell me a story','I wish I could hear The Blue Scarf','My friend said stop','Read "stop"']:
            self.assertEqual(d.route(q,2)['action'],'speak')
        self.assertEqual(d.route('stop',3)['action'],'stop');self.assertEqual(d.route('goodbye',4)['action'],'goodbye')
        d=HolidayDialogue();choice=d.route('Read the lantern road story',0);self.assertEqual(choice['decision'],'stories.choose_two');self.assertEqual(len(d.state['pending_choice']),2);self.assertEqual(d.route('first',1)['action'],'story')
        d.route('What is the Sun?',2);self.assertEqual(d.route('another one please',3)['action'],'speak')
    def test_10_all_story_segments_and_real900second_length(self):
        for sid in ['lantern_path','blue_scarf','kind_pumpkin','owl_bridge']:
            document=json.loads((ROOT/f'tf-card/common/stories/{sid}.segments.json').read_text());text=(ROOT/f'tf-card/common/stories/{sid}.txt').read_text()
            self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),document['source_sha256'])
            for s in document['segments']:
                self.assertEqual(text[s['source_start']:s['source_end']].strip(),s['text']);self.assertLessEqual(s['duration_s']+s['pause_ms']/1000,5);self.assertEqual(s['clipped_samples'],0)
            if sid=='lantern_path':self.assertGreaterEqual(document['total_audio_seconds'],900)
        self.evidence['long_story']={'actual_nano_seconds':json.loads((ROOT/'tf-card/common/stories/lantern_path.segments.json').read_text())['total_audio_seconds'],'real15minute_playback':'pending','human_listening':'pending'}
    def test_11_card_integrity_voice_and_path_rejection(self):
        validate_card(ROOT/'tf-card','christmas');validate_card(ROOT/'tf-card','halloween')
        for invalid in ['../christmas','/christmas','C:/christmas','..\\christmas']:
            with self.assertRaises(RuntimeError):validate_card(ROOT/'tf-card',invalid)
        directory=REPORT_DIR/'test-cards';directory.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            card=Path(tmp);(card/'christmas').mkdir();manifest=json.loads((ROOT/'tf-card/christmas/manifest.json').read_text());manifest['voice_id']='wrong'
            (card/'christmas/manifest.json').write_text(json.dumps(manifest))
            with self.assertRaisesRegex(RuntimeError,'voice_id'):validate_card(card,'christmas')
            manifest['voice_id']='en_us_e12nano';manifest['files']={};(card/'christmas/manifest.json').write_text(json.dumps(manifest))
            with self.assertRaisesRegex(RuntimeError,'nonempty'):validate_card(card,'christmas')
    def test_12_fallback_variants_same_action_and_no_repeat(self):
        d=HolidayDialogue(rng=random.Random(3))
        for kind in FALLBACKS:
            values=[d.fallback(kind) for _ in range(3)];self.assertEqual(len({x['text'] for x in values}),3);self.assertEqual({x['action'] for x in values},{'speak'})
    def test_13_preserve_real_asr_and24_common_answers(self):
        actual,_=self.engine.asr(read_wav(ROOT/'samples/goforward.wav'));self.assertEqual(actual,'go forward ten meters')
        d=HolidayDialogue()
        for entry in d.common.entries:
            for question in entry['questions']:
                result=d.route(question,0);self.assertEqual(result.get('decision'),entry['answer_id'])
    def test_14_event_log_concurrency_and_bounded_callback_status(self):
        from event_log import EventLog
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        import event_log
        from datetime import datetime
        class Clock:
            @staticmethod
            def now(zone):time.sleep(0);return datetime.now(zone)
        import uuid
        path=REPORT_DIR/('threaded-log-fixture-'+uuid.uuid4().hex+'.jsonl')
        log=EventLog(path,source_mode='mechanical_fixture_not_human')
        with patch.object(event_log,'datetime',Clock),contextlib.redirect_stdout(io.StringIO()):
            with ThreadPoolExecutor(max_workers=8) as executor:list(executor.map(lambda worker:[log.emit('fixture',worker=worker) for _ in range(20)],range(8)))
        rows=[json.loads(x) for x in path.read_text().splitlines()];self.assertEqual([x['sequence'] for x in rows],list(range(1,161)))
        from holiday_audio import DeviceSink
        from types import SimpleNamespace
        sink=DeviceSink();sink.stream=SimpleNamespace(latency=.02)
        out=memoryview(bytearray(960));timing=SimpleNamespace(outputBufferDacTime=1)
        for _ in range(1000):sink._callback(out,480,timing,'injected_underflow')
        self.assertEqual(len(sink.errors),8);self.assertEqual(sink.error_counts['callback_status'],1000)
    def test_15_polite_request_frames_and_story_intent_scope(self):
        for q in ['Can you tell me when Christmas is?','When do people celebrate Christmas?']:
            with self.subTest(q=q):self.assertIn('December 25',HolidayDialogue().route(q,0)['text'])
        self.assertIn('October 31',HolidayDialogue().route('When do people celebrate Halloween?',0)['text'])
        for q in ['Please tell me a story.','Could you read me a story?','Can I hear a story?']:
            with self.subTest(q=q):self.assertEqual(HolidayDialogue().route(q,0)['action'],'story')
        self.assertEqual(HolidayDialogue().route('I would like to hear The Blue Scarf.',0)['story_id'],'blue_scarf')
        for q in ['I wish I could hear The Blue Scarf.','Could you not read a story?','My friend said read The Blue Scarf.']:
            with self.subTest(q=q):self.assertNotEqual(HolidayDialogue().route(q,0)['action'],'story')
    def test_16_single_overlay_package_is_independently_usable(self):
        import zipfile
        for holiday in ['christmas','halloween']:
            with tempfile.TemporaryDirectory(dir=REPORT_DIR) as tmp:
                with zipfile.ZipFile(ROOT/f'packages/EN-HOLIDAY-001-{holiday}-v1.zip') as z:z.extractall(tmp)
                d=HolidayDialogue(Path(tmp),holiday=holiday)
                self.assertEqual(set(d.cards),{holiday});self.assertEqual(d.route('What is '+holiday+'?',0)['state']['holiday'],holiday)

if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(HolidayChecks);stream=io.StringIO();result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    (REPORT_DIR/'EN-HOLIDAY-001-check-output.txt').write_text(stream.getvalue());print(stream.getvalue())
    (REPORT_DIR/'EN-HOLIDAY-001-check-status.json').write_text(json.dumps({'tests':result.testsRun,'passed':result.wasSuccessful(),'failures':len(result.failures),'errors':len(result.errors),'audio_devices_opened':False,'real15minute_playback':'pending','real1hour_stress':'pending','human20':'pending','S3':'pending'},indent=2)+'\n')
    raise SystemExit(0 if result.wasSuccessful() else 1)
