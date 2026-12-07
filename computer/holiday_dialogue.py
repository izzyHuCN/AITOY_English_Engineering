"""Small offline holiday/story state; explicit controls and bounded follow-ups."""
from pathlib import Path
from collections import deque
import difflib,json,random,re,time,hashlib,copy
import acoustic_intent
from router import Router,normalize
from content_preflight import sentence_segments
from holiday_cards import validate_card,ABI_BY_PROFILE
from holiday_expansion import HolidayExpansion
from media_names import MediaNames,YES as MEDIA_YES,NO as MEDIA_NO,CHOICE_REPLIES,catalog_number,catalog_number_repair,catalog_number_repair_candidates
FALLBACKS={
 'unclear':['I did not understand that. Please try one short question.','Please say that another way. One short question can help.','I am not sure what you mean. Could you try again?'],
 'knowledge':['I do not know that yet. We can try a holiday question.','That is outside my small library. You can choose a story instead.','I do not have that answer. We can talk about a holiday.'],
 'name':['Which story do you mean? Please choose one of these two.','I am not sure about that title. Which of these stories would you like?','That name is not clear to me. You can pick one of two stories.'],
 'clarify':['Please ask one thing at a time.','Could you choose one question first?','Let us take one question at a time.']}
HOLIDAY_LABELS={'christmas':{'meaning':'Christmas','tree':'Christmas trees','gifts':'Christmas gifts','santa':'Santa','kindness':'being kind at Christmas','music':'Christmas music','food':'Christmas food','activities':'Christmas activities','greeting':'a Christmas greeting','plans':'Christmas plans','weather':'Christmas weather','feelings':'looking forward to Christmas'},'halloween':{'meaning':'Halloween','costume':'Halloween costumes','pumpkin':'Halloween pumpkins','treats':'trick or treating','feelings':'feeling scared at Halloween','animals':'Halloween animals','activities':'Halloween activities','music':'Halloween music','greeting':'a Halloween greeting','ghosts':'Halloween stories about ghosts','food':'Halloween food'}}
_HOLIDAY_PHON={'christmas':('krstms','k','ms'),'halloween':('hllwn','h','n')}
_HOLIDAY_NOISE={'mean','means','about','exactly','please','again','then','now','just','really'}
_GOODNIGHT={'good night','goodnight','night night','good nite'}
def _squash_phon(key):
    return re.sub(r'(.)\1+',r'\1',key)
_PARTIAL_HOLIDAY={'christma':'christmas','christm':'christmas','hallow':'halloween','hallowe':'halloween','hallowee':'halloween','quessmans':'christmas'}
_PLAY_LEAD_RE=re.compile(r'^(?:las|clay|claye|clayee|clayeer|klay|pray|plays|playa|playaer|paly)\b')
_PLAY_WORDS={'play','plays','playa','playaer','paly','pray','clay','claye','clayee','clayeer','klay','pley','asplay','las'}
_RIDDLE_WORDS={'riddle','rido','riddo','reado','reader','reido','ridle','riddel','ritle','ridel','game','gaim','gme','ryo','rydo'}

def repair_leading_play(n):
    """Restore a damaged lead action only when a clear target follows."""
    match=_PLAY_LEAD_RE.match(n)
    if not match:return n
    rest=n[match.end():].lstrip()
    if not re.search(r'\b(?:music|songs?|tracks?|stor(?:y|ies)|riddle|game|christmas|halloween)\b',rest):return n
    return ('play '+rest).strip()

def looks_like_damaged_riddle_request(n):
    """Return True for the bounded riddle paraphrases seen in the live test.

    This only feeds the existing yes/no confirmation.  It never starts a game
    directly, and it rejects story/music/read requests plus the known
    'play again' negative.
    """
    if len(n.split())>7:return False
    if re.search(r'\b(?:story|stories|song|songs|music|track|tracks|read|tell|book)\b',n):return False
    words=re.findall(r"[a-z]+",n)
    if not words:return False
    play_like=any(w in _PLAY_WORDS for w in words)
    target_like=any(w in _RIDDLE_WORDS for w in words)
    compact=''.join(words)
    special=bool(re.search(r'(?:play|clay|pray|klay)[a-z]{0,4}(?:riddle|rido|iddo|ido|reado|reido|reader)',compact))
    return bool((play_like and target_like) or special)

def holiday_word_repair(n,allow_missing_final_s=False):
    """Repair one phonetically damaged holiday name for matching only; never rewrites ASR.

    Returns (holiday, repaired_utterance) or None. A literal holiday word is left to
    the exact trigger path. The scan covers the whole utterance, not only its tail:
    a story request can put the holiday name before the noun ("tell me a chrestmas
    story"). Requires >=4 consonant-skeleton characters so that
    'cross'/'crema'/'crime'/'mass' cannot be repaired into 'christmas'.

    allow_missing_final_s is used only when the caller has already established a
    story/holiday context; it admits the observed ASR damage 'creasm' (krsm) without
    opening ordinary short words such as 'cross' (krs, only 3 characters).
    """
    if re.search(r'\b(?:christmas|halloween)\b',n):return None
    tokens=n.split()
    for i,token in enumerate(tokens):
        holiday=_PARTIAL_HOLIDAY.get(token)
        if holiday:
            fixed=list(tokens);fixed[i]=holiday
            return holiday,' '.join(fixed)
    from media_names import _phon_key
    keep=[i for i,w in enumerate(tokens) if w not in _HOLIDAY_NOISE]
    best=None
    for start in range(len(keep)):
        for size in (1,2,3):
            indexes=keep[start:start+size]
            if len(indexes)<size:continue
            key=_squash_phon(''.join(_phon_key(tokens[i]) for i in indexes))
            probes=[key]
            if key.endswith('g'):probes.append(key[:-1])
            if allow_missing_final_s and len(key)>=4:probes.append(key+'s')
            for probe in probes:
                if len(probe)<4:continue
                for holiday,(target,starts,ends) in _HOLIDAY_PHON.items():
                    if not probe.startswith(starts) or not probe.endswith(ends):continue
                    ratio=difflib.SequenceMatcher(None,probe,target).ratio()
                    if ratio<.75:continue
                    if best is None or ratio>best[0]:
                        fixed=list(tokens);fixed[indexes[0]]=holiday
                        for i in indexes[1:]:fixed[i]=''
                        best=(ratio,holiday,' '.join(w for w in fixed if w))
    if best is None:return None
    return best[1],best[2]

def request_frame(n):
    """Unwrap only an explicit bounded request; never erase actor/negation."""
    core=re.sub(r'^please | please$','',n).strip();explicit=False
    m=re.fullmatch(r'(?:can|could|would) you (.+)',core)
    if m:core=m.group(1);explicit=True
    else:
        m=re.fullmatch(r'(?:can|could|may) i ((?:hear|read|listen to) .+)',core)
        if m:core=m.group(1);explicit=True
        else:
            m=re.fullmatch(r'i (?:would like|want) to ((?:hear|read|listen to|play|know) .+)',core)
            if m:core=m.group(1);explicit=True
            else:
                m=re.fullmatch(r'i (?:would like|want) you to ((?:tell|read|play) .+)',core)
                if m:core=m.group(1);explicit=True
    core=re.sub(r'^please | please$','',core).strip()
    return core,explicit

