"""PC-only voice barge-in prototype: full-duplex capture, AEC and three commands.

The production S3 path will use the ESP-SR AEC/MultiNet stack.  This module is
deliberately isolated from the card/content runtime: it opens an input stream only
while story or music is playing, never rewrites a transcript, and dispatches only
the closed command set requested for the PC prototype.

Commands: stop (pause at the current PCM position), continue (resume that PCM),
bye bye/goodbye (close talk and BGM, no spoken goodbye prompt).
"I am listening." is a device prompt, never matched as a user command.
"""
import queue,re,threading,time
from pathlib import Path
import numpy as np
from router import normalize
try:
    from pyaec import Aec
except Exception:
    Aec=None

_COMMANDS={
 'Stop':{'stop','stop it','stop now','please stop','please stop it','stop please','stop playing','stop the music','stop the song','pause','pause it','pause playing'},
 'Continue':{'continue','continue playing','continue the story','continue please','please continue','resume','resume playing','please resume','go on','keep going','carry on'},
 'Goodbye':{'bye','bye bye','goodbye','good bye','see you','see you later','good night','goodnight','night night'},
}
# Observed PC ASR forms from the 2026-11-23 real-microphone run.  These are
# deliberately a finite allow-list, not an open-ended fuzzy match: 'contain'
# must not resume playback, even though it is close to 'continue'.
_EXTRA={
 # 'stub' is the observed 2026-11-29 live decode of four repeated 'stop'
 # attempts during music playback; it is kept as one finite form only.
 'Stop':{'stopck','stopb','stub'},
 'Continue':{'continu','contiu','contenu','ctiiu','containu','contanu','containyou','cantanio','canu','comiu','conani','canio','coneu','comtenu'},
 # 'thy b by' and 'e by' are the observed 2026-11-29 decodes of repeated
 # 'bye bye' while a story was playing; both are kept finite, never fuzzy.
 'Goodbye':{'bybye','byby','bbay','babay','tobye','goodby','byebye','bybyay','byeby','bubay','goodbyy','goodbyye','bybyer','thybby','eby'},
}

def _compact(text):
    return re.sub(r'[^a-z]','',normalize(text))

# EN-A1-034: a bounded second opinion for Continue while a paused bookmark is
# waiting.  Scores are CTC phrase scores from the current int4 decode, divided
# by the candidate's compact character count.  These thresholds come from the
# 267 historical live-path slices; every rescue is logged by the runtime and
# this path is never used for a normal (unpaused) request.
ACOUSTIC_CONTINUE_CANDIDATES=('continue','stop','good bye','bye bye','yes','no')
ACOUSTIC_CONTINUE_MIN_SCORE=-1.35
ACOUSTIC_CONTINUE_MIN_MARGIN=0.4

def acoustic_continue_scores(engine):
    scores={}
    for phrase in ACOUSTIC_CONTINUE_CANDIDATES:
        try:scored=engine.score_phrase(phrase)
        except Exception:return None
        if scored is None:return None
        compact=_compact(phrase)
        if not compact:return None
        scores[phrase]=float(scored[0])/len(compact)
    return scores

def acoustic_continue_decision(scores):
    if not scores or 'continue' not in scores:return None
    ranked=sorted(scores.items(),key=lambda row:row[1],reverse=True)
    if len(ranked)<2:return None
    best,best_score=ranked[0];margin=best_score-ranked[1][1]
    if best!='continue' or best_score<ACOUSTIC_CONTINUE_MIN_SCORE or margin<ACOUSTIC_CONTINUE_MIN_MARGIN:return None
    return {'scores':{key:round(float(value),6) for key,value in scores.items()},'best':best,'score':round(float(best_score),6),'margin':round(float(margin),6),'min_score':ACOUSTIC_CONTINUE_MIN_SCORE,'min_margin':ACOUSTIC_CONTINUE_MIN_MARGIN}

ACOUSTIC_CONTINUE_BLOCKED=re.compile(r'\b(?:contain|contains|content|contents|country|count|counts|counting|cannot|can not)\b|\bcan you\b')

def acoustic_continue_blocked(text):
    """Do not let a near-miss ordinary word become a playback command."""
    return bool(ACOUSTIC_CONTINUE_BLOCKED.search(normalize(text)))

