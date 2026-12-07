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
        self.assertEqual(s.accept_transcript('Hello Buddy'),('wake',''));self.assertTrue(s.active)
        self.assertEqual(s.accept_transcript('What is the Moon?'),('question','What is the Moon?'))
        s.idle();self.assertFalse(s.active)
        self.assertEqual(s.accept_transcript('hello buddy what is two plus three'),('wake','what is two plus three'))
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

if __name__=='__main__':unittest.main(verbosity=2)