_SOCIAL_REPLIES={
 'hello':'Hello! I am happy to talk with you. What would you like to do?',
 'hi':'Hi! I am happy to talk with you. What would you like to do?',
 'hey':'Hey! I am happy to talk with you. What would you like to do?',
 'hello buddy':'Hello! I am happy to talk with you. What would you like to do?',
 'hi buddy':'Hi! I am happy to talk with you. What would you like to do?',
 'hey buddy':'Hey! I am happy to talk with you. What would you like to do?',
 'good morning':'Good morning! What would you like to do?',
 'good afternoon':'Good afternoon! What would you like to do?',
 'good evening':'Good evening! What would you like to do?',
 'how are you':'I am happy you are here. How are you feeling?',
 'how are you doing':'I am happy you are here. How are you feeling?',
 'what is your name':'I am Buddy. I like stories and holiday questions.',
 'who are you':'I am Buddy. I like stories and holiday questions.',
 'nice to meet you':'Nice to meet you too!',
 'it is nice to meet you':'Nice to meet you too!',
 'i love you':'I like being your toy friend. What would you like to do?',
 'i like you':'I like you too! What would you like to do?',
 'do you love me':'I am a toy friend, and I like talking with you.',
 'can you sing':'I cannot sing, but I can play a song. You can ask for a song.',
 'tell me a joke':'I do not know a joke yet. I can tell you a story instead.',
 'how old are you':'I am a toy friend, so I do not have an age like you.',
 'where are you from':'I live in this toy with you. I like stories and holiday questions.',
 'are you a robot':'I am a toy friend. I like to talk, read stories, and play songs.',
 'are you real':'I am a toy friend you can talk to. I like stories and songs.',
 'what is your favorite color':'I like bright colors. What is your favorite color?',
 'do you like music':'I like music. You can ask for a song.',
 'i am tired':'Maybe it is time to rest. You can ask for a quiet story.',
 'i am bored':'Would you like a story or a song?',
 'i dont know':'That is okay. We can find something fun to do.'}

_GREETING_VARIANTS=re.compile(r'(?:hel+o+|hallo|hulo|hullo|hellow|kalo|hiya|heya|ello|allo|howdy)(?: buddy)?')

def social_reply(n):
    """A small, exact social turn; never invents an answer or executes a request.

    The ASR mishears a lone greeting as helo/hallo/hulo/kalo.  Repair only that
    closed set, and only as a whole utterance, so a damaged command cannot turn
    into a greeting and the greeting cannot swallow a request.
    """
    reply=_SOCIAL_REPLIES.get(n)
    if reply:return reply
    if _GREETING_VARIANTS.fullmatch(n):return _SOCIAL_REPLIES['hello']
    return None

def uncertain_asr_story_request(n):
    """Offer a confirmation for a bounded, damaged request; never rewrite ASR.
    This is a UI repair path, not evidence of better acoustic recognition.
    No fuzzy title selection or automatic story playback is performed here.
    """
    n=re.sub(r'^(?:hello|hi|hey)(?: buddy)? ','',n)
    core,_=request_frame(n)
    if not re.fullmatch(r'(?:tell|read|tam) me (?:a |the |another )?(?:[a-z]+ )?[a-z]+',core):return False
    last=core.split()[-1]
    return any(difflib.SequenceMatcher(None,last,target).ratio()>=.65 for target in ('story','stories'))

class StreamedStorySegments:
    """One bounded JSONL record at a time; index/hash metadata stays small."""
    is_streaming_story=True
    def __init__(self,path,document):
        self.path=path;self.offsets=document['segment_offsets'];self.hashes=document['segment_record_sha256']
        if not isinstance(self.offsets,list) or not self.offsets or len(self.offsets)!=len(self.hashes) or len(self.offsets)>100000:raise RuntimeError('Invalid story segment index')
        if any(type(x) is not int or x<0 for x in self.offsets) or self.offsets[0]!=0 or any(a>=b for a,b in zip(self.offsets,self.offsets[1:])):raise RuntimeError('Invalid story record offsets')
    def __len__(self):return len(self.offsets)
    def __iter__(self):
        with self.path.open('rb') as source:
            for number,(offset,digest) in enumerate(zip(self.offsets,self.hashes)):
                source.seek(offset);line=source.readline(16385)
                if not line.endswith(b'\n') or len(line)>16384 or hashlib.sha256(line).hexdigest()!=digest:raise RuntimeError('Story stream record SHA/size mismatch')
                row=json.loads(line)
                if row.get('number')!=number:raise RuntimeError('Story stream order mismatch')
                yield row
