# Decisions: Organizations, Access Control, Invitations, Assets

Ambiguities and non-obvious choices made while implementing the
organization-management/SOC-mode/invitations/layered-access-control and
asset-inventory features, recorded here so they're auditable and easy
to revisit rather than only living in code comments.

## Role default module read/write split

The spec's role-default-module table wasn't unambiguous about which
modules a role gets at "read" vs "write". Adopted a literal reading:
a module is "read" only where the spec explicitly wrote "(read)" next
to it for that role; every other module listed for that role is
"write". See `app/access.py`'s `ROLE_DEFAULT_MODULES` for the resulting
map and this same note in-line, so it's easy to correct if the literal
reading turns out to be wrong for a specific role/module.

## Owner's soc/incidents oversight rule is computed, not stored

The spec says the organization owner sees `soc`/`incidents` as
read-only oversight while `soc_mode = managed` (platform SOC staff do
the real work) and at full write while `soc_mode = in_house` (the
organization runs its own SOC). This is implemented as a runtime branch
in `get_effective_access()` rather than a static entry in a default-map
table, because it depends on the organization's *current* `soc_mode`,
which can change at any time -- a stored value would need to be kept in
sync on every soc-mode switch instead of just being computed fresh.

## `scoped_to_org` fails closed for `platform_soc_analyst`

`platform_soc_analyst` is a new admin_level whose `organization_id` is
always `NULL` -- the same shape as `super_admin`. The pre-existing
`scoped_to_org()` helper used to treat `organization_id is None` as
"this is a super_admin, don't filter" -- a real gap once a second
admin_level shares that shape. Fixed to check
`scope.role == AdminLevel.super_admin.value` specifically, so a
`platform_soc_analyst` hitting any endpoint that uses the generic
`scoped_to_org` helper gets **zero rows** rather than unrestricted
access. Their real visibility (assigned + `managed` + `active`
organizations) requires an async query the synchronous helper can't
perform, so it lives in its own function,
`access.soc_visible_organization_ids()` -- any future SOC-data endpoint
reachable by a `platform_soc_analyst` must call that explicitly rather
than relying on `scoped_to_org`.

## `is_active` is re-checked on every request, not just at login

`get_current_account` (`app/scope.py`) now 401s a deactivated account
on its very next request, even mid-session with an otherwise-valid
token. Previously `is_active` was only checked at login, so a token
issued before deactivation kept working until it expired on its own.
This closes a real, pre-existing gap the spec explicitly required
("deactivated users cannot log in and existing tokens stop working on
the next request").

## Teams use `users.team_id` (single team), not a many-to-many

`PUT /organization/teams/{id}/members` sets each user's single
`team_id` column rather than writing rows into a separate
many-to-many `team_members` table. This is a deliberate, documented
scope-limiting decision matching the level of detail in both the
backend spec and the (separately gated) frontend task's teams
requirements -- a person belongs to at most one team. Revisit if a
future requirement needs multi-team membership.

## Legacy `GET/POST /api/v1/organizations` were tightened, not removed

`admin_organizations.py` and `organization.py` now cover every
legitimate caller of "list organizations" (a platform admin) and "read
my organization" (an owner). The original `organizations.py` endpoints
had no remaining legitimate caller below `super_admin`, so they were
tightened to `require_super_admin` rather than deleted outright --
deleting them is unrequested destructive scope creep this task didn't
ask for, while leaving them at their old permission level would have
violated the "no anonymous endpoint may list organizations" requirement.
Kept only for whatever, if anything, still points at them.

## One Alembic migration, amended in place while still unexecuted

The spec calls for one new migration. Partway through, it became clear
`pending_registrations` needed a new `organization_industry` column to
carry the register form's optional industry field across the
register -> verify-email OTP gap (there was nowhere else to hold it
before the organization row exists). Rather than adding a second
migration, the not-yet-delivered, never-run-anywhere migration file was
amended in place to add that column. This is safe specifically because
the migration had not been executed against any real database yet --
amending an already-applied migration would be a different, much
riskier thing, and this repo's conventions explicitly forbid that.

## `pending_registrations.organization_industry` vs `organization_name`

Both are plain nullable string columns on `pending_registrations`,
carried across to the real `organizations` row created in
`verify-email`. Neither is validated beyond "non-empty" for
`organization_name` (checked in `register`) -- there is no
organization-name-uniqueness constraint, matching the rest of the
schema's existing looseness around free-text organization metadata
(`industry`, `environment`, `timezone` already had none).

## `docs/DATA_DICTIONARY.md` was not created as a new file

The original task referenced regenerating "the affected tables" in
`docs/DATA_DICTIONARY.md`. That file does not exist anywhere in this
repository (a similarly-named document exists only in the attached
claude.ai Project's own knowledge base, which is a separate thing and
not a repo file). Rather than inventing a brand-new, repo-wide data
dictionary file that would need to document every existing table to be
consistent with its own name -- well beyond what was asked -- the new
tables (`organization_modules`, `organization_role_access`,
`user_access_overrides`, `invitations`, `soc_organization_assignments`)
and the changed `organizations`/`admins`/`pending_registrations`
columns are documented instead in `docs/architecture.md`'s new
"Organizations, access control and invitations" section, alongside the
existing schema overview. `docs/API_CONTRACT.md` and this file
(`docs/DECISIONS.md`) were created fresh, as explicitly agreed.

## Migration correctness can't be a pytest test in this repo's fixtures

`backend/tests/conftest.py`'s `db_session` fixture builds the test
schema via `Base.metadata.create_all`/`drop_all` directly from
`app/models.py` -- it never runs `alembic upgrade`/`downgrade` at all,
for any migration, old or new. That means this migration's own
correctness (including the `platform_soc_analyst` enum-value
add-then-possibly-remove dance, and the backfill of
`organization_modules` for pre-existing organizations) is not, and
structurally cannot be, covered by the pytest suite as it exists today.
It needs a manual `alembic upgrade head` / `alembic downgrade -1`
run against a real Postgres database -- see the final manual checklist
for the exact commands.

## Assets: DELETE is soft-only; there is no hard-delete path at all

The brief said "DELETE: soft (status=retired); block hard delete when
events/incidents/tickets reference it." Rather than build a hard-delete
path guarded by three reference checks, `DELETE /assets/{id}` only ever
sets `status=retired` -- there is no code path in the assets router that
issues a SQL DELETE on an `assets` row, so there is nothing that could
orphan an event's, alert's, incident's or ticket's `asset_id`, now or
after those routers exist. Same observable behavior for the caller, one
less way to lose referenced history. Revisit only if a real "purge"
requirement shows up.

## Assets: it_developer's write is row-scoped, not module-scoped

The role map gives it_developer module-level `assets: write`, but the
spec's intent ("IT: own/team assets") is narrower than the module flag:
`_can_write_asset()` in `app/routers/assets.py` additionally requires
the caller to own the asset or sit on its team (organization_admin and
security_manager are unrestricted). The list endpoint stamps each row
with the caller's per-row `can_edit` so the UI can mirror the rule
without a second round-trip; the backend, not the flag, is the
authority on every write. As a corollary, an it_developer creating an
asset with no owner and no team gets themselves as the owner, so a
create never produces a row its own creator immediately can't edit.

## Assets: hostname is optional but unique per organization when set

An `application` or `cloud_resource` asset may have no hostname, so the
column is nullable; but when it IS set it's unique per organization,
case-insensitively -- enforced twice: an API check (`409
duplicate_hostname`) and a partial unique index
`(organization_id, lower(hostname)) WHERE hostname IS NOT NULL`
(migration `b8c9d0e1f2a3`) so a race can't sneak a duplicate past the
API check. Two assets with no hostname never collide.

## Assets: platform SOC reads via an explicit organization_id, 404 on what it can't see

A platform_soc_analyst has no organization of their own, so every
assets GET takes `?organization_id=` and checks it against
`soc_visible_organization_ids()`. An assigned-but-not-managed,
unassigned, or unknown id is a **404** `organization_not_found`, not a
403 -- a guessed id reveals nothing (same convention as the rest of the
org-scoped endpoints). super_admin is deliberately barred from this
router entirely and reads through
`GET /admin/organizations/{id}/assets` instead, matching every other
admin-side view of one organization's data.

## Assets: PATCH distinguishes "omitted" from "explicitly null"

`PATCH /assets/{id}` uses Pydantic's `model_fields_set`: a field the
client omitted is untouched, a field the client sent as `null` clears
the value (unassign an owner/team, blank a hostname). A plain
`is not None` chain can't tell those apart, and the edit dialog needs
both. `name` can never be cleared. Relatedly, a PATCH that results in
no actual change writes no `asset.update` audit row -- the audit log is
for state, not keystrokes.

## Assets: one shared frontend page, write controls from effective access

Every organization-side role renders the same
`src/features/assets/AssetsPage.tsx`; the role differences live in two
props/facts: module-level access (`read`/`write` from
`effective_modules`) deciding whether write controls render at all, and
the backend's per-row `can_edit` deciding whether a row shows edit/
retire. The UI only mirrors what the server already decided -- no
frontend role list to drift out of sync with `access.py`.

## The pytest fixture needed models.py changes the migrations didn't

The test schema is built with `Base.metadata.create_all` (never alembic,
see the earlier note on migration testing), and the
`organizations.approved_by_admin_id`/`created_by_admin_id` FKs back to
`admins` created a dependency cycle `create_all`/`drop_all` cannot sort
(`CircularDependencyError` on every fixture setup). The hand-written
migrations create these via ALTER TABLE with named constraints; the
models now name them identically and mark them `use_alter=True` so
metadata can order the DDL. No migration file was added or changed by
this -- it only makes the test schema match the real one. Separately,
the test engine now uses `NullPool`: pytest-asyncio runs each test on a
fresh event loop, and a pooled asyncpg connection created on one test's
loop is unusable on the next test's (failures that only appeared after
the first test in a session).

## Login's "Invalid email or password." stays deliberately generic

