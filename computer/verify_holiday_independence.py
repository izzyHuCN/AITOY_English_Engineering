"""New holiday runtime in an isolated -I process, no devices/GUI/network."""
from pathlib import Path
import argparse,hashlib,json,shutil,subprocess,sys
ROOT=Path(__file__).resolve().parent
MODULES=['engines.py','router.py','bounded_tts.py','holiday_controls.py','holiday_cards.py','content_preflight.py','holiday_dialogue.py','speech_pipeline.py','holiday_audio.py','holiday_runtime.py','holiday_app.py','event_log.py','runtime_lock.py']
PROBE=r'''
import hashlib,json,socket,sys,time
from pathlib import Path
sys.path.insert(0,'.')
def no_network(*a,**k):raise AssertionError('Runtime network attempted')
socket.socket.connect=no_network
import holiday_app,holiday_runtime,holiday_audio
from engines import Engines,read_wav
from holiday_dialogue import HolidayDialogue
from holiday_controls import ButtonDebouncer,Controller
from speech_pipeline import SpeechPipeline
class Sink:
 def __init__(self):self.rows=[]
 def play(self,slot,n,cancel):
  if not cancel.is_set():self.rows.append({'samples':n,'sha256':hashlib.sha256(memoryview(slot).cast('B')[:n*2]).hexdigest()})
 def flush(self):pass
e=Engines();d=HolidayDialogue();sink=Sink();pipeline=SpeechPipeline(e,sink)
actual,stats=e.asr(read_wav('samples/goforward.wav'));assert actual=='go forward ten meters'
reply=d.route('What is Christmas?',0);assert 'December 25' in reply['text'];assert 'December 25' in d.route('When is it?',1)['text']
story=d.route('Read The Lantern Path',2);pipeline.start(story['segments'],101);assert pipeline.join(60);assert pipeline.error is None
assert len(sink.rows)==len(story['segments']);assert pipeline.free.qsize()==3
story_result={'segments':len(sink.rows),'actual_samples_including_natural_pauses':sum(x['samples'] for x in sink.rows),'audio_seconds':sum(x['samples'] for x in sink.rows)/24000,'slot_bytes':sum(x.nbytes for x in pipeline.slots),'slot_return_count':pipeline.free.qsize(),'whole_PCM_saved':False,'checksum_rows':sink.rows}
tracks=json.loads(Path('tf-card/common/music/SCORES_AND_SOURCES.json').read_text());music=[]
for i,track in enumerate(tracks):
 sink.rows=[];pipeline.start([],201+i,music=Path('tf-card')/track['file']);assert pipeline.join(30);assert pipeline.error is None
 seconds=sum(x['samples'] for x in sink.rows)/24000;assert abs(seconds-track['duration_seconds_from_full_score'])<.05
 music.append({'music_id':track['music_id'],'decoded_seconds':seconds,'segments':len(sink.rows),'slot_return_count':pipeline.free.qsize()})
e.close()
import ctypes as C
from ctypes import wintypes
class Memory(C.Structure):
 _fields_=[('cb',wintypes.DWORD),('PageFaultCount',wintypes.DWORD)]+[(n,C.c_size_t) for n in ['PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage']]
memory=Memory();memory.cb=C.sizeof(memory);C.windll.kernel32.GetCurrentProcess.restype=wintypes.HANDLE
C.windll.psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,C.POINTER(Memory),wintypes.DWORD]
C.windll.psapi.GetProcessMemoryInfo.restype=wintypes.BOOL
if not C.windll.psapi.GetProcessMemoryInfo(C.windll.kernel32.GetCurrentProcess(),C.byref(memory),memory.cb):raise C.WinError()
report={'new_holiday_entry_imported':True,'all_project_modules_resolved_under_isolated_root':all(Path(sys.modules[n].__file__).resolve().is_relative_to(Path('.').resolve()) for n in ['holiday_app','holiday_runtime','holiday_audio','engines','router','bounded_tts','holiday_controls','holiday_cards','content_preflight','holiday_dialogue','speech_pipeline','event_log','runtime_lock']),'actual_prerecorded_asr':{'text':actual,'stats':stats},'story':story_result,'complete_music_decode':music,'host_memory':{'peak_working_set_bytes':memory.PeakWorkingSetSize,'current_working_set_bytes':memory.WorkingSetSize,'scope':'isolated Python/native process; excludes ffmpeg child, no active audio/DMA; not S3 budget'},'output':'fast checksum sink; not audible or real-time playback','audio_devices_opened':False,'GUI_opened':False,'runtime_socket_connect_blocked':True,'real15minute_playback':'pending','one_hour_playback':'pending','human_listening':'pending','human20':'pending','S3':'pending'}
Path('PROBE_RESULT.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({k:v for k,v in report.items() if k!='story'},indent=2))
'''
def main():
    p=argparse.ArgumentParser();p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args();output=a.output_dir.resolve();output.mkdir(parents=True,exist_ok=False)
    runtime=output/'isolated-runtime';runtime.mkdir()
    paths=[ROOT/x for x in MODULES]+[ROOT/'build/babytalk_host.dll',ROOT/'models/citrinet256_int4.mmrt',ROOT/'samples/goforward.wav',ROOT/'tools/audio/ffmpeg.exe']
    paths += [p for p in (ROOT/'tf-card/common').rglob('*') if p.is_file()]+[p for h in ['christmas','halloween'] for p in (ROOT/'tf-card'/h).rglob('*') if p.is_file()]
    for source in paths:
        target=runtime/source.relative_to(ROOT);target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
    command=[sys.executable,'-I','-B','-X','utf8','-c',PROBE];r=subprocess.run(command,cwd=runtime,capture_output=True,text=True,encoding='utf8')
    (output/'stdout.txt').write_text(r.stdout,encoding='utf8');(output/'stderr.txt').write_text(r.stderr,encoding='utf8')
    (output/'COPY_MANIFEST.json').write_text(json.dumps({p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},indent=2)+'\n')
    if (runtime/'PROBE_RESULT.json').exists():shutil.copyfile(runtime/'PROBE_RESULT.json',output/'RESULT.json')
    print(r.stdout);print(r.stderr);r.check_returncode()
if __name__=='__main__':main()
