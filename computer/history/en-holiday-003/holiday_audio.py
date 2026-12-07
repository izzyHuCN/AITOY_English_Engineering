"""Audio devices are opened only by the explicitly launched holiday runtime."""
import threading,time
from collections import Counter,deque
import numpy as np
class DeviceSink:
    def __init__(self,output_device=None,emit=lambda *a,**k:None):
        self.device=output_device;self.emit=emit;self.stream=None;self.data=None;self.position=0;self.finished=threading.Event();self.epoch=0;self.errors=deque(maxlen=8);self.error_counts=Counter();self.reported_errors=0;self.tail_dac=0;self.tail_wall=0
        self.zero=bytes(960)
    def _callback(self,out,frames,timing,status):
        if status:self.errors.append(str(status));self.error_counts['callback_status']+=1
        epoch=self.epoch;data=self.data
        if data is None:out[:]=self.zero[:len(out)];return
        count=min(len(out),len(data)-self.position)
        out[:count]=data[self.position:self.position+count]
        if count<len(out):out[count:]=self.zero[:len(out)-count]
        self.position+=count
        dac=float(timing.outputBufferDacTime);self.tail_dac=dac+count/48000 if dac>0 else 0
        self.tail_wall=time.monotonic()+float(self.stream.latency)+count/48000
        if epoch!=self.epoch:out[:]=self.zero[:len(out)]
        if self.position>=len(data):self.data=None;self.finished.set()
    def play(self,slot,n,cancel):
        import sounddevice as sd
        if self.stream is None:self.stream=sd.RawOutputStream(samplerate=24000,channels=1,dtype='int16',blocksize=480,device=self.device,callback=self._callback)
        if cancel.is_set():return
        self.finished.clear();self.position=0;self.data=memoryview(slot).cast('B')[:n*2]
        if not self.stream.active:self.stream.start()
        while not self.finished.wait(.01):
            if cancel.is_set():self.flush();return
        total=sum(self.error_counts.values())
        if total!=self.reported_errors:
            self.emit('output_device_status',total_errors=total,recent=list(self.errors));self.reported_errors=total
        # Callback has copied the last samples into the driver's buffer. The
        # slot may now be reused; waiting another device latency here would
        # insert an artificial gap between every pair of natural sentences.
    def flush(self):
        self.epoch+=1;self.data=None;self.tail_dac=0;self.tail_wall=0;self.finished.set()
        if self.stream is not None and self.stream.active:self.stream.abort()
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
        with sd.RawInputStream(samplerate=16000,channels=1,dtype='int16',blocksize=320,device=self.device) as stream:
            while not cancel.is_set():
                raw,overflow=stream.read(320)
                if overflow:raise RuntimeError('Microphone overflow; recording discarded')
                block=np.frombuffer(raw,dtype=np.int16);rms=float(np.sqrt(np.mean(block.astype(np.float32)**2)));peak=max(peak,rms)
                if not started and n>=4800:pcm[:4480]=pcm[320:4800];n=4480
                if n+len(block)>128000:return 'too_long',None
                pcm[n:n+len(block)]=block;n+=len(block)
                if rms>=self.threshold:started=True;silent=0;spoken+=len(block)
                elif started:silent+=len(block)
                if submit.is_set():submit.clear();return ('submitted',pcm[:n]) if started and spoken>=160 else ('empty',None)
                if started and silent>=19200:return ('complete',pcm[:n]) if spoken>=2880 else ('noise',None)
                if n>=128000:return 'too_long',None
                if not started and time.monotonic()-start>=20:emit('recording_idle',peak_rms=peak,context_only=True);return 'idle',None
        return 'cancelled',None