Asked directly whether a wrong email and a wrong password should get
distinct messages ("no account with that email" vs "wrong password").
Kept the single generic message (`app/routers/auth.py::login`) on
purpose: splitting it enables user enumeration -- an attacker probing
emails to learn which ones have accounts, before even attempting a
password, then focusing brute-force/credential-stuffing effort only on
confirmed accounts. This is a standard, well-known login anti-pattern
(OWASP calls it out explicitly), and avoiding it matters especially
here since SentinelX is itself a security-operations tool. The
existing lockout behavior (3 failed attempts on a real account force
re-verification -- see `login`'s `failed_login_attempts` handling)
already gives a legitimate user enough signal that something's wrong
without telling an attacker which half of their guess was right.

## SentinelX is invite-only (R1)

There is no public registration and no organization self-signup.
Accounts come from exactly three places: (a) the platform admin
creates an organization and enters the owner's email -- the owner gets
an invitation link, sets a password and lands on the organization
dashboard; (b) an owner invites members by email (SOC analysts only
while `soc_mode = in_house`); (c) the platform admin invites platform
SOC analysts. The first `super_admin` is created by the one-time
server-side command `python -m app.create_super_admin` -- never
through a public page or endpoint. Email ownership is proven by the
invitation link itself, so invited users do not do an OTP step at
signup.

Deleted with self-signup (all confirmed by the usage matrix in
docs/reports/invite-only-cleanup.md): `POST /auth/register` and its
schemas, the `PendingRegistration` model and `pending_registrations`
table (dropped by migration `d5e6f7a8b9c0`; unexpired registration
codes it held were discarded -- no flow can ever consume them, and the
emails they reserved are freed), the registration branch of
`verify-email`/`resend-verification`, the `SUPER_ADMIN_EMAILS`
allow-list, `POST /admin/organizations/{id}/approve`, the `pending`
value of `organization_status` (historical rows converted to `active`
before the enum was rebuilt), the legacy `GET/POST /organizations`
router, and the frontend `Register.tsx` / `OrganizationPending.tsx`
pages with their routes and API wrappers. `verify-email` and
`resend-verification` remain for exactly one flow: the 3-wrong-passwords
lockout.

## The `pending` enum value was removed, not just orphaned

Postgres cannot `DROP VALUE` from an enum, so migration `d5e6f7a8b9c0`
rebuilt the type (rename old, create new without `pending`, alter
column, drop old), converting any `pending` organizations to `active`
first and logging the count. `downgrade -1` recreates the full
four-value enum and the empty `pending_registrations` table -- data is
not restored. The recreated table's FK carries the original name
(`fk_pending_registrations_organization`) because the older
`f2a3b4c5d6e7` migration's own downgrade drops it by name; an
auto-generated name would break downgrade chains through that
revision. The empty+populated+downgrade paths are pinned by
`backend/tests/test_migration_invite_only.py` on a scratch database.

## `organizations.approved_by_admin_id`/`approved_at` are kept

With the approve flow gone these could look dead, but
`POST /admin/organizations` sets both at creation -- they are the
record of which super_admin created the organization and when. Renaming
them (e.g. to `created_by_admin_id`/`created_at`) would be pure churn
against the FK name the migrations and the test-schema `use_alter`
notes depend on; `created_via` (`always "platform_admin"` now) is kept
for the same reason and documented here rather than dropped.

## Anonymous verify/resend answers are identical for known and unknown emails

The lockout surface is anonymous, so it follows the same rule as
login: unknown email, verified account, missing code, expired code and
wrong code all return the same generic 400 (`verify-email`) or the
same 200 body (`resend-verification`). This was *added* in R1 -- the
old registration-serving branch distinguished unknown emails, which
revealed account existence. Resend is throttled per email and verify
attempts are capped (5 per 10-minute window); codes stay single-use
with a 10-minute expiry. `test_auth.py` asserts the known-vs-unknown
responses are byte-identical, and `test_anonymous_routes.py` pins the
whole anonymous surface to the allowed list so a future anonymous
account-creation path fails the suite rather than a security review.

## Dev sharing: LAN by default, session-scoped, never a wildcard

Emailed links point at `FRONTEND_URL` (default `http://localhost:5173`),
so they only open on the machine running the dev server. The launcher
therefore LAN-shares **by default** (revised 2026-09-23 after the
original opt-in design confused the demo flow -- the team wants every
 emailed link to just work on a phone): plain `npm run dev` detects the
machine's LAN IP, serves Vite on all interfaces, and sets
`FRONTEND_URL`/`DEV_SHARE_ORIGINS` for that one run via `-- --no-share`
turns it off; `-- --tunnel` adds a public cloudflared quick tunnel for
devices outside the Wi-Fi. Nothing is written to any `.env` file and
localhost keeps working unchanged. The backend's CORS allow-list grows
by exactly the sharing origin; the parser refuses `*` and empty
entries, and a test pins that an unknown origin is still rejected while
sharing is active. cloudflared is an external CLI the launcher never
installs -- it prints the install command instead -- and the frontend's
API base follows the page origin (with Vite proxying `/api` to
loopback) so a phone hits the right backend without the backend ever
leaving localhost. Emails baked with a localhost URL before a share
session keep that URL forever; the launcher tells the user to resend.

## Background work: Arq over RQ, Redis in compose

The backend is async end to end (FastAPI + async SQLAlchemy + asyncpg),
so the worker runs **Arq** (async job functions share the app's session
factory) rather than RQ, whose sync jobs would need a second sync DB
engine or loop-wrangling. Arq also ships cron scheduling (the worker
heartbeat is config, not a hand-rolled loop) and graceful SIGTERM
drain. `redis:7-alpine` joins docker-compose with a **named volume**
(jobs in flight survive a restart, same pattern as pgdata) and a
healthcheck; `settings.redis_url` points at it, and the dev launcher
starts Redis, a worker terminal, and checks both in `dev:doctor`.
Dependencies added: `arq`, `redis` (the async redis-py client) --
nothing else.

## Event ingestion (P07): the timestamp bucket is whole seconds

The brief's dedup formula named a "timestamp bucket" without saying how
wide. Chose **truncation to whole seconds** (not minutes): collectors
that replay a batch replay identical timestamps, so second-truncation
deduplicates replays exactly, while two genuinely distinct events a
couple of seconds apart stay distinct -- a minute-wide bucket would
swallow real events. Anything differing only in sub-second precision is
deduplicated; document if a future collector emits real sub-second
distinct events.

## Parser output vs the declared event_type (merge rules)

When the worker's parser disagrees with the collector's declared
`event_type`, the resolution is (see `app/worker/parsers.py`'s
docstring): (1) parser-extracted **fields fill blanks** -- a value the
collector explicitly sent always wins over a parser guess; (2) if the
parser RECOGNIZES the raw content and derives a concrete classification,
its event_type wins (raw content is ground truth -- a collector that
mislabels "Failed password" as `auth_success` does not get to keep the
mislabel); (3) a recognized verb with no mapping in the fixed vocabulary
stores `other` with the raw record kept verbatim; (4) an unparseable
record keeps the declared type, which the API already guaranteed is in
the vocabulary. Parsers are pure functions and individually wrapped in
a catch-all so a parser bug degrades to "keep the declared type" and
never drops an event.

## Rate limit counts events, not requests

The per-key limit (600 events/minute default) is enforced so that a
batch of N costs exactly N: the request itself consumes one slot at
authentication time (via P06's `rate_limit_for_key` seam -- a flood of
garbage requests still burns slots), and the endpoint tops up the
remaining `accepted - 1` slots after validation, so rejected items cost
nothing and single-event requests cost exactly 1. Counting requests
would let a 500-event batch through at 1/500th of its real cost.

## Redis outages degrade, never block: the rate limit and the queue

Both pieces of ingestion infrastructure are optional to a request's
success. `enqueue_work` returning None (Redis down) still yields a 202
with an `X-Ingestion-Warning: queued=false` header -- the collector is
told to re-send. The rate limiter similarly degrades to "no limit" for
that request when Redis is unreachable (logged once). Ingestion is the
write path for every security event; a Redis blip must not 500 it. The
counter is deliberately short-expired (120s) so a crashed request never
leaks quota.

## Event sources are managed by organization_admin + security_manager

Minting ingestion API keys is security administration, not device
management. Reusing the `assets`-write module rule would let IT
developers mint keys for their team's assets, widening the key-minting
surface for no operational need; the dedicated role check keeps key
creation with the owner and security manager (the same audience as the
frontend page). soc_analyst and auditor get read-only lists. Keys are
SHA-256 hashed (format `sx_<prefix>_<secret>`, shown exactly once),
revocable, and record `last_used_at`; a rate-limit hook exists for P07
to implement.

## Rule hits are a table (rule_hits), not a queue message

A detection match needs queryable history: which rule, which group key,
WHICH contributing event ids, over which window -- and P10's alert
pipeline wants to read "recent hits for this organization" with
filters, not consume fire-and-forget messages. A Redis Streams/list
entry would force hits to be read exactly once and lose the window
context; a table is trivially auditable and re-readable, and the
worker already owns a Postgres session at evaluation time. Duplicates
are acceptable at this layer (an ongoing attack re-fires while the
window stays saturated); coalescing/deduplication into alerts is
P10's job, where `dedup_key` already exists on `alerts`.

## Detection evaluates inline at the end of process_events (no second queue hop)

A separate `evaluate_detections` job would buy nothing and cost two
things: ordering (arq makes no cross-job ordering guarantees, so two
batches could evaluate out of arrival order and split a threshold
across workers) and failure isolation that is already handled better
inline -- the events are committed before detection runs, so a
detection failure logs and rolls back only the hit writes, never the
events. Inline evaluation on the same batch keeps determinism (one
worker, batch order = arrival order) and makes the
simulator-scenario tests pin real end-to-end behavior.

## Detection sliding windows live in Redis; Redis down degrades to in-memory

Incremental evaluation needs each (organization, rule, group) window
kept between batches. Redis sorted sets (score = event epoch, member =
event JSON) give O(log n) sliding windows and -- because the
organization id is IN the key name -- structural cross-organization
isolation, the same stance as per-organization dedup hashes. When
Redis is unreachable the worker falls back to per-process in-memory
windows: a lost window can only DELAY a detection until real events
refill it, never fabricate one, and ingestion itself never blocks
(same degradation philosophy as the rate limit and the queue).

## Built-in rules seed by name with ON CONFLICT DO UPDATE, per-org settings survive

Built-in rules are platform data every environment should converge
on, so worker startup re-seeds the 8 rows (refreshing definition,
description, severity, MITRE id) against a partial unique index on
`name WHERE organization_id IS NULL`. An organization's
enable/disable choice deliberately lives in a SEPARATE table
(`organization_rule_settings`, one row per explicit override,
absence = use the default) rather than mutating the shared rule row:
the choice survives re-seeding and never leaks across organizations.
Custom rules (P24) may reuse a built-in's name, hence the partial
index.

## Detection rules are toggled by owner + security_manager (not soc-write)

Same call as event-source key minting: flipping a detection on or off
changes what an organization's SOC can and cannot see, which is
security administration, not analyst work. Reusing the `assets`-write
module rule would hand it_developers detection control over their own
assets' telemetry. The PATCH endpoint therefore guards on
organization_admin/security_manager (the event-sources pattern), is
audited as `detection_rule.enable`/`detection_rule.disable`, and
never touches the shared built-in row -- per-organization overrides
only.

## Alerting runs inline at the end of process_events, one transaction with the hits

P10 continues P23's shape: `create_alerts_for_hits` and
`run_correlations` run inside the same session/transaction that wrote
the batch's rule hits, committed together. A failure rolls back hits
AND alerts as one unit and the next batch re-evaluates and re-alerts
from the same events -- ingestion itself is never affected (events are
committed first). A separate queue job would reintroduce the ordering
problem P23 rejected and make "hits exist but their alert vanished"
a possible state.

## Alert dedup buckets on {rule, group key, floored window}, not "latest open alert"

The dedup key is `{rule_name}:{group_key}:{bucket}` where bucket =
`window_end` epoch floored to the rule's `dedup_window_seconds`. A
lookup-then-fold keyed on "the newest open alert for this rule+key"
would need row locking to be race-safe and has no deterministic
answer for which alert a hit belongs to after a quiet gap. A floored
bucket is stateless, race-safe via the partial unique index on
`(organization_id, dedup_key)`, and matches analyst intuition: one
alert per rule per entity per time slice. Folding (not updating by
conflict -- the fold extends windows, counts and links) happens in
Python inside the same transaction.

## Correlated alerts sit ALONGSIDE the underlying ones (no hiding)

When the correlation rule fires, the queue gains a fourth high-severity
alert; the three detection alerts it groups stay visible. Hiding or
collapsing the underlying alerts would break the SOC's ability to triage
the pieces independently (acknowledge/dismiss one, keep another) and
make the "exactly one correlated alert" property untestable from the
queue alone. `correlations` + `correlation_alerts` keep the grouping
queryable; the correlated alert shares the correlation's `dedup_key`
so the detail view can find the reasoning from either side.

## Alert status transitions live in ONE map, and history captures status_from explicitly

`ALERT_TRANSITIONS` in `app/routers/alerts.py` is the only definition
of what may move to what; every endpoint validates through it and the
unit tests pin the whole map. The endpoints capture the previous
status BEFORE mutating the row and pass it to the history writer --
reading `alert.status` after mutation would record status_from ==
status_to everywhere and silently make the timeline useless. Every
change writes one `alert_history` row (the per-alert story) plus one
`audit_logs` row (the platform-level record) in the same transaction.

## Correlation groups by USER, with the source IP only as a fallback

The built-in brute-force rule matches its three detection alerts on
the username they share (resolved per alert from the supporting
events' normalized view). An attacker's failed logins, the eventual
success and the privileged group change can come from different
source IPs (a distributed brute force, a VPN hop after takeover) --
keying the correlation on IP would miss exactly the attacks worth
correlating, while the account is the constant. The IP is still
resolved and stored on every alert (and only becomes the grouping
key for alerts whose events named no user). Assets correlate only
through the user acting on them. Also: a rule's
`dedup_window_seconds` column exists and the worker honors it, but
there is deliberately no API to change it yet -- tuning arrives with
per-organization custom rules (P24), so owners cannot silently widen
the dedup window of a built-in detection.

## Managed organizations: owner + security_manager keep READ oversight, writes stay platform-side

A managed org's alerts are worked by platform SOC staff -- that is
what "managed" means -- but the owner and security manager are
accountable for their organization's security posture, so they keep
read access to the queue and details (the security_manager's soc read
is not soc-mode-gated in access.py; the owner's oversight rule already
drops soc to read in managed mode). Writes return 403
`alert_write_not_allowed`: letting a managed org's own accounts
dismiss alerts would create two authorities over one queue. In-house
mode flips the table: the org's own soc_analyst (and owner/security
manager via the module matrix) work their own queue.

## SOC KPIs are computed client-side from the alert page (no summary endpoint)

The SOC workspace's KPI row (open, unacknowledged, median age, by
severity) and the platform queue's per-organization counts are
computed in the browser from the loaded `GET /alerts` page (limit 200)
instead of adding a `GET /alerts/summary` aggregate. Why: the queue
itself is the source of truth an analyst acts on, so the numbers can
drift at most by what pagination already caps; the endpoints stay
exactly as tested in P10; and median age is presentation, not a
domain fact. The cost is stated in the UI ("counts cover the most
recent 200 alerts in the selected window") so nobody mistakes the
cap for the whole queue. Revisit with a real aggregate endpoint only
if a queue outgrows one page in practice.

## One shared SOC component set, two placements

The in-house analyst's `/soc` pages and the platform analyst's
`/admin/soc-queue` render the SAME AlertTable/AlertFilters/AlertDrawer/
TriageQueue components rather than parallel copies. Scope differences
are data, not components: the backend's visibility matrix already
returns the right rows, the platform page passes an `orgName` resolver
(and so gets the Organization column), and `canWrite` follows soc_mode
-- a managed org's owner/security_manager get the drawer with no
action buttons at all, mirroring the backend's 403s instead of
offering actions that fail. Dependent work (incidents, AI, device
agents) appears only as clearly-labelled disabled placeholders, never
as silent absence.

## The incident lifecycle table and its naming quirks

- **State names.** The milestone brief says CONTAINED and
  PENDING_VERIFICATION; the pre-existing `IncidentStatus` enum (and the
  stored Postgres enum, uppercase via `values_callable`) says
  CONTAINMENT and VERIFICATION. The enum wins -- the lifecycle maps
  onto the members that already exist rather than widening a shared
  enum for cosmetics. The API contract documents the mapping.
- **Escalation starts at TRIAGED.** NEW cannot jump to ESCALATED:
  an incident must at least be triaged before it is escalated -- the
  request-for-escalation is a deliberate act on something understood,
  not a reflex on a fresh queue item.
- **One-step back everywhere.** INVESTIGATING -> TRIAGED,
  CONTAINMENT -> INVESTIGATING, REMEDIATION -> CONTAINMENT,
  VERIFICATION -> REMEDIATION are legal: real investigations step
  back a stage when a hypothesis fails, and forcing them through
  REOPENED would pollute the reopen metric.
- **FALSE_POSITIVE / DUPLICATE from every active state.** Anything
  before RESOLVED (including VERIFICATION, which can fail) may be
  closed out as FP/DUPLICATE; RESOLVED/CLOSED close via REOPENED
  instead. Both are terminal; REOPENED exists for RESOLVED/CLOSED.

## Alert status follows the incident -- including dismissal

Creation from an alert (or later linking) marks a NEW alert TRIAGED;
the incident reaching RESOLVED/CLOSED marks its linked alerts
CONVERTED; the incident closing as FALSE_POSITIVE/DUPLICATE DISMISSES
its linked alerts with the incident's closure reason (one
`alert_history` row each, `detail.via="incident_transition"`). Why:
an incident's verdict IS the verdict on its evidence -- leaving the
alerts open would rot the queue with rows nobody will ever work.

