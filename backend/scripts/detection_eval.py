"""
S7 STEP 2-3: run every scenario in tests/data/manifest.json through the
REAL pipeline (event ingestion normalize -> app/worker/parsers.py ->
detection engine -> alerting), in a test database only, and report the
confusion matrix, derived metrics, and a per-rule/per-severity
breakdown. Writes docs/reports/detection-quality.md and updates the
Detection_Metrics sheet in test_cases.xlsx via the existing excel_sync
hook (STEP 3), plus a small backend/data/detection_quality_latest.json
summary (STEP 5) that the platform admin dashboard's "Detection
quality" card reads -- no new table, just the last run's numbers.

Usage:
    python backend/scripts/detection_eval.py [--manifest PATH] [--no-excel]

Each scenario gets its OWN fresh organization + event source (same
precedent as tests/test_mail.py's MAIL-04 and
backend/tests/test_events_ingestion.py's worker-level tests: a
dedicated async session factory pointed at config.TEST_DATABASE_URL,
process_events() called directly -- no HTTP, no API-key auth, no
Redis/arq). Isolating scenarios into separate organizations means one
scenario's alerts can never be picked up by another scenario's
correlation pass.

Exit code: 0 if the overall accuracy/precision/recall/F1 all meet
config.DETECTION_ACCURACY_THRESHOLD; 1 otherwise. A non-zero exit is
not a crash -- see docs/reports/detection-quality.md's "Known gaps"
section and docs/DECISIONS.md "S7 Detection quality" for exactly why,
honestly, some of this is expected not to pass yet.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.models import Alert, ApiKey, EventSource  # noqa: E402
from app.routers.event_sources import generate_api_key  # noqa: E402
from app.worker.event_jobs import process_events, seed_builtin_rules  # noqa: E402
from backend.tests.helpers import make_organization  # noqa: E402
from config import DATA_DIR, DETECTION_ACCURACY_THRESHOLD, TEST_DATABASE_URL  # noqa: E402

DEFAULT_MANIFEST = DATA_DIR / "manifest.json"
REPORT_PATH = ROOT / "docs" / "reports" / "detection-quality.md"
SUMMARY_JSON_PATH = ROOT / "backend" / "data" / "detection_quality_latest.json"

SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
# excel_sync's Detection_Metrics sheet only ever tracked these four
# (matching the legacy test_detection_accuracy.py per_severity shape).
_EXCEL_SEVERITIES = ("Critical", "High", "Medium", "Low")


def _rehydrate(events: list[dict]) -> list[dict]:
    """Reverse build_detection_eval_manifest.py's _relative_events():
    add each event's _seconds_ago back onto THIS run's "now" so the
    pipeline sees recent-looking timestamps every time it's actually
    run, whenever that is."""
    now = datetime.now(timezone.utc)
    out = []
    for event in events:
        event = dict(event)
        seconds_ago = event.pop("_seconds_ago")
        event["timestamp"] = (now - timedelta(seconds=seconds_ago)).isoformat()
        out.append(event)
    return out


async def _make_source(db, org) -> EventSource:
    source = EventSource(organization_id=org.id, name="S7 Eval Source", source_type="custom_json", status="active")
    db.add(source)
    await db.flush()
    _full_key, key_hash, prefix = generate_api_key()
    db.add(ApiKey(organization_id=org.id, event_source_id=source.id, key_hash=key_hash, prefix=prefix))
    await db.commit()
    return source


async def _run_scenario(factory, scenario: dict) -> dict[str, Any]:
    async with factory() as db:
        org = await make_organization(db, name=f"S7 Eval {scenario['id']}")
        source = await _make_source(db, org)

    payload = {
        "organization_id": str(org.id),
        "event_source_id": str(source.id),
        "events": _rehydrate(scenario["events"]),
    }
    await process_events({"session_factory": factory}, payload)

    async with factory() as db:
        alerts = (
            (await db.execute(select(Alert).where(Alert.organization_id == org.id))).scalars().all()
        )

    fired_rules = sorted({a.rule_name for a in alerts if a.rule_name})
    max_severity = None
    for alert in alerts:
        sev = alert.severity.value
        if max_severity is None or SEVERITY_ORDER[sev] > SEVERITY_ORDER[max_severity]:
            max_severity = sev
    detected = max_severity is not None

    expected_malicious = scenario["expected_malicious"]
    expected_min_severity = scenario.get("expected_min_severity")
    if expected_malicious:
        meets_severity = expected_min_severity is None or (
            detected and SEVERITY_ORDER[max_severity] >= SEVERITY_ORDER[expected_min_severity]
        )
        outcome = "TP" if (detected and meets_severity) else "FN"
    else:
        outcome = "FP" if detected else "TN"

    return {
        "id": scenario["id"],
        "category": scenario["category"],
        "known_gap": bool(scenario.get("known_gap")),
        "expected_malicious": expected_malicious,
        "expected_rule": scenario.get("expected_rule"),
        "expected_min_severity": expected_min_severity,
        "detected": detected,
        "max_severity": max_severity,
        "fired_rules": fired_rules,
        "outcome": outcome,
    }


async def run_all(manifest_path: Path) -> list[dict[str, Any]]:
    scenarios = json.loads(manifest_path.read_text())
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        await seed_builtin_rules(factory)
        results = []
        for scenario in scenarios:
            results.append(await _run_scenario(factory, scenario))
        return results
    finally:
        await engine.dispose()


def compute_report(results: list[dict[str, Any]]) -> dict[str, Any]:
    cm = {"TP": 0, "FP": 0, "TN": 0, "FN": 0}
    for r in results:
        cm[r["outcome"]] += 1
    total = sum(cm.values())

    tp, fp, tn, fn = cm["TP"], cm["FP"], cm["TN"], cm["FN"]
    accuracy = round((tp + tn) / total, 4) if total else 0.0
    precision = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
    f1 = round(2 * precision * recall / (precision + recall), 4) if (precision + recall) else 0.0
    fpr = round(fp / (fp + tn), 4) if (fp + tn) else 0.0
    threshold = DETECTION_ACCURACY_THRESHOLD
    threshold_met = accuracy >= threshold and precision >= threshold and recall >= threshold and f1 >= threshold

    # Per-rule floor (covered categories only -- expected_rule is set).
    per_rule: dict[str, dict[str, int]] = {}
    for r in results:
        if not r["expected_malicious"] or r["known_gap"]:
            continue
        rule = r["expected_rule"] or "(unknown)"
        bucket = per_rule.setdefault(rule, {"tp": 0, "fn": 0})
        bucket["tp" if r["outcome"] == "TP" else "fn"] += 1
    for rule, bucket in per_rule.items():
        total_rule = bucket["tp"] + bucket["fn"]
        bucket["recall"] = round(bucket["tp"] / total_rule, 4) if total_rule else None

    # Known-gap categories: always reported, never blamed on the eval.
    per_known_gap: dict[str, dict[str, int]] = {}
    for r in results:
        if not r["known_gap"]:
            continue
        bucket = per_known_gap.setdefault(r["category"], {"tp": 0, "fn": 0})
        bucket["tp" if r["outcome"] == "TP" else "fn"] += 1

    # Per-severity (excel_sync's Detection_Metrics sheet shape).
    per_severity = {sev: {"expected": 0, "detected": 0, "missed": 0} for sev in _EXCEL_SEVERITIES}
    for r in results:
        if not r["expected_malicious"] or r["known_gap"]:
            continue
        sev_title = (r["expected_min_severity"] or "").capitalize()
        if sev_title not in per_severity:
            continue
        per_severity[sev_title]["expected"] += 1
        if r["outcome"] == "TP":
            per_severity[sev_title]["detected"] += 1
        else:
            per_severity[sev_title]["missed"] += 1

    misses = [r for r in results if r["outcome"] == "FN"]
    false_alarms = [r for r in results if r["outcome"] == "FP"]

    return {
        "confusion_matrix": cm,
        "metrics": {
            "accuracy": accuracy,
            "precision": precision,
            "recall": recall,
            "f1_score": f1,
            "false_positive_rate": fpr,
            "threshold": threshold,
            "threshold_met": threshold_met,
        },
        "per_rule": per_rule,
        "per_known_gap": per_known_gap,
        "per_severity": per_severity,
        "misses": misses,
        "false_alarms": false_alarms,
        "total_scenarios": total,
    }


def _git_hash() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except Exception:  # noqa: BLE001 -- a report with "unknown" beats crashing on git lookup
        return "unknown"


def write_markdown_report(report: dict[str, Any]) -> None:
    cm = report["confusion_matrix"]
    m = report["metrics"]
    lines: list[str] = []
    lines.append("# Detection quality report (generated)")
    lines.append("")
    lines.append(f"Generated: {datetime.now(timezone.utc).isoformat()}  ")
    lines.append(f"Git commit: `{_git_hash()}`  ")
    lines.append(f"Scenarios: {report['total_scenarios']} (tests/data/manifest.json)")
    lines.append("")
    lines.append("Re-run with `python backend/scripts/detection_eval.py`. See")
    lines.append("`docs/reports/detection-eval-howto.md` for how to read this report")
    lines.append("and its limitations, and `docs/DECISIONS.md` \"S7 Detection quality\"")
    lines.append("for why the threshold below is not expected to be fully met yet.")
    lines.append("")
    lines.append("## Confusion matrix")
    lines.append("")
    lines.append("| | Predicted malicious | Predicted benign |")
    lines.append("|---|---|---|")
    lines.append(f"| **Actually malicious** | TP = {cm['TP']} | FN = {cm['FN']} |")
    lines.append(f"| **Actually benign** | FP = {cm['FP']} | TN = {cm['TN']} |")
    lines.append("")
    lines.append("## Metrics")
    lines.append("")
    lines.append("| Metric | Value | Threshold | Met |")
    lines.append("|---|---|---|---|")
    for key, label in (
        ("accuracy", "Accuracy"),
        ("precision", "Precision"),
        ("recall", "Recall"),
        ("f1_score", "F1"),
        ("false_positive_rate", "False positive rate"),
    ):
        value = m[key]
        if key == "false_positive_rate":
            lines.append(f"| {label} | {value:.4f} | (no floor -- lower is better) | - |")
        else:
            met = "yes" if value >= m["threshold"] else "**no**"
            lines.append(f"| {label} | {value:.4f} | >= {m['threshold']} | {met} |")
    lines.append("")
    lines.append(f"**Overall threshold met: {'YES' if m['threshold_met'] else 'NO'}**")
    lines.append("")
    lines.append("## Per-rule floor (categories with real detection coverage)")
    lines.append("")
    lines.append("Not a build-failing number by itself (STEP 2) -- listed for visibility.")
    lines.append("")
    lines.append("| Rule | TP | FN | Recall |")
    lines.append("|---|---|---|---|")
    for rule, bucket in sorted(report["per_rule"].items()):
        recall_str = f"{bucket['recall']:.2f}" if bucket["recall"] is not None else "n/a"
        lines.append(f"| `{rule}` | {bucket['tp']} | {bucket['fn']} | {recall_str} |")
    lines.append("")
    lines.append("## Known gaps: categories with NO matching detection rule today")
    lines.append("")
    lines.append(
        "These are malicious by ground truth; every one of them scoring FN is expected, "
        "not a bug in this eval -- see docs/DECISIONS.md \"S7 Detection quality\"."
    )
    lines.append("")
    lines.append("| Category | TP (should be 0) | FN (expected) |")
    lines.append("|---|---|---|")
    for category, bucket in sorted(report["per_known_gap"].items()):
        lines.append(f"| `{category}` | {bucket['tp']} | {bucket['fn']} |")
    lines.append("")
    lines.append("## Per-severity breakdown")
    lines.append("")
    lines.append("| Severity | Expected | Detected | Missed | Detection rate |")
    lines.append("|---|---|---|---|---|")
    for sev in _EXCEL_SEVERITIES:
        s = report["per_severity"][sev]
        rate = f"{s['detected'] / s['expected'] * 100:.1f}%" if s["expected"] else "n/a"
        lines.append(f"| {sev} | {s['expected']} | {s['detected']} | {s['missed']} | {rate} |")
    lines.append("")
    lines.append("## Misses (false negatives)")
    lines.append("")
    if report["misses"]:
        lines.append("| Scenario id | Category | Known gap | Expected rule | Expected min severity |")
        lines.append("|---|---|---|---|---|")
        for r in report["misses"]:
            lines.append(
                f"| {r['id']} | {r['category']} | {'yes' if r['known_gap'] else 'no'} | "
                f"{r['expected_rule'] or '-'} | {r['expected_min_severity'] or '-'} |"
            )
    else:
        lines.append("None.")
    lines.append("")
    lines.append("## False alarms (false positives)")
    lines.append("")
    if report["false_alarms"]:
        lines.append("| Scenario id | Category | Fired rules | Max severity |")
        lines.append("|---|---|---|---|")
        for r in report["false_alarms"]:
            lines.append(f"| {r['id']} | {r['category']} | {', '.join(r['fired_rules']) or '-'} | {r['max_severity']} |")
    else:
        lines.append("None.")
    lines.append("")

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_json_summary(report: dict[str, Any]) -> None:
    """S7 STEP 5: a small machine-readable "last run" summary --
    deliberately not the full report (misses/false_alarms can be long
    and are already in the markdown) so the dashboard card stays a
    cheap read. No new table: this file IS the storage."""
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "git_hash": _git_hash(),
        "total_scenarios": report["total_scenarios"],
        "confusion_matrix": report["confusion_matrix"],
        "metrics": report["metrics"],
        "known_gap_categories": sorted(report["per_known_gap"].keys()),
        "report_path": str(REPORT_PATH.relative_to(ROOT)),
    }
    SUMMARY_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_JSON_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


def update_excel(report: dict[str, Any]) -> None:
    """STEP 3: "update the Detection_Metrics sheet through the existing
    excel_sync hook" -- register_detection_metrics() is the hook
    tests/test_detection_accuracy.py already uses; sync_test_run() is
    what actually writes the sheet (same call sync_excel.py --sync-only
    makes). Shape matches sync_detection_metrics_sheet()'s expectations
    exactly (confusion_matrix/metrics/per_severity with Critical/High/
    Medium/Low keys)."""
    import excel_sync
    from sync_excel import extract_test_cases_from_code

    metrics_for_sheet = {
        "confusion_matrix": report["confusion_matrix"],
        "metrics": {
            "accuracy": report["metrics"]["accuracy"],
            "precision": report["metrics"]["precision"],
            "recall": report["metrics"]["recall"],
            "f1_score": report["metrics"]["f1_score"],
            "threshold": report["metrics"]["threshold"],
            "threshold_met": report["metrics"]["threshold_met"],
        },
        "per_severity": report["per_severity"],
    }
    excel_sync.register_detection_metrics(metrics_for_sheet)
    collected = extract_test_cases_from_code()
    saved = excel_sync.sync_test_run(
        collected_metas=collected,
        test_results={},
        is_subset=False,
        git_hash=_git_hash(),
    )
    print(f"Updated Detection_Metrics sheet: {saved}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--no-excel", action="store_true", help="skip updating test_cases.xlsx")
    args = parser.parse_args()

    results = asyncio.run(run_all(args.manifest))
    report = compute_report(results)

    cm = report["confusion_matrix"]
    m = report["metrics"]
    print(f"Scenarios: {report['total_scenarios']}  TP={cm['TP']} FP={cm['FP']} TN={cm['TN']} FN={cm['FN']}")
    print(
        f"accuracy={m['accuracy']} precision={m['precision']} recall={m['recall']} "
        f"f1={m['f1_score']} fpr={m['false_positive_rate']} threshold={m['threshold']} "
        f"met={m['threshold_met']}"
    )
    print(f"Known-gap FNs (expected, no rule exists): "
          f"{sum(b['fn'] for b in report['per_known_gap'].values())}")

    write_markdown_report(report)
    print(f"Wrote {REPORT_PATH}")

    write_json_summary(report)
    print(f"Wrote {SUMMARY_JSON_PATH}")

    if not args.no_excel:
        try:
            update_excel(report)
        except Exception as exc:  # noqa: BLE001 -- the markdown report is the DONE WHEN deliverable; excel is a bonus
            print(f"(Detection_Metrics sheet NOT updated: {exc})")

    sys.exit(0 if m["threshold_met"] else 1)


if __name__ == "__main__":
    main()
