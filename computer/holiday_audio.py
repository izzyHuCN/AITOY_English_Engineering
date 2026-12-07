"""Audio devices are opened only by the explicitly launched holiday runtime."""
import threading,time
from collections import Counter,deque
import numpy as np
from asr_diagnostics import summarize_pcm
class DeviceSink:
    def __init__(self,output_device=None,emit=lambda *a,**k:None):
        self.device=output_device;self.emit=emit;self.stream=None;self.data=None;self.position=0;self.finished=threading.Event();self.epoch=0;self.errors=deque(maxlen=8);self.error_counts=Counter();self.reported_errors=0;self.tail_dac=0;self.tail_wall=0
        self.zero=bytes(960)
        self.levels=None;self.content_type='speech';self.output_lock=threading.RLock()
        # Reference signal for the PC barge-in prototype.  The audio callback owns
        # the only writer; snapshots are copies so the monitor never touches playback.
        self.reference_blocks=deque(maxlen=64);self.reference_lock=threading.Lock();self.paused=threading.Event()
    def configure_levels(self,profile):
        if self.stream is not None or self.levels is not None:raise RuntimeError('Output levels can only be configured once before opening a device')
        from audio_levels import OutputLevels
        self.levels=OutputLevels(profile)
    def set_content_type(self,kind):
        if kind not in ('speech','music'):raise ValueError('Unknown PCM content type')
        self.content_type=kind
    def _callback(self,out,frames,timing,status):
        if status:self.errors.append(str(status));self.error_counts['callback_status']+=1
        epoch=self.epoch;data=self.data
        if self.paused.is_set() or data is None:
            out[:]=self.zero[:len(out)]
            with self.reference_lock:self.reference_blocks.append((time.monotonic(),bytes(out)))
            return
        count=min(len(out),len(data)-self.position)
        out[:count]=data[self.position:self.position+count]
        if count<len(out):out[count:]=self.zero[:len(out)-count]
        self.position+=count
        dac=float(timing.outputBufferDacTime);self.tail_dac=dac+count/48000 if dac>0 else 0
        self.tail_wall=time.monotonic()+float(self.stream.latency)+count/48000
        if epoch!=self.epoch:out[:]=self.zero[:len(out)]
        with self.reference_lock:self.reference_blocks.append((time.monotonic(),bytes(out)))
        if self.position>=len(data):self.data=None;self.finished.set()
    def play(self,slot,n,cancel):
        if cancel.is_set():return
        while self.paused.is_set() and not cancel.is_set():time.sleep(.01)
        if cancel.is_set():return
        with self.output_lock:epoch=self.epoch
        if self.levels is not None and self.content_type=='speech':
            if not self.levels.apply_speech(slot,n,cancel):return
        while self.paused.is_set() and not cancel.is_set():time.sleep(.01)
        if cancel.is_set() or epoch!=self.epoch:return
        import sounddevice as sd
        if self.stream is None:
            opened=sd.RawOutputStream(samplerate=24000,channels=1,dtype='int16',blocksize=480,device=self.device,callback=self._callback)
            with self.output_lock:
                stale=cancel.is_set() or epoch!=self.epoch
                if not stale:self.stream=opened
            if stale:opened.close();return
        # Flush and publication/start form one ordered handoff. Opening the
        # driver stays outside the lock so a slow device cannot block cancel.
        with self.output_lock:
            if cancel.is_set() or epoch!=self.epoch:return
            self.finished.clear();self.position=0;self.data=memoryview(slot).cast('B')[:n*2]
            if not self.paused.is_set() and not self.stream.active:self.stream.start()
        while not self.finished.wait(.01):
            if cancel.is_set():self.flush();return
            if self.paused.is_set():
                with self.output_lock:
                    if self.stream is not None and self.stream.active:self.stream.abort()
        total=sum(self.error_counts.values())
        if total!=self.reported_errors:
            self.emit('output_device_status',total_errors=total,recent=list(self.errors));self.reported_errors=total
        # Callback has copied the last samples into the driver's buffer. The
        # slot may now be reused; waiting another device latency here would
        # insert an artificial gap between every pair of natural sentences.
    def pause(self):
        """Freeze the current PCM at its callback position; flush() is NOT called."""
        self.paused.set()
        with self.output_lock:
            self.tail_dac=0;self.tail_wall=0
            if self.stream is not None and self.stream.active:self.stream.abort()
        with self.reference_lock:self.reference_blocks.clear()
    def resume(self):
        """Continue the frozen PCM from the exact callback position."""
        self.paused.clear()
        with self.output_lock:
            if self.data is not None and self.position<len(self.data) and self.stream is not None and not self.stream.active:
                self.stream.start()
    def reference_snapshot(self,seconds=.6):
        """Recent 24 kHz playback reference; empty when no audio has played."""
        blocks=max(1,int(seconds/.02)+1)
        with self.reference_lock:chunks=[block for _,block in list(self.reference_blocks)[-blocks:]]
        if not chunks:return np.zeros(0,np.int16)
        return np.frombuffer(b''.join(chunks),dtype='<i2').copy()
    def reference_snapshot_at(self,capture_time,seconds=.6):
        """Playback reference written at or before one microphone capture.

        The old snapshot always returned the newest blocks, so two microphone
        frames captured at different times were paired with the same reference
        tail.  The callback timestamps are monotonic; selecting a window ending
        at the capture time keeps each near frame paired with the far audio that
        could actually have been audible when it was recorded.
        """
        if capture_time is None:return self.reference_snapshot(seconds)
        horizon=capture_time-seconds
        with self.reference_lock:chunks=[block for stamp,block in list(self.reference_blocks) if horizon<=stamp<=capture_time]
        if not chunks:return np.zeros(0,np.int16)
        return np.frombuffer(b''.join(chunks),dtype='<i2').copy()
    def flush(self):
        with self.output_lock:
            self.paused.clear();self.epoch+=1;self.data=None;self.tail_dac=0;self.tail_wall=0;self.finished.set()
            if self.stream is not None and self.stream.active:self.stream.abort()
        with self.reference_lock:self.reference_blocks.clear()
    def drain_and_pause(self,cancel=None):
        stream=self.stream
        if stream is None:return
        epoch=self.epoch;start=time.monotonic()
        while stream.active and epoch==self.epoch and not (cancel and cancel.is_set()):
            remaining=self.tail_dac-float(stream.time) if self.tail_dac>0 else self.tail_wall-time.monotonic()
            if remaining<=0:break
            if time.monotonic()-start>2:raise RuntimeError('Output drain deadline exceeded; microphone remains closed')
            time.sleep(min(.01,remaining))
        if stream.active:stream.stop()
        self.emit('output_drained',elapsed_ms=(time.monotonic()-start)*1000,microphone_can_open=True)
    def close(self):
        self.flush()
        if self.stream is not None:self.stream.close();self.stream=None

