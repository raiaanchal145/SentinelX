# Verification checklist — email analysis & remediation playbooks (S6)

Covers `backend/tests/` (none new this milestone -- S6 touches
`app.email_analysis`/`app.playbooks`, both exercised by the root QA
suite below) and the root QA suite's `tests/test_mail.py` (MAIL-01..04)
and `tests/test_remedy.py` (REM-01..05). This checklist is the hand
verification of the DONE WHEN criterion and the two integration
points (ticket task copy, incident detail panel) that unit tests
don't reach end to end through the UI.

## Demo script: phishing email + brute force, end to end

Run from the repo root with the backend and worker running and a
`demo` organization set up (same precondition every other milestone's
demo script assumes).

1. **Send the phishing emails.**
   ```
   python simulate.py --attack phishing_email --count 20 --org demo
   ```
   Wait for the worker to process the batch (a few seconds), then open
   **Detection rules** (owner or security_manager) and confirm
   **Phishing email detected** and **Suspicious email with risky
   attachment** both show a non-zero `hits_7d`.
2. **Confirm the alert.** Open **Alerts** (SOC/manager queue) and
   confirm at least one alert titled from "Phishing email detected",
   `severity: high`, `rule_name: "Phishing email detected"`. Open it
   and confirm the underlying event's `raw_data` (events detail, or a
   signed-in `curl` to the events read API) shows `sender_domain`,
   `analysis_verdict: "malicious"`, `analysis_signals`, etc. -- and
   **no `body` field anywhere** in that JSON.
3. **Create or find the incident.** If auto-incident isn't enabled for
   `demo`, create one from that alert (**Alerts** → select → "Create
   incident"). Open the incident's detail page.
4. **Recommended response.** Open the **Recommended response** tab.
   Confirm it shows the phishing playbook's five steps in order
   (Add incident context → Warn the recipient → Quarantine any
   downloaded attachment → Block the phishing domain/IP → Reset
   password), each with a risk badge, and that the two high-risk steps
   ("Quarantine any downloaded attachment", "Block the phishing
   domain/IP at the perimeter") have an enabled **Request approval**
   button while the low-risk/manual steps' button is disabled.
5. **Request approval.** Click **Request approval** on "Block the
   phishing domain/IP at the perimeter", fill in an IP and a reason,
   submit. Confirm the toast says the action is gated pending Security
   Manager approval, and that **Manager → Approvals** now lists it
   (risk `high`, action `ip.block`).
6. **Create a ticket and confirm the task copy.** Open the **Ticket**
   tab and create a remediation ticket from this incident. Open the
   new ticket's **Tasks** and confirm all five playbook steps appear
   as Task rows (titles matching the Recommended response panel,
   `requires_approval` set on the two high-risk ones). Confirm the
   ticket's audit trail (or `audit_logs` directly) has a
   `ticket.tasks_from_playbook` row with `count: 5`.
7. **Run the brute-force attack for contrast.**
   ```
   python simulate.py --attack brute_force --count 50 --org demo
   ```
   Open the resulting incident (or alert → create incident) and
   confirm its **Recommended response** tab shows the *brute_force*
   playbook (Notify the account owner → Disable the targeted account →
   Block the source IP → Force a password reset → Review for lateral
   movement) -- a DIFFERENT playbook from the phishing one, proving
   the scenario resolution is keyed off the actual rule/MITRE
   technique, not hardcoded to one incident.

## 1. Email privacy: the body never reaches the database

1. After step 2 above, run (against the demo/test database):
   ```sql
   SELECT raw_data FROM security_events WHERE event_type = 'email.received' ORDER BY ingested_at DESC LIMIT 5;
   ```
2. Confirm every row's `raw_data` is the flat projection documented in
   `docs/API_CONTRACT.md` "Email analysis and remediation playbooks"
   (`sender_domain`, `recipient_domains`, `subject` (<=200 chars),
   `url_hosts`, `attachment_names`, `header_spf`/`dkim`/`dmarc`,
   `analysis_score`/`verdict`/`severity`/`signals`) -- **never** a
   `body` key, and never the full raw collector payload.
3. Confirm `normalized_data->>'message'` for the same rows is a short
   subject/sender line, not the body either.

## 2. A benign email never fires the phishing rules

1. `python simulate.py --attack phishing_email --count 20 --org demo`
   already sends a ~20% benign share (same org, ordinary subject, no
   indicators -- see `attacks/phishing_email.py`).
2. Confirm at least one `email.received` event from this run has
   `raw_data.analysis_verdict = "clean"` and that NEITHER "Phishing
   email detected" NOR "Suspicious email with risky attachment" has a
   `rule_hits` row referencing that event's id.

## 3. Recommended response is present even with AI off

1. Confirm (or set) the `demo` organization's `ai_enabled` is `false`
   in **Automation and AI**.
2. Reload the phishing incident's detail page. Confirm the
   **Recommended response** tab still shows the full playbook --
   `GET /incidents/{id}` never calls AI to build this field (see
   `app/routers/incidents.py` and `app/playbooks.py`).

## 4. No invented tools, anywhere a step could be acted on

1. Every `tool` value visible in the Recommended response panel across
   both demo incidents should be one of: `incident.add_comment`,
   `user.notify`, `incident.adjust_priority`, `account.disable`,
   `ip.block`, `file.quarantine`, `host.isolate`, `events.search`, or
   absent (a manual task, labeled "manual task" in the panel).
2. `backend/tests` (root suite) `test_rem_04_no_invented_tools`
   already asserts this programmatically across the whole registry at
   import time (`app/playbooks.py` itself raises on import if any step
   names an unknown tool) -- this step is the human cross-check that
   the UI renders the same thing the registry actually contains.

## Known gaps carried into this checklist

- The full backend pytest suite and the root QA suite were not
  re-run in this environment -- the cloud sandbox this milestone was
  implemented in has no network path to a real Postgres/Redis (same
  documented limitation as every prior milestone's checklist). Every
  new/changed file was `py_compile`-verified
  (`backend/app/email_analysis.py`, `event_ingestion.py`,
  `worker/parsers.py`, `worker/event_jobs.py`,
  `detection/builtin_rules.py`, `playbooks.py`,
  `routers/incidents.py`, `routers/tickets.py`) and `npx tsc -b`
  passed cleanly for the frontend changes
  (`src/lib/api.ts`, `src/features/soc/pages/IncidentDetail.tsx`).
  `app.email_analysis.analyze_email` and `attacks/phishing_email.py`'s
  generator were additionally run directly (no app dependencies
  needed) against all three MAIL-01/02/03 scenarios and a full
  30-email batch, confirming the scoring/verdict logic behaves as the
  new tests assert; everything that needs SQLAlchemy/Pydantic/arq
  (the parser's DB-adjacent branch, the worker-level MAIL-04 test, the
  playbooks' registry self-check at import time, every REM-xx test)
  could not be executed here and awaits the user's own pytest run
  (batched with S5's, per the user's own earlier decision).
- Per-org `low_risk_automation_enabled` still governs whether a
  *low-risk* tool call executes immediately or also needs approval
  (unchanged from S5/P19) -- the playbook's own `requires_approval`
  flag reflects the step's intent (true only for the high-risk
  containment steps), not a live re-check of that org setting; the
  actual gate is still the policy engine at the moment "Request
  approval"/any tool call runs, exactly as before this milestone.
