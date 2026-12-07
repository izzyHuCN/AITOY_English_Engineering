"""Fixed public held-out speech evaluation using the pinned native ASR DLL."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import ctypes as C
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import time
import wave
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
DATA = OUT.parent / 'data'
MODELS = {
    'current': ROOT / 'english/models/citrinet256_int4.mmrt',
    'trained_int8': ROOT / 'transition-20261120/gpu-rental/download/citrinet256_int8_8000.mmrt',
    'trained_int4': ROOT / 'transition-20261120/gpu-rental/download/citrinet256_int4_8000.mmrt',
}
DLL = ROOT / 'english/build/babytalk_host.dll'
DLL_SHA = 'f3233c48ac72a04aeb26933df6d78e74bda98fc158ca11057b84d3eafd3b716c'
EXPECTED = {
    'current': 'bdb6be064984b86af7c7ead182b2852420edaae252733264cd76f81bad0f8d47',
    'trained_int8': '9816d267c54434674275472d6aff7dd243fbc07d90b7e1d68f13d658fd23de98',
    'trained_int4': 'df39a642bf655454e23a7c023d7917aeab1bfe6edca4d0b9cbef4981b881e087',
}

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def normalize(text):
    text = text.lower().replace('\u2019', "'")
    text = re.sub(r"[^a-z' ]", ' ', text)
    return re.sub(r'\s+', ' ', text).strip()

def edits(reference, hypothesis):
    ref, hyp = normalize(reference).split(), normalize(hypothesis).split()
    # Each cell carries distance, substitutions, deletions, insertions.
    previous = [(i, 0, 0, i) for i in range(len(hyp) + 1)]
    for ri, word in enumerate(ref, 1):
        current = [(ri, 0, ri, 0)]
        for hi, other in enumerate(hyp, 1):
            if word == other:
                current.append(previous[hi - 1])
                continue
            choices = []
            for old, change in [(previous[hi - 1], (1, 1, 0, 0)), (previous[hi], (1, 0, 1, 0)), (current[hi - 1], (1, 0, 0, 1))]:
                choices.append(tuple(a + b for a, b in zip(old, change)))
            current.append(min(choices, key=lambda x: x[0]))
        previous = current
    distance, substitutions, deletions, insertions = previous[-1]
    return {'errors': distance, 'substitutions': substitutions, 'deletions': deletions, 'insertions': insertions, 'reference_words': len(ref), 'exact': ref == hyp}

def prepare():
    chosen = []
    for name in ['libri_dev-clean-2.jsonl', 'ocsc_dev.jsonl']:
        path = DATA / name
        if not path.exists():
            continue
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        groups = defaultdict(list)
        for row in rows:
            if 1 <= row['duration_s'] <= 8 and normalize(row['ref']):
                groups[str(row['speaker'])].append(row)
        corpus = 'libri' if name.startswith('libri') else 'ocsc'
        for speaker in sorted(groups):
            ordered = sorted(groups[speaker], key=lambda r: hashlib.sha256(r['id'].encode()).hexdigest())
            for row in ordered[:4]:
                chosen.append(dict(row, corpus=corpus, source_manifest=name))
    assert chosen
    (OUT / 'pcm').mkdir(exist_ok=True)
    def convert(row):
        source = Path(row['file'])
        assert digest(source) == row['sha256'], source
        path = OUT / 'pcm' / (row['corpus'] + '_' + row['id'] + '.wav')
        subprocess.run([str(ROOT / 'english/tools/audio/ffmpeg.exe'), '-nostdin', '-v', 'error', '-y', '-i', str(source), '-ar', '16000', '-ac', '1', '-c:a', 'pcm_s16le', str(path)], check=True, capture_output=True)
        with wave.open(str(path), 'rb') as handle:
            assert (handle.getnchannels(), handle.getsampwidth(), handle.getframerate()) == (1, 2, 16000)
            pcm = handle.readframes(handle.getnframes())
        assert 16000 <= len(pcm) // 2 <= 128000
        return dict(row, pcm_file=str(path), pcm_sha256=hashlib.sha256(pcm).hexdigest(), pcm_samples=len(pcm)//2)
    with ThreadPoolExecutor(max_workers=4) as pool:
        fixed = list(pool.map(convert, chosen))
    path = OUT / 'SUBSET.jsonl'
    path.write_text(''.join(json.dumps(row) + '\n' for row in fixed), encoding='utf-8')
    print(json.dumps({'clips': len(fixed), 'corpora': sorted({r['corpus'] for r in fixed}), 'manifest_sha256': digest(path)}), flush=True)

def run(name):
    assert digest(DLL) == DLL_SHA
    path = MODELS[name]
    assert digest(path) == EXPECTED[name]
    raw = path.read_bytes()
    hdr = struct.unpack_from('<16I', raw)
    channels, exponent, _ = struct.unpack_from('<HbB', raw, hdr[6] + 4 * hdr[4])
    assert channels == 80
    manifest = OUT / 'SUBSET.jsonl'
    rows = [json.loads(line) for line in manifest.read_text(encoding='utf-8').splitlines()]
    dll = C.CDLL(str(DLL))
    dll.host_open.argtypes = [C.c_char_p]
    dll.host_open.restype = C.c_int
    dll.host_asr.argtypes = [C.POINTER(C.c_int16), C.c_int, C.c_char_p, C.c_int, C.POINTER(C.c_double)]
    rc = dll.host_open(str(path).encode('utf-8'))
    assert rc == 0, rc
    result = {'model': name, 'model_sha256': digest(path), 'model_bytes': len(raw), 'input_exponent': exponent, 'dll_sha256': DLL_SHA, 'subset_sha256': digest(manifest), 'records': []}
    log = OUT / (name + '.jsonl')
    try:
        with log.open('w', encoding='utf-8') as target:
            for index, row in enumerate(rows):
                with wave.open(row['pcm_file'], 'rb') as handle:
                    pcm_bytes = handle.readframes(handle.getnframes())
                assert hashlib.sha256(pcm_bytes).hexdigest() == row['pcm_sha256']
                pcm = np.frombuffer(pcm_bytes, dtype='<i2')
                text = C.create_string_buffer(1024)
                timings = (C.c_double * 3)()
                start = time.perf_counter()
                rc = dll.host_asr(pcm.ctypes.data_as(C.POINTER(C.c_int16)), len(pcm), text, len(text), timings)
                assert rc == 0, (row['id'], rc)
                hypothesis = text.value.decode('utf-8')
                record = {'id': row['id'], 'corpus': row['corpus'], 'speaker': row['speaker'], 'reference': row['ref'], 'hypothesis': hypothesis, 'pcm_sha256': row['pcm_sha256'], 'samples': len(pcm), 'ms': (time.perf_counter()-start)*1000, 'timings': list(timings), 'rc': rc, **edits(row['ref'], hypothesis)}
                target.write(json.dumps(record) + '\n')
                target.flush()
                result['records'].append(record)
                if index % 20 == 0:
                    print(name, index+1, '/', len(rows), flush=True)
    finally:
        dll.host_close()
        result['summary'] = {}
        for corpus in sorted({r['corpus'] for r in result['records']}):
            subset = [r for r in result['records'] if r['corpus']==corpus]
            totals = {key: sum(r[key] for r in subset) for key in ['errors','substitutions','deletions','insertions','reference_words','exact','samples']}
            totals.update(clips=len(subset), speakers=len({str(r['speaker']) for r in subset}), wer=100*totals['errors']/totals['reference_words'], total_ms=sum(r['ms'] for r in subset))
            result['summary'][corpus] = totals
        (OUT / (name + '.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result['summary']), flush=True)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', *MODELS])
    args = parser.parse_args()
    prepare() if args.action == 'prepare' else run(args.action)
