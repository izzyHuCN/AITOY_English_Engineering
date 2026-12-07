"""Read-only MMRT header/layout audit; no GPU and no model execution."""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

PARTITION = 6 * 1024 * 1024


def inspect(path: Path) -> dict:
    data = path.read_bytes()
    header = struct.unpack_from("<16I", data)
    inp = header[4]
    tensor = struct.unpack_from("<Hbx", data, header[6] + 4 * inp)
    counts = {}
    for index in range(header[3]):
        offset = header[7] + 28 * index
        if data[offset] == 2:
            fmt = str(data[offset + 9])
            counts[fmt] = counts.get(fmt, 0) + 1
    return {
        "path": path.as_posix(),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest().upper(),
        "magic_ok": header[0] == 0x54524D4D,
        "version": header[1],
        "out_valid": header[10],
        "input_exponent": tensor[1],
        "feature_multiplier": 2 ** (-tensor[1]),
        "conv1x1_wfmt_counts": counts,
        "fits_6mib_partition": len(data) <= PARTITION,
        "over_partition_bytes": max(0, len(data) - PARTITION),
        "cb4_packed": counts.get("1", 0) > 0,
        "quantization_claim": "int8" if not counts.get("1", 0) else "cb4_claim",
        "header_hex": data[:64].hex(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "MODEL_LAYOUT.json")
    args = parser.parse_args()
    rows = [inspect(path) for path in args.models]
    out = {"schema": "m31-mmrt-layout-audit-v1", "models": rows}
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
