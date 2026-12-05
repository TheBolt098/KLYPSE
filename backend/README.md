# KLYPSE FastAPI backend

FastAPI serves the studio under `/api/v1`. A separate worker performs analysis, renders MP4s, supervises live inputs and publishes scheduled posts while the browser is closed. Both processes use the same SQLite database and filesystem for workspace media. One deployment serves multiple signed-in users and workspaces.

## Run locally

From the repository root, use Docker Engine with Compose 2.24 or later.

```sh
docker compose up --build -d --wait
curl --fail http://localhost:8000/ready
docker compose logs -f worker
```

The API liveness check is `/health`. Use `/ready` for deployment checks. It returns HTTP 200 once the API can read the database and the worker on its data volume has a current heartbeat. A stopped or stale worker returns HTTP 503.

In a second terminal, start the web client with Node.js 22 or later.

```sh
npm ci
NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

Open http://localhost:3000/dashboard and sign in or create an account. The interactive API reference is at http://localhost:8000/docs. Use the bundled sample or upload a video, create a clip, save its edits and queue an export. The worker writes an H.264 MP4 with the selected trim, frame, captions and audio. Completed exports provide time-limited download links. A failed export exposes its error and can be retried.

Docker stores uploads, exports, database and generated encryption key in the `studio-data` volume. Use `docker compose down` to stop the services and preserve this data. Optional server settings go in the repository's gitignored `.env.backend` file. Recreate services after changing it.

## Python development

Use Linux or macOS with Python 3.12, FFmpeg, ffprobe, libx264, AAC, the libass subtitle filter and installed fonts. From the repository root:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r backend/requirements.txt
uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

In another activated terminal, run `python -m backend.worker`. These commands inherit shell environment variables. Docker Compose reads `.env.backend` automatically. For development tests:

```sh
pip install pytest
python -m pytest backend/tests
```

The tests use temporary storage. The concurrent pipeline test starts separate API and worker processes and runs four workspaces through simultaneous upload, analysis and MP4 export. It checks the downloads with ffprobe and tests workspace isolation.

To include real speech recognition, install `faster-whisper==1.2.1`, provision an English CTranslate2 Whisper model and use an FFmpeg build with the Flite speech synthesizer. The test generates its own spoken footage and checks for visible captions in a decoded frame.

```sh
KLYPSE_TEST_WHISPER_MODEL=/absolute/path/to/tiny.en python -m pytest backend/tests
```

Social provider tests use controlled responses. A live publishing test requires an authorized creator account and an approved application.

## Account, storage and hosting configuration

| Setting | Use |
| --- | --- |
| `KLYPSE_DATA_DIR` | Durable directory shared by the API and worker. Defaults to `backend/var` in development and `/data` in Compose. |
| `KLYPSE_WEB_ORIGINS` | Comma-separated frontend origins for HTTP and WebSocket clients. Defaults include localhost and 127.0.0.1 on port 3000. |
| `KLYPSE_PUBLIC_API_URL` | External HTTPS API origin for OAuth redirects and provider access to signed exports. Omit the `/api/v1` suffix. |
| `KLYPSE_ENCRYPTION_KEY` | Shared Fernet key for stored secrets and encrypted tickets. On first use, the local default creates an owner-readable key in the data directory. Back up the active key with the database. |
| `KLYPSE_UPLOAD_LIMIT_BYTES`, `KLYPSE_WORKSPACE_QUOTA_BYTES` | Upload limit and per-workspace media quota. Defaults are 350 MiB and 5 GiB. |
| `SMTP_HOST`, `SMTP_FROM`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | Password recovery email for local accounts. The SMTP connection uses TLS, on port 465 by default. |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` | Optional Supabase Auth. Set matching `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` on the frontend. `SUPABASE_ANON_KEY` is also accepted by the server. Supabase-managed account deletion needs the server-only `SUPABASE_SERVICE_ROLE_KEY`. |

Workspace roles control reads, edits and membership changes. Browser-local demo data stays on its original device. Signing in uses the server workspace. The API reports real project counts, job outcomes, storage and recorded AI requests.

## AI, captions and reframing

Set `OPENAI_API_KEY` on the server or save an OpenAI connection in Settings for hosted transcription. To run speech recognition on CPU with Compose, provision a compatible CTranslate2 Whisper model readable by the worker (UID 10001), then run:

```sh
KLYPSE_MODEL_DIR=/absolute/path/to/model docker compose -f compose.yaml -f compose.whisper.yaml up --build -d --wait
```

The override installs Faster Whisper in the worker image and mounts the model read-only. It runs with the Hugging Face client in offline mode. For native Python, install `faster-whisper==1.2.1` in the worker environment and set `KLYPSE_WHISPER_MODEL` to the model's absolute path.

