# API Contract: Organizations, Access Control, Invitations, Assets

This documents the endpoints added/changed for the organization
management, SOC-mode, invitations, layered access-control and asset
inventory features.
It does not re-document the pre-existing auth endpoints
(`/verify-email`, `/login`, `/forgot-password`, `/reset-password`)
beyond what changed on them below -- see
`docs/architecture.md` for the overall backend layout.

**SentinelX is invite-only** (docs/DECISIONS.md): there is no public
registration. `POST /auth/register` and the `pending_registrations`
flow were removed; accounts are created only by accepting an
invitation, or by the one-time `python -m app.create_super_admin`
bootstrap command. The complete anonymous surface is exactly:

```
POST /api/v1/auth/login
POST /api/v1/auth/forgot-password
POST /api/v1/auth/reset-password
POST /api/v1/auth/verify-email
POST /api/v1/auth/resend-verification
GET  /api/v1/invitations/{token}
POST /api/v1/invitations/accept
GET  /api/v1/health
```

`backend/tests/test_anonymous_routes.py` enumerates the app's routes
and fails the suite if any other anonymous endpoint appears.

Every business-rule/permission rejection anywhere in this feature
raises `HTTPException` with a **structured detail**:

```json
{ "detail": { "code": "stable_snake_case_code", "message": "Human-readable string." } }
```

The frontend should switch on `detail.code`, never parse `detail.message`.
A handful of pre-existing auth endpoints (`verify-email`,
`login`'s non-organization failures, `resend-verification`,
`forgot-password`, `reset-password`) still raise a bare string
`detail` -- those predate this convention and were left alone. `login`'s
two organization-status failures (`organization_suspended`,
`organization_archived`) do use the structured shape; see below.

## Auth changes

### `POST /api/v1/auth/register` -- REMOVED

The self-signup endpoint, its schemas, the `PendingRegistration` model
and the `pending_registrations` table are gone (migration
`d5e6f7a8b9c0` drops the table; unexpired registration codes in it were
discarded by design -- no flow can ever consume them). Unauthenticated
requests now get `404`.

### `POST /api/v1/auth/verify-email` and `POST /api/v1/auth/resend-verification` -- lockout only

These now serve exactly one flow: the **3-wrong-passwords lockout**.
After the third wrong password, `login` resets
`failed_login_attempts`, flips `is_verified` to `False`, and emails a
10-minute, single-use code; the account (admin or user) must verify
with that code before it can log in again. `resend-verification`
emails a fresh code to a locked account (throttled per email). Neither
endpoint creates anything anymore.

Both answer unknown emails, verified accounts, missing codes and wrong
codes with the **same generic response** (`400` on verify, the same
200 body on resend) so nothing on the anonymous surface reveals
whether an address has an account. Verify attempts are capped per
email (5 per 10-minute window). Codes are single-use and expire in 10
minutes -- `backend/tests/test_auth.py` pins all of it.

### `POST /api/v1/auth/login`

Unchanged shape. Newly rejects with `401` and a structured code when
the account's own organization is `suspended` or `archived`:

```json
{ "detail": { "code": "organization_suspended", "message": "Your organization has been suspended." } }
{ "detail": { "code": "organization_archived", "message": "Your organization has been archived." } }
```

Organization status rules at login: a **suspended** or **archived**
organization's members are refused outright (`401` with the structured
codes below) -- a suspended org's owner cannot even log in. There is
no pending state anymore; organizations are born active.

### `GET /api/v1/auth/me`

Response gained two fields, both `null` for `super_admin` /
`platform_soc_analyst` (neither is scoped to a single organization):

```json
{
  "...": "...",
  "organization": { "id": "...", "name": "...", "status": "active|suspended|archived", "soc_mode": "managed|in_house" } | null,
  "effective_modules": { "assets": "read|write", "...": "..." } | null
}
```

Deliberately does **not** require an active organization -- this is
one of the two endpoints (with the owner's `GET /organization`) that
must keep working regardless of status, so the frontend has something
to read in order to show the right suspended/archived screen.

## Platform admin: `/api/v1/admin/organizations` (super_admin-only)

| Method & path | Notes |
|---|---|
| `GET /` | `q`, `status`, `soc_mode`, `sort` (`created_at_desc\|created_at_asc\|name_asc\|name_desc`), `page`, `page_size`. Returns `{total, page, page_size, organizations: [...]}`. |
| `GET /{organization_id}` | Full detail: counts, `modules`, `assigned_soc_analysts`, `recent_activity` (last 20). |
| `POST /` | `{name, owner_email, soc_mode, industry?, max_members?}`. Creates an **active** organization, seeds every module enabled, and sends an `owner`-kind invitation to `owner_email` (the org has no owner account until that invitation is accepted). `409 email_already_registered` if the email already has an account. |
| `PATCH /{organization_id}` | `{name?, industry?, max_members?}`. |
| `GET /{organization_id}/invitations` | The organization's `owner`-kind invitations, any status -- the platform's "has the owner accepted yet?" view. Each row: `{id, email, kind, status, expired, created_at, expires_at, accepted_at}` (`expired: true` when still pending past `expires_at`). |
| `POST /{organization_id}/invitations/{invitation_id}/resend` | Rotates the pending owner invitation's token/expiry on the same row (the old link stops working) and re-sends the email. `409 invitation_not_pending` for an accepted/revoked row. |
| `DELETE /{organization_id}/invitations/{invitation_id}` | Revokes a pending owner invitation (`status=revoked`); the link then 404s. |
| `POST /{organization_id}/suspend` | `{reason}` (required, non-empty). `active -> suspended`. |
| `POST /{organization_id}/reactivate` | `suspended -> active` only. |
| `POST /{organization_id}/archive` | `active\|suspended -> archived`. Terminal -- nothing transitions out of `archived`. |
| `PUT /{organization_id}/modules` | `{modules: {<all 9 keys>: bool}}` -- the payload must name **every** module key, no more, no fewer. Returns `{modules, changed}`. |
| `PUT /{organization_id}/soc-mode` | `{soc_mode}`. Returns `{organization, soc_analyst_count, message?, warning?}` -- `message` when switching to `managed` strands existing `soc_analyst` members' soc/incidents access; `warning` when switching to `in_house` with zero `soc_analyst` members yet. |
| `GET /{organization_id}/members` | Owner(s) + `users` rows, flattened into one list with `account_type`. |
| `POST /{organization_id}/members/{account_type}/{account_id}/deactivate` | `account_type` is `admin\|user`. Refuses (`409 last_owner_protected`) to deactivate an organization's last active owner. |
| `GET /{organization_id}/activity` | Paginated `audit_logs` for the organization. |

An invalid status transition is `409 invalid_status_transition`;
an unknown organization id is `404 organization_not_found` everywhere
in this router.

## Platform admin: `/api/v1/admin/soc-analysts` (super_admin-only except `GET /me`)

| Method & path | Notes |
|---|---|
| `POST /` | `{email}`. Sends a `platform_soc`-kind invitation (no organization). `409 email_already_registered` if the email already has an account. |
| `GET /` | Every `platform_soc_analyst` admin, each with `assigned_organizations`. |
| `GET /me` | **platform_soc_analyst-only** (not super_admin). `{assigned_organizations}` for the calling analyst -- added so the SOC Team page's "your assigned organizations" placeholder has a real endpoint to read, since `GET /` above is super_admin-only. |
| `PATCH /{admin_id}` | `{is_active}`. |
| `PUT /{admin_id}/organizations` | `{organization_ids: [uuid, ...]}`. Replaces the full assignment set. Every id must currently be `soc_mode=managed` and not `archived`, or the whole request is rejected with `400 invalid_organization_assignment` (naming the offending ids) -- no partial application. |

## Organization owner: `/api/v1/organization` (organization_admin-only, own organization only)

Every endpoint below except `GET /` (the overview) also requires the
organization to be `active` -- a `suspended`/`archived`
organization gets `403` with code `organization_suspended` /
`organization_archived` from
`require_active_organization`.

| Method & path | Notes |
|---|---|
| `GET /` | The one exception above. Always returns the full payload -- counts + `recent_activity` (last 10) -- for the caller's own organization, whatever its status. |
| `GET /members` | This organization's `users` rows. |
| `PATCH /members/{user_id}` | `{role?, is_active?, team_id?}`. Setting `role=soc_analyst` while `soc_mode != in_house` is `422 soc_analyst_requires_in_house`. |
| `DELETE /members/{user_id}` | Hard-deletes if nothing (`audit_logs`, `tickets.assigned_user_id`, `escalations`) references the user; otherwise soft-deactivates instead. Response says which: `{deleted, deactivated}`. |
| `POST /invitations` | `{email, role, team_id?}`. `409 email_already_registered` / `409 invitation_already_pending` / `422 soc_analyst_requires_in_house` / `409 member_limit_reached` (against `organizations.max_members`) / `429 invitation_rate_limited` (20/org/hour). |
| `GET /invitations` | This organization's invitations, any status. |
| `POST /invitations/{id}/resend` | Only a `pending` invitation; rotates the token/expiry on the same row (the old link stops working). |
| `DELETE /invitations/{id}` | Only a `pending` invitation; sets `status=revoked`. |
| `GET /teams`, `POST /teams`, `PATCH /teams/{id}`, `DELETE /teams/{id}` | Standard CRUD. Deleting a team sets its members' `team_id` to `NULL` (`ON DELETE SET NULL`), it does not remove them. |
| `PUT /teams/{id}/members` | `{user_ids: [...]}`. Replaces the team's membership set (via `users.team_id` -- see `docs/DECISIONS.md` on why this is single-team, not many-to-many). |
| `GET /access` | The full role x module matrix: `{platform_enabled, role_has_default, owner_enabled, soc_gated, effective}` per `(role, module)` cell. |
| `PUT /access` | `{updates: [{role, module_key, enabled}, ...]}`. Rejects a module that isn't a default for that role (`422 module_not_default_for_role`) or that the platform has disabled for this organization (`422 module_disabled_by_platform`). |
| `GET /members/{user_id}/access` | Per-module `{role_has_default, platform_enabled, owner_enabled, soc_gated, denied, effective}` for this one member, layering their individual `UserAccessOverride` rows on top of the role-level picture `GET /access` returns. Added for the owner's per-member access drawer (Prompt B section B4), which needs to read a member's current state before showing the live effective preview -- there was previously no read endpoint, only the PUT below. |
| `PUT /members/{user_id}/access` | `{denied_modules: [module_key, ...]}`. Replaces that member's full override set to exactly the given list (an omitted previously-denied key is un-denied). |

## Public: `/api/v1/invitations` (no authentication)

| Method & path | Notes |
|---|---|
| `GET /{token}` | Validates a token. `404 invitation_not_found` for unknown, expired, *and* revoked alike -- never distinguished, so a stale link reveals nothing. Reading an expired-but-still-`pending` row flips its status to `expired` as a side effect. Returns `{kind, organization_name, role, email, expires_at}`. |
| `POST /accept` | `{token, full_name, password}`. Creates the account the invitation names (`owner` -> `admins`/`organization_admin`; `platform_soc` -> `admins`/`platform_soc_analyst`, no organization; `member` -> `users`/the invited role), marks the invitation `accepted` (single-use), and returns a normal login-shaped `{access_token, token_type, user}` so the invitee is immediately signed in. `409 email_already_registered` if the email became a registered account after the invite was sent. |

## Module keys

The 9 keys used throughout `organization_modules` /
`organization_role_access` / `user_access_overrides` /
`GET /organization/access`'s matrix (`app/modules.py`):

```
assets, soc, incidents, it_tickets, approvals, ai_agents, device_agents, reports, audit_logs
```

## Assets: `/api/v1/assets`

The first real (non-mock) pipeline data: events, alerts, incidents and
tickets all point at an asset, so the inventory exists first. Router:
`app/routers/assets.py`.

| Method & path | Who | Notes |
|---|---|---|
| `GET /` | module `assets` read+ | `organization_id` (platform SOC only), `q` (name/hostname/IP), `asset_type`, `criticality`, `status` (`active\|retired`), `tag`, `owner_user_id`, `team_id`, `sort` (`created_at_desc\|created_at_asc\|name_asc\|name_desc`), `page`, `page_size` (max 100). Returns `{total, page, page_size, assets: [...]}`. Each row carries `can_edit` -- the caller's per-row write permission (it_developer: own or team's assets only; owner/manager: always; read roles: never). |
| `POST /` | module `assets` write | See create payload below. Returns 201 with the row. |
| `GET /{asset_id}` | module `assets` read+ | 404 `asset_not_found` for another organization's id (existence is never leaked). |
| `PATCH /{asset_id}` | module `assets` write + row | Omitted fields stay untouched; an explicitly-sent `null` **clears** the field (unassign owner/team, blank a hostname). `name` can't be blanked. |
| `DELETE /{asset_id}` | module `assets` write + row | **Soft delete only**: sets `status=retired`. There is no hard-delete path at all -- nothing later can orphan an `asset_id` (see docs/DECISIONS.md). 409 `asset_already_retired` on a second retire. |
| `PUT /{asset_id}/tags` | module `assets` write + row | Replaces the full tag set. Deduped, trimmed, empty strings dropped. |
| `GET /summary` | module `assets` read+ | `{by_type, by_criticality, by_status}` counts. |
| `GET /lookup` | module `assets` read+ | `{users, teams}` for the create/edit form's pickers (GET /organization/members and /teams are owner-only, so a manager/developer filling in this form needs this). Active users and all teams of the target organization. |

