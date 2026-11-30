# SentinelX — project conventions

Standing rules every change in this repo follows. When a prompt and this file disagree, the prompt wins for that change and this file gets updated to match.

## Branching and commits

- **All commits made in this assistant session go on `ansh-dev`. Never commit directly to `main`, and do not create throwaway feature branches** — `ansh-dev` is the integration branch for this user's own work.
- Small commits with clear messages; never push unless asked.
- Never discard, stash, or rewrite changes you did not make.

### Team workflow

The team is three people, each working on their own branch:

- Each person commits only on their own branch (`ansh-dev`, `riteka-dev`, `aanchal-dev`), under their OWN git identity on their own laptop — `git config user.name` and `git config user.email` must match that person's own GitHub account, never a shared or borrowed identity.
- Each person opens a pull request from their branch into `ansh-dev`. The team lead is the only one who merges `ansh-dev` into `main`.
- Only one Alembic migration PR may be open at a time. `alembic heads` must show exactly one head both before and after every merge — into `ansh-dev` or from `ansh-dev` into `main`. Two heads means two migration PRs landed concurrently and need to be rebased into a single linear chain before merging further.
- Shared files that nearly every branch touches — `backend/app/main.py`, `src/App.tsx`, `docs/API_CONTRACT.md`, `docs/DECISIONS.md` — are edited only by **appending a new section at the end** (a new router/route registration line, a new doc entry), never by reordering or rewriting another branch's existing lines in them. This keeps merges a simple three-way append instead of a conflict.

## Gates before every commit

- Backend: `cd backend && ../.venv/Scripts/python -m pytest`
- Frontend: `npx tsc -b`, `npm run lint`, `npm run build`
- If migrations changed: `alembic upgrade head` from an empty database, from a populated one, and `downgrade -1` must all work; exactly one Alembic head.

## Migrations

- Never edit an old migration. New schema changes get one new, hand-written migration (no `--autogenerate` against shared history).
- Preserve names the older migrations' downgrades reference (constraints, FKs, indexes) when recreating structures.

## Configuration and URLs

- No hardcoded URLs in app code. Emailed links are built from `settings.frontend_url` **at send time** (see `app/invite_service.build_invite_link`), never a baked-in constant.
- CORS allow-list is explicit. A share session adds exactly its own origin via `DEV_SHARE_ORIGINS`; wildcards are rejected by the parser and forbidden.
- Frontend code takes its API base from `src/lib/apiBase.ts` (page origin in share mode, `http://localhost:8000` otherwise) — do not inline backend URLs elsewhere.

## Dev launcher and sharing

- Plain `npm run dev` LAN-shares by default (decision 2026-09-23) so emailed links open on a phone; `--no-share` gives a localhost-only run. Launcher changes must not break either path.
- Sharing is per-run only: it sets `FRONTEND_URL` + `DEV_SHARE_ORIGINS` for that session and nothing persists to any `.env`.
- The launcher never installs anything outside the repo's declared dependencies (cloudflared, ngrok, etc. are external CLIs — print the install command instead).

## Dependencies

- Ask before adding any npm or Python dependency. Verify a library is already used in the project before employing it.

## Docs

- Behavior changes update the relevant docs in the same change: `API_CONTRACT.md`, `DECISIONS.md` (one entry per decision, with the why), `architecture.md`, and `README.md` when dev workflow changes. Reports go in `docs/reports/`.
