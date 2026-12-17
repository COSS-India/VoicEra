FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY apps/api/requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock

COPY apps/api/ .
COPY apps/__init__.py apps/__init__.py
COPY apps/providers apps/providers
COPY apps/telephony apps/telephony
COPY apps/pii apps/pii
COPY apps/storage apps/storage

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