A platform_soc_analyst reaches all `GET`s read-only by passing
`?organization_id=` -- checked against `soc_visible_organization_ids()`
(assigned + `managed` + `active`); an unassigned or unknown id is 404
`organization_not_found`, and a missing id is 400
`organization_id_required`. super_admin does not use this router at all
(403 `platform_admin_not_supported`); they read through the endpoint
below instead.

### Asset row shape

```json
{
  "id": "uuid", "name": "...", "hostname": null, "ip_address": null,
  "asset_type": "server", "criticality": "medium",
  "operating_system": null, "environment": null, "description": null,
  "owner_user_id": null, "owner_name": null,
  "team_id": null, "team_name": null,
  "status": "active", "last_seen_at": null, "created_at": "...",
  "tags": [], "can_edit": true
}
```

Create payload: `name` (required), `asset_type` (required), `hostname`,
`ip_address` (validated), `operating_system`, `environment`
(`production|staging|development`), `criticality` (default `medium`),
`owner_user_id`, `team_id`, `description`, `tags`. All the optional
strings are nullable -- an `application`/`cloud_resource` asset need not
have a hostname.

Every mutating action writes an audit entry (`asset.create`,
`asset.update`, `asset.status_change`, `asset.retire`,
`asset.tags_change`) with a before/after summary under `details`.

## Platform admin: `GET /api/v1/admin/organizations/{id}/assets`

super_admin-only read view of one organization's assets -- same list
filters, sort and row shape as `GET /assets` above, with `can_edit`
always `false`. Write endpoints reject platform accounts everywhere
(`403 platform_admin_not_supported`), matching how every other
admin-side view of one organization's data is read-only.

## Asset error code reference

