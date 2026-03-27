#!/bin/bash
set -e

# Propagate SIGTERM/SIGINT to both child processes so Docker stop is clean
_shutdown() {
  echo "Shutting down..."
  kill "$UVICORN_PID" 2>/dev/null || true
  kill "$VLLM_PID" 2>/dev/null || true
  wait "$UVICORN_PID" 2>/dev/null || true
  wait "$VLLM_PID" 2>/dev/null || true
  exit 0
}
trap _shutdown SIGTERM SIGINT

echo "Starting vLLM inference server..."
python -m vllm.entrypoints.openai.api_server \
  --model "${VLLM_MODEL:-Qwen/Qwen2-VL-7B-Instruct}" \
  --dtype auto \
  --max-model-len "${VLLM_MAX_MODEL_LEN:-16384}" \
  --gpu-memory-utilization "${VLLM_GPU_UTIL:-0.90}" \
  --port 8000 \
  --served-model-name "${VLLM_MODEL_NAME:-qwen2-vl-7b-instruct}" &

VLLM_PID=$!

echo "Waiting for vLLM to be ready..."
VLLM_READY=0
for i in $(seq 1 90); do
  if curl -sf http://localhost:8000/health > /dev/null 2>&1; then
    echo "vLLM is ready after $((i * 2))s"
    VLLM_READY=1
    break
  fi
  # Check if the vLLM process died (OOM, bad model path, CUDA error, etc.)
  if ! kill -0 $VLLM_PID 2>/dev/null; then
    echo "ERROR: vLLM process died unexpectedly. Check model path and GPU memory."
    exit 1
  fi
  sleep 2
done

if [ $VLLM_READY -eq 0 ]; then
  echo "ERROR: vLLM did not become ready within 180 seconds."
  kill $VLLM_PID 2>/dev/null || true
  exit 1
fi

echo "Starting FastAPI director service..."
uvicorn main:app --host 0.0.0.0 --port 8080 --workers 1 &
UVICORN_PID=$!

# Wait for either process to exit, then shut both down
wait -n "$VLLM_PID" "$UVICORN_PID" 2>/dev/null || true
echo "A child process exited — shutting down."
kill "$VLLM_PID" 2>/dev/null || true
kill "$UVICORN_PID" 2>/dev/null || true
