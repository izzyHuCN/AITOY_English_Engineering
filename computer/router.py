"""Bounded English routing. No generation, network calls or Chinese data."""
from dataclasses import dataclass,asdict
from pathlib import Path
import hashlib,json,re,unicodedata

ROOT=Path(__file__).resolve().parent
def normalize(text):
    text=unicodedata.normalize('NFKC',text).lower().replace('\u2019',"'")
    text=re.sub(r"\bwhat's\b",'what is',text)
    text=re.sub(r"\bi'm\b",'i am',text)
    text=re.sub(r"\byou're\b",'you are',text)
    return ' '.join(re.findall(r"[a-z]+(?:'[a-z]+)?|\d+|[+*/=-]",text))
@dataclass(frozen=True)
class Decision:
    decision:str
    answer_id:str
    text:str
    action:str='speak'
    score:float=0.0
    def dict(self):return asdict(self)

NUMBERS={w:i for i,w in enumerate('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split())}
OPERATORS={'plus':'+','added to':'+','minus':'-','times':'*','multiplied by':'*','divided by':'/'}
STOPS={'stop','stopb','stop talking','be quiet','cancel','please stop','please be quiet'}
SLEEP={'goodbye','good bye','good by','goodby','bye','by','bye bye','bye-bye','byebye','by bye r','see you','see you later','good night','goodnight','night night','good nite','go to sleep','sleep','please go to sleep'}
HELPERS=set('what is are a an the do does can could would you me tell about please how many explain number of'.split())
SYNONYMS={'spiders':'spider','whales':'whale','penguins':'penguin','bees':'bee','flowers':'flower','humans':'human','numbers':'number','legs':'leg','able':'can'}
def tokens(text):
    return {SYNONYMS.get(w,w) for w in normalize(text).split() if w not in HELPERS}

def social_frame(n):
    """A vocative is removed only for the bounded first-person/social grammar.
    The original full input remains available to quotation/negation/object rules.
    """
    if n.startswith('buddy '):n=n[len('buddy '):]
    if n.endswith(' buddy'):n=n[:-len(' buddy')]
    return n

class Router:
    def __init__(self,root=None):
        self.root=Path(root) if root else ROOT/'tf-card'
        path=self.root/'index.json'
        if not path.is_file():raise RuntimeError(f'English text index missing: {path}')
        self.entries=json.loads(path.read_text(encoding='utf-8'))['entries']
        self.exact={normalize(q):e for e in self.entries for q in e['questions']}
        self.variants=[(tokens(q),e) for e in self.entries for q in e['questions']]
    def get(self,answer_id):
        return next((e for e in self.entries if e['answer_id']==answer_id),None)
    def answer(self,e,score):
        path=(self.root/e['path']).resolve()
        if not path.is_relative_to(self.root.resolve()):raise RuntimeError('Invalid answer path outside logical TF directory')
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=e['sha256']:raise RuntimeError(f"English answer hash mismatch: {e['answer_id']}")
        return Decision('library',e['answer_id'],data.decode('utf-8').strip(),score=score)
    def route(self,raw):
        n=normalize(raw)
        if not n:return Decision('empty','control.empty','','none')
        if re.search(r'["\u201c\u201d]|(?:^|\s)\x27[^\x27]+\x27',raw) or re.search(r'\b(said|says|quote|quoted|pretend|imagine)\b',n):
            return Decision('quoted_or_hypothetical','boundary.quoted','Are you asking about those words, or asking me a question?')
        # Only a complete, unquoted direct request is a command.
        if n in STOPS:return Decision('control','control.stop','','stop')
        if n in SLEEP:return Decision('control','control.sleep','','sleep')
        social=social_frame(n)
        if re.fullmatch(r'(?:thank you|thanks)(?: for your help)?',social):
            return self.answer(next(e for e in self.entries if e['answer_id']=='identity.thanks'),1.0)
        # Time words qualify a current feeling; tomorrow/yesterday, other actors,
        # reported speech and compound clauses are never removed or inferred.
        time_word=r'(?:today|now|right now|at the moment)'
        mood=re.fullmatch(rf'(?:{time_word} )?i (?:am(?: feeling)?|feel) (not )?(?:very |a little )?(happy|excited|sad|unhappy|angry|mad|scared|afraid|frightened)(?: {time_word})?',social)
        if mood:
            negative,feeling=mood.groups()
            if negative:return Decision('feeling_negated','sharing.feeling_negated','Thanks for telling me. How are you feeling?')
            topic={'excited':'happy','unhappy':'sad','mad':'angry','afraid':'scared','frightened':'scared'}.get(feeling,feeling)
            return self.answer(next(e for e in self.entries if e['answer_id']=='feelings.'+topic),1.0)
        if re.fullmatch(r'you are (?:really |so |very )?(?:amazing|great|wonderful|kind|helpful|nice)',n):
            return Decision('compliment','sharing.compliment','Thank you! That is kind of you to say.')
        wish=re.fullmatch(r'i wish (?:my )?(dad|mom|father|mother|friend|sister|brother) (?:would|could) (comfort|hug|help|listen to) me',n)
        if wish:
            actor,event=wish.groups()
            return Decision('wish','sharing.actor_wish',f'You wish your {actor} would {event} you. You could tell them how you feel.')
        if re.search(r'\b(i wish|wish i|want to be|hope to|would like to)\b',n):
            return Decision('wish','boundary.wish','That is something you would like. Would you like to tell me more?')
        if re.match(r'^i (?:will|am going to|plan to)\b',n):
            return Decision('future_plan','sharing.future','That is a plan for later. What would you like to tell me about your plan?')
        # Known negative questions are answered with their factual body, never a
        # blind yes/no. Negative commands and unsupported claims stay separate.
        if re.match(r'^(?:is|are|can|do|does)\b',n) and re.search(r'\bnot\b',n):
            positive=' '.join(w for w in n.split() if w!='not')
            if positive in self.exact:return self.answer(self.exact[positive],1.0)
        if re.search(r"\b(not|never|no|don't|doesn't|didn't|can't|cannot|won't|isn't|aren't|wasn't|without)\b",n):
            return Decision('negation','boundary.negation','Thanks for telling me. What would you like to ask?')
        recipient=re.search(r'\bmy (mom|dad|mother|father|sister|brother|friend|dog|cat)\b',n)
        if recipient and re.search(r'\b(comfort|cheer up|hug|help)\b',n) and re.match(r'^(?:please |can you |could you )?(?:say|tell|help|comfort|cheer|give)\b',n):
            who=recipient.group(1)
            if who in ('dog','cat'):return Decision('support_recipient','sharing.animal_support',f'You can stay near your {who} and ask a trusted grown up for help.')
            return Decision('support_recipient','sharing.person_support',f'You could say to your {who}: I am here with you. Would you like to talk?')
        if re.fullmatch(r'(?:please )?tell my (mom|dad|mother|father|sister|brother|friend) i love (?:her|him|them)',n):
            who=recipient.group(1)
            return Decision('support_recipient','sharing.love_message',f'You could tell your {who}: I love you.')
        if re.search(r'\b(tell|ask|say|write|give|read)\b.*\b(to|for) (my|your|the|a|an|him|her|them)\b|\b(my|your) (dog|cat|friend|sister|brother|mother|father|toy|bear)\b',n):
            return Decision('recipient','boundary.recipient','Who is this for, and what would you like me to say?')
        if re.search(r'\b(and|then|also|but|or)\b',n):
            return Decision('compound','boundary.compound','Please ask one question at a time.')
        if re.match(r'^i (?:saw|went|played|made|found|visited|learned|ate|read)\b',n):
            return Decision('personal_share','sharing.past','Thanks for sharing. What was that like for you?')
        arithmetic=self.arithmetic(n)
        if arithmetic:return arithmetic
        if n in self.exact:return self.answer(self.exact[n],1.0)
        # Conservative whole-query lexical retrieval. Extra content cannot be
        # silently dropped to force the nearest known question.
        query=tokens(n);scores={}
        for known,e in self.variants:
            if not query or not known or not query.issubset(known):continue
            score=len(query & known)/len(query | known)
            scores[e['answer_id']]=max(score,scores.get(e['answer_id'],0))
        ranked=sorted(scores.items(),key=lambda kv:kv[1],reverse=True)
        if ranked and ranked[0][1]>=0.8 and (len(ranked)==1 or ranked[0][1]-ranked[1][1]>=0.18):
            return self.answer(next(e for e in self.entries if e['answer_id']==ranked[0][0]),ranked[0][1])
        return Decision('unknown','fallback.unknown','I do not know that yet. You can ask for a story, a song, or a holiday question.')
    @staticmethod
    def arithmetic(n):
        # Full match, one operator, integers 0..100 only. No substring arithmetic.
        p=r'(?:please )?(?:what is |calculate |how much is )?([a-z]+|\d+) (plus|added to|minus|times|multiplied by|divided by|[+*/-]) ([a-z]+|\d+)(?: equals| equal to)?'
        m=re.fullmatch(p,n)
        if not m:return None
        left,op,right=m.groups()
        a=int(left) if left.isdigit() else NUMBERS.get(left)
        b=int(right) if right.isdigit() else NUMBERS.get(right)
        if a is None or b is None or not (0<=a<=100 and 0<=b<=100):return None
        op=OPERATORS.get(op,op)
        if op=='/' and b==0:return Decision('arithmetic','math.undefined','We cannot divide a number by zero.')
        if op=='/' and a%b:return Decision('arithmetic','math.fraction','That answer is not a whole number. Please try a whole number division question.')
        result={'+':lambda:a+b,'-':lambda:a-b,'*':lambda:a*b,'/':lambda:a//b}[op]()
        word={'+':'plus','-':'minus','*':'times','/':'divided by'}[op]
        return Decision('arithmetic','math.calculated',f'{a} {word} {b} equals {result}.')
