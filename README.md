# SentinelX

AI-Assisted Security Operations & Incident Response Platform — MCA Sem 3 project (LJ University).

**Team:** Ansh Patel, Riteka Singh, Aanchal Rai

**Stack:** React + TypeScript (frontend) · FastAPI + SQLAlchemy (backend) · PostgreSQL (database)

---

## 1. First-time setup (once per laptop)

1. Install **Node.js 20.19+ or 22.12+** (the same range Vite's own `engines` field requires) and **Python 3.12** — the supported Python range for this project is **3.10–3.13; do not use 3.14+** ("Add python.exe to PATH" checked during the Windows installer).
   Why the exact Python version matters: the pinned `asyncpg` (0.30.0) and the `uvicorn[standard]` extras (`uvloop`, `httptools`, `watchfiles`) publish prebuilt wheels only up to Python 3.13. On 3.14+ pip silently falls back to compiling each one from source, which fails on a normal laptop unless Microsoft C++ Build Tools are installed — a long, confusing build error that never mentions the Python version as the cause.
   **Before running anything, check what you have:**
   - **Windows:** run `py -0p` and look at the `*`-marked default — it must read `3.10`–`3.13` (`3.12` recommended). If 3.12 is missing, run `py install 3.12`, or install it from <https://www.python.org/downloads/>. If the `*` still marks `3.14` after installing, set the `PY_PYTHON=3.12` environment variable or uninstall 3.14, then re-check with `py -0p`.
   - **macOS/Linux:** `python3 --version` must print `3.10`–`3.13`. Install 3.12 with your usual tool — `brew install python@3.12` (not plain `python`, which is now 3.14), pyenv, or your distro's packages — and make sure `python3` resolves to it.
2. Install **Docker Desktop** — <https://www.docker.com/products/docker-desktop/> — and open it once so it finishes its own setup. (If you'd rather install PostgreSQL directly instead of using Docker, that still works too — see "Using a local PostgreSQL install instead of Docker" below.)
3. Optionally install **pgAdmin 4** if you want a visual tool for browsing the database (Docker Desktop's Postgres works fine without it).
4. Clone the repo, open it in VS Code, then in a terminal at the project root run:
   ```
   npm run dev
   ```

That's it — the rest of this section explains what that command does; you don't need to type anything else by hand. One caveat: the launcher uses whatever Python the `py`/`python3` command offers it — `npm run dev:doctor` checks the 3.10 floor but not the 3.14 ceiling, so the version check in step 1 is on you.

---

## 2. Everyday use: `npm run dev`

With Docker Desktop open, running this in the project root:
```
npm run dev
```
does everything automatically:

- installs Node dependencies if `node_modules` is missing or `package-lock.json` changed,
- creates/repairs the Python virtual environment at `.venv` and installs `backend/requirements.txt` if needed,
- creates `backend/.env` from `backend/.env.example` the first time (never touches it again after that),
- makes sure PostgreSQL is reachable — using an already-running local install if it finds one, otherwise starting just the `postgres` service via Docker Compose,
- applies any pending Alembic migrations,
- on a **first run only**: if the database has no super_admin yet, offers to create it right there (invite-only platform -- see below),
- starts the FastAPI backend (`uvicorn app.main:app --reload --port 8001`) in a **new terminal window** titled "SentinelX Backend",
- starts the Vite frontend in the terminal you're already in.

The first run on a laptop takes a little while (installs + Docker image pull); every run after that is quick, since each step is skipped once it's already done. You never need to type `uvicorn`, `alembic`, `pip`, `docker compose`, or venv-activation commands by hand.

When it's ready, you'll see a summary with the frontend URL, the API URL, the API docs URL, and whether the database came from Docker or a local install.

### Creating the first account (invite-only platform)

SentinelX has **no public registration** -- there is no sign-up page.
The platform's first account, the `super_admin`, is created by a
one-time, server-side command:

```
cd backend
.venv\Scripts\python -m app.create_super_admin   (Windows)
.venv/bin/python -m app.create_super_admin       (macOS/Linux)
```

It prompts for email, full name and password (input hidden, never on
the command line or in any log), or read
`SEED_SUPER_ADMIN_EMAIL` / `SEED_SUPER_ADMIN_PASSWORD` /
`SEED_SUPER_ADMIN_NAME` from the environment for non-interactive dev
use. It refuses to run twice and never prints the password.

`npm run dev` runs this for you on a first run: when the database has
no active super_admin, the launcher offers to create it before starting
the servers. Once one exists, every later account -- organization
owners, members, platform SOC analysts -- is created by **invitation**:
log in as the super_admin, create an organization (its owner gets an
invitation link), or invite members/platform SOC analysts from the
organization pages. Access to SentinelX is by invitation; contact your
organization administrator if you don't have an account.

Press **Ctrl+C** in that terminal to stop the frontend, the backend window, and the worker window this command started. It does **not** stop the Postgres/Redis containers (so the next `npm run dev` is fast) — see `npm run dev:stop` below if you want to stop those too.

The full stack `npm run dev` brings up: **Postgres** (docker compose, or a local install), **Redis** (docker compose — the background-work queue, docs/DECISIONS.md), the **backend** (uvicorn), a **worker** terminal (`python -m arq app.worker.WorkerSettings` — consumes the queue and writes a 30-second heartbeat the API reads for liveness), and **Vite**. `dev:doctor` reports Redis reachability and the worker alongside the database checks.

### Other commands

| Command | What it does |
|---|---|
| `npm run dev` | Everything above — the one command everybody uses day to day. LAN-shares by default so emailed links open on a phone (`-- --no-share` for localhost-only). |
| `npm run dev:web` | Frontend only (plain `vite`, what `npm run dev` used to do). |
| `npm run dev:api` | Backend only, in the current terminal (assumes the database is already up). |
| `npm run dev:db` | Only make sure PostgreSQL is running and migrated — starts no servers. |
| `npm run dev:setup` | Force the first-time setup steps again (reinstalls Node/Python packages even if nothing looks changed), then exits. |
| `npm run dev:doctor` | Runs every check and prints a PASS/FAIL table — starts nothing. Good first step when something's not working. |
| `npm run dev:share` | **Opt-in sharing for one run** — expose the dev environment to other devices (LAN or a temporary cloudflared tunnel); see the section below. |
| `npm run dev:stop` | Stops the backend and worker `npm run dev` started. Add `-- --db` to also stop the Postgres and Redis containers (`npm run dev:stop -- --db`). Also tears down an orphaned sharing tunnel. |

Add `--inline` (or set `SENTINELX_INLINE=1`) to `npm run dev` to run the backend AND worker as plain child processes printing `[api]`/`[worker]`-prefixed lines in the same terminal, instead of opening new windows — useful if opening new terminal windows doesn't work in your setup.

### Sharing the dev environment with another device (LAN by default)

Emails from SentinelX (invitation, verify, reset) link to `FRONTEND_URL`, which defaults to `http://localhost:5173` — a URL that only works on the machine running the dev server, so a teammate or reviewer on a phone gets "site can't be reached".

**By default `npm run dev` now LAN-shares** (decision 2026-09-23): it detects your machine's LAN IP, prints `http://<lan-ip>:5173`, and sets `FRONTEND_URL` for that session so every emailed link opens from a phone on the **same Wi-Fi** — no extra steps, no extra tools. Localhost keeps working on the laptop exactly as before. Run `npm run dev -- --no-share` for the old localhost-only behavior (e.g. on a café Wi-Fi you don't trust).

Modes (`npm run dev:share` asks; flags skip the prompt):

- **LAN (default)** — prints `http://<lan-ip>:5173` for every private IPv4 the machine has. Any device on the **same Wi-Fi** can open it; no extra tools. (Windows may prompt to allow Node through the firewall on first use — allow it for private networks.)
- **Tunnel** (`npm run dev -- --tunnel`) — starts a temporary public **cloudflared quick tunnel** (`cloudflared tunnel --url http://localhost:5173`): no account, no signup, random `*.trycloudflare.com` URL, works from **any network including mobile data**. cloudflared is an **external CLI, not an npm dependency** — the launcher never installs it; it prints the exact install command (`winget install --id Cloudflare.cloudflared` on Windows) if it's missing. Stopping the launcher (Ctrl+C) tears the tunnel down; `npm run dev:stop` cleans up an orphaned one.

Whatever mode is active, for that session only: the backend's `FRONTEND_URL` points at the shared URL (so **invitation/verification emails contain a link that opens from the other device** — the console email fallback shows the same live URL), the backend's CORS allow-list gains exactly that one origin (`DEV_SHARE_ORIGINS`, never a wildcard, gone when the session ends), and Vite serves on all interfaces with `/api` proxied to the loopback backend — the phone talks to one origin and the backend itself never leaves localhost. Nothing is written to any `.env` file.

> **Warning:** sharing exposes your local dev environment — dev secrets, seed data, weak passwords — to anyone with the URL (same Wi-Fi in LAN mode, the whole internet in tunnel mode). Stop the launcher when you're done demoing, use `--no-share` on untrusted networks, and never share an environment that holds real data.

**Emails sent while sharing was OFF keep their localhost links forever** (the URL is baked in at send time) — after switching share modes, resend the invitation and use the new email.

`npm run dev:doctor` reports whether sharing is currently active (and the URL) plus your machine's candidate LAN URLs. `backend/.env.example` documents `FRONTEND_URL`; you normally never set it by hand — the launcher sets it per session.

### Simulator: demo events for demos and tests

`tools/simulator/` sends realistic, labelled event sequences through the
real ingestion API (P07) so the SOC pages have something to show -- for
demos, and for testing detections against known input. **No new
dependencies**: it's a stdlib-only Python script run with the repo's
virtual environment from the project root.

First, get an ingestion key: log in, open **Event Sources**, create a
source, and mint a key (the full `sx_<prefix>_<secret>` key is shown
exactly once).

```
.venv\Scripts\python -m tools.simulator --list                       (Windows)
.venv/bin/python -m tools.simulator --list                           (macOS/Linux)

# See what a scenario generates without sending anything:
.venv\Scripts\python -m tools.simulator --scenario audit_log_cleared --dry-run

# Send one (make sure the backend, worker and Redis are running -- npm run dev):
.venv\Scripts\python -m tools.simulator --scenario ssh_or_windows_bruteforce --api-key sx_...

# Slow trickle of everything mixed, for a live demo:
.venv\Scripts\python -m tools.simulator --scenario mixed --api-key sx_... --rate 3
```

| Argument | Meaning |
|---|---|
```bash
npm run dev   # starts the API on port 8001 by default; SENTINELX_BACKEND_PORT overrides it
```
| `--api-key` | An event-source ingestion key (`sx_...`); required unless `--list`/`--dry-run` |
| `--scenario` | One of the names below (required unless `--list`) |
| `--rate` | Events per second (default 2) |
| `--duration` | Seconds to keep sending; `0` sends the whole scenario once |
| `--seed` | RNG seed — the same seed reproduces the exact same events (default 42) |

Scenarios (`--list` prints this too):

| Scenario | Story |
|---|---|
| `ssh_or_windows_bruteforce` | 20 failed logons, then a success, then a privileged command (22 events) |
| `privilege_escalation` | sudo → group change → permission change → `passwd root` (6 events) |
| `new_user_created` | Account created on Linux + Windows, then a first application login (3 events) |
| `service_installed` | A new Windows service registered and its process created (2 events) |
| `audit_log_cleared` | The Windows security log was cleared — critical severity (2 events) |
| `suspicious_download` | Executable downloaded with a Zone.Identifier marker and a sha256 (3 events) |
| `benign_noise` | Normal logins and activity, for false-positive testing (12 events) |
| `mixed` | Benign noise plus one brute-force attack (34 events) |

Sent events appear on the **SOC Events** page within a few seconds (the
worker normalizes them as they land; turn on the page's **Live** toggle
to watch without refreshing).

Everything the simulator sends is synthetic and labelled: every event
carries `{"sim": {"scenario": <name>}}` inside its `raw` data (so tests
can find exactly what it sent), users are role names like
`alice.analyst`, hosts are `lab-*`, and IPs come only from the RFC 5737
documentation ranges and RFC 1918 private space — never real personal
data.

The scenario generators are pinned by deterministic tests
(`backend/tests/test_simulator_scenarios.py`): a given seed always
produces the same counts and event types.

### Registering the database in pgAdmin (one-time, manual)

pgAdmin can't be scripted, so `npm run dev` prints these values the first time it sets up the database — you only need to do this once:

- Host: `localhost`
- Port: `5432`
- Database: `sentinelx`
- Username: `sentinelx`
- Password: `sentinelx_dev_pw`

In pgAdmin: right-click **Servers → Register → Server...**, put any name on the **General** tab, then paste the values above into the **Connection** tab and **Save**.

### Using a local PostgreSQL install instead of Docker

If you'd rather install PostgreSQL directly on your machine (the original approach this project used before the launcher existed) instead of using Docker, that's still supported — `npm run dev` checks whether something is already listening on `localhost:5432` and answering as the `sentinelx` user *before* it touches Docker at all, and just uses it if so.

To set that up: install PostgreSQL from <https://www.postgresql.org/download/windows/>, then in pgAdmin create a login role named `sentinelx` with password `sentinelx_dev_pw` and a database named `sentinelx` owned by it (General/Definition/Privileges tabs → Create → Login/Group Role..., then Databases → Create → Database...). Once that exists, `npm run dev` will detect and use it automatically and skip starting any Docker container.

---

## 3. Troubleshooting

**Start here:** run `npm run dev:doctor` — it checks Node/Python versions, the virtual environment, installed packages, `backend/.env`, database reachability, and whether ports 8001/5173 are free, and prints a PASS/FAIL table without starting anything.

**Docker Desktop isn't open** — `npm run dev` will tell you to open it and wait, polling automatically for up to about two minutes; you don't need to restart the command once you open it.

**Port 8001 or 5173 is already in use by something else** — the launcher tells you which port and how to find the process (`netstat -ano | findstr :8001` on Windows, `lsof -i :8001` on macOS/Linux). If it's an old SentinelX backend from a previous `npm run dev` that didn't shut down cleanly, run `npm run dev:stop` first. The backend port defaults to 8001 (port 8000 is often taken by Splunkd or similar); change it with `SENTINELX_BACKEND_PORT=9000 npm run dev` if 8001 is taken too.

**Port 5432 is occupied by a local PostgreSQL that isn't set up for this project** — either stop that local PostgreSQL Windows service (Services app → the `postgresql-x64-...` service → Stop) so Docker can use the port, or set up the `sentinelx` user/database in it as described above.

**Migrations fail** — `npm run dev` prints the last lines of the real Alembic error and its best guess at the cause (unreachable database, wrong password, missing database, or multiple migration heads). Fix that specific thing and re-run `npm run dev`; migrations are idempotent, so re-running is always safe.

**"psql is not recognized"** — that's fine, you don't need the PostgreSQL command-line tool on your PATH; use pgAdmin instead, or just let `npm run dev`/`npm run dev:doctor` do the checking for you.

**Nothing shows up under "Databases" in pgAdmin** — make sure you registered the server with the values in the pgAdmin section above, and that `npm run dev` reported the database as ready.

**`pip` tries to compile C/C++ (or `asyncpg`/`watchfiles`/`httptools` fail to build) while `npm run dev` sets up `.venv`** — your Python is 3.14+ or older than 3.10. This long error means pip found no prebuilt package for your Python version, not a bug in the project. Fix the Python version first (step 1 of First-time setup), then:

| Step | Windows | macOS/Linux |
|---|---|---|
| 1. Confirm the default Python | `py -0p` — the `*` must mark `3.10`–`3.13` | `python3 --version` must print `3.10`–`3.13` |
| 2. Install/repair it if wrong | `py install 3.12` (see step 1 above for the 3.14-still-default case) | `brew install python@3.12` / pyenv / distro packages |
| 3. Delete the wrongly-built venv | `rmdir /s /q .venv` (or `rm -rf .venv` in Git Bash) | `rm -rf .venv` |
| 4. Re-run | `npm run dev` — it recreates `.venv` with the correct Python and installs `backend/requirements.txt` | Same |

If you get stuck, take a screenshot of the exact error and send it — don't guess or skip steps.

### Advanced: running things by hand

You shouldn't normally need any of this — `npm run dev` is meant to replace it — but if you want to run a step yourself:
```
docker compose up -d postgres        # start only the database container
cd backend
.venv\Scripts\python.exe -m alembic upgrade head      # apply migrations (Windows)
.venv/bin/python -m alembic upgrade head               # apply migrations (macOS/Linux)
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8001   # run the backend (Windows)
```
Never run `docker compose down -v`, `alembic revision --autogenerate` against someone else's migration, or `backend/reset_db.py` unless you specifically mean to wipe local data — none of these are things `npm run dev` will ever do for you.

---

## 4. Notes

- Each teammate has their **own separate local database** — this is intentional. Nobody's test data is shared, and nothing about the database ever gets committed to GitHub (`.env`, `.dev-state.json`, `.dev-logs/`, and any local data are excluded via `.gitignore`).
- If you later add or change a table (a SQLAlchemy model in `backend/app/models.py`), only the person making that change runs `alembic revision --autogenerate -m "..."` and commits the resulting file in `backend/migrations/versions/`. Everyone else just runs `npm run dev` (or `npm run dev:db`) after pulling to catch up — never `--autogenerate` on someone else's change.
- **Pulling the admins/users split migration** (`f2a3b4c5d6e7_admins_users_split_and_pipeline_tables.py`): just run `npm run dev` (or `npm run dev:db`) like any other migration. It splits the old single `users` table into `admins` (super_admin/organization_admin) and a narrower `users` (soc_analyst/security_manager/it_developer/auditor), and adds the full event → alert → incident → ticket → remediation → verification pipeline schema. If you already had test accounts in your local `users` table, any super_admin/organization_admin rows are moved into `admins` automatically as part of the upgrade -- you don't need to re-register. As always, this migration was written by hand, not with `--autogenerate` -- don't run `alembic revision --autogenerate` against it or any other migration in this project.

---

## 5. QA Automation & Excel Test Report

SentinelX includes a complete QA test automation suite with an automatic, bidirectional-aware Excel reporting engine (`test_cases.xlsx`).

**Team QA Roles:**
- **Ansh** (Team Lead)
- **Riteka Singh** (QA Engineer)
- **Aanchal Rai** (QA Engineer)

### Core Principles
1. **The Code is the Single Source of Truth:**
   Tests are never manually created in Excel. Each test carries its own metadata directly in Python via the `@tc` decorator:
   ```python
   @tc(
       id="ALR-03",
       module="Alerts",
       description="Successful login after many failures raises Critical alert",
       preconditions="Org exists, built-in rules loaded",
       steps="Submit failed login sequence followed by logon_success",
       expected="Sequence matched, severity=Critical",
       type="automated",
       owner="Ansh",
   )
   def test_critical_alert(...):
       ...
   ```
2. **Strict Database Safety Guard:**
   - Tests execute **exclusively** against a dedicated local test database (`sentinelx_test`).
   - The test runner inspects `TEST_DATABASE_URL` and **immediately aborts** if it matches cloud-hosted patterns (Supabase, AWS RDS, Neon, Render, etc.) or if the database name lacks the word `test`.
3. **Detection Accuracy & Confusion Matrix:**
   - Labelled ground-truth datasets in `tests/data/` (logs, network traffic, phishing emails) evaluate threat detection performance.
   - Calculates True Positives (TP), False Positives (FP), True Negatives (TN), False Negatives (FN), Precision, Recall, Accuracy, and F1 Score.
   - Mandates a minimum 80% (`0.80`) accuracy/precision/recall threshold.
4. **Excel Report Architecture (`test_cases.xlsx`):**
   - **`Test_Cases`**: All 55 test cases sorted naturally (e.g. `AUTH-02` before `AUTH-10`), color-coded status badges, frozen panes, borders, and auto-fitted columns.
   - **`Run_History`**: Appends execution timestamp, total tests, pass/fail counts, pass rate %, git commit hash, and run duration.
   - **`Summary`**: Per-module test statistics and pass rates with overall totals.
   - **`Detection_Metrics`**: Formatted Confusion Matrix and Per-Severity breakdown.
   - **`Removed_Cases`**: Archived list of tests deleted from code with timestamps and reasons.
   - **Remarks Preservation**: Any manual notes written in the `Remarks` column of `test_cases.xlsx` are **never overwritten**.
   - **Backup Rotation**: Automatically maintains the last 5 timestamped backups in `backups/`.
   - **Lock Protection**: If Excel is open during a test run, results are saved to a timestamped fallback (`test_cases_LOCKED_<timestamp>.xlsx`) with a clear user alert.

### Everyday QA Commands
```bash
# 1. Run all tests and auto-update test_cases.xlsx
pytest -v

# 2. Preview additions/updates/removals without modifying Excel
python sync_excel.py --dry-run

# 3. Synchronize test cases from code to Excel without running tests
python sync_excel.py --sync-only

# 4. Generate a new test case with next free ID (e.g. AUTH-09)
python new_test.py --module Login --name "Verify remember me persistence" --owner "Ansh"
```

### Team Rules
- **Rule 1 (Branch):** All QA commits remain strictly on the `ansh-dev` branch locally. Do not push without TL approval.
- **Rule 2 (No Manual Excel Edits for Cases):** Never add or delete test rows in Excel. Use `python new_test.py` or write `@tc` decorated test functions in code.
- **Rule 3 (Safe DB Only):** Never point `TEST_DATABASE_URL` to staging, production, or shared team databases.
- **Rule 4 (Your Own Branch and Identity):** Each person commits only on their own branch (`ansh-dev`, `riteka-dev`, `aanchal-dev`), under their own git identity on their own laptop -- `git config user.name` and `git config user.email` must match that person's own GitHub account, never a shared or borrowed identity.
- **Rule 5 (PR Into ansh-dev):** Open a pull request from your branch into `ansh-dev`. Only the team lead merges `ansh-dev` into `main`.
- **Rule 6 (One Migration PR at a Time):** Only one Alembic migration PR may be open at once. Run `alembic heads` before and after every merge -- it must show exactly one head both times, or two migrations landed concurrently and need to be rebased into one linear chain first.
- **Rule 7 (Shared Files: Append Only):** `backend/app/main.py`, `src/App.tsx`, `docs/API_CONTRACT.md`, and `docs/DECISIONS.md` are touched by nearly every branch. Edit them only by appending a new section at the end (a new router/route line, a new doc entry) -- never reorder or rewrite another branch's existing lines in these files, so merges stay simple.

