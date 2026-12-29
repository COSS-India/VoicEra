# Load-testing the runtime without the models

An isolated copy of the app stack (API, runtime replicas behind nginx, database,
Redis) with STT, TTS and the LLM replaced by instant stand-ins
(`model-server/tests/mock_models.py`). Whatever limits the calls is the runtime,
the API or the box, never a model. The stand-ins speak Bodhan's protocols and
the local Gemma/Nemotron ones.

Use a checkout that is only for this; it gets its own `.env`.

```bash
git clone -b perf/call-concurrency https://github.com/COSS-India/VoicEra.git voicera-loadtest
cd voicera-loadtest
cp .env.example .env
for k in SECRET_KEY MONGODB_PASSWORD REDIS_PASSWORD INTERNAL_API_KEY; do
  sed -i "s|^#\? *$k=.*|$k=$(openssl rand -hex 24)|" .env; grep -q "^$k=" .env || echo "$k=$(openssl rand -hex 24)" >> .env
done
grep -q '^PROVIDER_AUTH_ENCRYPTION_KEY=.\+' .env || sed -i "s|^PROVIDER_AUTH_ENCRYPTION_KEY=.*|PROVIDER_AUTH_ENCRYPTION_KEY=$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')|" .env
echo "RUNTIME_REPLICAS=50" >> .env; echo "API_WORKERS=8" >> .env

C="docker compose -f docker-compose.yaml -f docker-compose.scale.yaml -f scripts/loadtest/docker-compose.loadtest.yaml"
$C build api runtime
$C up -d mock postgres ferretdb redis api runtime runtime-lb
python3 scripts/loadtest/seed_agent.py          # waits for the API, prints org_id and agent_id
```

Then run `model-server/tests/bench_e2e_calls.py run` against
`ws://127.0.0.1:17860` with those ids. Tear down with `$C down -v`.

| Setting | Default | |
|---|---|---|
| `RUNTIME_REPLICAS` | 10 | ~10 calls per replica at 20 ms caller frames |
| `API_WORKERS` | 4 | call setup; 4 carried 300 calls |
| `MOCK_PROCS` | 8 | stand-in processes |
| `LOADTEST_RUNTIME_PORT` / `LOADTEST_API_PORT` / `LOADTEST_DB_PORT` | 17860 / 18000 / 27118 | bound to 127.0.0.1; separate from the `*_HOST_PORT` a normal stack uses |
| `STT_FINAL_MS`, `TTS_TTFB_MS`, `LLM_TTFT_MS` | 120 / 80 / 150 | stand-in delays, set on the `mock` service |
