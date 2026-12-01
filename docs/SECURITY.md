# SentinelX Security Design

This document describes the security model actually implemented in this
codebase as of S9 (security hardening pass). Every claim below is backed
by code referenced in parentheses; anything not yet built is called out
explicitly in "Known limitations" rather than implied.

## 1. Assets and actors

**Assets**: tenant organizations and their security event data (events,
alerts, incidents, tickets), uploaded evidence files, audit logs, account
credentials and sessions, AI provider API keys and spend, and endpoint
device enrollment/consent records.

**Actors**:
- `super_admin` -- platform operator, not scoped to a single organization.
- `platform_soc_analyst` -- platform-employed analyst, scoped to
  `soc_visible_organization_ids` (the set of managed-mode organizations
  assigned to them), never full platform access (`app/access.py`).
- `organization_admin` ("owner") -- the organization's own administrator.
- `security_manager`, `soc_analyst`, `it_developer`, `auditor` --
  organization-scoped roles with different default module access
  (`UserRole`, `ROLE_DEFAULT_MODULES` in `app/access.py`).
- An enrolled endpoint agent (Windows device) -- authenticates with a
  device-specific API key, never a user session, and can only submit
  events in consented categories (`app/consent.py`, `app/routers/devices.py`).
- The AI provider -- an external, OpenAI-compatible HTTP API consulted
  only through `app/ai/client.py`.

## 2. Trust boundaries

```
Browser (React SPA)
   | HTTPS, bearer JWT
   v
FastAPI API  <----->  Postgres 16 (async SQLAlchemy, org-scoped queries)
   |   \
   |    \--- Redis (arq job queue: ingestion, detection, AI jobs)
   |
   |--- arq Worker  --- Postgres, Redis
   |                 \-- AI provider (httpx, configured base_url only)
   |
   |--- SMTP (invite/verification/2FA/reset emails; console fallback in dev)
   |
Endpoint agent (enrolled device) -- device API key, consent-gated ingestion
```

The browser and any endpoint agent are untrusted. The API is the single
enforcement point for authentication, authorization and tenant isolation;
the worker trusts data already past ingestion, and in turn is the only
thing in the stack permitted to call out to the external AI provider.

## 3. Authentication and session model

- Passwords are hashed with bcrypt (`passlib.CryptContext`, `app/security.py`).
- Access tokens are JWTs with a pinned algorithm (`ALGORITHM = "HS256"`,
  `app/security.py`) -- never attacker-controlled (`jwt.decode(...,
  algorithms=[ALGORITHM])`) -- and always carry an `exp` claim set from
  `settings.access_token_expire_minutes`.
- Every login-issued token also carries a `sid` claim tied to a `Session`
  database row (account type/id, token hash, IP, user agent, expiry,
  `revoked_at`, `last_seen_at`). `get_current_account` (`app/scope.py`)
  re-validates that row on **every** request -- not just at login -- so a
  deactivated account or a revoked/expired session stops working on its
  very next call, even with a syntactically valid, unexpired JWT.
- Optional per-account 2FA: a 6-digit emailed code, 10-minute TTL, capped
  at 5 guesses before the code is invalidated and a fresh login is
  required (`app/routers/auth.py::login_2fa`).
- Account lockout: 3 failed login attempts flips the account to
  unverified and forces re-verification via a fresh emailed code.
- A per-IP failure cap on `/login` (10 failures / 15 minutes) catches an
  attacker spreading single guesses across many different accounts from
  one source, which the per-account lockout alone cannot see.
- Password reset: a 10-minute emailed code, now capped at 5 guesses
  before invalidation, single-use (cleared on success), and the
  `/forgot-password` endpoint itself is throttled per email and per IP so
  it cannot be used to spam a mailbox or hammer the mail path.
- Invitations: a 256-bit random token (`secrets.token_urlsafe(32)`),
  stored only as its SHA-256 hash, single-use (status transitions block
  reuse) and expiring. Accepting an invitation now goes through the same
  session-tracked login path as every other sign-in, so the very first
  session on a newly created account is revocable like any other,
  and the accept endpoint itself carries a light per-IP throttle.
