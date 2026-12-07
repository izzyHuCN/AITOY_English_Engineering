"""EN-HOLIDAY-002: real nano preflight and versioned card-pack update only."""
from pathlib import Path
import hashlib,json,tempfile,zipfile
from engines import Engines,ROOT
from content_preflight import preflight_story
TEXTS={'open':'Hello! I am ready to chat.','close':'Goodbye! Talk to you next time.'}
def main():
    report_dir=ROOT.parent/'transition-20261115/en-holiday-002';report_dir.mkdir(exist_ok=True)
    engine=Engines();prompts={}
    try:
        for role,text in TEXTS.items():
            path=report_dir/('prompt-'+role+'-source.txt');path.write_text(text,encoding='utf8')
            checked=preflight_story(path,engine);prompts[role]={'text':text,'segments':checked['segments'],'actual_nano_seconds':checked['total_audio_seconds']}
    finally:engine.close()
    card=ROOT/'tf-card';directory=card/'common/system';directory.mkdir(exist_ok=True)
    data={'schema':1,'content_version':'EN-HOLIDAY-002-v1','voice_id':'en_us_e12nano','prompts':prompts,'production':'Actual nano synthesis at runtime; no prerecorded prompt replaces TTS','human_listening':'pending'}
    (directory/'talk_prompts.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    packs=[]
    for holiday in ['christmas','halloween']:
        path=card/holiday/'manifest.json';manifest=json.loads(path.read_text());manifest['content_version']='EN-HOLIDAY-002-v1'
        manifest['files']['common/system/talk_prompts.json']=hashlib.sha256((directory/'talk_prompts.json').read_bytes()).hexdigest()
        path.write_text(json.dumps(manifest,indent=2)+'\n')
        files=[card/name for name in manifest['files']]+[path];target=ROOT/f'packages/EN-HOLIDAY-002-{holiday}-v1.zip'
        with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
            for source in files:archive.write(source,source.relative_to(card).as_posix())
        packs.append({'holiday':holiday,'content_version':'EN-HOLIDAY-002-v1','file':target.name,'bytes_zip':target.stat().st_size,'bytes_expanded':sum(x.stat().st_size for x in files),'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'files':len(files),'voice':'en_us_e12nano','physical_TF_test':'pending'})
    (ROOT/'packages/PACKAGES.json').write_text(json.dumps(packs,indent=2)+'\n')
    (report_dir/'PROMPT_PREFLIGHT.json').write_text(json.dumps({'task':'EN-HOLIDAY-002','actual_native_preflight':True,'audio_devices_opened':False,'data':data,'packages':packs},ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:{'text':v['text'],'actual_nano_seconds':v['actual_nano_seconds']} for k,v in prompts.items()},indent=2))
if __name__=='__main__':main()
