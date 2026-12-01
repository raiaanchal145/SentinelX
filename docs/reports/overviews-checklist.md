# Verification checklist — overviews & auditor incidents (S4)

Four scenarios to check by hand against a real login as each role,
independent of `backend/tests/test_stats_overview.py` and
`test_incidents.py`'s automated coverage with hand-seeded data.

## 1. Manager overview numbers match the database

1. Log in as a `security_manager` user for an organization with some
   pending approvals, open incidents, and open tickets (some flagged
   `sla_at_risk`/`sla_breached`).
2. Open **Overview** (Manager area). Confirm each KPI card's number:
   - "Pending approvals" equals `SELECT count(*) FROM approvals WHERE organization_id = '<org_id>' AND status = 'pending'`.
   - "Critical/high open incidents" equals
     `SELECT count(*) FROM incidents WHERE organization_id = '<org_id>' AND status NOT IN ('RESOLVED','CLOSED','FALSE_POSITIVE','DUPLICATE') AND severity IN ('critical','high')`.
   - "Tickets at risk" / "Tickets breached" equal the same query against
     `tickets` filtering on `sla_at_risk`/`sla_breached` and excluding
     `status IN ('RESOLVED','CLOSED')`.
3. Click each KPI card and confirm it lands on the real list page
   (Approvals, Incidents, or Tickets) -- never a dead link or a 404.
4. If the organization has AI enabled, confirm "AI spend this month"
   matches `SELECT coalesce(sum(cost_usd),0) FROM agent_runs WHERE organization_id = '<org_id>' AND started_at >= date_trunc('month', now())`.
   If AI is disabled for the organization, confirm the AI card is
   **absent** entirely (not zero, not greyed out -- gone).

## 2. Auditor overview numbers match the database

1. Log in as an `auditor` user for the same (or another) organization.
2. Confirm "Audit entries (24h)" / "(7d)" against
   `SELECT count(*) FROM audit_logs WHERE organization_id = '<org_id>' AND created_at >= now() - interval '1 day'` (and `'7 days'`).
3. Confirm "Top actions (7 days)" lists the 5 most frequent `action`
   values in that window, most frequent first.
4. Confirm "Privileged actions (7 days)" only ever shows one of:
   `member.access_update`, `member.role_change`,
   `organization.access_update`, `organization.modules_update`,
   `approval.decided`, `device.revoked`, `report.export` -- never any
   other action string, even a frequent one.
5. Confirm "Assets" matches
   `SELECT count(*) FROM assets WHERE organization_id = '<org_id>' AND status != 'retired'`.
6. Confirm "Incidents by status" sums to the organization's total
   incident count (this one is NOT windowed to 7 days -- it's the
   whole lifecycle).

## 3. A role missing a module sees that section omitted, never an error

1. Log in as an `it_developer` user (has `assets`/`it_tickets`/
   `device_agents` only, by default).
2. This role has no nav entry for Overview, so open
   `/manager-overview`'s or `/auditor-overview`'s underlying API
   directly (browser devtools network tab, or a signed-in `curl`) --
   or temporarily grant this role a route to confirm the API contract
   even though the UI doesn't expose it to them:
   - `GET /api/v1/stats/manager-overview` returns `200` with only a
     `tickets` key -- no `approvals`, `incidents`, or `ai_usage` keys
     at all (not empty objects -- the keys are absent).
   - `GET /api/v1/stats/auditor-overview` returns `200` with only an
     `asset_count` key -- no `audit_activity`, `privileged_actions_7d`,
     or `incidents_by_status` keys.
3. Neither call should ever return `403` for this reason -- a 403 here
   would be a regression of the omit-don't-403 design (see
   `docs/DECISIONS.md` "S4 Overviews").

## 4. Auditor incidents: read-only, no carve-out, cross-org isolated

1. Log in as an `auditor` user. Open **Incidents** (Auditor area) --
   it must load the organization's real incidents (no `DemoDataChip`),
   same read-only table as the Manager incidents page.
2. Open an incident's detail page. Confirm there is **no** action that
   changes anything: no status-transition control, no comment box, no
   assign control. (`security_manager` gets exactly one exception --
   it may request an `ESCALATED` transition -- the auditor gets none.)
3. From the browser devtools network tab or `curl`, confirm a direct
   `PATCH /api/v1/incidents/{id}` and `POST /api/v1/incidents/{id}/transition`
   and `POST /api/v1/incidents/{id}/comments` with this auditor's token
   all return `403 incident_write_not_allowed`.
4. Log in as any role from a **different** organization and confirm
   that organization's incident id is `404` for this auditor, and vice
   versa -- no cross-tenant leakage.

## SQL cross-check template

```sql
-- Manager overview
SELECT count(*) FROM approvals WHERE organization_id = '<org_id>' AND status = 'pending';
SELECT severity, count(*) FROM incidents
  WHERE organization_id = '<org_id>' AND status NOT IN ('RESOLVED','CLOSED','FALSE_POSITIVE','DUPLICATE')
  GROUP BY severity;
SELECT count(*) FILTER (WHERE sla_at_risk) AS at_risk, count(*) FILTER (WHERE sla_breached) AS breached
  FROM tickets WHERE organization_id = '<org_id>' AND status NOT IN ('RESOLVED','CLOSED');

-- Auditor overview
SELECT count(*) FROM audit_logs WHERE organization_id = '<org_id>' AND created_at >= now() - interval '1 day';
SELECT action, count(*) FROM audit_logs
  WHERE organization_id = '<org_id>' AND created_at >= now() - interval '7 days'
  GROUP BY action ORDER BY count(*) DESC LIMIT 5;
SELECT status, count(*) FROM incidents WHERE organization_id = '<org_id>' GROUP BY status;
SELECT count(*) FROM assets WHERE organization_id = '<org_id>' AND status != 'retired';
```

## Known gap carried into this checklist

The full backend pytest suite was not re-verified green this milestone
-- a prior session hit a reproducible Postgres connectivity error
(`InvalidAuthorizationSpecificationError`, `pg_hba.conf`) affecting
most of the suite across every test file, independent of any code
change, and the team moved on per that session's own decision. Treat
`test_stats_overview.py` and the new `test_incidents.py` functions as
`py_compile`-verified and manually matched against the real model/
access code, not as pytest-run-green, until that infrastructure issue
is resolved and the suite is run.
