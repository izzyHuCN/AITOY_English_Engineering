from pathlib import Path
import hashlib,json
ENGINE_ABI='babytalk-citrinet-int4+nano-e12-fixedpcm-v1'
COMPILED_ENGINE_ABI='babytalk-citrinet-int4+nano-e12-compiled-phonemes-v2'
ABI_BY_PROFILE={'legacy':ENGINE_ABI,'compiled_e12_v1':COMPILED_ENGINE_ABI}
VOICE='en_us_e12nano'
def validate_card(root,holiday_id,engine_abi=ENGINE_ABI):
    import re
    if not isinstance(holiday_id,str) or not re.fullmatch(r'[a-z][a-z0-9_-]*',holiday_id):raise RuntimeError('Invalid holiday_id')
    root=Path(root).resolve();path=root/holiday_id/'manifest.json'
    if not path.resolve().is_relative_to(root):raise RuntimeError('Card manifest escapes card root')
    if not path.is_file():raise RuntimeError(f'Card manifest missing: {path}')
    manifest=json.loads(path.read_text(encoding='utf8'))
    if engine_abi not in ABI_BY_PROFILE.values():raise RuntimeError('Unsupported local engine ABI')
    for key,expected in [('product_id','AIToy-English-Holiday'),('holiday_id',holiday_id),('locale','en-US'),('voice_id',VOICE),('engine_abi',engine_abi)]:
        if manifest.get(key)!=expected:raise RuntimeError(f'Card {key} mismatch; expected {expected}')
    if ABI_BY_PROFILE.get(manifest.get('engine_profile','legacy'))!=engine_abi:raise RuntimeError('Card engine profile/ABI mismatch')
    if not isinstance(manifest.get('files'),dict) or not manifest['files']:raise RuntimeError('Card files must be a nonempty manifest')
    for required in ['common/catalog.json','common/qa/index.json','common/music/SCORES_AND_SOURCES.json',holiday_id+'/dialogue.json']:
        if required not in manifest['files']:raise RuntimeError('Required card file not listed: '+required)
    for relative,want in manifest['files'].items():
        if not isinstance(relative,str) or '\\' in relative or ':' in relative or relative.startswith('/') or any(part in ('','..','.') for part in relative.split('/')):raise RuntimeError('Invalid manifest relative path')
        if not isinstance(want,str) or not re.fullmatch(r'[0-9a-f]{64}',want):raise RuntimeError('Invalid manifest SHA')
        file=(root/relative).resolve()
        if not file.is_relative_to(root) or not file.is_file():raise RuntimeError(f'Card file missing/invalid: {relative}')
        digest=hashlib.sha256()
        with file.open('rb') as stream:
            for block in iter(lambda:stream.read(1048576),b''):digest.update(block)
        if digest.hexdigest()!=want:raise RuntimeError(f'Card SHA mismatch: {relative}')
    return manifest
