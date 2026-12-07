"""Meaningful native/offline, text-boundary and audio-controller checks.

No synthetic or fixture input is counted as a real-user microphone conversation.
"""
from pathlib import Path
import ctypes as C,hashlib,json,socket,time,unittest,wave
import numpy as np
from engines import Engines,ROOT,G2PStats,read_wav,write_wav
from router import Router
from session import Session
from audio_loop import Endpoint,Cancelled,Audio

class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router=Router();cls.engine=Engines();cls.evidence={}
    @classmethod
    def tearDownClass(cls):
        cls.engine.close();(ROOT/'reports').mkdir(exist_ok=True)
        (ROOT/'reports/check-evidence.json').write_text(json.dumps(cls.evidence,indent=2)+'\n')
    def test_01_real_prerecorded_wav(self):
        text,stats=self.engine.asr(read_wav(ROOT/'samples/goforward.wav'))
        self.assertEqual(text,'go forward ten meters')
        self.evidence['human_prerecorded_asr']={'actual':text,'reference':'go forward ten meters',**stats}
    def test_02_actual_new_text_nano(self):
        text='Hello! A small green turtle is walking beside the lake today.'
        pcm,stats=self.engine.tts(text)
        self.assertGreater(len(pcm),24000);self.assertGreater(np.std(pcm),100)
        self.assertLessEqual(int(abs(pcm.astype(np.int32)).max()),21300)
        path=ROOT/'output/new_nano.wav';write_wav(path,pcm)
        self.evidence['new_nano']={'text':text,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),**stats}
    def test_03_72_questions_actual_answer_ids(self):
        self.assertEqual(len(self.router.entries),24)
        self.assertEqual(len({e['domain'] for e in self.router.entries}),6)
        for e in self.router.entries:
            self.assertEqual(len(e['questions']),3)
            for q in e['questions']:
                with self.subTest(q=q):self.assertEqual(self.router.route(q).answer_id,e['answer_id'])
        self.evidence['text_questions']={'topics':24,'variants':72,'domains':6}
    def test_04_all_library_answers_real_synthesis(self):
        stats=[]
        for e in self.router.entries:
            text=self.router.answer(e,1).text
            with self.subTest(answer_id=e['answer_id']):
                pcm,t=self.engine.tts(text);self.assertGreater(len(pcm),2400)
                stats.append({'answer_id':e['answer_id'],**t})
        self.evidence['all_24_answers_actual_nano']=stats
    def test_05_control_and_semantic_boundaries(self):
        cases=[('stop','control.stop'),('please stop','control.stop'),('be quiet','control.stop'),('goodbye','control.sleep'),
          ('I do not want you to stop','boundary.negation'),("Don't stop",'boundary.negation'),('I am not happy','sharing.feeling_negated'),
          ('Penguins cannot fly','boundary.negation'),('The Sun is not a star','boundary.negation'),('No tell me about Mars','boundary.negation'),
          ('I wish I could fly','boundary.wish'),('I wish my dog could fly','boundary.wish'),('I hope to visit Mars','boundary.wish'),
          ('I want to be a star','boundary.wish'),('I would like to be a whale','boundary.wish'),
          ('My dog feels sad','boundary.recipient'),('Tell my sister about the Sun','boundary.recipient'),('Say stop to my brother','boundary.recipient'),
          ('Write a note for my friend','boundary.recipient'),('Tell me about my cat','boundary.recipient'),
          ('"stop"','boundary.quoted'),("'stop'",'boundary.quoted'),('My friend said stop','boundary.quoted'),
          ('Imagine two plus three','boundary.quoted'),('He says penguins can fly','boundary.quoted'),
          ('What is two plus three and four','boundary.compound'),('Tell me about Mars and the Sun','boundary.compound'),
          ('What is two plus three','math.calculated'),('2 + 3','math.calculated'),('What is ten divided by two','math.calculated'),
          ('3 minus 5','math.calculated'),('2 times 4','math.calculated'),('2 divided by zero','math.undefined'),('3 divided by 2','math.fraction')]
        for q,aid in cases:
            with self.subTest(q=q):self.assertEqual(self.router.route(q).answer_id,aid)
        self.evidence['semantic_boundaries']={'cases':len(cases)}
    def test_06_unknown_does_not_force_top1(self):
        cases=['What is Jupiter?','What is my name?','Do penguins swim?','What color is the Moon?',
          'How far away is the Sun?','What is a spider planet?','What did my dog eat today?',
          'What is 200 plus 1?','What is one plus two plus three?','I heard 2 plus 3 yesterday',
          'What is the Sun made of?','Why is Earth red?','Is the Sun a planet?','Can whales fly?',
          'What is 1.5 plus 2?','What is negative two plus three?']
        for q in cases:
            with self.subTest(q=q):
                d=self.router.route(q);self.assertNotEqual(d.decision,'library');self.assertNotEqual(d.answer_id,'math.calculated')
        self.evidence['unknown_or_unsupported']={'cases':len(cases)}
    def test_07_wake_continuation_and_reset(self):
        s=Session()
        for q in ['hello somebody','my friend said hello buddy','what is the Sun']:
            self.assertEqual(s.accept_transcript(q)[0],'ignore');self.assertFalse(s.active)
        self.assertEqual(s.accept_transcript('Hello Buddy'),('ignore',''));self.assertFalse(s.active)
        self.assertEqual(s.accept_transcript('actual greedy differs',wake_passed=True),('wake',''));self.assertTrue(s.active)
        self.assertEqual(s.accept_transcript('What is the Moon?'),('question','What is the Moon?'))
        s.idle();self.assertFalse(s.active)
        self.assertEqual(s.accept_transcript('hello buddy what is two plus three',wake_passed=True),('wake','what is two plus three'))
        s.cancel();self.assertFalse(s.active)
    def test_08_endpoint_sample_timing_and_limit(self):
        voice=np.full(320,2000,np.int16);silence=np.zeros(320,np.int16)
        ep=Endpoint()
        for _ in range(20):self.assertIsNone(ep.feed(voice))
        for _ in range(59):self.assertIsNone(ep.feed(silence))
        self.assertEqual(ep.feed(silence),'complete')
        ep=Endpoint()
        for _ in range(399):self.assertIsNone(ep.feed(voice))
        self.assertEqual(ep.feed(voice),'too_long');self.assertEqual(len(ep.pcm()),128000)
    def test_09_dictionary_oov_is_explicit(self):
        with self.assertRaisesRegex(RuntimeError,'OOV'):self.engine.tts('Hello zzzxxyq world.')
    def test_10_zero_network_native_pipeline(self):
        old=socket.socket.connect
        def reject(*args,**kwargs):raise AssertionError('Runtime network access attempted')
        socket.socket.connect=reject
        try:
            text,asr=self.engine.asr(read_wav(ROOT/'samples/goforward.wav'))
            d=self.router.route(text);pcm,tts=self.engine.tts(d.text)
            self.assertGreater(len(pcm),0)
            self.evidence['offline_pipeline']={'socket_connect_blocked':True,'transcript':text,'answer_id':d.answer_id,'text':d.text,'asr':asr,'tts':tts,'note':'Python sockets blocked; not an OS firewall or hardware offline test'}
        finally:socket.socket.connect=old
    def test_11_corrupt_or_missing_library_fails_explicitly(self):
        with self.assertRaisesRegex(RuntimeError,'missing'):Router(ROOT/'output/nonexistent-logical-card')
        e=dict(self.router.entries[0]);e['sha256']='0'*64
        with self.assertRaisesRegex(RuntimeError,'hash mismatch'):self.router.answer(e,1)
    def test_12_all_boundary_responses_pronounceable(self):
        for q in ['I wish I could fly','"stop"','My dog feels sad','I am not sad','2 plus 3 and 4','What is Jupiter?',
          '3 minus 5','100 times 100','3 divided by 2','2 divided by zero']:
            d=self.router.route(q)
            with self.subTest(q=q):
                pcm,stats=self.engine.tts(d.text);self.assertGreater(len(pcm),2400)
    def test_13_actor_time_recipient_and_negated_knowledge(self):
        cases=[('I am happy','feelings.happy','That sounds lovely.'),
          ('I feel happy','feelings.happy','That sounds lovely.'),
          ("I'm not sad",'sharing.feeling_negated','How are you feeling?'),
          ('I wish Dad would comfort me','sharing.actor_wish','your dad would comfort you'),
          ('I wish my mom would hug me','sharing.actor_wish','your mom would hug you'),
          ('Say something to comfort my mom','sharing.person_support','your mom'),
          ('Can you help comfort my friend','sharing.person_support','your friend'),
          ('Tell my mom I love her','sharing.love_message','I love you'),
          ('You are amazing','sharing.compliment','Thank you'),
          ('I will visit the Moon','sharing.future','plan for later'),
          ('I saw a cat today','sharing.past','Thanks for sharing'),
          ('Are whales not fish','animals.whale','Whales are mammals'),
          ('Can penguins not fly','animals.penguin','Penguins cannot fly'),
          ('Please calculate two times sixteen','math.calculated','32'),
          ('What is two times sixteen','math.calculated','32')]
        for q,aid,body in cases:
            with self.subTest(q=q):
                d=self.router.route(q);self.assertEqual(d.answer_id,aid);self.assertIn(body,d.text)
                pcm,stats=self.engine.tts(d.text);self.assertGreater(len(pcm),2400)
        self.evidence['actor_time_recipient_context']={'cases':len(cases)}
    def test_14_audio_single_instance_guard(self):
        import subprocess,sys
        from runtime_lock import DemoLock
        lock=DemoLock()
        try:
            code='from runtime_lock import DemoLock; lock=DemoLock(); lock.close()'
            p=subprocess.run([sys.executable,'-B','-c',code],cwd=ROOT,capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0);self.assertIn('already running',p.stderr)
        finally:lock.close()
        second=DemoLock();second.close()
    def test_15_social_modifiers_preserve_meaning(self):
        cases=[('I am happy today.','feelings.happy'),('I feel happy now.','feelings.happy'),
          ('Today I am feeling sad.','feelings.sad'),('Buddy I am angry right now.','feelings.angry'),
          ('I am scared at the moment Buddy.','feelings.scared'),('Thank you, Buddy.','identity.thanks'),
          ('Buddy thanks for your help.','identity.thanks'),('I am not happy today.','sharing.feeling_negated'),
          ('"I am happy today"','boundary.quoted'),('My friend said I am happy today','boundary.quoted'),
          ('No thank you Buddy','boundary.negation'),('I wish I could feel happy now','boundary.wish')]
        for q,aid in cases:
            with self.subTest(q=q):self.assertEqual(self.router.route(q).answer_id,aid)
        for q in ['My mom is happy today','Buddy is happy now','I was happy yesterday','I will be happy tomorrow','Thank my mom Buddy']:
            with self.subTest(q=q):self.assertNotIn(self.router.route(q).answer_id,['feelings.happy','identity.thanks'])
        self.evidence['social_modifier_and_vocative_cases']=len(cases)+5
    def test_16_append_only_all_event_logging(self):
        import contextlib,io,uuid
        from event_log import EventLog
        directory=ROOT/'reports/event-log-fixtures';directory.mkdir(exist_ok=True)
        path=directory/(uuid.uuid4().hex+'.jsonl');old=b'{"fixture":"preserved"}\n';path.write_bytes(old)
        log=EventLog(path,source_mode='unit_fixture_not_real_microphone')
        events=['ready','listening','capture_progress','capture_completed','actual_microphone_asr','transcript_state','standby_ignored','decision','tts_started','actual_nano_tts','playback_started','turn_played','cancelled','pipeline_error','error','audio_released']
        with contextlib.redirect_stdout(io.StringIO()):
            for event in events:log.emit(event,fixture=True)
        data=path.read_bytes();self.assertTrue(data.startswith(old))
        records=[json.loads(line) for line in data.decode('utf8').splitlines()[1:]]
        self.assertEqual([x['event'] for x in records],events)
        self.assertEqual([x['sequence'] for x in records],list(range(1,len(events)+1)))
        self.assertTrue(all(x['timestamp'].endswith('+08:00') for x in records))
        with self.assertRaises(ValueError):log.emit('invalid_fixture',raw_audio=b'not allowed')
        self.evidence['append_only_event_fixture']={'events':events,'existing_prefix_preserved':True,'raw_audio_rejected':True,'human_turns':0}
    def test_17_capture_diagnostics_no_real_device(self):
        import audio_loop
        from unittest.mock import patch
        block=np.zeros((320,1),np.int16)
        class Stream:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,n):return block.copy(),False
        class Keys:
            def poll(self):pass
        audio=object.__new__(audio_loop.Audio);audio.playing=False;audio.recording=False;audio.threshold=450;audio.input=None;audio.keys=Keys()
        progress=[]
        with patch.object(audio_loop.sd,'InputStream',return_value=Stream()),patch.object(audio_loop.time,'monotonic',side_effect=iter(range(40))):
            reason,pcm=audio.capture(True,on_progress=lambda **m:progress.append(m))
        self.assertEqual(reason,'idle');self.assertIsNone(pcm);self.assertFalse(audio.recording)
        self.assertEqual([x['elapsed_s'] for x in progress],[5,10,15,20])
        self.assertEqual(audio.last_capture['peak_rms'],0);self.assertFalse(audio.last_capture['overflow'])
        self.assertEqual(audio.last_capture['finish_reason'],'idle')
        self.assertFalse(audio.last_capture['raw_audio_saved'])
        class OverflowStream(Stream):
            def read(self,n):return block.copy(),True
        with patch.object(audio_loop.sd,'InputStream',return_value=OverflowStream()):
            with self.assertRaisesRegex(RuntimeError,'overflow'):audio.capture(False)
        self.assertTrue(audio.last_capture['overflow']);self.assertEqual(audio.last_capture['finish_reason'],'error')
    def test_18_controller_logs_before_success_and_preserves_real_transcript(self):
        import contextlib,io,sys,uuid
        from unittest.mock import patch
        import audio_loop,demo
        from event_log import EventLog
        path=ROOT/'reports/event-log-fixtures'/(uuid.uuid4().hex+'-controller.jsonl')
        inputs=['hulow body','hulo buy','I am happy today','goodbye']
        class FixtureEngine:
            def __init__(self):self.inputs=iter(inputs)
            def asr(self,pcm):
                text=next(self.inputs)
                return text,{'asr_ms':1.0,'wake_score':-6.75 if text=='hulo buy' else -90.0,'wake_sequences':64}
            def tts(self,text):return np.zeros(2400,np.int16),{'tts_ms':1.0}
            def close(self):pass
        class FixtureAudio:
            def __init__(self,*args):self.calls=0;self.device_info={'fixture':True};self.last_capture={}
            def capture(self,active,on_progress=None):
                self.calls+=1;self.last_capture={'finish_reason':'complete','overflow':False,'fixture':True}
                if self.calls>len(inputs):raise audio_loop.QuitRequested()
                return 'complete',np.zeros(320,np.int16)
            def compute(self,fn,*args):return fn(*args)
            def play(self,pcm):pass
            def close(self):pass
        class FixtureLog(EventLog):
            def __init__(self,path=None,source_mode=None):super().__init__(path,source_mode='unit_fixture_not_real_microphone')
            def emit(self,event,**fields):return super().emit(event,fixture=True,**fields)
        old_logger=demo.LOGGER
        try:
            with patch.object(demo,'Engines',FixtureEngine),patch.object(audio_loop,'Audio',FixtureAudio),patch.object(demo,'EventLog',FixtureLog),patch.object(sys,'argv',['demo.py','--log',str(path)]),contextlib.redirect_stdout(io.StringIO()):demo.main()
        finally:demo.LOGGER=old_logger
        records=[json.loads(line) for line in path.read_text(encoding='utf8').splitlines()]
        events=[r['event'] for r in records]
        self.assertTrue(all(r['fixture'] and r['source_mode']=='unit_fixture_not_real_microphone' for r in records))
        self.assertEqual([r['transcript'] for r in records if r['event']=='actual_microphone_asr'],inputs)
        state=[r for r in records if r['event']=='transcript_state']
        self.assertEqual([(r['kind'],r['active_before'],r['active_after']) for r in state],[('ignore',False,False),('wake',False,True),('question',True,True),('question',True,True)])
        self.assertLess(events.index('standby_ignored'),events.index('turn_played'))
        self.assertEqual(events.count('turn_played'),2)
        self.assertIn('control.sleep',[r['answer_id'] for r in records if r['event']=='decision'])
        self.assertEqual(events[-1],'audio_released')
        self.evidence['controller_event_fixture']={'complete_event_logging':True,'unrecognized_wake_preserved':'hulow body','real_devices_used':False,'actual_asr_used_in_this_fixture':False,'human_turns':0}
    def test_19_ctc_gate_never_rewrites_or_uses_text_aliases(self):
        from wake_gate import WakeGate
        gate=WakeGate()
        self.assertFalse(gate.evaluate({})['passed'])
        self.assertFalse(gate.evaluate({'wake_score':float('nan'),'wake_sequences':64})['passed'])
        self.assertFalse(gate.evaluate({'wake_score':-1e30,'wake_sequences':64})['passed'])
        self.assertFalse(gate.evaluate({'wake_score':-90,'wake_sequences':64})['passed'])
        self.assertTrue(gate.evaluate({'wake_score':-1,'wake_sequences':64})['passed'])
        session=Session()
        for text in ['hello buddy','hallo','a low body','hello','What is your name?']:
            self.assertEqual(session.accept_transcript(text,wake_passed=False),('ignore',''))
            self.assertFalse(session.active)
        self.assertEqual(session.accept_transcript('actual greedy transcript',wake_passed=True),('wake',''))
        self.assertEqual(session.activation_source,'voice_ctc_experimental')
        session.idle();session.activate_manual();self.assertEqual(session.activation_source,'manual_diagnostic')
        self.assertEqual(session.accept_transcript('What is your name?',wake_passed=False),('question','What is your name?'))
    def test_20_real_native_ctc_positive_neighbor_and_human_negative(self):
        from wake_gate import WakeGate
        gate=WakeGate();rows=[]
        for sentence,speed,expected in [('Hello, Buddy.',1,True),('Hello, Bobby.',1.15,False)]:
            pcm,_=self.engine.tts(sentence)
            data=np.interp(np.arange(0,len(pcm),1.5*speed),np.arange(len(pcm)),pcm).round().astype(np.int16)
            actual,stats=self.engine.asr(data);evaluation=gate.evaluate(stats)
            self.assertEqual(evaluation['passed'],expected)
            rows.append({'source':'synthetic_nano_not_human','reference':sentence,'speed':speed,'actual_greedy':actual,'score':stats['wake_score'],'passed':evaluation['passed']})
        actual,stats=self.engine.asr(read_wav(ROOT/'samples/goforward.wav'))
        self.assertFalse(gate.evaluate(stats)['passed'])
        rows.append({'source':'prerecorded_human_negative','actual_greedy':actual,'score':stats['wake_score'],'passed':False})
        self.evidence['actual_native_ctc_diagnostics']={'rows':rows,'quality_status':'HOLD','human_positive_voice_wake_accepted':False,'manual_counts_as_voice_wake':False}
    def test_21_native_scored_wake_then_real_question_router_and_tts(self):
        from wake_gate import WakeGate
        gate=WakeGate();session=Session();events=[]
        def replay(sentence):
            pcm,_=self.engine.tts(sentence)
            data=np.interp(np.arange(0,len(pcm),1.5),np.arange(len(pcm)),pcm).round().astype(np.int16)
            return self.engine.asr(data)
        actual,stats=replay('Hello, Buddy.');wake=gate.evaluate(stats)
        self.assertTrue(wake['passed']);self.assertEqual(session.accept_transcript(actual,wake['passed']),('wake',''))
        events.append({'reference':'Hello, Buddy.','actual_greedy':actual,'wake':wake,'activation_source':session.activation_source})
        actual,stats=replay('What is your name?')
        kind,question=session.accept_transcript(actual,gate.evaluate(stats)['passed'])
        self.assertEqual(kind,'question');d=self.router.route(question);self.assertEqual(d.answer_id,'identity.name')
        pcm,tts=self.engine.tts(d.text);self.assertGreater(len(pcm),2400)
        events.append({'reference':'What is your name?','actual_greedy':actual,'decision':d.dict(),'actual_nano_tts':tts})
        session.idle();self.assertEqual(session.accept_transcript(actual,gate.evaluate(stats)['passed']),('ignore',''))
        session.activate_manual();self.assertEqual(session.activation_source,'manual_diagnostic')
        kind,question=session.accept_transcript(actual,False);self.assertEqual(self.router.route(question).answer_id,'identity.name')
        self.evidence['synthetic_native_wake_question_integration']={'origin':'synthetic_nano_replay_not_human','events':events,'standby_question_rejected':True,'manual_diagnostic_distinct':True,'voice_wake_quality':'HOLD','real_user20':'pending'}

if __name__=='__main__':unittest.main(verbosity=2)
