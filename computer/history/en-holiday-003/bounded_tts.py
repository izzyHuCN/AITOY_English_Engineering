"""Direct native synthesis into a fixed caller-owned PCM slot; no PCM copies."""
import ctypes as C,threading,time
import numpy as np
SLOT_BYTES=256*1024
MAX_SAMPLES=120000
class SynthesisCancelled(Exception):pass
class NativeCancel:
    def __init__(self,engine):self.flag=C.c_int32(0);self.event=threading.Event();self.engine=engine
    def cancel(self):self.event.set();self.engine.dll.host_cancel(C.byref(self.flag))
    def is_set(self):return self.event.is_set()
class BoundedTTS:
    def __init__(self,engine):
        self.engine=engine
        engine.dll.host_cancel.argtypes=[C.POINTER(C.c_int32)]
        engine.dll.host_tts_into.argtypes=[C.c_char_p,C.POINTER(C.c_int16),C.c_int,C.POINTER(C.c_int32),C.POINTER(C.c_double)]
    def token(self):return NativeCancel(self.engine)
    def synthesize_into(self,text,slot,cancel):
        if not text.strip() or len(text)>512:raise ValueError('Segment text outside 1..512 characters')
        if slot.dtype!=np.int16 or not slot.flags.c_contiguous or slot.nbytes!=SLOT_BYTES:raise ValueError('Expected exactly one contiguous256KiB int16 slot')
        stats=(C.c_double*8)();start=time.perf_counter()
        with self.engine.lock:
            rc=self.engine.dll.host_tts_into(text.encode('utf8'),slot.ctypes.data_as(C.POINTER(C.c_int16)),MAX_SAMPLES,C.byref(cancel.flag),stats)
        if rc==-103:raise SynthesisCancelled()
        if rc:raise RuntimeError(f'Bounded native nano failed rc={rc}; -101=G2P/OOV, -104=>5second PCM capacity')
        n=int(stats[0]);elapsed=time.perf_counter()-start
        return n,{'samples':n,'duration_s':n/24000,'g2p_ms':stats[1],'synth_ms':stats[2],'prepare_ms':elapsed*1000,'peak':int(stats[3]),'clipped_samples':int(stats[4]),'arena_peak':int(stats[5]),'callbacks':int(stats[6]),'phonemes':int(stats[7]),'rtf':elapsed/(n/24000) if n else 0,'postprocess':'fixed_gain10240,no_per_segment_peak_normalization,no_overlap','pcm_slot_bytes':SLOT_BYTES}
