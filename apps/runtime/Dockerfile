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

CMD ["uvicorn", "apps.runtime.app:app", "--host", "0.0.0.0", "--port", "7860"]
