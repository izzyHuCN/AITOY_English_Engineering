"""EN-HOLIDAY-002 owner-loop tests and real nano checks; no audio devices."""
import contextlib,hashlib,io,json,os,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
import holiday_runtime as module
from engines import ROOT,Engines
from holiday_controls import ButtonDebouncer
from speech_pipeline import SpeechPipeline

OUT=Path(os.environ.get('AITOY_VERIFY_OUTPUT',str(ROOT.parent/'transition-20261115/en-holiday-002/checks')))
OUT.mkdir(parents=True,exist_ok=True)
def wait_for(predicate,timeout=2):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if predicate():return
        time.sleep(.002)
    raise AssertionError('Timed out waiting for owner-loop boundary')

@contextlib.contextmanager
def owner_fixture(auto=False,fail_role=None):
    records=[];objects={}
    class Engine:
        def close(self):pass
    class Sink:
        def __init__(self,*args):objects['sink']=self;self.drains=0
        def flush(self):records.append(('flush',None))
        def drain_and_pause(self,*args):self.drains+=1;records.append(('drain',None))
        def close(self):pass
    class Mic:
        def __init__(self,*args):objects['mic']=self;self.calls=0
        def capture(self,cancel,*args):
            self.calls+=1;records.append(('capture',None));cancel.wait(5);return 'cancelled',None
    class Pipeline:
        def __init__(self,*args):
            objects['pipe']=self;self.error=None;self.calls=[];self.active=False;self.release=threading.Event();self.cancel_token=threading.Event()
        def cancel(self):self.cancel_token.set();self.release.set()
        def join(self,timeout=None):
            if self.active:self.release.wait(min(timeout or .01,.01))
            if self.release.is_set():self.active=False
            return not self.active
        def is_alive(self):
            if self.release.is_set():self.active=False
            return self.active
        def start(self,segments,generation,music=None):
            text=' '.join(x['text'] for x in segments);role='music' if music else 'open' if text.startswith('Hello!') else 'close'
            if role==fail_role:raise OSError('injected '+role+' output failure')
            self.calls.append({'role':role,'generation':generation,'text':text});records.append(('start',role));self.cancel_token=threading.Event();self.release=threading.Event();self.active=True
            if auto and not music:self.release.set()
    events=[]
    def emit(name,**fields):events.append({'event':name,**fields});records.append((name,fields.get('role')))
    with patch.multiple(module,Engines=Engine,DeviceSink=Sink,Microphone=Mic,SpeechPipeline=Pipeline):
        app=module.HolidayRuntime(emit)
        try:yield app,objects,events,records
        finally:app.close()

