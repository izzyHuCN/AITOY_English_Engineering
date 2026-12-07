#!/bin/bash
set -euo pipefail
cd /root/aitoy
echo "[stage] $(date -u) start"
gzip -t field.tar.gz
echo "[stage] gzip ok"
mkdir -p data
tar -xzf field.tar.gz -C data
echo "[stage] extracted: $(find data/field/segments -name '*.wav' | wc -l) wavs"
# wait for an already-running uv sync (started separately) to finish
while pgrep -f '/root/.local/bin/uv sync' >/dev/null 2>&1; do sleep 5; done
echo "[stage] previous uv sync done"
cd /root/aitoy/train
/root/.local/bin/uv sync --python 3.12
echo "[stage] uv sync train done"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
PYTHONUNBUFFERED=1 /root/.local/bin/uv run finetune.py --device cuda --steps 4000 --batch 24 --workers 8 --weights field=1.0 --eval-every 500 --ckpt-every 500 > /root/aitoy/train.log 2>&1
echo "[stage] TRAIN_DONE $(date -u)" >> /root/aitoy/train.log