The worker loads the model on the first speech request and reuses its weights for clips and live streams. Restart the worker after replacing model files at the same path.

Provider tests check a real endpoint. Saved credentials are encrypted using the server key. Chat can also use Gemini (`GEMINI_API_KEY`), Anthropic (`ANTHROPIC_API_KEY`), Grok (`XAI_API_KEY`), Groq (`GROQ_API_KEY`), OpenRouter (`OPENROUTER_API_KEY`), DeepSeek (`DEEPSEEK_API_KEY`) or Mistral (`MISTRAL_API_KEY`). Model access depends on the connected account. For operator-managed services configure `KLYPSE_OLLAMA_URL`, `KLYPSE_LM_STUDIO_URL` or `KLYPSE_CUSTOM_AI_URL` to the corresponding API base. Container services need a network address reachable from inside the container.

`KLYPSE_CHAT_MODEL` sets the default OpenAI chat model. `KLYPSE_AI_REQUESTS_PER_HOUR` controls per-user allowance. Analysis combines speech timing, scene changes and optional model output to generate clip candidates. Smart framing follows sampled face positions and motion estimates. Its accuracy depends on the shot.

## Authorized platform imports and live inputs

Set `KLYPSE_SOURCE_CATALOG` to a JSON file readable by the API and worker. Each entry associates an exact source URL with the workspace authorized to use its footage. For containers, mount the catalog and any source files read-only into both services using a Compose override. A catalog entry has this shape:

```json
{
  "https://www.twitch.tv/example_creator": {
    "workspace_id": "workspace-id-from-the-api",
    "title": "Creator broadcast",
    "media_file": "/sources/authorized-recording.mp4",
    "stream_url": "https://media.example.com/authorized/live.m3u8"
  }
}
```

Use `media_url` for an authorized direct HTTPS recording or `stream_file` for a local stream fixture. Remote stream support covers direct video and same-origin MPEG-TS HLS media playlists. Platform credentials or a metadata URL alone do not supply footage. The operator obtains a permitted recording or media feed and grants its workspace access. Unmapped platform pages remain references. Live buffering and clipping require the worker to keep running. Speech-based live features also require a transcription provider or local model.

## Social publishing

Register the callback for each enabled platform as `https://YOUR_API_HOST/api/v1/integrations/PLATFORM/callback`, replacing PLATFORM with `youtube`, `instagram` or `tiktok`. Set `KLYPSE_PUBLIC_API_URL` to the same origin. Connect the creator's account through Publishing and render the selected clip before scheduling it.

| Platform | Required configuration |
| --- | --- |
| YouTube | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, enabled YouTube Data API and creator authorization for uploads. |
| Instagram | `META_APP_ID`, `META_APP_SECRET`, a Facebook Page linked to an eligible Instagram professional account, and approved publishing permissions. The provider fetches a signed HTTPS export URL. `META_GRAPH_VERSION` can select a supported Graph API version. |
| TikTok | `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, Content Posting API access and creator consent for an allowed audience. |

An OAuth app in testing mode may limit accounts, scopes or visibility. The scheduler records provider responses and processing outcomes. Inspect ambiguous provider-side delivery before resubmitting a failed post.

## Deployment

Host both Linux processes on one machine with a persistent disk. Terminate HTTPS at a reverse proxy, forward WebSocket upgrades and configure its body-size and timeout limits for your upload policy. Set `NEXT_PUBLIC_API_URL` when building the Next.js frontend and add its HTTPS origin to `KLYPSE_WEB_ORIGINS`. Static frontend hosting and the API/worker deployment have separate lifecycles. Compose binds port 8000 to loopback for a host-side proxy.

Run one worker against each data directory. Back up SQLite consistently using its backup API, or stop both services before copying the complete volume. Include media, exports and the associated encryption key in restores.

### Railway

Deploy this repository as one Railway service with a persistent volume mounted at `/data`. Set the service variable `RAILWAY_RUN_UID=0` so the launcher can grant access to the mounted volume. It drops privileges to UID 10001 before starting either application process. The repository's `railway.json` selects the Dockerfile, listens on Railway's assigned `PORT`, and checks `/ready` before serving traffic. The worker stays active for renders and scheduled posts.

Generate an HTTPS domain for the service. The launcher uses `RAILWAY_PUBLIC_DOMAIN` for OAuth callbacks and signed media URLs. It allows browser requests from the existing KLYPSE Site at `https://spliceform-studio.kirti-hooda547214.chatgpt.site`. Set `KLYPSE_WEB_ORIGINS` and `KLYPSE_PUBLIC_API_URL` explicitly when using custom domains. Build the Site frontend with `NEXT_PUBLIC_API_URL` set to the live API origin, including `https://`, after `GET /ready` returns 200. The service uses the speech provider configured in Settings unless its worker image and volume include a local Whisper model.
