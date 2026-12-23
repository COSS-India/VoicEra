# sanoTTS (CPU)

Tiny TTS from [ampixa/sanoTTS](https://huggingface.co/ampixa/sanoTTS). NumPy-only inference; voices download from Hugging Face into `SANOTTS_CACHE_DIR` on first use.

```bash
# In model-server/.env
COMPOSE_PROFILES=tts
TTS_MODEL=sanotts
```

All packaged voices/languages are exposed via `GET /v1/voices` and `GET /v1/languages`. Set `SANOTTS_THREADS` for CPU thread count (default 1).