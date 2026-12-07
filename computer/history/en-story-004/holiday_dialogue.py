"""Small offline holiday/story state; explicit controls and bounded follow-ups."""
from pathlib import Path
from collections import deque
import difflib,json,random,re,time
from router import Router,normalize
from content_preflight import sentence_segments
from holiday_cards import validate_card
FALLBACKS={
 'unclear':['I did not understand that. Please try one short question.','Please say that another way. One short question can help.','I am not sure what you mean. Could you try again?'],
 'knowledge':['I do not know that yet. We can try a holiday question.','That is outside my small library. You can choose a story instead.','I do not have that answer. We can talk about a holiday.'],
 'name':['Which story do you mean? Please choose one of these two.','I am not sure about that title. Which of these stories would you like?','That name is not clear to me. You can pick one of two stories.'],
 'clarify':['Please ask one thing at a time.','Could you choose one question first?','Let us take one question at a time.']}
def request_frame(n):
    """Unwrap only an explicit bounded request; never erase actor/negation."""
    core=re.sub(r'^please | please$','',n).strip();explicit=False
    m=re.fullmatch(r'(?:can|could|would) you (.+)',core)
    if m:core=m.group(1);explicit=True
    else:
        m=re.fullmatch(r'(?:can|could|may) i ((?:hear|read|listen to) .+)',core)
        if m:core=m.group(1);explicit=True
        else:
            m=re.fullmatch(r'i would like to ((?:hear|read|listen to|know) .+)',core)
            if m:core=m.group(1);explicit=True
    return core,explicit
