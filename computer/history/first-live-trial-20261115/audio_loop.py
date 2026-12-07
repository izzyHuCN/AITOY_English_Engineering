"""Real sounddevice capture/playback, half duplex, with keyboard cancellation."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import math,os,time
import numpy as np
import sounddevice as sd

RATE=16000
class Cancelled(Exception):pass
class QuitRequested(Exception):pass
class Keyboard:
    def poll(self):
        if os.name=='nt':
            import msvcrt
            if msvcrt.kbhit():
                k=msvcrt.getwch().lower()
                if k=='q':raise QuitRequested()
                if k in ('\x1b',' '):raise Cancelled()

class Endpoint:
    """20 ms input blocks. Timing uses sample counts, not inference time."""
    def __init__(self,threshold=450):
        self.threshold=threshold;self.blocks=[];self.pre=deque(maxlen=15)
        self.speech_frames=0;self.total=0;self.silence=0;self.started=False
    def feed(self,block):
        rms=float(np.sqrt(np.mean(block.astype(np.float32)**2)))
        loud=rms>=self.threshold
        if not self.started:
            self.pre.append(block.copy())
            if not loud:return None
            self.started=True;self.blocks=list(self.pre);self.total=sum(len(x) for x in self.blocks)
        else:
            self.blocks.append(block.copy());self.total+=len(block)
        if loud:self.speech_frames+=len(block);self.silence=0
        else:self.silence+=len(block)
        if self.silence>=int(1.2*RATE):
            if self.speech_frames<int(.18*RATE):return 'noise'
            return 'complete'
        if self.total>=8*RATE:return 'too_long'
        return None
    def pcm(self):return np.concatenate(self.blocks) if self.blocks else np.empty(0,np.int16)

class Audio:
    def __init__(self,input_device=None,output_device=None,threshold=450,keyboard=None):
        self.input=input_device;self.output=output_device;self.threshold=threshold
        self.keys=keyboard or Keyboard();self.recording=False;self.playing=False
        sd.check_input_settings(device=self.input,samplerate=RATE,channels=1,dtype='int16')
        sd.check_output_settings(device=self.output,samplerate=24000,channels=1,dtype='int16')
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='actual-C-engine')
    def capture(self,active):
        if self.playing:raise RuntimeError('Half duplex violation: playback still active')
        endpoint=Endpoint(self.threshold);start=time.monotonic()
        self.recording=True
        try:
            with sd.InputStream(device=self.input,samplerate=RATE,channels=1,dtype='int16',blocksize=320) as stream:
                while True:
                    self.keys.poll();block,overflow=stream.read(320)
                    if overflow:raise RuntimeError('Microphone input overflow; clip discarded')
                    result=endpoint.feed(block[:,0])
                    if result:return result,endpoint.pcm()
                    if active and not endpoint.started and time.monotonic()-start>=20:return 'idle',None
        finally:self.recording=False
    def compute(self,fn,*args):
        future=self.executor.submit(fn,*args)
        try:
            while not future.done():self.keys.poll();time.sleep(.01)
            self.keys.poll();return future.result()
        except (Cancelled,QuitRequested):
            # Native calls are serial and bounded by the 8s input limit. Let the
            # current native call finish, discard its result, never enqueue speech.
            sd.stop()
            while not future.done():time.sleep(.01)
            raise
    def play(self,pcm):
        if self.recording:raise RuntimeError('Half duplex violation: microphone open')
        self.playing=True
        try:
            sd.play(pcm,24000,device=self.output,blocking=False)
            while sd.get_stream().active:self.keys.poll();time.sleep(.02)
            self.keys.poll()
        finally:sd.stop();self.playing=False
    def close(self):
        sd.stop();self.executor.shutdown(wait=True,cancel_futures=True)
