"""Offline smoke test. No human audio or external connection."""
import json,sys,math,wave,io,tempfile,zipfile,threading,urllib.request
from pathlib import Path
from unittest.mock import patch
from array import array
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'recording'))
import record
base=record.check.validate()
assert len(base)==1000 and len({r['intent'] for r in base})==61
for corpus in (base,base+[dict(r,id='V%04d'%(i+1001)) for i,r in enumerate(base)]):
  for n in range(5,11):
    q,t=record.assign(corpus,n)
    sets=[{r['id'] for r in group} for group in q]
    assert all(len(x)==len(y) for x,y in zip(q,sets))
    assert len(set.intersection(*sets))==200 and len(set.union(*sets[:t]))==len(corpus)
    assert min(sum(r['id'] in x for x in sets) for r in corpus)>=2
    assert max(map(len,q))-min(map(len,q))<=1
    print(n,'train',t,'counts',list(map(len,q)))
def tone(amp):
    buf=io.BytesIO()
    with wave.open(buf,'wb') as f:
        f.setparams((1,2,16000,0,'NONE','NONE'))
        f.writeframes(array('h',(int(amp*math.sin(i/5)) for i in range(16000))).tobytes())
    return buf.getvalue()
assert record.qc(tone(0))['flags'] and not record.qc(tone(10000))['flags']
with tempfile.TemporaryDirectory() as d:
    def launch(origin):
        def request(path,body=None,key='',accept='yes'):
            req=urllib.request.Request(origin+path,body,headers={'Origin':origin,'X-Key':key,'X-Accept':accept})
            return urllib.request.urlopen(req,timeout=5).read().decode()
        k=request('/').split("key='")[1].split("'")[0]
        queue=lambda:json.loads(request('/queue'))
        q=queue();name=q['items'][0]['id']
        assert not json.loads(request('/save/'+name,tone(0),k))['accepted']
        assert json.loads(request('/save/'+name,tone(8000),k))['accepted']
        assert len(queue()['items'])==q['total']-1
        export=Path(d)/'AITOY-local'/json.loads(request('/pack',b'',k))['name']
        with zipfile.ZipFile(export) as z:
            rows=z.read('attempts.jsonl').splitlines()
            assert len(rows)==2 and json.loads(rows[-1])['attempt']==2
            assert z.testzip() is None
    class Server(record.HTTPServer):
        def serve_forever(self):
            th=threading.Thread(target=super().serve_forever,daemon=True)
            th.start()
            try:launch('http://127.0.0.1:'+str(self.server_port))
            finally:self.shutdown();th.join()
    with patch.object(record,'HTTPServer',Server),patch.object(record.webbrowser,'open'),patch.object(Path,'home',return_value=Path(d)),patch('builtins.input',side_effect=['YES','5','1']):
        record.main()
print('PASS')
