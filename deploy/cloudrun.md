# Deploying AegisSwarm to Google Cloud Run

This guide deploys **AegisSwarm** as a single unified container (FastAPI + pre-built React/Vite frontend on port `8080`) using **Google Cloud Secret Manager** so zero credentials ever enter source control or Docker layers.

## Prerequisites

1. Google Cloud project with billing enabled (`export PROJECT_ID=your-gcp-project-id`, `export REGION=asia-south1`).
2. `gcloud` CLI authenticated (`gcloud auth login && gcloud config set project $PROJECT_ID`).
3. Required APIs enabled:

```bash
gcloud services enable run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  secretmanager.googleapis.com
```

## 1. Store Secrets in Secret Manager

Create secrets securely without committing `.env` files:

```bash
# Required only for live Gemini mode (leave unset or empty to run deterministic solver mode)
printf '%s' "$YOUR_GEMINI_API_KEY" | gcloud secrets create gemini-api-key --data-file=-

# Optional admin key protecting mutating routes (disruption, reset, approve, override, reject, monitor toggle)
printf '%s' "$YOUR_ADMIN_API_KEY" | gcloud secrets create aegis-admin-key --data-file=-
```

Grant your Cloud Run runtime service account access to those secrets:

```bash
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
SA_EMAIL="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"

gcloud secrets add-iam-policy-binding gemini-api-key \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor"

gcloud secrets add-iam-policy-binding aegis-admin-key \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor"
```

## 2. Build Container Image via Cloud Build

```bash
gcloud artifacts repositories create aegisswarm \
  --repository-format=docker \
  --location="$REGION" \
  --description="AegisSwarm container images"

gcloud builds submit --tag "${REGION}-docker.pkg.dev/${PROJECT_ID}/aegisswarm/aegisswarm:latest" .
```

## 3. Deploy to Cloud Run

Note: Because AegisSwarm holds an in-memory simulation state and SSE subscriber registry, pin `--max-instances=1` (and `--min-instances=1` during live demos) so clients and the AutonomousMonitor share one consistent simulation instance.

```bash
gcloud run deploy aegisswarm \
  --image="${REGION}-docker.pkg.dev/${PROJECT_ID}/aegisswarm/aegisswarm:latest" \
  --region="$REGION" \
  --platform=managed \
  --port=8080 \
  --allow-unauthenticated \
  --min-instances=1 \
  --max-instances=1 \
  --cpu=1 \
  --memory=512Mi \
  --set-env-vars="APP_ENV=production,AUTO_MONITOR_ENABLED=true,AUTO_MONITOR_INTERVAL_SECONDS=10,WEATHER_SOURCE=auto,GEMINI_FLASH_MODEL=gemini-2.5-flash,GEMINI_PRO_MODEL=gemini-2.5-pro,RATE_LIMIT_PER_MINUTE=12" \
  --set-secrets="GEMINI_API_KEY=gemini-api-key:latest,ADMIN_API_KEY=aegis-admin-key:latest"
```

Verify deployment:

```bash
SERVICE_URL=$(gcloud run services describe aegisswarm --region="$REGION" --format='value(status.url)')
curl -sS "${SERVICE_URL}/api/health"
```
