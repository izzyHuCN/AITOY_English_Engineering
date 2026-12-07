"""Frozen mechanical entry. Writes only a fresh explicitly selected output dir."""
from pathlib import Path
import argparse,json,os,subprocess,sys,time,hashlib
ROOT=Path(__file__).resolve().parent
def main():
    p=argparse.ArgumentParser();p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args();output=a.output_dir.resolve();output.mkdir(parents=True,exist_ok=False)
    env=dict(os.environ);env['AITOY_VERIFY_OUTPUT']=str(output);env['PYTHONDONTWRITEBYTECODE']='1';start=time.perf_counter()
    frozen=ROOT/'FROZEN_MANIFEST.json';input_changes=[];frozen_sha=None
    if frozen.exists():
        frozen_sha=hashlib.sha256(frozen.read_bytes()).hexdigest();inputs=json.loads(frozen.read_text())['files']
        input_changes=[name for name,want in inputs.items() if not (ROOT/name).is_file() or hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=want['sha256']]
        if input_changes:raise RuntimeError('Frozen input mismatch before run: '+str(input_changes))
    commands=[[sys.executable,'-B','-X','utf8',str(ROOT/'holiday_checks.py')],[sys.executable,'-B','-X','utf8',str(ROOT/'verify_holiday_independence.py'),'--output-dir',str(output/'independence')]]
    results=[]
    for i,command in enumerate(commands):
        r=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf8');(output/f'command-{i+1}-stdout.txt').write_text(r.stdout);(output/f'command-{i+1}-stderr.txt').write_text(r.stderr)
        results.append({'command':command,'returncode':r.returncode})
        if r.returncode:break
    if frozen_sha:
        input_changes=[name for name,want in inputs.items() if not (ROOT/name).is_file() or hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=want['sha256']]
        if hashlib.sha256(frozen.read_bytes()).hexdigest()!=frozen_sha:input_changes.append('FROZEN_MANIFEST.json')
    passed=len(results)==2 and all(x['returncode']==0 for x in results) and not input_changes
    (output/'DONE.json').write_text(json.dumps({'task':'EN-HOLIDAY-001','status':'mechanical_complete_pending_codex_review' if passed else 'failed','elapsed_s':time.perf_counter()-start,'commands':results,'frozen_manifest_sha256':frozen_sha,'input_changes':input_changes,'audio_devices_opened':False,'real15min_playback':'pending','one_hour_playback':'pending','human20':'pending','S3_and_TF':'pending'},indent=2)+'\n')
    print(json.dumps({'passed':passed,'output':str(output),'elapsed_s':time.perf_counter()-start}));raise SystemExit(0 if passed else 1)
if __name__=='__main__':main()
