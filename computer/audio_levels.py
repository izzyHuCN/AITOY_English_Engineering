"""Fixed per-voice output gain; bounded soft knee, no sentence normalization.

This post-processing leaves the native model, PCM proofs and source media intact.
The same transfer function applies to every speech sample, including stories.
"""
import math
import numpy as np

class OutputLevels:
    def __init__(self,profile):
        if profile.get('format')!='output-levels-v1' or profile.get('voice_id')!='en_us_e12nano':raise ValueError('Unsupported output level profile')
        if profile.get('sample_rate_hz')!=24000 or profile.get('music_gain_db')!=0 or profile.get('master_gain')!=1:raise ValueError('Output profile must use calibrated music at unity')
        gain=profile.get('speech_gain_db');ceiling=profile.get('speech_ceiling_dbfs');knee=profile.get('speech_knee_dbfs')
        if any(isinstance(x,bool) or not isinstance(x,(float,int)) or not math.isfinite(x) for x in (gain,ceiling,knee)):raise ValueError('Nonfinite output gain')
        if not 0<=gain<=30 or not -6<=ceiling<=-1 or not -12<=knee<ceiling:raise ValueError('Output level bounds invalid')
        self.gain=10**(gain/20);self.ceiling=10**(ceiling/20);self.knee=10**(knee/20)
        self.scratch=np.empty(480,np.float32)
    def apply_speech(self,slot,n,cancel=None):
        if not isinstance(slot,np.ndarray) or slot.dtype!=np.int16 or slot.ndim!=1 or not 0<=n<=len(slot):raise ValueError('Output PCM format invalid')
        for start in range(0,n,len(self.scratch)):
            if cancel is not None and cancel.is_set():return False
            count=min(len(self.scratch),n-start);work=self.scratch[:count]
            np.multiply(slot[start:start+count],self.gain/32768,out=work,casting='unsafe')
            magnitude=np.abs(work);over=magnitude>self.knee
            # Smooth at the knee, asymptotic ceiling; no hard wrap or clipping.
            magnitude[over]=self.knee+(self.ceiling-self.knee)*np.tanh((magnitude[over]-self.knee)/(self.ceiling-self.knee))
            np.copysign(magnitude,work,out=work);np.multiply(work,32768,out=work);np.rint(work,out=work)
            slot[start:start+count]=work
        return True
