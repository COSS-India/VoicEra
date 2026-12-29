# BhashaLID (~0.1B Conformer). CPU by default — utterance gate, not streaming ASR.
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 PORT=8004 BHASHALID_DEVICE=cpu

RUN apt-get update && apt-get install -y --no-install-recommends \
      libsndfile1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN grep -vE '^torch([=<>]|$)' requirements.txt > /tmp/req.txt \
 && pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch \
 && pip install --no-cache-dir -r /tmp/req.txt

COPY . .

EXPOSE 8004
CMD ["python", "server.py"]
