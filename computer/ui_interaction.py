"""Short Tk callbacks, independent hold deadline, bounded background event I/O."""
from dataclasses import dataclass
from datetime import datetime,timezone,timedelta
import queue,threading,time
from holiday_controls import ButtonDebouncer

@dataclass
class _Hold:
    since:int
    press_id:int
    deadline_task:object=None
    progress_task:object=None
    triggered:bool=False

class ButtonHoldDriver:
    def __init__(self,scheduler,on_event,on_feedback,emit,clock_ms=None):
        self.scheduler=scheduler;self.on_event=on_event;self.on_feedback=on_feedback;self.emit=emit
        self.clock=clock_ms or (lambda:time.monotonic_ns()//1000000)
        self.debounce=ButtonDebouncer();self.long_press_ms=self.debounce.long_press_ms;self.active={};self.serial=0
    def _cancel(self,task):
        if task is not None:
            try:self.scheduler.after_cancel(task)
            except Exception:pass
    def press(self,name):
        if name in self.active:return
        now=self.clock();self.debounce.press(name,now)
        if not self.debounce.buttons[name].down:
            self.emit('button_press_ignored',button=name,reason='30ms_debounce');return
        self.serial+=1;hold=_Hold(now,self.serial);self.active[name]=hold
        hold.deadline_task=self.scheduler.after(self.long_press_ms,lambda:self._deadline(name,hold.press_id))
        hold.progress_task=self.scheduler.after(50,lambda:self._progress(name,hold.press_id))
        self.on_feedback(name,'holding',0)
        self.emit('button_press',button=name,press_id=hold.press_id,press_monotonic_ms=now,long_threshold_ms=self.long_press_ms)
    def _progress(self,name,press_id):
        h=self.active.get(name)
        if not h or h.press_id!=press_id or h.triggered:return
        self.on_feedback(name,'holding',min(self.long_press_ms,max(0,self.clock()-h.since)))
        h.progress_task=self.scheduler.after(50,lambda:self._progress(name,press_id))
    def _logical(self,events,path,now):
        for event in events:
            name=event.removesuffix('Long').removesuffix('Short');h=self.active.get(name)
            if not h:continue
            elapsed=max(0,now-h.since)
            if event.endswith('Long'):
                h.triggered=True;self._cancel(h.progress_task);self._cancel(h.deadline_task)
                self.on_feedback(name,'triggered',elapsed)
                self.emit('button_threshold_reached',button=name,press_id=h.press_id,logical_event=event,held_ms=elapsed,threshold_ms=self.long_press_ms,lateness_ms=max(0,elapsed-self.long_press_ms),trigger_path=path,release_required=False)
            accepted=self.on_event(event,{'press_id':h.press_id,'held_ms':elapsed,'trigger_monotonic_ms':now})
            if accepted is False:self.emit('button_command_rejected',button=name,press_id=h.press_id,reason='control_queue_full')
    def _deadline(self,name,press_id):
        h=self.active.get(name)
        if not h or h.press_id!=press_id or h.triggered:return
        now=self.clock();remaining=self.long_press_ms-(now-h.since)
        if remaining>0:
            h.deadline_task=self.scheduler.after(remaining,lambda:self._deadline(name,press_id));return
        self._logical(self.debounce.poll(now),'deadline',now)
    def release(self,name,reason='release'):
        h=self.active.get(name)
        if not h:return
        now=self.clock();events=self.debounce.release(name,now)
        self._logical(events,'release_fallback',now)
        self._cancel(h.deadline_task);self._cancel(h.progress_task);self.active.pop(name,None)
        self.on_feedback(name,'released_long' if h.triggered else 'released_short',max(0,now-h.since))
        self.emit('button_release',button=name,press_id=h.press_id,held_ms=max(0,now-h.since),reason=reason,long_already_triggered=h.triggered)
    def release_all(self,reason='release_outside'):
        for name in list(self.active):self.release(name,reason)

class QueuedUiEvents:
    """Console/file slowness cannot hold up Tk or the audio-control worker.
    A full diagnostic queue is explicit data loss, never a clean trial report.
    """
    def __init__(self,logger,capacity=512):
        self.logger=logger;self.pending=queue.Queue(capacity);self.render=queue.Queue(capacity)
        self.lock=threading.Lock();self.closing=threading.Event();self.log_dropped=0;self.render_dropped=0;self.log_error=None;self.count=0
        self.worker=threading.Thread(target=self._write,daemon=True,name='background-event-log');self.worker.start()
    def emit(self,event,**fields):
        if any(k in fields for k in ('pcm','raw_audio','audio_bytes')):raise ValueError('Raw audio is forbidden in event diagnostics')
        with self.lock:
            self.count+=1;record={'event':event,**fields,'occurred_at':datetime.now(timezone(timedelta(hours=8))).isoformat(),'event_monotonic_ns':time.monotonic_ns(),'enqueue_order':self.count}
            try:self.pending.put_nowait(record)
            except queue.Full:self.log_dropped+=1
            try:self.render.put_nowait(record)
            except queue.Full:
                self.render_dropped+=1
                try:self.render.get_nowait()
                except queue.Empty:pass
                try:self.render.put_nowait(record)
                except queue.Full:pass
        return record
    def _write(self):
        reported_drops=0
        while not self.closing.is_set() or not self.pending.empty():
            try:record=self.pending.get(timeout=.05)
            except queue.Empty:continue
            try:
                if self.log_dropped>reported_drops:
                    self.logger.emit('event_log_incomplete',dropped_events=self.log_dropped,trial_log_complete=False);reported_drops=self.log_dropped
                self.logger.emit(record['event'],**{k:v for k,v in record.items() if k!='event'})
            except Exception as exc:self.log_error=str(exc)
    def drain_render(self,maximum=40,budget_ms=4):
        result=[];deadline=time.perf_counter()+budget_ms/1000
        while len(result)<maximum and time.perf_counter()<deadline:
            try:result.append(self.render.get_nowait())
            except queue.Empty:break
        return result
    def close(self,timeout=1):self.closing.set();self.worker.join(timeout);return not self.worker.is_alive()

class ControlDispatch:
    def __init__(self,handler,emit,capacity=64):
        self.handler=handler;self.emit=emit;self.pending=queue.Queue(capacity);self.closing=threading.Event();self.error=None
        self.worker=threading.Thread(target=self._run,daemon=True,name='UI-control-dispatch');self.worker.start()
    def post(self,event,timing=None):
        if self.closing.is_set():return False
        try:self.pending.put_nowait((event,timing or {},time.monotonic_ns()));return True
        except queue.Full:self.error='Control queue full; input not accepted';return False
    def _run(self):
        while not self.closing.is_set():
            try:event,timing,enqueued=self.pending.get(timeout=.05)
            except queue.Empty:continue
            try:
                self.emit('button_dispatch_started',logical_event=event,queue_wait_ms=(time.monotonic_ns()-enqueued)/1e6,**timing)
                self.handler(event)
            except Exception as exc:self.error=str(exc);self.emit('control_dispatch_error',logical_event=event,message=str(exc))
    def close(self,timeout=5):self.closing.set();self.worker.join(timeout);return not self.worker.is_alive()
