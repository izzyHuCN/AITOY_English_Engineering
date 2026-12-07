"""Decode-time acoustic second opinion for a damaged media name.

EN-MATCH-017.  The ASR sometimes loses a title or a catalog number ("play honta
canifuia", "stary w").  The pinned engine can score any phrase against the
logits of the utterance that was just decoded.  This module uses that score to
*ask* about one candidate; it never plays anything, never rewrites the
transcript and never chooses between two media items.

Guard rails, in order:
  * only after a speak decision that already failed to find a name;
  * only for a bounded, explicit media request with no negation, quote,
    recipient, conditional or deferral;
  * a title candidate must already be plausible as text;
  * the acoustic score must separate clearly from every other candidate, stay
    close to the greedy transcript and cover the speech region.
"""
import difflib,re
from media_names import CARDINALS,MAX_CATALOG_NUMBER,TENS,control_like,score_title

FAILED_DECISIONS=('fallback.unclear','music.name_unknown')
BLOCKED=re.compile(r"\b(?:not|never|don't|dont|cannot|can't|said|says|told|was|were|"
                   r"instead|because|then|later|tomorrow|tonight|what|where|who|why|how|"
                   r"my|brother|sister|pretend|imagine)\b")
HEAD_ALIASES={'story':('story','stories'),'music':('track','tracks','song','songs','music','bgm')}
NOT_NUMBER={'please','buddy','now','again','time','list','music','song','story','stories','track','tracks','what','is','the','a'}
TITLE_MIN_TEXT=.55
TITLE_MIN_PER_FRAME=-.70
TITLE_MIN_MARGIN=.30
NUMBER_MIN_PER_FRAME=-1.00
NUMBER_MIN_MARGIN=.30
NUMBER_MIN_BODY=.55
NUMBER_MIN_LENGTH_RATIO=.60
# When the child's final number word collapses to a fragment ("stary w",
# "story w"), no text candidate can clear NUMBER_MIN_BODY.  In that one case the
# acoustic ranker may still offer a confirmation, but only with a dominant
# winner and a short damaged body; it never starts playback.
ACOUSTIC_NUMBER_MIN_PER_FRAME=-.30
ACOUSTIC_NUMBER_MIN_GAP=8.0
ACOUSTIC_NUMBER_MAX_BODY=5
ACOUSTIC_NUMBER_MAX_CANDIDATES=256
NUMBER_CANDIDATE_LIMIT=24
TITLE_CANDIDATE_LIMIT=48
TITLE_PREFILTER_MIN_TEXT=.35
COVER_SLACK=8

def number_word(n):
    if not 1<=n<=MAX_CATALOG_NUMBER:raise ValueError('catalog number out of range')
    if n<20:return CARDINALS[n]
    if n<100:
        tens,one=divmod(n,10)
        return TENS[tens*10] if one==0 else TENS[tens*10]+' '+CARDINALS[one]
    if n>=1000:
        return 'one thousand' + (' '+number_word(n-1000) if n>1000 else '')
    hundreds,rest=divmod(n,100)
    return CARDINALS[hundreds]+' hundred'+(' '+number_word(rest) if rest else '')

def _phrase(text):return re.sub(r'[^a-z ]',' ',text.lower()).strip()

def request(core):
    """(kind_hint, body) for a strict bounded media request, else None."""
    body=core.strip()
    for opener,kind in (('listen to ','any'),('hear ','any'),('play ','any'),
                        ('read ','story'),('tell me ','story'),('tell ','story')):
        if body.startswith(opener):body=body[len(opener):].strip();break
    else:return None
    if body.startswith('the '):body=body[4:].strip()
    if not body or len(body)>48:return None
    words=body.split()
    if not 2<=len(words)<=5:return None
    if any(len(word)>16 or not re.fullmatch(r"[a-z']+",word) for word in words):return None
    return kind,body

