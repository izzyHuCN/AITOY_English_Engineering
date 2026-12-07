"""Reproducible native host build; never modifies the vendor snapshots."""
from pathlib import Path
import hashlib,json,re,shutil,subprocess,sys,datetime
ROOT=Path(__file__).resolve().parent
BT=ROOT/'vendor/babytalk-25c9a73b1d54a48b649b781572ac37fdad761d80'
SNT=ROOT/'vendor/sanoTTS-18e26b2b365bff41d211e516b0760021451438f1'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    out=ROOT/'build';out.mkdir(exist_ok=True)
    src=ROOT/'native/sanotts-src';src.mkdir(exist_ok=True)
    for p in (SNT/'esphome/components/sanotts').iterdir():
        if p.is_file():shutil.copyfile(p,src/p.name)
    # The two nano-only transformations from upstream prepare.sh. Heart batching
    # and int4 patches are intentionally absent: neither is enabled for this voice.
    p=src/'snt_nano.c';s=p.read_text()
    assert 'static NanoScratch g_scr[2];' in s
    s=s.replace('static NanoScratch g_scr[2];','static NanoScratch g_scr[1];')
    s,n=re.subn(r'^#define LENGTH_SCALE 1.0f .*$', 'float snt_length_scale = 1.0f;\n#define LENGTH_SCALE snt_length_scale',s,flags=re.M)
    assert n==1
    p.write_text(s)
    model=BT/'models/citrinet256_int4.mmrt'
    assert sha(model)=='bdb6be064984b86af7c7ead182b2852420edaae252733264cd76f81bad0f8d47'
    (ROOT/'models').mkdir(exist_ok=True);shutil.copyfile(model,ROOT/'models'/model.name)
    cc=ROOT/'tools/llvm-mingw-20261104-ucrt-x86_64/bin/clang.exe'
    sources=[ROOT/'native/host_engine.c',ROOT/'native/bounded_sink.c',BT/'stt/main/stt_core.c',BT/'stt/main/kws.c',BT/'mmrt/mmrt.c',BT/'mmrt/mmrt_ref.c',BT/'mmrt/mmrt_port.c',BT/'components/sram_pool/sram_pool.c',BT/'components/sanotts/tts_engine.c']
    sources += [src/n for n in ['snt_nano.c','snt_kernels_ref.c','snt_port_esphome.c','sanotts_model_data.c','nano_lex_g2p.c','nano_lex_tables.c']]
    includes=[ROOT/'native/shims',BT/'stt/main',BT/'mmrt',BT/'components/sram_pool',BT/'components/sanotts',src]
    cmd=[str(cc),'-shared','-O2','-std=gnu11','-DSNT_NANO_FAST_MATH','-DNANO_LEX_WITH_SILVER=0','-Wno-unused-function']
    cmd += ['-I'+str(p) for p in includes]+[str(p) for p in sources]+['-o',str(out/'babytalk_host.dll'),'-lm']
    (out/'compile_command.json').write_text(json.dumps(cmd,indent=2))
    r=subprocess.run(cmd,capture_output=True,text=True)
    (out/'compile.log').write_text(r.stdout+r.stderr)
    print(r.stdout+r.stderr);r.check_returncode()
    files={str(p.relative_to(ROOT)):sha(p) for tree in [BT,SNT,ROOT/'native'] for p in tree.rglob('*') if p.is_file()}
    files[str(model.relative_to(ROOT))]=sha(model)
    files['build/babytalk_host.dll']=sha(out/'babytalk_host.dll')
    (ROOT/'SOURCE_HASHES.json').write_text(json.dumps(files,indent=2)+'\n')
    print('Built real ASR + en_us_e12nano TTS:',out/'babytalk_host.dll')
if __name__=='__main__':main()
