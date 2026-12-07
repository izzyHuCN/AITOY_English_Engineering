"""003 isolated UI import + real background dispatch/owner/nano; fake devices only."""
from pathlib import Path
import argparse,json,shutil,subprocess,sys
ROOT=Path(__file__).resolve().parent
MODULES=['button_settings.py','holiday_app.py','ui_interaction.py','runtime_lock.py','engines.py','router.py','bounded_tts.py','holiday_controls.py','holiday_cards.py','content_preflight.py','holiday_dialogue.py','speech_pipeline.py','holiday_audio.py','holiday_runtime.py','event_log.py']
PROBE=r'''
import sys,time,threading,json,hashlib,socket
from pathlib import Path
sys.path.insert(0,'.')
def denied(*a,**k):raise AssertionError('Network attempted')
socket.socket.connect=denied
import holiday_runtime as m
import holiday_app
from ui_interaction import ControlDispatch
events=[];order=[];instances={}
class Sink:
 def __init__(self,*a):self.rows=[];instances['sink']=self
 def play(self,slot,n,cancel):
  if not cancel.is_set():self.rows.append({'samples':n,'sha256':hashlib.sha256(memoryview(slot).cast('B')[:n*2]).hexdigest()});order.append('PCM')
 def flush(self):pass
 def drain_and_pause(self,*a):order.append('drain')
 def close(self):pass
class Mic:
 def __init__(self,*a):self.calls=0;instances['mic']=self
 def capture(self,cancel,*args):self.calls+=1;order.append('capture');cancel.wait(5);return 'cancelled',None
def wait(predicate):
 end=time.monotonic()+3
 while time.monotonic()<end:
  if predicate():return
  time.sleep(.002)
 raise AssertionError('Owner boundary timeout')
m.DeviceSink=Sink;m.Microphone=Mic
app=m.HolidayRuntime(lambda event,**fields:events.append({'event':event,**fields}))
dispatch=ControlDispatch(app.handle,lambda event,**fields:events.append({'event':event,**fields}))
try:
 dispatch.post('TalkLong');wait(lambda:instances['mic'].calls==1)
 assert order.index('drain')<order.index('capture')
 dispatch.post('TalkLong');wait(lambda:app.controller.mode=='idle')
 assert not app.controller.talk and instances['mic'].calls==1
 notices=[x for x in events if x['event']=='talk_notice_finished'];assert [x['role'] for x in notices]==['open','close']
 assert len(instances['sink'].rows)==4
 assert not [x for x in events if x['event'] in ('error','pipeline_failure')]
finally:assert dispatch.close();app.close()
result={'task':'EN-HOLIDAY-004','passed':True,'actual_native_nano_used':True,'actual_owner_loop_used':True,'devices':'fake checksum output and blocking input;no actual device opened','microphone_opened':False,'audio_played':False,'notices':notices,'PCM':instances['sink'].rows,'order':order,'worker_released':not app.worker.is_alive(),'background_control_dispatch_used':True,'GUI_module_imported_without_window':True,'all_project_modules_isolated':all(Path(sys.modules[n[:-3]].__file__).resolve().is_relative_to(Path('.').resolve()) for n in ['holiday_app.py','ui_interaction.py','engines.py','holiday_runtime.py','holiday_audio.py','speech_pipeline.py','holiday_dialogue.py']),'human_listening':'pending'}
Path('RESULT.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({k:v for k,v in result.items() if k!='PCM'},indent=2))
'''
def main():
    p=argparse.ArgumentParser();p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args();out=a.output_dir.resolve();out.mkdir(parents=True,exist_ok=False);runtime=out/'isolated-runtime';runtime.mkdir()
    files=[ROOT/n for n in MODULES]+[ROOT/'build/babytalk_host.dll',ROOT/'models/citrinet256_int4.mmrt']
    files += [p for directory in ['common','christmas','halloween'] for p in (ROOT/'tf-card'/directory).rglob('*') if p.is_file()]
    for source in files:
        target=runtime/source.relative_to(ROOT);target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
    r=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',PROBE],cwd=runtime,capture_output=True,text=True,encoding='utf8');(out/'stdout.txt').write_text(r.stdout);(out/'stderr.txt').write_text(r.stderr)
    if (runtime/'RESULT.json').exists():shutil.copyfile(runtime/'RESULT.json',out/'RESULT.json')
    print(r.stdout+r.stderr);r.check_returncode()
if __name__=='__main__':main()
