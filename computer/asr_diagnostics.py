"""Bounded input metrics and explicitly opt-in, local ASR sample capture."""
from pathlib import Path
import hashlib,json,math,wave
import numpy as np

def summarize_pcm(pcm):
    values=np.asarray(pcm)
    if values.dtype!=np.int16 or values.ndim!=1 or not 0<len(values)<=128000:raise ValueError('Expected bounded mono s16 ASR input')
    squares=0.0;peak=rails=zeros=0
    for start in range(0,len(values),4096):
        chunk=values[start:start+4096].astype(np.float64)
        squares+=float(np.dot(chunk,chunk));peak=max(peak,int(np.max(np.abs(chunk))))
        rails+=int(np.count_nonzero((chunk==-32768)|(chunk==32767)));zeros+=int(np.count_nonzero(chunk==0))
    rms=math.sqrt(squares/len(values))
    return {'samples':len(values),'duration_s':len(values)/16000,'peak_abs_s16':peak,'rms_s16':rms,'rms_dBFS':20*math.log10(rms/32768) if rms else None,'digital_rail_samples':rails,'zero_fraction':zeros/len(values)}

class LocalASRSamples:
    def __init__(self,directory=None):
        self.directory=Path(directory).resolve() if directory is not None else None;self.counter=0;self.bargein_counter=0
        if self.directory is not None:
            allowed=(Path(__file__).resolve().parent/'output/asr-captures').resolve()
            if not self.directory.is_relative_to(allowed) or self.directory==allowed or self.directory.exists():raise ValueError('ASR diagnostic samples require a new session directory under english/output/asr-captures')
    def save(self,pcm,transcript,generation,stats):
        if self.directory is None:return None
        summary=summarize_pcm(pcm);self.directory.mkdir(parents=True,exist_ok=True);self.counter+=1
        stem=f'utterance_{self.counter:04d}_generation_{generation}';audio=self.directory/(stem+'.wav');metadata=self.directory/(stem+'.json')
        if audio.exists() or metadata.exists():raise RuntimeError('ASR diagnostic output already exists')
        with wave.open(str(audio),'wb') as target:
            target.setparams((1,2,16000,0,'NONE','not compressed'));target.writeframes(np.asarray(pcm,dtype='<i2').tobytes())
        payload={'raw_greedy_transcript':transcript,'generation':generation,'input_metrics':summary,'ASR_stats':stats,'PCM_sha256':hashlib.sha256(np.asarray(pcm,dtype='<i2').tobytes()).hexdigest(),'audio_file':audio.name,'recording_opt_in':True,'local_only':True,'correct_reference_transcript_supplied':False,'human_ASR_accuracy_accepted':False}
        metadata.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        return str(audio)
    def _write_pcm(self,path,pcm):
        pcm=np.asarray(pcm,dtype=np.int16).reshape(-1)
        if not 0<len(pcm)<=19200:raise ValueError('Expected a bounded barge-in PCM clip')
        with wave.open(str(path),'wb') as target:
            target.setparams((1,2,16000,0,'NONE','not compressed'));target.writeframes(pcm.astype('<i2').tobytes())
    def save_bargein(self,raw,clean,reference,transcript,command,generation,stats,aec_available):
        if self.directory is None:return None
        raw=np.asarray(raw,dtype=np.int16).reshape(-1);clean=np.asarray(clean,dtype=np.int16).reshape(-1)
        if len(raw)!=len(clean) or not 0<len(clean)<=19200:raise ValueError('Barge-in raw and clean PCM must be equal, bounded clips')
        reference=None if reference is None else np.asarray(reference,dtype=np.int16).reshape(-1)
        if reference is not None and len(reference)!=len(clean):raise ValueError('Barge-in reference PCM must match the cleaned clip')
        self.directory.mkdir(parents=True,exist_ok=True);self.bargein_counter+=1
        stem=f'bargein_{self.bargein_counter:04d}_generation_{generation}'
        files={'raw':stem+'_raw.wav','clean':stem+'_clean.wav'}
        paths={'raw':self.directory/files['raw'],'clean':self.directory/files['clean']}
        if reference is not None:files['reference']=stem+'_reference.wav';paths['reference']=self.directory/files['reference']
        metadata=self.directory/(stem+'.json')
        if any(path.exists() for path in [*paths.values(),metadata]):raise RuntimeError('Barge-in diagnostic output already exists')
        for kind,path in paths.items():
            self._write_pcm(path,{'raw':raw,'clean':clean,'reference':reference}[kind])
        payload={'kind':'bargein','raw_greedy_transcript':transcript,'command':command,'generation':generation,
                 'input_metrics':summarize_pcm(raw),'clean_metrics':summarize_pcm(clean),
                 'reference_metrics':None if reference is None else summarize_pcm(reference),
                 'aec_available':bool(aec_available),'reference_available':reference is not None,
                 'ASR_stats':stats,'PCM_sha256':{kind:hashlib.sha256({'raw':raw,'clean':clean,'reference':reference}[kind].astype('<i2').tobytes()).hexdigest() for kind in paths},
                 'audio_files':files,'recording_opt_in':True,'local_only':True,
                 'correct_reference_transcript_supplied':False,'human_ASR_accuracy_accepted':False}
        metadata.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        return {'directory':str(self.directory),'files':files,'metadata':metadata.name}