def acoustic_continue_evidence(engine):
    scores=acoustic_continue_scores(engine)
    return acoustic_continue_decision(scores) if scores else None

def command_from_text(text):
    n=normalize(text)
    for command,phrases in _COMMANDS.items():
        if n in phrases:return command
    c=_compact(n)
    for command,forms in _EXTRA.items():
        if c in forms:return command
    # A bounded Continue repair for the PC ASR forms that drop or swap one
    # vowel.  It deliberately does not accept contain/content/country/can you,
    # and it does not turn an ordinary sentence into a command by prefix.
    if re.fullmatch(r'cont[a-z]{1,5}u',c):return 'Continue'
    return None

class _QueuedPCM(bytes):
    """A queued microphone block carrying its callback capture time."""
    def __new__(cls,data,captured_at):
        obj=super().__new__(cls,data)
        obj.captured_at=captured_at
        return obj

def _resample_24_to_16(pcm):
    if pcm is None or len(pcm)==0:return np.zeros(0,np.int16)
    pcm=np.asarray(pcm,dtype=np.int16).reshape(-1)
    if len(pcm)==1:return pcm.copy()
    out_len=max(1,int(round(len(pcm)*16000/24000)))
    x=np.linspace(0,len(pcm)-1,out_len)
    return np.interp(x,np.arange(len(pcm)),pcm).astype(np.int16)

