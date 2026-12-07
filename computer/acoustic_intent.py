"""EN-A1-035: bounded acoustic second opinion for ordinary dialogue.

The text router answers exact/whole-query matches only.  When ASR damages a
normal question, this module scores a small, lexically related set of curated
intent key phrases with the same int4 CTC logits.  It is not an open-ended
generator: a candidate must share content words with the transcript, the best
normalised score must clear a calibrated floor, and the margin must clear a
second floor.  Every rescue is reported by the runtime.

This is PC-sample logic only.  It does not change the model, microphone,
AEC, barge-in thresholds or the S3 path.
"""
import difflib,re
from router import normalize

# One short, stable key phrase per common intent.  Longer question forms are
# not used because CTC length normalisation becomes unstable across sentences.
ACOUSTIC_INTENT_CANDIDATES={
'identity.name':'your name','identity.human':'are you a human','identity.thanks':'thank you','identity.hello':'hello',
'everyday.help':'what can you do','everyday.day':'what day is it','everyday.food':'what is your favorite food','everyday.weather':'weather today',
'feelings.sad':'i am sad','feelings.angry':'i am angry','feelings.scared':'i am scared','feelings.happy':'i am happy',
'space.sun':'what is the sun','space.moon':'what is the moon','space.mars':'what is mars','space.earth':'what is earth',
'animals.penguin':'can penguins fly','animals.whale':'tell me about whales','animals.spider':'how many legs does a spider have','animals.bee':'what do bees collect from flowers',
'math.zero':'tell me about the number zero','math.even':'what is an even number','math.add':'what does addition mean','math.multiply':'what does multiplication mean',
'identity.introduce':'introduce yourself','identity.age':'how old are you','identity.robot':'are you a robot','identity.favorite':'what do you like','identity.home':'where do you live','identity.sleep':'do you sleep',
'everyday.hungry':'i am hungry','everyday.thirsty':'i am thirsty','everyday.cold':'i am cold','everyday.hurt':'i am hurt','everyday.lost':'i am lost','everyday.school':'i go to school','everyday.play':'will you play with me','everyday.talk':'can you talk with me','everyday.rain':'is it raining','everyday.tired':'i am tired','everyday.bathroom':'i need the bathroom',
'feelings.lonely':'i feel lonely','feelings.worried':'i am worried','feelings.proud':'i am proud','feelings.grumpy':'i am grumpy',
'conversation.doing':'what are you doing','conversation.think':'do you think','conversation.learn':'can you learn','conversation.body':'do you have a body','conversation.voice':'can you hear me','conversation.tell_something':'tell me something','conversation.question':'can i ask you a question','conversation.favorite_food':'what is your favorite food','conversation.favorite_story':'what is your favorite story','conversation.funny':'make me laugh','conversation.dance':'can you dance','conversation.game':'play a game','conversation.secret':'can you keep a secret','conversation.sing':'can you sing','conversation.dream':'what do you dream about',
}

ACOUSTIC_INTENT_MIN_SCORE=-1.35
ACOUSTIC_INTENT_MIN_MARGIN=0.35
_STOP=set('what is are a an the do does can could would you me tell about please how many explain number of i am feel your my with to like think'.split())
_MEDIA=re.compile(r'\b(?:story|stories|music|song|songs|track|album|artist|playlist)\b')

def _content(text):
    return {word for word in normalize(text).split() if word not in _STOP and len(word)>=2}

def _fuzzy(left,right):
    if left==right:return True
    if len(left)<3 or len(right)<3:return False
    return difflib.SequenceMatcher(None,left,right).ratio()>=0.65

def _overlap(query,key):
    return sum(1 for word in query if any(_fuzzy(word,known) for known in key))

def candidates(text,limit=6):
    n=normalize(text)
    if not n:return []
    # A generic play request belongs to the media/catalog path, not a game answer.
    if re.match(r'^play\b',n) and not re.search(r'\b(?:game|gam)\b',n):return []
    if _MEDIA.search(n) and not re.search(r'\bgame\b',n):return []
    query=_content(n)
    if not query:return []
    found=[]
    for answer_id,phrase in ACOUSTIC_INTENT_CANDIDATES.items():
        score=_overlap(query,_content(phrase))
        if score:found.append((score,answer_id,phrase))
    found.sort(key=lambda row:(-row[0],row[1]))
    return found[:limit]

def answer_from_acoustics(engine,router,text):
    found=candidates(text)
    if not found:return None
    scored=[]
    for overlap,answer_id,phrase in found:
        try:value=engine.score_phrase(phrase)
        except Exception:return None
        if value is None:return None
        compact=re.sub(r'[^a-z]','',phrase)
        if not compact:return None
        scored.append((float(value[0])/len(compact),overlap,answer_id,phrase))
    if not scored:return None
    scored.sort(key=lambda row:(-row[0],-row[1],row[2]))
    best=scored[0];margin=None if len(scored)<2 else best[0]-scored[1][0]
    if best[0]<ACOUSTIC_INTENT_MIN_SCORE:return None
    if margin is not None and margin<ACOUSTIC_INTENT_MIN_MARGIN:return None
    entry=router.get(best[2])
    if entry is None:return None
    decision=router.answer(entry,best[0])
    evidence={'scores':{row[2]:round(row[0],6) for row in scored},'best':best[2],'score':round(best[0],6),
              'margin':None if margin is None else round(margin,6),'min_score':ACOUSTIC_INTENT_MIN_SCORE,
              'min_margin':ACOUSTIC_INTENT_MIN_MARGIN,'key_phrase':best[3],'candidates':[row[2] for row in scored]}
    return decision,evidence
