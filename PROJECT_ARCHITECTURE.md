# Project architecture

Next.js App Router serves the public site from `src/app/page.tsx`. Studio routes share the layout in `src/app/(studio)`. Feature code is grouped below `src/features`.

Guests use a browser-local workspace. Zustand saves their edits and project metadata in localStorage, and the media service keeps uploaded video in IndexedDB. Demo projects, clips, and calendar entries come from `src/data/studio.ts`.

Signed-in clients call the FastAPI routes in `backend/main.py`. Workspace membership controls access to projects, media, edits and jobs. The API persists workspace data in SQLite and issues time-limited links for private media and rendered files. Provider credentials and OAuth tokens are encrypted on the server.

Run `python -m backend.worker` alongside the API on the same persistent volume. The worker processes queued analysis and renders, supervises authorized live inputs and dispatches scheduled posts. The frontend reads job status from the API and refreshes workspace state on WebSocket updates. See [Backend setup](backend/README.md) for source authorization, provider credentials, production hosting and tests.

Run `npm run build` to export the production site to `out/`. The project analysis and editor pages read their IDs from the URL query so this static deployment can open both bundled and user-created projects. Use `npm run dev` for local development. Playwright tests validate the studio across viewport profiles.
