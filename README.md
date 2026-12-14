# CRUSH

A habit community with no streaks and no history. **Commit to today, show up with your clan, let yesterday go.**

Members set goals ("build" or "break" habits), check in on today, and share chosen goals with small invite-only
clans that cheer each other on. Everything a member does is visible for today and yesterday only. Then it's gone.

**Live:** https://crush-ef46b.web.app (Firebase project `crush-ef46b`, region `asia-south1`)

## Architecture

```
Browser: installable PWA (React + React Router, Vite build, Workbox service worker)
  │  Google sign-in (Firebase Auth) → ID token on every API call
  │  Firestore listener on a "signal" doc only → refetch when it changes
  │  FCM web push → service worker shows data-only messages
  ▼
Firebase Hosting  (crush-ef46b.web.app)
  ├─ /**        static app from web/dist, security headers, immutable /assets
  └─ /api/**    rewrite ─────────────► Cloud Run service  crush-api  (asia-south1)
                                          FastAPI + Uvicorn, Python 3.12, 1 vCPU / 512 MiB, max 5 instances
                                          Firebase Admin SDK with the crush-api service account
                                            ├─ Cloud Firestore (asia-south1): all app data
                                            ├─ Cloud Storage for Firebase: clan cover photos
                                            └─ Firebase Cloud Messaging: web push
Cloud Scheduler (every 15 min, UTC) ──► Cloud Run jobs (same image as the API)
                                          crush-cleanup    python -m app.jobs.cleanup
                                          crush-reminders  python -m app.jobs.reminders
```

The browser never touches app data directly. Firestore and Storage rules deny all client access, apart from two
"signal" documents a member may read (`clan_signals/{clanId}` for their own clans and `user_signals/{uid}`). Those
hold only a version number: the app listens to it in real time and refetches from the API when it changes. Every
read and write goes through the API, which enforces membership, blocks and the two-day window.

## Firebase and Google Cloud features

| Feature | What CRUSH uses it for |
|---|---|
| Firebase Hosting | Serves the PWA, rewrites `/api/**` to Cloud Run, sets security headers (CSP in report-only mode, `X-Frame-Options`, `Permissions-Policy`, `Referrer-Policy`, `nosniff`), long-cache `/assets`, `no-store` for the API |
| Firebase Authentication | Google sign-in only; the API verifies the ID token and rejects any other provider |
| Cloud Firestore | Users, clans, members, feed, goals (`commitments`), goal shares, check-ins, notifications, push tokens, blocks, reports, rate limits; two composite indexes |
| Firestore TTL policies | `expires_at` on check-ins, feed, notifications, rate limits and reports: Firestore deletes expired documents on its own |
| Firestore security rules | Deny all, except reading your own signal documents |
| Cloud Storage for Firebase | Clan covers, uploaded only through the API, which re-encodes every image as JPEG and drops EXIF (GPS) data; rules deny all client access |
| Firebase Cloud Messaging | Data-only web push (reminders, clan activity), never during the recipient's quiet hours (22:00–07:00 local) |
| Cloud Run service | The FastAPI backend, built from source (`gcloud run deploy --source`) into Artifact Registry |
| Cloud Run jobs + Cloud Scheduler | Cleanup (delete everything past its expiry within minutes, since TTL can take up to a day) and daily reminders, both every 15 minutes |

## Product rules the code enforces

- **Your own day:** a record made on a member's local date D is visible on D (today) and D+1 (yesterday), and
  expires at the start of D+2 in that member's time zone (`api/app/days.py`).
- **Invite-only clans:** nothing lists clans to outsiders; the only way in is an invite token, which the owner can
  reset.
- **Per-clan sharing:** each member chooses which goals each clan sees (`commitment_shares/{goal}_{clan}`). A clan
  sees check-ins from the day sharing began, never a backlog.
- **Safety:** blocks and reports, per-member hourly rate limits, 7 MB request cap, no access logs, every route except
  `/api/health` needs a Google-sign-in token.

## API

FastAPI app in `api/app/main.py`; routers in `api/app/routes/`:

| Area | Routes |
|---|---|
| Profile | `GET/POST/PATCH/DELETE /api/me`, `POST /api/me/push-tokens`, `POST /api/me/push-tokens/remove` |
| Today | `GET /api/today`, `POST/PUT/DELETE /api/commitments…`, `POST/PATCH/DELETE /api/checkins…` |
| Clans | `GET/POST /api/clans`, `GET/PATCH /api/clans/{id}`, cover upload/delete, invite reset, `POST /api/invites/preview`, `POST /api/invites/accept`, `PUT /api/clans/{id}/shares`, leave, remove member |
| Feed | reactions, comments (add/delete), encouragements |
| Safety | `GET/POST/DELETE /api/blocks…`, `POST /api/reports` |
| Notifications | `GET /api/notifications`, `POST /api/notifications/read` |

Set `CRUSH_API_DOCS=1` to serve the OpenAPI docs at `/api/docs`.

## Run locally

These run and deploy commands were rebuilt from the live configuration during recovery and haven't been run yet.

The API refuses to start against real data in emulator mode: it needs both the Auth and Firestore emulators and a
`demo-` project ID.

```powershell
firebase emulators:start --only auth,firestore,storage --project demo-crush
```

In another terminal, from `api/`:

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:CRUSH_PROJECT_ID = "demo-crush"; $env:FIREBASE_AUTH_EMULATOR_HOST = "127.0.0.1:9099"; $env:FIRESTORE_EMULATOR_HOST = "127.0.0.1:8080"; $env:CRUSH_API_DOCS = "1"
.venv\Scripts\uvicorn app.main:app --port 8000 --reload
```

## Deploy

Hosting, rules and indexes:

```powershell
firebase deploy --only hosting,firestore,storage --project crush-ef46b
```

API (the jobs run the same image, so redeploy them after the API):

```powershell
gcloud run deploy crush-api --source api --region asia-south1 --project crush-ef46b --service-account crush-api@crush-ef46b.iam.gserviceaccount.com --memory 512Mi --cpu 1 --max-instances 5 --set-env-vars CRUSH_PROJECT_ID=crush-ef46b,CRUSH_STORAGE_BUCKET=crush-ef46b.firebasestorage.app,CRUSH_PUSH_ENABLED=true
```

```powershell
gcloud run jobs deploy crush-cleanup --image asia-south1-docker.pkg.dev/crush-ef46b/cloud-run-source-deploy/crush-api --command python --args=-m,app.jobs.cleanup --region asia-south1 --project crush-ef46b --service-account crush-api@crush-ef46b.iam.gserviceaccount.com --task-timeout 600s --max-retries 1 --set-env-vars CRUSH_PROJECT_ID=crush-ef46b,CRUSH_STORAGE_BUCKET=crush-ef46b.firebasestorage.app,CRUSH_PUSH_ENABLED=true
```

`crush-reminders` is the same with `--args=-m,app.jobs.reminders`. Cloud Scheduler runs `crush-cleanup` and
`crush-reminders` with `*/15 * * * *` (UTC).

One-off migrations run through the cleanup job, for example:

```powershell
gcloud run jobs execute crush-cleanup --args=-m,app.jobs.migrate_invite_only --wait --region asia-south1 --project crush-ef46b
```

## Layout

```
api/                     FastAPI backend (Cloud Run service and jobs), Dockerfile, requirements
web/dist/                the built PWA exactly as deployed to Firebase Hosting
firebase.json            Hosting (headers, /api rewrite), Firestore and Storage config
firestore.rules          deny-all except signal documents
firestore.indexes.json   composite indexes, field overrides and TTL policies
storage.rules            deny-all
```

## Recovery notes (14 Dec 2026)

The working copy was lost before it was pushed. This repository was rebuilt from what Google Cloud still held:

- **`api/`: original source.** Cloud Run keeps every `--source` upload in `gs://run-sources-crush-ef46b-asia-south1`.
  The three uploads (11 Nov, 15 Nov 08:46 and 09:08 UTC) are the first three commits, dated when they were uploaded.
  Files excluded from those uploads (`scripts/`, `dev.sh`, `.env*`) were not recoverable.
- **`web/dist/`: build output only.** Firebase Hosting release `7aa9ef2a02c1db66` (15 Nov 2026). No source maps were
  deployed, so the React source (components, routes, styles) is not in this repository yet; `web/dist` can be
  redeployed as it is.
- **Config:** `firebase.json`, the rules and `firestore.indexes.json` were regenerated from the live Hosting release,
  the deployed rulesets and the Firestore index and TTL settings.
