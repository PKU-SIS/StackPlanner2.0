#!/usr/bin/env bash
# Reference only: run separately in the MODEL service's own environment.
# No existing model service address is supplied by this repository.
set -euo pipefail
: "${MODEL_DIR:?Set MODEL_DIR to the tested Qwen3.8-27B weight directory}"
: "${MODEL_BIND_HOST:?Set MODEL_BIND_HOST to your intended listening interface}"
export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-3,5}"
export VLLM_PLUGINS=""
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
exec vllm serve "$MODEL_DIR" \
  --served-model-name qwen3.8-27b \
  --host "$MODEL_BIND_HOST" \
  --port "${MODEL_PORT:-8075}" \
  --tensor-parallel-size 2 \
  --reasoning-parser qwen3 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_xml \
  --enable-prefix-caching \
  --mamba-cache-mode align \
  --enable-chunked-prefill \
  --max-model-len 262144
