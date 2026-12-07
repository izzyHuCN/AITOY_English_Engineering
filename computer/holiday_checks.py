"""EN-HOLIDAY-001 silent mechanical/native regression. No audio devices opened."""
from pathlib import Path
import os
import contextlib,ctypes as C,hashlib,io,json,random,tempfile,threading,time,unittest
import numpy as np
from engines import Engines,ROOT,read_wav
from bounded_tts import BoundedTTS,SLOT_BYTES,SynthesisCancelled
from holiday_controls import ButtonDebouncer,Controller
from button_settings import LONG_PRESS_MS
from holiday_dialogue import HolidayDialogue,FALLBACKS,social_reply
from router import normalize
from holiday_cards import validate_card
from content_preflight import sentence_segments,preflight_story
from speech_pipeline import SpeechPipeline,SilentTimingSink,ResumeStorySegments
from holiday_runtime import HolidayRuntime
REPORT_DIR=Path(os.environ.get('AITOY_VERIFY_OUTPUT',str(ROOT/'reports'))).resolve()
REPORT_DIR.mkdir(parents=True,exist_ok=True)

class ChecksumSink:
    def __init__(self):self.count=0;self.hashes=[];self.flushed=0
    def play(self,slot,n,cancel):
        if not cancel.is_set():self.count+=1;self.hashes.append(hashlib.sha256(memoryview(slot).cast('B')[:n*2]).hexdigest())
    def flush(self):self.flushed+=1

class ControlledSink:
    """A sink that blocks inside play() so a bookmark can be read mid-buffer."""
    def __init__(self):
        self.position=0;self.started=threading.Event();self.release=threading.Event();self.flushes=0
    def play(self,slot,n,cancel):
        self.started.set()
        while not self.release.wait(.01):
            if cancel.is_set():return
    def flush(self):
        self.flushes+=1;self.release.set()

class HolidayChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=Engines();cls.evidence={'scope':'silent native/code tests; no microphone, speaker or window; no human or S3 acceptance'}
    @classmethod
    def tearDownClass(cls):
        cls.engine.close();(REPORT_DIR/'EN-HOLIDAY-001-checks.json').write_text(json.dumps(cls.evidence,indent=2)+'\n')
    def test_01_button_thresholds_edges_and_no_short_after_long(self):
        for duration,expect in [(29,[]),(30,['TalkShort']),(LONG_PRESS_MS-1,['TalkShort']),(LONG_PRESS_MS,['TalkLong']),(LONG_PRESS_MS+1,['TalkLong'])]:
            b=ButtonDebouncer();self.assertEqual(b.press('Talk',0),[]);self.assertEqual(b.release('Talk',duration),expect)
        b=ButtonDebouncer();b.press('Music',0);self.assertEqual(b.poll(LONG_PRESS_MS-1),[]);self.assertEqual(b.poll(LONG_PRESS_MS),['MusicLong']);self.assertEqual(b.poll(5000),[]);self.assertEqual(b.release('Music',5001),[])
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
        c=Controller();c.handle('MusicShort');effects=c.handle('TalkShort')
        self.assertTrue(c.talk);self.assertEqual(c.mode,'interrupted');self.assertIn('listen',effects)
        self.assertEqual(c.handle('TalkShort'),['flush_output','cancel_generation','clear_queue','wait_compute_release','listen']);self.assertEqual(c.mode,'listening')
    def test_02b_every_audible_interruption_requests_notice(self):
        for mode in ('music','speaking','opening'):
            c=Controller();c.talk=True;c.mode=mode
            effects=c.handle('TalkShort')
            self.assertTrue(c.talk);self.assertEqual(c.mode,'interrupted');self.assertIn('listen',effects)
            self.assertNotIn('submit_recording',effects)
        c=Controller();c.talk=True;c.mode='processing'
        effects=c.handle('TalkShort')
        self.assertTrue(c.talk);self.assertEqual(c.mode,'listening');self.assertIn('listen',effects)
    def test_02c_damaged_number_requests_only_confirm(self):
        d=HolidayDialogue(ROOT.parent/'production_library/user-test-011',rng=random.Random(11))
        for raw in ('story to','play stary to','story number to'):
            d.clear();answer=d.route(raw,0,input_mode='asr_final')
            self.assertEqual(answer['decision'],'media.number_confirmation')
            self.assertTrue(answer.get('requires_confirmation'))
            self.assertEqual([row['id'] for row in answer['proposed_media']],['S002'])
            confirmed=d.route('yes',50,input_mode='asr_final')
            self.assertEqual((confirmed['action'],confirmed['story_id']),('story','S002'))
        d.clear();exact=d.route('story two',0,input_mode='asr_final')
        self.assertEqual((exact['decision'],exact['story_id']),('media.catalog_number','S002'))
        d.clear();guarded=d.route('track a tin',0,input_mode='asr_final')
        self.assertNotIn(guarded['decision'],('media.catalog_number','media.number_confirmation','media.name_confirmation'))

    def test_02d_acoustic_only_number_rescue_asks_one_confirmation(self):
        import hotword_spot as H
        from router import normalize
        from holiday_dialogue import request_frame
        d=HolidayDialogue(ROOT.parent/'production_library/user-test-011',rng=random.Random(12))
        scores={'stary w':(0.0,1,10),'story one':(-3.25,1,10),'story two':(-16.25,1,19),
                'track aeion':(0.0,1,21),'track eight':(-12.0,1,15),'track one':(-14.25,1,21)}
        def fake(text):return scores.get(text)
        raw=normalize('stary w');base=d.route(raw,0,input_mode='asr_final')
        self.assertEqual(base['decision'],'fallback.unclear')
        out=H.rescue(d,base,raw,request_frame(raw)[0],fake,27)
        self.assertEqual(out['action'],'speak')
        self.assertEqual(out['decision'],'media.name_confirmation')
        self.assertTrue(out['requires_confirmation'])
        self.assertEqual([(row['kind'],row['id']) for row in out['proposed_media']],[('story','S001')])
        self.assertTrue(out['acoustic_rescue'])
        self.assertEqual(out['rescue_mode'],'number_acoustic')
        d.clear();weak=normalize('track aeion');base=d.route(weak,0,input_mode='asr_final')
        self.assertEqual(base['decision'],'fallback.unclear')
        same=H.rescue(d,base,weak,request_frame(weak)[0],fake,38)
        self.assertEqual(same['decision'],'fallback.unclear')
        self.assertFalse(same.get('acoustic_rescue',False))
    def test_02e_damaged_story_request_asks_one_holiday_confirmation(self):
        d=HolidayDialogue(ROOT.parent/'production_library/user-test-011',rng=random.Random(13))
        for raw in ('tell me a creesman story','beaecreasa story','tell me a crest mast story',
                    'tell me a creeseman story','tell me a creesman story'):
            d.clear();answer=d.route(raw,0,input_mode='asr_final')
            self.assertEqual(answer['decision'],'stories.asr_confirmation')
            self.assertEqual(answer['action'],'speak')
            self.assertTrue(answer.get('requires_confirmation'))
            self.assertIn('Would you like a Christmas story?',answer['text'])
            self.assertNotEqual(answer['action'],'story')
            confirmed=d.route('yes',50,input_mode='asr_final')
            self.assertEqual(confirmed['action'],'story')
            self.assertIn(confirmed['story_id'],[row['story_id'] for row in d.catalog])
        for raw in ('tell me a crema story','tell me a crime story','tell me a cross story'):
            d.clear();short=d.route(raw,0,input_mode='asr_final')
            self.assertNotEqual(short.get('decision'),'stories.asr_confirmation')
        d.clear();clean=d.route('tell me a story',0,input_mode='asr_final')
        self.assertEqual(clean['action'],'story')
        d.clear();answer=d.route('tell me a creesman story',0,input_mode='asr_final')
        refused=d.route('no',30,input_mode='asr_final')
        self.assertNotEqual(refused['action'],'story')
        self.assertNotEqual(refused.get('decision'),'stories.asr_confirmation')
    def test_02f_control_near_miss_guard_and_finite_forms(self):
        from bargein import command_from_text
        d=HolidayDialogue(ROOT.parent/'production_library/user-test-011',rng=random.Random(14))
        for raw in ('coneu','contigu'):
            d.clear();answer=d.route(raw,0,input_mode='asr_final')
            self.assertNotEqual(answer.get('decision'),'media.name_confirmation')
            self.assertNotEqual(answer.get('action'),'story')
            self.assertNotEqual(answer.get('action'),'music')
        for raw in ('stock','do','dog','contain','content','country','can you'):
            d.clear();answer=d.route(raw,0,input_mode='asr_final')
            self.assertNotIn(answer.get('action'),('stop','goodbye','story','music'))
            self.assertFalse(str(answer.get('decision','')).startswith('control.'))
        for raw,action in (('stopb','stop'),('by bye r','goodbye')):
            d.clear();answer=d.route(raw,0,input_mode='asr_final')
            self.assertEqual(answer['action'],action)
        for raw,command in (('stopb','Stop'),('coneu','Continue'),('comtenu','Continue'),('bybyer','Goodbye')):
            self.assertEqual(command_from_text(raw),command)
        for raw in ('stock','do','dog','contain','content','country','can you'):
            self.assertIsNone(command_from_text(raw))
        d.clear();star=d.route('starry to',0,input_mode='asr_final')
        self.assertEqual(star['decision'],'media.number_confirmation')
        self.assertTrue(star.get('requires_confirmation'))
        self.assertEqual([(row['kind'],row['id']) for row in star['proposed_media']],[('story','S002')])
        self.assertEqual(d.route('yes',20,input_mode='asr_final')['story_id'],'S002')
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
                # This bounded capability reply intentionally shadows the older
                # everyday.help answer for these two direct questions; the 030
                # verifier already checks social.capabilities.
                expected='social.capabilities' if question=='What can you do?' else ('social.greeting' if social_reply(normalize(question)) else entry['answer_id'])
                result=d.route(question,0);self.assertEqual(result.get('decision'),expected)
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
    def test_17_social_turns_are_exact_and_do_not_become_unclear(self):
        for q in ['hello','hello buddy','hi','how are you','what is your name','nice to meet you']:
            for mode in ('typed','asr_final'):
                with self.subTest(q=q,mode=mode):
                    result=HolidayDialogue().route(q,0,input_mode=mode)
                    self.assertEqual(result['action'],'speak');self.assertNotEqual(result.get('decision'),'fallback.unclear');self.assertTrue(result['text'])
        for q in ['helo','hallo','hulo','kalo','helo buddy']:
            with self.subTest(q=q):
                result=HolidayDialogue().route(q,0,input_mode='asr_final')
                self.assertEqual(result['decision'],'social.greeting');self.assertEqual(result['action'],'speak')
        self.assertNotEqual(HolidayDialogue().route('hello, tell me a story',0).get('decision'),'social.greeting')
    def test_18_story_resume_source_segment_and_trim(self):
        source=[{'text':'one','number':0},{'text':'two','number':1},{'text':'three','number':2}]
        resumed=ResumeStorySegments(source,1,120)
        self.assertEqual(len(resumed),2)
        rows=list(resumed)
        self.assertEqual([row['text'] for row in rows],['two','three'])
        self.assertEqual([row['number'] for row in rows],[1,2])
        self.assertEqual(rows[0]['trim_start_samples'],120)
        self.assertNotIn('trim_start_samples',rows[1])
        self.assertEqual(len(ResumeStorySegments(source,3,0)),0)

    def test_19_pipeline_bookmark_is_independent_of_the_buffer(self):
        sink=ControlledSink()
        pipeline=SpeechPipeline(self.engine,sink)
        pipeline.start([{'text':'Hello there.'},{'text':'Second sentence.'}],1)
        self.assertTrue(sink.started.wait(30),'speech playback did not start')
        with pipeline.position_lock:current=dict(pipeline.current) if pipeline.current else None
        self.assertIsNotNone(current)
        offset=max(1,min(current['samples']//4,current['samples']-1))
        sink.position=offset*2
        bookmark=pipeline.bookmark()
        self.assertEqual((bookmark['segment'],bookmark['offset_samples']),(0,offset))
        self.assertFalse(bookmark['music'])
        pipeline.cancel();self.assertTrue(pipeline.join(10))
        wav=ROOT.parent/'production_library/user-test-011/common/music/M001.wav'
        sink=ControlledSink();pipeline=SpeechPipeline(self.engine,sink)
        pipeline.start([],2,music=wav,music_start_sample=24000)
        self.assertTrue(sink.started.wait(30),'music playback did not start')
        with pipeline.position_lock:current=dict(pipeline.current) if pipeline.current else None
        self.assertEqual(current.get('start_sample'),24000)
        sink.position=4800
        bookmark=pipeline.bookmark()
        self.assertEqual(bookmark['sample_offset'],26400)
        self.assertTrue(bookmark['music'])
        pipeline.cancel();self.assertTrue(pipeline.join(10))
        source=[{'text':'one','number':0},{'text':'two','number':1}]
        sink=ControlledSink();pipeline=SpeechPipeline(self.engine,sink)
        pipeline.start(ResumeStorySegments(source,1,240),3)
        self.assertTrue(sink.started.wait(30),'resumed speech playback did not start')
        with pipeline.position_lock:current=dict(pipeline.current) if pipeline.current else None
        self.assertEqual(current['number'],1)
        self.assertGreater(current['samples'],2400)
        sink.position=4800
        bookmark=pipeline.bookmark()
        self.assertEqual((bookmark['segment'],bookmark['offset_samples']),(1,240+2400))
        pipeline.cancel();self.assertTrue(pipeline.join(10))
        sink=ControlledSink();pipeline=SpeechPipeline(self.engine,sink)
        pipeline.start([],4,music=wav,music_start_sample=240000)
        self.assertTrue(sink.started.wait(30),'resumed music playback did not start')
        with pipeline.position_lock:current=dict(pipeline.current) if pipeline.current else None
        self.assertEqual(current['start_sample'],240000)
        sink.position=current['samples']*2
        bookmark=pipeline.bookmark()
        self.assertEqual((bookmark['segment'],bookmark['sample_offset']),(current['number']+1,current['start_sample']+current['samples']))
        pipeline.cancel();self.assertTrue(pipeline.join(10))

    def test_20_voice_stop_freezes_a_bookmark_without_pausing_the_sink(self):
        class FakePipeline:
            def __init__(self):self.cancelled=0
            def is_alive(self):return True
            def bookmark(self):return {'segment':2,'offset_samples':480,'sample_offset':40480,'samples':24000,'music':False}
            def cancel(self):self.cancelled+=1
        class FakeSink:
            def __init__(self):self.flushed=0
            def flush(self):self.flushed+=1
        events=[];pipeline=FakePipeline();sink=FakeSink()
        runtime=object.__new__(HolidayRuntime)
        runtime.state_lock=threading.RLock();runtime.closed=False;runtime.bargein=None
        runtime.controller=Controller();runtime.controller.generation=7;runtime.controller.mode='speaking';runtime.controller.talk=True
        runtime.pipeline=pipeline;runtime.sink=sink;runtime.active_play={'kind':'story','story_id':'S002','segments':[]};runtime.paused_bookmark=None
        runtime.emit=lambda *a,**k:events.append((a,k))
        runtime._voice_command(7,'Stop','stop')
        self.assertEqual(runtime.controller.mode,'paused')
        self.assertTrue(runtime.controller.talk)
        self.assertEqual(runtime.paused_bookmark['position']['offset_samples'],480)
        self.assertEqual(pipeline.cancelled,1);self.assertEqual(sink.flushed,1)
        event=events[-1][1];self.assertEqual(event['effect'],'paused_with_bookmark');self.assertEqual(event['bookmark']['segment'],2)

    def test_21_resume_playback_uses_saved_segment_and_sample(self):
        class FakePipeline:
            def __init__(self):self.starts=[]
            def start(self,segments,generation):self.starts.append((segments,generation))
            def is_alive(self):return False
            def join(self,*args):return True
            def cancel(self):pass
        def make():
            runtime=object.__new__(HolidayRuntime)
            runtime.state_lock=threading.RLock();runtime.closed=False;runtime.bargein=None;runtime.pipeline=FakePipeline()
            runtime.controller=Controller();runtime.controller.generation=3;runtime.controller.talk=True;runtime.controller.mode='paused'
            runtime.active_play=None;runtime.paused_bookmark=None;runtime.mic_cancel=threading.Event();runtime.listened=False
            runtime.dialogue=type('D',(),{'last_time':0.0})()
            runtime.emit=lambda *a,**k:None
            runtime._wait_pipeline=lambda g,drain=True:None
            runtime._start_bargein=lambda g:None
            runtime._stop_bargein=lambda *a:None
            runtime._listen=lambda g:setattr(runtime,'listened',True)
            return runtime
        runtime=make();segments=[{'text':'a'},{'text':'b'}]
        runtime.paused_bookmark={'play':{'kind':'story','story_id':'S002','segments':segments},'position':{'segment':1,'offset_samples':240,'sample_offset':24240}}
        self.assertTrue(runtime._resume_playback(3))
        wrapped,generation=runtime.pipeline.starts[0]
        self.assertEqual(generation,3);self.assertIsInstance(wrapped,ResumeStorySegments)
        rows=list(wrapped);self.assertEqual([row['text'] for row in rows],['b']);self.assertEqual(rows[0]['trim_start_samples'],240)
        self.assertIsNone(runtime.paused_bookmark);self.assertTrue(runtime.listened)
        runtime=make();runtime.controller.generation=3;runtime.controller.talk=True
        runtime.paused_bookmark={'play':{'kind':'music','track':4,'file':'M005.wav','title':'x'},'position':{'sample_offset':12345}}
        seen=[]
        runtime._play_music=lambda g,start_track=None,start_sample=0:seen.append((g,start_track,start_sample))
        self.assertTrue(runtime._resume_playback(3))
        self.assertEqual(seen,[(3,4,12345)]);self.assertTrue(runtime.listened)

    def test_22_closing_talk_long_press_clears_the_paused_bookmark(self):
        import queue
        class FakePipeline:
            def __init__(self):self.cancelled=0
            def cancel(self):self.cancelled+=1
        class FakeSink:
            def __init__(self):self.flushed=0
            def flush(self):self.flushed+=1
        runtime=object.__new__(HolidayRuntime)
        runtime.state_lock=threading.RLock();runtime.controller=Controller()
        runtime.controller.generation=7;runtime.controller.talk=True;runtime.controller.mode='paused'
        runtime.active_play={'kind':'story','story_id':'S002','segments':[]}
        runtime.paused_bookmark={'play':{'kind':'story'},'position':{'segment':1,'offset_samples':0}}
        runtime.pipeline=FakePipeline();runtime.sink=FakeSink();runtime.bargein=None
        runtime.mic_cancel=threading.Event();runtime.mic_submit=threading.Event();runtime.commands=queue.Queue()
        runtime.emit=lambda *a,**k:None
        runtime.handle('TalkLong')
        self.assertFalse(runtime.controller.talk)
        self.assertIsNone(runtime.active_play)
        self.assertIsNone(runtime.paused_bookmark)
        generation,intent,reset=runtime.commands.get_nowait()
        self.assertEqual((intent,reset),('close_talk',True))
        self.assertEqual(runtime.pipeline.cancelled,1);self.assertEqual(runtime.sink.flushed,1)

    def test_23_acoustic_continue_is_bounded_and_conservative(self):
        from bargein import acoustic_continue_decision
        for scores in (
            {'continue':-1.21875,'stop':-3.5,'good bye':-3.357143,'bye bye':-4.625,'yes':-3.75,'no':-2.625},
            {'continue':-0.4375,'stop':-3.0625,'good bye':-3.321429,'bye bye':-3.791667,'yes':-3.083333,'no':-2.375},
            {'continue':-1.125,'stop':-2.625,'good bye':-3.285714,'bye bye':-4.166667,'yes':-3.416667,'no':-1.875},
            {'continue':-1.15625,'stop':-4.9375,'good bye':-5.142857,'bye bye':-5.791667,'yes':-4.833333,'no':-1.625},
        ):
            evidence=acoustic_continue_decision(scores)
            self.assertIsNotNone(evidence)
            self.assertEqual(evidence['best'],'continue')
            self.assertGreaterEqual(evidence['margin'],0.4)
        for scores in (
            {'continue':-2.34375,'stop':-3.0625,'good bye':-3.535714,'bye bye':-3.75,'yes':-2.5,'no':-2.625},
            {'continue':-1.4375,'stop':-1.8125,'good bye':-1.785714,'bye bye':-1.583333,'yes':-1.25,'no':-1.375},
            {'continue':-3.97,'stop':-4.5,'good bye':-4.2,'bye bye':-4.6,'yes':-3.8,'no':-3.9},
        ):
            self.assertIsNone(acoustic_continue_decision(scores))
        self.assertIsNone(acoustic_continue_decision({'continue':-0.5,'stop':-0.89}))
        self.assertIsNone(acoustic_continue_decision({'continue':-0.5,'stop':-0.49}))

    def test_24_acoustic_continue_gate_requires_paused_fallback(self):
        class FakeEngine:
            def score_phrase(self, phrase):
                values={'continue':-1.21875,'stop':-3.5,'good bye':-3.357143,'bye bye':-4.625,'yes':-3.75,'no':-2.625}
                return (values[phrase]*len(phrase.replace(' ','')),0,0)
        events=[];resumed=[]
        runtime=object.__new__(HolidayRuntime)
        runtime.paused_bookmark={'play':{},'position':{}}
        runtime.engine=FakeEngine()
        runtime.emit=lambda *a,**k:events.append((a,k))
        runtime._resume_playback=lambda g:resumed.append(g) or True
        self.assertTrue(runtime._acoustic_continue(9,'cantiu',{'decision':'fallback.unclear'}))
        self.assertEqual(resumed,[9])
        self.assertEqual(events[-1][1]['best'],'continue')
        self.assertGreaterEqual(events[-1][1]['margin'],0.4)
        self.assertFalse(runtime._acoustic_continue(9,'cantiu',{'decision':'fallback.knowledge'}))
        runtime.paused_bookmark=None
        self.assertFalse(runtime._acoustic_continue(9,'cantiu',{'decision':'fallback.unclear'}))

    def test_25_dialogue_expansion_and_confirmation_state(self):
        d=HolidayDialogue(ROOT.parent/'production_library/user-test-011',rng=random.Random(35))
        self.assertEqual(len(d.common.entries),60)
        self.assertEqual(sum(len(e['questions']) for e in d.common.entries),183)
        for raw,expected in (
            ('was your name','identity.name'),
            ('was the weather today','everyday.weather'),
            ('introduce yourself','identity.introduce'),
            ('i am hungry','everyday.hungry'),
            ('can you talk with me','everyday.talk'),
        ):
            d.clear();self.assertEqual(d.route(raw,0).get('decision'),expected)
        for raw in ('play a gain','play a game with me','play view it forty six','play hon ta'):
            d.clear();answer=d.route(raw,0,input_mode='asr_final')
            self.assertNotEqual(answer.get('decision'),'stories.asr_confirmation')
            self.assertNotEqual(answer.get('action'),'story')
        d.clear();partial=d.route('tia hallowe story',0,input_mode='asr_final')
        self.assertEqual(partial.get('decision'),'stories.asr_confirmation')
        self.assertEqual(partial.get('proposed_holiday'),'halloween')
        d.clear();first=d.route('tell me a creesman story',0,input_mode='asr_final')
        self.assertEqual(first.get('decision'),'stories.asr_confirmation')
        damaged=d.route('yes the',1,input_mode='asr_final')
        self.assertEqual(damaged.get('decision'),'fallback.unclear')
        self.assertEqual(d.state.get('topic'),'story_confirm')
        confirmed=d.route('yes',2,input_mode='asr_final')
        self.assertEqual(confirmed.get('action'),'story')
        self.assertIn(confirmed.get('story_id'),[row['story_id'] for row in d.catalog])

    def test_26_acoustic_continue_blocks_ordinary_words(self):
        from bargein import acoustic_continue_blocked
        for raw in ('contain','content','country','can you','cannot'):
            self.assertTrue(acoustic_continue_blocked(raw))
        for raw in ('cantiu','conini','contenu','containue'):
            self.assertFalse(acoustic_continue_blocked(raw))
        class FakeEngine:
            def score_phrase(self, phrase):
                values={'continue':-1.21875,'stop':-3.5,'good bye':-3.357143,'bye bye':-4.625,'yes':-3.75,'no':-2.625}
                return (values[phrase]*len(phrase.replace(' ','')),0,0)
        events=[];resumed=[]
        runtime=object.__new__(HolidayRuntime)
        runtime.paused_bookmark={'play':{},'position':{}}
        runtime.engine=FakeEngine()
        runtime.emit=lambda *a,**k:events.append((a,k))
        runtime._resume_playback=lambda g:resumed.append(g) or True
        self.assertFalse(runtime._acoustic_continue(9,'contain',{'decision':'fallback.unclear'}))
        self.assertEqual(resumed,[])
        self.assertEqual(events[-1][1].get('reason'),'ordinary_word_guard')
        self.assertTrue(runtime._acoustic_continue(9,'cantiu',{'decision':'fallback.unclear'}))
        self.assertEqual(resumed,[9])

    def test_27_acoustic_intent_rescue_is_bounded(self):
        d=HolidayDialogue(ROOT.parent/'production_library/user-test-011',rng=random.Random(36))
        class FakeEngine:
            def score_phrase(self,phrase):
                values={'weather today':-1.02,'what day is it':-2.66,'tell me about whales':-4.6,'play a game':-0.25}
                return (values.get(phrase,-10.0)*len(phrase.replace(' ','')),0,0)
        engine=FakeEngine()
        d.clear();rescued=d.acoustic_answer(engine,'was the wedd light to day')
        self.assertEqual(rescued.get('decision'),'everyday.weather')
        self.assertEqual(rescued['acoustic_intent_rescue']['best'],'everyday.weather')
        self.assertGreaterEqual(rescued['acoustic_intent_rescue']['score'],-1.35)
        for raw in ('play again','play music','contain','play view it forty six'):
            d.clear();self.assertIsNone(d.acoustic_answer(engine,raw))
        d.clear();d.state['topic']='story_confirm'
        self.assertIsNone(d.acoustic_answer(engine,'was the wedd light to day'))

    def test_28_real_acoustic_intent_rescue_and_negative(self):
        root=ROOT/'output/asr-captures/04bb87abb72444528d529c5a7c310d2c'
        positive=root/'utterance_0014_generation_4.wav';negative=root/'utterance_0021_generation_4.wav'
        if not positive.is_file() or not negative.is_file():self.skipTest('16:28 ASR samples are not installed')
        d=HolidayDialogue(ROOT.parent/'production_library/user-test-011',rng=random.Random(37))
        text,_=self.engine.asr(read_wav(positive))
        self.assertEqual(d.route(text,input_mode='asr_final').get('decision'),'fallback.unclear')
        rescued=d.acoustic_answer(self.engine,text)
        self.assertIsNotNone(rescued)
        self.assertEqual(rescued.get('decision'),'everyday.weather')
        self.assertGreaterEqual(rescued['acoustic_intent_rescue']['score'],-1.35)
        text,_=self.engine.asr(read_wav(negative))
        d.clear();self.assertIsNone(d.acoustic_answer(self.engine,text))

    def test_29_holiday_music_request_is_playable(self):
        d=HolidayDialogue(ROOT.parent/'production_library/user-test-011',holiday='christmas')
        for raw in ('play christmas music','play some christmas music'):
            d.clear();answer=d.route(raw,input_mode='asr_final')
            self.assertEqual(answer.get('action'),'music')
            self.assertEqual(answer.get('decision'),'music.holiday_request')
            self.assertEqual(answer.get('music_id'),'M001')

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