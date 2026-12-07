from pathlib import Path
EXP = Path("/root/aitoy/export")

# 1) citrinet.load_split: fall back to OCSC field manifest when LibriSpeech is absent.
p = EXP / "citrinet.py"
s = p.read_text()
old = '''def load_split(split="test-clean"):
    """-> list of (utt_id, flac_path, transcript lowercased)."""
    out = []
    root = LIBRI / split
    for trans in sorted(root.glob("*/*/*.trans.txt")):
'''
new = '''def load_split(split="test-clean"):
    """-> list of (utt_id, flac_path, transcript lowercased).

    Fallback for this GPU run: no LibriSpeech was uploaded, so serve the OCSC field
    manifests instead. dev-clean -> train split (calibration), test-clean -> test split.
    """
    root = LIBRI / split
    if not root.exists():
        import json
        field = DATA / "field"
        man = field / ("test_manifest.jsonl" if split == "test-clean" else "manifest.jsonl")
        want = "test" if split == "test-clean" else "train"
        out = []
        for line in open(man, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("split") != want:
                continue
            q = field / r["file"]
            out.append((q.stem, str(q), r["ref"].lower()))
        assert out, f"empty field fallback for {split}"
        return out
    out = []
    for trans in sorted(root.glob("*/*/*.trans.txt")):
'''
assert old in s, "load_split pattern not found"
if "Fallback for this GPU run" not in s:
    p.write_text(s.replace(old, new))
    print("patched citrinet.py")
else:
    print("citrinet.py already patched")

# 2) mmrt_quant REF_CLIPS: use three OCSC test clips instead of missing recordings/LibriSpeech.
p = EXP / "mmrt_quant.py"
s = p.read_text()
old = '''REF_CLIPS = [REC / "me-hello-world.wav", REC / "me-we-the-people.wav",
             DATA / "librispeech/LibriSpeech/test-clean/1089/134686/1089-134686-0000.flac"]
'''
new = '''def _field_ref_clips(n=3):
    import json
    out = []
    for line in open(DATA / "field/test_manifest.jsonl", encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        out.append(DATA / "field" / r["file"])
        if len(out) >= n:
            break
    assert out, "no field test clips"
    return out


REF_CLIPS = _field_ref_clips()
'''
assert old in s, "REF_CLIPS pattern not found"
if "_field_ref_clips" not in s:
    p.write_text(s.replace(old, new))
    print("patched mmrt_quant.py")
else:
    print("mmrt_quant.py already patched")
