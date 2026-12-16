# BhashaLID (LID slot)

Spoken language identification for Indian languages (23 labels). Weights from
[`Framewise/BhashaLID`](https://huggingface.co/Framewise/BhashaLID); serving kit:
[`Framewise-AI/BhashaLID`](https://github.com/Framewise-AI/BhashaLID).

## Deploy

```bash
# from model-server/
./lid/bhashalid/fetch.sh
# in .env:
#   COMPOSE_PROFILES=…,lid
#   LID_MODEL=bhashalid
```

CPU by default (`BHASHALID_DEVICE=cpu`). Optional CUDA if the image is rebuilt
with a CUDA torch wheel and `BHASHALID_DEVICE=cuda`.

## API

| Route | Role |
|-------|------|
| `GET /health` | readiness |
| `POST /v1/audio/lid` | multipart `audio` (WAV) → `{language, score, duration_seconds, inference_time_ms, …}` |

Gateway: `POST http://localhost:8100/v1/audio/lid`.