def number_frame(raw):
    """(kind, canonical_head) when the transcript starts like a number request.

    The head is replaced by the catalog word, because the acoustic score must be
    taken on the phrase we are proposing ("story one"), not on the damaged
    transcript ("stary one").
    """
    words=re.sub(r'[^a-z ]',' ',raw.lower()).split()
    if len(words)<2:return None
    body=words[1:]
    if len(' '.join(body))>14 or any(word in NOT_NUMBER or len(word)>9 for word in body):return None
    head=words[0]
    for kind,names in HEAD_ALIASES.items():
        if head in names:return kind,'story' if kind=='story' else 'track'
        if len(words)<=3 and len(head)>=4:
            ratio=difflib.SequenceMatcher(None,head,names[0]).ratio()
            guarded=(kind=='story' and head.startswith('st')) or (kind=='music' and head.startswith('tr'))
            if guarded and ratio>=.70:return kind,'story' if kind=='story' else 'track'
    return None

def _prefix(raw):
    for opener in ('listen to ','hear ','play ','read ','tell me ','tell '):
        if raw.startswith(opener):return opener
    return ''

def _covered(span,greedy):
    start,end=span;gstart,gend=greedy
    return start<=gstart+COVER_SLACK and end>=gend-COVER_SLACK

def _number_body(raw):
    return ' '.join(re.sub(r'[^a-z ]',' ',raw.lower()).split()[1:])

def _body_similarity(body,phrase):
    """How much the spoken body looks like the candidate number word.

    "starry to" must prefer "two" over the acoustically close "ten"; the text
    the child actually produced is the evidence the acoustic ranker lacks.
    """
    left=re.sub(r'[^a-z]','',body.lower())
    right=re.sub(r'[^a-z]','',phrase.lower())
    if not left or not right:return 0.0
    if left==right:return 1.0
    if min(len(left),len(right))/max(len(left),len(right))<NUMBER_MIN_LENGTH_RATIO:return 0.0
    return difflib.SequenceMatcher(None,left,right).ratio()

def _rank(rows,frames):
    rows.sort(key=lambda row:row['score'],reverse=True)
    best=rows[0]
    other=next((row for row in rows[1:] if row['identity']!=best['identity']),None)
    margin=(best['score']-(other['score'] if other else best['score']))/frames
    return best,margin,best['score']/frames

