FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    && rm -rf /var/lib/apt/lists/*

COPY apps/runtime/requirements.txt apps/runtime/constraints.txt ./
# constraints.txt pins every package to what is running; see that file.
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt

COPY apps/__init__.py apps/__init__.py
COPY apps/runtime apps/runtime
COPY apps/providers apps/providers
COPY apps/telephony apps/telephony

ENV PYTHONPATH=/app
# One BLAS/OpenMP thread per process. numpy/OpenBLAS otherwise start a pool of
# one spinning thread per host core (48 on ace-h200) that burns CPU on every
# small resample/VAD call; the runtime's work is many small calls across many
# concurrent sessions, so the pool only adds contention. Measured: no change to
# latency at low load, and it removes a large share of CPU under 20+ calls.
ENV OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1
# Bundled at build time (apps/runtime/nltk_data/) so pipeline setup never blocks
# on a runtime download of NLTK's punkt_tab sentence tokenizer — see
# pipecat/utils/string.py's module docstring.
ENV NLTK_DATA=/app/apps/runtime/nltk_data
# NLTK refuses data from a directory other accounts can write to, and COPY keeps
# the checkout's permissions (a clone made under umask 0002 is group-writable),
# which cut every reply after its first fragment. Make it owner-writable only.
RUN chmod -R go-w /app/apps/runtime/nltk_data

EXPOSE 7860

# No permessage-deflate: call audio is raw PCM, which does not compress, so the
# server spent ~3% of its CPU compressing it for nothing.
CMD ["uvicorn", "apps.runtime.app:app", "--host", "0.0.0.0", "--port", "7860", "--ws-per-message-deflate", "false"]