class HolidayDialogue:
    def __init__(self,card_root=None,rng=None,holiday='christmas'):
        self.root=Path(card_root) if card_root else Path(__file__).resolve().parent/'tf-card'
        self.cards={h:validate_card(self.root,h) for h in ['christmas','halloween'] if (self.root/h/'manifest.json').is_file()}
        self.catalog=json.loads((self.root/'common/catalog.json').read_text())['stories']
        self.groups={h:json.loads((self.root/h/'dialogue.json').read_text())['groups'] for h in self.cards}
        if holiday not in self.cards:raise RuntimeError('Selected holiday card is missing or unknown')
        self.active_card=holiday;self.common=Router(self.root/'common/qa');self.rng=rng or random.Random();self.recent=deque(maxlen=2);self.used=set();self.fallback_recent={k:deque(maxlen=2) for k in FALLBACKS};self.clear()
    def clear(self):self.state={'holiday':None,'topic':None,'facet':0,'pending_choice':None,'last_story':None};self.turns=0;self.last_time=None
    def _result(self,action,text='',**extra):return {'action':action,'text':text,'segments':sentence_segments(text) if text else [],'state':dict(self.state),**extra}
    def fallback(self,kind):
        choices=[x for x in FALLBACKS[kind] if x not in self.fallback_recent[kind]]
        text=self.rng.choice(choices);self.fallback_recent[kind].append(text)
        return self._result('speak',text,decision='fallback.'+kind)
    def _story(self,item,explicit=False):
        self.state.update(holiday=item['holiday'] if item['holiday'] in self.cards else None,topic='story',last_story=item['story_id'],pending_choice=None,facet=0)
        self.recent.append(item['story_id']);self.used.add(item['story_id'])
        document=json.loads((self.root/item['segments']).read_text(encoding='utf8'))
        return {'action':'story','text':item['title'],'story_id':item['story_id'],'segments':document['segments'],'state':dict(self.state),'source':item['text'],'explicit_title':explicit}
    def _random_story(self,holiday=None):
        pool=[x for x in self.catalog if (x['holiday']==holiday if holiday else x['holiday'] in ('general',self.active_card)) and x['story_id'] not in self.recent and x['story_id'] not in self.used]
        if not pool:return self._result('speak','You have heard the other stories in this group. You can ask for a title to hear it again.',decision='stories.exhausted')
        return self._story(self.rng.choice(pool))
    def route(self,text,now=None):
        now=time.monotonic() if now is None else now
        if self.last_time is not None and (now-self.last_time>120 or self.turns>=4):self.clear()
        self.last_time=now;self.turns+=1;n=normalize(text)
        core,explicit_request=request_frame(n)
        base=self.common.route(text)
        named=[x for x in self.catalog if any(re.search(r'\b'+re.escape(a)+r'\b',n) for a in x['aliases'])]
        direct_title=any(n==a for x in named for a in x['aliases'])
        story_request=bool(re.search(r'\b(story|stories|read|tell|hear|play)\b',n)) or direct_title
        # Quoting a known title in a direct request differs from reporting a
        # quoted command. No substring command/negation is executed here.
        title_body=re.sub(r'^(?:(?:read|play)(?: me)?|tell me|hear|listen to) ','',core)
        quoted_title=base.decision=='quoted_or_hypothetical' and len(named)==1 and title_body in named[0]['aliases'] and title_body!=core
        if quoted_title and not re.search(r"\b(not|don't|wish|said|says|pretend|imagine)\b",n):return self._story(named[0],True)
        if base.action in ('stop','sleep'):
            self.clear();return self._result('stop' if base.action=='stop' else 'goodbye',decision=base.answer_id)
        if base.decision in ('quoted_or_hypothetical','negation','wish','future_plan','recipient','support_recipient','feeling_negated') and not (base.decision=='wish' and explicit_request):
            self.clear();return self._result('speak',base.text,decision=base.answer_id)
        missing_holiday=next((h for h in ['christmas','halloween'] if h not in self.cards and re.search(r'\b'+h+r'\b',n)),None)
        if missing_holiday:return self._result('speak','That holiday pack is not on this card.',decision='card.holiday_missing')
        # A new explicit topic always outranks a previous clarification/follow-up.
        for holiday,groups in self.groups.items():
            for group in groups:
                if n in [normalize(q) for q in group['triggers']] or group['topic']=='meaning' and n in (holiday,'what about '+holiday,'now '+holiday):
                    self.state.update(holiday=holiday,topic=group['topic'],facet=1,pending_choice=None,last_story=None)
                    self.turns=1;return self._result('speak',group['turns'][0]['text'],decision=holiday+'.'+group['topic']+'.1')
        explicit_holiday=next((h for h in self.groups if re.search(r'\b'+h+r'\b',n)),None)
        context_holiday=explicit_holiday or self.state['holiday']
        facet=None
        date_core=re.sub(r'^(?:tell me |let me know |know )','',core)
        if re.fullmatch(r'(?:(?:when is|what date is|what day is) (?:it|christmas|halloween)(?: on)?|when (?:it|christmas|halloween) is|when do people celebrate (?:christmas|halloween))',date_core):facet='date'
        elif n in ('what do people usually do','what do people do','how do people celebrate','what activities do people do'):facet='activities'
        elif n in ('does everyone celebrate it','does everybody celebrate it','does everyone celebrate','do all people celebrate it'):facet='inclusion'
        if facet and context_holiday:
            month='December 25' if context_holiday=='christmas' else 'October 31'
            response={'date':f'It is on {month}. Families can have different plans for the day.',
              'activities':'Some people share music or food or gifts.' if context_holiday=='christmas' else 'Some people wear costumes or decorate pumpkins.',
              'inclusion':'No, not everyone celebrates it. Different families have different traditions.'}[facet]
            self.state.update(holiday=context_holiday,topic='meaning',facet=min(4,int(self.state['facet'])+1),pending_choice=None,last_story=None)
            return self._result('speak',response,decision=context_holiday+'.'+facet)
        # Exact audited title aliases; no nearest-title auto execution.
        request=story_request
        if request and len(named)==1:return self._story(named[0],True)
        if self.state['pending_choice'] and n in ('first','the first one','second','the second one'):
            pos=0 if 'first' in n else 1;sid=self.state['pending_choice'][pos]
            return self._story(next(x for x in self.catalog if x['story_id']==sid),True)
        polite=core
        if polite in ('another','another story','another one','a different one','one more story','can i hear another story','can i hear another one'):
            if self.state['topic']=='story':return self._random_story(self.state['holiday'])
            return self.fallback('clarify')
        if request and (re.search(r'\b(story|stories)\b',n) or re.match(r'^(?:please )?(?:read|play|can i hear|could i hear)\b',n)):
            holiday='christmas' if 'christmas' in n else 'halloween' if 'halloween' in n else None
            generic=bool(re.fullmatch(r'(?:(?:(?:tell|read|play)(?: me)?|hear|listen to) )?(?:a |an |the |random )?(?:(christmas|halloween) )?story',core))
            if generic:return self._random_story(holiday)
            ranked=sorted(self.catalog,key=lambda x:max(difflib.SequenceMatcher(None,n,a).ratio() for a in x['aliases']),reverse=True)
            choices=ranked[:2];self.state.update(topic='story_choice',pending_choice=[x['story_id'] for x in choices])
            return self._result('speak',self.fallback('name')['text']+' '+choices[0]['title']+' or '+choices[1]['title']+'?',decision='stories.choose_two')
        if base.answer_id=='identity.thanks' or base.decision=='compliment':return self._result('speak',base.text,decision=base.answer_id)
        if base.decision=='library' or base.decision in ('arithmetic','personal_share'):
            self.state.update(topic='common',pending_choice=None,last_story=None,facet=0)
            return self._result('speak',base.text,decision=base.answer_id)
        if n in ('yes','tell me more','what else','why','next','go on') and self.state['holiday'] and self.state['topic'] not in ('story','story_choice','common'):
            group=next(g for g in self.groups[self.state['holiday']] if g['topic']==self.state['topic'])
            facet=self.state['facet']
            if facet<4:
                self.state['facet']+=1
                return self._result('speak',group['turns'][facet]['text'],decision=self.state['holiday']+'.'+group['topic']+'.'+str(facet+1))
        if base.decision=='compound':return self.fallback('clarify')
        if re.match(r'^(?:what|who|when|why|how|can|does|is|are)\b',n):self.state.update(topic='unknown',pending_choice=None,last_story=None,facet=0)
        return self.fallback('knowledge' if n else 'unclear')
