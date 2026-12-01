# Verification checklist — S8a Auto-incident rule

No UI is built in this prompt (the toggle ships with S5's Automation
and AI page, which already exposes `auto_ticket_threshold`/
`auto_ticket_min_confidence` the same way -- `auto_incident_threshold`/
`auto_incident_min_confidence` now sit right next to them in the same
`GET`/`PATCH /api/v1/organization/ai-settings` response). Everything
below needs your machine (Postgres + the worker) -- nothing here ran
in the sandbox this was written in.

## 1. Migration

1. `alembic heads` -- confirm exactly one head
   (`f3a4b5c6d7e8_auto_incident_rule`).
2. `alembic upgrade head` on a scratch/dev database. Confirm
   `organization_settings` gained `auto_incident_threshold` (nullable
   `event_severity`) and `auto_incident_min_confidence` (nullable
   float), and `incident_alerts` gained a unique index on `alert_id`
   (`\d incident_alerts` in `psql`, or
   `select indexname from pg_indexes where tablename='incident_alerts';`).
3. `alembic downgrade -1` -- confirm all three are gone, then
   `alembic upgrade head` again.
4. `pytest backend/tests/test_migration_s8a_auto_incident.py -v` --
   both tests pass, including the one that proves the migration fails
   loudly (not silently) if a database already has one alert linked to
   two different incidents.
5. `pytest backend/tests/test_migration_invite_only.py -v` still
   passes (its hardcoded `MIGRATION_HEAD`/`PREVIOUS_REVISION` constants
   were bumped for this new migration).

## 2. The gate and the worker rule

1. `pytest backend/tests/test_auto_incident.py -v` -- all cases pass:
   off by default (no settings row, and both columns `null`),
   threshold-high creates exactly one incident for a critical alert,
   low severity creates none, a dismissed alert creates none, the
   confidence gate is genuinely half-off when
   `auto_incident_min_confidence` is `null`, a second alert on the
   same detection rule folds into the still-open incident (but NOT
   into a closed one), two organizations never cross-link, reprocessing
   the same alert never creates a second incident, and two concurrent
   calls for the same alert still leave exactly one incident/link.
2. `pytest backend/tests/test_incidents.py backend/tests/test_alerts.py -v`
   -- unaffected (the new unique index doesn't break any existing
   passing test; confirmed by grep before writing it, but worth
   re-running for real).

## 3. Settings endpoint

1. Log in as the organization owner. `GET /api/v1/organization/ai-settings`
   -- confirm `auto_incident_threshold` and `auto_incident_min_confidence`
   appear (both `null` on a fresh organization).
2. `PATCH /api/v1/organization/ai-settings` with
   `{"auto_incident_threshold": "high"}` -- confirm it saves with
   `auto_incident_min_confidence` still `null`, and `last_changed`
   updates to your name/now.
3. PATCH `auto_incident_min_confidence: 1.5` -- confirm 400
   `invalid_confidence`.
4. PATCH both fields back to `null` explicitly -- confirm they clear
   (not left unchanged -- this endpoint distinguishes "omitted" from
   "explicitly sent null" via `model_fields_set`).

## 4. End-to-end (the prompt's own DONE WHEN)

1. Set `auto_incident_threshold = "medium"` (or lower, so a brute-force
   alert's severity clears it) and leave `auto_incident_min_confidence`
   `null`, for the `demo` organization.
2. `python simulate.py --attack brute_force --count 50 --org demo` --
   confirm **exactly one new incident** appears, with a timeline entry,
   and no manual clicks were needed. If the organization also has the
   auto-ticket gate configured (`auto_ticket_threshold` +
   `auto_ticket_min_confidence` both set, low enough to pass), confirm
   **exactly one ticket** was auto-created on that incident too (the
   existing `_create_incident()` auto-ticket block, unchanged).
3. Turn `auto_incident_threshold` and `auto_incident_min_confidence`
   both back to `null` (feature off) and repeat the same simulate.py
   run -- confirm **no** incident is created.
4. Re-run the exact same simulate.py command a second time without
   resetting anything -- confirm it does NOT produce a second incident
   (the alerts it creates are either new dedup buckets, which create
   genuinely new alerts/incidents, or re-processed, which the unique
   index blocks from double-linking -- either way, no duplicate
   incident for the same underlying alert).
