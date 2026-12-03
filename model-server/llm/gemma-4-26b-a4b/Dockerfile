# Gemma 4 26B A4B on vLLM.
#
# A mixture-of-experts model: 25.2B parameters in total, about 3.8B active per
# token, so it answers about as fast as a 4B model while scoring far higher.
# Like the Qwen folder, there is no code here: vLLM already serves
# /v1/chat/completions, /v1/models and /health in the shape the gateway forwards.
FROM vllm/vllm-openai:v0.27.1

# vLLM 0.27.x ships Transformers 5.15, whose per-layer config view makes Gemma 4
# fail at startup ("'head_dim' is a per-layer attribute", vllm#51744). The fix
# (vllm#49797) is on main but not in 0.27.1, so pin the last working Transformers
# until a vLLM release includes it.
RUN python3 -m pip install --no-cache-dir 'transformers==5.14.1'

# SERVED_NAME must equal this folder's name and the models.yaml id, or vLLM
# answers 400 at call time (tests/test_llm_wiring.py checks it).
#
# MAX_NUM_SEQS and GPU_MEMORY_UTILIZATION below are documentation only:
# compose.model-server.yml always passes its own values (defaults 20 and 0.10),
# so set VLLM_MAX_NUM_SEQS=50 and VLLM_GPU_MEMORY_UTILIZATION=0.25 in .env.
ENV MODEL_ID=google/gemma-4-26B-A4B-it \
    SERVED_NAME=gemma-4-26b-a4b \
    PORT=8003 \
    MAX_MODEL_LEN=8192 \
    MAX_NUM_SEQS=50 \
    GPU_MEMORY_UTILIZATION=0.25

# Quantisation is set here, not in .env: compose does not pass
# VLLM_QUANTIZATION into the container, so an .env value never reaches vLLM.
# int8 weight-only is what the vLLM Gemma 4 recipe recommends for this model;
# 4-bit hurts the small expert dimensions of the MoE.
ENV VLLM_QUANTIZATION=int8_per_channel_weight_only

# --enable-auto-tool-choice --tool-call-parser gemma4: without these, requests
#   that carry tools fail or come back as plain text.
# --chat-template: the tool-calling template the recipe uses, shipped in the
#   vllm-openai image under /vllm-workspace/examples.
# --reasoning-parser gemma4: thinking is off unless a request enables it, but
#   if it ever turns on, the parser keeps the chain of thought out of TTS.
# --limit-mm-per-prompt.image 0: the model accepts images; voice never sends
#   any, so vLLM skips the vision encoder's memory.
# --enable-chunked-prefill: keeps time-to-first-token down with many calls.
ENV EXTRA_ARGS="--enable-auto-tool-choice --tool-call-parser gemma4 --chat-template /vllm-workspace/examples/tool_chat_template_gemma4.jinja --reasoning-parser gemma4 --limit-mm-per-prompt.image 0 --enable-chunked-prefill"

EXPOSE 8003
ENTRYPOINT ["sh", "-c", "exec vllm serve $MODEL_ID \
  --served-model-name $SERVED_NAME \
  --host 0.0.0.0 --port $PORT \
  --max-model-len $MAX_MODEL_LEN \
  --max-num-seqs $MAX_NUM_SEQS \
  --gpu-memory-utilization $GPU_MEMORY_UTILIZATION \
  ${VLLM_QUANTIZATION:+--quantization $VLLM_QUANTIZATION} \
  $EXTRA_ARGS"]
