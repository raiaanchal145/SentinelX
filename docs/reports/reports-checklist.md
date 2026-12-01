# Verification checklist — reports module

Six numbers per report type that you can check against the real database
directly, independent of the app. Generate a report in the UI (or via
`POST /api/v1/reports/generate`), then:

- `<org_id>` is that report's `organization_id`.
- `<start>` / `<end>` are that report's `period.start` / `period.end`
  (from the saved report's `content`, or `GET /api/v1/reports/{id}`).
- Run each query in `psql` against your dev/test database and compare
  the result to the matching field in the report's JSON content.

All boundaries are `>=` / `<` — `end` is exclusive, matching
`docs/API_CONTRACT.md` "Reports". Automated coverage of the same
formulas, with hand-computed literals, is
`backend/tests/test_reports.py`; this is the human, read-the-real-rows
pass over the same numbers.

## Incident report

| # | Field in the report | SQL |
|---|---|---|
| 1 | `total` | `SELECT count(*) FROM incidents WHERE organization_id = '<org_id>' AND opened_at >= '<start>' AND opened_at < '<end>';` |
| 2 | `open` | `SELECT count(*) FROM incidents WHERE organization_id = '<org_id>' AND opened_at < '<end>' AND status NOT IN ('RESOLVED','CLOSED','FALSE_POSITIVE','DUPLICATE');` |
| 3 | `resolved` | `SELECT count(*) FROM incidents WHERE organization_id = '<org_id>' AND resolved_at IS NOT NULL AND resolved_at >= '<start>' AND resolved_at < '<end>';` |
| 4 | `mttr_seconds` | `SELECT round(avg(extract(epoch FROM resolved_at - opened_at))) FROM incidents WHERE organization_id = '<org_id>' AND resolved_at IS NOT NULL AND resolved_at >= '<start>' AND resolved_at < '<end>';` |
| 5 | `by_severity.critical` | `SELECT count(*) FROM incidents WHERE organization_id = '<org_id>' AND opened_at >= '<start>' AND opened_at < '<end>' AND severity = 'critical';` |
| 6 | `linked_alert_count` | `SELECT count(DISTINCT ia.alert_id) FROM incident_alerts ia JOIN incidents i ON i.id = ia.incident_id WHERE i.organization_id = '<org_id>' AND i.opened_at >= '<start>' AND i.opened_at < '<end>';` |

## Management report

| # | Field in the report | SQL |
|---|---|---|
| 1 | `kpis.alerts` | `SELECT count(*) FROM alerts WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>';` |
| 2 | `kpis.incidents` | `SELECT count(*) FROM incidents WHERE organization_id = '<org_id>' AND opened_at >= '<start>' AND opened_at < '<end>';` |
| 3 | `kpis.mtta_seconds` | `SELECT round(avg(extract(epoch FROM ack.acked_at - a.created_at))) FROM alerts a JOIN (SELECT alert_id, min(created_at) AS acked_at FROM alert_history WHERE action = 'acknowledge' GROUP BY alert_id) ack ON ack.alert_id = a.id WHERE a.organization_id = '<org_id>' AND a.created_at >= '<start>' AND a.created_at < '<end>';` |
| 4 | `kpis.mttr_seconds` | Same query as incident report #4 above, for this organization/window. |
| 5 | `kpis.open_critical_incidents` | `SELECT count(*) FROM incidents WHERE organization_id = '<org_id>' AND opened_at < '<end>' AND severity = 'critical' AND status NOT IN ('RESOLVED','CLOSED','FALSE_POSITIVE','DUPLICATE');` |
| 6 | `approvals.pending` | `SELECT count(*) FROM approvals WHERE organization_id = '<org_id>' AND status = 'pending' AND created_at < '<end>';` |

`ai_usage` is omitted from the report entirely when this is a
single-organization window and `organization_settings.ai_enabled` is
false for `<org_id>` — check that first with
`SELECT ai_enabled FROM organization_settings WHERE organization_id = '<org_id>';`
before expecting the section to be there at all.

## SLA report

| # | Field in the report | SQL |
|---|---|---|
| 1 | `total` | `SELECT count(*) FROM tickets WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>';` |
| 2 | `sla.met` | `SELECT count(*) FROM tickets WHERE organization_id = '<org_id>' AND resolved_at IS NOT NULL AND resolved_at >= '<start>' AND resolved_at < '<end>' AND resolve_due_at IS NOT NULL AND resolved_at <= resolve_due_at;` |
| 3 | `sla.resolved_with_due_date` | `SELECT count(*) FROM tickets WHERE organization_id = '<org_id>' AND resolved_at IS NOT NULL AND resolved_at >= '<start>' AND resolved_at < '<end>' AND resolve_due_at IS NOT NULL;` |
| 4 | `breached_count` | `SELECT count(*) FROM tickets WHERE organization_id = '<org_id>' AND created_at < '<end>' AND resolve_due_at IS NOT NULL AND resolve_due_at < '<end>' AND (resolved_at IS NULL OR resolved_at > resolve_due_at);` |
| 5 | `at_risk` (length of the array) | `SELECT count(*) FROM tickets WHERE organization_id = '<org_id>' AND status NOT IN ('RESOLVED','CLOSED') AND resolve_due_at IS NOT NULL AND resolve_due_at >= now() AND resolve_due_at <= now() + interval '24 hours';` — **live**, run it right when you check the report, not against `<start>`/`<end>` (see docs/DECISIONS.md "S2 Reports"). |
| 6 | `by_priority.<p>` for one priority you pick | `SELECT count(*) FROM tickets WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>' AND priority = '<p>';` (swap `<p>` for one of the priority values shown in `by_priority`) |

`sla.compliance_pct` is `round(100.0 * met / resolved_with_due_date, 1)`
(`null` if `resolved_with_due_date` is 0) — derive it from #2 and #3
rather than a separate query.

## Audit report

| # | Field in the report | SQL |
|---|---|---|
| 1 | `total` | `SELECT count(*) FROM audit_logs WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>';` |
| 2 | `by_actor_type.admin` | `SELECT count(*) FROM audit_logs WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>' AND actor_type = 'admin';` |
| 3 | `by_actor_type.user` | `SELECT count(*) FROM audit_logs WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>' AND actor_type = 'user';` |
| 4 | `privileged_actions` (length of the array) | `SELECT count(*) FROM audit_logs WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>' AND action IN ('member.access_update','member.role_change','organization.access_update','organization.modules_update','approval.decided','device.revoked','report.export');` |
| 5 | Count of `report.export` rows specifically | `SELECT count(*) FROM audit_logs WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>' AND action = 'report.export';` |
| 6 | Number of distinct keys in `by_action` | `SELECT count(DISTINCT action) FROM audit_logs WHERE organization_id = '<org_id>' AND created_at >= '<start>' AND created_at < '<end>';` |

`privileged_actions` (#4) is capped at the 100 most recent rows in the
report itself (`limit=100` in `_privileged_actions()`); the SQL above
has no such cap, so if your window has more than 100 privileged rows
the report's list will be shorter than this count — compare against
`min(this count, 100)` instead.
