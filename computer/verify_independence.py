"""Copy only declared runtime files and exercise them without old-project paths."""
from pathlib import Path
import hashlib,json,shutil,subprocess,sys
ROOT=Path(__file__).resolve().parent
def main():
    isolated=ROOT/'output/isolated-runtime';isolated.mkdir(parents=True,exist_ok=True)
    files=[ROOT/n for n in ['demo.py','engines.py','router.py','session.py','audio_loop.py','event_log.py','wake_gate.py','wake-config.json','runtime_lock.py','build/babytalk_host.dll','models/citrinet256_int4.mmrt','samples/goforward.wav']]
    files += [p for p in (ROOT/'tf-card').rglob('*') if p.is_file()]
    for p in files:
        target=isolated/p.relative_to(ROOT);target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,target)
    p=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',
        'import sys;sys.path.insert(0,".");from engines import Engines,read_wav;from router import Router;e=Engines();t,s=e.asr(read_wav("samples/goforward.wav"));assert t=="go forward ten meters";d=Router().route("What is the Sun?");assert d.answer_id=="space.sun";pcm,stats=e.tts(d.text);assert len(pcm)>0;e.close();print(t);print(d.text);print(stats)'],cwd=isolated,capture_output=True,text=True,encoding='utf-8')
    report={'command':p.args,'working_directory':str(isolated),'copied_files':{str(q.relative_to(ROOT)):hashlib.sha256(q.read_bytes()).hexdigest() for q in files},'returncode':p.returncode,'stdout':p.stdout,'stderr':p.stderr,'environment':'English dedicated venv + installed CPython standard library only; isolated -I Python invocation','scope':'Native WAV ASR/library read/new TTS independent of old directories; does not test board or human microphone'}
    (ROOT/'reports/runtime-independence.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(p.stdout);print(p.stderr);p.check_returncode()
if __name__=='__main__':main()