class NoticeChecks(unittest.TestCase):
    evidence={}
    def test_01_open_waits_for_real_output_boundary_before_listening(self):
        with owner_fixture() as (app,o,events,records):
            app.handle('TalkLong');wait_for(lambda:len(o['pipe'].calls)==1)
            self.assertEqual(o['mic'].calls,0);self.assertEqual(app.controller.mode,'opening')
            o['pipe'].release.set();wait_for(lambda:o['mic'].calls==1)
            self.assertEqual(o['pipe'].calls[0]['role'],'open')
            self.assertLess(records.index(('drain',None)),records.index(('capture',None)))
            self.assertEqual(sum(x['event']=='talk_notice_started' for x in events),1)
    def test_02_close_says_goodbye_then_stays_off(self):
        with owner_fixture(auto=True) as (app,o,events,records):
            app.handle('TalkLong');wait_for(lambda:o['mic'].calls==1)
            app.handle('TalkLong');wait_for(lambda:any(x['event']=='talk_notice_finished' and x['role']=='close' for x in events))
            wait_for(lambda:app.controller.mode=='idle')
            self.assertFalse(app.controller.talk);self.assertEqual(o['mic'].calls,1)
            self.assertEqual([x['role'] for x in o['pipe'].calls],['open','close'])
    def test_03_close_interrupts_greeting_and_never_opens_microphone(self):
        with owner_fixture() as (app,o,events,records):
            app.handle('TalkLong');wait_for(lambda:len(o['pipe'].calls)==1)
            app.handle('TalkLong');wait_for(lambda:len(o['pipe'].calls)==2)
            self.assertEqual([x['role'] for x in o['pipe'].calls],['open','close']);self.assertEqual(o['mic'].calls,0)
            o['pipe'].release.set();wait_for(lambda:app.controller.mode=='idle')
            self.assertTrue(any(x['event']=='talk_notice_cancelled' and x['role']=='open' for x in events));self.assertEqual(o['mic'].calls,0)
    def test_04_rapid_open_close_open_keeps_only_latest_queued_operation(self):
        with owner_fixture() as (app,o,events,records):
            with app.state_lock:
                app.handle('TalkLong');app.handle('TalkLong');app.handle('TalkLong')
            wait_for(lambda:len(o['pipe'].calls)>0)
            self.assertEqual(o['pipe'].calls,[{'role':'open','generation':3,'text':'Hello! I am ready to chat.'}])
            o['pipe'].release.set();wait_for(lambda:o['mic'].calls==1)
    def test_05_short_press_can_interrupt_prompt_without_repeating_it(self):
        with owner_fixture() as (app,o,events,records):
            app.handle('TalkLong');wait_for(lambda:len(o['pipe'].calls)==1)
            app.handle('TalkShort');wait_for(lambda:o['mic'].calls==1)
            self.assertTrue(app.controller.talk);self.assertEqual(len(o['pipe'].calls),1)
            self.assertTrue(any(x['event']=='talk_notice_cancelled' for x in events))
    def test_06_music_supersedes_greeting_without_unsolicited_farewell(self):
        with owner_fixture() as (app,o,events,records):
            app.handle('TalkLong');wait_for(lambda:len(o['pipe'].calls)==1)
            app.handle('MusicShort');wait_for(lambda:len(o['pipe'].calls)==2)
            self.assertEqual([x['role'] for x in o['pipe'].calls],['open','music']);self.assertFalse(app.controller.talk);self.assertEqual(o['mic'].calls,0)
    def test_07_long_release_does_not_repeat_notice(self):
        b=ButtonDebouncer();b.press('Talk',0);events=b.poll(1000)+b.poll(1001)+b.release('Talk',1200)
        self.assertEqual(events,['TalkLong'])
        with owner_fixture(auto=True) as (app,o,records,order):
            for e in events:app.handle(e)
            wait_for(lambda:o['mic'].calls==1);self.assertEqual(len(o['pipe'].calls),1)
    def test_08_recognized_goodbye_also_announces_and_closes(self):
        with owner_fixture(auto=True) as (app,o,events,records):
            app.handle('TalkLong');wait_for(lambda:o['mic'].calls==1)
            app.handle('Goodbye');wait_for(lambda:app.controller.mode=='idle')
            self.assertEqual([x['role'] for x in o['pipe'].calls],['open','close']);self.assertFalse(app.controller.talk)
    def test_09_open_notice_failure_requires_retry_without_opening_input(self):
        with owner_fixture(fail_role='open') as (app,o,events,records):
            app.handle('TalkLong');wait_for(lambda:any(e['event']=='retry_required' for e in events));time.sleep(.06)
            self.assertEqual(app.controller.mode,'error');self.assertEqual(o['mic'].calls,0)
            self.assertEqual(sum(e['event']=='error' for e in events),1);self.assertFalse(any(e['event']=='talk_notice_finished' for e in events))
    def test_10_close_notice_failure_does_not_reopen_or_hot_retry(self):
        with owner_fixture(auto=True,fail_role='close') as (app,o,events,records):
            app.handle('TalkLong');wait_for(lambda:o['mic'].calls==1);app.handle('TalkLong')
            wait_for(lambda:any(e['event']=='retry_required' for e in events));time.sleep(.06)
            self.assertFalse(app.controller.talk);self.assertEqual(app.controller.mode,'idle');self.assertEqual(o['mic'].calls,1)
    def test_11_actual_native_greeting_and_farewell_use_fixed_pool(self):
        data=json.loads((ROOT/'tf-card/common/system/talk_prompts.json').read_text());engine=Engines();rows=[]
        class Sink:
            def __init__(self):self.rows=[]
            def play(self,slot,n,cancel):self.rows.append({'samples':n,'sha256':hashlib.sha256(memoryview(slot).cast('B')[:n*2]).hexdigest()})
            def flush(self):pass
        try:
            sink=Sink();pipeline=SpeechPipeline(engine,sink)
            for i,role in enumerate(['open','close']):
                sink.rows=[];prompt=data['prompts'][role];pipeline.start(prompt['segments'],i+1);self.assertTrue(pipeline.join(5));self.assertIsNone(pipeline.error)
                duration=sum(x['samples'] for x in sink.rows)/24000;self.assertAlmostEqual(duration,prompt['actual_nano_seconds'],places=5);self.assertEqual(pipeline.free.qsize(),3)
                rows.append({'role':role,'text':prompt['text'],'actual_nano_seconds':duration,'segments':len(sink.rows),'slot_bytes':sum(x.nbytes for x in pipeline.slots),'source':'real_nano_checksum_sink_not_audible','PCM':list(sink.rows)})
        finally:engine.close()
        self.evidence['actual_native_prompts']=rows

if __name__=='__main__':
    stream=io.StringIO();result=unittest.TextTestRunner(stream=stream,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(NoticeChecks))
    (OUT/'talk-notices-output.txt').write_text(stream.getvalue());print(stream.getvalue())
    (OUT/'talk-notices-result.json').write_text(json.dumps({'task':'EN-HOLIDAY-002','passed':result.wasSuccessful(),'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'owner_loop_tests':'fake device/scheduling boundaries; no audio','native_tests':NoticeChecks.evidence,'actual_audio_played':False,'microphone_opened':False,'human_listening':'pending'},indent=2)+'\n')
    raise SystemExit(0 if result.wasSuccessful() else 1)
