"""Headless button/scheduling checks. No Tk window, mouse or audio is exercised."""
import heapq,io,json,os,threading,time,unittest
from pathlib import Path
from ui_interaction import ButtonHoldDriver,QueuedUiEvents,ControlDispatch
from engines import ROOT
OUT=Path(os.environ.get('AITOY_VERIFY_OUTPUT',str(ROOT.parent/'transition-20261115/en-holiday-004/checks')));OUT.mkdir(parents=True,exist_ok=True)
class Scheduler:
    def __init__(self):self.now=0;self.heap=[];self.serial=0;self.cancelled=set()
    def after(self,ms,fn):self.serial+=1;heapq.heappush(self.heap,(self.now+ms,self.serial,fn));return self.serial
    def after_cancel(self,handle):self.cancelled.add(handle)
    def advance(self,to):
        while self.heap and self.heap[0][0]<=to:
            due,serial,fn=heapq.heappop(self.heap);self.now=max(self.now,due)
            if serial not in self.cancelled:fn()
        self.now=to
def fixture():
    scheduler=Scheduler();events=[];feedback=[];log=[]
    driver=ButtonHoldDriver(scheduler,lambda e,m:events.append((e,m)) or True,lambda *args:feedback.append(args),lambda event,**fields:log.append({'event':event,**fields}),lambda:scheduler.now)
    return scheduler,driver,events,feedback,log
class BlockingLog:
    def __init__(self):self.entered=threading.Event();self.release=threading.Event();self.records=[]
    def emit(self,event,**fields):self.entered.set();self.release.wait(3);self.records.append({'event':event,**fields})
