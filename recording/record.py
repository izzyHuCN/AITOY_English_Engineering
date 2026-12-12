"""Anonymous, offline, 16 kHz WAV recorder. Python >=3.10, standard library."""
import sys, json, random, hashlib, secrets, io, wave, zipfile, math, webbrowser, re
from array import array
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'evaluation'))
import check

def assign(data,n):
    if n not in range(5,11):raise ValueError('5-10 speakers')
    rng=random.Random(200013)
    # Shared prompts cover every intent first, then fill to 200.
    order=sorted(data,key=lambda r:r['id']);rng.shuffle(order)
    core={}
    for r in order:core.setdefault(r['intent'],r)
    shared=list(core.values())[:200]
    for r in order:
        if len(shared)==200:break
        if r not in shared:shared.append(r)
    hold=max(1,n//4);train=n-hold
    tasks=[shared.copy() for _ in range(n)]
    rest=[x for x in order if x not in shared]
    # Each block assigns two different readers. Adjacent slots never both belong to test.
    for start in range(0,len(rest),n):
        ring=list(range(train))
        rng.shuffle(ring)
        for i in range(hold):ring.insert(2*i+1,train+i)
        for j,r in enumerate(rest[start:start+n]):
            tasks[ring[2*j%n]].append(r)
            tasks[ring[(2*j+1)%n]].append(r)
    for q in tasks:rng.shuffle(q)
    return tasks,train

def qc(raw):
    with wave.open(io.BytesIO(raw)) as w:
        if (w.getframerate(),w.getsampwidth(),w.getnchannels())!=(16000,2,1):raise ValueError('Expected 16 kHz mono PCM16')
        pcm=w.readframes(w.getnframes())
        if len(pcm)!=2*w.getnframes():raise ValueError('Incomplete WAV')
    x=array('h',pcm)
    if sys.byteorder!='little':x.byteswap()
    if not 4800<=len(x)<=192000:raise ValueError('Record 0.3-12 seconds / 请重录')
    rms=math.sqrt(sum(i*i for i in x)/len(x))/32768
    clipped=sum(abs(i)>=32760 for i in x)/len(x)
    flags=[]
    if rms<0.005:flags.append('quiet / 音量过低')
    if clipped>0.001:flags.append('clipping / 削波')
    if len(x)<8000:flags.append('short / 短录音')
    return dict(seconds=round(len(x)/16000,3),rms=round(rms,5),clip=round(clipped,6),flags=flags,pcm_sha256=hashlib.sha256(pcm).hexdigest())

def recording_data():
    rows=check.validate()
    f=HERE.parent/'corpus/recording_2000.csv'
    raw=f.read_bytes().replace(b'\r\n',b'\n')
    if hashlib.sha256(raw).hexdigest()!='9a850c7d3e0214ae90539c07538ce6bdbfd26c2c1e2dbacd4194a78a8d8f33bc':
        raise ValueError('The recording script changed. Download the agreed version.')
    data=check.read('recording_2000.csv')
    if len(data)!=2000 or len(rows)!=2000 or any(x['id']!='V%04d'%i or any(y.get(k)!=v for k,v in x.items()) for i,(x,y) in enumerate(zip(data,rows),1)):
        raise ValueError('Script mismatch')
    return data

def main():
    print('Adults only. Use the coordinator’s assigned numbers. 仅限已同意的成人，请按协调员分配填写。')
    if input('Consent confirmed privately? 已私下确认授权？输入 YES / Type YES: ').strip()!='YES':return
    n=int(input('Total speakers / 总人数 (5-10): '))
    num=int(input('Your number / 你的编号 (1-N): '))
    if not 1<=num<=n:raise ValueError('Invalid speaker number')
    data=recording_data()
    ver=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    tasks,train=assign(data,n);code='S%02d'%num
    role='train' if num<=train else 'test'
    folder=Path.home()/'AITOY-local'/f'{ver[:12]}-{n}-{code}'
    if folder.resolve().is_relative_to(HERE.parent):raise ValueError('Keep recordings outside the repo')
    folder.mkdir(parents=True,exist_ok=True)
    prompts={r['id']:r for r in tasks[num-1]}
    history=folder/'attempts.jsonl'
    logs=[json.loads(l) for l in history.read_text(encoding='utf8').splitlines()] if history.exists() else []
    done={r['id'] for r in logs if r.get('accepted') and (folder/r['file']).is_file()}
    page=(HERE/'index.html').read_text(encoding='utf8')
    secret=secrets.token_urlsafe(24)
    def package():
        path=folder.with_suffix('.zip')
        with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
            if history.exists():z.write(history,history.name)
            for r in logs:
                if re.fullmatch(r'V\d{4}-[0-9a-f]{16}\.wav',r['file']):z.write(folder/r['file'],r['file'])
        print('Private export / 私下交付',path)
        return path.name
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send(self,obj,status=200,html=False):
            body=(obj if html else json.dumps(obj,ensure_ascii=False)).encode()
            self.send_response(status)
            self.send_header('Content-Type',('text/html' if html else 'application/json')+'; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src blob:; frame-ancestors 'none'")
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def do_GET(self):
            if self.headers.get('Host')!=host:return self.send({},403)
            if self.path=='/':return self.send(page.replace('TOKEN_KEY',secret),html=True)
            if self.path=='/queue':return self.send(dict(code=code,version=ver[:12],total=len(prompts),items=[dict(id=k,q=r['question']) for k,r in prompts.items() if k not in done]))
            self.send({},404)
        def do_POST(self):
            if self.headers.get('Host')!=host or self.headers.get('Origin')!=origin or self.headers.get('X-Key')!=secret:return self.send({},403)
            if self.path=='/pack':return self.send({'name':package()})
            k=self.path.removeprefix('/save/')
            if k not in prompts or k in done:return self.send({},409)
            try:
                size=int(self.headers.get('Content-Length','0'))
                if size<=0 or size>400000:raise ValueError('Invalid size')
                raw=self.rfile.read(size);stats=qc(raw)
            except (ValueError,wave.Error,EOFError) as e:return self.send({'error':str(e)},400)
            name=k+'-'+secrets.token_hex(8)+'.wav'
            (folder/name).write_bytes(raw)
            ok=self.headers.get('X-Accept')=='yes' and not stats['flags']
            record=dict(id=k,file=name,text=prompts[k]['question'],speaker=code,split=role,corpus=ver,participants=n,release="recording-2000-v1",
                        attempt=1+sum(r['id']==k for r in logs),accepted=ok,wav_sha256=hashlib.sha256(raw).hexdigest(),**stats)
            with history.open('a',encoding='utf8') as f:f.write(json.dumps(record)+'\n')
            logs.append(record)
            if ok:done.add(k)
            self.send(dict(accepted=ok,flags=stats['flags'],count=len(done)))
    server=HTTPServer(('127.0.0.1',0),Handler)
    host='127.0.0.1:'+str(server.server_port);origin='http://'+host
    print(origin,folder,flush=True);webbrowser.open(origin)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=='__main__':main()
