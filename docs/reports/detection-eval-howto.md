# Detection quality evaluation: how to re-run it, read it, and its limits

There are TWO different "detection quality" measurements in
SentinelX, and they answer different questions. This doc covers the
first; `docs/API_CONTRACT.md` "Detection rules" covers the second.

1. **Synthetic eval** (this doc): "if we feed the detection engine a
   big labelled set of attack and benign scenarios we built ourselves,
   how many does it catch?" -- `backend/scripts/detection_eval.py`,
   `tests/data/manifest.json`, this report.
2. **Production precision** (`GET /api/v1/detection/rules/quality`):
   "of the real alerts this rule has fired for a real organization,
   how many did an analyst actually convert into an incident versus
   dismiss?" -- no synthetic data, no ground truth needed, but also no
   signal for rules that haven't fired yet.

Neither one is "the" detection quality number. Read both.

## Re-running the synthetic evaluation

```
python backend/scripts/detection_eval.py
```

This requires a real test Postgres database (the same
`TEST_DATABASE_URL` / `config.validate_test_database_url()` guard
every other test uses -- it refuses to run against anything that
doesn't look like a test database) and the backend's real
dependencies, so it only runs on a machine with the full dev setup,
not in a stripped-down sandbox. It:

1. Reads `tests/data/manifest.json` (158 labelled scenarios).
2. Sends every scenario through the REAL path -- a fresh organization
   and event source per scenario, `app.worker.event_jobs.process_events`
   (the same entry point the worker uses for real ingested events),
   normalization in `app/worker/parsers.py`, the real detection engine,
   real alert creation/folding.
3. Classifies each scenario TP/FP/TN/FN by comparing the alerts it
   produced against the scenario's labelled `expected_malicious` /
   `expected_min_severity`.
4. Writes `docs/reports/detection-quality.md` (this report, freshly
   generated every run -- don't hand-edit it) and
   `backend/data/detection_quality_latest.json` (a small summary the
   platform admin dashboard's "Detection quality" card reads).
5. Updates the `Detection_Metrics` sheet in `test_cases.xlsx` through
   the existing `excel_sync` hook (pass `--no-excel` to skip this).
6. Exits 1 if accuracy/precision/recall/F1 don't all meet
   `config.DETECTION_ACCURACY_THRESHOLD` (default 0.80) -- see
   "Known, expected gap" below for why that is currently expected.

It also runs as part of the normal backend test suite via
`backend/tests/test_detection_pipeline_accuracy.py`, which imports the
same `run_all()` / `compute_report()` functions rather than
duplicating the logic.

### Regenerating the manifest itself

```
python backend/scripts/build_detection_eval_manifest.py [--seed N] [--out PATH]
```

Default seed `20261201`, default output `tests/data/manifest.json`.
Same seed always produces a byte-identical file (verified by running
it twice and diffing) -- this matters for anyone re-running the eval
to get a stable baseline to compare against, and for not having an
undiffable blob of "random" test data in the repository.

## Reading the numbers

- **Confusion matrix**: TP (malicious scenario, alert at or above the
  expected severity), FN (malicious, no alert or too low), FP (benign
  scenario, an alert fired anyway), TN (benign, nothing fired).
- **Accuracy / precision / recall / F1 / false-positive rate**:
  standard definitions over the confusion matrix above.
- **Per-rule table**: recall broken out by the specific rule each
  malicious scenario was expected to trigger -- a rule with low recall
  here is a rule worth tuning, independent of the overall score.
- **Known-gap categories**: `password_spray`, `port_scan`,
  `sql_injection`, `xss` today -- scenarios in these categories are
  ALWAYS expected to come back FN, because no detection rule exists
  for them yet (see "Known, expected gap" below). They are reported
  separately and never folded into the per-rule table, which would
  otherwise show a misleading 0% floor for a rule that was never
  written.
- **Misses / false alarms**: the specific scenario ids that came back
  FN / FP, for digging into a specific failure.

## Known, expected gap -- read this before worrying about the score

As of this evaluation, `app/detection/builtin_rules.py` has 10 rules.
Of the 7 `attacks/` generator categories used to build the manifest,
only 2 (`brute_force`, `phishing_email`) map onto rules the engine can
actually fire on across all their variations; 5 built-in rules
(`new-local-user`, `service-installed`, `audit-log-cleared`,
`suspicious-process-path`, `admin-login-new-ip`) are each covered by a
dedicated, purpose-built generator added for this evaluation. Four
categories -- `password_spray`, `port_scan`, `sql_injection`, `xss` --
have **no matching detection rule at all**. Every scenario in those
categories is a guaranteed FN, by design, not a bug in the eval.

This was a deliberate choice (`docs/DECISIONS.md` "S7 Detection
quality"), made explicitly with the project owner rather than quietly
worked around: build a realistic, representative scenario mix across
all 7 categories and report the true recall/precision -- including
falling short of the 0.80 threshold -- rather than skew the manifest
toward only the categories the product already covers, which would
make the number look better without the product actually being
better. The overall-threshold assertion in
`test_detection_pipeline_accuracy.py` is marked `xfail(strict=False,
...)` for exactly this reason: a real, understood, currently-expected
shortfall, not something to chase away by gaming the inputs. Adding
rule coverage for any of the four gap categories is future work, not
part of this evaluation.

## Other honest limitations

- **Synthetic data.** Every scenario is generated by `attacks/`, not
  drawn from real incidents. It is designed to be representative, not
  a sample of actual attacker behavior.
- **Small set.** 158 scenarios is enough to be more informative than
  the 13-sample legacy set it replaces, but it is not a statistically
  large sample -- a single rule's per-rule recall can be based on as
  few as 8 scenarios.
- **Benign cases were chosen by us.** The "hard benign" cases (3
  honest failed logins, a newsletter with many links, and so on) were
  picked to be plausible near-misses for the rules that exist today.
  They are not an exhaustive survey of what a real SOC's false-positive
  traffic looks like, and two of the four named in the original prompt
  ("a vulnerability-scanner IP on the allow-list", "a legitimate admin
  login at night") don't exercise real allow-list or time-of-day logic,
  because neither exists in the engine yet -- see `docs/DECISIONS.md`
  for exactly what each one does and doesn't prove.
- **No cross-scenario interaction.** Each scenario runs in its own
  fresh organization specifically so one scenario's alerts can never
  feed another's correlation pass -- which also means the eval never
  tests how the system behaves when multiple real attacks overlap in
  one organization at once.
- **Production precision (`GET /rules/quality`) is a different,
  complementary measurement**, not folded into this report: it has no
  synthetic data at all, but also no signal for a rule that simply
  hasn't produced enough real alerts yet to judge, and its
  `analyst_confirmed_precision` does not currently back out an
  incident that was converted and only later closed
  `FALSE_POSITIVE` (reported alongside it as `incidents_false_positive`
  instead -- see `docs/DECISIONS.md`).