class UIHoldChecks(unittest.TestCase):
    evidence={}
    def test_00_authorized599_600_601_boundaries_for_both_buttons(self):
        from holiday_controls import ButtonDebouncer
        from button_settings import LONG_PRESS_MS,DEBOUNCE_MS
        self.assertEqual((LONG_PRESS_MS,DEBOUNCE_MS),(600,30))
        for name in ['Talk','Music']:
            for held,expected in [(29,[]),(30,[name+'Short']),(599,[name+'Short']),(600,[name+'Long']),(601,[name+'Long'])]:
                d=ButtonDebouncer();d.press(name,0);self.assertEqual(d.release(name,held),expected)
            legacy=ButtonDebouncer(long_press_ms=1000);legacy.press(name,0);self.assertEqual(legacy.poll(999),[]);self.assertEqual(legacy.poll(1000),[name+'Long'])
    # 004 replaces1000ms contract with user-approved600ms; old source preserved.
    def test_01_exact600ms_and_release_once(self):
        s,d,events,feedback,log=fixture();d.press('Talk');s.advance(599);self.assertEqual(events,[]);s.advance(600)
        self.assertEqual([e[0] for e in events],['TalkLong']);self.assertEqual(events[0][1]['held_ms'],600)
        self.assertIn(('Talk','triggered',600),feedback);s.advance(4000);d.release('Talk');self.assertEqual(len(events),1)
        threshold=next(r for r in log if r['event']=='button_threshold_reached');self.assertEqual(threshold['lateness_ms'],0);self.assertFalse(threshold['release_required'])
    def test_02_short599_cancels_pending_deadline(self):
        s,d,events,feedback,log=fixture();d.press('Talk');s.advance(599);d.release('Talk');s.advance(3000);self.assertEqual([e[0] for e in events],['TalkShort'])
    def test_03_early_timer_never_shortens_threshold(self):
        s,d,events,feedback,log=fixture();d.press('Music');s.now=500;d._deadline('Music',1);self.assertEqual(events,[]);s.advance(600);self.assertEqual([x[0] for x in events],['MusicLong'])
    def test_04_duplicate_press_does_not_restart_clock(self):
        s,d,events,feedback,log=fixture();d.press('Talk');s.advance(300);d.press('Talk');s.advance(600);self.assertEqual(events[0][1]['held_ms'],600)
    def test_05_release_fallback_reports_real_delay(self):
        s,d,events,feedback,log=fixture();d.press('Talk');s.now=1000;d.release('Talk');self.assertEqual(len(events),1)
        r=next(x for x in log if x['event']=='button_threshold_reached');self.assertEqual(r['held_ms'],1000);self.assertEqual(r['lateness_ms'],400);self.assertEqual(r['trigger_path'],'release_fallback')
    def test_06_focus_release_and_debounce(self):
        s,d,events,feedback,log=fixture();d.press('Talk');s.advance(80);d.release_all('focus_lost');s.advance(100);d.press('Talk');self.assertFalse(d.active);s.advance(111);d.press('Talk');s.advance(711);self.assertEqual([e[0] for e in events],['TalkShort','TalkLong'])
    def test_07_old_deadline_cannot_trigger_new_press(self):
        s,d,events,feedback,log=fixture();d.press('Talk');s.advance(100);d.release('Talk');s.advance(200);d.press('Talk');d._deadline('Talk',1);self.assertEqual(len(events),1);s.advance(800);self.assertEqual([e[0] for e in events],['TalkShort','TalkLong'])
    def test_08_two_buttons_have_independent_deadlines(self):
        s,d,events,feedback,log=fixture();d.press('Music');s.advance(200);d.press('Talk');s.advance(600);self.assertEqual([e[0] for e in events],['MusicLong']);s.advance(800);self.assertEqual([e[0] for e in events],['MusicLong','TalkLong'])
    def test_09_blocked_logging_never_blocks_emit_and_queues_stay_bounded(self):
        logger=BlockingLog();bridge=QueuedUiEvents(logger,capacity=8)
        try:
            bridge.emit('first');self.assertTrue(logger.entered.wait(1));start=time.perf_counter()
            for i in range(100):bridge.emit('fixture',n=i)
            self.assertLess(time.perf_counter()-start,.2);self.assertLessEqual(bridge.pending.qsize(),8);self.assertLessEqual(bridge.render.qsize(),8);self.assertGreater(bridge.log_dropped,0)
            self.assertLessEqual(len(bridge.drain_render(maximum=2)),2)
        finally:logger.release.set();self.assertTrue(bridge.close())
        self.assertTrue(any(r['event']=='event_log_incomplete' and not r['trial_log_complete'] for r in logger.records))
    def test_10_background_control_does_not_block_post_and_preserves_order(self):
        entered=threading.Event();release=threading.Event();received=[]
        def handle(event):entered.set();release.wait(2);received.append(event)
        dispatch=ControlDispatch(handle,lambda *a,**k:None)
        try:
            self.assertTrue(dispatch.post('TalkLong'));self.assertTrue(entered.wait(1));start=time.perf_counter();dispatch.post('MusicShort');dispatch.post('TalkLong');self.assertLess(time.perf_counter()-start,.05)
            release.set();end=time.monotonic()+1
            while len(received)<3 and time.monotonic()<end:time.sleep(.002)
            self.assertEqual(received,['TalkLong','MusicShort','TalkLong'])
        finally:release.set();self.assertTrue(dispatch.close())
    def test_11_log_error_is_explicit_and_raw_audio_rejected(self):
        class Bad:
            def emit(self,*a,**k):raise OSError('injected log failure')
        bridge=QueuedUiEvents(Bad())
        try:
            with self.assertRaises(ValueError):bridge.emit('forbidden',raw_audio=b'x')
            bridge.emit('fixture');end=time.monotonic()+1
            while not bridge.log_error and time.monotonic()<end:time.sleep(.002)
            self.assertIn('injected log failure',bridge.log_error)
        finally:self.assertTrue(bridge.close())
    def test_12_real_wall_deadline_with_blocked_console_is_not_Tk_acceptance(self):
        logger=BlockingLog();bridge=QueuedUiEvents(logger);actual=[];origin=time.monotonic_ns()//1000000;s=Scheduler()
        clock=lambda:time.monotonic_ns()//1000000-origin
        d=ButtonHoldDriver(s,lambda event,fields:actual.append((event,fields,clock())) or True,lambda *a:None,bridge.emit,clock)
        try:
            bridge.emit('block_console_fixture');self.assertTrue(logger.entered.wait(1));d.press('Talk')
            end=time.monotonic()+1.8
            while not actual and time.monotonic()<end:s.advance(clock());time.sleep(.002)
            self.assertEqual(actual[0][0],'TalkLong');self.assertGreaterEqual(actual[0][1]['held_ms'],600);self.assertLess(actual[0][1]['held_ms'],1100)
            self.evidence['real_wall_headless_timer']={'held_ms':actual[0][1]['held_ms'],'threshold_ms':600,'console_writer_deliberately_blocked':True,'Tk_mouse_exercised':False,'actual_UI_latency_accepted':False}
        finally:logger.release.set();self.assertTrue(bridge.close())

if __name__=='__main__':
    output=io.StringIO();result=unittest.TextTestRunner(stream=output,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(UIHoldChecks));print(output.getvalue());(OUT/'ui-hold-output.txt').write_text(output.getvalue())
    (OUT/'ui-hold-result.json').write_text(json.dumps({'task':'EN-HOLIDAY-004','tests':result.testsRun,'passed':result.wasSuccessful(),'failures':len(result.failures),'errors':len(result.errors),'evidence':UIHoldChecks.evidence,'threshold_ms':600,'GUI_or_audio_opened':False,'actual_mouse_hold_and_handfeel':'pending'},indent=2)+'\n')
    raise SystemExit(0 if result.wasSuccessful() else 1)
