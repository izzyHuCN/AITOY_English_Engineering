from pathlib import Path
p = Path("/root/aitoy/train/finetune.py")
s = p.read_text()
old = '    keep = [i for i, r in enumerate(refs) if r]\n    return 100 * jiwer.wer([refs[i] for i in keep], [hyps[i] for i in keep])'
new = '    keep = [i for i, r in enumerate(refs) if r]\n    if not keep:\n        return float("nan")\n    return 100 * jiwer.wer([refs[i] for i in keep], [hyps[i] for i in keep])'
assert old in s, "pattern not found"
p.write_text(s.replace(old, new))
print("patched")
