"""Setup-time only: acquire the pinned public sources and portable compiler."""
from pathlib import Path
import hashlib,urllib.request,zipfile,json
ROOT=Path(__file__).resolve().parent
ITEMS=[
('babytalk.zip','https://codeload.github.com/tlack/babytalk/zip/25c9a73b1d54a48b649b781572ac37fdad761d80','bb35bc862d4c8eea0527acaf470234db8ca812a067d9eb6fb82c07db6f9a4430','vendor'),
('sanoTTS.zip','https://codeload.github.com/Ampixa/sanoTTS/zip/18e26b2b365bff41d211e516b0760021451438f1','166860faffd5f174d450a16943452a9b1088c9354f18a453aa075ec2019f824a','vendor'),
('llvm-mingw-20261104-ucrt-x86_64.zip','https://github.com/mstorsjo/llvm-mingw/releases/download/20261104/llvm-mingw-20261104-ucrt-x86_64.zip','552191b5754c49a5a20723276a6fc56541ea1922c4c50b7b669022333fc1b40f','tools'),
]
def main():
    (ROOT/'downloads').mkdir(exist_ok=True);records=[]
    for name,url,expected,subdir in ITEMS:
        target=ROOT/'downloads'/name
        if not target.is_file():
            print('Setup download:',url,flush=True)
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'AITOY-offline-demo-setup'}),timeout=120) as src,target.open('wb') as dst:
                while block:=src.read(1048576):dst.write(block)
        actual=hashlib.sha256(target.read_bytes()).hexdigest()
        if actual!=expected:raise RuntimeError(f'Archive SHA mismatch: {name}; refusing extraction')
        destination=ROOT/subdir;destination.mkdir(exist_ok=True)
        with zipfile.ZipFile(target) as archive:
            for entry in archive.infolist():
                if not (destination/entry.filename).resolve().is_relative_to(destination.resolve()):raise RuntimeError('Unsafe archive path')
            archive.extractall(destination)
        records.append({'url':url,'file':'downloads/'+name,'sha256':actual,'bytes':target.stat().st_size})
    (ROOT/'downloads/PROVENANCE.json').write_text(json.dumps(records,indent=2)+'\n')
    print('Pinned source/tool archives verified and extracted. Runtime does not call this script.')
if __name__=='__main__':main()