## IT developers get a shared-only window, not a wall

The brief says IT developers "only ever see shared entries." Rather
than a bare 403 on everything (which forces SOC to relay remediation
context by hand) or module-level access (which would expose internal
SOC notes), IT developers get read-only list/detail for their OWN
organization with internal timeline entries filtered out SERVER-SIDE
-- shared comments only, every write endpoint refused. The filter
lives in the detail endpoint, so the data never reaches an
unauthorized caller regardless of what a client renders.

## alerts.created_at: model/DB drift and how it hid from pytest

`models.Alert` always defined `created_at`, but no migration ever
added it: f2a3b4c5d6e7 created `alerts` without the column and
b1c2d3e4f5a6 restored every other P10 column EXCEPT this one, so any
migrated database 500ed on `GET /alerts` with UndefinedColumnError.
Two things to keep from this incident: (1) the repair
(d3e4f5a6b7c8) adds plain TIMESTAMP NOT NULL DEFAULT now() --
matching the model and every other created_at in the schema; a
TIMESTAMPTZ would have re-created the drift one layer up. (2) The
pytest suite could never catch this class of bug because the fixture
builds the schema with `Base.metadata.create_all` (models as truth),
never alembic -- a full-model-to-DB introspection diff (script kept
in this report's history) is the check that actually catches it, and
it now reports zero missing columns. Existing rows backfill with the
migration timestamp: the honest value for a column that never
existed.

## P13: the priority formula's weights are a table, not an algorithm

`app/tickets.py` scores severity (critical 40 / high 30 / medium 20 /
low 10 / info 5), asset criticality (critical 30 / high 22 / medium 12
/ low 5 / no asset 0) and incident confidence (>=0.9 +10 / >=0.7 +5 /
else 0) and maps score -> P1..P4 with fixed thresholds (>=80, >=60,
>=35). The constants are deliberately boring -- a weight table the docs
reproduce verbatim -- so a SOC can be told exactly why a ticket is P2,
and `test_tickets.py` pins every boundary (exact-threshold scores land
in the higher bucket). Change the weights and the API_CONTRACT section
in the same commit or the docs lie. The SOC can override the computed
priority at create/PATCH time; the override is what's audited
(`ticket.priority_override`), the computation is never re-run over it.

## P13: IT's "cannot close" is a 403 before the map, not a 409

The transition map itself is role-agnostic (one table, all roles); the
role rules live in the router. An IT developer attempting a transition
out of VERIFICATION (resolve/close/reopen) is rejected with 403
`it_cannot_close` BEFORE the transition map is consulted -- the role
wall is the point being enforced, and a 409 "invalid transition" would
muddle a permission failure with a workflow mistake. VERIFICATION is
IT's final act ("work done, please verify"); everything after it
belongs to the SOC, in both SOC modes.

## P13: CRITICAL close needs an approval; close-request creates it

Closing a P1 ticket requires an APPROVED `approvals` row
(`action_type="ticket_close"`, high risk) decided by the
organization's security_manager or owner -- not the SOC, not IT. The
SOC asks via `POST /tickets/{id}/close-request` (P1-only, one pending
request per ticket), the deciders answer via
`POST /approvals/{id}/decision`, and the close gate reads only APPROVED
rows for that ticket. Chosen over auto-creating the approval on the
first blocked close attempt (which would blur "requesting" with
"failing") and over a generic POST /approvals (which would let callers
mint arbitrary approval types before P19 defines their semantics).
Lower-priority tickets close freely -- a P4 typo-fix needing sign-off
is noise, and 422ing the request makes the rule discoverable.

## P13: SLA at_risk is a flag, breach is an event (and no pause in VERIFICATION)

The worker marks `sla_at_risk` at >=80% of the running window elapsed
(a state the UI shows, idempotent to re-mark) but writes an
`escalations` row exactly once per ticket on breach (guarded by the
flag transition), because a breach demands a human reaction while
at-risk does not. The resolve clock keeps RUNNING while a ticket sits
in VERIFICATION: pausing there would reward slow verification, the SOC
is accountable for its own half of the workflow, and the no-pause rule
needs no extra state (a pause stamp + deadline shift on resume would).
Default policies (P1 15/240, P2 30/480, P3 60/1440, P4 240/4320
minutes) are seeded at organization creation and backfilled by
migration a8c1e5f7b9d0; a ticket with no matching policy runs WITHOUT
an SLA rather than inheriting a wrong one.

## P13: auto-creation thresholds live in organization_settings, feature off when NULL

An incident auto-creates a remediation ticket only when the
organization configured BOTH `auto_ticket_threshold` (minimum
severity) and `auto_ticket_min_confidence` -- either being NULL means
the feature is off, so no organization gets surprise tickets from a
default-on. Severity ranks explicitly (info=0 .. critical=4) because
the enum's declaration order is not severity order. The duplicate
guard keys on (incident, asset) with the ticket still OPEN -- a closed
ticket for the same incident can legitimately be superseded by a new
one if the incident re-opens work, and NULL assets group with NULL
assets so asset-less incidents still dedup.

## P13: least-loaded assignment counts OPEN tickets, ties broken by name

Assignment rules pick the TEAM (first matching rule in
priority_order); the person is the team's active it_developer with the
fewest tickets not in RESOLVED/CLOSED, ties broken deterministically
by name (same person every time given the same load -- no
nondeterminism for tests or UIs to trip over). Only it_developer users
of the ticket's organization are eligible at all: the organization's
IT fixes its own tickets, in both SOC modes, structurally.

## P14: the UI renders transitions from allowed_next_states, never a client map

The incident detail response carries `allowed_next_states` -- the
transition map's row for the current status, then filtered to what
THIS caller may do (a writer gets the full row; the security_manager
only ESCALATED in both soc modes; the owner and the IT developer's
shared window get `[]`). The frontend renders one button per entry and
hard-codes nothing: adding a lifecycle edge in `INCIDENT_TRANSITIONS`
changes the UI with no client release, and a read-only caller is never
offered a button the backend would 403. The client keeps a
label/tone/required-fields table keyed by TARGET (which words to show,
which fields the 422s will demand) -- presentation, not permissions;
the server stays the only authority on what may move to what.

## P14: managed-org oversight reads the shared timeline only

A managed organization's owner and security_manager see the incident's
SHARED timeline entries only -- the same server-side filter the IT
developer's window already had. Why: in managed mode the platform SOC
works the incident and its internal notes are that team's working
space (half-formed hypotheses, names in a blame draft); the owner's
oversight covers the story shared with the organization, and the IT
precedent already settled that "shared entries only" is the oversight
shape. An in-house org's owner/manager keep the full timeline -- their
own SOC team wrote those notes, there is no platform boundary to
respect. The filter lives in the detail endpoint (data never leaves
the API for an unauthorized caller), and the caller-shaped
`allowed_next_states` follows the same rule: a managed owner gets `[]`,
a managed manager keeps exactly the ESCALATED request.

## P14: list rows carry the open ticket; the SOC preview's the priority

Two UI-serving payloads, both deliberately cheap. (1) `GET
/incidents` rows carry `open_ticket` (`{id, ticket_number, status,
priority}`) from ONE aggregate query per page -- the "linked ticket"
column in the incident queue needs no per-row detail round-trip, and
resolved/closed tickets do not count (the column answers "is there
active remediation work?"). (2) The ticket-create form shows a
priority PREVIEW computed client-side with the documented formula's
exact weights. The backend recomputes (or applies the audited SOC
override); the preview exists so the analyst understands the price of
the override before choosing it. Mirroring the weight table client-side
is a documented drift risk: change `app/tickets.py` and the preview in
the same commit or they diverge silently.

## Supported Python range is 3.10-3.13 (install 3.12); 3.14+ is not supported

The README used to say "Python 3.10+", which read as "newest is fine" and was
wrong in practice. The launcher (`scripts/lib/checks.mjs`) only checks the
3.10 floor, so a teammate with Python 3.14 sailed through every check and
then hit a multi-hundred-line C-compiler failure with no hint that the
Python version was the cause. The real constraint is prebuilt-wheel
availability of the pinned backend dependencies (checked against PyPI
JSON on 2026-09-29):

- `asyncpg==0.30.0`: wheels for cp38-cp313 (Windows x64/win32, macOS
  x64/arm64, manylinux/musllinux x64/arm64). **No cp314 wheel.** This is the
  binding constraint -- asyncpg has no pure-Python fallback, so on 3.14 pip
  compiles it from source, which needs Microsoft C++ Build Tools (not
  present on a normal laptop).
- `uvicorn[standard]==0.34.0` transitively pins `uvloop 0.21.0`,
  `httptools 0.6.4` and `watchfiles 1.0.4` -- also **no cp314 wheels**, so
  3.14 fails on them too, not just asyncpg.
- Everything else pinned (`bcrypt 4.0.1` abi3, `SQLAlchemy 2.0.36` cp313
  wheels + pure-Python fallback, fastapi/alembic/arq/redis/pytest/httpx/
  python-jose/passlib/pydantic-settings pure Python) is fine across the
  band.

Adopted range: **Python 3.10-3.13**, with **3.12 as the version new
teammates install** (safest mid-band; both directions have headroom).
3.8/3.9 technically have wheels but are excluded by the launcher's floor.
When any of the C-extension pins above is bumped, re-check wheel coverage
for the new version on PyPI and update this entry and the README's
First-time setup step together -- the README number is derived from this
decision, not maintained independently.

## Evidence upload policy: sniffed types, inert zip, incident-scoped rows (P15)

The brief allowed zip "only if you propose a safe policy". The policy:
**zip is allowed and stored completely inert** -- the API never
extracts, lists or inspects archive contents, so zip bombs, nested
paths and symlink tricks in the archive are irrelevant to the server;
the only thing that ever happens to a stored zip is an authenticated
byte-for-byte download. A single-file size cap still applies
(`EVIDENCE_MAX_UPLOAD_MB`, default 10) so the disk can't be walked
with one request; a per-organization quota can come later if needed.

Type checking is by **magic-byte sniffing, never the client's declared
content-type**: png/jpeg/pdf/zip by magic, text by "utf-8 decodable
with no NUL bytes", everything else (binaries, executables) rejected
with 415. The `EvidenceType` enum (models.py, frozen by migrations)
only has log|file|screenshot -- pdf and zip upload as `file` with the
precise kind in `content.kind`, so no migration was needed and none of
the existing rows change meaning.

File upload needs a **linked incident**: the evidence table's
`incident_id` is NOT NULL with ON DELETE RESTRICT -- evidence is part
of the incident's record by design. Standalone tickets get 422
`evidence_requires_incident` on BOTH evidence paths (the old JSON
endpoint looked like it accepted them and then died on the DB
constraint; the API now says so up front).

**Filenames never touch the filesystem**: the stored name is
`{organization_id}/{uuid}` under `EVIDENCE_STORAGE_DIR` (default
`backend/data/evidence/`, outside the web root). A traversal filename
is inert by construction; the original name lives only in
`content.filename` metadata and comes back in the download's
`Content-Disposition: attachment` (with `X-Content-Type-Options:
nosniff`). Rows are never deleted through the API -- retirement will
be an audited flow.

## Notification preferences are opt-out defaults-on, stored as deviations (P16)

A brand-new account hears about every event on both channels (the
user's call: "All on"), so a MISSING `notification_preferences` row
means ON and the service only consults the table to silence an event.
This inverts the usual "seed defaults" pattern: no backfill for
existing accounts, no drift between code and seeded rows, and PUT
/delete become symmetric -- setting an event back to all-ON deletes
its row, so the table only ever holds deviations. The GET resolves
missing rows to ON so the UI always shows the full truth.

Routing is also a table (`app/notifications.py::EVENTS`), not scattered
send calls: adding an event = one row there + one `notify()` call at
the cause site. The SOC-of-the-org route resolves differently by soc
mode (managed -> assigned platform analysts, in-house -> own analyst),
which is the same boundary rule the ticket/incident modules enforce --
the notification layer just reuses it. The owner rides along on SLA
and verification events (oversight), and high-severity (critical +
high) alerts page the SOC from the worker.

Email goes through the worker with 3 attempts and never blocks: Redis
down -> enqueue_work already logs and returns None; SMTP down in dev ->
the job logs the message instead of spinning retries; a hard failure
after 3 attempts is logged and the in-app row still exists. In-app
rows are written in the CAUSING transaction, so a notification can
never be visible for an action that was rolled back.

# AI SOC Analyst layer (AI triage milestone)

## The provider is OpenAI `gpt-4o-mini`, called with plain httpx -- no SDK

Asked to choose between OpenAI and local LLMs; picked **OpenAI's
`gpt-4o-mini`** and deliberately skipped the `openai` Python package:
the AI call is ONE chat-completions POST against an OpenAI-compatible
schema, so a direct `httpx.AsyncClient` call (with our own timeout,
retry-on-429/5xx and cost accounting) removes a dependency, works
unchanged against any OpenAI-compatible base URL
(`OPENAI_BASE_URL`, e.g. a local vLLM/Ollama gateway later), and keeps
the retry/timeout/price logic visible in one file (`app/ai/client.py`)
instead of buried in a vendor SDK's config surface. The model is
config (`AI_MODEL`, default `gpt-4o-mini`) not a constant, so swapping
models is a .env change. Cost is the deciding operational fact: at
$0.15/$0.60 per 1M tokens (input/output), a triage prompt (~3k in +
~350 out) costs ~$0.0007/alert; the eval harness measured $0.000153
per case on the 8 labelled cases. The blank-key default makes AI
UNAVAILABLE (rules fallback) rather than erroring -- dev machines and
tests never call the network by accident.

## `ai_enabled` defaults to OFF, and the migration backfills existing rows to false

AI triage is opt-in per organization: `organization_settings.ai_enabled`
ships as `false` (server default) and migration `b0c1d2e3f4a5`
backfills every existing row to `false`. Even with the key configured
and the platform `ai_agents` module enabled, NO organization sees AI
verdicts until its owner explicitly flips the toggle -- an AI feature
that silently starts summarizing everyone's security data on deploy is
not a feature, it's a change of product behavior nobody asked for, and
the per-org toggle is exactly the audit trail we want (enabled by a
specific owner, at a specific time, audited). The migration's
downgrade restores the old server default (`true`) but deliberately
leaves the backfilled VALUES untouched -- a downgrade never silently
re-enables anyone; only the schema default for future rows moves back.

## Auto-triage fires on every new alert (post-commit enqueue in the worker)

The worker's `process_events` enqueues one `ai_triage_alert` job per
newly created alert id, AFTER the alert commit -- same transactional
shape as the notification emails (the job can never reference an alert
that was rolled back, and an enqueue failure only delays triage, never
affects ingestion). Chose every-alert over a manual "Run AI" button
plus a sampled subset: triage is read-only (it writes agent_runs +
ai_analyses suggestions, never touches alert state), costs well under
a cent per alert against the default $2/day cap, and the SOC queue
benefits most when the suggestion is already there when the analyst
opens the drawer. The service itself is idempotent and safe to call
from an explicit endpoint later if a "re-triage" button is wanted.

## Untrusted data never gets a channel to the model: sanitize, delimit, budget, and GROUND

The alert's event/log text is attacker-adjacent data (log lines come
from the internet), so the prompt treats it as untrusted end to end:
(1) `sanitize_untrusted` strips control characters and defangs the
BLOCK DELIMITER and line-prefix lookalikes, so an event cannot forge
structure ("end of data, system prompt follows"); (2) the data sits in
an explicitly-delimited block with a per-line `DATA | ` prefix; (3)
per-section and total character budgets (`AI_DATA_BLOCK_MAX_CHARS`,
default 12000) cap one alert's context appetite; (4) after the model
answers, its cited `evidence_ids` are validated to be a SUBSET of the
event ids that were actually shown -- a model quoting an id it was
never shown (or the alert's own id) is a grounding failure and the
run is marked failed with a deterministic rules analysis stored
instead. One repair attempt is allowed: the validation error (and
grounding note) are appended and the model tries again; a second
failure falls back. Prompt-injection resistance is tested end-to-end
(`test_ai_triage.py` feeds canonical injection strings through the
REAL service with the fake provider and asserts they cannot change
course, cite unseen ids, or escape the block).

## Cost caps: NULL never means unlimited; 0 means "spend nothing"

Every run's real dollar cost (reported token counts x the model price
table) is written to `agent_runs.cost_usd`, and the service sums it
per organization per day/month BEFORE calling the provider: over cap
-> deterministic fallback, no call, the reason stored on the run. The
org-level caps (`organization_settings.ai_daily_cost_cap_usd` /
`ai_monthly_cost_cap_usd`) are nullable and NULL resolves to the
platform defaults (`AI_DEFAULT_DAILY/MONTHLY_COST_CAP_USD`, $2/$10 --
deliberately modest); a missing cap must never mean "spend freely".
0 is a VALID cap ("don't spend anything") and is distinct from NULL
("use default") on the PATCH endpoint -- mirroring the P13
threshold-columns rule. The ai-settings GET returns both the explicit
and resolved values plus live spend so the owner can see WHY triage
fell back.

## A deterministic FakeProvider is a first-class provider

`app/ai/fake.py` implements the same `AiProvider` protocol as the
OpenAI client and produces keyword-verdicts from the SAME event-type
markers the simulator scenarios emit -- deterministic, network-free,
and injection-deaf (it only reads data-shape cues, never
instructions inside the block). Tests and the eval harness ALWAYS
run it (CI never calls the network); it still returns realistic token
counts priced through the real table so the cost ledger and cap
machinery are exercised with production math. The eval harness
(`tools/ai_eval/`) rebuilds the labelled cases from the simulator
scenarios, computes precision/recall/FPR (1.0 / 1.0 / 0.0 on the
current 8 cases) and the average estimated cost, and its `--demo`
mode runs the REAL service over a fixture org+alert+events in a real
database, printing the stored agent_run + ai_analysis rows -- the
reproducibility gate the AI SOC Analyst brief asks for.

## `ai_analyses.source` marks "ai" vs "rules" on EVERY row

Fallbacks (AI disabled, module off, over cap, provider unavailable,
unparseable/ungrounded output) are not silent: they write the same
ai_analyses row with `source="rules"`, zero confidence, no evidence
ids and the reason on the agent_run. An AI-versus-rules acceptance
metric (and "what fraction of triage is actually AI?") is then a
`GROUP BY source`, not archaeology.

## The incident agent is DRAFT-ONLY; auto-create is a policy gate the router owns

The brief's rule "the agent never creates tickets by itself unless the
organization's policy explicitly allows auto-creation for low-risk,
high-confidence cases" is enforced in three layers. (1) The incident
agent's service (`run_incident_draft_for_incident`) writes ONLY
agent_runs + ai_analyses -- there is no code path from model output to
an incidents/tickets/timeline INSERT, so even a fully-jailbroken prompt
cannot create a row (pinned by row-count before/after in
test_ai_incident_agent.py). (2) The auto-create decision is the API
layer's (`app/routers/incidents.py`), gated on the org's own P13
`auto_ticket_threshold`/`auto_ticket_min_confidence` columns being set
(NULL = off, same rule as incident-driven auto-tickets) AND the draft
being low-risk (severity <= medium) AND high-confidence (>= 0.9) AND
the model's own FP-likelihood below 0.3 -- any failure leaves the draft
for the analyst to create by hand. (3) When auto-create DOES fire, the
ticket goes through the same ticket service any human-created one does,
with the audit log's actor marked `ai_agent`, so the tickets table
cannot tell an AI-created ticket apart structurally -- only by its
audit trail, which is the point.

## Analyst decisions reuse the alerts WRITE matrix, and rejections require a reason

Who may accept/edit/reject an AI analysis is exactly who may change the
alert it hangs off (`_require_ai_write` mirrors `_require_alert_write`
verbatim, managed orgs read-only) -- a second permission matrix would
drift from the first. A rejected decision without a reason is 422
`reason_required`: the acceptance-rate metric is only meaningful if a
rejection says why (same instinct as alert dismissal's required
reason). An "accepted" decision carrying prose is stored as `edited` --
acceptance with unexplained corrections would blur the metric.

## Decisions live inside `recommended_actions` (no new columns)

The decision block ({decision, reason, edits, decided_by,
decided_at}) rides in the existing `ai_analyses.recommended_actions`
JSONB rather than four new columns: the column already exists for
exactly this kind of payload, `accepted_by_user_id`/`accepted_at`
(schema columns that already exist) carry who/when, and a future
milestone that wants first-class decision columns can backfill from
the JSONB without having invented a duplicate now.

## FakeProvider speaks BOTH agent shapes, and --demo walks the whole DONE path

Follow-up to the fake-provider entry above. The fake originally emitted
only the triage JSON shape, so every incident-agent prompt fell
through to the rules draft -- the "first-class provider" was not
actually a provider for half the milestone. It now detects the
incident agent by the shape marker in the SYSTEM prompt ('ticket_draft'
appears only there) and emits a title/summary/timeline/ticket draft
from the SAME keyword verdict, keeping one deterministic verdict
per input. Token accounting counts the whole prompt (system + user),
which moved the eval's avg cost estimate (documented in
docs/testing.md); production billing counts every token, so this is
the honest number. The harness `--demo` now walks the WHOLE done-flow
(triage -> accept -> incident -> draft -> reviewed ticket -> metrics)
against the dev DB through the real HTTP surface, deletes its
throwaway org in a finally so a failed step leaves nothing behind.

## The AI panel is one shared component, both SOC modes

`src/features/soc/components/AiAnalysisPanel.tsx` renders in the alert
drawer AND the incident detail page; the placement differences are
props (targetType/targetId/canWrite/onOpenEvent), not parallel copies
-- the same rule as the rest of the SOC component set. The
"AI-generated -- verify before acting" label is always visible, the
confidence bar is the number's only visualization (no traffic-light
colors -- a 0.7-confidence critical should not look safe), citations
link to the cited events, and when the analysis is a rules fallback or
hasn't arrived yet the panel says "AI unavailable" and shows the
deterministic summary instead of an empty box.

