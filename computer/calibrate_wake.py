"""Provisional CTC score calibration, explicitly synthetic and not user acceptance.

Uses the actual pinned C ASR+KWS and nano. No audio devices, human recordings,
model training, alternate recognizers or transcript aliases are used.
"""
from pathlib import Path
import hashlib,json,time
import numpy as np
from engines import Engines,ROOT,read_wav

POSITIVES=['Hello Buddy.','Hello, Buddy.','Hello Buddy!','Hello buddy?','Hello Buddy','Hello. Buddy.','Hello Buddy. I have a question.']
NEGATIVES=['Hello.','Hello body.','Hello, body.','Hello Bobby.','Hello, Bobby.','Hello puppy.',
 'Hello everybody.','Hey Buddy.','Good Buddy.','Buddy.','Good morning.',
 'What is your name?','Can you hear me?','Can you tell me a story?','How are you?',
 'What is the Moon?','I am happy today.','Thank you Buddy.']
def resample(pcm,speed=1):
    return np.interp(np.arange(0,len(pcm),1.5*speed),np.arange(len(pcm)),pcm).round().astype(np.int16)
def main():
    engine=Engines();rows=[];failures=[]
    try:
        for positive,phrases in [(True,POSITIVES),(False,NEGATIVES)]:
            for text in phrases:
                try:pcm,_=engine.tts(text)
                except Exception as exc:failures.append({'text':text,'error':str(exc)});continue
                for speed in [.85,1,1.15]:
                    data=resample(pcm,speed);actual,stats=engine.asr(data,diagnostic_competitors=True)
                    rows.append({'source':'actual_nano_synthetic','reference':text,'target_present':positive,'speed':speed,'pcm16_sha256':hashlib.sha256(data.tobytes()).hexdigest(),'actual_greedy':actual,**stats})
        for label,data in [('silence',np.zeros(32000,np.int16)),('low_noise',np.random.default_rng(41).normal(0,300,32000).clip(-32768,32767).astype(np.int16)),('white_noise',np.random.default_rng(42).normal(0,1500,32000).clip(-32768,32767).astype(np.int16)),('loud_noise',np.random.default_rng(43).normal(0,6000,32000).clip(-32768,32767).astype(np.int16)),('prerecorded_human_goforward',read_wav(ROOT/'samples/goforward.wav'))]:
            actual,stats=engine.asr(data,diagnostic_competitors=True)
            rows.append({'source':'prerecorded_human_negative' if label.startswith('prerecorded') else 'synthetic_noise','reference':label,'target_present':False,'actual_greedy':actual,**stats})
    finally:engine.close()
    pos=[x for x in rows if x['target_present']];neg=[x for x in rows if not x['target_present']]
    # Choose a threshold strictly above every observed negative. This is a
    # transparent calibration-set fit, NOT held-out or real-user performance.
    best_negative=max(x['wake_score'] for x in neg)
    threshold=best_negative+1.0
    report={'scope':'synthetic calibration-set diagnostics, NOT measured live-user accuracy','target':'hello buddy','spellings':['hello buddy'],'engine':'pinned BabyTalk kws.c on the exact same native CTC logits as greedy decoding','model_sha256':hashlib.sha256((ROOT/'models/citrinet256_int4.mmrt').read_bytes()).hexdigest(),'DLL_sha256':hashlib.sha256((ROOT/'build/babytalk_host.dll').read_bytes()).hexdigest(),'score_semantics':'greater is better;0 means phrase is the best reading of its span; not a probability','selection_rule':'max(observed negative score)+1.0; calibration data reused for selection; no held-out or human-positive claim','provisional_threshold':threshold,'best_negative':best_negative,'positive_count':len(pos),'negative_count':len(neg),'synthetic_positives_passing':sum(x['wake_score']>=threshold for x in pos),'negatives_passing':sum(x['wake_score']>=threshold for x in neg),'real_user_positive_recordings':0,'real_user_acceptance':'pending','failures':failures,'rows':rows}
    path=ROOT/'reports/kws-calibration-v2.json';path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='rows'},ensure_ascii=False,indent=2))
    print('Highest negative scores:',[(x['reference'],x.get('speed'),x['wake_score']) for x in sorted(neg,key=lambda x:-x['wake_score'])[:8]])
if __name__=='__main__':main()
