# Verification checklist — P24 configuration UIs (S5)

Six scenarios to check by hand against a real login, independent of
the automated coverage in `backend/tests/test_ai_settings_api.py`,
`test_detection_rules_api.py`, `test_assignment_rules_teams_api.py`,
and `test_sla_policies_api.py`.

## 1. Automation and AI (owner)

1. Log in as the organization owner. Open **Automation and AI**.
2. If the platform admin has not enabled the `ai_agents` module for
   this organization, confirm the banner explaining that appears, and
   that the rest of the page (cost caps, auto-ticket gate) is still
   editable.
3. Turn AI on. Confirm a dialog appears before it actually saves, and
   that cancelling it leaves AI off.
4. Set the daily/monthly cost caps, then clear them back to blank and
   save -- confirm `GET /organization/ai-settings` afterwards shows
   `explicit_daily_cap_usd`/`explicit_monthly_cap_usd` as `null` and
   the resolved `daily_cost_cap_usd`/`monthly_cost_cap_usd` fall back
   to the platform defaults.
5. Set an auto-ticket severity threshold and a minimum confidence,
   save, and confirm the "Last changed by/on" line updates to your own
   name and the current time.
6. Toggle low-risk automation on; confirm the "fails closed" copy is
   visible before you do.

## 2. Custom detection rules: owner can, security_manager can't write

1. Log in as the owner. Open **Detection rules**. Create a threshold
   rule (e.g. `login_failed` x5 in 300s, grouped by user) and a
   pattern rule (e.g. `username contains svc-`). Confirm both appear
   in the table with `Custom` badges and `hits_7d` starting at 0.
2. Edit the pattern rule's severity and confirm the change sticks.
   Delete the threshold rule and confirm it disappears and a repeat
   edit attempt 404s.
3. Log in as a `security_manager` for the same organization. Confirm
   the table and the enable/disable toggle both work, but there is no
   "New custom rule" button and no Edit/Delete controls on custom
   rows.
4. From devtools or `curl`, confirm this security_manager's token gets
   `403 custom_rule_write_required` on a direct
   `POST /api/v1/detection/rules`.

## 3. REGEX SAFETY

1. As the owner, try to create a pattern rule with a regex value of
   `(a+)+` or `(.*)*`. Confirm it's rejected with a validation error
   mentioning a nested quantifier, not a 500 or a hang.
2. Try a 201-character regex. Confirm it's rejected for length.
3. Create a pattern rule with a normal, safe regex (e.g.
   `svc-[a-z]+-\d{2}`) and confirm it saves and the dry-run button
   still responds quickly against real events.

## 4. Dry run is side-effect free

1. Open the create-rule form, fill in a threshold rule, and click
   "Test against recent events" before saving. Confirm it reports a
   match count and events-considered without creating the rule (it's
   not in the table afterwards unless you separately click Create).
2. Confirm via the database (or by checking `hits_7d` stays the same
   on every other rule) that no `rule_hits` row was written by the
   dry run.

## 5. Assignment rules and SLA policies

1. As the owner, open **Assignment rules**. Create a rule (e.g.
   `severity eq critical` -> a specific team), confirm it appears,
   then edit its name and delete it.
2. Log in as `security_manager` for the same organization and confirm
   the same full CRUD works identically (unlike detection rules, this
   gate is symmetric).
3. Open **SLA policies** as either role. Confirm the four seeded rows
   (P1-P4) show their acknowledge/resolve targets, there is no edit
   control anywhere on the page, and a `PATCH`/`POST` to
   `/api/v1/sla-policies` returns `405`.

## 6. Isolation

1. Create a custom detection rule, an assignment rule, and check SLA
   policies as the owner of Organization A. Log in as the owner of a
   different Organization B and confirm: A's custom rule is not in
   B's `GET /detection/rules` list and 404s on direct access by id;
   A's assignment rule is not in B's list; B's SLA policies table
   shows only B's own 4 rows, never A's.

## Known gaps carried into this checklist

- The full backend pytest suite (including every new test file above)
  was written this milestone but not run end-to-end by the agent in
  this environment -- see `docs/testing.md` and the S1 status notes in
  the project's own tracking docs for why (no network path from this
  sandbox to the real Postgres/Redis). Treat the new test files as
  `py_compile`-verified and manually matched against the real
  model/access code, not as pytest-run-green, until run once in the
  real dev environment.
- `oxlint`/`npx vite build` could not be verified in this environment
  either (the same pre-existing, unrelated npm native-binding issue
  noted in the S3/S4 completion doc) -- `npx tsc -b` was run after
  every change in this milestone and passes cleanly.
- The Detection rules dry-run endpoint evaluates once over the full
  span of the fetched events rather than re-running the real worker's
  incremental per-batch sliding-window logic -- an intentional
  simplification for a preview button, not a claim that it reproduces
  the exact alert the worker would eventually raise.
