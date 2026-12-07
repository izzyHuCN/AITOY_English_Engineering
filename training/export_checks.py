"""Read-only float/int8 export checks; no GPU/training."""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

PARTITION = 6 * 1024 * 1024


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def mmrt(path: Path) -> dict:
    data = path.read_bytes()
    h = struct.unpack_from("<16I", data)
    inp = h[4]
    tensor = struct.unpack_from("<Hbx", data, h[6] + 4 * inp)
    counts = {}
    for i in range(h[3]):
        off = h[7] + 28 * i
        if data[off] == 2:
            fmt = str(data[off + 9])
            counts[fmt] = counts.get(fmt, 0) + 1
    return {
        "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest().upper(),
        "magic_ok": h[0] == 0x54524D4D, "out_valid": h[10],
        "input_exponent": tensor[1], "feature_multiplier": 2 ** (-tensor[1]),
        "wfmt_counts": counts, "cb4_packed": counts.get("1", 0) > 0,
        "fits_6mib": len(data) <= PARTITION,
        "over_partition_bytes": max(0, len(data) - PARTITION),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--float", dest="float_model", type=Path)
    parser.add_argument("--int8", type=Path)
    parser.add_argument("--partition", type=int, default=PARTITION)
    parser.add_argument("--allow-over-partition", action="store_true")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "EXPORT_CHECKS.json")
    args = parser.parse_args()
    result = {"schema": "m31-asr-export-checks-v1", "partition_bytes": args.partition,
              "float": None, "int8": None, "reasons": []}
    if args.float_model and args.float_model.is_file():
        result["float"] = {"bytes": args.float_model.stat().st_size,
                           "sha256": sha(args.float_model),
                           "nonempty": args.float_model.stat().st_size > 0}
    else:
        result["reasons"].append("float checkpoint missing")
    if args.int8 and args.int8.is_file():
        info = mmrt(args.int8)
        info["research_only"] = not info["fits_6mib"]
        result["int8"] = info
        if not info["magic_ok"] or info["out_valid"] != 257:
            result["reasons"].append("int8 mmrt header/out_valid invalid")
        if not info["fits_6mib"] and not args.allow_over_partition:
            result["reasons"].append("int8 exceeds 6 MiB partition")
    else:
        result["reasons"].append("int8 model missing")
    result["passed"] = not result["reasons"]
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
