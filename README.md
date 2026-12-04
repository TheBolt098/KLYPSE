# KLYPSE

KLYPSE is a video studio for turning longer footage into short clips. Start with sample footage or a local file, explore suggested cuts, trim and caption a clip, then draft a release plan.

## Run locally

You’ll need Node.js 22 or newer.

```sh
npm ci
npm run dev
```

Open http://localhost:3000 and choose **Open studio**. The dashboard is at http://localhost:3000/dashboard.

## Connected studio

Start the FastAPI service and background worker with `docker compose up --build -d` from the repository root. Sign in through the studio to create shared projects, upload media, analyze footage, edit clips and render MP4 exports. Configure authorized stream sources and creator accounts for live clipping and scheduled publishing. The guest workspace supports browser-local editing and sample workflows.

Server credentials, provider eligibility, source catalog examples, tests and deployment instructions are in the [backend guide](backend/README.md).

## Verification

```sh
npm run lint
npm run typecheck
npm run test:unit
npm run build
npx playwright install chromium
npm run test:e2e
```

Set `PLAYWRIGHT_BASE_URL` to run Playwright against an existing server. The suite includes desktop, tablet, and phone viewport profiles.

See [Design system](DESIGN_SYSTEM.md), [Animation guidelines](ANIMATION_GUIDELINES.md), [Component catalog](COMPONENT_CATALOG.md), and [Project architecture](PROJECT_ARCHITECTURE.md).