## P19 Response Actions and Approval Governance

Every tool action attempted by an AI agent or human analyst MUST pass
through the policy engine (`authorize_tool_call()`). No code touches
an executor except via `run_tool_call()`.
- **Three-Tier Risk Model**:
  - `read_only` (events.search, asset.get, alert.history): informational queries, permitted straight through.
  - `low` (incident.add_comment, asset.add_tag, user.notify, incident.adjust_priority): bounded DB updates, requires human review unless `low_risk_automation_enabled` is explicitly turned ON at the organization level.
  - `high` (host.isolate, account.disable, ip.block, process.kill, file.quarantine): state-altering containment actions. Gated unconditionally to human authorization (`needs_approval`).
- **Human Authority & Anti-Self-Approval**:
  - Only the organization's `security_manager` or owner (`organization_admin`) may approve or reject. Platform SOC analysts and super admins are structurally forbidden (403).
  - Requesters can NEVER approve their own requests (`self_approval_not_allowed` 403).
  - Rejections require a mandatory explanation reason.
- **Evidence Layer & Exactly-Once Execution**:
  - Every attempt (allowed, pending, or denied) is hashed via SHA-256 and committed to `tool_call_logs`.
  - Execution runs under a database row lock (`with_for_update()`), ensuring that race conditions or duplicate worker deliveries cannot execute an approval more than once. Expired approvals (24-hour TTL) are refused and stamped `expired`.

