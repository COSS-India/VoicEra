FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    && rm -rf /var/lib/apt/lists/*

COPY apps/runtime/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY apps/__init__.py apps/__init__.py
COPY apps/runtime apps/runtime
COPY apps/providers apps/providers
COPY apps/telephony apps/telephony
COPY apps/pii apps/pii
COPY apps/storage apps/storage

ENV PYTHONPATH=/app
# One BLAS/OpenMP thread per process. numpy/OpenBLAS otherwise start a pool of
# one spinning thread per host core (48 on ace-h200) that burns CPU on every
# small resample/VAD call; the runtime's work is many small calls across many
# concurrent sessions, so the pool only adds contention. Measured: no change to
# latency at low load, and it removes a large share of CPU under 20+ calls.
ENV OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1
# Private NLTK root. NLTK refuses group/world-writable data dirs, so the
# bundled tree under /app/apps/runtime/nltk_data is not used. punkt_tab is
# required by Pipecat sentence splitting (pipecat/utils/string.py).
ENV NLTK_DATA=/usr/local/share/nltk_data
RUN mkdir -p "${NLTK_DATA}" \
    && chmod -R go-w "${NLTK_DATA}" \
    && python -c "import nltk; nltk.download('punkt_tab', download_dir='${NLTK_DATA}')" \
    && chmod -R go-w "${NLTK_DATA}" \
    && python -c "import nltk; nltk.data.path.insert(0, '${NLTK_DATA}'); nltk.data.find('tokenizers/punkt_tab')"

EXPOSE 7860

# No permessage-deflate: call audio is raw PCM, which does not compress, so the
# server spent ~3% of its CPU compressing it for nothing.
CMD ["uvicorn", "apps.runtime.app:app", "--host", "0.0.0.0", "--port", "7860", "--ws-per-message-deflate", "false"]
