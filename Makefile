.PHONY: help install seed run test test-emulator emulator lint fmt rules indexes deploy scheduler publish-registry url smoke clean ingest-servicenow demo-ingest pilot-sample pilot-score

PYTHON ?= python
VENV   ?= .venv
REGION ?= us-central1
SERVICE ?= provenance

help:
	@echo "install        install the package plus dev extras"
	@echo "seed           generate the synthetic estate (PRD §11)   [phase 1C]"
	@echo "run            FastAPI locally on :8080                  [phase 1G]"
	@echo "test           pytest against the in-memory backend"
	@echo "emulator       start the Firestore emulator on :8085 (needs JDK 21+)"
	@echo "test-emulator  pytest against the Firestore emulator"
	@echo "lint / fmt     ruff"
	@echo "rules indexes  deploy Firestore rules / indexes"
	@echo "deploy         build infra/Dockerfile in Cloud Build and deploy to Cloud Run"
	@echo "scheduler      create/update the Cloud Scheduler jobs"
	@echo "publish-registry  write agent_registry/{agent_id} for all eight agents"
	@echo "url / smoke    print the deployed URL / call it with a signed request"
	@echo "ingest-servicenow pull cmdb_ci + alm_asset from the live ServiceNow instance [phase 2]"
	@echo "demo-ingest    run every Phase 2 connector + Resolver with no external creds [phase 2]"
	@echo "pilot-sample / pilot-score  precision measurement harness                  [phase 2, 2G]"

install:
	$(PYTHON) -m pip install -e ".[dev]"

seed:
	$(PYTHON) -m provenance.seed.generate

run:
	$(PYTHON) -m uvicorn provenance.api.main:app --host 0.0.0.0 --port 8080 --reload

# The default suite runs with no cloud dependency at all.
test:
	STORE_BACKEND=memory $(PYTHON) -m pytest -q

# Both the Firebase and gcloud Firestore emulators require a JDK 21+ on PATH.
emulator:
	firebase emulators:start --only firestore --project provenance-test

# Exercises the real client, the real query surface and the real rules.
# Start `make emulator` in another shell first.
test-emulator:
	STORE_BACKEND=firestore FIRESTORE_EMULATOR_HOST=localhost:8085 \
	GOOGLE_CLOUD_PROJECT=provenance-test $(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check src tests

fmt:
	$(PYTHON) -m ruff format src tests
	$(PYTHON) -m ruff check --fix src tests

rules:
	firebase deploy --only firestore:rules

indexes:
	firebase deploy --only firestore:indexes

# Builds infra/Dockerfile in Cloud Build and deploys the resulting image.
# Not `gcloud run deploy --source .`: that only finds a Dockerfile at the repo
# root, and PRD §10 puts it under infra/.
deploy:
	gcloud builds submit --config infra/cloudbuild.yaml 		--substitutions=_REGION=$(REGION),_SERVICE=$(SERVICE),SHORT_SHA=$(shell git rev-parse --short HEAD)

# Cloud Scheduler -> the 15-minute grace sweeper and the per-source ingest
# stubs. Idempotent: re-running updates the jobs rather than duplicating them.
scheduler:
	./infra/scheduler.sh $(REGION) $(SERVICE)

# Publishes agent_registry/{agent_id} for all eight agents without booting the
# API. The API also publishes on startup; this is for a one-off refresh.
publish-registry:
	$(PYTHON) -m provenance.gateway.publish

url:
	@gcloud run services describe $(SERVICE) --region $(REGION) --format='value(status.url)'

# A signed request against the deployed service -- smoke tests that IAM and the
# API key are both actually wired, not just configured.
smoke:
	@curl -sS -H "Authorization: Bearer $$(gcloud auth print-identity-token)" 		-H "X-API-Key: $$(grep '^API_KEY=' .env | cut -d= -f2-)" 		"$$(gcloud run services describe $(SERVICE) --region $(REGION) --format='value(status.url)')/api/agents"

clean:
	rm -rf .pytest_cache .ruff_cache **/__pycache__ *.egg-info

# Phase 2 -------------------------------------------------------------------

# Pull cmdb_ci + alm_asset from the configured ServiceNow instance into
# source_records/ and count what a live sweep would resolve against.
ingest-servicenow:
	$(PYTHON) -m provenance.connectors.ingest_servicenow

# Run every Phase 2 connector (fixtures for Intune/Jamf/Entra/SCCM/Okta, the
# live PDI for ServiceNow) and the Resolver over what lands, with no external
# credentials required. This is what to run before a demo recording.
demo-ingest:
	$(PYTHON) -m provenance.connectors.ingest_demo

# Draw a stratified sample of live proposals for manual review, then score it
# once the 'verdict' column is filled in. See PRD's Phase 2 exit criteria.
pilot-sample:
	$(PYTHON) -m provenance.pilot.precision sample --out pilot_sample.csv --per-stratum 20

pilot-score:
	$(PYTHON) -m provenance.pilot.precision score --in pilot_sample.csv
