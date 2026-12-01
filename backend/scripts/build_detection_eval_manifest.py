"""
S7 STEP 1: build the reproducible, >=120-scenario labelled manifest at
tests/data/manifest.json for backend/scripts/detection_eval.py.

Usage:
    python backend/scripts/build_detection_eval_manifest.py [--seed N] [--out PATH]

Reproducibility (docs/DECISIONS.md "S7 Detection quality"): every
username/IP/payload choice is driven by Python's `random` module under
a single `random.seed(SEED)`, so the same seed always picks the same
values. The one thing that can't be pinned the same way is wall-clock
time -- attacks/generators.py's random_recent_timestamp() bases every
event's timestamp on `datetime.now()` so that, when the eval runner
feeds a scenario into the real pipeline, threshold/sequence rules
(window_seconds relative to occurred_at) actually see RECENT events
and have a chance to fire; a frozen absolute timestamp from whenever
this script last ran would eventually fall outside every rule's
window. The fix: this script captures each event's timestamp relative
to the instant each scenario was generated (`_seconds_ago`, rounded to
the nearest whole second) and drops the absolute value. The eval
runner re-adds `_seconds_ago` to ITS OWN "now" before feeding events
to the pipeline. That keeps the manifest file byte-for-byte
reproducible for a given seed (same relative structure every run)
while still giving the pipeline recent-looking events whenever it
actually runs.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from attacks import load_attacks  # noqa: E402
from attacks.phishing_email import _benign_email, _malicious_email  # noqa: E402

DEFAULT_SEED = 20261201
DEFAULT_OUT = ROOT / "tests" / "data" / "manifest.json"

# Every real built-in rule this category is expected to trigger, and
# the severity floor STEP 2's TP/FN test uses (app/detection/
# builtin_rules.py has the authoritative severity for each -- these
# must match exactly or the eval would silently grade against the
# wrong bar).
_COVERED_RULE = {
    "brute_force": ("repeated-failed-logins", "high"),
    "new_user": ("new-local-user", "medium"),
    "service_installed": ("service-installed", "high"),
    "audit_log_cleared": ("audit-log-cleared", "critical"),
    "suspicious_process": ("suspicious-process-path", "high"),
    "admin_login_new_ip": ("admin-login-new-ip", "high"),
}

# Categories with NO matching built-in rule today (docs/DECISIONS.md
# "S7 Detection quality" has the full explanation for each). Still
# included at realistic, non-trivial proportions and honestly labelled
# malicious -- the whole point of S7 is to surface this, not hide it.
_KNOWN_GAP_CATEGORIES = {
    "password_spray": "high",
    "port_scan": "medium",
    "sql_injection": "high",
    "xss": "medium",
}


def _relative_events(events: list[dict]) -> list[dict]:
    """Strip each event's absolute `timestamp`, replacing it with
    `_seconds_ago` relative to right now (this function's own call
    instant), rounded to the nearest whole second."""
    now = datetime.now(timezone.utc)
    out = []
    for event in events:
        event = dict(event)
        ts = datetime.fromisoformat(event.pop("timestamp"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        event["_seconds_ago"] = round((now - ts).total_seconds())
        out.append(event)
    return out


def build_manifest(seed: int) -> list[dict]:
    random.seed(seed)
    registry = load_attacks()
    scenarios: list[dict] = []
    counter = {"n": 0}

    def _next_id(category: str) -> str:
        counter["n"] += 1
        return f"S7-{category.upper().replace('_', '-')}-{counter['n']:03d}"

    def _add(category: str, events: list[dict], *, malicious: bool, known_gap: bool = False) -> None:
        rule, severity = (None, None)
        if malicious and category in _COVERED_RULE:
            rule, severity = _COVERED_RULE[category]
        elif malicious and category in _KNOWN_GAP_CATEGORIES:
            severity = _KNOWN_GAP_CATEGORIES[category]
        scenarios.append(
            {
                "id": _next_id(category),
                "category": category,
                "expected_malicious": malicious,
                "expected_min_severity": severity,
                "expected_rule": rule,
                "known_gap": known_gap,
                "events": _relative_events(events),
            }
        )

    # --- benign: generic background traffic -----------------------------
    for _ in range(40):
        _add("benign", registry["benign"]["func"](count=random.randint(1, 3)), malicious=False)

    # --- benign: hard cases (STEP 1's explicit list) ---------------------
    for _ in range(8):
        _add("honest_failed_logins", registry["honest_failed_logins"]["func"](), malicious=False)
    for _ in range(8):
        _add("admin_login_new_ip_benign", registry["admin_login_new_ip_benign"]["func"](), malicious=False)
    for _ in range(8):
        _add("suspicious_process_benign", registry["suspicious_process_benign"]["func"](), malicious=False)
    for _ in range(4):
        _add("scanner_allowlisted", registry["scanner_allowlisted"]["func"](count=8), malicious=False)
    for _ in range(4):
        _add("newsletter_many_links", registry["newsletter_many_links"]["func"](), malicious=False)
    for i in range(6):
        _add("phishing_email_benign", [_benign_email(i)], malicious=False)

    # --- malicious: categories with real rule coverage -------------------
    for _ in range(10):
        _add("brute_force", registry["brute_force"]["func"](count=30), malicious=True)
    for _ in range(8):
        _add("new_user", registry["new_user"]["func"](), malicious=True)
    for _ in range(8):
        _add("service_installed", registry["service_installed"]["func"](), malicious=True)
    for _ in range(8):
        _add("audit_log_cleared", registry["audit_log_cleared"]["func"](), malicious=True)
    for _ in range(8):
        _add("suspicious_process", registry["suspicious_process"]["func"](), malicious=True)
    for _ in range(8):
        _add("admin_login_new_ip", registry["admin_login_new_ip"]["func"](), malicious=True)
    for i in range(10):
        _add("phishing_email", [_malicious_email(i)], malicious=True)

    # --- malicious: known gaps (no matching rule exists today) -----------
    for _ in range(5):
        _add("password_spray", registry["password_spray"]["func"](count=25), malicious=True, known_gap=True)
    for _ in range(5):
        _add("port_scan", registry["port_scan"]["func"](count=20), malicious=True, known_gap=True)
    for _ in range(5):
        _add("sql_injection", registry["sql_injection"]["func"](count=10), malicious=True, known_gap=True)
    for _ in range(5):
        _add("xss", registry["xss"]["func"](count=10), malicious=True, known_gap=True)

    return scenarios


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    scenarios = build_manifest(args.seed)
    benign = sum(1 for s in scenarios if not s["expected_malicious"])
    malicious = len(scenarios) - benign
    known_gap = sum(1 for s in scenarios if s.get("known_gap"))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(scenarios, f, indent=2, sort_keys=False)
        f.write("\n")

    print(f"Wrote {len(scenarios)} scenarios to {args.out} (seed={args.seed})")
    print(f"  benign={benign} ({100 * benign / len(scenarios):.1f}%)  malicious={malicious}")
    print(f"  of which known_gap (no matching rule exists today)={known_gap}")


if __name__ == "__main__":
    main()
