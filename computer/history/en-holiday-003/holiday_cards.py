from pathlib import Path
import hashlib,json
ENGINE_ABI='babytalk-citrinet-int4+nano-e12-fixedpcm-v1'
VOICE='en_us_e12nano'
def validate_card(root,holiday_id):
    import re
    if not isinstance(holiday_id,str) or not re.fullmatch(r'[a-z][a-z0-9_-]*',holiday_id):raise RuntimeError('Invalid holiday_id')
    root=Path(root).resolve();path=root/holiday_id/'manifest.json'
    if not path.resolve().is_relative_to(root):raise RuntimeError('Card manifest escapes card root')
    if not path.is_file():raise RuntimeError(f'Card manifest missing: {path}')
    manifest=json.loads(path.read_text(encoding='utf8'))
    for key,expected in [('product_id','AIToy-English-Holiday'),('holiday_id',holiday_id),('locale','en-US'),('voice_id',VOICE),('engine_abi',ENGINE_ABI)]:
        if manifest.get(key)!=expected:raise RuntimeError(f'Card {key} mismatch; expected {expected}')
    if not isinstance(manifest.get('files'),dict) or not manifest['files']:raise RuntimeError('Card files must be a nonempty manifest')
    for required in ['common/catalog.json','common/qa/index.json','common/music/SCORES_AND_SOURCES.json',holiday_id+'/dialogue.json']:
        if required not in manifest['files']:raise RuntimeError('Required card file not listed: '+required)
    for relative,want in manifest['files'].items():
        if not isinstance(relative,str) or '\\' in relative or ':' in relative or relative.startswith('/') or any(part in ('','..','.') for part in relative.split('/')):raise RuntimeError('Invalid manifest relative path')
        if not isinstance(want,str) or not re.fullmatch(r'[0-9a-f]{64}',want):raise RuntimeError('Invalid manifest SHA')
        file=(root/relative).resolve()
        if not file.is_relative_to(root) or not file.is_file():raise RuntimeError(f'Card file missing/invalid: {relative}')
        if hashlib.sha256(file.read_bytes()).hexdigest()!=want:raise RuntimeError(f'Card SHA mismatch: {relative}')
    return manifest
