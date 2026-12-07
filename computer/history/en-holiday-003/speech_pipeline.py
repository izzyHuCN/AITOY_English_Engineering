"""Three fixed PCM slots; native producer and independent output consumer."""
import queue,threading,time,subprocess
import numpy as np
from bounded_tts import BoundedTTS,SLOT_BYTES,MAX_SAMPLES,SynthesisCancelled
class SpeechPipeline:
    def __init__(self,engine,sink,emit=lambda *a,**k:None):
        self.tts=BoundedTTS(engine);self.sink=sink;self.emit=emit
        self.slots=[np.empty(SLOT_BYTES//2,dtype=np.int16) for _ in range(3)]
        self.producer=None;self.consumer=None;self.error=None;self.records=[]
    def start(self,segments,generation,music=None):
        if self.producer and (self.producer.is_alive() or self.consumer.is_alive()):raise RuntimeError('Previous generation still owns PCM/compute resources')
        self.generation=generation;self.segments=list(segments);self.music=music;self.decoder=None;self.cancel_token=self.tts.token()
        self.free=queue.Queue(3);self.ready=queue.Queue(3)
        for i in range(3):self.free.put(i)
        self.done=threading.Event();self.error=None;self.records=[];self.started=time.monotonic()
        self.producer=threading.Thread(target=self._produce,name='nano-producer',daemon=True)
        self.consumer=threading.Thread(target=self._consume,name='pcm-consumer',daemon=True)
        self.producer.start();self.consumer.start()
    def _put_free(self,index):self.free.put_nowait(index)
    def _produce(self):
        held=None
        try:
            if self.music:
                self._produce_music();return
            for number,segment in enumerate(self.segments):
                while not self.cancel_token.is_set():
                    try:held=self.free.get(timeout=.025);break
                    except queue.Empty:pass
                if self.cancel_token.is_set():break
                start=time.perf_counter();text=segment['text']
                n,stats=self.tts.synthesize_into(text,self.slots[held],self.cancel_token)
                pause=int(segment.get('pause_ms',0)*24)
                if n+pause>MAX_SAMPLES:raise RuntimeError(f'Segment {number} exceeds5seconds including pause')
                self.slots[held][n:n+pause]=0;n+=pause
                if self.cancel_token.is_set():break
                item={'slot':held,'samples':n,'number':number,'generation':self.generation,'stats':stats,'ready_at':time.monotonic(),'pause_ms':segment.get('pause_ms',0)}
                self.ready.put_nowait(item);held=None
                with self.ready.mutex:ready_s=sum(x['samples']/24000 for x in self.ready.queue)
                self.emit('segment_ready',generation=self.generation,segment=number,ready_slots=self.ready.qsize(),ready_s=ready_s,read_and_prepare_ms=(time.perf_counter()-start)*1000,**stats)
        except SynthesisCancelled:pass
        except Exception as exc:
            self.error=exc;self.emit('pipeline_failure',generation=self.generation,error=str(exc));self.cancel_token.cancel();self.sink.flush()
        finally:
            if held is not None:self._put_free(held)
            self.done.set()
    def _produce_music(self):
        from pathlib import Path
        root=Path(__file__).resolve().parent
        command=[str(root/'tools/audio/ffmpeg.exe'),'-v','error','-i',str(self.music),'-f','s16le','-ac','1','-ar','24000','pipe:1']
        self.decoder=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        index=None;number=0
        try:
            while not self.cancel_token.is_set():
                try:index=self.free.get(timeout=.025)
                except queue.Empty:continue
                data=memoryview(self.slots[index]).cast('B');n=0;start=time.perf_counter()
                while n<240000 and not self.cancel_token.is_set():
                    got=self.decoder.stdout.readinto(data[n:240000])
                    if not got:break
                    n+=got
                if self.cancel_token.is_set() or not n:break
                if n%2:raise RuntimeError('Odd-byte decoded music PCM')
                item={'slot':index,'samples':n//2,'number':number,'generation':self.generation,'stats':{'prepare_ms':(time.perf_counter()-start)*1000,'music':True},'ready_at':time.monotonic(),'pause_ms':0}
                self.ready.put_nowait(item);index=None;number+=1
            if not self.cancel_token.is_set() and self.decoder.wait()!=0:raise RuntimeError('Music decoder failure')
        finally:
            if index is not None:self._put_free(index)
            if self.decoder.poll() is None:self.decoder.kill()
            self.decoder.wait();self.decoder.stdout.close()
    def _consume(self):
        played=0;begun=False;expected_end=None
        try:
            minimum=2 if self.music else min(2,len(self.segments))
            while not self.cancel_token.is_set():
                if not begun:
                    if self.ready.qsize()<minimum and not self.done.is_set():time.sleep(.005);continue
                    begun=True
                    self.emit('playback_primed',generation=self.generation,ready_slots=self.ready.qsize(),first_ready_latency_ms=(time.monotonic()-self.started)*1000)
                try:item=self.ready.get(timeout=.025)
                except queue.Empty:
                    if self.done.is_set():break
                    if expected_end is not None:
                        self.emit('underflow',generation=self.generation,next_segment=played,wait_since_deadline_ms=max(0,(time.monotonic()-expected_end)*1000));expected_end=None
                    continue
                index=item['slot']
                try:
                    if self.cancel_token.is_set():break
                    if item['generation']!=self.generation:raise RuntimeError('Stale PCM generation')
                    start=time.monotonic();expected_end=start+item['samples']/24000
                    self.emit('segment_playing',generation=self.generation,segment=item['number'],samples=item['samples'],deadline=expected_end,ready_slots=self.ready.qsize())
                    self.sink.play(self.slots[index],item['samples'],self.cancel_token)
                    if not self.cancel_token.is_set():played+=1;self.records.append(item);self.emit('segment_played',generation=self.generation,segment=item['number'],play_wall_s=time.monotonic()-start,nominal_s=item['samples']/24000)
                finally:self._put_free(index)
            self.emit('pipeline_finished',generation=self.generation,played_segments=played,cancelled=self.cancel_token.is_set(),failure=str(self.error) if self.error else None)
        except Exception as exc:
            self.error=exc;self.cancel_token.cancel();self.sink.flush();self.emit('pipeline_failure',generation=self.generation,error=str(exc))
    def cancel(self):
        if not hasattr(self,'cancel_token'):return
        before=time.perf_counter();self.sink.flush();self.cancel_token.cancel()
        if self.decoder and self.decoder.poll() is None:self.decoder.kill()
        self.emit('cancel_requested',generation=self.generation,flush_call_ms=(time.perf_counter()-before)*1000)
    def join(self,timeout=None):
        deadline=None if timeout is None else time.monotonic()+timeout
        for worker in [self.producer,self.consumer]:
            if worker:worker.join(None if deadline is None else max(0,deadline-time.monotonic()))
        alive=any(x and x.is_alive() for x in [self.producer,self.consumer])
        if not alive and hasattr(self,'ready'):
            while True:
                try:self._put_free(self.ready.get_nowait()['slot'])
                except queue.Empty:break
        return not alive
    def is_alive(self):return any(x and x.is_alive() for x in [self.producer,self.consumer])

class SilentTimingSink:
    """Real elapsed wall time, silent. Never described as audible playback."""
    def __init__(self):self.flushed=threading.Event();self.samples=0
    def play(self,slot,n,cancel):
        self.flushed.clear();self.samples+=n
        deadline=time.monotonic()+n/24000
        while time.monotonic()<deadline:
            if cancel.is_set() or self.flushed.wait(min(.01,max(0,deadline-time.monotonic()))):return
    def flush(self):self.flushed.set()