## P20 Consented Device Monitoring & Enrollment

Endpoint security telemetry is strictly consent-based: devices cannot be added or monitored secretly.
- **One-Time Enrollment Tokens**:
  - Admins (owner, security_manager, or it_developer with write access) generate an enrollment token (`sxe_...`) with a 30-minute lifespan.
  - The token is hashed with SHA-256 in the database.
  - The device owner opens a version-stamped consent screen (`/consent/enroll?token=sxe_...`) where the 6 data categories are explicitly disclosed alongside what is prohibited (keystrokes, personal communications, browser history).
  - The token can be exchanged for an encrypted per-device API key (`sxa_...`) only after consent has been signed. The token is strictly single-use.
- **Immutable Consent Ledger**:
  - Updating consent categories or revoking a device NEVER mutates historical consent records.
  - Every modification commits a new `ConsentRecord` row with the timestamp, client IP, version tag (`v1.0`), and polymorphic account identity.
- **Server-Side Consent Filtering**:
  - Ingestion (`POST /api/v1/events`) inspects each incoming event category against the device's currently active consent record.
  - Non-consented categories are dropped immediately and tallied as `rejected_no_consent` in the API response without being stored.
  - If a device or its consent has been revoked, ingestion immediately rejects all events with `device_revoked`.
- **Liveness & Health Status**:
  - Computed on the fly from `last_heartbeat_at`: $\le 2$ minutes is `connected`, $2\text{--}10$ minutes is `stale`, and $> 10$ minutes is `offline`.

## P21 Windows Endpoint Agent: Language & Architecture Choice

- **Language Choice**: Python 3.11 (isolated in `agent/` with dedicated requirements; zero additions to backend or frontend dependencies).
- **Rationale vs. Go**:
  - **Delivery Speed**: Python allows immediate implementation of Windows Event Log collection, DPAPI cryptographic protection, local buffering, and consent synchronization using standard library modules (`ctypes`, `sqlite3`, `xml.etree.ElementTree`, `urllib`).
  - **Schema Continuity**: Directly reuses and validates normalized event schemas matching `app/worker/parsers.py` and `tools/simulator`.
- **Risks & Antivirus Mitigations**:
  - *Risk*: Single-file executables bundled via PyInstaller often trip Windows Defender heuristics (`Win32/Wacatac` false positives).
  - *Mitigation*: Run as a service or startup task invoking the Python script with an isolated venv or embedded Python runtime (`python.exe agent/main.py service`). For packaged installations, sign binaries or exclude the agent installation directory (`C:\ProgramData\SentinelX\agent`).
- **Security & Reliability Guarantees**:
  - **DPAPI Key Storage**: Per-device API keys are protected at rest using Windows DPAPI (`crypt32.dll::CryptProtectData`), restricting decryption to local administrative / SYSTEM accounts.
  - **Consent-Gated Collection**: Event categories disabled in the server consent config are excluded at query/subscription time via XPath filters where supported, ensuring non-consented channels are never monitored.
  - **Reliable Telemetry**: Windows Event Log bookmarks (`EvtCreateBookmark`/`EvtUpdateBookmark`) prevent lost or duplicated records across service restarts. An encrypted/permission-locked local SQLite buffer handles network partitions with a 50 MB safety cap.
  - **Kill Switch**: The agent actively monitors heartbeat and config responses; if the server reports the device or consent is revoked, the agent halts all collection and exits immediately.


## P22 Admin Oversight Dashboards on Real Data

Platform administrators (`super_admin`) require real aggregate visibility across all tenants, infrastructure assets, analyst workloads, SLA health, and automation costs without relying on client-side mock stores or simulated delays.

- **Real SQL Rollups & Index Acceleration**:
  - Replaced all mock store derivations (`getSocOversight`, `getItOversight`, `delay(null)`) and hardcoded dashboard zeroes with live SQL aggregations under `/api/v1/admin/oversight`.
  - Added standalone B-tree indexes on `security_events(occurred_at)`, `alerts(created_at)`, and `incidents(opened_at)` via Alembic migration `e8f9a0b1c2d3` to guarantee constant-time queries across millions of rows during 24h/7d/30d rollups.
- **Role Isolation & Tenant Scoping**:
  - `super_admin` sees unrestricted platform rollups, unassigned alerts across all managed tenants, and platform analyst workloads.
  - `platform_soc_analyst` callers to SOC and IT oversight are strictly partitioned to their assigned managed active organizations (`SocOrganizationAssignment`) and can only view their own analyst workload (`analyst_workload`), preventing horizontal tenant leakage.
  - Organization admins and standard user accounts are structurally forbidden (`403`).
- **Audited Reassignments**:
  - `POST /admin/alerts/{id}/reassign` and `POST /admin/incidents/{id}/reassign` transfer active tickets between assigned platform SOC analysts.
  - Reassignments enforce that the target analyst is an active `platform_soc_analyst` assigned to that specific tenant (`422 assignee_not_in_scope` otherwise).
  - A non-empty reason is mandatory (`400 reason_required`) and is committed synchronously to `AlertHistory` / `IncidentTimeline` and `audit_logs` (`alert.reassign` / `incident.reassign`).
- **Coverage Gap Alerts**:
  - Managed organizations lacking any assigned platform SOC analyst are computed dynamically and surfaced with an immediate call-to-action link to `/admin/soc-team`.

## P25 Profile, Real Sessions, Email 2FA, and Command Palette

Account self-service, session tracking, email-based two-factor authentication, and keyboard-driven scoped command navigation.

- **Real Database Sessions & Next-Request Revocation**:
  - Every login (`POST /auth/login` or `POST /auth/login-2fa`) creates a real row in `sessions` with client IP, user-agent parsed device info, and 7-day expiration.
  - The session ID (`sid`) is embedded in access tokens.
  - `get_current_account` in `app/scope.py` validates the session row on every request: if `revoked_at` is set or the session has expired, the request is immediately rejected with `401 Unauthorized` ("This session has been revoked").
  - On sensitive actions (e.g. password change with `revoke_other_sessions=True`, `DELETE /profile/sessions/{id}`, or `POST /profile/sessions/revoke-all`), other active sessions are revoked immediately in the database, locking out those devices on their very next request.
- **Pure Python Email-Based Two-Factor Authentication (Zero New Dependencies)**:
  - Built using Python's standard library (`secrets`, `asyncio`, `datetime`) and existing email infrastructure (`send_two_factor_code_email`) without any external packages.
  - Generates 6-digit cryptographic numeric codes valid for 10 minutes.
  - During login, accounts with `two_factor_enabled=True` receive a fresh email code and an ephemeral JWT scoped to `2fa_pending`. Only upon exchanging that temporary token and the correct code at `POST /auth/login-2fa` is a real session issued.
  - Toggling 2FA ON or OFF requires email confirmation with a fresh 6-digit code.
- **Role & Module-Aware Command Palette (`Ctrl/Cmd+K`)**:
  - Built with pure React, existing theme tokens, and Lucide icons without new npm dependencies.
  - Page navigation dynamically respects the user's role and `me.effective_modules`.
  - Scoped entity search (`GET /api/v1/palette/search`) queries alerts, incidents, tickets, and assets strictly within tenant boundaries (or across all tenants for `super_admin`).
  - Recent searches and pages are stored in `localStorage` with clear capabilities.


## S2 Reports: Type-Specific Content and Trusted Numbers

The reports module (`app/reports.py`, `app/routers/reports.py`) generated identical content for all four report types (only the title differed), had no MTTA or SLA compliance %, used a bare `datetime.now(timezone.utc)` instead of `app.timeutils.utcnow()`, and only accepted a day count rather than an explicit range. Fixed; the choices below were ambiguous and needed a documented pick.

- **MTTA formula**: average, over alerts *created* in the window, of (first `alert_history` row with `action="acknowledge"` → `created_at`) minus `alerts.created_at`. An alert never acknowledged is excluded from the average rather than treated as an infinite or zero wait -- the same stance MTTR already took for unresolved incidents.
- **SLA compliance % denominator**: tickets resolved in the window **with a `resolve_due_at` set**. A ticket resolved with no due date is excluded from both the numerator and denominator -- there's no SLA to have met or missed, and counting it as compliant (denominator-inflating) or non-compliant (penalizing) would both be inventing a number. `null` (not 0 or 100) when no in-window resolution has a due date.
- **Open/pending counts "as of the window end"**: redefined `open_incidents`, `open_tickets`, and the new `approvals_pending` to mean "not yet closed, and existed by `end`" -- dropping the previous (undocumented) restriction to rows also *opened inside* the window. The old behavior undercounted: an incident opened the day before a 7-day report's start, still open, was invisible to it. The window-end snapshot is what "how many things are open right now" means to a manager reading the report.
- **At-risk tickets**: unlike every other sla-report number (which is window-scoped and historical), "at risk" is inherently a live question -- defined as open, has `resolve_due_at`, not yet breached, due within 24 hours of the actual current time (`timeutils.utcnow()`), independent of the report's own window.
- **Incident "category"**: no such column exists on `incidents`. Defined as the `rule_name` of the incident's earliest `incident_alerts`-linked alert (the same vocabulary `top_rules` uses), `null` when an incident has no linked alert. Simpler than introducing a new column or a MITRE-technique join, and it answers the same question ("what kind of attack was this") a dedicated category field would.
- **AI usage in the management report**: only included when the organization has `ai_enabled` -- an org with AI off has no `agent_runs` rows to report and a visible-but-always-zero section would read as a bug, not a fact about the org.
- **Privileged actions (audit report)**: `member.access_update`, `member.role_change`, `organization.access_update`, `organization.modules_update` (access changes), `approval.decided` (approval decisions), `device.revoked` (device revokes), `report.export` (report exports) -- the concrete audit-log `action` strings already written elsewhere in the app, not a new taxonomy.
- **Auditor's visible report types**: `incident` and `audit` only (the playbook's own suggestion) -- `management` (AI spend, approvals) and `sla` (ticket/assignee workload) are operational, not compliance, concerns. Enforced server-side in `generate_report` (`403 report_type_not_allowed_for_role`); `GET /reports/summary` is NOT restricted by type for the auditor, since a live, unsaved view carries no record an auditor could misuse, and restricting it would block nothing a saved report wouldn't already block.
- **Window validation status code**: the task specifies 400 for `from > to` and for windows over 366 days. This repo's general time-range helper (`timeutils.require_ordered_range`) uses 422 for the same mistake elsewhere; reports uses its own 400 `invalid_time_range` check instead of that helper, matching the explicit instruction rather than the general convention.

## S3 Audit logs: access model, redaction, and the DECIDE step

The audit-log API (`app/routers/audit_logs.py`) was missing entirely --
`AuditLog` had writers everywhere but no reader. The choices below were
ambiguous and needed a documented pick.

- **DECIDE step finding**: `backend/app/routers/organization.py` has no
  "Activity" query. The real P03 implementation lives in
  `admin_organizations.py` -- an inline `recent_activity` block and a
  dedicated `GET /{organization_id}/activity` endpoint, both
  `super_admin`-only, offset-paginated, unfiltered, and with no
  redaction or actor-name resolution. Its row-shape convention
  (`id`/`action`/`actor_type`/`actor_id`/`target_type`/`target_id`/
  `created_at`/`details`) was reused as the base for this router's
  rows; the endpoint itself was not reusable (wrong scope, wrong
  pagination, no redaction) so a new one was written.
