# Verification checklist — audit logs (S3)

Three scenarios to check by hand against a real login as each role,
independent of `backend/tests/test_audit_logs.py`'s automated coverage
of the same rules with hand-seeded data.

## 1. A manager sees the log, read-only

1. Log in as a `security_manager` user and open the org's **Audit**
   page (Manager area).
2. The table loads with real rows (no `DemoDataChip` -- this is live
   data, not a demo placeholder).
3. There is **no "Export CSV" button** anywhere on the page.
4. `GET /api/v1/audit-logs/export` from this account (e.g. via the
   browser devtools network tab, or `curl` with this user's token)
   returns `403 module_not_available` -- confirming the UI's missing
   button is backed by a real server-side gate, not just a hidden
   control.
5. Clicking a row opens the side drawer with the redacted `details` as
   formatted JSON -- no raw password/token/secret/key/code/hash/
   authorization values, and no string over ~500 characters unredacted.

## 2. An auditor filters and exports

1. Log in as an `auditor` user and open **Audit Logs** (Auditor area).
2. Set an action filter (e.g. `member.`) and a date range that you know
   matches a known number of rows on screen.
3. Confirm the on-screen row count (count the table rows, or use
   "Load more" until `next_cursor` is `null` to get the true total).
4. Click **Export CSV** with the same filters still applied.
5. Open the downloaded CSV and count its data rows (excluding the
   header). **It must equal the on-screen count from step 3** -- this
   is the task's own `DONE WHEN` bar.
6. Check the CSV's `details` column for the same redaction as the
   drawer in scenario 1.
7. Confirm a row with `action = audit_log.export` now exists for this
   export, with `details.after` holding the filters used (`action`,
   `time_from`, `time_to`, ...) and a `row_count` -- never the exported
   rows themselves.

## 3. Another organization's account sees none of it

1. Log in as an owner (or any role) of a **different** organization
   than the one used in scenarios 1-2.
2. Open that organization's Audit page. It must show only that
   organization's own rows -- zero of the other organization's
   activity, even though both organizations have real audit history.
3. If you have access to a `super_admin` or `platform_soc_analyst`
   account, confirm that passing `?organization_id=<the other org's id>`
   as the first organization's account returns `404
   audit_log_scope_not_found`, never a silent empty list or a
   cross-tenant row.

## SQL cross-check

For any row you see in the UI, its redacted form should match:

```sql
SELECT id, action, actor_type, actor_id, target_type, target_id, created_at, details
FROM audit_logs
WHERE organization_id = '<org_id>'
ORDER BY created_at DESC, id DESC
LIMIT 50;
```

compared against the API's redaction rule: any `details` key whose
name contains (case-insensitively) `password`, `token`, `secret`,
`key`, `code`, `hash`, or `authorization` should read `"[redacted]"`
in the API/UI even though the raw SQL row above shows the real value;
a string value over 500 characters in the raw row should be truncated
with a trailing `"...[truncated]"` in the API/UI.