class Microphone:
    def __init__(self,device=None,threshold=450):self.device=device;self.threshold=threshold
    def capture(self,cancel,submit,emit):
        import sounddevice as sd
        pcm=np.empty(128000,np.int16);n=0;started=False;silent=0;spoken=0;start=time.monotonic();peak=0
        def finish(reason,data):
            quality=summarize_pcm(pcm[:n]) if n else {'samples':0,'duration_s':0,'peak_abs_s16':0,'rms_s16':0,'rms_dBFS':None,'digital_rail_samples':0,'zero_fraction':1}
            emit('microphone_capture_quality',reason=reason,threshold_rms=self.threshold,voiced_ms=spoken/16,trailing_silence_ms=silent/16,peak_block_rms=peak,capture_wall_s=time.monotonic()-start,raw_audio_saved_in_capture=False,**quality)
            return reason,data
        with sd.RawInputStream(samplerate=16000,channels=1,dtype='int16',blocksize=320,device=self.device) as stream:
            while not cancel.is_set():
                raw,overflow=stream.read(320)
                if overflow:raise RuntimeError('Microphone overflow; recording discarded')
                block=np.frombuffer(raw,dtype=np.int16);rms=float(np.sqrt(np.mean(block.astype(np.float32)**2)));peak=max(peak,rms)
                if not started and n>=4800:pcm[:4480]=pcm[320:4800];n=4480
                if n+len(block)>128000:return finish('too_long',None)
                pcm[n:n+len(block)]=block;n+=len(block)
                if rms>=self.threshold:started=True;silent=0;spoken+=len(block)
                elif started:silent+=len(block)
                if submit.is_set():submit.clear();return finish('submitted',pcm[:n]) if started and spoken>=160 else finish('empty',None)
                if started and silent>=19200:return finish('complete',pcm[:n]) if spoken>=2880 else finish('noise',None)
                if n>=128000:return finish('too_long',None)
                if not started and time.monotonic()-start>=20:emit('recording_idle',peak_rms=peak,context_only=True);return finish('idle',None)
        return finish('cancelled',None)
