"""Offline sentence/G2P/real-nano preflight. Never saves whole-story PCM."""
from pathlib import Path
import hashlib,json,re,time
import numpy as np
from bounded_tts import BoundedTTS,SLOT_BYTES
def sentence_segments(text):
    # Content is edited as complete natural sentences. Never slice character
    # counts, numbers, words or names. A too-long sentence is a content error.
    if not re.search(r'[A-Za-z]',text):raise ValueError('Story is empty or punctuation-only')
    if re.search(r'\b(?:Dr|Mr|Mrs|Ms|St|Prof|etc)\.|\b(?:e\.g|i\.e|U\.S)\.|\b[A-Z]\.(?=\s*[A-Z])',text):
        raise ValueError('Expand abbreviations/initials before sentence preflight; names must not be split')
    protected=re.sub(r'(?<=\d)\.(?=\d)','\ue000',text)
    pattern=r'[^.!?]+[.!?]+[\"\u201d]?|[^.!?]+$'
    result=[]
    for m in re.finditer(pattern,protected):
        value=text[m.start():m.end()].strip()
        if not value:continue
        start=m.start()+len(m.group())-len(m.group().lstrip())
        result.append({'text':value,'source_start':start,'source_end':m.end(),'sha256':hashlib.sha256(value.encode()).hexdigest(),'pause_ms':100})
    if not result:raise ValueError('No speakable sentences in story')
    return result
def preflight_story(path,engine):
    path=Path(path);text=path.read_text(encoding='utf8');segments=sentence_segments(text)
    bounded=BoundedTTS(engine);slot=np.empty(SLOT_BYTES//2,np.int16);token=bounded.token();total=0;rows=[]
    for i,segment in enumerate(segments):
        try:n,stats=bounded.synthesize_into(segment['text'],slot,token)
        except Exception as exc:raise RuntimeError(f'{path.name} sentence{i}: {segment["text"]!r}: {exc}') from exc
        if n+int(segment['pause_ms']*24)>120000:raise RuntimeError(f'{path.name} sentence{i} over5seconds including pause: {segment["text"]!r} duration={n/24000:.3f}')
        if stats['clipped_samples']:raise RuntimeError(f'{path.name} sentence{i} fixed-gain clipping')
        total+=n/24000+segment['pause_ms']/1000
        rows.append({**segment,'number':i,**stats})
    return {'source':str(path),'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'voice':'en_us_e12nano','segments':rows,'total_audio_seconds':total,'total_prepare_seconds':sum(x['prepare_ms'] for x in rows)/1000,'PCM_saved':False,'runtime_slot_budget_bytes':3*SLOT_BYTES,'human_listening':'pending','real_playback':'pending'}