- Every anonymous code-guessing or account-enumeration surface
  (verify-email, resend-verification, forgot-password, login, 2FA,
  reset-password) answers with the same generic message or status on
  every failure shape, so it cannot be used to enumerate which emails
  have accounts.

## 4. Authorization layers

Four layers, each narrower than the last, enforced in this order:

1. **Platform level** -- `super_admin` and `platform_soc_analyst` are
   recognized before any module check; the latter is still restricted to
   its assigned organizations via `soc_visible_organization_ids`.
2. **Role defaults** -- `ROLE_DEFAULT_MODULES` gives each organization
   role a default `{module: read|write}` map.
3. **Organization and per-user overrides** -- `OrganizationRoleAccess` and
   `UserAccessOverride` can only *narrow* what a role default grants,
   never widen it (`app/access.py::get_effective_access`).
4. **SOC-mode gating** -- in a managed-mode organization, certain modules
   (e.g. `soc`, `incidents`) drop to read-only for the organization's own
   accounts, since the platform's own analysts own write access instead.

`require_module(key, write)` is the per-route dependency that enforces
this; some routes layer a stricter, feature-specific gate on top where
the module grant alone is too coarse. One concrete example:
`tickets.py::_require_ticket_soc_write` restricts ticket *creation* to
`super_admin`, an assigned `platform_soc_analyst`, or an in-house
organization's own `soc_analyst` -- an owner or security manager keeps
read/oversight access to the `it_tickets` module but is deliberately
never allowed to write a ticket, by design, not by omission.

## 5. Tenant isolation, and how it is tested

Every org-owned query is filtered through `Scope.organization_id`
(`app/scope.py`); a request for another organization's resource returns
404, not 403, so it never confirms the resource even exists.

This is no longer just a code-review claim. `backend/tests/test_route_matrix.py`
is **generated from the live FastAPI route table** at test time
(`app.route_audit.list_routes`), so a new route that isn't classified
fails the suite rather than silently passing unaudited. It asserts,
for the whole route table as it exists right now:
- every route not on a small, explicitly audited public allowlist
  returns 401 without a token;
- for every (role or admin level, module) combination, a module-guarded
  route's 403/200 behavior matches `get_effective_access()` itself (the
  real authorization oracle, not a re-implementation of it);
- for every registered resource type with a seeded fixture, organization
  B's token gets 404 against organization A's resource id; routes
  without a fixture are printed as "NOT COVERED" in the test output
  rather than silently passing.

## 6. Secrets handling

- `app/config.py` refuses to start when `ENV` is not `"dev"` and
  `SECRET_KEY` is empty, the hardcoded development default, or shorter
  than 32 characters -- and separately refuses to start when `ENV` is
  `"prod"` and `FRONTEND_URL` is a plain `http://` URL (emailed
  invite/reset links must never carry their tokens over plain HTTP
  outside local development).
- `backend/.env.example` enumerates every setting in `Settings` with
  placeholder values only; `.env` itself is gitignored and was never
  committed.
- When SMTP credentials aren't configured, invite/verification/2FA/reset
  codes are printed to the server's own console instead of raising --
  a deliberate local-development fallback, never a logged password, and
  the codes themselves stay short-lived and single/attempt-capped.
- No log line or exception handler in the authentication or email paths
  echoes a password, token, API key, or SMTP credential.

## 7. Data handling

- **Events/alerts/incidents** carry structured data from ingestion, org-scoped
  throughout.