def propose(media_names,order,raw,core,score_phrase,frames=None):
    """One acoustic candidate for an unresolved request, or None.

    score_phrase(text) -> (score, start_frame, end_frame) or None.
    """
    if not raw or len(raw)>64 or BLOCKED.search(raw):return None
    greedy=score_phrase(_phrase(raw))
    if not greedy:return None
    gstart,gend=greedy[1],greedy[2]
    # The native scorer returns 0.0 and a short span for a transcript it cannot
    # align (for example "starry to").  Dividing by that span would reject every
    # candidate, so the caller passes the decode's real output frame count.
    frames=max(1,int(frames)) if frames is not None else max(1,gend+1)
    title=request(core)
    numeric_request=raw.removeprefix(_prefix(raw)).removeprefix('the ')
    numbered=number_frame(numeric_request)
    if numbered:
        kind,head=numbered
        body=_number_body(numeric_request)
        rows=[]
        plausible=[]
        for index,ident in enumerate(order[kind][:MAX_CATALOG_NUMBER],1):
            text_score=_body_similarity(body,number_word(index))
            if text_score>=NUMBER_MIN_BODY:
                plausible.append((text_score,index,ident))
        plausible.sort(key=lambda row:row[0],reverse=True)
        for text_score,index,ident in plausible[:NUMBER_CANDIDATE_LIMIT]:
            phrase=_phrase(head+' '+number_word(index))
            scored=score_phrase(phrase)
            if scored:
                rows.append(dict(identity=f'{kind}:{ident}',kind=kind,id=ident,mode='number',
                                 phrase=phrase,score=scored[0],span=(scored[1],scored[2]),
                                 text_score=round(text_score,3),
                                 call_name=media_names.by_id[(kind,ident)]['call_name']))
        if not rows:
            if title:return None
            if len(body.replace(' ',''))>ACOUSTIC_NUMBER_MAX_BODY:return None
            acoustic=[]
            limit=min(len(order[kind]),ACOUSTIC_NUMBER_MAX_CANDIDATES)
            for index,ident in enumerate(order[kind][:limit],1):
                phrase=_phrase(head+' '+number_word(index))
                scored=score_phrase(phrase)
                if scored:
                    acoustic.append(dict(identity=f'{kind}:{ident}',kind=kind,id=ident,
                                         mode='number_acoustic',phrase=phrase,score=scored[0],
                                         span=(scored[1],scored[2]),text_score=0.0,
                                         call_name=media_names.by_id[(kind,ident)]['call_name']))
            if len(acoustic)<2:return None
            acoustic.sort(key=lambda row:row['score'],reverse=True)
            best=acoustic[0]
            other=next((row for row in acoustic[1:] if row['identity']!=best['identity']),None)
            if other is None:return None
            gap=best['score']-other['score']
            per_frame=best['score']/frames
            if per_frame<ACOUSTIC_NUMBER_MIN_PER_FRAME or gap<ACOUSTIC_NUMBER_MIN_GAP:return None
            if not _covered(best['span'],(gstart,gend)):return None
            return dict(best,margin=round(gap/frames,3),per_frame=round(per_frame,3))
        best,margin,per_frame=_rank(rows,frames)
        # With only one text-plausible number there is nothing to disambiguate;
        # the frame score still has to clear its own floor.
        if per_frame<NUMBER_MIN_PER_FRAME:return None
        if len(rows)>1 and margin<NUMBER_MIN_MARGIN:return None
        if not _covered(best['span'],(gstart,gend)):return None
        return dict(best,margin=round(margin,3),per_frame=round(per_frame,3))
    if not title:return None
    kind_hint,body=title
    # A damaged control word inside a media frame (for example 'tell me a
    # coneu story') must not be rescued into a title.  Exact titles never reach
    # rescue; this guard only affects the fallback path.
    if any(control_like(word) for word in body.split()):return None
    prefix=_prefix(raw)
    # Text plausibility is cheap; acoustic scoring is not.  Score only the
    # bounded text-plausible candidates, so a 1000-title card stays usable on
    # the ESP32-S3.  The threshold is below TITLE_MIN_TEXT on purpose: the
    # acoustic ranker still has the final say, and the prefilter can only
    # remove a title that already failed the text gate.
    candidates=[]
    for entry in media_names.entries:
        if kind_hint!='any' and entry['kind']!=kind_hint:continue
        text_score=max(score_title(body,alias,False) for alias in entry['aliases'])
        if text_score>=TITLE_PREFILTER_MIN_TEXT:
            candidates.append((text_score,entry))
    candidates.sort(key=lambda pair:pair[0],reverse=True)
    candidates=candidates[:TITLE_CANDIDATE_LIMIT]
    rows=[]
    for text_score,entry in candidates:
        phrase=_phrase(prefix+entry['call_name'])
        scored=score_phrase(phrase)
        if scored:
            rows.append(dict(identity=f"{entry['kind']}:{entry['id']}",kind=entry['kind'],id=entry['id'],
                             mode='title',phrase=phrase,score=scored[0],span=(scored[1],scored[2]),
                             call_name=entry['call_name'],text_score=round(text_score,3)))
    if not rows:return None
    # The acoustic winner must also be plausible as text, otherwise a similar
    # sounding but wrong title could be offered; a tie in acoustics is refused.
    best,margin,per_frame=_rank(rows,frames)
    if best['text_score']<TITLE_MIN_TEXT or margin<TITLE_MIN_MARGIN or per_frame<TITLE_MIN_PER_FRAME:return None
    if not _covered(best['span'],(gstart,gend)):return None
    return dict(best,margin=round(margin,3),per_frame=round(per_frame,3))

def rescue(dialogue,decision,raw,core,score_phrase,frames=None):
    """Replace a name-not-found reply with one bounded yes/no question."""
    if decision.get('action')!='speak' or decision.get('decision') not in FAILED_DECISIONS:return decision
    found=propose(dialogue.media_names,dialogue.media_order,raw,core,score_phrase,frames)
    if not found:return decision
    entry=dialogue.media_names.by_id[(found['kind'],found['id'])]
    result=dialogue.ask_media(entry,raw)
    result.update(acoustic_rescue=True,rescue_mode=found['mode'],rescue_call_name=found['call_name'],
                  rescue_per_frame=found['per_frame'],rescue_margin=found['margin'])
    return result