| Code | Status | Where |
|---|---|---|
| `asset_not_found` | 404 | get/patch/delete/tags, incl. another organization's id |
| `duplicate_hostname` | 409 | create/patch -- same (organization, lower(hostname)) as another asset; hostname is optional, uniqueness applies only when set |
| `invalid_asset_type` / `invalid_criticality` / `invalid_environment` / `invalid_status` / `invalid_ip_address` | 400 | field validation on create/patch and list filters |
| `name_required` | 400 | create/patch with a blank name |
| `owner_not_found` / `team_not_found` | 404 | owner_user_id/team_id not in this organization |
| `asset_not_editable` | 403 | caller has module write but not row-level write on this asset |
| `asset_already_retired` | 409 | double retire |
| `organization_id_required` | 400 | platform SOC analyst GET without organization_id |
| `platform_admin_not_supported` | 403 | super_admin on /assets/*, or any platform account on a write endpoint |

## Event sources: `/api/v1/event-sources`

Registered event sources (a linux auth collector, an application, docker,
a network probe, a custom JSON feed) and their ingestion API keys.
`app/routers/event_sources.py`.

Access: **organization_admin (owner) and security_manager only** for
all write endpoints and key management (docs/DECISIONS.md -- minting
keys is security administration, not `assets`-write); soc_analyst and
auditor get the read-only list; platform accounts are rejected (403
`platform_admin_not_supported`) -- a per-organization read view belongs
on an admin-side endpoint in a later milestone.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /` | any active-org account | `{event_sources: [...]}`, newest first; each row: `id, name, source_type, asset_id, enabled, status, last_event_at, created_at, can_manage` |
| `POST /` | owner / security_manager | `{name, source_type, asset_id?, enabled?=true, config?}`; 201, audit `event_source.create` |
| `GET /{id}` | any active-org account | one row; another org's id is 404 |
| `PATCH /{id}` | owner / security_manager | partial; `enabled: false` audits `event_source.disable` |
| `DELETE /{id}` | owner / security_manager | soft-disable only (history keeps the source); audit `event_source.disable` |
| `POST /{id}/keys` | owner / security_manager | 201 with the FULL key **exactly once**; only `key_hash` (SHA-256) + short `prefix` are stored; audit `api_key.create` stores the prefix, never the key |
| `GET /{id}/keys` | owner / security_manager | `prefix`, `created_at`, `last_used_at`, `revoked`, `revoked_at` -- never the key or its hash |
| `DELETE /{id}/keys/{key_id}` | owner / security_manager | revoke (not delete); collectors using it fail immediately; audit `api_key.revoke` |

**Ingestion authentication** (used by the P07 ingestion endpoints):
`Authorization: Bearer sx_<prefix>_<secret>` resolved by the reusable
dependency `get_event_source_from_api_key` -- constant-time hash
compare, `last_used_at` updated, per-key `rate_limit_for_key` hook (stub
until P07), revoked key -> 401 `invalid_api_key`, disabled source -> 403
`event_source_disabled`. Key format: 32+ random bytes, shown once.

### Event source error codes

| Code | Status | Where |
|---|---|---|
| `event_source_not_found` | 404 | get/patch/delete/keys, incl. another organization's id |
| `event_source_already_disabled` | 409 | double disable |
| `event_source_disabled` | 403 | valid key whose source is disabled |
| `invalid_api_key` | 401 | missing/garbled/unknown/revoked key -- one identical response for every failure shape |
| `api_key_not_found` / `api_key_already_revoked` | 404 / 409 | revoke |
| `invalid_source_type` / `name_required` / `asset_not_found` | 400 | field validation |
| `event_sources_write_required` | 403 | authenticated org account without the owner/security_manager role |
| `platform_admin_not_supported` | 403 | platform accounts on this router |

## Event ingestion and read API: `/api/v1/events`

The event pipeline: a collector POSTs raw records; the API validates
them cheaply and enqueues; the Arq worker normalizes, deduplicates,
enriches and stores (`security_events`); the SOC-side read API serves
them back. Router: `app/routers/events.py`; shared validation logic
(`app/event_ingestion.py`); worker job (`app/worker/event_jobs.py`);
parsers (`app/worker/parsers.py`). List-query performance is measured
against 100k rows in `docs/reports/event-ingestion.md`.

### `POST /api/v1/events` (ingestion -- API key, no user login)

Auth: `Authorization: Bearer sx_<prefix>_<secret>` (P06's
`get_event_source_from_api_key` -- constant-time hash compare, updates
`last_used_at`). One key = one event source = one organization. An
`organization_id` in the payload is never read: the organization always
decides from the key.

Body: one event object, a list of event objects, or `{"events": [...]}`.
Limits (settings-configurable): at most 500 events per batch and at
most 1 MiB per request (checked before parsing; `413`). A fixed-window
per-key rate limit in Redis defaults to **600 events/minute**
(`events_rate_limit_per_minute`); the request itself costs one slot at
auth time and the endpoint tops up the remaining `accepted - 1`, so a
batch of N costs exactly N (`429 rate_limited` when exhausted). Redis
being down degrades the limit to "no limit" rather than failing
ingestion.

Response: `202` with `{"status", "accepted", "rejected", "results":
[{"index", "status": "accepted"|"rejected", "reason"?}, ...]}` -- per-item
reasons for every rejected record. Nothing heavy happens inline:
accepted records are handed to the worker via `enqueue_work
("process_events", ...)`; if Redis is unreachable the response is still
202 with an `X-Ingestion-Warning: queued=false` header telling the
collector to re-send the batch.

Request-level errors: `413 request_too_large` / `413 batch_too_large`,
`400 invalid_json`, `400 invalid_batch`, `400 empty_batch`, `401
invalid_api_key`, `403 event_source_disabled`, `429 rate_limited`.

### The versioned event schema (`schema_version` "1.0")

Every record is validated against this schema (`app/event_ingestion.py
::validate_event_record`):

| Field | Required | Rules |
|---|---|---|
| `schema_version` | no | Defaults to "1.0". Bumped when the schema changes; the worker keeps honoring versions it knows. |
| `timestamp` | yes | ISO-8601 (naive = UTC). Rejected when more than **24 hours in the future** or **older than 30 days** (per-item reason). |
| `source_type` | yes | One of `linux_auth`, `application`, `docker`, `network`, `windows`, `custom_json`, `test` (the `EventSourceType` enum; `windows` is for the endpoint agent arriving in P21). |
| `event_type` | yes | **Fixed vocabulary** below. Anything else is rejected at the API with a per-item reason. |
| `message` | yes | Non-empty string; the human-readable event text. |
| `host` / `asset` | no | Strings; host/asset identifier used for asset enrichment by hostname/IP match. |
| `user` | no | String; the acting/target user. |
| `ip` | no | String; the source IP. |
| `process` | no | String; the producing process/service. |
| `severity_hint` | no | One of `critical\|high\|medium\|low\|info`. Wins over the severity defaults. |
| `raw` | no | The verbatim original record (string or JSON object), kept for the parsers and stored size-capped in `raw_data`. |

### The fixed `event_type` vocabulary

39 values, grouped by the source types that produce them
(`app/event_ingestion.py::EVENT_TYPE_VOCABULARY` is the authoritative
list -- keep that dict and this table in sync):

- **linux_auth:** `auth_success`, `auth_failure`, `sudo_command`,
  `user_add`, `user_delete`, `group_change`, `package_install`
- **application:** `app_error`, `app_warning`, `app_login`,
  `app_login_failed`, `config_change`, `permission_change`,
  `api_request`, `api_error`
- **docker:** `container_start`, `container_stop`, `container_kill`,
  `container_create`, `container_destroy`, `image_pull`, `image_push`,
  `docker_daemon_event`
- **network:** `firewall_allow`, `firewall_deny`, `port_scan`,
  `ids_alert`, `connection_allowed`, `connection_blocked`, `dns_query`,
  `dns_response`
- **windows (P21 agent):** `logon_success`, `logon_failure`,
  `process_create`, `service_install`, `account_created`,
  `account_disabled`, `account_lockout`, `log_cleared`,
  `policy_change`, `scheduled_task`
- **custom_json / test / fallback:** `custom`, `test_event`, `other`

### Normalization (the worker)

The `process_events` job parses each record with its source-type parser
into the normalized schema and stores `raw_data` (size-capped at
64 KB) and `normalized_data` (schema_version, types, message,
host/user/ip/process, asset context, parser-extracted fields). Merge
rules: the collector's explicit fields win over parser guesses; a
parser-recognized raw record re-classifies the event type (raw content
is ground truth); a recognized verb with no vocabulary mapping stores
`event_type: "other"` with the raw record kept verbatim; an
unparseable record keeps the declared type. Severity: `severity_hint`
> the event-type default (e.g. `log_cleared` critical, `port_scan`
high, `auth_failure` medium) > `info`.

**Dedup:** `dedup_hash` = SHA-256 over (organization, source,
second-truncated timestamp, event_type, host, user, ip, message),
uniquely indexed per organization
(`uq_security_events_org_dedup_hash`); the worker inserts with
`ON CONFLICT DO NOTHING`, so replaying an identical batch adds zero
rows. The organization id in the hash means two organizations can
never collide on identical content.

**Enrichment:** the event's asset context (asset id, criticality,
owner) is resolved by exact case-insensitive hostname match first,
then IP, against the organization's active assets; matched, it fills
`asset_id` and the `normalized_data.asset` object.

### `GET /api/v1/events` (read -- user token, module `soc` read)

Filters: `time_from`, `time_to` (ISO-8601), `source_id`, `event_type`
(vocabulary), `severity`, `asset_id`, `user` (partial match), `ip`,
`q` (free text over type/user/ip and the JSONB payloads), and
`organization_id` (optional; super_admin / platform SOC scoping the UI
to one organization -- an id the caller cannot see, or one that doesn't
exist, is `404 organization_not_found` so a guessed id reveals
nothing). Pagination: cursor (keyset on `occurred_at DESC, id DESC`;
`limit` 1-200, default 50), response `{"events": [...],
"next_cursor"}`. Detail `GET /api/v1/events/{id}` adds `raw_data`. A
different organization's event id is `404 event_not_found` (existence
never leaked).

### `GET /api/v1/events/summary` (aggregates for the SOC Overview tile)

Same auth, visibility and filters as the list endpoint (including
`organization_id`). One indexed aggregate over the window ending now:
`{"total", "buckets", "bucket_hours", "timeline": [count per bucket,
oldest first], "by_severity": {...}, "by_type": {...}}`. `buckets`
(1-48, default 12) and `bucket_hours` (1-720, default 2) size the
timeline. A platform SOC analyst with zero assigned organizations gets
all zeros. Defined before `/{event_id}` so `summary` is never read as
an event id.

Visibility (the access matrix; `app/access.py
::soc_visible_organization_ids` plus the owner's oversight rule):

| Caller | Sees |
|---|---|
| `super_admin` | every organization. |
| `platform_soc_analyst` | assigned + `managed` + `active` organizations only; zero assigned -> an empty list. |
| In-house organization's accounts with module `soc` read | their own organization. |
| **Managed** organization's owner | read-only oversight of their organization's events (`soc: read` under managed mode). |
| Managed organization's own members (non-owner) | `403 module_not_available` -- platform SOC staff work managed orgs. |
| Organization with the `soc` module disabled | `403 module_not_available`. |

### Event error codes

| Code | Status | Where |
|---|---|---|
| `request_too_large` / `batch_too_large` | 413 | body > 1 MiB / batch > 500 events |
| `invalid_json` / `invalid_batch` / `empty_batch` | 400 | body shape |
| `invalid_api_key` / `event_source_disabled` | 401 / 403 | key auth (P06 semantics) |
| `rate_limited` | 429 | per-key fixed window exhausted |
| `invalid_time_range` / `invalid_event_type` / `invalid_severity` / `invalid_cursor` | 400 | read-API filter validation |
| `event_not_found` | 404 | detail, incl. another organization's id |
| `soc_not_visible` | 403 | caller with no events visibility at all |

## Detection rules: `/api/v1/detection`

The deterministic rule engine running in the worker over normalized
events (P23). Rules are DATA: every rule's `condition` is a JSON
definition validated by Pydantic (`app/detection/definitions.py`), and
only the three evaluator functions are code. Router:
`app/routers/detection.py`; engine: `app/detection/`.

### Rule types and their definitions

| Type | Definition fields | Fires when |
|---|---|---|
| `threshold` | `event_types` (1+), `threshold` (2..10000), `window_seconds` (60..86400), `group_by` (`user\|ip\|host`, default `user`) | any group reaches `threshold` matching events inside the window |
| `sequence` | `steps` (2..5, each `{event_type, fields?}`), `window_seconds`, `group_by` | the steps occur IN ORDER within the window for the same group key |
| `pattern` | `match` (1+ conditions, AND), `exclude` (0+ conditions, the allowlist/blocklist) | an event matches all `match` conditions and none of `exclude` |

A condition is `{field, op, value}` with `op` one of `eq`, `contains`,
`starts_with`, `ends_with`, `regex`; `field` names a normalized column
(`event_type`, `user`, `ip`, `host`, `process`, ...) or digs one level
into the payloads with `raw.<key>` / `normalized.<key>`. Events missing
the `group_by` value are skipped for that rule (never folded into one
shared None group). Windows are LEFT-EDGE INCLUSIVE; out-of-order
arrival never matters (evaluators sort by time).

### Built-in rules (8, seeded idempotently at worker startup)

`organization_id` is NULL on these rows; the partial unique index on
`name WHERE organization_id IS NULL` makes the seed's
`ON CONFLICT DO UPDATE` safe -- re-seeding refreshes
definition/description/severity but never touches per-organization
enable/disable. All 8 carry a MITRE ATT&CK technique id and a one-line
"why it matters":

| Stable id | Name | Type | Severity | MITRE |
|---|---|---|---|---|
| `repeated-failed-logins` | Repeated failed logins | threshold: 20 failures / 10 min / per user | high | T1110 |
| `success-after-failures` | Successful login after many failures | sequence: failure -> success / 15 min / per user | critical | T1110 |
| `privileged-group-change` | Privileged group membership change | pattern: group_change/process_create naming sudo, wheel, Domain Admins; `svc.*` excluded | high | T1098 |
| `new-local-user` | New local user created | pattern: `user_add` or `account_created` | medium | T1136 |
| `service-installed` | Service installed | pattern: `service_install` (7045) | high | T1543.003 |
| `audit-log-cleared` | Audit log cleared | pattern: `log_cleared` (1102) | critical | T1070.001 |
| `suspicious-process-path` | Suspicious process from a user-writable path | pattern: `process_create` from Temp/Downloads/AppData; msedge.exe excluded | high | T1059 |
| `admin-login-new-ip` | Admin login from a new IP | sequence: app_login -> sudo_command / 30 min / per IP | high | T1078 |

### `GET /api/v1/detection/rules` (module `soc` read)

Built-in rules + this organization's own (custom creation arrives in
P24), sorted by name, each row:

```json
{
  "id": "uuid", "name": "...", "description": "...",
  "rule_type": "threshold|sequence|pattern", "condition": {...},
  "severity": "critical|high|medium|low|info",
  "mitre_technique": "T1110", "builtin": true,
  "default_enabled": true, "enabled": true,
  "organization_id": null, "created_at": "..."
}
```

`default_enabled` is the rule row's own flag; `enabled` is the
EFFECTIVE state (the organization's `organization_rule_settings`
override when present, else the default). Platform accounts get `403
platform_admin_not_supported`.

### `PATCH /api/v1/detection/rules/{id}/enabled`

Body `{"enabled": bool}`. The organization owner
(organization_admin) or a security_manager only -- the event-sources
guard pattern (toggling detections is security administration, not
soc-write). Never touches the shared rule row: the choice is written
to `organization_rule_settings` (one row per explicit override,
survives re-seeding) and audited as `detection_rule.enable` /
`detection_rule.disable`. Unknown or another organization's rule id is
`404 detection_rule_not_found`.

### Rule hits (worker output, P10's input)

Every newly stored event batch is evaluated inline at the end of
`process_events` against the organization's enabled rules; a match
writes a `rule_hits` row -- `{rule, organization, rule_name, severity,
group_key ("user=alice" / "ip=1.2.3.4" / "event=<id>"), event_ids,
event_count, window_start, window_end}`. Chosen over a queue message:
hits need queryable history (see docs/DECISIONS.md). Sliding-window
state lives in Redis sorted sets keyed by
`detection:window:{org}:{rule}:{group_by}:{group_value}` -- the
organization id in the key makes cross-organization isolation
structural; Redis down degrades to in-memory windows (a detection may
be delayed, never fabricated). A disabled rule never fires, and a
replayed batch (already-deduplicated events) evaluates nothing new.

### `GET /api/v1/detection/rules/quality` (S7)

Production-side, org-scoped precision per rule over a trailing window
(`?window_days=1..365`, default 30) -- no labelled ground truth
needed, unlike the synthetic eval below. Every builtin + the
organization's own rule is listed, including ones with zero alerts in
the window:

```json
{
  "window_days": 30, "window_start": "...",
  "rules": [
    {
      "id": "uuid", "name": "...", "severity": "high", "builtin": true,
      "alerts_created": 12, "dismissed": 3, "converted": 7,
      "incidents_false_positive": 1,
      "analyst_confirmed_precision": 0.7
    }
  ]
}
```

- `dismissed` / `converted` are the analyst's own call on each alert --
  the real-world proxy for false positive / true positive, since
  production has no labelled ground truth.
- `incidents_false_positive`: of the alerts converted into an
  incident, how many of those incidents were LATER marked
  `FALSE_POSITIVE`. Reported alongside the headline number rather than
  subtracted from it (see docs/DECISIONS.md "S7 Detection quality") --
  `analyst_confirmed_precision` does not currently back out a closure
  that happened after conversion.
- `analyst_confirmed_precision = converted / (converted + dismissed)`,
  `null` when that denominator is 0 (nothing to judge the rule on yet
  -- never reported as `0`, which would misleadingly read as "this
  rule is bad").
- Read access matches `GET /rules` (owner or security_manager, not
  locked to owner-only); platform accounts get `403
  platform_admin_not_supported`.
- For the SYNTHETIC confusion matrix (TP/TN/FP/FN against labelled
  attack scenarios through the real detection pipeline), see
  `backend/scripts/detection_eval.py` and the generated
  `docs/reports/detection-quality.md` -- a different, complementary
  measurement from this endpoint's real production data. How to
  re-run it, read the numbers, and its honest limitations:
  `docs/reports/detection-eval-howto.md`.

### Detection error code reference

| Code | Status | Where |
|---|---|---|
| `detection_rule_not_found` | 404 | PATCH enabled, incl. another organization's id |
| `detection_rules_write_required` | 403 | PATCH enabled by a non-owner/non-security_manager |
| `platform_admin_not_supported` | 403 | platform accounts on both endpoints |

## Alerts: `/api/v1/alerts`

P10: rule hits become deduplicated alerts, related alerts are
correlated, and everything is routed by the organization's soc mode.
Pipeline: `app/alerting.py` (worker-side, INLINE at the end of
`process_events`, the same transaction as the hit writes -- a failure
rolls back hits and alerts together and the next batch retries);
API: `app/routers/alerts.py`.

### Dedup (hit -> alert)

One alert per (organization, rule, group key, time bucket). The bucket
is the hit's `window_end` floored to the rule's
`dedup_window_seconds` (default 900 = 15 minutes, per-rule column).
Repeated hits inside the window FOLD into the existing alert:
`event_count` grows, `first_seen_at`/`last_seen_at` extend,
`alert_events` gains links (capped at 50 stored links per alert -- the
true count lives in `event_count`). A hit in a fresh bucket creates a
new alert. The fold is race-safe via the partial unique index on
`(organization_id, dedup_key) WHERE dedup_key IS NOT NULL`; the dedup
key is `{rule_name}:{group_key}:{bucket}`. Correlation keys
(username/source_ip/asset_id) are resolved from the supporting events'
normalized view -- a pattern hit's group key names ONE event, so the
"same user/ip/asset" matching needs the resolved values.

### Correlation (exactly one built-in rule)

The `correlation_rules` row "Brute force followed by privileged
activity" (built-in, `organization_id` NULL, seeded idempotently at
worker startup like the detection rules -- `correlation_rules` carries
the same partial unique name index): repeated failed logins + a
successful login + a privileged group action for the SAME user within
30 minutes => ONE high-severity correlated alert ALONGSIDE the three
underlying ones (they stay visible in the queue -- docs/DECISIONS.md),
a `correlations` row with the human-readable reasoning ("why these
were grouped"), and `correlation_alerts` links to the grouped alerts.
Grouping key: the username every candidate alert shares (resolved from
the supporting events' normalized view); the source IP is only a
fallback signature when no username resolved -- assets correlate only
through the user acting on them. Correlation dedup key
`corr:{rule}:{user}=<name>:{bucket}` -- re-running the same attack
window never stacks a second correlation.

### Routing matrix (who sees / works which queue)

| Caller | Sees | Writes |
|---|---|---|
| super_admin | everything | yes |
| platform_soc_analyst assigned to the org (managed+active) | that org's queue | yes |
| platform_soc_analyst, unassigned | empty queue (200) | -- (404 on any id) |
| owner, soc_mode=managed | own org, read-only | 403 `alert_write_not_allowed` |
| security_manager, soc_mode=managed | own org, read-only | 403 `alert_write_not_allowed` |
| soc_analyst, soc_mode=managed | nothing (403) | -- |
| auditor / it_developer | nothing (403) | -- |
| owner / security_manager, soc_mode=in_house | own org | yes |
| soc_analyst, soc_mode=in_house | own org | yes |

A managed organization's alerts are worked by platform SOC staff only;
its own owner/security_manager keep read oversight. Existence never
leaks: an invisible or cross-organization id is 404.

### `GET /api/v1/alerts` (module `soc` read)

Query: `status`, `severity`, `rule_id`, `asset_id`, `assigned_to_me`,
`time_from`/`time_to` (ISO-8601, on `last_seen_at`), `organization_id`
(platform roles; a non-visible id is 404), `limit` (1..200), `cursor`.
Sort `(last_seen_at DESC, id DESC)`, keyset cursor (base64 `{t, id}`),
response `{alerts: [...], next_cursor}`. Each row: id,
organization_id, kind ("detection"|"correlation"), rule_id,
rule_name, asset_id, severity, status, title, summary, group_key,
username, source_ip, event_count, first_seen_at, last_seen_at,
dismissed_reason, assigned_account_type, assigned_account_id,
correlation_id (pointer when the alert belongs to one), created_at.

### `GET /api/v1/alerts/{id}`

The alert plus: `events` (the supporting security_events, ordered by
occurred_at, max 200), `rule` (the detection rule; null on
correlation alerts), `correlation` (null, or {title, severity,
reasoning, first_seen_at, last_seen_at, event_count,
grouped_alerts: [...]} -- grouped_alerts are full alert rows), and
`history` (the alert's own timeline).

### Status transitions (one map, tested)

```
new          -> triaged | dismissed
triaged      -> investigating | dismissed
investigating -> triaged | dismissed | converted
dismissed    -> (only via /reopen)
converted    -> (terminal)
```

`ALERT_TRANSITIONS` in `app/routers/alerts.py` is the single source of
truth; an invalid move is `409 invalid_alert_transition`.

- `POST .../acknowledge` -- new -> triaged ONLY.
- `POST .../assign` -- body `{account_type: "admin"|"user",
  account_id}`. An in-house queue assigns to that org's own
  soc_analyst users; a platform-SOC-worked queue assigns to a platform
  SOC analyst assigned to that organization. Wrong-org/role targets
  are `422 assignee_not_in_scope` (unknown account:
  `404 assignee_not_found`).
- `POST .../dismiss` -- body `{reason}` REQUIRED (missing/empty: 422);
  the reason is stored on the alert and in history/audit.
- `POST .../reopen` -- only from dismissed, back to new; clears the
  dismissal reason.

Every change writes ONE `alert_history` row (the per-alert timeline;
worker-created alerts carry a `create` row with actor_type=system) and
ONE `audit_logs` row (`alert.acknowledge|assign|dismiss|reopen`).

### Alerts error code reference

| Code | Status | Where |
|---|---|---|
| `soc_not_visible` | 403 | list/detail for callers with no soc access at all |
| `alert_not_found` | 404 | invisible or cross-org ids; unassigned platform SOC |
| `alert_write_not_allowed` | 403 | managed-org accounts attempting writes |
| `invalid_alert_transition` | 409 | moves outside the map; reopen of a non-dismissed alert |
| `assignee_not_found` | 404 | assign to an unknown account |
| `assignee_not_in_scope` | 422 | assign outside the queue's scope rules |
| `invalid_status` / `invalid_severity` | 400 | unknown filter values on the list |
| `invalid_time_range` / `invalid_cursor` | 400 | malformed time/cursor query values |

### Frontend consumption (the SOC workspace pages)

The SOC UI (`src/features/soc/` shared components; pages at `/soc`,
`/soc/alerts`, `/admin/soc-queue`, and the read-only
`/organization|manager/security-activity`) is the reference client for
this section: it calls list + detail + the four actions directly via
`src/lib/api.ts` (`apiListAlerts`/`apiGetAlert`/`apiAcknowledgeAlert`/
`apiAssignAlert`/`apiDismissAlert`/`apiReopenAlert`), never the mock
layer. KPI/per-organization counts are computed client-side from the
loaded page (limit 200 -- docs/DECISIONS.md), write buttons render
only when the caller may write (a managed org's own accounts get a
read-only view matching the 403s above), and event volume uses
`GET /events/summary`.

## Incidents: `/api/v1/incidents`

The controlled incident lifecycle with a timeline. Router:
`app/routers/incidents.py`; the transition map
(`INCIDENT_TRANSITIONS`) is the single source of truth. Tables:
`incidents` (+ `incident_alerts`, `incident_events`, `incident_assets`,
`incident_timeline`), widened by migration `c2d3e4f5a6b7` (assignee,
resolution summary, closure reason, duplicate parent). The enum
`IncidentStatus` stores UPPERCASE values (`NEW`, `TRIAGED`, ...
`CONTAINMENT`, `VERIFICATION` are the enum's own names for the
lifecycle's contained / pending-verification states).

### Creation

| Method & path | Notes |
|---|---|
| `POST /` | Manual creation: `title` (required), `description`, `severity` (default medium), `priority` (suggested `P1`..`P4` -- P13 derives the real one), `category`, plus optional `asset_id` and `event_ids`. Status starts `NEW`. Org-scoped callers create in their own organization; platform roles/super_admin must name `organization_id` (400 `organization_id_required` without it; an invisible id is 404). |
| `POST /from-alerts` | Create from 1+ alerts of ONE organization (`400 alerts_from_multiple_organizations` otherwise). Links the alerts and their supporting events, sets severity to the max of the alerts, and marks NEW alerts `TRIAGED` -- alert status follows the incident. An already-converted alert is 409 `alert_already_converted`. |

### The transition table (one map, tested)

```
NEW           -> TRIAGED | INVESTIGATING | FALSE_POSITIVE | DUPLICATE
TRIAGED       -> INVESTIGATING | ESCALATED | FALSE_POSITIVE | DUPLICATE
INVESTIGATING -> TRIAGED | CONTAINMENT | ESCALATED | FALSE_POSITIVE | DUPLICATE
CONTAINMENT   -> INVESTIGATING | REMEDIATION | ESCALATED | FALSE_POSITIVE | DUPLICATE
REMEDIATION   -> CONTAINMENT | VERIFICATION | ESCALATED | FALSE_POSITIVE | DUPLICATE
VERIFICATION  -> REMEDIATION | RESOLVED | ESCALATED | FALSE_POSITIVE | DUPLICATE
RESOLVED      -> CLOSED | REOPENED
CLOSED        -> REOPENED
REOPENED      -> TRIAGED | INVESTIGATING | CONTAINMENT | ESCALATED | FALSE_POSITIVE | DUPLICATE
ESCALATED     -> TRIAGED | INVESTIGATING | CONTAINMENT
FALSE_POSITIVE, DUPLICATE -> (terminal)
```

Who may transition: super_admin, an assigned platform SOC analyst
(managed orgs), an in-house org's own soc_analyst -- EXCEPT the
security_manager, whose ONE write is requesting `ESCALATED` from any
state that allows it. An invalid move is `409
invalid_incident_transition` with `allowed_next_states` in the detail.

Payload requirements per target: `CLOSED` requires a non-empty
`resolution_summary` (422 `resolution_summary_required`);
`FALSE_POSITIVE`/`DUPLICATE` require a `reason` (422
`closure_reason_required`); `DUPLICATE` additionally requires
`parent_incident_id` -- same organization, not itself (422
`duplicate_parent_required` / `duplicate_parent_invalid`, unknown id
404). Moving to RESOLVED stamps `resolved_at`; CLOSED also stamps
`closed_at`; REOPENED clears the closure fields.

**Alert status follows the incident:** creation (or later linking) of
a NEW alert marks it TRIAGED; the incident reaching RESOLVED/CLOSED
marks its linked alerts CONVERTED; the incident closing as
FALSE_POSITIVE/DUPLICATE DISMISSES its linked alerts with the
incident's closure reason (each also writes one `alert_history` row
with `detail.via="incident_transition"`).

### Ownership by SOC mode (the alerts matrix, reused)

Visibility is `soc_visible_organization_ids()` everywhere plus the
owner's oversight: managed orgs' incidents are worked by platform SOC
analysts assigned to them (owner + security_manager keep READ
oversight); in-house orgs' incidents are worked by their own
soc_analyst users. Existence never leaks: an invisible or cross-org id
is 404 `incident_not_found`.

### Reading and editing

| Method & path | Notes |
|---|---|
| `GET /` | Filters: `status`, `severity`, `assignee` ("me" or an account id), `asset_id`, `time_from`/`time_to` (on `opened_at`), `organization_id` (platform roles; invisible id 404). Keyset cursor on `(opened_at DESC, id DESC)`; rows carry `alert_count` and `open_ticket` (the incident's OPEN remediation ticket as `{id, ticket_number, status, priority}`, absent when none is open; resolved/closed tickets do not count). |
| `GET /{id}` | The incident plus `alerts`, `events`, `assets`, `duplicate_of`, the full `timeline`, `allowed_next_states`, and `recommended_response` (S6: the deterministic playbook for this incident's linked alerts -- see "Remediation playbooks" below -- `[]` when nothing on it matched a covered scenario; never AI-generated, present even when the organization has AI off) -- the transition map's row for the incident's status, filtered to what THIS caller may do: a writer sees the full list, the security_manager sees `["ESCALATED"]` (their one write, both soc modes), and read-only callers (owner oversight, the IT developer's shared window) see `[]` so a UI can render its action buttons straight from this field. |
| `PATCH /{id}` | `title`, `description`, `severity`, `assigned_account_type`+`assigned_account_id` (assignee validated by soc mode: a managed org's incidents assign to assigned platform SOC analysts, an in-house org's to its own soc_analyst users; unknown id 404 `assignee_not_found`, wrong role 422 `assignee_not_in_scope`). No-op changes write nothing. |
| `POST /{id}/transition` | The one state-change door (table above). |
| `POST /{id}/links` | `{action: add\|remove, alert_id | event_id | asset_id}` -- exactly one target (400 `link_target_required`); every row must belong to the incident's organization (404). Adding an asset with no primary asset set makes it primary. |
| `POST /{id}/merge` | Merge ANOTHER incident into this one: the duplicate is marked DUPLICATE with reason + parent, its alert/event/asset links MOVE to the parent, and both timelines record the merge. Already-terminal duplicate/FP is 409 `incident_already_closed`. |
| `POST /{id}/comments` | `{body, visibility: internal|shared}` (default internal). Every comment is an `incident_timeline` row with `entry_type=comment`. |

### The timeline and who sees what

Every creation, state change, assignment, link change, comment and
merge appends one `incident_timeline` row (`entry_type`, actor
type/id, description, metadata) and one `audit_logs` row in the same
transaction. `entry_metadata.visibility` on a comment is `internal`
(SOC-only, the default) or `shared`. **IT developers** get a narrow
read-only window: their own organization's incidents via list/detail,
with internal timeline entries filtered out server-side -- they see
shared comments only, and every write endpoint is refused (403
`module_not_available`/`incident_write_not_allowed`). A **managed**
organization's owner and security_manager read the same filtered
(shared-only) timeline: their oversight covers the story shared with
the organization, while the platform SOC's internal notes stay
SOC-only. An in-house organization's owner/manager keep the full
timeline -- their own SOC team wrote it.

### Incidents error code reference

| Code | Status | Where |
|---|---|---|
| `soc_not_visible` | 403 | list/create for callers with no incidents visibility at all |
| `incident_not_found` | 404 | invisible or cross-org ids; unassigned platform SOC |
| `incident_write_not_allowed` | 403 | managed-org accounts, owner, security_manager (except escalation), IT developers |
| `invalid_incident_transition` | 409 | moves outside the table (detail carries `allowed_next_states`) |
| `resolution_summary_required` | 422 | CLOSE without a summary |
| `closure_reason_required` | 422 | FALSE_POSITIVE/DUPLICATE without a reason |
| `duplicate_parent_required` / `duplicate_parent_invalid` | 422 | DUPLICATE without a parent / parent = itself |
| `incident_already_closed` | 409 | merging an already-terminal duplicate |
| `alert_already_converted` | 409 | from-alerts with an alert already in an incident |
| `alerts_from_multiple_organizations` | 400 | from-alerts across orgs |
| `organization_id_required` | 400 | platform-role create without organization_id |
| `alert_not_found` / `event_not_found` / `asset_not_found` | 404 | links/creation naming a foreign or unknown row |
| `assignee_not_found` | 404 | assign to an unknown account |
| `assignee_not_in_scope` | 422 | assign outside the soc-mode scope rules |
| `link_target_required` | 400 | links payload naming 0 or 2+ targets |
| `invalid_status` / `invalid_severity` | 400 | unknown status/severity values |
| `invalid_time_range` / `invalid_cursor` / `invalid_assignee` | 400 | malformed query values |

## Tickets: `/api/v1/tickets` (the remediation workflow)

P13: the workflow between the SOC and IT. Router
`app/routers/tickets.py`; domain logic (priority formula, SLA
seeding/stamping/evaluation, assignment rules, auto-creation
eligibility, the transition map) lives in `app/tickets.py` so the HTTP
and worker layers test without a database. Tables: `tickets`,
`ticket_assignments`, `ticket_comments`, `ticket_status_history`,
`tasks`, `assignment_rules`, `sla_policies`, `escalations`,
`verifications` (migration `a8c1e5f7b9d0`). The `TicketStatus` enum
stores UPPERCASE values (`OPEN`..`CLOSED`), like `IncidentStatus`.

Ownership by SOC mode (the incidents matrix, adapted): a ticket
ALWAYS belongs to the organization whose IT will fix it. In **managed**
mode the platform SOC staff assigned to the org create, assign, verify
and close its tickets, and that org's own **it_developer** users still
see and work them (shared comments only); in **in_house** mode the
org's own soc_analyst works the SOC side. IT developers never see the
SOC's internal comments -- they are filtered out server-side, never
merely hidden client-side.

### Creation and priority

| Method & path | Who | Notes |
|---|---|---|
| `POST /` | SOC-side writer | `title` (required), `description`, `category`, `severity` (default medium), `asset_id`, `incident_id`, `priority` (SOC override, audited as `ticket.priority_override`), `organization_id` (required for platform roles/super_admin -- 400 `organization_id_required` without it, invisible id 404). Status starts `OPEN`; SLA deadlines stamped from the org's policy for the computed priority. |
| `GET /` | any ticket-visible caller | Filters: `status`, `priority`, `assignee` (`me` or an id), `team_id`, `incident_id`, `asset_id`, `sla_state` (`on_track|at_risk|breached|none`), `organization_id` (platform roles; invisible id 404). |
| `GET /{id}` | any ticket-visible caller | Ticket + `assignments`, `comments` (internal filtered for IT), `tasks`, `evidence`, `status_history`, `verifications`, `close_approvals`. |
| `PATCH /{id}` | SOC-side writer | `title`, `description`, `category`, `severity`, `priority` (override; IT callers get 403 `priority_override_not_allowed`). |

The documented priority formula (unit-tested, boundaries pinned in
tests/test_tickets.py; change `app/tickets.py` and this doc together):

```
score = severity_points + asset_criticality_points + confidence_points
severity:      critical 40 | high 30 | medium 20 | low 10 | info 5
asset critic.: critical 30 | high 22 | medium 12 | low 5 | (no asset) 0
confidence:    >= 0.9 +10 | >= 0.7 +5 | else 0 (None = 0)
P1 >= 80 | P2 >= 60 | P3 >= 35 | else P4
```

### The transition table (one map, tested; `TICKET_TRANSITIONS` in app/tickets.py)

```
OPEN          -> TRIAGED | ASSIGNED | ACKNOWLEDGED | INVESTIGATING
TRIAGED       -> ASSIGNED | ACKNOWLEDGED | INVESTIGATING
ASSIGNED      -> TRIAGED | ACKNOWLEDGED | INVESTIGATING
ACKNOWLEDGED  -> ASSIGNED | INVESTIGATING
INVESTIGATING -> TRIAGED | REMEDIATION | VERIFICATION
REMEDIATION   -> INVESTIGATING | VERIFICATION
VERIFICATION  -> RESOLVED | INVESTIGATING | OPEN        (SOC-only)
RESOLVED      -> CLOSED | OPEN                          (SOC-only)
CLOSED        -> OPEN                                   (SOC-only)
```

Role rules (enforced in the router, not the map): IT developers may
move working states only -- anything out of VERIFICATION (resolve,
close, reopen) is the SOC's; an IT attempt is **403
`it_cannot_close`** (a permission failure, not a 409 workflow mistake).
The SOC verifies via `POST /{id}/verify` and closes via `/transition`.
A **CRITICAL (P1)** ticket additionally requires an APPROVED
`ticket_close` approval from the organization's security_manager or
owner before CLOSED (403 `close_approval_required` otherwise). An
invalid move is 409 `invalid_ticket_transition` with
`allowed_next_states` in the detail.

### Actions

| Method & path | Who | Notes |
|---|---|---|
| `POST /{id}/transition` | IT (working states) / SOC (all) | The one state-change door (table above); body `{status, note?}`. Reopening from RESOLVED/CLOSED clears the closure stamps; VERIFICATION stamps nothing, RESOLVED stamps `resolved_at`, CLOSED `closed_at`. |
| `POST /{id}/verify` | SOC-side writer only (IT gets 403) | Body `{result: verified|failed|reopened, notes?, method?}`. verified -> RESOLVED, failed -> INVESTIGATING, reopened -> OPEN; writes a `verifications` row. Only a ticket in VERIFICATION can be verified (409 otherwise). |
| `POST /{id}/close-request` | SOC-side writer only | CRITICAL tickets only (422 `close_approval_not_required` otherwise): creates the PENDING `ticket_close` approval row the close gate needs; one pending request per ticket (409 `close_request_already_pending`). Decided by the org's security_manager/owner via `POST /api/v1/approvals/{id}/decision` (the full approvals UI is P19). |
| `POST /{id}/assign` | SOC-side writer (IT cannot reassign) | `{team_id?, user_id?, reason?}`; targets must be the ticket's organization's team / an it_developer user of that organization (422 `assignee_not_in_scope` otherwise) -- IT developers can only ever be assigned within their own organization. Writes one `ticket_assignments` row per hand-off; moves an OPEN ticket to ASSIGNED. |
| `POST /{id}/auto-assign` | SOC-side writer | Runs the assignment rules (below), then picks the least-loaded member of the matched team. |
| `POST /{id}/comments` | IT (shared only) / SOC (internal or shared) | `{body, is_internal: bool}` (default true = internal SOC-only). IT callers writing internal get 403 `internal_comment_not_allowed`. Internal comments are absent from IT's detail response entirely, and surface on the linked incident's timeline with the same visibility. |
| `GET/POST/PATCH /{id}/tasks[...]` | IT + SOC writers | CRUD for remediation tasks under a ticket: `title` (required), `description`, `done`, `assignee_user_id` (same organization). |
| `POST /{id}/escalate` | SOC-side writer | `{reason (required), escalated_to_user_id?}`; writes an `escalations` row (the same table the SLA worker writes on breach). |

### Assignment rules and SLA

`assignment_rules` (CRUD via `/api/v1/assignment-rules`, owner or
security_manager only) are evaluated in `priority_order` (lower first,
then creation order) on `/auto-assign`: the first rule whose
`match_conditions` (`[{field, op, value}]`; fields `severity`,
`priority`, `category`, `asset_criticality`; ops `eq|in|ne`) match the
ticket wins, its `assign_to_team_id` picks the team, and the person is
the team's active it_developer with the FEWEST OPEN tickets (ties
deterministic by name).

`sla_policies` are per (organization, priority) with default ack/resolve
minutes P1 (15/240), P2 (30/480), P3 (60/1440), P4 (240/4320) --
seeded when an organization is created and backfilled for existing
organizations by migration `a8c1e5f7b9d0`. The API stamps
`ack_due_at`/`resolve_due_at` at creation from the policy for the
ticket's priority (no policy row -> the ticket runs without an SLA
rather than inheriting a wrong one). The worker's `ticket_sla_check`
cron (every minute) marks `sla_at_risk` at >=80% of the running window
elapsed and `sla_breached` when the deadline passes, and writes ONE
`escalations` row per fresh breach (at_risk is a flag, breach is an
event -- docs/DECISIONS.md). The resolve clock KEEPS RUNNING during
VERIFICATION: the SOC is accountable for verification time too (docs/
DECISIONS.md "No SLA pause in VERIFICATION").

### Evidence: `/api/v1/tickets/{id}/evidence` and `/api/v1/incidents/{id}/evidence` (P15)

Files are stored OUTSIDE the web root under
`{EVIDENCE_STORAGE_DIR}/{organization_id}/` (default
`backend/data/evidence/`, configurable in `backend/.env`); the name on
disk is a random uuid -- the client's filename NEVER reaches the
filesystem (traversal filenames are inert by construction) and
survives only as row metadata (`content.filename`). Content type is
decided by sniffing magic bytes (the client's declared type is never
trusted); the SHA-256 of the stored bytes is on the row.

| Method & path | Who | Notes |
|---|---|---|
| `POST /tickets/{id}/evidence` | IT (own org) / SOC writer | JSON metadata path: typed `note`/`command_output` rows without a file. Needs a linked incident (422 `evidence_requires_incident` otherwise -- the table is incident-scoped: NOT NULL FK + ON DELETE RESTRICT). |
| `POST /tickets/{id}/evidence/upload` | IT (own org) / SOC writer | Multipart (`file`, optional `title`, `description`). Allowed: text/log (utf-8, no NULs), screenshot (png/jpg magic), pdf, zip (stored INERT -- never extracted); max `EVIDENCE_MAX_UPLOAD_MB` (default 10). The EvidenceType enum keeps log/file/screenshot; the precise kind rides in `content.kind`. |
| `POST /incidents/{id}/evidence/upload` | SOC-side writer | Same rules; IT uploads through their tickets, not directly to the incident. Writes one `incident_timeline` `evidence` entry. |
| `GET /tickets/{id}/evidence/{eid}/download` | any ticket-visible caller | Authenticated download; cross-org ids are 404 (never a leak). Response is always `Content-Disposition: attachment` (original filename), `X-Content-Type-Options: nosniff`, the sniffed content type. |
| `GET /incidents/{id}/evidence/{eid}/download` | any incident-visible caller (incl. IT's shared window) | Same rules. |

Evidence rows are NEVER deleted through the API -- retirement is a
future, audited flow. Every upload writes one `audit_logs` row
(`ticket.evidence_add` / `incident.evidence_add`).

Evidence error codes: `evidence_requires_incident` (422),
`evidence_too_large` (413), `evidence_unsupported_type` (415),
`evidence_not_found` (404 -- missing file or foreign id).

The ticket detail response also carries `allowed_next_states` -- the
transition map's row for the ticket's status filtered to the CALLER
(IT sees its working-state targets; SOC writers see the full row), so
a UI renders its action buttons straight from this field.

### Auto-creation

An incident auto-creates one remediation ticket when ALL gates pass
(`app/tickets.py::auto_ticket_eligible`, called from the incidents
router when an incident is created/linked to its primary asset):

- `organization_settings.auto_ticket_threshold` (severity) and
  `auto_ticket_min_confidence` (confidence) are BOTH configured --
  either being NULL means the feature is off for that organization;
- `incident.severity >= auto_ticket_threshold` (ranked info=0 ..
  critical=4) and `incident.confidence >= auto_ticket_min_confidence`;
- no OPEN ticket already exists for the same (incident, asset) -- the
  duplicate guard groups NULL assets together.

The auto ticket inherits the incident's severity, asset and confidence,
gets the computed priority, stamps SLA deadlines, and writes a
`ticket_created` incident-timeline entry + a `ticket.auto_create`
audit entry (actor system).

### Tickets error code reference

| Code | Status | Where |
|---|---|---|
| `soc_not_visible` | 403 | list/create for callers with no ticket visibility at all |
| `ticket_not_found` | 404 | invisible or cross-organization ids (existence never leaks) |
| `ticket_write_not_allowed` | 403 | IT developers attempting SOC actions (assign, verify, escalate, close-request); managed-org accounts without SOC write |
| `it_cannot_close` | 403 | IT attempting a transition out of VERIFICATION, or verify -- the role wall, deliberately 403 not 409 |
| `priority_override_not_allowed` | 403 | IT patching priority |
| `invalid_ticket_transition` | 409 | moves outside the table (detail carries `allowed_next_states`); verify on a non-VERIFICATION ticket |
| `close_approval_required` | 403 | closing a P1 ticket without an approved ticket_close approval |
| `close_approval_not_required` | 422 | close-request on a non-P1 ticket |
| `close_request_already_pending` | 409 | second close-request while one is pending |
| `assign_target_required` | 400 | assign with neither team_id nor user_id |
| `team_not_found` / `asset_not_found` / `incident_not_found` | 404 | assignment/creation naming a foreign or unknown row |
| `assignee_not_in_scope` | 422 | assign outside the ticket's organization / to a non-it_developer |
| `organization_id_required` / `organization_not_found` | 400 / 404 | platform-role create without organization_id / invisible id |
| `invalid_status` / `invalid_priority` / `invalid_severity` | 400 | unknown values |
| `approvals_decide_not_allowed` | 403 | deciding an approval without owner/security_manager role |
| `approval_not_found` / `approval_already_decided` | 404 / 409 | decision on an unknown / already-decided approval |Every mutating action writes ONE `ticket_status_history` row (status
moves), ONE `audit_logs` row (`ticket.create|update|transition|verify|
assign|auto_assign|escalate|close_request|priority_override|comment|
evidence_add|task_create|task_update|task_delete`), and, when the
ticket is linked to an incident, one `incident_timeline` entry -- all
in the same transaction.

## Notifications: `/api/v1/notifications` (P16)

In-app + email notifications that cross the platform/organization
boundary. One service (`app/notifications.py::notify`) is the only
sender: other code passes an event key + payload and never builds
messages itself. Routing lives in the service's EVENTS table:

- **SOC of the organization** (base route, by soc mode): managed ->
  the platform SOC analysts ASSIGNED to the org; in-house -> the org's
  own soc_analyst users. Ticket needs-verification, verification
  failed/reopened, SLA events, approvals, high-severity alerts.
- **+ the organization owner** on SLA at-risk/breach, needs-verification,
  verification outcomes (oversight; DECISIONS.md "Owner included").
- **+ the ticket's IT assignee** on assignment, verification failed/reopened.
- **High-severity alerts** (critical AND high) page the org's SOC from
  the worker's alert creation.

Every notification row carries `template_key` (the event key) and the
in-app rows carry `related_type`/`related_id` for deep links. Email
delivery is a worker job (`send_notification_email`, 3 attempts) that
logs instead of sending when SMTP is not configured (dev); enqueue
failures and delivery failures NEVER fail the action that caused the
notification.

| Method & path | Who | Notes |
|---|---|---|
| `GET /` | any authenticated org account | The caller's in-app feed. Unread first, then newest; keyset cursor on (read state, created_at, id); `unread_only`, `limit`; response carries the live `unread_count`. |
| `POST /{id}/read` | the recipient | Marks one read; a foreign id is 404 (never a leak). |
| `POST /read-all` | the recipient | Marks every unread row read. |
| `GET /preferences` | any authenticated org account | Every known event key with the caller's resolved switches -- a missing preference row resolves to all-ON (opt-out defaults; DECISIONS.md). |
| `PUT /preferences` | any authenticated org account | Upserts `{event_key, in_app, email}` rows; setting an event back to all-ON DELETES its row (the default needs no storage). Unknown event key 422. |

Isolation: every query filters on (recipient_type, recipient_id) ==
the caller's account -- notifications are readable only by the account
they were written for, regardless of organization.

## AI triage: `/api/v1/organization/ai-settings` (AI SOC Analyst)

AI triage runs automatically on every new alert (worker job
`ai_triage_alert`, enqueued after the alert commit). Its only
configuration surface is the organization owner's settings endpoint;
every AI artifact is written read-only alongside the alert:
`agent_runs` (status/input_hash/tokens/cost/latency) plus one
`ai_analyses` row per run carrying `severity_suggestion`,
`confidence`, `summary`, `reasoning`, `recommended_actions`,
`evidence_ids` (the event ids the model cited -- validated to be a
subset of what it was shown), `false_positive_likelihood`, and
`source`: **"ai"** when the model produced it, **"rules"** for a
deterministic fallback (AI disabled per org, module off, over a cost
cap, provider unavailable, or unparseable/ungrounded output -- the
reason lands on `agent_runs.error`). Suggestions never mutate alert
state; consuming them in the UI is a later milestone.

| Method & path | Who | Notes |
|---|---|---|
| `GET /ai-settings` | organization owner only | `ai_enabled`, `platform_module_enabled` (the WHY for a blocked enable), resolved `daily_cost_cap_usd`/`monthly_cost_cap_usd` (explicit value, else platform default), the raw `explicit_*` caps (NULL = use default), `platform_defaults`, and live `spent_today_usd`/`spent_this_month_usd` summed from `agent_runs.cost_usd`. |
| `PATCH /ai-settings` | organization owner only | Partial update of `{ai_enabled, ai_daily_cost_cap_usd, ai_monthly_cost_cap_usd}`. Enabling requires the platform admin's `ai_agents` module to be enabled for this organization first (403 `ai_agents_module_disabled` otherwise). A cap of 0 is valid ("spend nothing") and distinct from NULL ("use platform default"); negative values 400 `invalid_cost_cap`. Audited as `ai_settings.update` with before/after. |

Cost gating is service-side, not endpoint-side: before each call the
service sums the org's `agent_runs.cost_usd` for the day and month and
falls back to rules when a cap would be exceeded (caps: org value,
else `AI_DEFAULT_DAILY/MONTHLY_COST_CAP_USD`; NULL never means
unlimited). With no `OPENAI_API_KEY` configured, AI is simply
unavailable and every triage is a marked rules fallback -- no code
path calls the network.

## AI analyses: decisions, incident drafts, metrics (AI triage milestone)

Analyst feedback and the incident agent complete the AI surface. Same
ledger (`agent_runs` + `ai_analyses`); the incident agent (
`soc-incident-drafter`) is DRAFT-ONLY -- it never creates incidents,
tickets or timeline rows from model output. Any auto-created ticket
under an organization's explicit policy goes through the ticket
service with an audit actor of `ai_agent`, and only for low-risk
(severity <= medium, FP-likelihood < 0.3) high-confidence (>= 0.9)
drafts the org's own `auto_ticket_*` thresholds also accept.

Analyst decisions (`POST /ai-analyses/{id}/decision`):

- `accepted` | `edited` (with optional `edits` JSON) | `rejected`
  (with REQUIRED `reason`, 422 `reason_required` otherwise);
- stored on the analysis row (`accepted_by_user_id`, `accepted_at`,
  and the decision block inside `recommended_actions` -- no new
  columns for this milestone);
- who may decide = exactly the alerts router's WRITE matrix (a managed
  org's owner/security_manager stay read-only); anyone else gets the
  same shapes the alerts router returns;
- audited as `ai_analysis.accepted/edited/rejected`.

| Method & path | Who | Notes |
|---|---|---|
| `POST /ai-analyses/{id}/decision` | alerts-write matrix | Body `{decision, reason?, edits?}`. Rejected requires reason. Idempotent on re-post (latest decision wins, audit keeps the history). Cross-org ids are 404 (never a leak). |
| `GET /ai/alerts/{id}/analysis` | soc read matrix | The alert's latest analysis, `{analysis: null}` when not yet triaged. 404 when the caller cannot see the alert's organization. |
| `GET /ai/incidents/{id}/analysis` | soc read matrix | The incident's latest incident-agent draft (same shape; `recommended_actions` carries `title`, `timeline_entries`, `ticket_draft`, `status_suggestion`). |
| `GET /ai/metrics` | soc read matrix | Acceptance rate, average confidence (AI rows), override (edited) rate, and total spend, scoped exactly like the alerts queue; optional `organization_id` filter (invisible org -> 404). |

## Background worker

`app/worker/` (Arq -- docs/DECISIONS.md) consumes the Redis queue
(`settings.redis_url`). The API enqueues through `enqueue_work`, which
never fails a request when Redis is down. The worker's heartbeat cron
(every 30s) upserts the single `worker_status` row (`id=1`:
`last_heartbeat_at`, `worker_name`, `pid`) so liveness is readable from
Postgres alone; worker startup fails fast with a clear error when Redis
is unreachable. The dev launcher starts Redis and a worker terminal
with the rest of the stack and checks both in `dev:doctor`.

P16 adds `send_notification_email` (see "Notifications"): one job per
notification email, 3 attempts, and in dev without SMTP it logs the
message instead of sending.

The worker's jobs: `heartbeat`, `process_events` (event
normalization, then inline detection evaluation AND the P10 alerting
halves -- see "Event ingestion and read API", "Detection rules" and
"Alerts" above), `ticket_sla_check` (every minute: SLA at-risk and
breach marking + breach escalations -- see "Tickets" above),
`ai_triage_alert` (one job per new alert id, enqueued after the alert
commit -- see "AI triage" above; writes agent_runs + ai_analyses
never alert state), `ai_incident_draft` (one job per new
incident, enqueued post-commit -- draft-only, see "AI analyses"
above), and `execute_approved_action_job` (one job per approved approval id,
re-checking expiration and locking the row for exactly-once execution).
Worker startup also seeds the 8 built-in detection rules, the
built-in correlation rule, and the triage agent ("soc-triage")
idempotently (the incident drafter seeds lazily on first run).

## Approvals and Response Actions API (`/api/v1/approvals`, `/api/v1/incidents/{id}/actions`)

All tool executions pass through the policy engine (`authorize_tool_call`). High-risk actions
(`host.isolate`, `account.disable`, `ip.block`, `process.kill`, `file.quarantine`) and low-risk actions
when automation is disabled produce `needs_approval` and create an `Approval` record with a 24-hour expiration.

| Method & Path | Scope | Notes |
|---|---|---|
| `GET /approvals?view=pending\|mine\|history` | `pending`/`history`: owner or security_manager only; `mine`: active org caller | Returns approval records. Expired pending items are returned with computed `status: "expired"`. |
| `GET /approvals/{id}` | owner or security_manager | Returns one approval record by id. |
| `POST /approvals/{id}/approve` | owner or security_manager | Authorizes execution. Requester cannot approve own request (403 `self_approval_not_allowed`). Enqueues `execute_approved_action_job` (falls back inline). |
| `POST /approvals/{id}/reject` | owner or security_manager | Rejects request. `reason` (1-2000 chars) is mandatory (422 if omitted). |
| `POST /incidents/{id}/actions` | SOC writer, security_manager, or owner | Triggers a registered tool against the incident. Returns 200 on `allow`, 202 on `needs_approval` (with `approval_id`), or 403 on `deny`. Accepts `as_ai_agent: bool` to attribute request to an AI recommendation. |

## Consented Endpoint Monitoring & Device Agents API (`/api/v1/devices`, `/api/v1/agent`)

Endpoints stream security telemetry only after deliberate, version-stamped, revocable consent. Ingestion strictly filters out non-consented categories.

| Method & Path | Scope | Notes |
|---|---|---|
| `POST /devices/enrollment-tokens` | owner, security_manager, or it_developer with write access | Generates single-use 30-min token (`sxe_...`) for an active asset. Status starts at `pending_consent`. |
| `GET /devices/enrollment-tokens/{token}/preview` | Public / Token-authenticated | Previews target asset, org name, agreement version, and the 6 consent categories with monitoring vs prohibited disclosures. |
| `POST /devices/enrollment-tokens/{token}/consent` | Public / Token-authenticated | Signs consent agreement. Records version-stamped immutable `ConsentRecord` with IP and categories. Sets status to `active`. |
| `POST /agent/enroll` | Device Agent | Exchanges token for per-device API key (`sxa_...`). Single-use: fails if consent not signed (403 `consent_required`), expired (409 `enrollment_token_expired`), or already used (409 `enrollment_token_used`). |
| `POST /agent/heartbeat` | Device Key | Records heartbeat. Updates `last_heartbeat_at` and `last_seen_at`. |
| `GET /agent/config` | Device Key | Returns current consent categories and agent collection directives. |
| `GET /devices` | Org member with `device_agents` read, or Platform SOC (for assigned orgs) | Returns list of devices with computed status (`connected` $\le 2$m, `stale` $2-10$m, `offline` $> 10$m, `pending_consent`, `revoked`). |
| `GET /devices/summary` | Org member with `device_agents` read, or Platform SOC | Returns aggregated device counts by status. |
| `GET /devices/{id}` | Org member with `device_agents` read, or Platform SOC | Returns device metadata, bound asset details, active consent, and immutable consent history ledger. |
| `POST /devices/{id}/consent` | owner, security_manager, or it_developer with write access | Appends a NEW versioned consent record. Historical records are never modified. |
| `POST /devices/{id}/revoke` | owner, security_manager, or it_developer with write access | Revokes device key and consent record. A mandatory reason is required. Ingestion stops immediately (subsequent events return `device_revoked`). |

## Admin Oversight & Aggregations API (`/api/v1/admin`)

Platform-wide aggregate analytics for `super_admin` with strict tenant-isolation for `platform_soc_analyst`.

| Method & Path | Scope | Notes |
|---|---|---|
| `GET /admin/oversight/overview` | `super_admin` only | Platform rollups: organizations by status & mode, device connection states (connected $\le 2$m, stale $2\text{--}10$m, offline $> 10$m), events per hour for past 24h, AI agent runs, token counts, and cost in USD. Accepts `?range=24h\|7d\|30d`. |
| `GET /admin/oversight/soc` | `super_admin`, `platform_soc_analyst` | Cross-tenant SOC health: per-organization open alerts, open incidents, unacknowledged alert counts and oldest age, MTTA, 24h volume sparkline, top detection rules, and unassigned alerts. When called by `platform_soc_analyst`, scoped strictly to their assigned managed organizations and own workload. |
| `GET /admin/oversight/it` | `super_admin`, `platform_soc_analyst` | Cross-tenant IT health: per-organization open tickets partitioned by priority (P1-P4), SLA at risk and breached counts, oldest open ticket age, workflow pipeline counts by stage, team workloads, and developer workloads. |
| `POST /admin/alerts/{id}/reassign` | `super_admin` or assigned `platform_soc_analyst` | Reassign an alert to another platform SOC analyst assigned to that organization. Requires `{ "analyst_id": UUID, "reason": str }`. Commits to `AlertHistory` with action `reassign` and appends an `AuditLog` entry. Target analyst must be active and assigned to that tenant (`assignee_not_in_scope` 422 otherwise). |
| `POST /admin/incidents/{id}/reassign` | `super_admin` or assigned `platform_soc_analyst` | Reassign an incident to another platform SOC analyst assigned to that organization. Requires `{ "analyst_id": UUID, "reason": str }`. Commits to `IncidentTimeline` with entry_type `reassigned` and appends an `AuditLog` entry. Target analyst must be active and assigned to that tenant (`assignee_not_in_scope` 422 otherwise). |

## Profile, Sessions & 2FA API (`/api/v1/profile` & `/api/v1/auth`)

Account self-service, session tracking, password rotation, and two-factor authentication available to all authenticated roles.

| Method & Path | Scope | Notes |
|---|---|---|
| `GET /api/v1/profile` | Any authenticated account | Returns account profile: `{ id, name, email, role, account_type, organization_id, organization_name, two_factor_enabled, created_at }`. |
| `PUT /api/v1/profile` | Any authenticated account | Updates full name: `{ name: string }`. Audited to `audit_logs` (`profile.update_name`). |
| `POST /api/v1/profile/change-password` | Any authenticated account | Changes password: `{ old_password, new_password, revoke_other_sessions: bool }`. Requires correct old password, min 6 characters. If `revoke_other_sessions` is true, immediately revokes all other active sessions in `sessions` table. Audited (`profile.change_password`). |
| `GET /api/v1/profile/sessions` | Any authenticated account | Lists all active non-expired sessions for the calling account: `{ sessions: [{ id, device, user_agent, ip, last_seen_at, created_at, is_current }] }`. `is_current` matches the token's `sid` claim. |
| `DELETE /api/v1/profile/sessions/{id}` | Any authenticated account | Revokes an active session (`revoked_at = now()`). Audited (`session.revoke`). That session/browser is 401 Unauthorized on its next request. |
| `POST /api/v1/profile/sessions/revoke-all` | Any authenticated account | Revokes all sessions (`keep_current: bool = true`). Audited (`session.revoke_all`). |
| `POST /api/v1/profile/2fa/send-code` | Any authenticated account | Generates and emails a 10-minute 6-digit verification code to the account's registered email. |
| `POST /api/v1/profile/2fa/toggle` | Any authenticated account | Enables or disables 2FA: `{ enable: bool, code: string }`. Verifies 6-digit code. Audited (`profile.2fa_toggle`). |
| `POST /api/v1/auth/login-2fa` | Anonymous (with temp token) | Completes 2FA login: `{ temp_token: string, code: string }`. Exchanges 2FA temp token + 6-digit code for a real access token and session. |

## Command Palette Scoped Search API (`/api/v1/palette`)

Provides keyboard-driven scoped search across alerts, incidents, tickets, and assets within the caller's authorized scope.

| Method & Path | Scope | Notes |
|---|---|---|
| `GET /api/v1/palette/search?q={query}&limit=5` | Any authenticated account | Scoped entity search across `alerts` (title/rule/ID), `incidents` (title/summary/ID), `tickets` (title/ticket_number/ID), and `assets` (name/hostname/IP/ID). For `super_admin`: all organizations. For `platform_soc_analyst`: alerts and incidents in assigned managed orgs. For tenant accounts: strictly scoped to caller's `organization_id`. |


## Reports: `/api/v1/reports` (S2)

Four report types over the pipeline tables -- `incident`, `management`, `sla`, `audit` -- built by `app/reports.py`'s `build_report(db, organization_ids, report_type, start, end)` and persisted as a JSONB snapshot in `reports` (`Report.content`): a saved report shows what the data looked like at generation time, never a replayed query. `GET /reports/summary` builds the same content live, for the same `report_type`, without saving it.

All times are `app.timeutils.utcnow()`/`parse_query_time()` -- never a bare `datetime.now()`. Every endpoint is gated by the `reports` module (`require_module(ModuleKey.reports.value)`, write for `/generate`); scoping is the project's usual shape: an organization's own accounts see only their organization, `platform_soc_analyst` only `soc_visible_organization_ids()`, `super_admin` every organization unless `organization_id` narrows it. `/generate` requires exactly one resolved organization (`400 organization_required` when `super_admin`/a multi-org `platform_soc_analyst` didn't pick one).

**Window**: either `days` (1..366, default 30) or an explicit `date_from`/`date_to` pair (via `timeutils.parse_query_time`); passing both is rejected. `date_from > date_to` or a window spanning more than 366 days is `400 invalid_time_range`. `end` is exclusive for totals (a "last 30 days" report covers exactly 30 whole days) and inclusive for the day-bucket timelines.

**Definitions** (docs/DECISIONS.md has the full reasoning for each):
- **MTTA** = average, over alerts *created* in the window, of (the alert's first `alert_history` row with `action="acknowledge"` → its `created_at`) minus `alerts.created_at`. Alerts never acknowledged are excluded from the average (not counted as zero).
- **MTTR** = average, over incidents *resolved* in the window (`resolved_at` in `[start, end)`), of `resolved_at - opened_at`.
- **SLA compliance %** = (tickets resolved in the window on or before their `resolve_due_at`) / (tickets resolved in the window **that have a `resolve_due_at`**). Tickets resolved with no due date are excluded from both sides of the ratio -- there is nothing to be compliant *with*. `null` when the denominator is 0.
- **Open / pending counts** (open incidents, open tickets, pending approvals) are a snapshot **as of the window's end**: not-yet-closed rows that existed by `end`, regardless of when they were opened -- not restricted to rows opened inside the window.
- **At-risk tickets** (sla report only) are a live snapshot as of **now** (not the window end): open, have a `resolve_due_at`, not yet breached, and due within 24 hours.
- **Incident "category"**: `Incident` has no category column. Category is the `rule_name` of the incident's earliest-linked alert (via `incident_alerts` → `alerts`), the same attack-type vocabulary `top_rules` already uses elsewhere; `null` for an incident with no linked alert (e.g. opened manually with none attached).

**Report-type content**:
- `incident` -- incident counts by status/severity/category, MTTR, top rules (by linked-alert `rule_name`), linked alert count, timeline.
- `management` -- KPIs (alerts, incidents, MTTA, MTTR, open critical incidents), approvals pending (as-of-end) / decided (in-window), AI usage (`agent_runs` started in-window: run count, total `tokens_used`, total `cost_usd`) when the organization has `ai_enabled`, else omitted.
- `sla` -- ticket counts by priority, SLA compliance %, breached list (`ticket_number`, `priority`, how long overdue), at-risk-now list.
- `audit` -- audit-log counts by action and by `actor_type`, and a privileged-actions list: `member.access_update`, `member.role_change`, `organization.access_update`, `organization.modules_update` (access changes); `approval.decided` (approval decisions); `device.revoked` (device revokes); `report.export` (report exports).

**Auditor restriction**: the `auditor` role may only generate/view live summaries of `incident` and `audit` report types -- `management` and `sla` are platform/ops-facing. Enforced server-side (`403 report_type_not_allowed_for_role`), not just hidden in the UI.

**CSV export** (`GET /reports/{id}/csv`): `report_csv()` flattens the snapshot into `section,metric,value` rows. CSV-injection safe: a cell whose text starts with `=`, `+`, `-`, `@`, a tab, or a carriage return gets a leading `'`; embedded commas/quotes/newlines are quoted per RFC 4180. `Content-Type: text/csv`; `Content-Disposition` filename is always the fixed, non-user-controlled pattern `report-<type>-<YYYY-MM-DD>.csv`. Every export writes an audit row `report.export` (`target_type="report"`), and every generation writes `report.generate` -- neither audit row's `details` contains the report's actual content, only `{report_type, days|date_from/date_to}`.

| Method & Path | Scope | Notes |
|---|---|---|
| `GET /api/v1/reports/summary?report_type=&days=&organization_id=` | `reports` module (read) | Live aggregate, not persisted. |
| `GET /api/v1/reports?organization_id=&limit=` | `reports` module (read) | List saved report snapshots (metadata only, no `content`). |
| `POST /api/v1/reports/generate` | `reports` module (write) | Body: `report_type`, `days` or `date_from`/`date_to`, `organization_id?`. Persists a snapshot; audited `report.generate`. |
| `GET /api/v1/reports/{id}` | `reports` module (read) | Full saved snapshot including `content`. |
| `GET /api/v1/reports/{id}/csv` | `reports` module (read) | CSV download of the saved snapshot; audited `report.export`. |


## Audit logs: `/api/v1/audit-logs` (S3)

Read-only, filtered access to the append-only `audit_logs` table (writers
are `app/audit.py` `write_audit_log`/`audit_from_scope`, called from
every other router -- there is no write/edit endpoint here at all).

**Access**: `audit_logs` module. `security_manager` has `read`;
`auditor` has `write`, which for this API means "may call
`/export`" -- there is nothing to actually write. The organization
owner (`organization_admin`) has `write` through the usual
effective-access calculation. `soc_analyst` and `it_developer` have no
`audit_logs` module entry at all -- `403 module_not_available`.
`super_admin` and `platform_soc_analyst` bypass the module check
entirely (same as every other `require_module` gate); `platform_soc_analyst`
is then scoped to `soc_visible_organization_ids()` same as SOC/reports.

**Scoping**: an organization account always sees only its own
organization, regardless of `?organization_id=` (404
`audit_log_scope_not_found` if it names a different org).
`platform_soc_analyst` sees only its assigned, `soc_mode=managed`,
`status=active` organizations. `super_admin` sees every organization
unless `?organization_id=` narrows to one.

**Filters** (both endpoints): `action` (prefix match), `q` (free-text
substring match on `action`), `actor_type`, `actor_id`, `target_type`,
`target_id`, `time_from`/`time_to` (via `app.timeutils.parse_query_time`,
inclusive on both ends).

**Pagination** (`GET /api/v1/audit-logs` only): keyset, ordered
`created_at DESC, id DESC` -- the same opaque base64 `cursor`/`next_cursor`
convention as `GET /api/v1/notifications`. `limit` defaults to 50, max 200.

**Actor resolution**: each row's `actor_name`/`actor_role` are resolved
with one batched query per actor table (never one query per row) --
`admin`/`user` actor rows look up `Admin`/`User` by `actor_id`;
`ai_agent` is always `"AI Agent"`/`"ai_agent"`, `system` is always
`"System"`/`"system"`.

**Redaction**: `details` is never returned raw. Any key whose name
contains (case-insensitively) `password`, `token`, `secret`, `key`,
`code`, `hash`, or `authorization` is replaced with `"[redacted]"`
(recursively, through nested objects/arrays); any string value over
500 characters is truncated with a `"...[truncated]"` suffix. Applied
identically to the JSON response and the CSV export.

**Export** (`GET /api/v1/audit-logs/export`): same filters, CSV, hard
capped at 10,000 rows -- `413 audit_export_too_large` beyond that
rather than a silently-truncated file. Writes its own audit row
(`audit_log.export`, `details.after` holding the filters used and the
row count -- never the exported rows themselves).

| Method & Path | Scope | Notes |
|---|---|---|
| `GET /api/v1/audit-logs` | `audit_logs` module (read) | Filtered, keyset-paginated. Returns `{entries: [...], next_cursor}`. |
| `GET /api/v1/audit-logs/export` | `audit_logs` module (write) | Same filters as CSV; 10,000-row cap; audited `audit_log.export`. |

## Overview stats: `/api/v1/stats/manager-overview` and `/api/v1/stats/auditor-overview` (S4)

Both are the only `GET` endpoints in this API that are module-gated per
*section* rather than per endpoint: neither requires a single module
through `require_module()`. Instead, each depends only on `org_scope`,
computes the caller's full effective modules once (reusing
`app.access.get_effective_access`), and includes a section in the
response if and only if the caller's effective modules cover it.

**A missing module means the section is omitted from the JSON body,
never a 403.** This is deliberate (see `docs/DECISIONS.md` "S4
Overviews"): the whole point of an overview page is that a `security_manager`
without `it_tickets`, or an `auditor` without `incidents`, still gets a
200 with whatever they can see, not an all-or-nothing gate on a page
that is supposed to show several independent things at once. Tested in
`backend/tests/test_stats_overview.py` with `UserRole.it_developer`
(only `assets`/`it_tickets`/`device_agents` by default) proving the
other sections are absent, not erroring.

**Access**: both endpoints require a single-organization account
(an owner/`organization_admin`, or any `users` role) via `org_scope`.
A platform account (`super_admin`/`platform_soc_analyst`, whose
`organization_id` is always `None`) gets `400 organization_required`
-- `get_effective_access()` must never be called for them (see its own
docstring), so this check runs before it. No token is `401` as usual.

**GET /manager-overview** sections:
- `approvals` (module `approvals`): `pending_count` and the 5 oldest
  pending approvals (`id`, `action_type`, `risk_level`,
  `requested_by_type`, `created_at`), oldest first.
- `incidents` (module `incidents`): `open_by_severity` (a map of
  severity to count, excluding `CLOSED_INCIDENT_STATUSES` -- resolved,
  closed, false_positive, duplicate) and `critical_or_high_open_count`
  (the sum of the `critical` and `high` buckets).
- `tickets` (module `it_tickets`): `at_risk_count` and `breached_count`
  (both excluding `CLOSED_TICKET_STATUSES`, reusing the same worker-stamped
  `sla_at_risk`/`sla_breached` booleans the SLA job sets -- never
  recomputed live), and `workload` (open ticket count per assignee, top
  5, descending).
- `ai_usage` (module `ai_agents`, **and** only when the organization's
  `OrganizationSettings.ai_enabled` is true): `spend_this_month_usd`
  (sum of `AgentRun.cost_usd` since the first of the current month) and
  `monthly_cap_usd`. Omitted when AI is enabled at the module level but
  off for the organization -- the module check alone is not enough.

**GET /auditor-overview** sections:
- `audit_activity` (module `audit_logs`): `last_24h` and `last_7d`
  counts, and the 5 most frequent `action` values in the last 7 days
  with their counts.
- `privileged_actions_7d` (module `audit_logs`, same section as
  `audit_activity` -- always present/absent together): the audit rows
  in the last 7 days whose `action` is one of `reports.PRIVILEGED_ACTIONS`
  (access changes, approval decisions, device revokes, report exports),
  newest first, capped at `PRIVILEGED_ACTIONS_OVERVIEW_LIMIT` (50) --
  an overview card, not a substitute for the paginated `/audit-logs`.
- `incidents_by_status` (module `incidents`): a map of every
  `IncidentStatus` value present to its count, organization-wide (not
  windowed -- unlike `audit_activity`, a compliance view of "where do
  things stand" wants the whole lifecycle, not just the last 7 days).
- `asset_count` (module `assets`): count of non-retired assets.

| Method & Path | Scope | Notes |
|---|---|---|
| `GET /api/v1/stats/manager-overview` | `org_scope`; each section independently needs `approvals`/`incidents`/`it_tickets`/`ai_agents` | Never 403s for a missing module -- omits that section. `400 organization_required` for a platform account. |
| `GET /api/v1/stats/auditor-overview` | `org_scope`; each section independently needs `audit_logs`/`incidents`/`assets` | Same omission rule. `400 organization_required` for a platform account. |


## Error code reference (structured-detail endpoints only)

| Code | Status | Where |
|---|---|---|
| `organization_suspended` / `organization_archived` | 403 (401 at login) | `require_active_organization`; `login` (401 only) |
| `super_admin_required` / `platform_admin_required` / `platform_soc_required` / `org_owner_required` | 403 | `app/access.py` role guards |
| `organization_not_found` | 404 | most `/admin/organizations`, `/organization`, `require_module` |
| `invalid_status` / `invalid_soc_mode` / `invalid_status_transition` | 400 / 400 / 409 | `admin_organizations.py` |
| `suspension_reason_required` | 400 | `admin_organizations.py` suspend |
| `unknown_module_key` / `incomplete_module_list` | 400 | `admin_organizations.py` modules PUT, `organization.py` member access PUT |
| `invalid_account_type` / `member_not_found` / `last_owner_protected` | 400 / 404 / 409 | `admin_organizations.py` deactivate-member |
| `soc_analyst_not_found` / `invalid_organization_assignment` | 404 / 400 | `admin_soc.py` |
| `email_already_registered` | 409 | org create, soc invite, member invite, invitation accept |
| `invitation_already_pending` / `invitation_not_found` / `invitation_not_pending` / `invitation_rate_limited` | 409 / 404 / 409 / 429 | `organization.py` invitations, `invitations.py` |
| `soc_analyst_requires_in_house` | 422 | `organization.py` member role patch/invite |
| `member_limit_reached` | 409 | `organization.py` invite |
| `team_not_found` | 404 | `organization.py` teams/members |
| `invalid_role` | 400 | `organization.py` `_validate_role` |
| `module_not_default_for_role` / `module_disabled_by_platform` | 422 | `organization.py` access matrix PUT |
| `module_not_available` | 403 | `require_module` |
| `ai_agents_module_disabled` / `invalid_cost_cap` | 403 / 400 | `organization.py` PATCH ai-settings |
| `organization_settings_missing` | 500 | `organization.py` PATCH ai-settings (data-integrity; row always exists in practice) |
| `approvals_decide_not_allowed` | 403 | `approvals.py`: only owner or security_manager may decide |
| `self_approval_not_allowed` | 403 | `approvals.py`: requester cannot decide own approval |
| `approval_not_found` | 404 | `approvals.py`: unknown approval or cross-tenant attempt |
| `approval_expired` | 409 | `approvals.py`: decision attempted after 24h expiration |
| `approval_already_decided` | 409 | `approvals.py`: approval already decided |
| `enrollment_token_not_found` | 404 | `devices.py`: invalid or unhashed token |
| `enrollment_token_expired` | 409 | `devices.py` / `agent.py`: token expired (> 30 mins) |
| `enrollment_token_used` | 409 | `agent.py`: token already swapped for API key |
| `consent_required` | 403 | `agent.py`: agent tried to enroll before user granted consent |
| `device_revoked` | 403 | `events.py` / `agent.py`: device has been revoked |
| `consent_revoked` | 403 | `events.py`: active consent record has been revoked |
| `device_not_found` | 404 | `devices.py`: device enrollment record not found |
| `device_already_revoked` | 409 | `devices.py`: attempt to revoke an already revoked device |
| `no_active_consent` | 409 | `devices.py`: attempt to update consent on an unconsented or revoked device |
| `reason_required` | 422 | `devices.py`: revocation reason missing or empty |
| `reason_required` | 400 | `admin_oversight.py`: alert/incident reassignment reason missing or empty |
| `assignee_not_in_scope` | 422 | `admin_oversight.py`: platform SOC analyst not assigned to target organization |
| `assignee_not_found` | 404 | `admin_oversight.py`: platform SOC analyst account not found or inactive |
| `alert_not_found` / `incident_not_found` | 404 | `admin_oversight.py`: target alert or incident not found |
| `report_scope_not_found` | 404 | `reports.py`: `organization_id` not visible to the caller |
| `organization_required` | 400 | `reports.py`: `/generate` needs exactly one resolved organization; `stats.py`: `/manager-overview`/`/auditor-overview` need a single-organization account, not a platform-wide one |
| `invalid_report_type` | 400 | `reports.py`: `report_type` not one of incident/management/sla/audit |
| `invalid_time_range` | 400 | `reports.py`: `date_from > date_to`, or a window over 366 days, or an unparseable date |
| `report_type_not_allowed_for_role` | 403 | `reports.py`: `auditor` requested `management` or `sla` |
| `report_not_found` | 404 | `reports.py`: unknown report id or cross-tenant attempt |
| `audit_log_scope_not_found` | 404 | `audit_logs.py`: `organization_id` not visible to the caller |
| `audit_export_too_large` | 413 | `audit_logs.py`: filtered export would exceed 10,000 rows |
| `invalid_cursor` | 400 | `audit_logs.py` / `notifications.py`: malformed pagination cursor |

## AI settings, custom detection rules, assignment rules, SLA policies (S5/P24)

**`GET`/`PATCH /api/v1/organization/ai-settings`** (owner-only, unchanged
gate): now also carries `auto_ticket_threshold` (an `EventSeverity`
value or `null`), `auto_ticket_min_confidence` (0-1 or `null`), and
`low_risk_automation_enabled` (bool, default `false`, fails closed).
Both `auto_ticket_*` columns `null` disables auto-ticketing entirely.
An explicit `null` in the PATCH body clears a nullable field back to
"off"/"use the platform default" (checked via `model_fields_set`, not
`is not None` -- the cost caps' own existing doc comment already
claimed this but the code didn't actually do it before this
milestone). `GET` also returns `last_changed: {actor_name, changed_at}
| null` -- the most recent `ai_settings.update` audit row for this
organization, since the owner is always the actor here.

**`POST`/`PATCH`/`DELETE /api/v1/detection/rules`{,`/{id}`}**:
organization-owned custom rules only -- **owner (organization_admin)
only**, a narrower gate than the existing
`PATCH /rules/{id}/enabled` toggle (owner **or** security_manager).
`rule_type` is `threshold` or `pattern` only (sequence rules stay
built-in-only); `condition` is validated against
`app/detection/definitions.py`'s matching Pydantic model. Limits: 50
custom rules per organization, name 3-150 chars, MITRE id format
`T####` or `T####.###`, `dedup_window_seconds` 60-86400. `rule_type`
is not editable via `PATCH` -- delete and recreate instead. A built-in
rule or another organization's rule 404s on `PATCH`/`DELETE` here,
exactly like a nonexistent id. Every write is audited
(`detection_rule.create`/`.update`/`.delete`) with before/after.

REGEX SAFETY (`app/detection/definitions.py`): a `PatternCondition`
with `op: "regex"` is capped at 200 characters and rejected if it has
a nested quantifier (`has_nested_quantifier`, e.g. `(a+)+`, `(.*)*`).
Independently, `condition_matches()` now caps the actual event value a
regex ever runs against to 2000 characters, for every rule
(built-in or custom) -- the pattern can be trusted once validated, the
attacker-controlled event data it runs against can't be.

**`GET /api/v1/detection/rules`**: each row now also carries
`hits_7d` -- this organization's `rule_hits` count for that rule in
the last 7 days (always 0 for a brand-new rule).

**`POST /api/v1/detection/rules/test-dry-run`**: owner-only (same
`require_custom_rule_write` gate as create/edit/delete -- only the
owner can ever reach the create/edit form this button lives in, so the
backend gate matches). Body: `{rule_type, condition}` (a draft, not
yet created). Evaluates it against the organization's last 500
`security_events` with the existing pure `evaluate()` function and
returns `{events_considered, match_count, matches: [{group_key,
event_count}, ...][:20]}`. Side-effect free: never writes a `RuleHit`,
never creates a `DetectionRule` row, never touches the real
`detection:window:*` state in Redis.

No rule cache exists to invalidate: `app/detection/engine.py`'s
`_enabled_rules()` already queries `detection_rules` fresh on every
batch, so a new or edited custom rule is visible on the very next
event batch with no worker restart.

**`GET /api/v1/assignment-rules/teams`**: owner or security_manager
(same gate as the assignment rules themselves). `{teams: [{id,
name}]}`, this organization only -- added because
`GET /organization/teams` is owner-only and the Assignment rules
page's team picker needs security_manager access too.

**`GET /api/v1/sla-policies`**: owner or security_manager, org-scoped.
`{sla_policies: [{id, priority, acknowledge_minutes, resolve_minutes,
business_hours_only, created_at}], editable: false}`. READ-ONLY -- no
write endpoint exists for `sla_policies` (see `docs/DECISIONS.md` "S5
SLA policies scope"); `editable` is always `false` today so the
frontend has an explicit signal rather than inferring it from the
absence of a PATCH route.

| Method & Path | Scope | Notes |
|---|---|---|
| `GET`/`PATCH /api/v1/organization/ai-settings` | owner-only | Now also auto-ticket gate + low-risk-automation + last_changed |
| `POST /api/v1/detection/rules` | owner-only | Create a custom rule; 400 `custom_rule_limit_reached` past 50/org |
| `PATCH`/`DELETE /api/v1/detection/rules/{id}` | owner-only | Custom rules only; 404 for a built-in or another org's rule |
| `POST /api/v1/detection/rules/test-dry-run` | owner-only | Side-effect free |
| `GET /api/v1/assignment-rules/teams` | owner or security_manager | id/name only |
| `GET /api/v1/sla-policies` | owner or security_manager | Read-only; no PATCH exists |

### New error codes

| Code | Status | Where |
|---|---|---|
| `custom_rule_write_required` | 403 | `detection.py`: non-owner attempted POST/PATCH/DELETE on `/rules` |
| `custom_rule_limit_reached` | 400 | `detection.py`: organization already has 50 custom rules |
| `invalid_confidence` | 400 | `organization.py`: `auto_ticket_min_confidence` or `auto_incident_min_confidence` outside [0, 1] |
| `sla_policies_read_required` | 403 | `sla_policies.py`: caller is neither owner nor security_manager |

## Email analysis and remediation playbooks (S6)

### Email ingestion -- no new event source type

`EventSourceType` has no dedicated `email` value (adding one is an
irreversible Postgres enum change, out of scope for this milestone),
so an inbound email is ingested exactly like any other collector
record, over `source_type: "custom_json"`, with `event_type:
"email.received"` (added to the fixed vocabulary in
`app/event_ingestion.py` -- a plain dict entry, not a schema change)
and the email's own fields under `raw`:

```json
{
  "timestamp": "...", "source_type": "custom_json", "event_type": "email.received",
  "message": "Email received: '<subject>' from <sender> to <recipient>",
  "raw": {
    "sender": "\"Display Name\" <user@domain>", "reply_to": "...", "return_path": "...",
    "recipient": "user@yourorg.com", "subject": "...", "body": "...",
    "headers": {"spf": "pass|fail", "dkim": "pass|fail", "dmarc": "pass|fail"},
    "urls": [{"href": "...", "anchor_text": "..."}],
    "attachments": [{"name": "invoice.pdf.exe"}]
  }
}
```

`app/worker/parsers.py`'s `parse_custom_json` detects
`event_type == "email.received"` and calls
`app.email_analysis.analyze_email()` (score/verdict/severity/signals;
see its own module docstring for the full signal list). The result
sets the STORED event's severity (overriding the usual
`severity_hint`/type-default resolution) and what reaches
`security_events.raw_data` -- a flat, privacy-safe projection that
never includes the email body (see `docs/DECISIONS.md` "S6 email
analysis"). `org_domains` for the spoof/lookalike/mismatch signals is
derived from the `recipient` address itself -- there is no
organization-domain column.

### New built-in detection rules

| Rule | Severity | MITRE | Fires on |
|---|---|---|---|
| Phishing email detected | high | T1566 | `event_type=email.received` AND `raw.analysis_verdict=malicious` |
| Suspicious email with risky attachment | medium | T1566.001 | `event_type=email.received` AND `raw.analysis_signals` contains `attachment_` |

### Remediation playbooks (`app/playbooks.py`)

A deterministic, data-driven registry -- never an AI call -- mapping a
rule name or MITRE technique to an ordered list of response steps
(`order`, `title`, `description`, `owner_role`, `risk`
(`read_only`|`low`|`high`, the same three values as an approval's
`risk_level`), `requires_approval`, `tool` (an existing
`app.ai.tools` name, or `null` for a manual task -- never an invented
tool)). Covers brute force/password spray (T1110), phishing (T1566),
port scan, SQL injection/XSS, audit log cleared, new user created,
service installed, and suspicious download.

- `GET /api/v1/incidents/{id}` returns `recommended_response`: the
  playbook resolved from the incident's linked alerts (oldest first),
  or `[]` if none matched.
- `POST /api/v1/tickets` with an `incident_id`: copies that incident's
  `recommended_response` as `Task` rows on the new ticket
  (`requires_approval` carried over), audited as
  `ticket.tasks_from_playbook`. Standalone tickets are unaffected.
- A high-risk step's "Request approval" goes through the EXISTING
  `POST /api/v1/incidents/{id}/actions` flow (see "Approvals and
  Response Actions API" above) -- there is no new execution path, and
  nothing a playbook step names ever runs without that approval gate.

## Auto-incident rule (S8a)

An alert (detection or correlation) can auto-create -- or auto-fold
into -- an incident with no analyst involved, right after it's
created, in the same worker transaction as the alert itself
(`app.auto_incident.maybe_auto_incident()`, called from
`app.alerting.create_alerts_for_hits()` and `.run_correlations()`).
Fails closed: a missing settings row, or both gate columns `null`,
means the feature does nothing.

**Gate** (`organization_settings.auto_incident_threshold` an
`EventSeverity` or `null`, `auto_incident_min_confidence` 0-1 or
`null`): both `null` disables the feature; `auto_incident_threshold`
set alone requires `alert.severity >= threshold` and skips the
confidence check entirely (unlike the existing auto-ticket pair, this
gate really does treat either column being `null` as "skip that
half" -- see `docs/DECISIONS.md` "S8a Auto-incident rule"). A
dismissed alert, or one already linked to an incident, never passes.

**Link vs create**: an OPEN incident (`NEW`, `TRIAGED`,
`INVESTIGATING`, `CONTAINMENT`, `REMEDIATION`, `VERIFICATION`,
`ESCALATED`, or `REOPENED`) of the same organization, covering the
same `primary_asset_id` OR sharing a linked alert's
`detection_rule_id`, opened within the last 60 minutes, gets the alert
folded in (`IncidentAlert` row + an `entry_type="link_change"`
timeline entry, same type the manual `PATCH .../link` endpoint already
uses, with `metadata.reason = "auto-incident rule"`). Otherwise a new
incident is created through the same shared `_create_incident()`
builder manual creation and `/incidents/from-alerts` already use --
title from the alert, severity from the alert, `created_by_type =
ActorType.system`, audited as `incident.auto_create` (not
`incident.create`) -- so the existing auto-ticket gate in
`_create_incident()` runs unchanged on the new incident, exactly as on
any other incident.

**Idempotent**: `incident_alerts.alert_id` has a unique index (see
migration below) -- reprocessing the same alert never creates a second
incident or a second link, including under concurrent processing
(enforced with a `db.begin_nested()` SAVEPOINT around the write,
catching the race's `IntegrityError` without touching the outer
transaction shared with the alert/hit writes).

**Visibility**: unaffected -- the incident's `organization_id` is set
exactly like any manually-created incident, and
`soc_visible_organization_ids()` keys off that column, not the
creator.

**Notification**: `notify(db, "incident.auto_created", ...)` (new
`EVENTS` entry in `app/notifications.py`) -- same base SOC routing as
`alert.high_severity`.

**Migration** (`migrations/versions/f3a4b5c6d7e8_auto_incident_rule.py`,
hand-written, single head after `f1a2b3c4d5e6`): adds nullable
`organization_settings.auto_incident_threshold` (reuses the
`event_severity` enum, `create_type=False`) and
`auto_incident_min_confidence` (float), plus a unique index
`uq_incident_alerts_alert_id` on `incident_alerts.alert_id`
(tightens the pre-existing manual `/incidents/from-alerts` endpoint
too -- see `docs/DECISIONS.md`). Downgrade drops all three.

**`GET`/`PATCH /api/v1/organization/ai-settings`** (owner-only,
unchanged gate, unchanged endpoint from S5): now also carries
`auto_incident_threshold` (an `EventSeverity` value or `null`) and
`auto_incident_min_confidence` (0-1 or `null`), with the same
clear-to-`null`-via-`model_fields_set` PATCH semantics as the
`auto_ticket_*` pair, and the same `invalid_confidence` 400 if
`auto_incident_min_confidence` is sent outside `[0, 1]`. No new
endpoint -- this prompt reuses the S5 owner settings surface rather
than adding a second one. No UI is built here (comes with S5's own
settings page).

| Method & Path | Scope | Notes |
|---|---|---|
| `GET`/`PATCH /api/v1/organization/ai-settings` | owner-only | Now also `auto_incident_threshold`/`auto_incident_min_confidence` |