- **Evidence files** are stored under a random, server-generated name
  (never the client's filename), server-side type-sniffed (content is
  inspected, not trusted from the declared type or extension),
  size-capped (`evidence_max_upload_mb`), and served back with
  `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.
  Path-traversal-shaped filenames are rejected outright. All of this is
  covered by `backend/tests/test_evidence.py`.
- **Email analysis** (`app/email_analysis.py`) never stores the email
  body: only sender/recipient domains, a truncated subject, extracted URL
  hosts, attachment names and hashes, and the deterministic analysis
  verdict are persisted.
- **Endpoint device consent** (`app/consent.py`) is category-based and
  versioned (`CONSENT_TEXT_VERSION`): each category states in writing
  what is monitored and what is explicitly prohibited (for example,
  authentication events never include keystrokes, passwords, clipboard
  contents or biometric data). An event whose type falls outside the
  device's active, accepted consent categories is discarded at
  ingestion, not merely hidden later. Revoking a device or its consent
  halts ingestion immediately, and consent history is append-only --
  changing consent writes a new record rather than mutating the old one.
- **Request body size** is capped at ~1 MiB on every route except the
  two kinds that already enforce their own, purpose-built limit: event
  ingestion (batch-size aware) and evidence upload (file-size aware).

## 8. AI safety

- The only outbound HTTP client to a third party anywhere in the backend
  is `app/ai/client.py`'s `OpenAICompatProvider`, and its `base_url` is
  always `settings.openai_base_url` -- an operator-configured value, never
  derived from event data, request bodies, or any other user-supplied
  input. There is no server-side fetch of a user-supplied URL anywhere
  in this codebase.
- AI tool calls are risk-tiered (`app/ai/policy.py`): read-only tools run
  freely; low-risk tools run only when the organization has explicitly
  turned on `low_risk_automation_enabled` (off by default -- fails
  closed); high-risk tools always require a human to approve the
  specific action through the existing approvals flow
  (`app/routers/approvals.py`) before anything executes.
- Per-organization daily and monthly AI cost caps are enforced
  (`ai_default_daily_cost_cap_usd` / `ai_default_monthly_cost_cap_usd`,
  overridable per organization); AI is off by default per organization
  and requires both the `ai_agents` module and an explicit
  `organization_settings.ai_enabled`.
- Any device-agent tool action (for example, isolating a host) runs
  against a `MockDeviceAgentAdapter` (`app/ai/device_agent.py`) that
  simulates the action and performs no real side effect -- there is no
  live device-control integration yet (see "Known limitations").

## 9. Audit trail

- `AuditLog` is append-only (`write_audit_log` / `audit_from_scope`,
  `app/audit.py`): organization, actor type/id, action, target, IP, user
  agent, a JSON `details` blob, and timestamp.
- Audit records are redacted before they ever leave the API
  (`app/routers/audit_logs.py::_redact_details`): any key whose name
  contains password, token, secret, key, code, hash or authorization is
  replaced with `"[redacted]"`, recursively through nested
  objects/arrays, both in the list/detail endpoints and the CSV export.

## 10. Known limitations and out of scope

Stated honestly rather than implied away:

- The per-IP/per-account throttles added in this hardening pass (login,
  2FA, password reset, forgot-password, invite-accept) are in-memory and
  per-process by design -- they reset on a restart and are not shared
  across multiple API processes or instances. Acceptable at this
  project's current single-process scale; a multi-instance deployment
  would need a shared store (e.g. Redis) for these counters instead.
- Device-agent remediation tools execute against a mock adapter only;
  there is no live integration that actually isolates a host, kills a
  process, or blocks an IP on a real endpoint.
- Evidence files are stored on local disk under the API's own
  filesystem, not in a dedicated, versioned object store.
- No dependency vulnerability scan (`npm audit`, `pip`-side advisory
  check) or third-party penetration test has been run against this
  codebase as part of this hardening pass.
- There is no network-level protection (WAF, DDoS mitigation, IP
  reputation) -- that is expected to come from whatever reverse
  proxy/hosting layer this is eventually deployed behind, not from the
  application itself.
- Hardening headers that only make sense in production (HSTS) are
  deliberately gated to `ENV=prod` only, so local development against
  `http://localhost` is never broken by them.
- JWT session secrets are a single shared `SECRET_KEY` with no key
  rotation mechanism.
