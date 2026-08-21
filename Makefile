.PHONY: help install seed run test test-emulator emulator lint fmt rules indexes deploy clean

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
	@echo "deploy         build and deploy to Cloud Run"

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

deploy:
	gcloud run deploy $(SERVICE) \
		--source . \
		--region $(REGION) \
		--min-instances 0 \
		--max-instances 4 \
		--no-allow-unauthenticated

clean:
	rm -rf .pytest_cache .ruff_cache **/__pycache__ *.egg-info
