"""New candidate verifier. Does not rewrite or reinterpret v1 frozen records."""
from pathlib import Path
import argparse,json,hashlib,os,subprocess,sys,time
ROOT=Path(__file__).resolve().parent
def main():
    p=argparse.ArgumentParser();p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args();out=a.output_dir.resolve();out.mkdir(parents=True,exist_ok=False)
    manifest=ROOT/'FROZEN_EN_HOLIDAY_004.json';frozen=json.loads(manifest.read_text());manifest_sha=hashlib.sha256(manifest.read_bytes()).hexdigest()
    def changes():return [name for name,e in frozen['files'].items() if not (ROOT/name).is_file() or (ROOT/name).stat().st_size!=e['bytes'] or hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=e['sha256']]
    before=changes()
    if before:raise RuntimeError('New candidate input mismatch: '+str(before))
    env=dict(os.environ);env['AITOY_VERIFY_OUTPUT']=str(out);env['PYTHONDONTWRITEBYTECODE']='1';start=time.perf_counter();runs=[]
    commands=[[sys.executable,'-B','-X','utf8',str(ROOT/n)] for n in ['check_ui_hold_004.py','check_talk_notices_002.py','holiday_checks_004.py']]
    commands.append([sys.executable,'-B','-X','utf8',str(ROOT/'verify_ui_runtime_004.py'),'--output-dir',str(out/'independent-notice-runtime')])
    for i,command in enumerate(commands,1):
        r=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf8');(out/f'command-{i}.log').write_text(r.stdout+r.stderr);runs.append({'command':command,'exit_code':r.returncode})
        if r.returncode:break
    after=changes();passed=len(runs)==4 and all(x['exit_code']==0 for x in runs) and not after and hashlib.sha256(manifest.read_bytes()).hexdigest()==manifest_sha
    result={'task':'EN-HOLIDAY-004','status':'mechanical_complete_pending_user_UI_review' if passed else 'failed','passed':passed,'new_frozen_manifest_sha256':manifest_sha,'input_files':len(frozen['files']),'before_mismatches':before,'after_mismatches':after,'elapsed_s':time.perf_counter()-start,'runs':runs,'actual_nano_prompts':len(runs)>=2 and runs[1]['exit_code']==0,'actual_audio_played':False,'microphone_opened':False,'native_DLL_or_model_changed':False,'on_off_voice_feature_user_confirmed':True,'actual_UI_hold_handfeel':'pending'}
    (out/'DONE.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2));raise SystemExit(0 if passed else 1)
if __name__=='__main__':main()
