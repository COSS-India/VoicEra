# Indic Tiny TTS Tamil (CPU)

Tiny Tamil TTS from [sulabhkatiyar/indic-tiny-tts-tamil](https://huggingface.co/sulabhkatiyar/indic-tiny-tts-tamil). ONNX Runtime on CPU; `fetch.sh` downloads the snapshot into `models/tamil`.

```bash
# In model-server/.env
COMPOSE_PROFILES=tts
TTS_MODEL=indic-tiny-tts
```

Voices: `female` (default) and `male`. Language: `ta`. Audio is 24 kHz mono. Set `INDIC_TINY_TTS_THREADS` for CPU thread count (default 1).