class BargeInMonitor:
    """One bounded monitor; the runtime owns lifecycle and command semantics."""
    def __init__(self,sink,engine,on_command,emit=lambda *a,**k:None,threshold=450,device=None,generation=None,asr_samples=None,pre_roll_ms=240):
        if not 20<=pre_roll_ms<=400:raise ValueError('Barge-in pre-roll must be 20-400 ms')
        self.sink=sink;self.engine=engine;self.on_command=on_command;self.emit=emit;self.threshold=threshold;self.device=device;self.generation=generation;self.asr_samples=asr_samples;self.pre_roll_ms=pre_roll_ms
        self.pre_frames=max(1,int(round(pre_roll_ms/20)))
        self.thread=None;self.stop_event=threading.Event();self.queue=queue.Queue(maxsize=32)
        self.aec=None;self.pre=[];self.buf=[];self.speaking=False;self.silence=0;self.spoken=0;self.cooldown=0
        self.last_text='';self.started_at=None
    def start(self):
        if self.thread and self.thread.is_alive():return
        self.stop_event.clear();self.thread=threading.Thread(target=self._run,daemon=True,name='bargein-monitor');self.thread.start()
    def stop(self,wait=True):
        self.stop_event.set()
        if wait and self.thread and self.thread is not threading.current_thread():
            self.thread.join(2)
    def _input(self,indata,frames,time_info,status):
        if status:self.emit('bargein_input_status',status=str(status))
        payload=_QueuedPCM(bytes(indata),time.monotonic())
        try:self.queue.put_nowait(payload)
        except queue.Full:self.emit('bargein_queue_dropped',frames=frames)
    def _run(self):
        try:
            import sounddevice as sd
            self.aec=None
            if Aec is not None:
                try:self.aec=Aec(320,2048,16000)
                except Exception as exc:self.emit('bargein_aec_unavailable',message=str(exc))
            self.started_at=time.monotonic()
            self.emit('bargein_started',sample_rate=16000,frame_samples=320,aec_available=self.aec is not None,asr_diagnostics=self.asr_samples is not None and getattr(self.asr_samples,'directory',None) is not None,threshold=self.threshold,pre_roll_ms=self.pre_roll_ms,pre_frames=self.pre_frames,commands=sorted(_COMMANDS))
            with sd.RawInputStream(samplerate=16000,channels=1,dtype='int16',blocksize=320,device=self.device,callback=self._input):
                while not self.stop_event.is_set():
                    try:raw=self.queue.get(timeout=.1)
                    except queue.Empty:continue
                    self._process(np.frombuffer(raw,dtype='<i2'),getattr(raw,'captured_at',None))
        except Exception as exc:
            self.emit('bargein_error',message=str(exc),aec_available=self.aec is not None)
        finally:
            self.emit('bargein_stopped',elapsed_s=None if self.started_at is None else time.monotonic()-self.started_at)
            self.thread=None
    def _cancel_echo(self,mic,capture_time=None):
        far=None
        try:
            if capture_time is not None and hasattr(self.sink,'reference_snapshot_at'):
                reference=_resample_24_to_16(self.sink.reference_snapshot_at(capture_time,.6))
            else:
                reference=_resample_24_to_16(self.sink.reference_snapshot(.6))
            if len(reference)>=len(mic):far=np.asarray(reference[-len(mic):],dtype=np.int16)
        except Exception as exc:
            self.emit('bargein_aec_error',message=str(exc))
            far=None
        if self.aec is None or far is None:return mic.astype(np.float32),far
        try:
            out=self.aec.cancel_echo(np.asarray(mic,dtype=np.int16).tolist(),far.tolist())
            return np.asarray(out,dtype=np.float32),far
        except Exception as exc:
            self.emit('bargein_aec_error',message=str(exc));return mic.astype(np.float32),far
    def _process(self,mic,capture_time=None):
        clean,reference=self._cancel_echo(mic,capture_time)
        clean16=np.clip(clean,-32768,32767).astype(np.int16)
        rms=float(np.sqrt(np.mean(clean.astype(np.float32)**2))) if len(clean) else 0.0
        now=time.monotonic()
        if self.cooldown>now:return
        frame=(np.asarray(mic,dtype=np.int16).reshape(-1).copy(),clean16,None if reference is None else np.asarray(reference,dtype=np.int16).reshape(-1).copy())
        if not self.speaking:
            self.pre.append(frame)
            self.pre=self.pre[-self.pre_frames:]
            if rms>=self.threshold:
                self.speaking=True;self.buf=[(a.copy(),b.copy(),None if c is None else c.copy()) for a,b,c in self.pre]
                self.pre=[];self.silence=0;self.spoken=sum(len(b) for _,b,_ in self.buf)
            return
        self.buf.append(frame);self.spoken+=len(clean16)
        if rms<self.threshold*.7:self.silence+=len(clean16)
        else:self.silence=0
        if self.silence>=4800 or self.spoken>=19200:
            self._finish()
    def _finish(self):
        if not self.buf:
            self.speaking=False;self.silence=0;self.spoken=0;return
        raw=np.concatenate([x[0] for x in self.buf])
        pcm=np.concatenate([x[1] for x in self.buf])
        reference=np.concatenate([x[2] for x in self.buf]) if all(x[2] is not None for x in self.buf) else None
        self.buf=[];self.speaking=False;self.silence=0;self.spoken=0
        if len(pcm)<2400:return
        raw=raw[-19200:].astype(np.int16);pcm=pcm[-19200:].astype(np.int16)
        if reference is not None:reference=reference[-19200:].astype(np.int16)
        raw_rms=float(np.sqrt(np.mean(raw.astype(np.float32)**2)))
        clean_rms=float(np.sqrt(np.mean(pcm.astype(np.float32)**2)))
        reference_rms=float(np.sqrt(np.mean(reference.astype(np.float32)**2))) if reference is not None else None
        diagnostics={'raw_rms':round(raw_rms,2),'clean_rms':round(clean_rms,2),'reference_rms':None if reference_rms is None else round(reference_rms,2),'duration_s':round(len(pcm)/16000,3),'reference_samples':0 if reference is None else len(reference),'aec_available':self.aec is not None}
        try:
            text,stats=self.engine.asr(pcm)
        except Exception as exc:
            self.emit('bargein_asr_error',message=str(exc),**diagnostics);return
        stats={} if stats is None else stats
        command=command_from_text(text)
        if self.asr_samples is not None and self.asr_samples.directory is not None:
            try:
                saved=self.asr_samples.save_bargein(raw,pcm,reference,text,command,self.generation,stats,self.aec is not None)
                self.emit('bargein_diagnostic_saved',command=command,path=saved,local_only=True,recording_opt_in=True,**diagnostics)
            except Exception as exc:
                self.emit('bargein_diagnostic_save_failed',command=command,message=str(exc),normal_bargein_continues=True)
        self.emit('bargein_asr',transcript=text,command=command,samples=len(pcm),**diagnostics,**{k:v for k,v in stats.items() if k in ('asr_ms','model_ms','features_ms','ctc_ms')})
        if command is None:return
        self.last_text=text;self.cooldown=time.monotonic()+.8
        try:self.on_command(command,text)
        except Exception as exc:self.emit('bargein_command_error',command=command,message=str(exc))