class HolidayDialogue:
    def __init__(self,card_root=None,rng=None,holiday='both'):
        self.root=Path(card_root) if card_root else Path(__file__).resolve().parent/'tf-card'
        available=[h for h in ('christmas','halloween') if (self.root/h/'manifest.json').is_file()]
        if not available:raise RuntimeError('Selected holiday card is missing or unknown')
        if holiday=='both':
            selected=None
        elif holiday in available:
            selected=holiday
        else:
            raise RuntimeError('Selected holiday card is missing or unknown')
        self.requested_holiday=holiday
        self.active_card=selected or ('christmas' if 'christmas' in available else available[0])
        header=self.root/self.active_card/'manifest.json'
        self.engine_profile=json.loads(header.read_text(encoding='utf8')).get('engine_profile','legacy')
        if self.engine_profile not in ABI_BY_PROFILE:raise RuntimeError('Unknown card engine profile')
        self.cards={h:validate_card(self.root,h,engine_abi=ABI_BY_PROFILE[self.engine_profile]) for h in available}
        self.catalog=json.loads((self.root/'common/catalog.json').read_text())['stories']
        self.media_order={'story':[item['story_id'] for item in self.catalog],'music':[]}
        for item in self.catalog:item['aliases']=list(dict.fromkeys(normalize(a) for a in item['aliases'] if normalize(a)))
        self.groups={h:json.loads((self.root/h/'dialogue.json').read_text())['groups'] for h in self.cards}
        self.expansions={}
        for h in self.cards:
            expansion_path=self.root/'common/holiday_expansion'/(h+'.json')
            if expansion_path.is_file():self.expansions[h]=HolidayExpansion(expansion_path)
        self.prepared_speech={}
        prepared=self.root/'common/system/compiled_responses.json'
        if self.engine_profile=='compiled_e12_v1':
            if not prepared.is_file():raise RuntimeError('Compiled card response metadata missing')
            self.prepared_speech=json.loads(prepared.read_text(encoding='utf8'))['utterances']
        self.media_names=None
        names=self.root/'common/system/media_names.json'
        if self.engine_profile=='compiled_e12_v1' and names.is_file():
            if names.stat().st_size>524288:raise RuntimeError('Media names exceed bounded metadata budget')
            if any('common/system/media_names.json' not in card['files'] for card in self.cards.values()):raise RuntimeError('Media names are not in the validated card manifest')
            music=json.loads((self.root/'common/music/SCORES_AND_SOURCES.json').read_text(encoding='utf8'))
            self.media_order['music']=[item['music_id'] for item in music]
            self.media_names=MediaNames(json.loads(names.read_text(encoding='utf8')),{x['story_id'] for x in self.catalog},{x['music_id'] for x in music})
        self.common=Router(self.root/'common/qa');self.rng=rng or random.Random();self.recent=deque(maxlen=2);self.used=set();self.fallback_recent={k:deque(maxlen=2) for k in FALLBACKS};self.clear()
    def clear(self):
        self.state={'holiday':None,'topic':None,'facet':0,'pending_choice':None,'last_story':None};self.turns=0;self.last_time=None;self.pending_holiday_intent=None;self.pending_story_id=None;self.pending_media=None;self.pending_expansion_qa=None;self.pending_expansion_game=None;self.context_retry_deadline=None
        for expansion in getattr(self,'expansions',{}).values():expansion.clear()
    def _clear_expansions(self):
        for expansion in getattr(self,'expansions',{}).values():expansion.clear()
    def _expansion_started(self,holiday,text,repaired=None,topic_only=False):
        """Start a scenario/QA from one pack, or advance the active script.

        A cross-holiday topic is checked before the active scenario's next
        answer.  That is what lets "The Halloween sounds scare me" leave a
        Christmas riddle instead of being scored as a wrong riddle guess.
        """
        expansion=self.expansions[holiday]
        if isinstance(repaired,tuple):
            repaired=repaired[1] if len(repaired)>1 else None
        sid=expansion.match_scenario(text,repaired)
        if sid:
            self._clear_expansions()
            reply=expansion.start_scenario(sid)
            if reply:
                self.pending_holiday_intent=None;self.pending_story_id=None;self.pending_media=None
                self.pending_expansion_qa=None;self.pending_expansion_game=None
                self.state.update(holiday=holiday,topic='expansion',facet=0,pending_choice=None,last_story=None)
                return self._result('speak',reply,decision=expansion.last_decision)
        qa_id=expansion.match_qa(text)
        if qa_id:
            self._clear_expansions()
            reply=expansion.start_qa(qa_id)
            if reply:
                self.pending_holiday_intent=None;self.pending_story_id=None;self.pending_media=None
                self.pending_expansion_qa=None;self.pending_expansion_game=None
                self.state.update(holiday=holiday,topic='expansion',facet=0,pending_choice=None,last_story=None)
                return self._result('speak',reply,decision=expansion.last_decision)
        if topic_only:
            return None
        reply=expansion.route(text)
        if reply:
            self.pending_holiday_intent=None;self.pending_story_id=None;self.pending_media=None
            self.pending_expansion_qa=None;self.pending_expansion_game=None
            self.state.update(holiday=holiday,topic='expansion',facet=0,pending_choice=None,last_story=None)
            return self._result('speak',reply,decision=expansion.last_decision)
        return None

    def _expansion_topic(self,text,n,repaired=None):
        """Cross-pack scenario/QA topics only; no games and no follow-up advance."""
        if not self.expansions:
            return None
        order=[]
        explicit=next((h for h in self.expansions if re.search(r'\b'+h+r'\b',n)),None)
        current=self.state.get('holiday') if self.state.get('holiday') in self.expansions else None
        for holiday in (explicit,current,self.active_card,'christmas','halloween'):
            if holiday in self.expansions and holiday not in order:
                order.append(holiday)
        for holiday in order:
            result=self._expansion_started(holiday,text,repaired,topic_only=True)
            if result is not None:
                return result
        return None

    def _expansion_reply(self,text,n,core,story_request,repaired=None):
        """Route the reviewed scenario/game/QA pack before the legacy groups.

        The pack is optional: cards without it keep the original four-turn
        behaviour.  A scripted scenario may only advance while it is active;
        a new explicit story or music request always leaves the scenario.
        """
        if not self.expansions:return None
        active=next((h for h,e in self.expansions.items() if e.active),None)
        if active:
            if story_request or (re.search(r'\b(?:play|start)\b',n) and re.search(r'\b(?:music|song|songs|track|tracks)\b',n)):
                self._clear_expansions();return None
            # A clear topic from either holiday outranks the current scripted
            # answer.  This is a single-window conversation, not two apps.
            for holiday in self.expansions:
                if holiday==active:
                    continue
                result=self._expansion_started(holiday,text,repaired,topic_only=True)
                if result is not None:
                    return result
            result=self._expansion_started(active,text,repaired,topic_only=True)
            if result is not None:
                return result
            expansion=self.expansions[active]
            reply=expansion.route(text)
            if reply:
                self.pending_holiday_intent=None;self.pending_story_id=None;self.pending_media=None
                self.pending_expansion_qa=None;self.pending_expansion_game=None
                self.state.update(holiday=active,topic='expansion',facet=0,pending_choice=None,last_story=None)
                return self._result('speak',reply,decision=expansion.last_decision)
            # The expanded flow has ended, or a QA answer was already delivered.
            # Release the state so the ordinary router can answer the next turn.
            self._clear_expansions()
            self.state.update(holiday=None,topic=None,facet=0,pending_choice=None,last_story=None)
            return None
        explicit=next((h for h in self.expansions if re.search(r'\b'+h+r'\b',n)),None)
        current=self.state.get('holiday') if self.state.get('holiday') in self.expansions else None
        candidates=[]
        for holiday in (explicit,current,self.active_card,'christmas','halloween'):
            if holiday in self.expansions and holiday not in candidates:
                candidates.append(holiday)
        # Scenario openings and exact QA questions are unambiguous even
        # without the holiday word, so try both packs before a generic game.
        for holiday in candidates:
            result=self._expansion_started(holiday,text,repaired,topic_only=True)
            if result is not None:
                return result
        for holiday in candidates:
            expansion=self.expansions[holiday]
            reply=expansion.route(text)
            if reply:
                self.pending_holiday_intent=None;self.pending_story_id=None;self.pending_media=None
                self.pending_expansion_qa=None;self.pending_expansion_game=None
                self.state.update(holiday=holiday,topic='expansion',facet=0,pending_choice=None,last_story=None)
                return self._result('speak',reply,decision=expansion.last_decision)
        return None
    def _speech_segments(self,text):
        prepared=self.prepared_speech.get(text)
        return [dict(s) for s in prepared] if prepared is not None else sentence_segments(text) if text else []
    def _result(self,action,text='',**extra):
        segments=extra.pop('segments',None)
        return {'action':action,'text':text,'segments':self._speech_segments(text) if segments is None else segments,'state':dict(self.state),**extra}
    def acoustic_answer(self,engine,text):
        """Bounded second opinion for a damaged ordinary question.

        This never runs while a yes/no clarification is pending.  It only
        answers from the existing QA library; it cannot start a story or song.
        """
        if self.state.get('topic') in ('story_confirm','holiday_confirm') or self.pending_media or self.pending_story_id or self.pending_holiday_intent:return None
        rescued=acoustic_intent.answer_from_acoustics(engine,self.common,text)
        if not rescued:return None
        decision,evidence=rescued
        self.state.update(topic='common',facet=0,pending_choice=None,last_story=None)
        return self._result('speak',decision.text,decision=decision.answer_id,acoustic_intent_rescue=evidence)
    def fallback(self,kind):
        choices=[x for x in FALLBACKS[kind] if x not in self.fallback_recent[kind]]
        text=self.rng.choice(choices);self.fallback_recent[kind].append(text)
        return self._result('speak',text,decision='fallback.'+kind)
    def _holiday_start(self,holiday,group,facet=1):
        if not 1<=facet<=len(group['turns']):raise RuntimeError('Holiday facet outside registered topic')
        self._clear_expansions()
        self.pending_holiday_intent=None;self.pending_story_id=None;self.pending_media=None;self.state.update(holiday=holiday,topic=group['topic'],facet=facet,pending_choice=None,last_story=None);self.turns=1
        return self._result('speak',group['turns'][facet-1]['text'],decision=holiday+'.'+group['topic']+'.'+str(facet))
    def _story(self,item,explicit=False):
        self._clear_expansions()
        self.pending_story_id=None;self.pending_media=None
        self.state.update(holiday=item['holiday'] if item['holiday'] in self.cards else None,topic='story',last_story=item['story_id'],pending_choice=None,facet=0)
        self.recent.append(item['story_id']);self.used.add(item['story_id'])
        listed={name for m in self.cards.values() for name in m['files']}
        def card_file(relative):
            path=(self.root/relative).resolve()
            if relative not in listed or not path.is_relative_to(self.root.resolve()):raise RuntimeError('Story reference not inside validated card manifest')
            return path
        index=card_file(item['segments'])
        if index.stat().st_size>1048576 and self.engine_profile=='compiled_e12_v1':raise RuntimeError('Compiled story index exceeds bounded metadata budget')
        document=json.loads(index.read_text(encoding='utf8'))
        if document.get('segments_format')=='jsonl-v1':
            if self.engine_profile!='compiled_e12_v1':raise RuntimeError('Streamed phoneme story requires compiled profile')
            segments=StreamedStorySegments(card_file(document['segments_file']),document)
        else:segments=document['segments']
        return {'action':'story','text':item['title'],'story_id':item['story_id'],'segments':segments,'state':dict(self.state),'source':item['text'],'explicit_title':explicit}
    def _media_play(self,item,confirmed=False):
        self._clear_expansions()
        self.pending_media=None;self.pending_holiday_intent=None;self.pending_story_id=None
        if item['kind']=='story':
            result=self._story(next(x for x in self.catalog if x['story_id']==item['id']),True)
            result.update(media_call_name=item['call_name'],decision='media.confirmed' if confirmed else 'media.exact')
            return result
        self.state.update(holiday=None,topic='music',facet=0,pending_choice=None,last_story=None)
        return self._result('music',segments=[],music_id=item['id'],media_call_name=item['call_name'],decision='media.confirmed' if confirmed else 'media.exact')
    def _media_question(self,selection,original,catalog_number=None,catalog_numbers=None,intro=None):
        rows=selection['entries'];self.pending_media=[(e['kind'],e['id']) for e in rows]
        self.pending_holiday_intent=None;self.pending_story_id=None;self.state.update(holiday=None,topic='media_confirm',facet=0,pending_choice=None,last_story=None)
        if len(rows)==1:
            phrases=['Did you mean this song?' if rows[0]['kind']=='music' else 'Did you mean this story?',rows[0]['call_name']+'.','Please say yes or no.']
            if catalog_number is not None:
                from hotword_spot import number_word
                noun = 'Story' if rows[0]['kind']=='story' else 'Track'
                phrases.insert(1, f'{noun} number {number_word(catalog_number)}.')
            if intro:phrases.insert(0,intro)
        else:
            phrases=['Which one do you mean?']
            if catalog_numbers and len(catalog_numbers)==len(rows):
                from hotword_spot import number_word
                for index,(row,number) in enumerate(zip(rows,catalog_numbers)):
                    phrases += ['First choice.' if index==0 else 'Second choice.',
                                f"{'Story' if row['kind']=='story' else 'Track'} number {number_word(number)}.",
                                row['call_name']+'.']
            else:
                phrases += ['First choice.',rows[0]['call_name']+'.','Second choice.',rows[1]['call_name']+'.']
            phrases.append('Please say first or second.')
        segments=[s for phrase in phrases for s in self._speech_segments(phrase)]
        return self._result('speak',' '.join(phrases),segments=segments,decision='media.name_confirmation',requires_confirmation=True,original_transcript=original,proposed_media=[{'kind':e['kind'],'id':e['id'],'call_name':e['call_name']} for e in rows])
    def ask_media(self,item,original):
        """Ask about exactly one media item; used by the acoustic rescue path."""
        return self._media_question({'entries':[item]},original)
    def _random_story(self,holiday=None):
        if self.engine_profile=='compiled_e12_v1':eligible=[x for x in self.catalog if not holiday or holiday in x.get('holiday_tags',[])]
        else:eligible=[x for x in self.catalog if (x['holiday']==holiday if holiday else x['holiday'] in ('general',self.active_card))]
        if not eligible:
            if holiday and any(x['holiday']=='general' for x in self.catalog):
                self.state.update(holiday=None,topic='story_confirm',pending_choice=None,last_story=None,facet=0)
                return self._result('speak',f'I have no {holiday.capitalize()} story on this card. Would you like another story?',decision='stories.holiday_missing_offer_common')
            return self._result('speak','There are no stories in this group on this card.',decision='stories.group_empty')
        pool=[x for x in eligible if x['story_id'] not in self.recent and x['story_id'] not in self.used]
        if not pool:
            if self.engine_profile=='compiled_e12_v1' and holiday and any(x['story_id'] not in self.used and x['story_id'] not in self.recent for x in self.catalog):
                self.state.update(holiday=None,topic='story_confirm',pending_choice=None,last_story=None,facet=0)
                return self._result('speak','You have heard the stories in that group. Would you like a different story?',decision='stories.group_exhausted_offer_common')
            return self._result('speak','You have heard the other stories in this group. You can ask for a title to hear it again.',decision='stories.exhausted')
        result=self._story(self.rng.choice(pool))
        if self.engine_profile=='compiled_e12_v1' and holiday:self.state['holiday']=holiday;result['state']=dict(self.state)
        return result
    def retry_context_active(self,now=None):
        now=time.monotonic() if now is None else now
        return self.context_retry_deadline is not None and now<=self.context_retry_deadline
    def route(self,text,now=None,input_mode='typed'):
        if input_mode not in ('typed','asr_final'):raise ValueError('Unknown story input mode')
        now=time.monotonic() if now is None else now
        snapshot={name:copy.deepcopy(getattr(self,name)) for name in ('state','turns','last_time','pending_holiday_intent','pending_story_id','pending_media')}
        result=self._route(text,now=now,input_mode=input_mode)
        failed=result.get('decision') in ('fallback.unclear','fallback.knowledge','media.name_unknown','media.number_out_of_range')
        previous=snapshot['state'];recent=snapshot['last_time'] is not None and now-snapshot['last_time']<=120 and snapshot['turns']<4
        confirmed_topic=previous.get('holiday') in self.groups and any(g['topic']==previous.get('topic') for g in self.groups[previous['holiday']])
        # A short damaged answer may retain a pending clarification. A fresh
        # complete question/actor still cancels it, even if outside our library.
        normalized=normalize(text)
        short_retry=len(normalized.split())<=3 and not re.match(
            r'^(?:what|who|when|where|why|how|does|do|is|are|can|could|would|will|i|my|he|she|we|they|play|read|tell|hear|listen|song|track|story|music|bgm)\b',
            normalized
        )
        pending=bool(snapshot['pending_media'] or snapshot['pending_holiday_intent'] or snapshot['pending_story_id'] or previous.get('pending_choice') or previous.get('topic') in ('story_confirm','holiday_confirm'))
        if input_mode=='asr_final' and failed and recent and (confirmed_topic or pending and short_retry and result.get('decision')=='fallback.unclear'):
            for name,value in snapshot.items():setattr(self,name,value)
            self.context_retry_deadline=min(now+60,snapshot['last_time']+120)
            result.update(state=dict(self.state),context_preserved=True,failed_ASR_turn_consumed=False,
                          retry_context_seconds=self.context_retry_deadline-now)
        else:self.context_retry_deadline=None
        return result
    def _route(self,text,now=None,input_mode='typed'):
        if input_mode not in ('typed','asr_final'):raise ValueError('Unknown story input mode')
        now=time.monotonic() if now is None else now
        completed=self.state['holiday'] if self.engine_profile=='compiled_e12_v1' and self.last_time is not None and now-self.last_time<=120 and self.turns>=4 and self.state['facet']>=4 and self.state['topic'] not in ('story','story_choice','common') else None
        expanded=any(e.active for e in getattr(self,'expansions',{}).values())
        n=normalize(text)
        if input_mode=='asr_final':n=repair_leading_play(n)
        pending_confirmation=bool(getattr(self,'pending_expansion_qa',None) or getattr(self,'pending_expansion_game',None)) and n in (MEDIA_YES|MEDIA_NO)
        if self.last_time is not None and (now-self.last_time>120 or (self.turns>=4 and not expanded and not pending_confirmation)):self.clear()
        self.last_time=now;self.turns+=1
        request_text=re.sub(r'^(?:hello|hi|hey)(?: buddy)? (?=(?:(?:can|could|would) you |tell |read |play |listen ))','',n)
        core,explicit_request=request_frame(request_text)
        repaired_hint=holiday_word_repair(n)
        base=self.common.route(text)
        if self.pending_expansion_qa and n in MEDIA_YES:
            holiday,qid=self.pending_expansion_qa
            self.pending_expansion_qa=None
            if holiday in self.expansions:
                self._clear_expansions()
                reply=self.expansions[holiday].start_qa(qid)
                if reply:
                    self.state.update(holiday=holiday,topic='expansion',facet=0,pending_choice=None,last_story=None)
                    return self._result('speak',reply,decision=self.expansions[holiday].last_decision,intent_confirmed=True)
        if self.pending_expansion_qa and n in MEDIA_NO:
            self.pending_expansion_qa=None
            self.clear()
            return self._result('speak','All right. What would you like to ask?',decision='holiday.confirm_declined')
        if self.pending_expansion_game and n in MEDIA_YES:
            holiday=self.pending_expansion_game
            self.pending_expansion_game=None
            if holiday=='both':
                holiday=self.state.get('holiday') if self.state.get('holiday') in self.expansions else self.active_card
            if holiday in self.expansions:
                self._clear_expansions()
                gid=self.expansions[holiday].next_game()
                reply=self.expansions[holiday].start_game(gid) if gid else None
                if reply:
                    self.state.update(holiday=holiday,topic='expansion',facet=0,pending_choice=None,last_story=None)
                    return self._result('speak',reply,decision=self.expansions[holiday].last_decision,intent_confirmed=True)
        if self.pending_expansion_game and n in MEDIA_NO:
            self.pending_expansion_game=None
            return self._result('speak','All right. We can do something else.',decision='expansion.game_declined')
        # A new request cancels an unanswered riddle/QA yes-no prompt.  Without
        # this, the next unrelated 'yes' would start the old game instead of
        # confirming the current media question.
        if n not in MEDIA_YES and n not in MEDIA_NO:
            self.pending_expansion_qa=None
            self.pending_expansion_game=None
        if n in ('what can you do','what can i ask you','what do you do','how can you help','can you help me'):
            return self._result('speak','You can ask for a story, a song, or a holiday question. Press the talk button and say what you want.',decision='social.capabilities')
        if base.answer_id=='identity.thanks' and not explicit_request:
            # A QA answer has already been delivered; an immediate thank-you
            # closes it instead of leaving the pack armed for the next turn.
            if self.expansions and any(e.active for e in self.expansions.values()):
                self._clear_expansions();self.state.update(holiday=None,topic=None,facet=0,pending_choice=None,last_story=None)
            return self._result('speak',base.text,decision=base.answer_id)
        if base.action in ('stop','sleep'):
            self.clear()
            result=self._result('stop' if base.action=='stop' else 'goodbye',decision=base.answer_id)
            if base.action=='sleep' and n in _GOODNIGHT:result['goodnight']=True
            return result
        selection=self.media_names.lookup(n,core,allow_bare_fuzzy=input_mode=='asr_final') if self.media_names else None
        # A whole registered name may itself contain 'no', 'or' or 'stop'.
        # No other words are removed to override the normal boundary guards.
        if selection and selection['status']=='exact':return self._media_play(selection['entries'][0])
        if self.media_names and self.pending_media and n in MEDIA_NO:
            self.clear();return self._result('speak','All right. Please say the English name again.',decision='media.confirm_declined')
        spans=[(x,m.start(),m.end()) for x in self.catalog for a in x['aliases'] for m in re.finditer(r'\b'+re.escape(a)+r'\b',n)]
        spans=[(x,a,b) for x,a,b in spans if not any(y['story_id']!=x['story_id'] and c<=a and b<=d and d-c>b-a for y,c,d in spans)]
        named=[x for x in self.catalog if any(y['story_id']==x['story_id'] for y,_,_ in spans)]
        direct_title=any(n==a for x in named for a in x['aliases'])
        story_request=bool(re.search(r'\b(story|stories|read|tell|hear|play)\b',n)) or direct_title
        # Quoting a known title in a direct request differs from reporting a
        # quoted command. No substring command/negation is executed here.
        title_body=re.sub(r'^(?:(?:read|play)(?: me)?|tell me|hear|listen to) ','',core)
        quoted_title=base.decision=='quoted_or_hypothetical' and len(named)==1 and title_body in named[0]['aliases'] and title_body!=core
        if quoted_title and not re.search(r"\b(not|don't|wish|said|says|pretend|imagine)\b",n):return self._story(named[0],True)
        if base.action in ('stop','sleep'):
            self.clear()
            result=self._result('stop' if base.action=='stop' else 'goodbye',decision=base.answer_id)
            if base.action=='sleep' and n in _GOODNIGHT:result['goodnight']=True
            return result
        if self.engine_profile=='compiled_e12_v1' and base.decision not in ('quoted_or_hypothetical','negation','future_plan','recipient','support_recipient'):
            for h,groups in self.groups.items():
                greeting=next((g for g in groups if g['topic']=='greeting' and n in [normalize(q) for q in g['triggers']]),None)
                if greeting is not None:return self._holiday_start(h,greeting)
        if self.state['topic']=='holiday_confirm' and n in ('no','no thanks','no thank you','not now'):
            self.clear();return self._result('speak','All right. What would you like to ask?',decision='holiday.confirm_declined')
        if self.state['topic']=='story_confirm' and n in ('no','no thanks','no thank you','not now'):
            self.clear();return self._result('speak','All right. You can ask for a story later.',decision='stories.confirm_declined')
        # While a scenario/game/QA step is active, its authored "no"/"yes"/hint
        # turn must be seen before the generic negation guard.  Explicit stop,
        # sleep and social turns were already handled above.
        if self.expansions and any(e.active for e in self.expansions.values()) and social_reply(n) is None:
            expansion=self._expansion_reply(text,n,core,story_request,repaired_hint)
            if expansion is not None:return expansion
        if base.decision in ('quoted_or_hypothetical','negation','wish','future_plan','recipient','support_recipient','feeling_negated') and not (base.decision=='wish' and explicit_request):
            self.clear();return self._result('speak',base.text,decision=base.answer_id)
        social=social_reply(n)
        # Exact curated social turns outrank a generic QA entry.  The QA
        # expansion deliberately adds variants, not replacements for these
        # pinned child-facing replies.
        if social:return self._result('speak',social,decision='social.greeting')
        damaged_holiday_question=re.fullmatch(r'(?:w|wat|wot|wha|what|wht) (christmas|halloween)',n)
        if damaged_holiday_question:
            holiday=damaged_holiday_question.group(1)
            group=next((g for g in self.groups.get(holiday,[]) if g['topic']=='meaning'),None)
            if group is not None:
                result=self._holiday_start(holiday,group)
                result.update(holiday_word_repaired=True,original_transcript=text)
                return result
        missing_holiday=next((h for h in ['christmas','halloween'] if h not in self.cards and re.search(r'\b'+h+r'\b',n)),None)
        if missing_holiday:return self._result('speak','That holiday pack is not on this card.',decision='card.holiday_missing')
        # A child's authored feeling sentence or a clear holiday question is a
        # topic change, even when the ASR damaged the holiday word.  Try both
        # packs before a damaged word falls through to a generic meaning answer.
        topic=self._expansion_topic(text,n,repaired_hint)
        if topic is not None:return topic
        # A new explicit topic always outranks a previous clarification/follow-up.
        damaged_story_context=bool(re.search(r'\b(story|stories|read|tell|hear|listen)\b',n))
        repaired=holiday_word_repair(n,allow_missing_final_s=damaged_story_context)
        for holiday,groups in self.groups.items():
            match_texts=(n,core)+((repaired[1],) if repaired and repaired[0]==holiday else ())
            for group in groups:
                if any(x in [normalize(q) for q in group['triggers']] for x in match_texts) or group['topic']=='meaning' and n in (holiday,'what about '+holiday,'now '+holiday):
                    facet=next((i for q,i in group.get('trigger_turns',{}).items() if normalize(q) in match_texts),1)
                    result=self._holiday_start(holiday,group,facet)
                    if repaired and repaired[0]==holiday:result['holiday_word_repaired']=True
                    return result
        # A damaged holiday word that no trigger spells out still names the holiday
        # when the utterance is a question about it; music/story/timing words keep
        # the normal path (a song title or a later-time request is not a topic).
        if repaired:
            holiday,fixed=repaired
            if holiday not in self.groups:
                return self._result('speak','That holiday pack is not on this card.',decision='card.holiday_missing')
            if not re.search(r'\b(?:play|read|track|song|stories|story|music|bgm|stop|pause|later|tomorrow)\b',fixed):
                meaning=next((g for g in self.groups[holiday] if g['topic']=='meaning'),None)
                if meaning is not None:
                    facet=3 if re.search(r'\bwhy\b',fixed) else 1
                    result=self._holiday_start(holiday,meaning,facet)
                    result['holiday_word_repaired']=True
                    return result
        # A damaged number head or 'to/too' for 'two' may only ask; it never
        # starts playback. This is the one-spelling repair for ASR output.
        repaired_numbers=catalog_number_repair_candidates(core) if self.media_names else []
        if repaired_numbers:
            rows=[];numbers=[]
            for kind,number in repaired_numbers:
                entries=self.media_order[kind]
                if not 1<=number<=len(entries):break
                rows.append(self.media_names.by_id[(kind,entries[number-1])]);numbers.append(number)
            if len(rows)==len(repaired_numbers) and len(rows)==1:
                result=self._media_question({'entries':rows},text,catalog_number=numbers[0])
                result.update(decision='media.number_confirmation',number_repaired=True,catalog_number=numbers[0])
                return result
            if len(rows)==len(repaired_numbers) and len(rows)>1:
                result=self._media_question({'entries':rows},text,catalog_numbers=numbers)
                result.update(decision='media.number_confirmation',number_repaired=True,catalog_numbers=numbers)
                return result
            self.clear();return self._result('speak','All right. Please say the English name again.',decision='media.number_out_of_range',original_transcript=text)
        # A media noun and exact ordinal refer to the visible catalog order.
        # Candidate questions use 'first choice' so these two intents differ.
        numbered=catalog_number(core) if self.media_names else None
        if numbered is not None:
            kind,number=numbered
            entries=self.media_order[kind]
            if 1<=number<=len(entries):
                result=self._media_play(self.media_names.by_id[(kind,entries[number-1])]);result.update(decision='media.catalog_number',catalog_number=number,original_transcript=text);return result
            # The live 014 test asked for track 150; ASR returned 151.  When the
            # requested number is exactly one past the catalog end, offer the
            # last item as a confirmation instead of a dead end.  Nothing plays
            # without an explicit yes.
            if number==len(entries)+1 and entries:
                from hotword_spot import number_word
                noun='Story' if kind=='story' else 'Track'
                row=self.media_names.by_id[(kind,entries[-1])]
                result=self._media_question({'entries':[row]},text,catalog_number=len(entries),intro=f'There is no {noun.lower()} {number_word(number)}.')
                result.update(decision='media.number_confirmation',number_near_max=True,catalog_number=len(entries))
                return result
            self.clear();return self._result('speak','All right. Please say the English name again.',decision='media.number_out_of_range',original_transcript=text)
        choice=CHOICE_REPLIES.get(core)
        if self.media_names and self.pending_media and choice is not None and choice<len(self.pending_media):
            return self._media_play(self.media_names.by_id[self.pending_media[choice]],confirmed=True)
        if self.state['pending_choice'] and choice is not None and choice<len(self.state['pending_choice']):
            sid=self.state['pending_choice'][choice];return self._story(next(x for x in self.catalog if x['story_id']==sid),True)
        if selection:
            if selection['status'] in ('confirm','choice'):return self._media_question(selection,text)
            if selection['status']=='compound':return self.fallback('clarify')
            if selection['status']=='unknown_music':
                self.clear();return self._result('speak','I did not find that song. Please say the English song name.',decision='music.name_unknown')
        if self.media_names and self.pending_media:
            selected=None
            if len(self.pending_media)==1 and n in MEDIA_YES:selected=self.pending_media[0]
            elif len(self.pending_media)>1 and core in CHOICE_REPLIES:selected=self.pending_media[CHOICE_REPLIES[core]]
            if selected:return self._media_play(self.media_names.by_id[selected],confirmed=True)
            # A fresh utterance must not leave an old song armed behind a new
            # question; only an immediate bounded reply confirms this choice.
            self.pending_media=None;self.state.update(holiday=None,topic=None,facet=0,pending_choice=None,last_story=None)
        if self.state['topic']=='holiday_confirm' and self.pending_holiday_intent and n in ('yes','yes please','yeah','okay','ok','sure','correct'):
            h,topic=self.pending_holiday_intent;g=next(g for g in self.groups[h] if g['topic']==topic)
            result=self._holiday_start(h,g);result['intent_confirmed']=True;return result
        if completed and n in ('yes','tell me more','what else','why','next','go on'):
            return self._result('speak','That is the end of this short topic. You can ask about another holiday idea.',decision='holiday.topic_complete')
        if self.state['topic']=='story_confirm' and n in ('yes','yes please','okay','ok','sure','please do'):
            if self.pending_story_id:return self._story(next(x for x in self.catalog if x['story_id']==self.pending_story_id),True)
            return self._random_story(self.state['holiday'])
        if self.engine_profile=='compiled_e12_v1' and self.state['holiday']:
            h=self.state['holiday'];topic=self.state['topic']
            context_requests={
             ('christmas','gifts'):{'what can i give':2,'what could i give':2,'can i make a gift':2},
             ('christmas','tree'):{'how can i decorate it':2,'how do i decorate it':2,'does it have to be perfect':4},
             ('christmas','santa'):{'where does he live':2,'is he real':3},
             ('christmas','food'):{'what will we eat':3,'what will i eat':3},
             ('christmas','music'):{'how do i stop the music':4},
             ('halloween','music'):{'how do i stop the music':4},
             ('halloween','costume'):{'do i need one':4,'can i make one':2},
             ('halloween','pumpkin'):{'how can i decorate it':2,'does it have to be scary':4},
             ('halloween','animals'):{'are bats birds':2}}
            if topic not in ('story','story_choice','common','holiday_confirm'):
                shortcut=re.sub(r'^the ','',core)
                target={'gifts':'gifts','presents':'gifts','food':'food','music':'music','songs':'music','costumes':'costume','pumpkins':'pumpkin','santa':'santa','trees':'tree'}.get(shortcut)
                g=next((g for g in self.groups[h] if g['topic']==target),None)
                if g is not None:return self._holiday_start(h,g)
            facet=context_requests.get((h,topic),{}).get(core)
            if facet:
                g=next(g for g in self.groups[h] if g['topic']==topic);return self._holiday_start(h,g,facet)
        explicit_holiday=next((h for h in self.groups if re.search(r'\b'+h+r'\b',n)),None)
        context_holiday=explicit_holiday or self.state['holiday']
        facet=None
        date_core=re.sub(r'^(?:tell me |let me know |know )','',core)
        if re.fullmatch(r'(?:(?:when is|what date is|what day is) (?:it|christmas|halloween)(?: on)?|when (?:it|christmas|halloween) is|when do (?:people|we|you) celebrate (?:it|christmas|halloween))',date_core):facet='date'
        elif n in ('what do people usually do','what do people do','how do people celebrate','what activities do people do'):facet='activities'
        elif n in ('does everyone celebrate it','does everybody celebrate it','does everyone celebrate','do all people celebrate it'):facet='inclusion'
        if facet and context_holiday and self.engine_profile=='compiled_e12_v1' and self.state['topic'] in ('story','story_choice') and not explicit_holiday:
            return self._result('speak','Do you mean the holiday or the story?',decision='holiday.story_reference_clarify')
        if facet and context_holiday:
            month='December 25' if context_holiday=='christmas' else 'October 31'
            response={'date':f'It is on {month}. Families can have different plans for the day.',
              'activities':'Some people share music or food or gifts.' if context_holiday=='christmas' else 'Some people wear costumes or decorate pumpkins.',
              'inclusion':'No, not everyone celebrates it. Different families have different traditions.'}[facet]
            self.state.update(holiday=context_holiday,topic='meaning',facet=min(4,int(self.state['facet'])+1),pending_choice=None,last_story=None)
            return self._result('speak',response,decision=context_holiday+'.'+facet)
        expansion=self._expansion_reply(text,n,core,story_request,repaired_hint)
        if expansion is not None:return expansion
        if input_mode=='asr_final' and re.search(r'\btwelve days?\b',n) and not re.search(r'\b(?:play|read|track|song|music|story|stop|later)\b',n):
            self._clear_expansions()
            self.pending_expansion_qa=('christmas','CH-Q12')
            return self._result('speak','Did you mean the twelve days of Christmas? Please say yes or no.',decision='holiday.narrow_confirm')
        if input_mode=='asr_final' and looks_like_damaged_riddle_request(n):
            self._clear_expansions()
            self.pending_expansion_game='both'
            return self._result('speak','Would you like to play a riddle? Please say yes or no.',decision='expansion.narrow_confirm')
        # Exact audited title aliases; no nearest-title auto execution.
        request=story_request
        story_text=repaired[1] if repaired else n
        story_core,_=request_frame(story_text)
        if request and repaired and input_mode=='asr_final' and damaged_story_context:
            holiday,fixed=repaired
            if holiday in self.groups:
                self.pending_story_id=None
                self.state.update(holiday=holiday,topic='story_confirm',facet=0,pending_choice=None,last_story=None)
                label=HOLIDAY_LABELS[holiday]['meaning']
                return self._result('speak',f'Did you mean a {label} story? Please say yes or no.',
                    decision='stories.asr_confirmation',original_transcript=text,proposed_holiday=holiday,
                    requires_confirmation=True)
        if request and len(named)==1:
            if self.engine_profile=='compiled_e12_v1':
                masked=n
                merged=[]
                for a,b in sorted(set((a,b) for _,a,b in spans)):
                    if merged and a<=merged[-1][1]:merged[-1]=(merged[-1][0],max(merged[-1][1],b))
                    else:merged.append((a,b))
                for a,b in reversed(merged):masked=masked[:a]+' title '+masked[b:]
                if re.search(r'\b(and|then|also|but|or)\b',masked):return self.fallback('clarify')
                body=re.sub(r'^(?:(?:read|play)(?: me)?|tell me|hear|listen to) ','',core)
                body=re.sub(r' (?:for me|now)$','',body)
                if not direct_title and body not in named[0]['aliases']:
                    self.pending_story_id=named[0]['story_id'];self.state.update(holiday=None,topic='story_confirm',facet=0,pending_choice=None,last_story=None)
                    return self._result('speak','I can read that story. Would you like to hear it?',decision='stories.named_request_confirmation',requires_confirmation=True)
            return self._story(named[0],True)
        if self.state['pending_choice'] and n in ('first','the first one','second','the second one'):
            pos=0 if 'first' in n else 1;sid=self.state['pending_choice'][pos]
            return self._story(next(x for x in self.catalog if x['story_id']==sid),True)
        # A holiday music request is a playable request, not a story and not a
        # button lesson.  Keep it before the story branch so "play Christmas
        # music" cannot fall through to the generic fallback.
        if request and not re.search(r'\b(story|stories)\b',n) and re.search(r'\b(music|song|songs|track|tracks)\b',story_core) and not named:
            holiday='christmas' if 'christmas' in story_text else 'halloween' if 'halloween' in story_text else None
            if holiday=='christmas' and self.media_order['music']:
                self.state.update(holiday='christmas',topic='music',facet=0,pending_choice=None,last_story=None)
                return self._result('music','',decision='music.holiday_request',music_id=self.media_order['music'][0],holiday='christmas')
            return self._result('speak','Use the music button to play a track. A long music press stops it.',decision='music.button_help')
        polite=core
        if polite in ('another','another story','another one','a different one','one more story','can i hear another story','can i hear another one'):
            if self.state['topic']=='story':return self._random_story(self.state['holiday'])
            return self.fallback('clarify')
        if request and re.search(r'\b(story|stories)\b',n):
            if self.engine_profile=='compiled_e12_v1' and re.search(r'\b(music|song|songs|track|tracks)\b',story_core) and not named:
                holiday='christmas' if 'christmas' in story_text else 'halloween' if 'halloween' in story_text else None
                if holiday=='christmas' and self.media_order['music']:
                    self.state.update(holiday='christmas',topic='music',facet=0,pending_choice=None,last_story=None)
                    return self._result('music','',decision='music.holiday_request',music_id=self.media_order['music'][0],holiday='christmas')
                return self._result('speak','Use the music button to play a track. A long music press stops it.',decision='music.button_help')
            holiday='christmas' if 'christmas' in story_text else 'halloween' if 'halloween' in story_text else None
            generic=bool(re.fullmatch(r'(?:(?:(?:tell|read|play)(?: me)?|hear|listen to) )?(?:a |an |the |random )?(?:(christmas|halloween) )?stor(?:y|ies)',story_core))
            if generic:return self._random_story(holiday)
            if input_mode=='asr_final' and self.media_names and not re.search(r'\b(?:crema|crime|cross)\b',n) and not re.match(r'^(?:what|who|when|where|why|how|can|could|does|do|did|is|are)\b',n):
                # The five 2026-11-24 requests were damaged in the holiday word
                # but still clearly asked for a story.  Ask one bounded yes/no
                # question instead of falling through to unclear; never start a
                # story without the child's confirmation.  The older short
                # near-misses (crema/crime/cross) remain outside this path.
                ask_holiday=holiday if holiday in self.cards else self.active_card
                label=HOLIDAY_LABELS.get(ask_holiday,{}).get('meaning',ask_holiday.capitalize())
                self.pending_story_id=None;self.pending_media=None;self.pending_holiday_intent=None
                self.state.update(holiday=ask_holiday,topic='story_confirm',facet=0,pending_choice=None,last_story=None)
                return self._result('speak',f'Would you like a {label} story? Please say yes or no.',
                    decision='stories.asr_confirmation',original_transcript=text,proposed_holiday=ask_holiday,
                    requires_confirmation=True)
            if input_mode=='asr_final' and self.media_names:
                self.clear();return self.fallback('unclear')
            ranked=sorted(self.catalog,key=lambda x:max(difflib.SequenceMatcher(None,n,a).ratio() for a in x['aliases']),reverse=True)
            choices=ranked[:2];self.state.update(topic='story_choice',pending_choice=[x['story_id'] for x in choices])
            lead=self.fallback('name')['text'];text=lead+' '+choices[0]['title']+' or '+choices[1]['title']+'?'
            if self.engine_profile=='compiled_e12_v1':
                segments=self._speech_segments(lead)+self._speech_segments('First choice.')+self._speech_segments(choices[0]['title']+'.')+self._speech_segments('Second choice.')+self._speech_segments(choices[1]['title']+'.')
                return self._result('speak',text,decision='stories.choose_two',segments=segments)
            return self._result('speak',text,decision='stories.choose_two')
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
            if self.engine_profile=='compiled_e12_v1':
                self.clear();return self._result('speak','That is the end of this short topic. You can ask about another holiday idea.',decision='holiday.topic_complete')
        if base.decision=='compound':return self.fallback('clarify')
        if input_mode=='asr_final' and uncertain_asr_story_request(n):
            self.state.update(holiday=None,topic='story_confirm',pending_choice=None,last_story=None,facet=0)
            return self._result('speak','Would you like a story? Please say yes or no.',decision='stories.asr_confirmation',original_transcript=text,requires_confirmation=True)
        if input_mode=='asr_final' and self.engine_profile=='compiled_e12_v1' and re.match(r'^(?:what|who|when|why|how|does|do|is|are|tell me|explain)\b',core):
            ranked=[]
            for h,groups in self.groups.items():
                for g in groups:
                    score=max(difflib.SequenceMatcher(None,core,normalize(q)).ratio() for q in g['triggers'])
                    ranked.append((score,h,g['topic']))
            ranked.sort(reverse=True)
            if ranked and ranked[0][0]>=.9 and (len(ranked)==1 or ranked[0][0]-ranked[1][0]>=.04):
                score,h,topic=ranked[0];self.pending_holiday_intent=(h,topic);self.state.update(holiday=None,topic='holiday_confirm',facet=0,pending_choice=None,last_story=None)
                label=HOLIDAY_LABELS.get(h,{}).get(topic,h)
                return self._result('speak',f'Did you mean {label}? Please say yes or no.',decision='holiday.asr_confirmation',original_transcript=text,proposed_holiday=h,proposed_topic=topic,requires_confirmation=True)
        if re.match(r'^(?:what|who|when|why|how|can|does|is|are)\b',n):self.state.update(topic='unknown',pending_choice=None,last_story=None,facet=0)
        if input_mode=='asr_final' and self.media_names and not re.match(r'^(?:what|who|when|where|why|how|can|could|does|do|did|is|are)\b',n):
            self.clear();return self.fallback('unclear')
        return self.fallback('knowledge' if n else 'unclear')