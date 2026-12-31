SHELL := /bin/bash

COMPOSE  := docker compose
APP_FILE := docker-compose.yaml
MS_DIR   := model-server

# Extra arguments for a single invocation, e.g. `make up ARGS=--no-build`.
ARGS ?=

# Deferred on purpose, and expanded inside each recipe rather than when this
# file is parsed: the answer depends on model-server/.env and on whether an MPS
# daemon is running at the moment the target runs. Resolving it at parse time
# would freeze a list from before `make ms-setup` had written .env.
MS_COMPOSE = $(COMPOSE) $$(sh $(MS_DIR)/compose-files.sh) --project-directory $(MS_DIR)

.DEFAULT_GOAL := help

.PHONY: help up down restart logs ps \
        ms-setup ms-up ms-down ms-logs ms-ps \
        down-all \
        test test-providers test-api test-runtime test-model-server lint \
        evals-setup evals-test evals-smoke evals-demo evals-noise evals-target-local evals-target-staging

# ---------------------------------------------------------------- application
# Object storage is selected via STORAGE_PROVIDER (s3|minio|rustfs|seaweedfs|ceph):
# s3 uses an external bucket; bundled stores use Compose profiles in
# docker-compose.yaml (local-minio, local-rustfs, local-seaweedfs, local-ceph).
# Example: STORAGE_PROVIDER=rustfs make application-up

STORAGE_PROVIDER ?=

application-up:  ## Start the application stack (prompts for STORAGE_PROVIDER if unset)
	STORAGE_PROVIDER="$(STORAGE_PROVIDER)" ./scripts/start-application-services.sh $(ARGS)

application-down:  ## Stop the application stack (keeps volumes)
	STORAGE_PROVIDER="$(STORAGE_PROVIDER)" ./scripts/stop-application-services.sh $(ARGS)

restart: application-down application-up  ## Stop then start the application stack

application-logs:  ## Follow application logs (SERVICE=api to narrow)
	STORAGE_PROVIDER="$(STORAGE_PROVIDER)" $(COMPOSE) $$(./scripts/application-compose.sh files) logs -f $(SERVICE)

application-ps:  ## Show application containers
	STORAGE_PROVIDER="$(STORAGE_PROVIDER)" $(COMPOSE) $$(./scripts/application-compose.sh files) ps

# Runs in the API image (it has boto3) on the Compose network, so bundled
# endpoints like object-storage:9000 resolve. Needs the stack built once.
s3-setup-bucket:  ## Create and verify the S3 buckets from .env (ARGS=--help for options)
	STORAGE_PROVIDER="$(STORAGE_PROVIDER)" $(COMPOSE) $$(./scripts/application-compose.sh files) \
	  run --rm --no-deps -v "$(CURDIR)/scripts:/scripts:ro" api python /scripts/s3_setup_bucket.py --env-file /dev/null $(ARGS)

# --------------------------------------------------------------- model-server

model-server-setup:  ## Configure slots, fetch weights, build and start model-server
	./scripts/start-model-server.sh

model-server-up:  ## Start model-server from the existing configuration
	$(MS_COMPOSE) up -d

model-server-down:  ## Stop model-server
	./scripts/stop-model-server.sh

model-server-logs:  ## Follow model-server logs
	$(MS_COMPOSE) logs -f

model-server-ps:  ## Show model-server containers
	$(MS_COMPOSE) ps

# ---------------------------------------------------------------- evals
# Hands-on testing for apps/evals. Defaults are the Python 3.11 venvs created
# by `make evals-setup`; override with PYTHON= / API_PYTHON=.
PYTHON          ?= $(HOME)/.venvs/evals/bin/python
API_PYTHON      ?= $(HOME)/.venvs/api/bin/python
STAGING_URL     ?= https://staging.voicera.world
CALL_ID         ?=
CASE            ?=
AGENT_ID        ?=
EVALS_RUN        = PYTHONPATH=. $(PYTHON)
EVALS_CHECK      = @command -v $(PYTHON) >/dev/null || { echo "No Python at $(PYTHON). Run: make evals-setup (or pass PYTHON=...)"; exit 1; }
EVALS_API_CHECK  = @command -v $(API_PYTHON) >/dev/null || { echo "No Python at $(API_PYTHON). Run: make evals-setup (or pass API_PYTHON=...)"; exit 1; }

evals-setup:  ## Create the Python 3.11 venvs evals targets use (needs uv)
	test -x "$(HOME)/.venvs/evals/bin/python" || uv venv --python 3.11 "$(HOME)/.venvs/evals"
	uv pip install -p "$(HOME)/.venvs/evals/bin/python" -r apps/runtime/requirements.txt -r apps/evals/requirements.lock pytest-cov
	test -x "$(HOME)/.venvs/api/bin/python" || uv venv --python 3.11 "$(HOME)/.venvs/api"
	uv pip install -p "$(HOME)/.venvs/api/bin/python" -r apps/api/requirements.lock pytest pytest-asyncio pytest-cov

evals-test:  ## Evals + API tests and schema check (PYTHON=, API_PYTHON=)
	$(EVALS_CHECK)
	$(EVALS_API_CHECK)
	$(EVALS_RUN) -m pytest apps/evals/tests -q
	PYTHONPATH=. $(API_PYTHON) -m pytest apps/api/tests -q
	$(EVALS_RUN) -m apps.evals.contracts.export --check

evals-smoke:  ## Evals smoke checks: contracts, config, target client (no network)
	$(EVALS_CHECK)
	$(EVALS_RUN) apps/evals/tools/smoke.py

evals-demo:  ## Demo calls with a fake agent: free, offline (CASE=normal|talk-over|ignored|too-short)
	$(EVALS_CHECK)
	LOGURU_LEVEL=ERROR $(EVALS_RUN) apps/evals/tools/demo.py "$(CASE)"

evals-noise:  ## Download the field-noise clips and check them (about 25 MB)
	$(EVALS_CHECK)
	$(EVALS_RUN) apps/evals/tools/fetch_noise.py

evals-target-local:  ## TargetClient against the local stack (CALL_ID=, AGENT_ID= optional)
	$(EVALS_CHECK)
	$(EVALS_RUN) apps/evals/tools/target_local.py "$(CALL_ID)" "$(AGENT_ID)"

evals-target-staging:  ## TargetClient against staging; registers 1 web call (CALL_ID=, AGENT_ID= optional)
	$(EVALS_CHECK)
	STAGING_URL=$(STAGING_URL) $(EVALS_RUN) apps/evals/tools/target_staging.py "$(CALL_ID)" "$(AGENT_ID)"

down-all: ## Stop both stacks
	-$(MAKE) application-down
	-$(MAKE) model-server-down

help:  ## Show this help	
	@echo "Voicera -- make targets"
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "} {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@echo ""
