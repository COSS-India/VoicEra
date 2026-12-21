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
# Bundled at build time (apps/runtime/nltk_data/) so pipeline setup never blocks
# on a runtime download of NLTK's punkt_tab sentence tokenizer — see
# pipecat/utils/string.py's module docstring.
ENV NLTK_DATA=/app/apps/runtime/nltk_data
# NLTK refuses data from a directory other accounts can write to, and COPY keeps
# the checkout's permissions (a clone made under umask 0002 is group-writable),
# which cut every reply after its first fragment. Make it owner-writable only.
RUN chmod -R go-w /app/apps/runtime/nltk_data

EXPOSE 7860

CMD ["uvicorn", "apps.runtime.app:app", "--host", "0.0.0.0", "--port", "7860"]