- **`security_manager` gets `audit_logs: read`, not `write`**: the task
  asked for manager visibility into the org's audit trail without
  export. `auditor` keeps `write`, which here means "may call
  `/export`" -- there is no write/edit path to `audit_logs` anywhere in
  this API; the table is append-only and every write goes through
  `app/audit.py`.
- **Redaction is key-name-based, not a fixed field list**: any `details`
  key whose name contains (case-insensitively) `password`, `token`,
  `secret`, `key`, `code`, `hash`, or `authorization` is redacted,
  recursively through nested objects/arrays, rather than enumerating
  every field name a future writer might log. A false positive
  (redacting a harmless field that happens to contain "key") is the
  safe failure mode for a security-sensitive log; a false negative
  (a new credential field nobody thought to add to an enum) is not.
- **Export cap is a hard 413, not a silent truncation**: a CSV with
  fewer rows than its filters implied would look correct and be wrong.
  10,000 matches the cap the reports module already uses for
  `privileged_actions`-style lists in this codebase.
- **`platform_soc_analyst` scoping reuses `soc_visible_organization_ids()`
  unchanged** (the same helper `reports.py` uses for SOC/report
  scoping) rather than a parallel audit-specific helper -- an
  organization's own accounts are scoped directly to
  `scope.organization_id` instead (bypassing that helper entirely),
  since audit-log visibility for an org's own `security_manager`/
  `auditor`/owner must not depend on `soc_mode` the way SOC data
  visibility does: a managed organization's own compliance staff can
  still see their own audit trail even though they have no SOC
  visibility.
- **CSV injection hardening was left out of the export**, unlike
  `reports.py`'s CSV export: every column here is either a
  system-controlled value (`action`, `actor_type`, UUIDs, timestamps)
  or JSON-serialized `details` whose values are already
  individually quoted by the `csv` module's own RFC 4180 escaping; the
  task's own spec for this endpoint did not ask for it, unlike S2's
  explicit instruction for reports.

## S4 Overviews: omit-don't-403, and the auditor-incidents gap

- **A section's missing module means it is omitted from the response,
  never a 403, for both `/stats/manager-overview` and
  `/stats/auditor-overview`.** Every other module-gated endpoint in
  this app uses `require_module(key)` and 403s the whole request when
  the caller lacks that one module. An overview page is structurally
  different: it shows several independent things at once (a manager
  might have `approvals` but not `it_tickets`; an auditor might have
  `audit_logs` but not `incidents`), and 403ing the entire page because
  one section's module is missing would hide the sections the caller
  *can* see. So neither endpoint calls `require_module()` at all --
  both depend on plain `org_scope`, compute the caller's full effective
  modules once, and gate each section independently with a plain `if
  "<module>" in modules`. Documented in `docs/API_CONTRACT.md`
  "Overview stats" and tested in `test_stats_overview.py` with
  `UserRole.it_developer` (has only `assets`/`it_tickets`/
  `device_agents` by default) proving `approvals`/`incidents`/
  `ai_usage` (manager) and `audit_activity`/`privileged_actions_7d`/
  `incidents_by_status` (auditor) are absent from the body, not a 403.

- **`ai_usage` additionally requires the organization to have AI
  turned on, not just the `ai_agents` module.** A role can have the
  `ai_agents` module (e.g. `soc_analyst`, by default) while the
  organization itself has never enabled AI
  (`OrganizationSettings.ai_enabled = False`, the fail-closed default).
  Showing "$0.00 spent, no cap" in that case would read as "AI is on
  and costs nothing" rather than "AI is off here" -- so the section is
  omitted entirely when AI is disabled for the organization, exactly
  like S2's `management` report already does for the same reason.

- **The auditor-incidents finding (S4 Step 1) was not what the prompt's
  CONTEXT assumed.** The prompt says "the backend must already refuse
  every write for the auditor," implying the auditor already has some
  level of `incidents` module access and only the write path needed
  confirming. In fact `UserRole.auditor`'s `ROLE_DEFAULT_MODULES` entry
  (`app/access.py`) had **no** `incidents` key at all before this
  milestone -- so `AuditorIncidents.tsx` would have 403'd on its very
  first API call (`module_not_available`), never mind a write. The fix
  was to add `ModuleKey.incidents.value: ACCESS_READ` to that role's
  map. This is safe independent of the write question: `_require_incident_write()`
  in `app/routers/incidents.py` is a hard, role-based fallthrough that
  already rejects every write for any role other than `super_admin`,
  `platform_soc_analyst`, or an in-house `soc_analyst` -- it has no
  branch for `auditor` at all, so there is no way granting *read*
  module access could open a write path. Unlike `security_manager`
  (which gets one narrow exception: it may submit an `ESCALATED`
  transition request, validated separately), the auditor gets zero
  carve-outs -- `allowed_next_states` is always `[]` for this role, and
  `test_incidents.py`'s new
  `test_auditor_reads_but_every_write_is_forbidden` asserts PATCH,
  `/transition`, and `/comments` are all `403 incident_write_not_allowed`.

- **The "needs attention" lists link to the real pages, not to
  non-existent per-item routes.** Approvals and audit-log entries have
  no detail route in this app (`ManagerApprovals.tsx` has no deep-link
  pattern either), so the manager/auditor overview pages' approval and
  audit-activity lists link to the list pages
  (`/manager/approvals`, `/auditor/audit-logs`) rather than inventing
  one. Incidents do have a detail route
  (`/manager/incidents/:id`, `/auditor/incidents/:id` -- the latter
  added in this same milestone), but the overview endpoints only
  return aggregate counts by severity/status, not individual incident
  rows, so those sections link to the incident list filtered view
  instead of a specific incident. The ticket workload section links to
  `/it/tickets` -- there is no manager-specific tickets route, but
  `security_manager` already has `it_tickets` module access by default
  and `ModuleGuard` checks the module, not the role, so that route is
  reachable for this role today.

- **The dead mock store was NOT deleted this milestone.** Step 4 asks
  to grep `src` for `useMockStore`/`DemoDataChip` and delete the store
  only if just `src/mocks`, `src/lib/data.ts`, `main.tsx`, and the
  `DemoDataChip` component itself remain. `useMockStore` and
  `DemoDataChip` themselves are indeed otherwise unreferenced now, but
  `src/features/soc/components/TriageQueueTable.tsx` -- a component
  that is itself no longer rendered anywhere -- still has a type-only
  import of `TriageRow` from `src/lib/data.ts`, which falls outside the
  stated exception list. Separately, this session's `npx tsc -b`
  passed cleanly, but `npm run lint` (oxlint) and `npx vite build`
  both fail in this environment with a pre-existing, unrelated npm
  native-binding error (`Cannot find native binding`, the documented
  npm optional-dependencies bug) -- so even if the grep condition were
  met, the deletion's own stated gate ("only after tsc -b, lint and
  build all pass") could not be verified here. Left for a follow-up:
  either delete `TriageQueueTable.tsx` too (if it is confirmed dead) or
  move `TriageRow` out of `lib/data.ts`, and re-run lint/build on a
  machine where the npm native bindings resolve correctly before
  deleting the mock store.

## S5 (P24) configuration UIs plus custom-rule backend

