"""Python 3.10+. Build the public graph and check candidate PRs. No network."""
from pathlib import Path
from collections import defaultdict,Counter
import csv,json,hashlib,re,sys
ROOT=Path(__file__).resolve().parents[1]
def read(name):
    with (ROOT/'corpus'/name).open(encoding='utf-8-sig',newline='') as f:
        rows=list(csv.DictReader(f))
    for r in rows:
        if None in r or any(v is None or v.strip().startswith(('=','+','-','@')) or '\n' in v for v in r.values()):
            raise ValueError('Unsafe or malformed CSV row in '+name)
    return rows
def tokens(s):
    return re.findall("[a-z0-9]+",s.lower().replace("'","").replace("’",""))
def need(ok,msg):
    if not ok: raise ValueError(msg)
def base():
    a=read('base.csv')
    canonical=(ROOT/'corpus/base.csv').read_bytes().replace(b'\r\n',b'\n')
    need(hashlib.sha256(canonical).hexdigest()=='3dc8f4378088755739a477ae03b1b4b29f22571aea8c1f0750e0505b6ca03ee0','Frozen base changed')
    return a
def validate(final=False):
    a=base();extra=read('additions.csv');ww=read('words.csv')
    quota={'holiday':100,'life':450,'science':450}
    words={w['word_id']:w for w in ww}
    need(len(ww)==len(words),'Duplicate word ID')
    for key,w in words.items():
        need(re.fullmatch(r'W[0-9]{4}',key) and all(v.strip() for v in w.values()) and w['topic'] in quota,key)
        need(w['status'] in ('pending','approved') and w['source'].startswith('https://'),key+' evidence')
    ids=set();seen=set();answer={};roots={r['intent'] for r in a+extra if not r['parent']}
    for i,r in enumerate(a+extra):
        k=r['id'];q=r['question'];t=r['intent'];p=r['parent'];y=r['answer']
        need(k not in ids and q.strip() and t.strip() and y.strip(),k+' content/ID')
        ids.add(k);key=(p,tuple(tokens(q)))
        need(key not in seen and key[1],k+' duplicate')
        seen.add(key)
        need(not p or (p in roots and t!=p),k+' context')
        need(answer.setdefault(t,(r['topic'],p,y))==(r['topic'],p,y),k+' answer/context conflict')
        if i<1000:continue
        need(re.fullmatch('V[0-9]{4}',k) and 1001<=int(k[1:])<=2000,k)
        need(r['topic'] in quota and r['domain'].strip() and r['status'] in ('pending','approved'),k)
        need(len(tokens(q))<=12 and len(tokens(y))<=14,k+' length')
        need(r['topic']=='life' or r['source'].startswith('https://'),k+' source')
        for wid in r['word_ids'].split('|'):
            need(wid in words and words[wid]['topic']==r['topic'],k+' keyword')
            if r['status']=='approved':need(words[wid]['status']=='approved',k+' unapproved word')
    counts=Counter(r['topic'] for r in extra)
    print('Frozen 1000 | new',len(extra),dict(counts),'| intents',len(answer),'| target',quota)
    if final:
        need(len(extra)==1000 and all(r['status']=='approved' for r in extra),'Require 1000 approved additions')
        need(len(answer)>61,'Expand distinct intents')
        if counts!=quota:print('Review topic allocation with maintainer')
    return a+extra
def build():
    a=base();g=defaultdict(list);freq=Counter();by=defaultdict(list)
    for r in a:
        ts=tokens(r['question']);freq.update(ts);g[r['intent']].append(r)
        for w in set(ts):by[w].append(r)
    target=ROOT/'knowledge'
    with (target/'frequency.csv').open('w',encoding='utf-8-sig',newline='') as f:
        out=csv.writer(f,lineterminator='\n')
        out.writerow('word,questions,occurrences,holiday,life,science,intents,example_id'.split(','))
        for w,b in sorted(by.items(),key=lambda x:(-len(x[1]),x[0])):
            out.writerow([w,len(b),freq[w],*[sum(r['topic']==k for r in b) for k in ('holiday','life','science')],len(set(r['intent'] for r in b)),b[0]['id']])
    with (target/'intents.jsonl').open('w',encoding='utf8',newline='\n') as f:
        for t,b in sorted(g.items()):
            r=b[0];v=[i['id'] for i in b]
            print(json.dumps(dict(intent=t,topic=r['topic'],parent=r['parent'],answer=r['answer'],ids=v,
                    keywords=sorted(w for w,ls in by.items() if sum(i['intent']==t for i in ls)>=2)),ensure_ascii=False),file=f)
    with (ROOT/'corpus/base.jsonl').open('w',encoding='utf8',newline='\n') as f:
        for r in a:print(json.dumps(r,ensure_ascii=False),file=f)
if __name__=='__main__':
    validate('--final' in sys.argv)
    if '--build' in sys.argv:build()
