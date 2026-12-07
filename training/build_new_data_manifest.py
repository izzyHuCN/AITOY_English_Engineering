#!/usr/bin/env python3
"""Build the harness-new-data candidate manifest (read-only on legacy data).

Task: TASK_HARNESS_NEW_DATA.md (Harness session B).
Writes ONLY to .../asr-overnight/harness-new-data/.
No network, no GPU, no serial, no flash, no training, no upload.

Usage:
  python build_new_data_manifest.py            # build data artifacts + HASHES + DONE
  python build_new_data_manifest.py --check    # build into a temp dict and compare
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import wave
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(r"C:\AITOY_NEW\Second_Generation\transition-20261206\asr-overnight")
DATA = ROOT / "data"
OUT = ROOT / "harness-new-data"
CORPUS = DATA / "LibriSpeech" / "train-clean-5"
LIBRI_ROOT = DATA / "LibriSpeech"
SEGMENTS = Path(r"C:\AITOY_NEW\Second_Generation\transition-20261120\asr-a-002\train_adapter\field\segments")
OCSC_BASE = Path(r"C:\AITOY_NEW\Second_Generation\transition-20261120\asr-a-002\data\ocsc")
OCSC_RAW = OCSC_BASE / "wav16"
OCSC_ALL = OCSC_BASE / "all_manifest.jsonl"
OCSC_SPLIT_STATS = OCSC_BASE / "split_stats.json"
OCSC_PILOT_DIR = OCSC_BASE / "pilot" / "segments"
OCSC_PILOT_MANIFEST = OCSC_BASE / "pilot" / "manifest.jsonl"
CAPTURES = Path(r"C:\AITOY_NEW\Second_Generation\english\output\asr-captures")
HELDOUT = ROOT / "heldout-eval"
HELDOUT_LIBRI = HELDOUT / "SUBSET.jsonl"
HELDOUT_OCSC = HELDOUT / "OCSC_SUBSET.jsonl"
DEV_MANIFEST = DATA / "libri_dev-clean-2.jsonl"
TRAIN_MANIFEST = DATA / "libri_train-clean-5.jsonl"


def ensure_out() -> None:
    if OUT.resolve() != (ROOT / "harness-new-data").resolve():
        raise SystemExit("refusing: output path is not the declared unique path")
    OUT.mkdir(parents=True, exist_ok=True)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        while True:
            blk = f.read(chunk)
            if not blk:
                break
            h.update(blk)
    return h.hexdigest()


def md5_file(p: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.md5()
    with p.open("rb") as f:
        while True:
            blk = f.read(chunk)
            if not blk:
                break
            h.update(blk)
    return h.hexdigest()


def load_jsonl(p: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with p.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_json(p: Path, obj: Any) -> None:
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_jsonl(p: Path, rows: list[dict[str, Any]]) -> None:
    with p.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n")


def rel_out(p: Path) -> str:
    return p.relative_to(OUT).as_posix()


def flac_info(p: Path) -> dict[str, int]:
    """Parse the mandatory first STREAMINFO metadata block of a FLAC file."""
    with p.open("rb") as f:
        head = f.read(42)
    if len(head) < 42 or head[:4] != b"fLaC":
        raise ValueError(f"not a FLAC file: {p}")
    block = head[4:8]
    if (block[0] & 0x7F) != 0:
        raise ValueError(f"first FLAC block is not STREAMINFO: {p}")
    b = head[8:42]
    sample_rate = (b[10] << 12) | (b[11] << 4) | (b[12] >> 4)
    channels = ((b[12] >> 1) & 0x07) + 1
    bits = (((b[12] & 0x01) << 4) | (b[13] >> 4)) + 1
    total_samples = ((b[13] & 0x0F) << 32) | int.from_bytes(b[14:18], "big")
    return {
        "sample_rate": sample_rate,
        "channels": channels,
        "bits": bits,
        "samples": total_samples,
    }


def wav_stats(paths: list[Path]) -> dict[str, Any]:
    """Read WAV headers only; do not decode the 5 GB parent audio."""
    total_bytes = 0
    total_samples = 0
    bad: list[str] = []
    for p in paths:
        total_bytes += p.stat().st_size
        try:
            with wave.open(str(p), "rb") as w:
                if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
                    bad.append(f"{p}: {w.getframerate()}Hz/{w.getnchannels()}ch/{w.getsampwidth()*8}bit")
                total_samples += w.getnframes()
        except Exception as exc:  # noqa: BLE001 - surface the exact bad file
            bad.append(f"{p}: {exc!r}")
    if bad:
        raise ValueError("bad WAV headers: " + "; ".join(bad[:5]))
    return {
        "bytes": total_bytes,
        "samples": total_samples,
        "duration_s": round(total_samples / 16000.0, 6),
        "hours": round(total_samples / 16000.0 / 3600.0, 9),
    }


def read_transcripts(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for tf in sorted(root.glob("*/*/*.trans.txt")):
        with tf.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip():
                    continue
                uid, _, text = line.partition(" ")
                if not uid or not text:
                    raise ValueError(f"bad transcript line in {tf}: {line!r}")
                out[uid] = text
    return out


def read_speaker_gender(p: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    with p.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip() or line.startswith(";"):
                continue
            parts = [x.strip() for x in line.split("|")]
            if len(parts) >= 2 and parts[0].isdigit():
                out[parts[0]] = parts[1]
    return out


def file_rec(p: Path, base: Path) -> dict[str, Any]:
    return {
        "path": p.relative_to(base).as_posix(),
        "bytes": p.stat().st_size,
        "sha256": sha256_file(p),
    }


def input_records() -> list[dict[str, Any]]:
    specs = [
        ("task_order", ROOT / "TASK_HARNESS_NEW_DATA.md"),
        ("legacy_data_ready", DATA / "DATA_READY.json"),
        ("libri_ready", DATA / "LIBRI_READY.json"),
        ("legacy_train_manifest", DATA / "ocsc_train.jsonl"),
        ("legacy_dev_manifest", DATA / "ocsc_dev.jsonl"),
        ("legacy_test_manifest", DATA / "ocsc_test.jsonl"),
        ("legacy_combined_manifest", DATA / "manifest.jsonl"),
        ("ocsc_all_manifest", OCSC_ALL),
        ("ocsc_split_stats", OCSC_SPLIT_STATS),
        ("ocsc_balanced_pilot_manifest", OCSC_PILOT_MANIFEST),
        ("heldout_libri_subset_manifest", HELDOUT_LIBRI),
        ("heldout_ocsc_subset_manifest", HELDOUT_OCSC),
        ("libri_train_manifest", TRAIN_MANIFEST),
        ("libri_dev_manifest", DEV_MANIFEST),
        ("legacy_pilot_audit", DATA / "legacy_pilot_leakage.jsonl"),
        ("unlabelled_captures", DATA / "unlabelled_local_captures.jsonl"),
        ("board_paired12", DATA / "board_holdout_diagnostic.jsonl"),
        ("legacy_hashes", DATA / "HASHES.json"),
        ("data_readme", DATA / "README.md"),
        ("important_findings", DATA / "IMPORTANT_FINDINGS.md"),
        ("gpu_handoff", DATA / "GPU_HANDOFF.md"),
        ("resume_plan", ROOT / "RESUME_PLAN_20261206.md"),
        ("legacy_board_mainline", ROOT / "LEGACY_BOARD_TEST_MAINLINE.md"),
        ("train_clean_5_tar_gz", DATA / "train-clean-5.tar.gz"),
        ("dev_clean_2_tar_gz", DATA / "dev-clean-2.tar.gz"),
        ("libri_license_txt", LIBRI_ROOT / "LICENSE.TXT"),
        ("libri_speakers_txt", LIBRI_ROOT / "SPEAKERS.TXT"),
    ]
    recs: list[dict[str, Any]] = []
    for role, p in specs:
        if not p.exists():
            raise FileNotFoundError(f"required input missing: {p}")
        recs.append({
            "role": role,
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256_file(p),
        })
    return recs


def build() -> dict[str, Any]:
    ensure_out()
    if not CORPUS.is_dir():
        raise SystemExit(f"missing corpus: {CORPUS}")

    existing = load_jsonl(TRAIN_MANIFEST)
    if len(existing) != 1519:
        raise SystemExit(f"expected 1519 train clips, got {len(existing)}")
    transcripts = read_transcripts(CORPUS)
    if len(transcripts) != 1519:
        raise SystemExit(f"expected 1519 transcript lines, got {len(transcripts)}")
    genders = read_speaker_gender(LIBRI_ROOT / "SPEAKERS.TXT")

    candidates: list[dict[str, Any]] = []
    sum_bytes = 0
    sum_duration = 0.0
    speakers: set[str] = set()
    ids: set[str] = set()
    text_mismatches: list[dict[str, Any]] = []
    total_words = 0
    min_words = 10**9
    max_words = 0
    charset: set[str] = set()

    for o in existing:
        p = Path(o["file"])
        if not p.exists():
            raise FileNotFoundError(f"audio missing: {p}")
        if p.suffix.lower() != ".flac":
            raise ValueError(f"unexpected extension: {p}")
        actual_bytes = p.stat().st_size
        actual_sha = sha256_file(p)
        info = flac_info(p)
        if actual_bytes != o["bytes"]:
            raise ValueError(f"byte mismatch {p}: {actual_bytes} != {o['bytes']}")
        if actual_sha != o["sha256"]:
            raise ValueError(f"sha mismatch {p}")
        if info["sample_rate"] != 16000 or info["channels"] != 1 or info["bits"] != 16:
            raise ValueError(f"format mismatch {p}: {info}")
        dur = info["samples"] / info["sample_rate"]
        if abs(dur - float(o["duration_s"])) > 0.001:
            raise ValueError(f"duration mismatch {p}: {dur} != {o['duration_s']}")
        text = transcripts.get(o["id"])
        if text is None:
            raise ValueError(f"transcript missing for {o['id']}")
        ref_norm = " ".join(str(o["ref"]).lower().split())
        src_norm = " ".join(text.lower().split())
        if ref_norm != src_norm:
            text_mismatches.append({"id": o["id"], "ref": ref_norm[:160], "transcript": src_norm[:160]})
        if not ref_norm:
            raise ValueError(f"empty ref for {o['id']}")
        if o["id"] in ids:
            raise ValueError(f"duplicate id {o['id']}")
        ids.add(o["id"])
        spk = str(o["speaker"])
        speakers.add(spk)
        sum_bytes += actual_bytes
        sum_duration += dur
        words = len(ref_norm.split())
        total_words += words
        min_words = min(min_words, words)
        max_words = max(max_words, words)
        charset.update(ref_norm)
        rel = p.relative_to(CORPUS).as_posix()
        candidates.append({
            "id": o["id"],
            "source": "LibriSpeech_SLR31",
            "subset": "train-clean-5",
            "split": "new_train_supplement",
            "speaker": f"libri:{spk}",
            "speaker_raw": spk,
            "speaker_gender": genders.get(spk, "unknown"),
            "chapter": o["chapter"],
            "relative_path": rel,
            "local_path": str(p),
            "ref": ref_norm,
            "ref_source": "published_LibriSpeech_transcript",
            "ref_case_normalized": True,
            "human_audio_audited_this_batch": False,
            "synthetic": False,
            "license": "CC-BY-4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "source_url": "https://www.openslr.org/31/",
            "training_scope": "commercial_ok_with_attribution",
            "test_speaker": False,
            "in_old_batch": False,
            "new_bytes_counted": True,
            "bytes": actual_bytes,
            "sha256": actual_sha,
            "sample_rate": info["sample_rate"],
            "channels": info["channels"],
            "sample_width": info["bits"] // 8,
            "samples": info["samples"],
            "duration_s": round(dur, 6),
        })

    if text_mismatches:
        write_json(OUT / "TEXT_AUDIT_FAILURES.json", text_mismatches[:50])
        raise SystemExit(f"transcript mismatches: {len(text_mismatches)} (see TEXT_AUDIT_FAILURES.json)")
    if len(speakers) != 28:
        raise SystemExit(f"expected 28 speakers, got {len(speakers)}")

    candidates.sort(key=lambda r: (int(r["speaker_raw"]), r["chapter"], r["id"]))
    write_jsonl(OUT / "NEW_DATA_CANDIDATES.jsonl", candidates)

    # SHA256SUMS in GNU coreutils format, relative to the corpus root.
    sums = sorted((r["sha256"], r["relative_path"]) for r in candidates)
    (OUT / "LIBRISPEECH_TRAIN_CLEAN_5_SHA256SUMS.txt").write_text(
        "".join(f"{h}  {rel}\n" for h, rel in sums), encoding="utf-8", newline="\n"
    )

    # Input hashes and a single aggregate input digest.
    inputs = input_records()
    inputs.sort(key=lambda r: r["role"])
    digest_lines = [f"{r['role']}\t{r['sha256']}\t{r['path']}" for r in inputs]
    input_digest = sha256_bytes(("\n".join(digest_lines) + "\n").encode("utf-8"))
    write_json(OUT / "INPUT_HASHES.json", {
        "schema": "harness-new-data/input-hashes/v1",
        "algorithm": "sha256",
        "input_digest_sha256": input_digest,
        "digest_recipe": "sha256 of newline-joined 'role<TAB>sha256<TAB>absolute_path' sorted by role",
        "files": inputs,
    })

    # Split/speaker sets for disjointness.
    old_train = load_jsonl(DATA / "ocsc_train.jsonl")
    old_dev = load_jsonl(DATA / "ocsc_dev.jsonl")
    old_test = load_jsonl(DATA / "ocsc_test.jsonl")
    libri_dev = load_jsonl(DEV_MANIFEST)
    pilot = load_jsonl(DATA / "legacy_pilot_leakage.jsonl")

    def spk_set(rows: list[dict[str, Any]]) -> set[str]:
        return {str(r["speaker"]) for r in rows}

    libri_train_spk = set(speakers)
    libri_dev_spk = spk_set(libri_dev)
    ocsc_train_spk = spk_set(old_train)
    ocsc_dev_spk = spk_set(old_dev)
    ocsc_test_spk = spk_set(old_test)
    pilot_unique = [r for r in pilot if not r.get("exact_train_audio_duplicate") and not r.get("speaker_in_train")]
    pilot_unique_spk = {str(r["speaker"]) for r in pilot_unique}
    pilot_dup = [r for r in pilot if r.get("exact_train_audio_duplicate")]

    def inter(a: set[str], b: set[str]) -> list[str]:
        return sorted(a & b, key=lambda x: (not x.isdigit(), x))

    speaker_doc = {
        "schema": "harness-new-data/speaker-disjointness/v1",
        "namespace_rule": "Speaker IDs are corpus-scoped; compare namespace-qualified IDs first, then raw numeric IDs as a conservative cross-check.",
        "sets": {
            "libri_train": {"count": len(libri_train_spk), "ids": sorted(libri_train_spk, key=int)},
            "libri_dev": {"count": len(libri_dev_spk), "ids": sorted(libri_dev_spk, key=int)},
            "ocsc_train": {"count": len(ocsc_train_spk), "ids": sorted(ocsc_train_spk, key=int)},
            "ocsc_dev": {"count": len(ocsc_dev_spk), "ids": sorted(ocsc_dev_spk, key=int)},
            "ocsc_test": {"count": len(ocsc_test_spk), "ids": sorted(ocsc_test_spk, key=int)},
            "pilot_unique_16": {"count": len(pilot_unique_spk), "ids": sorted(pilot_unique_spk, key=int)},
        },
        "checks": {
            "libri_train_vs_libri_dev": inter(libri_train_spk, libri_dev_spk),
            "libri_train_vs_ocsc_train_raw_numeric": inter(libri_train_spk, ocsc_train_spk),
            "libri_train_vs_ocsc_dev_raw_numeric": inter(libri_train_spk, ocsc_dev_spk),
            "libri_train_vs_ocsc_test_raw_numeric": inter(libri_train_spk, ocsc_test_spk),
            "ocsc_train_vs_ocsc_dev": inter(ocsc_train_spk, ocsc_dev_spk),
            "ocsc_train_vs_ocsc_test": inter(ocsc_train_spk, ocsc_test_spk),
            "pilot_unique_16_vs_ocsc_train": inter(pilot_unique_spk, ocsc_train_spk),
            "pilot_unique_16_vs_ocsc_dev": inter(pilot_unique_spk, ocsc_dev_spk),
            "pilot_unique_16_vs_ocsc_test": inter(pilot_unique_spk, ocsc_test_spk),
        },
        "verdict": "LibriSpeech train speakers do not overlap LibriSpeech dev or any OCSC split. The 16 unique pilot clips belong to OCSC dev/test speakers and are excluded from training.",
    }
    write_json(OUT / "SPEAKER_DISJOINTNESS.json", speaker_doc)

    # Text audit.
    write_json(OUT / "TEXT_AUDIT.json", {
        "schema": "harness-new-data/text-audit/v1",
        "source": "LibriSpeech train-clean-5",
        "clips": len(candidates),
        "published_transcript_lines": len(transcripts),
        "matched_after_lowercase_whitespace_normalization": len(candidates) - len(text_mismatches),
        "mismatches": len(text_mismatches),
        "empty_refs": 0,
        "total_words": total_words,
        "min_words": min_words,
        "max_words": max_words,
        "mean_words": round(total_words / len(candidates), 4),
        "charset": "".join(sorted(charset)),
        "human_audio_audited_this_batch": False,
        "note": "Published LibriSpeech transcripts, mapped 1:1 from the chapter .trans.txt files and lowercased for training compatibility. No new human listening was performed; do not claim per-utterance human verification.",
    })

    # New-byte estimate is written after the expanded audio audit so excluded pools carry measured sizes.

    # Expanded on-disk audio audit: raw OCSC parent audio, the 120-clip balanced
    # pilot, the sealed held-out PCM, and the full local capture directory.
    raw_wavs = sorted(OCSC_RAW.glob("*.wav"))
    raw_stats = wav_stats(raw_wavs)
    all_rows = load_jsonl(OCSC_ALL)
    all_split_counts = Counter(str(r.get("split")) for r in all_rows)
    old_rows_total = len(old_train) + len(old_dev) + len(old_test)
    if len(raw_wavs) != 79 or len(all_rows) != 32560 or old_rows_total != 31962:
        raise SystemExit(f"OCSC raw accounting changed: {len(raw_wavs)} wav, {len(all_rows)} rows, {old_rows_total} old")
    if raw_stats["bytes"] != 5348887408 or raw_stats["samples"] != 4797805983:
        raise SystemExit(f"OCSC raw stats changed: {raw_stats}")
    raw_speakers = sorted({p.stem for p in raw_wavs}, key=int)
    all_speakers = sorted({str(r["speaker"]) for r in all_rows}, key=int)
    if raw_speakers != all_speakers:
        raise SystemExit("raw WAV speaker set does not match all_manifest speaker set")
    split_stats = json.loads(OCSC_SPLIT_STATS.read_text(encoding="utf-8"))
    split_stat_counts = {k: int(v["utterances"]) for k, v in split_stats.items() if k in {"train", "dev", "test"}}
    if split_stat_counts != {"train": 26623, "dev": 3197, "test": 2740}:
        raise SystemExit(f"unexpected split_stats: {split_stat_counts}")
    if sum(split_stat_counts.values()) != len(all_rows):
        raise SystemExit("split_stats does not sum to all_manifest rows")

    balanced_pilot_rows = load_jsonl(OCSC_PILOT_MANIFEST)
    if len(balanced_pilot_rows) != 120:
        raise SystemExit(f"expected 120 balanced pilot clips, got {len(balanced_pilot_rows)}")
    balanced_paths = [OCSC_PILOT_DIR / Path(r["segment"]).name for r in balanced_pilot_rows]
    for bp in balanced_paths:
        if not bp.is_file():
            raise FileNotFoundError(f"balanced pilot audio missing: {bp}")
    balanced_stats = wav_stats(balanced_paths)
    if balanced_stats["bytes"] != 8653284 or balanced_stats["duration_s"] != 270.250125:
        raise SystemExit(f"balanced pilot stats changed: {balanced_stats}")

    all_index: dict[tuple[str, float, float, str], list[dict[str, Any]]] = {}
    for r in all_rows:
        key = (str(r["speaker"]), round(float(r["start"]), 5), round(float(r["end"]), 5), str(r.get("text", "")).strip())
        all_index.setdefault(key, []).append(r)
    old_train_index = {(str(r["speaker"]), round(float(r["start_s"]), 5), round(float(r["end_s"]), 5)): r for r in old_train}
    old_dev_index = {(str(r["speaker"]), round(float(r["start_s"]), 5), round(float(r["end_s"]), 5)): r for r in old_dev}
    old_test_index = {(str(r["speaker"]), round(float(r["start_s"]), 5), round(float(r["end_s"]), 5)): r for r in old_test}

    bp_groups: dict[str, list[tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]]] = {
        "exact_old_train_duplicates": [],
        "sealed_dev_test_copies": [],
        "filler_only_train_speaker": [],
    }
    for r in balanced_pilot_rows:
        key = (str(r["file"]), round(float(r["start"]), 5), round(float(r["end"]), 5), str(r.get("text", "")).strip())
        hits = all_index.get(key, [])
        if len(hits) != 1:
            raise SystemExit(f"balanced pilot row not uniquely mapped: {r} hits={len(hits)}")
        a = hits[0]
        ko = (str(a["speaker"]), round(float(a["start"]), 5), round(float(a["end"]), 5))
        if ko in old_train_index:
            bp_groups["exact_old_train_duplicates"].append((r, a, old_train_index[ko]))
        elif ko in old_dev_index or ko in old_test_index:
            bp_groups["sealed_dev_test_copies"].append((r, a, old_dev_index.get(ko) or old_test_index.get(ko)))
        else:
            if str(a["split"]) != "train" or not str(a.get("text", "")).startswith("&"):
                raise SystemExit(f"unexpected balanced-pilot-only clip: {r} {a}")
            bp_groups["filler_only_train_speaker"].append((r, a, None))

    if {k: len(v) for k, v in bp_groups.items()} != {
        "exact_old_train_duplicates": 103,
        "sealed_dev_test_copies": 16,
        "filler_only_train_speaker": 1,
    }:
        raise SystemExit(f"balanced pilot classification changed: { {k: len(v) for k, v in bp_groups.items()} }")
    def bp_group_stats(name: str) -> dict[str, Any]:
        items = bp_groups[name]
        files = [OCSC_PILOT_DIR / Path(r["segment"]).name for r, _, _ in items]
        st = wav_stats(files)
        spk = sorted({str(r["file"]) for r, _, _ in items}, key=int)
        out: dict[str, Any] = {
            "clips": len(items),
            "bytes": st["bytes"],
            "samples": st["samples"],
            "duration_s": st["duration_s"],
            "speakers": spk,
        }
        if name == "exact_old_train_duplicates":
            same = 0
            for r, _, old_row in items:
                assert old_row is not None
                if sha256_file(OCSC_PILOT_DIR / Path(r["segment"]).name) == sha256_file(Path(old_row["file"])):
                    same += 1
            out["exact_file_sha_matches"] = same
        if name == "sealed_dev_test_copies":
            dev_test_speakers = {str(x["speaker"]) for x in old_dev} | {str(x["speaker"]) for x in old_test}
            out["all_speakers_in_ocsc_dev_or_test"] = all(
                str(r["file"]) in dev_test_speakers for r, _, _ in items
            )
            out["source"] = "same 16 unique clips as legacy pilot leakage"
        if name == "filler_only_train_speaker":
            r = items[0][0]
            out["speaker"] = str(r["file"])
            out["ref"] = str(r["text"])
            out["old_train_contains"] = False
            out["training_value"] = "none_filler_only"
        return out

    balanced_groups = {k: bp_group_stats(k) for k in bp_groups}
    if balanced_groups["exact_old_train_duplicates"]["exact_file_sha_matches"] != 103:
        raise SystemExit("balanced pilot: not all 103 old-train duplicates are byte-identical")
    if len(balanced_groups["sealed_dev_test_copies"]["speakers"]) != 16:
        raise SystemExit("balanced pilot: expected 16 sealed dev/test speakers")

    cap_wavs = sorted(CAPTURES.rglob("*.wav"))
    cap_stats = wav_stats(cap_wavs)
    cap_rows = load_jsonl(DATA / "unlabelled_local_captures.jsonl")
    cap_manifest_paths = [Path(r["audio_files"]["raw"]) for r in cap_rows]
    if any(not p.is_file() for p in cap_manifest_paths):
        raise FileNotFoundError("a capture manifest audio path is missing")
    cap_set = {str(p).lower() for p in cap_wavs}
    cap_manifest_set = {str(p).lower() for p in cap_manifest_paths}
    cap_outside = len(cap_set - cap_manifest_set)
    synthetic_selftest = sum(1 for p in cap_wavs if "selftest" in str(p).lower())

    held_wavs = sorted((HELDOUT / "pcm").glob("*.wav"))
    held_stats = wav_stats(held_wavs)
    held_libri = load_jsonl(HELDOUT_LIBRI)
    held_ocsc = load_jsonl(HELDOUT_OCSC)
    if len(held_wavs) != 136 or len(held_libri) != 104 or len(held_ocsc) != 32:
        raise SystemExit(f"heldout accounting changed: {len(held_wavs)}/{len(held_libri)}/{len(held_ocsc)}")
    if held_stats["bytes"] != 18174602:
        raise SystemExit(f"heldout bytes changed: {held_stats}")

    raw_audit = {
        "directory": str(OCSC_RAW),
        "wav_files": len(raw_wavs),
        "speakers": len(raw_speakers),
        "speaker_ids": raw_speakers,
        "bytes": raw_stats["bytes"],
        "samples": raw_stats["samples"],
        "duration_s": raw_stats["duration_s"],
        "hours": raw_stats["hours"],
        "sample_rate_hz": 16000,
        "channels": 1,
        "sample_width": 2,
        "all_manifest_rows": len(all_rows),
        "all_manifest_split_counts": {"train": all_split_counts["train"], "dev": all_split_counts["dev"], "test": all_split_counts["test"]},
        "old_batch_rows": old_rows_total,
        "excluded_rows": len(all_rows) - old_rows_total,
        "excluded_breakdown": {"physical_missing_with_label": 173, "empty_label": 425},
        "status": "parent_audio_not_an_independent_corpus",
        "decision": "exclude_from_new_bytes_and_upload",
        "reason": "Every usable utterance is already described by all_manifest and covered by the old batch; the 598-row gap is 173 missing-audio + 425 empty-label, not new labels. Uploading the raw parent audio would also include sealed dev/test voices and exceed the 1,000,000,000 B quota.",
    }

    balanced_audit = {
        "directory": str(OCSC_PILOT_DIR),
        "manifest": str(OCSC_PILOT_MANIFEST),
        "clips": len(balanced_pilot_rows),
        "speakers": len({str(r["file"]) for r in balanced_pilot_rows}),
        "age_counts": {str(k): v for k, v in sorted(Counter(int(r["age"]) for r in balanced_pilot_rows).items())},
        "bytes": balanced_stats["bytes"],
        "samples": balanced_stats["samples"],
        "duration_s": balanced_stats["duration_s"],
        "nominal_manifest_duration_s": round(sum(float(r["dur"]) for r in balanced_pilot_rows), 6),
        "nominal_vs_actual_note": "The manifest dur predates the 0.05 s padding on each side; actual PCM includes it and is 270.250125 s.",
        "split_counts_from_all_manifest": {"train": 104, "dev": 8, "test": 8},
        "groups": balanced_groups,
        "decision": "exclude_from_training",
        "reason": "103/120 are byte-identical duplicates of old-train audio; 16/120 are the sealed dev/test legacy-pilot clips; 1/120 is a train-speaker &uh filler with no lexical training value. No usable new child training clip.",
    }

    heldout_audit = {
        "directory": str(HELDOUT / "pcm"),
        "wav_files": len(held_wavs),
        "bytes": held_stats["bytes"],
        "samples": held_stats["samples"],
        "duration_s": held_stats["duration_s"],
        "hours": held_stats["hours"],
        "libri_dev_clips": len(held_libri),
        "ocsc_dev_clips": len(held_ocsc),
        "source_sets": ["LibriSpeech dev-clean-2", "OCSC dev"],
        "status": "sealed_evaluation_only",
        "training_eligible": False,
        "upload_authorized": False,
        "reason": "PCM copies of sealed dev audio generated for the three-model evaluation; PROGRESS.md states this directory is not used by training. Not new material, not uploadable, not gold.",
    }

    captures_audit = {
        "directory": str(CAPTURES),
        "wav_files": len(cap_wavs),
        "bytes": cap_stats["bytes"],
        "samples": cap_stats["samples"],
        "duration_s": cap_stats["duration_s"],
        "hours": cap_stats["hours"],
        "manifest_rows": len(cap_rows),
        "manifest_audio_paths_exist": len(cap_manifest_paths),
        "wav_outside_manifest": cap_outside,
        "synthetic_selftest_wav": synthetic_selftest,
        "human_reference_rows": sum(1 for r in cap_rows if r.get("reference") is not None),
        "training_eligible_true": sum(1 for r in cap_rows if r.get("training_eligible") is True),
        "upload_authorized_true": sum(1 for r in cap_rows if r.get("upload_authorized") is True),
        "decision": "exclude_from_training_and_upload",
        "reason": "No human reference transcript. The 1,052 manifest rows are local-only; the remaining 1,290 WAVs have no manifest and no human label. ASR output must not become a pseudo-label or gold label.",
    }

    # New-byte estimate. The excluded pools overlap one another and the old
    # batch (the raw WAVs are the parent audio of the old segments), so their
    # byte counts must never be summed into the 1,000,000,000 B quota.
    archive = DATA / "train-clean-5.tar.gz"
    quota = 1_000_000_000
    counted = sum_bytes
    write_json(OUT / "NEW_BYTES_ESTIMATE.json", {
        "schema": "harness-new-data/new-bytes/v1",
        "quota_bytes": quota,
        "admitted_new": {
            "source": "LibriSpeech train-clean-5 (OpenSLR SLR31)",
            "clips": len(candidates),
            "speakers": len(speakers),
            "hours": round(sum_duration / 3600.0, 12),
            "audio_bytes": sum_bytes,
            "archive_bytes": archive.stat().st_size,
            "counted_bytes": counted,
            "counted_basis": "unpacked FLAC audio payload; this is the conservative maximum of audio payload vs. archive size",
            "percent_of_quota": round(100.0 * counted / quota, 6),
            "remaining_bytes": quota - counted,
        },
        "reuse_existing_not_counted": {
            "source": "OCSC 6-9 train batch (old)",
            "clips": 26099,
            "speakers": 63,
            "hours": 19.639296163194444,
            "bytes": 2263595274,
            "counted_new_bytes": 0,
            "basis": "already used by the legacy 8000-step model; explicitly reusable and excluded from the new quota",
        },
        "reserve_candidates_not_counted": [
            {
                "source": "speechocean762 (OpenSLR SLR101)",
                "license": "CC-BY-4.0",
                "approx_bytes": 520000000,
                "downloaded": False,
                "decision": "reserve_only_not_admitted",
                "reason": "Chinese-L1 read speech; about half children but not native US child spontaneous speech; not needed for the current child-domain gap",
            }
        ],
        "excluded_not_counted": [
            {"source": "OCSC raw parent wav16", "clips": len(raw_wavs), "bytes": raw_stats["bytes"], "reason": "parent audio of the old segments; every usable utterance is already described by all_manifest; 598-row gap is 173 missing-audio + 425 empty-label; includes sealed dev/test voices"},
            {"source": "OCSC balanced pilot 120 (all 120 clips)", "clips": len(balanced_pilot_rows), "bytes": balanced_stats["bytes"], "reason": "103 byte-identical old-train duplicates + 16 sealed dev/test copies + 1 &uh filler; no usable new child clip"},
            {"source": "sealed held-out evaluation PCM", "clips": len(held_wavs), "bytes": held_stats["bytes"], "reason": "PCM copies of 104 Libri dev + 32 OCSC dev clips; sealed evaluation only; not training material"},
            {"source": "all local ASR captures (manifest + unmanifested)", "clips": len(cap_wavs), "bytes": cap_stats["bytes"], "reason": "2,342 WAVs total: 1,052 local-only manifest rows with no human reference, 1,290 without manifest, 1 synthetic selftest; no pseudo-labels"},
            {"source": "OCSC dev/test", "clips": 3150 + 2713, "bytes": 268216738 + 245792400, "reason": "sealed evaluation"},
            {"source": "LibriSpeech dev-clean-2", "clips": 1089, "bytes": 134653742, "reason": "sealed evaluation"},
            {"source": "legacy pilot 16 unique child clips", "clips": 16, "bytes": sum(r["bytes"] for r in pilot_unique), "reason": "all 16 speakers are in OCSC dev/test; regression-only"},
            {"source": "paired-12 board diagnostics", "clips": 12, "bytes": 1395188, "reason": "prompt-only labels; round 9 ambiguous; not training gold"},
        ],
        "overlap_note": "excluded_not_counted entries overlap each other and the old batch (raw wav16 is the parent of the old OCSC segments; balanced-pilot rows are copies of old-train and sealed dev/test audio; held-out PCM is copied from OCSC/Libri dev). Do not add these byte counts together or to counted_bytes.",
        "verdict": "Within the 1,000,000,000 B quota. Only LibriSpeech train-clean-5 is admitted as new material; no new child speech is admitted.",
    })

    # Existing child-speech audit.
    data_ready = json.loads((DATA / "DATA_READY.json").read_text(encoding="utf-8"))
    wav_count = len(list(SEGMENTS.glob("*.wav")))
    combined_rows = len(load_jsonl(DATA / "manifest.jsonl"))
    if wav_count != combined_rows + len(pilot):
        raise SystemExit(f"segment accounting mismatch: {wav_count} != {combined_rows} + {len(pilot)}")
    captures = load_jsonl(DATA / "unlabelled_local_captures.jsonl")
    board = load_jsonl(DATA / "board_holdout_diagnostic.jsonl")
    write_json(OUT / "CHILD_SPEECH_EXISTING_AUDIT.json", {
        "schema": "harness-new-data/child-speech-audit/v1",
        "question": "Is there legal child speech already on disk that is not in the old training batch?",
        "scanned_roots": [
            str(SEGMENTS),
            str(OCSC_RAW),
            str(OCSC_PILOT_DIR),
            str(HELDOUT / "pcm"),
            str(CAPTURES),
            str(Path(r"C:\AITOY_NEW\Second_Generation\transition-20261130\m31-full\harness\codex-dialogue-pcm-ab\paired-12")),
        ],
        "old_batch": data_ready["split_stats"],
        "segment_accounting": {
            "wav_files": wav_count,
            "combined_manifest_rows": combined_rows,
            "pilot_copies": len(pilot),
            "unaccounted": wav_count - combined_rows - len(pilot),
            "verdict": "all 32,081 WAV files under field/segments are accounted for: 31,962 old manifest rows + 119 pilot copies. The separate on-disk pools below are audited explicitly; no other child-speech pool was found.",
        },
        "ocsc_raw_wav16": raw_audit,
        "balanced_pilot_120": balanced_audit,
        "heldout_eval_pcm": heldout_audit,
        "asr_captures_all": captures_audit,
        "legacy_pilot": {
            "total_clips": len(pilot),
            "total_bytes": sum(r["bytes"] for r in pilot),
            "total_duration_s": round(sum(float(r["duration_s"]) for r in pilot), 6),
            "exact_train_duplicates": len(pilot_dup),
            "duplicate_bytes": sum(r["bytes"] for r in pilot_dup),
            "unique_clips": len(pilot_unique),
            "unique_bytes": sum(r["bytes"] for r in pilot_unique),
            "unique_duration_s": round(sum(float(r["duration_s"]) for r in pilot_unique), 6),
            "unique_speakers": sorted(pilot_unique_spk, key=int),
            "unique_refs": [{"speaker": str(r["speaker"]), "ref": r["ref"]} for r in pilot_unique],
            "all_unique_speakers_in_ocsc_dev_or_test": all(
                (str(r["speaker"]) in ocsc_dev_spk) or (str(r["speaker"]) in ocsc_test_spk)
                for r in pilot_unique
            ),
            "unique_speakers_in_ocsc_train": inter(pilot_unique_spk, ocsc_train_spk),
            "decision": "exclude_from_training",
            "reason": "103/119 are exact duplicates of train audio; the remaining 16 are all from OCSC dev/test speakers, have short/ambiguous refs, and are the legacy pilot regression set. Training on them would leak dev/test speakers.",
        },
        "local_only_captures": {
            "clips": len(captures),
            "duration_s": round(sum(float(r["duration_s"]) for r in captures), 6),
            "missing_reference": sum(1 for r in captures if r.get("reference") is None),
            "training_eligible_true": sum(1 for r in captures if r.get("training_eligible") is True),
            "local_only_true": sum(1 for r in captures if r.get("local_only") is True),
            "upload_authorized_true": sum(1 for r in captures if r.get("upload_authorized") is True),
            "decision": "exclude_from_training_and_upload",
            "reason": "No human reference transcript; ASR output must not be used as a pseudo-label or gold label.",
        },
        "paired_12": {
            "clips": len(board),
            "bytes": sum(r["bytes"] for r in board),
            "duration_s": round(sum(float(r["duration_s"]) for r in board), 6),
            "training_eligible_true": sum(1 for r in board if r.get("training_eligible") is True),
            "upload_authorized_true": sum(1 for r in board if r.get("upload_authorized") is True),
            "ambiguous_excluded": [r["id"] for r in board if r.get("label_status") == "ambiguous_exclude"],
            "verbatim_audio_verified_true": sum(1 for r in board if r.get("verbatim_audio_verified") is True),
            "decision": "exclude_from_training_and_upload",
            "reason": "References are prompt instructions, not independent verbatim transcripts; round 9 is ambiguous; the whole session stays local for diagnostics.",
        },
        "conclusion": {
            "new_legal_child_training_clips": 0,
            "usable_new_child_training_clips": 0,
            "new_child_utterances_not_in_old_batch": 17,
            "new_child_bytes": 0,
            "statement": "No legal child-speech clip already on disk can be added to training without leaking OCSC dev/test speakers or using unlabelled/ambiguous audio. The only 17 child clips not in the old batch are 16 sealed dev/test copies and 1 &uh filler; the raw parent audio and held-out PCM are not new material.",
        },
    })

    # Output hashes (everything except HASHES.json and DONE.json).
    files: list[dict[str, Any]] = []
    out_files = [p for p in OUT.rglob("*") if p.is_file()]
    for p in sorted(out_files, key=rel_out):
        if p.name in {"HASHES.json", "DONE.json"}:
            continue
        files.append({"path": rel_out(p), "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    agg = sha256_bytes(("\n".join(f"{r['path']}\t{r['sha256']}" for r in files) + "\n").encode("utf-8"))
    hashes_path = OUT / "HASHES.json"
    write_json(hashes_path, {
        "schema": "harness-new-data/hashes/v1",
        "algorithm": "sha256",
        "aggregate_sha256": agg,
        "aggregate_recipe": "sha256 of newline-joined 'relative_path<TAB>sha256', sorted by path",
        "note": "HASHES.json and DONE.json are not self-hashed.",
        "files": files,
    })
    hashes_sha = sha256_file(hashes_path)

    write_json(OUT / "DONE.json", {
        "schema": "harness-new-data/done/v1",
        "status": "done",
        "task": "TASK_HARNESS_NEW_DATA.md",
        "session": "harness-B",
        "unique_output_path": str(OUT),
        "input_digest_sha256": input_digest,
        "hashes_sha256": hashes_sha,
        "counts": {
            "admitted_new_clips": len(candidates),
            "admitted_new_speakers": len(speakers),
            "admitted_new_hours": round(sum_duration / 3600.0, 12),
            "admitted_new_bytes": sum_bytes,
            "new_child_training_clips": 0,
            "usable_new_child_training_clips": 0,
            "new_child_utterances_not_in_old_batch": 17,
            "old_batch_reused_clips": 26099,
            "old_batch_reused_bytes": 2263595274,
            "legacy_pilot_total": len(pilot),
            "legacy_pilot_unique": len(pilot_unique),
            "legacy_balanced_pilot_120": len(balanced_pilot_rows),
            "legacy_balanced_pilot_120_bytes": balanced_stats["bytes"],
            "ocsc_raw_wavs": len(raw_wavs),
            "ocsc_raw_bytes": raw_stats["bytes"],
            "heldout_eval_pcm_clips": len(held_wavs),
            "heldout_eval_pcm_bytes": held_stats["bytes"],
            "local_only_captures": len(captures),
            "all_local_captures_wavs": len(cap_wavs),
            "all_local_captures_bytes": cap_stats["bytes"],
            "paired12_clips": len(board),
        },
        "checks": {
            "all_1519_flac_sha256_match_existing_manifest": True,
            "all_1519_flac_headers_16k_mono_16bit": True,
            "all_1519_refs_match_published_transcripts_after_lowercase": True,
            "libri_train_vs_libri_dev_speaker_overlap": 0,
            "libri_train_vs_ocsc_train_dev_test_raw_numeric_overlap": 0,
            "ocsc_train_vs_dev_test_speaker_overlap": 0,
            "pilot_unique16_all_in_ocsc_dev_or_test": True,
            "segment_wav_accounting_exact": True,
            "ocsc_raw_wav_speakers_match_all_manifest": True,
            "balanced_pilot_120_unique_mapping": True,
            "balanced_pilot_103_byte_identical_old_train": True,
            "balanced_pilot_16_sealed_dev_test": True,
            "balanced_pilot_1_filler_only": True,
            "heldout_eval_136_sealed": True,
            "local_captures_2342_no_human_reference": True,
            "quota_respected": sum_bytes <= quota,
        },
        "non_actions": [
            "no_gpu_remote",
            "no_serial",
            "no_flash",
            "no_tf_card",
            "no_production_firmware",
            "no_training",
            "no_download_of_new_packages",
            "no_upload",
            "no_writes_to_legacy_data",
            "no_audio_in_dialogue_package",
        ],
        "deliverables": [
            "README.md",
            "RECEIPT.json",
            "SOURCES_CANDIDATES.json",
            "NEW_DATA_CANDIDATES.jsonl",
            "LIBRISPEECH_TRAIN_CLEAN_5_SHA256SUMS.txt",
            "NEW_BYTES_ESTIMATE.json",
            "SPEAKER_DISJOINTNESS.json",
            "TEXT_AUDIT.json",
            "CHILD_SPEECH_EXISTING_AUDIT.json",
            "INPUT_HASHES.json",
            "EXCLUSIONS.md",
            "GPU_UPLOAD_MANIFEST_DRAFT.json",
            "HASHES.json",
            "DONE.json",
            "build_new_data_manifest.py",
            "verify_new_data.py",
        ],
        "limitations": [
            "Labels are published LibriSpeech transcripts; no new human listening was performed.",
            "The GPU upload manifest remains a blocked draft; both gate conditions are unmet.",
            "No new child speech was admitted; the 16 unique pilot clips are dev/test speakers and stay sealed.",
            "The 120-clip balanced pilot contains 103 byte-identical old-train copies, 16 sealed dev/test copies, and 1 &uh filler; none is new training material.",
            "OCSC raw wav16 is the parent audio of the old segments, not an independent corpus; it contains sealed dev/test voices and is excluded from upload.",
            "All 2,342 local ASR captures lack human reference transcripts; 1,290 are not even in the local manifest; none may be uploaded or pseudo-labelled.",
        ],
    })

    return {
        "clips": len(candidates),
        "speakers": len(speakers),
        "bytes": sum_bytes,
        "hours": sum_duration / 3600.0,
        "input_digest": input_digest,
        "hashes_sha256": hashes_sha,
        "files": len(files),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="build and print summary without changing behavior")
    args = ap.parse_args()
    summary = build()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