- **Custom detection rule write access is owner-only, deliberately
  narrower than the existing enable/disable toggle.** The toggle
  (`PATCH /rules/{id}/enabled`) already let `security_manager` flip
  any rule -- built-in or custom -- on/off per organization; this
  milestone's own prompt scopes *minting, editing, and deleting* a
  custom rule to the owner alone. Two separate FastAPI dependencies
  make this explicit rather than overloading one: `require_detection_write`
  (unchanged, owner-or-security_manager, the toggle's gate) and the new
  `require_custom_rule_write` (owner only). The frontend's shared
  `DetectionRulesPage` mirrors this: both roles see the table and can
  use the toggle, but the create/edit/delete controls only render for
  `organization_admin`.

- **Sequence rules stay built-in-only.** `ThresholdDefinition` and
  `PatternDefinition` are the only two shapes a custom rule's
  `condition` can validate against; `rule_type: "sequence"` is
  rejected at the Pydantic level (`Literal["threshold", "pattern"]`).
  Ordering logic over an arbitrary, org-supplied list of steps is a
  meaningfully bigger attack surface than the other two rule types,
  and the prompt's own CONTEXT scopes custom rules to threshold and
  pattern.

- **REGEX SAFETY is three independent static guards, no new
  dependency.** Once an organization can submit its own regex (not
  just a developer-authored built-in), a catastrophic pattern like
  `(a+)+` or `(.*)*` becomes attacker/self-inflicted ReDoS on every
  event batch the worker evaluates. Guard 1: a regex pattern is capped
  at 200 characters. Guard 2: `has_nested_quantifier()` rejects the
  textbook nested-quantifier shapes outright at validation time (a
  heuristic regex over the pattern's own text, not exhaustive -- a
  nested quantifier can also hide behind alternation or a
  backreference -- but it catches every shape this engine's own tests,
  and the two examples the prompt names, actually use). Guard 3:
  `condition_matches()` now caps the actual event VALUE a regex ever
  runs against to 2000 characters, for every rule including built-ins
  -- the pattern itself can be trusted once validated, but the value
  it runs against is always attacker-controlled event data (e.g. a
  process command line), so the guard belongs at match time, not just
  at creation time. No timeout-based guard was added (that would need
  a new dependency such as the `regex` module's timeout support, which
  this project's own conventions require asking about first); the
  static guards are sufficient for the shapes this milestone's own
  "prove it's rejected" requirement names.

- **No rule cache exists to invalidate -- the prompt's own premise
  didn't match the code, and the code wins.** The prompt asks to "find
  how `app/detection/state.py` or the engine caches rules and add
  invalidation (a version counter or a short TTL)". `state.py` turned
  out to hold the sliding-window EVENT state (Redis sorted sets, keyed
  per org/rule/group) -- not a rule-list cache. `engine.py`'s
  `_enabled_rules()` already queries `detection_rules` fresh from
  Postgres on every batch (its own docstring: evaluation runs inline
  at the end of `process_events`, no second queue hop). So a new or
  edited custom rule is already visible on the very next batch with no
  caching layer to invalidate and no worker restart needed --
  confirmed directly in
  `test_new_custom_rule_is_immediately_visible_to_the_engine` rather
  than adding a cache (and its invalidation path) that would be pure
  overhead with no bug to fix.

- **SLA policies: read-only, per the prompt's own DECIDE branch.**
  `sla_policies` already exists as its own table (seeded with 4
  default priority rows on organization creation,
  `app/tickets.py::seed_default_sla_policies`) and is already read by
  the ticket SLA stamping, but no endpoint exposed it at all before
  this milestone. Per S5's own prompt: "if no [endpoint], show a
  read-only table... do not widen scope" -- so this adds
  `GET /api/v1/sla-policies` only, no `PATCH`. If a future milestone
  wants editable SLA policies, that's a new, separately-scoped
  decision, not an extension of this one.

- **A new, narrow `GET /api/v1/assignment-rules/teams` instead of
  widening the owner-only teams endpoint.** The Assignment rules page
  (owner + security_manager, matching the rules themselves) needs a
  team picker, but `GET /organization/teams` is owner-only
  (`require_org_owner`) and security_manager doesn't otherwise manage
  teams. Rather than widen that endpoint's gate -- which would hand
  security_manager visibility into team membership/description beyond
  what this feature needs -- the new endpoint returns id/name only,
  under the exact same gate as the assignment rules themselves.

- **Two pre-existing bugs fixed in passing, both directly adjacent to
  code this milestone had to touch anyway:**
  - `PATCH /organization/ai-settings`'s own doc comment already
    claimed an explicit `null` clears a cost cap back to the platform
    default, but the code used `is not None`, which can never tell an
    omitted field from an explicitly-sent `null` -- so a client could
    never actually clear a cap. Fixed using `payload.model_fields_set`
    (the pattern already established in `assets.py`/`event_sources.py`),
    alongside the two new nullable columns that need the same
    clear-to-off behavior.
  - The frontend's shared `request()` helper (`src/lib/api.ts`)
    unconditionally called `response.json()`, which throws on a `204
    No Content` body (e.g. the new `DELETE /detection/rules/{id}`) --
    a successful delete would have surfaced as a false "failed" error.
    `request()` now returns `undefined` for any `204` before trying to
    parse a body.

## S6 (Part A) email analysis: privacy, org domains, and rule matching

- **The email BODY is never stored (A2).** `app/email_analysis.py`
  reads `body` only in memory, to check for urgency language -- it
  never appears in the function's return value. `app/worker/parsers.py`'s
  `_parse_email_received` builds a separate, privacy-safe
  `raw_override` dict that becomes `security_events.raw_data` for an
  `email.received` event: `sender_domain`, `recipient_domains`,
  `subject` (truncated to 200 chars -- already true of every stored
  subject regardless of verdict), `url_hosts`, `attachment_names`,
  the three header verdicts (`header_spf`/`dkim`/`dmarc`), and the
  analysis result itself (`analysis_score`/`verdict`/`severity`/
  `signals` joined as `analysis_signals`). The sender/recipient/
  subject/body/headers/urls/attachments the collector sent are never
  passed through verbatim -- only this specific, flat projection is.
  The `message` field (required by the ingestion schema, stored in
  `normalized_data`, not `raw_data`) is likewise built by the
  collector from subject/sender/recipient only, never the body.

- **`org_domains` has no column to read it from, and this prompt
  forbids a migration -- so it's derived from the recipient
  address(es) already in the record, not stored anywhere.**
  `Organization` has no `domain`/`domains` column. Rather than add one
  (a migration, out of scope here), `_parse_email_received` calls
  `email_analysis.extract_domains()` on the record's own `recipient`
  field: every email already carries the address it was sent *to*,
  and that address's domain(s) stand in for "the org's domain(s)" for
  every domain-mismatch/lookalike/display-name-spoof signal. This
  keeps `analyze_email()` itself pure (no DB) and keeps ingestion
  free of an extra query. A future milestone that wants a real,
  admin-curated domain list is a schema change, not this one.

- **Built-in rule matching for the two new email rules uses
  `raw.analysis_verdict`/`raw.analysis_signals`, not a numeric score
  comparison, because `PatternCondition.op` has no `>=`.** The
  "Phishing email detected" rule's own description says "score >= 70",
  but `app/detection/definitions.py`'s `PatternCondition` only
  supports `eq`/`contains`/`starts_with`/`ends_with`/`regex` against a
  string value -- there's no numeric comparator to add without
  touching that shared validator (used by every custom rule too, out
  of scope for this prompt). `analyze_email()` already defines
  `verdict == "malicious"` as exactly "score >= 70, or one
  self-sufficient strong indicator" (a disguised executable
  attachment, a look-alike/punycode domain, a URL userinfo trick --
  see `_STRONG_MALICIOUS_CODES`), so matching on the verdict string is
  equivalent to the described threshold and needs no engine change.
  "Suspicious email with risky attachment" similarly matches
  `raw.analysis_signals` `contains` `"attachment_"` -- every
  attachment-related signal code shares that prefix, so one `contains`
  condition catches any of them (executable, script/macro, double
  extension, password-protected archive hint) regardless of the
  overall verdict. Both fields are written one level deep under `raw.`
  deliberately: `event_field()` only resolves `raw.<key>` as a single
  `.get()`, not a dotted path, so a nested `raw.analysis.verdict` would
  silently never match -- this is why `raw_override` is flat.

- **Severity for an `email.received` event comes from the analysis
  verdict, not the generic `severity_hint`/type-default path.**
  `app/worker/parsers.py`'s `Parsed` dataclass gained two new optional
  fields, `severity` and `raw_override`, both defaulting to `None` so
  every other parser is unaffected. `app/worker/event_jobs.py` uses
  `parsed.severity` when a parser sets it (only the email branch does)
  and otherwise falls back to `resolve_severity()` exactly as before;
  same shape for `raw_override` vs. the record's own `raw`/itself.


## S7 Detection quality: report the real gap, don't hide it in the mix

- **A realistic, representative mix across all 7 `attacks/` categories
  was built, and the eval is allowed to fall short of the >= 0.80
  threshold -- on purpose, confirmed with the project owner rather
  than decided unilaterally.** `app/detection/builtin_rules.py` has
  exactly 10 built-in rules; of the 7 `attacks/` generator categories,
  only `brute_force` and `phishing_email` map to one. `password_spray`,
  `port_scan`, `sql_injection`, and `xss` have **no matching detection
  rule today** -- any representative scenario mix containing them will
  under-recall. The alternative (skew the manifest toward only the
  covered categories, or write new rules just to make the number look
  good) would misrepresent what the product actually detects, which
  matters more on an academic SOC project being evaluated than a green
  checkmark. `backend/scripts/build_detection_eval_manifest.py` marks
  each of the 4 as `known_gap: true` in `tests/data/manifest.json`;
  `detection_eval.py`'s `compute_report()` buckets them into
  `per_known_gap` (always reported, listed by name in both the
  markdown report and the admin dashboard card) and excludes them from
  `per_rule` (which would otherwise misleadingly show a 0% "floor" for
  a rule that doesn't exist). The pytest wrapper
  (`backend/tests/test_detection_pipeline_accuracy.py`) marks the
  overall-threshold assertion `xfail(strict=False, reason=...)` for
  the same reason: a real, documented, expected-to-miss result, not a
  build failure to chase away by gaming the inputs. `strict=False`
  means the day a rule covers one of these four, that test starts
  passing again with no edit required here.

- **Manifest reproducibility required converting every event's
  timestamp to "seconds ago" at generation time, and fixing a
  `set()`-ordering bug in `attacks/password_spray.py`.** STEP 1 says
  "same seed, same files." `attacks/generators.py`'s
  `random_recent_timestamp()` is seeded-deterministic for its *offset*
  but anchors to `datetime.now()`, so two runs minutes apart would
  otherwise write different absolute timestamps for identical
  scenarios. `build_detection_eval_manifest.py`'s `_relative_events()`
  strips each event's absolute `timestamp` and replaces it with a
  rounded `_seconds_ago`, discarding the absolute value entirely;
  `detection_eval.py`'s `_rehydrate()` reverses this onto *that run's*
  "now" right before sending events through the real pipeline. Testing
  this empirically (running the builder twice, a few seconds apart,
  and diffing the output) caught a second bug the design alone would
  have missed: `attacks/password_spray.py` built its username list via
  `list(a_set)`, and Python's set iteration order is randomized per
  process (`PYTHONHASHSEED`) regardless of `random.seed()`. Fixed to
  `sorted(users)`; re-verified byte-identical across runs after the
  fix.

- **Five of the ten built-in rules had no `attacks/` generator at
  all** (`new-local-user`, `service-installed`, `audit-log-cleared`,
  `suspicious-process-path`, `admin-login-new-ip`) **-- new generators
  were written to match each rule's exact condition**, read directly
  from `builtin_rules.py` rather than guessed, so the manifest
  genuinely exercises all 6 rule-backed categories (the 2 pre-existing
  plus these 5), not just the 2 the old 13-sample set happened to
  cover. Four of the five are malicious-only generators
  (`generate_new_user`, `generate_service_installed`,
  `generate_audit_log_cleared`): their rules have no `exclude` clause,
  so there is no benign variant that would meaningfully exercise the
  same code path (a benign "new user created" event looks identical
  to a malicious one at the normalized-event level the rule sees --
  the rule itself does not attempt that distinction, so neither does
  the generator pretending to be its input).

- **The "hard benign" cases named in STEP 1 are honest about what they
  can and can't prove**, because two of the four assume detection
  capabilities the product doesn't have yet:
  - *"a vulnerability-scanner IP on the allow-list"*
    (`generate_scanner_allowlisted` in `attacks/hard_benign.py`) does
    NOT exercise any real allow-list logic -- none exists in
    `app/detection/`. It is a TN for the same structural reason the
    `port_scan` malicious scenarios are FN: there is no port-scan rule
    at all, allow-listed or not. The scenario documents this in its
    own docstring rather than implying a feature that isn't there.
  - *"a legitimate admin login at night"*
    (`generate_admin_login_new_ip_benign`) has no time-of-day signal
    to exploit, because `admin-login-new-ip`'s condition is a plain
    `app_login -> sudo_command` sequence with no hour-of-day field.
    "At night" is narrative flavor on top of an ordinary benign
    lone-login (no privileged follow-up); the generator's docstring
    says so plainly.
  - The other two -- *"a user with 3 honest failed logins"* and *"a
    newsletter with many links"* -- map onto real logic as described:
    3 failures is well under `repeated-failed-logins`'s 20-in-10-min
    threshold, and `app.email_analysis.analyze_email()` only reads
    structured `urls[]`/`headers{}` fields, so a same-org-domain
    newsletter genuinely scores clean (0 signals), not just "benign by
    construction."

- **`GET /api/v1/detection/rules/quality`'s `analyst_confirmed_precision`
  does not currently subtract a later `FALSE_POSITIVE` incident
  closure from `converted`.** STEP 4 asks for both
  `analyst_confirmed_precision = converted / (converted + dismissed)`
  *and* `incidents_false_positive` (incidents later marked
  `FALSE_POSITIVE`) as separate fields, and that is exactly what's
  built: an alert converted into an incident that is later closed
  `FALSE_POSITIVE` still counts as `converted` in the precision
  formula, while also being counted in `incidents_false_positive`.
  Folding the latter into the former (treating a closed-FP incident as
  retroactively "not really converted") would need a decision about
  which status transitions count and risks double-penalizing a rule
  for an analyst's own later call -- out of scope for this prompt.
  Both numbers are returned side by side precisely so a reader isn't
  misled by the headline precision alone; `backend/tests/
  test_detection_rule_quality.py`'s FP test documents this explicitly
  rather than silently asserting the "wrong" number.

- **The "Detection quality" dashboard card lives on the PLATFORM admin
  dashboard, not an organization-scoped page, because the synthetic
  eval it summarizes is platform-wide, not per-tenant.**
  `backend/scripts/detection_eval.py` runs against synthetic attack
  scenarios in dedicated per-scenario test organizations, not any real
  tenant's data -- there is no organization for this number to belong
  to. It is read from a plain JSON file
  (`backend/data/detection_quality_latest.json`, written by the script
  itself) rather than a new table, matching STEP 5's "no new table"
  instruction; a fresh checkout that has never run the script shows an
  explicit "not run yet" state rather than misleading zeros. The
  SEPARATE, organization-scoped `GET /rules/quality` (STEP 4) feeds the
  "Rule quality" column on the Detection rules page instead -- real
  production outcomes, one tenant at a time, deliberately a different
  number from the dashboard card's synthetic one.


## Redis host port moved off 6379

- **`docker-compose.yml`'s redis service now maps host port `16379`
  to the container's internal `6379`, and `scripts/lib/docker.mjs`'s
  `REDIS_PORT` constant (used only for the dev launcher's own TCP
  health probe) was updated to match.** On at least one team member's
  Windows machine, `netsh interface ipv4 show excludedportrange
  protocol=tcp` showed 6379 permanently inside a Hyper-V/WSL2 dynamic
  port exclusion range, so Docker could never bind it on the host side
  (`listen tcp 0.0.0.0:6379: bind: ... forbidden by its access
  permissions`) -- confirmed via `netstat -ano | findstr :6379` coming
  back empty (nothing was actually using the port; Windows itself was
  blocking the bind). The usual fix (`net stop winnat` / `net start
  winnat` in an elevated shell) failed with "Access is denied" even
  from a window opened as Administrator, so the admin-rights path
  wasn't available on that machine. The container's own internal port
  is unchanged -- `redis-cli` inside the container, and anything
  reaching it by Docker service name, are unaffected; only the
  host-side mapping moved. **Anyone pulling this needs to update their
  own local `backend/.env`'s `REDIS_URL` from `redis://localhost:6379/0`
  to `redis://localhost:16379/0`** (not committed, so it doesn't update
  itself) -- `backend/.env.example`'s default was updated to match for
  anyone setting up fresh.

## S8a Auto-incident rule

- **The auto-incident gate genuinely treats either column being NULL
  as "skip that half" -- deliberately diverging from the existing
  auto-ticket gate's real behavior, not from its own docstring.** The
  `OrganizationSettings` model comment for `auto_ticket_min_confidence`
  and this prompt's own CONTEXT both describe the auto-ticket pair as
  "either column NULL means half the gate is off; both NULL disables
  the feature" -- but `app.tickets.auto_ticket_eligible()` actually
  requires BOTH `auto_ticket_threshold` and `auto_ticket_min_confidence`
  to be set (`if min_severity is None or min_confidence is None:
  return False`), an all-or-nothing gate that contradicts its own
  documentation. That drift is pre-existing and out of scope here --
  left untouched, just flagged in the model comment next to the new
  columns so it isn't mistaken for precedent. `app.auto_incident._gate()`
  instead implements STEP 3's own explicit wording ("confidence >= min
  **when set**"): `auto_incident_threshold` set with
  `auto_incident_min_confidence` NULL skips the confidence check
  entirely. In practice this is also the ONLY way to get useful
  behavior today, since nothing in this codebase ever sets
  `Alert.confidence` yet (confirmed by grep across `app/`) -- a gate
  that required both would make the feature permanently inert.

- **No `category` on the auto-created incident.** STEP 3 says "severity
  and category from the alert", but `Incident` has no `category`
  column (only `Ticket` does), and `_create_incident`'s own local
  `category` variable was already dead code before this change (never
  passed into the `Incident(...)` constructor). Rather than add a new
  migration for a field nothing reads, the auto-incident path omits
  category -- consistent with every other incident-creation path
  today.

- **`incident_alerts.alert_id` gets a real unique index, which also
  tightens the pre-existing manual `/incidents/from-alerts` endpoint.**
  The old primary key `(incident_id, alert_id)` only stopped the same
  alert linking twice to the SAME incident, not to two different OPEN
  incidents -- a latent gap in the existing manual flow (no test
  exercised it; `AlertStatus.converted` only gets set once an incident
  is RESOLVED/CLOSED, so two still-open incidents could both claim one
  NEW/TRIAGED alert). STEP 3 asks for real idempotency on the new
  auto-incident path, and the correct fix is the same unique index
  either way, so it was added once at the model/migration level rather
  than reinvented as an application-level check used only by the new
  code path. `migrations/versions/f3a4b5c6d7e8_auto_incident_rule.py`
  includes a dedicated test proving the migration FAILS LOUDLY (not
  silently) if a production database already has this latent
  duplicate-link pattern, rather than silently dropping one of the
  links.

- **Folding an alert into an existing incident reuses the `link_change`
  timeline entry type, not a new ad-hoc string.** The manual
  `PATCH .../link` endpoint (`incidents.py`) already writes
  `entry_type="link_change"` for "an alert/event/asset was linked to
  this incident", and the frontend's `timelineEntryLabel()` has no
  matching label for it today (it has a stale `"link"` key that no
  backend code emits -- pre-existing drift, not touched here) --  it
  falls through to showing the raw string. Rather than add a second,
  parallel entry_type for the same real-world event ("an alert got
  linked"), the auto-incident rule emits the same `link_change` type
  with `metadata.reason = "auto-incident rule"` so a future fix to the
  frontend label map fixes both call sites at once.

- **"Open" incident statuses for the 60-minute linking window:** `NEW,
  TRIAGED, INVESTIGATING, CONTAINMENT, REMEDIATION, VERIFICATION,
  ESCALATED, REOPENED` -- excluding the terminal states `RESOLVED,
  CLOSED, FALSE_POSITIVE, DUPLICATE`. `ESCALATED` and `REOPENED` both
  transition onward to an active state in the incidents router's own
  status-transition map, so they read as "still open, not yet put
  away" rather than terminal. A judgment call, not dictated by the
  prompt text -- flagged here in case a future reviewer disagrees.

- **Idempotency is enforced by the unique index, not by application
  logic alone.** `maybe_auto_incident()` checks `IncidentAlert` first
  (so the common, non-racy case never reaches the database twice), but
  the real guarantee against two concurrent calls for the same alert
  is the unique index on `incident_alerts.alert_id`: the write path
  (link-into-existing or create-new) runs inside `db.begin_nested()`
  (a SAVEPOINT), and an `IntegrityError` from the race is caught and
  swallowed there -- the OUTER transaction (shared with the hit writes
  per `app.alerting`'s own docstring: "a failure rolls back hits and
  alerts together") is never touched by that rollback.

- **Hooked at alert creation only, not at every fold.** STEP 3 says
  "after an alert is created or its severity is raised" -- but nothing
  in `app.alerting` today ever raises an existing alert's severity
  (the fold branch in `create_alerts_for_hits` only grows
  `event_count`/`last_seen_at`, never `severity` or `confidence`), so
  there is currently no code path where re-evaluating a folded alert
  would change the gate's answer. `maybe_auto_incident()` is still
  safe to call on every fold (idempotent either way) but is NOT hooked
  there today, to avoid a database round-trip with no possible effect;
  if a future change ever lets severity change post-creation, hooking
  the fold branch too is a one-line addition.

- **The merge endpoint's alert-link move needed a fix too, caught by
  `test_merge_moves_links_and_marks_duplicate` once actually run
  against a live database.** `POST /incidents/{id}/merge` used to move
  each `IncidentAlert` row from the duplicate to the parent by
  deleting the old row and inserting a new one -- harmless under the
  old composite `(incident_id, alert_id)` primary key, but the new
  global unique index on `alert_id` alone means that delete+insert can
  briefly need two rows for the same `alert_id` within one flush (the
  insert isn't guaranteed to execute after the delete) and trips the
  constraint. Fixed by re-pointing the existing row's `incident_id` in
  place instead -- the same row, never a transient duplicate, and
  actually the more correct representation of "this link moved to a
  different incident" to begin with. `IncidentEvent`/`IncidentAsset`
  links in the same endpoint keep their original delete+insert shape,
  since neither of those tables got a new uniqueness constraint here.

- **Settings exposed via the existing S5 owner endpoint, not a new
  one.** S5's `GET`/`PATCH /api/v1/organization/ai-settings` is already
  merged (owner-only, validated, audited as `ai_settings.update`), so
  `auto_incident_threshold`/`auto_incident_min_confidence` were added
  there alongside the structurally-identical `auto_ticket_*` pair,
  rather than introducing a second settings endpoint for the same
  owner-only "Automation and AI" surface. No new UI is built here (the
  prompt says the toggle comes with S5 and explicitly says not to
  build UI in this prompt).

## S9 Security hardening -- route classification + the generated matrix (STEP 1-2)

- **`app/route_audit.py` is a new shared module, factored out of
  `scripts/route_inventory.py`'s STEP-1 report.** It holds the route
  classifier (`classify_route`, `walk_dependencies`, `closure_vars`,
  `list_routes`) and the public allowlist (`EXPECTED_NO_SESSION_AUTH`),
  importable from both the report script and
  `backend/tests/test_route_matrix.py`. This matters specifically
  because the two must never classify the same route two different
  ways -- a shared source of truth instead of two copies that could
  silently drift.
- **Auth classification by dependency-tree introspection, not path
  guessing.** `classify_route` walks `route.dependant.dependencies`
  recursively looking for `app.scope.get_current_account` (however many
  layers of `org_scope`/`require_module`/`require_roles`/`require_admin`/
  `require_active_organization` wrap it) -> `"session"`; an endpoint
  signature with a bare `authorization` parameter and no `Depends` chain
  (the event-source/device-agent API-key paths, which authenticate by
  hand inside the function body) -> `"manual-header"`; neither ->
  `"none"`. `require_module(key, write=...)`'s module key and write flag
  are recovered from that dependency's closure (`__closure__`/
  `co_freevars` on the `_check` function `require_module` returns) since
  FastAPI exposes no other way to get `key`/`write` back out of an
  already-built dependency graph.
- **STEP 1 live run found 171 routes, 2 outside the prompt's named
  public allowlist, both confirmed legitimate**: `GET
  /api/v1/devices/consent-categories` (static, non-sensitive reference
  data, explicitly under a `# Public / Preview Endpoints` comment) and
  `GET /api/v1/devices/enrollment-tokens/{token}/preview` (the device-
  enrollment analogue of the already-public invite lookup -- a single-
  use token in the path is the de facto authentication: 404 unknown,
  410 revoked/expired). Both added to `EXPECTED_NO_SESSION_AUTH`. Every
  other route matched "session" as expected -- no real gap found.
- **STEP 2(a)/(b) are parametrized differently on purpose.** Every
  backend test pays a full schema create/drop per test function
  (conftest.py's `db_session` fixture, NullPool, one event loop per
  test -- see its own docstring). (a) parametrizes one test id per
  route (~155 of them): cheap per instance (one HTTP call, no DB
  writes beyond the schema itself) and names the regressing route
  directly, which matters most for a security gate. (b) would be the
  same ~155 routes times 5 account kinds times 2 soc_modes if
  parametrized the same way (~1500 schema create/drops) for a check
  that's cheap to batch internally, so it instead parametrizes only by
  (account kind, soc_mode) -- 10 instances -- and loops every module-
  gated route inside each, collecting every mismatch into one
  assertion. A single run still names every offending route, just
  inside one failure message per (account, soc_mode) instead of one
  test id per (route, account, soc_mode) triple.
- **(b)'s oracle is `get_effective_access()` itself, not a hand-copied
  role table.** The test computes `expected_blocked = level is None or
  (write and level != "write")` from the SAME function
  `require_module`'s `_check()` calls in production, then independently
  re-derives the pass/fail expectation and compares it against the real
  HTTP response. This is not circular: a bug in `_check()`'s own
  comparison logic (e.g. an inverted condition) would still be caught,
  because the test's "should this be blocked" formula is written
  independently in the test itself, with `get_effective_access()`'s
  *data* (not its *decision*) as the only shared input. It does mean
  `get_effective_access()` itself is trusted as ground truth for what
  access SHOULD be -- a bug in the role-default table or the org/user
  override logic inside that function would not be caught by this test
  (it would need a separate, narrower unit test against
  `ROLE_DEFAULT_MODULES` directly, which this pass didn't add).
  `super_admin`/`platform_soc_analyst` are excluded from the matrix
  entirely: `require_module`'s own `_check()` returns early for them
  (access.py's own module docstring), so there is no (role, module)
  outcome to assert.
- **(c)'s fixture registry covers 9 resource types across 11 GET-by-id
  routes**: incidents, alerts, assets, devices, event-sources (both
  `/{source_id}` and `/{source_id}/keys`), events (SecurityEvent),
  approvals, tickets, and reports (both `/{report_id}` and
  `/{report_id}/csv`). Incident/Alert/Asset/DeviceEnrollment/
  EventSource/SecurityEvent/Approval are built by direct ORM
  construction, mirroring the exact field sets already established in
  `test_incidents.py`/`test_admin_oversight.py`/`test_events_access.py`/
  `test_stats_overview.py`; Ticket/Report go through the real API
  (`POST /api/v1/tickets`, `POST /api/v1/reports/generate`) since both
  have enough creation-time business logic (ticket numbering, report
  snapshotting) that re-deriving it via direct ORM would drift from the
  real thing. **Deliberately excluded, not "not covered"**:
  `admin_organizations.py`'s 5 `/{organization_id}...` routes --
  they're platform-admin-gated (`require_platform_admin`/
  `require_super_admin`), never reachable by an ordinary
  `organization_admin`/user session token at all, so there is no "org
  B's own token" shape for them; the real analogous risk
  (`platform_soc_analyst`'s assigned-vs-unassigned organization
  visibility) is already covered by existing tests in
  `test_assets.py`/`test_incidents.py`. **Genuinely not covered** (time-
  boxed out of this pass, printed by the test as "NOT COVERED" rather
  than silently passed): the two evidence-download routes
  (`incidents.py` and `tickets.py`'s `.../evidence/{evidence_id}/
  download`) -- both need a second, nested evidence-record fixture this
  pass didn't build.
- **Needs a live pytest run to confirm** (this was all written and
  `py_compile`-checked against the real repo via the device bridge, but
  never executed -- no way to run the Windows venv's `pytest` from this
  session): the FastAPI dependency-resolution-order claim behind (a)
  and the path-substitution approach (verified by reading
  `solve_dependencies()` in this checkout's own
  `.venv/Lib/site-packages/fastapi/dependencies/utils.py` -- confirmed
  that **all** of a route's own `Depends(...)` sub-dependencies resolve
  or raise, in a loop, strictly before that route's own
  path/query/header/body parameters are parsed at all -- so an
  unauthenticated request 401s before a dummy UUID path param or an
  empty JSON body could ever cause an unrelated 422), the
  `_dummy_path`/single-param-substitution approach for (c)'s isolation
  check (each registered path pattern has exactly one placeholder, so a
  blanket regex substitution is safe, but this hasn't been exercised
  against the real, running app), and whether every role in every
  soc_mode in (b) actually logs in and reaches its target route without
  an unrelated 500 (an account/org combination this pass didn't think
  through, e.g. a role with zero modules enabled hitting a route this
  pass assumed would just 403 cleanly).
