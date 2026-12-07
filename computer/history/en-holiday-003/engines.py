"""Offline ctypes binding to the actual pinned BabyTalk and sanoTTS C engines."""
from pathlib import Path
import ctypes as C
import hashlib,time,wave,threading
import numpy as np

ROOT=Path(__file__).resolve().parent
MODEL_SHA='bdb6be064984b86af7c7ead182b2852420edaae252733264cd76f81bad0f8d47'
class G2PStats(C.Structure):
    _fields_=[(s,C.c_uint16) for s in ['tokens','lexicon_words','oov_words','chunks','ids','dropped','arena_peak']]
class Engines:
    def __init__(self):
        model=ROOT/'models/citrinet256_int4.mmrt';dll=ROOT/'build/babytalk_host.dll'
        for p in [model,dll]:
            if not p.is_file():raise RuntimeError(f'Missing required native engine/model: {p}. Run build.py.')
        if hashlib.sha256(model.read_bytes()).hexdigest()!=MODEL_SHA:raise RuntimeError('ASR model SHA256 mismatch')
        self.dll=C.CDLL(str(dll));self.lock=threading.Lock()
        self.dll.host_open.argtypes=[C.c_char_p];self.dll.host_open.restype=C.c_int
        self.dll.host_asr.argtypes=[C.POINTER(C.c_int16),C.c_int,C.c_char_p,C.c_int,C.POINTER(C.c_double)]
        self.dll.host_tts.argtypes=[C.c_char_p,C.POINTER(C.POINTER(C.c_int16)),C.POINTER(C.c_int),C.POINTER(C.c_double)]
        self.dll.host_g2p.argtypes=[C.c_char_p,C.POINTER(C.c_int32),C.c_int]
        self.dll.host_g2p_stats.argtypes=[C.POINTER(G2PStats)]
        self.dll.host_last_wake.argtypes=[C.POINTER(C.c_double)]
        self.dll.host_score_phrase.argtypes=[C.c_char_p,C.POINTER(C.c_double)]
        self.dll.host_free.argtypes=[C.c_void_p]
        rc=self.dll.host_open(str(model).encode('utf8'))
        if rc:raise RuntimeError(f'Actual C MMRT model open failed: {rc}')
    def asr(self,pcm,diagnostic_competitors=False):
        pcm=np.ascontiguousarray(pcm,dtype=np.int16).reshape(-1)
        if not 160<=len(pcm)<=128000:raise ValueError('ASR accepts 0.01 to 8 seconds at 16000 Hz mono')
        out=C.create_string_buffer(1024);t=(C.c_double*3)();wake=(C.c_double*5)();start=time.perf_counter()
        competitors={}
        with self.lock:
            rc=self.dll.host_asr(pcm.ctypes.data_as(C.POINTER(C.c_int16)),len(pcm),out,len(out),t)
            self.dll.host_last_wake(wake)
            if rc==0 and diagnostic_competitors:
                for phrase in ['hello bobby','hello body','hello puppy','hello everybody']:
                    score=(C.c_double*3)()
                    code=self.dll.host_score_phrase(phrase.encode('ascii'),score)
                    if code:raise RuntimeError(f'Actual C competing-phrase score failed: {code}')
                    competitors[phrase]=score[0]
        if rc:raise RuntimeError(f'Actual C ASR failed: {rc}')
        return out.value.decode('utf8'),{'features_ms':t[0],'model_ms':t[1],'ctc_ms':t[2],'asr_ms':(time.perf_counter()-start)*1000,'wake_score':wake[0],'wake_start_frame':int(wake[1]),'wake_end_frame':int(wake[2]),'output_frames':int(wake[3]),'wake_sequences':int(wake[4]),'wake_engine':'pinned_BabyTalk_kws.c_CTC_phrase_score','wake_phrase':'hello buddy',**({'diagnostic_competing_scores':competitors} if diagnostic_competitors else {})}
    def tts(self,text):
        if not text.strip() or len(text)>512:raise ValueError('TTS text must contain 1 to 512 characters')
        ids=(C.c_int32*207)();stats=G2PStats();t=(C.c_double*2)();ptr=C.POINTER(C.c_int16)();n=C.c_int();start=time.perf_counter()
        with self.lock:
            count=self.dll.host_g2p(text.encode('utf8'),ids,207);self.dll.host_g2p_stats(C.byref(stats))
            if count<=0:raise RuntimeError(f'Actual nano dictionary/normalization failed: {count}')
            if stats.oov_words or stats.dropped:raise RuntimeError(f'nano dictionary cannot pronounce all text: {stats.oov_words} OOV words, {stats.dropped} dropped phonemes')
            rc=self.dll.host_tts(text.encode('utf8'),C.byref(ptr),C.byref(n),t)
            if rc:raise RuntimeError(f'Actual nano synthesis failed: {rc}')
            try:pcm=np.ctypeslib.as_array(ptr,shape=(n.value,)).copy()
            finally:self.dll.host_free(ptr)
        return pcm,{'g2p_ms':t[0],'synth_ms':t[1],'tts_ms':(time.perf_counter()-start)*1000,'samples':len(pcm),'sample_rate':24000,'phonemes':count,'oov_words':stats.oov_words,'voice':'en_us_e12nano'}
    def close(self):
        with self.lock:self.dll.host_close()

def read_wav(path):
    with wave.open(str(path),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,16000):raise ValueError('WAV must be 16kHz mono signed16 PCM')
        return np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').copy()
def write_wav(path,pcm,rate=24000):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    with wave.open(str(path),'wb') as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(rate);w.writeframes(np.asarray(pcm,dtype='<i2').tobytes())
