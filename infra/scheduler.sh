#!/usr/bin/env bash
# Cloud Scheduler -> the service's /internal endpoints. PRD §10.
#
#   ./infra/scheduler.sh [REGION] [SERVICE]
#
# Two jobs, for two different reasons:
#
#   grace-sweep   every 15 minutes. This is the safety net behind the T1 grace
#                 window: it settles windows that expired with no objection and
#                 rolls back the ones that were objected to while the direct
#                 objection path was unavailable. Without it a T1 action sits
#                 in AUTO_EXECUTED forever and the window means nothing.
#
#   ingest-*      per source. Phase 1 answers 501 by design (the connectors are
#                 Phase 2), but the jobs are created anyway so the schedule the
#                 fleet will actually run on is visible now rather than asserted
#                 later. They are created PAUSED -- a job that fires every hour
#                 to collect a 501 is noise in the logs and a bill for nothing.
#
# The scheduler authenticates with an OIDC token as its own service account,
# which holds run.invoker. The service stays --no-allow-unauthenticated; the
# sweeper is not a hole in that.

set -euo pipefail

REGION="${1:-us-central1}"
SERVICE="${2:-provenance}"
PROJECT="$(gcloud config get-value project 2>/dev/null)"
SA="provenance-scheduler@${PROJECT}.iam.gserviceaccount.com"

URL="$(gcloud run services describe "${SERVICE}" \
  --region "${REGION}" --project "${PROJECT}" --format='value(status.url)')"

if [[ -z "${URL}" ]]; then
  echo "error: ${SERVICE} is not deployed in ${REGION}; run 'make deploy' first" >&2
  exit 1
fi

echo "project=${PROJECT} region=${REGION} url=${URL}"

# The /internal routes are gated by X-API-Key as well as by IAM, and the two
# guard different things: IAM says the caller is the scheduler, the key says
# the caller knows this deployment's shared secret. The job carries both,
# rather than the API weakening one of them for scheduled callers.
API_KEY="$(gcloud secrets versions access latest \
  --secret=provenance-api-key --project "${PROJECT}" 2>/dev/null || true)"
if [[ -z "${API_KEY}" ]]; then
  echo "warning: secret provenance-api-key not readable; jobs will be created" >&2
  echo "         without X-API-Key and will 401 if the service has one set." >&2
fi

# -- the scheduler's own identity --------------------------------------------
if ! gcloud iam service-accounts describe "${SA}" --project "${PROJECT}" >/dev/null 2>&1; then
  gcloud iam service-accounts create provenance-scheduler \
    --display-name="Provenance Cloud Scheduler" --project "${PROJECT}"
fi

gcloud run services add-iam-policy-binding "${SERVICE}" \
  --region "${REGION}" --project "${PROJECT}" \
  --member="serviceAccount:${SA}" --role=roles/run.invoker --quiet >/dev/null

# Cloud Scheduler mints the OIDC token *as* ${SA}, which it can only do if its
# own service agent holds tokenCreator on that account. Without this the job
# fires, the token arrives empty, and Cloud Run answers 403 with "Empty
# Authorization header value" -- a failure that reads like a Cloud Run problem
# and is not one. `services identity create` is a no-op once the agent exists.
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT}" --format='value(projectNumber)')"
gcloud beta services identity create --service=cloudscheduler.googleapis.com \
  --project "${PROJECT}" >/dev/null 2>&1 || true
gcloud iam service-accounts add-iam-policy-binding "${SA}" \
  --project "${PROJECT}" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-cloudscheduler.iam.gserviceaccount.com" \
  --role=roles/iam.serviceAccountTokenCreator --quiet >/dev/null

# `create` fails when the job exists, so create-or-update is explicit rather
# than relying on a flag that does not exist. This makes the script re-runnable,
# which matters because it is the thing you re-run after every redeploy.
upsert_job() {
  local name="$1" schedule="$2" uri="$3" paused="$4"
  local verb=create
  if gcloud scheduler jobs describe "${name}" --location "${REGION}" \
      --project "${PROJECT}" >/dev/null 2>&1; then
    verb=update
  fi

  gcloud scheduler jobs "${verb}" http "${name}" \
    --location "${REGION}" \
    --project "${PROJECT}" \
    --schedule="${schedule}" \
    --time-zone=Etc/UTC \
    --uri="${uri}" \
    --http-method=POST \
    --oidc-service-account-email="${SA}" \
    --oidc-token-audience="${URL}" \
    ${API_KEY:+--headers=X-API-Key=${API_KEY}} \
    --attempt-deadline=300s \
    --max-retry-attempts=3 \
    --quiet

  if [[ "${paused}" == "paused" ]]; then
    gcloud scheduler jobs pause "${name}" --location "${REGION}" \
      --project "${PROJECT}" --quiet >/dev/null 2>&1 || true
    echo "  ${name}: ${verb}d (paused)"
  else
    gcloud scheduler jobs resume "${name}" --location "${REGION}" \
      --project "${PROJECT}" --quiet >/dev/null 2>&1 || true
    echo "  ${name}: ${verb}d (active, ${schedule})"
  fi
}

echo "scheduler jobs:"
upsert_job provenance-grace-sweep "*/15 * * * *" "${URL}/internal/sweep/grace" active

for source in intune jamf entra servicenow; do
  upsert_job "provenance-ingest-${source}" "0 * * * *" \
    "${URL}/internal/ingest/${source}" paused
done

echo
echo "done. The grace sweeper is active; the ingest jobs are paused until the"
echo "Phase 2 connectors exist (they answer 501 today, by design)."
