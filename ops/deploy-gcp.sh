#!/usr/bin/env bash
# Run from the source directory in an authenticated Google Cloud Shell.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: bash ops/deploy-gcp.sh PROJECT_ID /path/to/baseline.sqlite" >&2
  exit 2
fi

project=$1
seed_database=$2
region=us-central1
service=month-end-basket
bucket="$project-month-end-basket"
account="$service@$project.iam.gserviceaccount.com"
secret_hash="$service-reviewer-hash"
secret_session="$service-session-key"
reviewer_email=retail-reviewer@example.com
reviewer_name=reviewer
credentials="$PWD/reviewer-access.txt"
[[ -s "$seed_database" ]]

gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  storage.googleapis.com secretmanager.googleapis.com --project "$project" --quiet

if ! gcloud iam service-accounts describe "$account" --project "$project" --quiet >/dev/null 2>&1; then
  gcloud iam service-accounts create "$service" --display-name 'Month-End Basket runtime' \
    --project "$project" --quiet
fi

if ! gcloud storage buckets describe "gs://$bucket" --project "$project" --quiet >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$bucket" --project "$project" --location "$region" \
    --uniform-bucket-level-access --public-access-prevention --quiet
fi
gcloud storage buckets add-iam-policy-binding "gs://$bucket" \
  --member "serviceAccount:$account" --role roles/storage.objectUser --project "$project" --quiet >/dev/null
if ! gcloud storage ls "gs://$bucket/snapshots/baseline.sqlite" --project "$project" >/dev/null 2>&1; then
  gcloud storage cp "$seed_database" "gs://$bucket/snapshots/baseline.sqlite" --project "$project"
fi

umask 077
scratch=$(mktemp -d)
trap 'rm -f "$scratch/hash" "$scratch/session"; rmdir "$scratch"' EXIT

if ! gcloud secrets describe "$secret_hash" --project "$project" --quiet >/dev/null 2>&1; then
  python3 - "$scratch/hash" "$credentials" "$reviewer_name" "$reviewer_email" <<'PY'
import hashlib
import secrets
import sys
from pathlib import Path

output, credentials, username, email = sys.argv[1:]
password = secrets.token_urlsafe(18)
salt = secrets.token_hex(12)
digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 1000000).hex()
Path(output).write_text(f'pbkdf2:sha256:1000000${salt}${digest}')
Path(credentials).write_text(f'Username: {username}\nEmail: {email}\nPassword: {password}\n')
PY
  gcloud secrets create "$secret_hash" --replication-policy automatic --data-file "$scratch/hash" \
    --project "$project" --quiet
fi
if ! gcloud secrets describe "$secret_session" --project "$project" --quiet >/dev/null 2>&1; then
  python3 -c 'import secrets; print(secrets.token_hex(32), end="")' > "$scratch/session"
  gcloud secrets create "$secret_session" --replication-policy automatic --data-file "$scratch/session" \
    --project "$project" --quiet
fi
for secret in "$secret_hash" "$secret_session"; do
  gcloud secrets add-iam-policy-binding "$secret" --role roles/secretmanager.secretAccessor \
    --member "serviceAccount:$account" --project "$project" --quiet >/dev/null
done

gcloud run deploy "$service" --source . --project "$project" --region "$region" \
  --service-account "$account" --allow-unauthenticated --ingress all --min-instances 0 \
  --max-instances 1 --concurrency 4 --cpu 1 --memory 512Mi --timeout 120 \
  --set-env-vars "RETAIL_BUCKET=$bucket,RETAIL_USERNAME=$reviewer_name,RETAIL_EMAIL=$reviewer_email" \
  --set-secrets "RETAIL_PASSWORD_HASH=$secret_hash:latest,RETAIL_SECRET=$secret_session:latest" --quiet

gcloud run services describe "$service" --project "$project" --region "$region" \
  --format 'value(status.url)'
echo "Private reviewer credentials file: $credentials"
