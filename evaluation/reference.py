"""Portable research reference, standard library only. Inputs are log probabilities."""
from math import log,exp,inf
from heapq import nlargest
from random import Random

def add(a,b):
    if a==-inf or b==-inf:return max(a,b)
    return max(a,b)+log(1+exp(-abs(a-b)))

def ctc(logp,labels):
    if not labels or min(labels)<=0:raise ValueError('Use nonblank label IDs')
    if len(logp)<len(labels)+sum(a==b for a,b in zip(labels,labels[1:])):return -inf
    symbols=[0]
    for i in labels:symbols.extend([i,0])
    old=[0.]+[-inf]*(len(symbols)-1)
    for frame in logp:
        new=[]
        for j,t in enumerate(symbols):
            v=old[j]
            if j:v=add(v,old[j-1])
            if j>=2 and t and t!=symbols[j-2]:v=add(v,old[j-2])
            new.append(v+frame[t])
        old=new
    return add(*old[-2:])

def top3(logp,library):
    scores=((ctc(logp,seq)/len(seq),-n,key) for n,(key,seq) in enumerate(library))
    return [(key,s) for s,_,key in nlargest(3,scores) if s!=-inf]

def paired_plan(strata,seed):
    """Four disjoint strata of 40 IDs. Use the same order for old and new takes."""
    assert len(strata)==4 and all(len(x)==40 for x in strata)
    assert len(set().union(*strata))==160
    rng=Random(seed)
    for _ in range(5):
        yield from zip(*(rng.sample(sorted(group),40) for group in strata))

if __name__=='__main__':
    from collections import Counter
    frames=[[log(.5),log(.5)]]*3
    assert abs(exp(ctc(frames,[1,1]))-.125)<1e-10
    assert abs(exp(ctc(frames,[1]))-.75)<1e-10
    assert top3(frames[:1],[('a',[1,1])])==[]
    for seed in (1401,1402):
        plan=list(paired_plan([range(k,k+40) for k in range(0,160,40)],seed))
        assert len(plan)==200 and set(Counter(x for b in plan for x in b).values())=={5}
    print('PASS')
