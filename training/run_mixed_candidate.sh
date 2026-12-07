#!/usr/bin/env bash
# Run inside a dedicated rented GPU instance after pinned source/data deployment.
set -euo pipefail
: "${AITOY_TRAIN_ROOT:?Pinned BabyTalk source root required}"
: "${AITOY_CHILD_TRAIN:?Verified child train manifest required}"
: "${AITOY_CHILD_DEV:?Speaker-independent child dev manifest required}"
: "${AITOY_LIBRI_TRAIN:?LibriSpeech train manifest required}"
: "${AITOY_LIBRI_DEV:?Speaker-independent adult dev manifest required}"
: "${AITOY_RUN_ROOT:?Dedicated output directory required}"
: "${AITOY_SHUTDOWN_HOOK:?Provider-specific stop command required}"
: "${AITOY_EXPORT_HOOK:?Verified export and evaluation command required}"
: "${AITOY_RETRIEVE_HOOK:?Artifact download and SHA verification command required}"
mkdir -p "$AITOY_RUN_ROOT"
cleanup() {
  status=$?
  trap - EXIT
  date -u > "$AITOY_RUN_ROOT/end.utc"
  printf '%s\n' "$status" > "$AITOY_RUN_ROOT/exit_code"
  "$AITOY_SHUTDOWN_HOOK" >> "$AITOY_RUN_ROOT/shutdown.log" 2>&1 || true
  exit "$status"
}
trap cleanup EXIT
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$AITOY_RUN_ROOT/gpu.csv"
# 500 steps is a first checkpoint, 4000 is the bounded first mixed-data candidate.
# No held-out test data is exposed to this process.
timeout --signal=TERM --kill-after=60s 5h \
  uv run --project "$AITOY_TRAIN_ROOT/train" \
  python -u "$(dirname "$0")/finetune_mixed.py" \
  --device cuda --steps 4000 --batch 24 --workers 8 \
  --weights field=0.7,libri=0.3 --eval-every 500 --ckpt-every 500 \
  2>&1 | tee "$AITOY_RUN_ROOT/train.log"
"$AITOY_EXPORT_HOOK" 2>&1 | tee "$AITOY_RUN_ROOT/export.log"
"$AITOY_RETRIEVE_HOOK" 2>&1 | tee "$AITOY_RUN_ROOT/retrieve.log"
# Cleanup stops compute after export/retrieval, or on any preceding failure.
# Provider hook must stop billing while retaining disk until recovery on failure.
