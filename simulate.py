#!/usr/bin/env python3
"""
SentinelX Attack Simulator (simulate.py)

Usage:
  python simulate.py --attack brute_force --count 50 --org demo
  python simulate.py --attack all --count 30 --org demo
  python simulate.py --clean

Features:
- Dynamic attack auto-discovery via @attack decorator in attacks/ folder
- Fully randomized generators (IPs, users, timestamps, ports, payloads)
- Sends payloads through REAL ingest API: POST /api/v1/events
- Safety guards: refuses non-localhost targets, tags source="simulator"
- Clean functionality: deletes only simulator-tagged rows
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure project root and backend are on sys.path
REPO_ROOT = Path(__file__).resolve().parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from attacks import load_attacks
from app.config import settings
from app.database import AsyncSessionLocal
from app.detection.definitions import (
    PatternCondition,
    PatternDefinition,
    ThresholdDefinition,
)
from app.models import (
    Alert,
    AlertEvent,
    ApiKey,
    DetectionRule,
    DetectionRuleType,
    EventSeverity,
    EventSource,
    EventSourceType,
    Organization,
    OrganizationStatus,
    RuleHit,
    SecurityEvent,
    SocMode,
)
from app.routers.event_sources import generate_api_key
from sqlalchemy import delete, func, or_, select


# ---------------------------------------------------------------------------
# SAFETY CHECKS
# ---------------------------------------------------------------------------

def verify_safety(api_url: str) -> None:
    """Refuse to run against remote or shared production endpoints."""
    allowed_hosts = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

    parsed = urllib.parse.urlparse(api_url)
    host = (parsed.hostname or "").lower()
    if host not in allowed_hosts:
        print(f"\n[FATAL SAFETY REFUSAL] Target URL '{api_url}' is not a local host.")
        print("Simulator is strictly restricted to local development environments.")
        sys.exit(1)

    # Check the database itself is local AND looks like a test/demo
    # database, not a shared/production one. This parses the URL's own
    # hostname and database-name components rather than substring-matching
    # the whole URL string -- a naive token check that includes "postgres"
    # in its allow-list (as this used to) passes for EVERY Postgres URL,
    # local or not, since the connection string's own scheme
    # (postgresql://, postgresql+asyncpg://, ...) always contains that
    # word, silently turning the guard into a no-op.
    db_parsed = urllib.parse.urlparse(settings.database_url)
    db_host = (db_parsed.hostname or "").lower()
    if db_host not in allowed_hosts:
        print(f"\n[FATAL SAFETY REFUSAL] Database host '{db_host}' is not a local host.")
        sys.exit(1)

    db_name = (db_parsed.path or "").lstrip("/").lower()
    safe_db_name_tokens = ("test", "demo", "sentinelx")
    if not any(token in db_name for token in safe_db_name_tokens):
        print(f"\n[FATAL SAFETY REFUSAL] Database name '{db_name}' doesn't look like a test/demo database.")
        sys.exit(1)


# ---------------------------------------------------------------------------
# ORG, EVENT SOURCE & API KEY MANAGEMENT
# ---------------------------------------------------------------------------

SIMULATOR_SOURCE_NAME = "SentinelX Attack Simulator"


async def get_or_create_org(org_name: str) -> Organization:
    """Finds an existing organization by name/substr or creates a demo org."""
    async with AsyncSessionLocal() as db:
        stmt = select(Organization).where(func.lower(Organization.name).contains(org_name.lower()))
        org = (await db.execute(stmt)).scalars().first()
        if org:
            return org

        # Fallback: if 'demo' or 'default' requested and any org exists, use it
        if org_name.lower() in ("demo", "default"):
            any_org = (await db.execute(select(Organization))).scalars().first()
            if any_org:
                return any_org

        # Create new demo organization
        new_org = Organization(
            name=f"{org_name.capitalize()} Corp" if org_name.lower() == "demo" else org_name,
            status=OrganizationStatus.active,
            soc_mode=SocMode.in_house,
            max_members=50,
        )
        db.add(new_org)
        await db.commit()
        await db.refresh(new_org)
        print(f"[+] Created organization: {new_org.name} ({new_org.id})")
        return new_org


async def ensure_simulator_detection_rules(org_id: Any) -> None:
    """Ensure organization-level detection rules exist for attacks not covered by default built-ins."""
    custom_rules = [
        {
            "name": "Port scan detected",
            "description": "Port scan activity sweep across multiple destination ports",
            "rule_type": DetectionRuleType.pattern,
            "condition": PatternDefinition(
                match=[PatternCondition(field="event_type", op="eq", value="port_scan")]
            ).model_dump(),
            "severity": EventSeverity.medium,
            "mitre_technique": "T1046",
        },
        {
            "name": "SQL injection attempt",
            "description": "SQL injection syntax detected in request payload or query",
            "rule_type": DetectionRuleType.pattern,
            "condition": PatternDefinition(
                match=[
                    PatternCondition(
                        field="normalized.message",
                        op="regex",
                        value=r"(?i)(union\s+select|or\s+1=1|information_schema|drop\s+table)",
                    )
                ]
            ).model_dump(),
            "severity": EventSeverity.high,
            "mitre_technique": "T1190",
        },
        {
            "name": "Cross-site scripting (XSS) attempt",
            "description": "Script injection or event handler vector detected in request",
            "rule_type": DetectionRuleType.pattern,
            "condition": PatternDefinition(
                match=[
                    PatternCondition(
                        field="normalized.message",
                        op="regex",
                        value=r"(?i)(<script|javascript:|onerror=|onload=|document\.cookie)",
                    )
                ]
            ).model_dump(),
            "severity": EventSeverity.medium,
            "mitre_technique": "T1059.007",
        },
        {
            "name": "Password spray attack",
            "description": "Multiple logon failures across different accounts from a single IP",
            "rule_type": DetectionRuleType.threshold,
            "condition": ThresholdDefinition(
                event_types=["logon_failure", "auth_failure"],
                threshold=5,
                window_seconds=600,
                group_by="ip",
            ).model_dump(),
            "severity": EventSeverity.high,
            "mitre_technique": "T1110.003",
        },
        {
            "name": "Phishing activity detected",
            "description": "User clicked suspicious phishing link or credential harvest lure",
            "rule_type": DetectionRuleType.pattern,
            "condition": PatternDefinition(
                match=[
                    PatternCondition(
                        field="normalized.message",
                        op="regex",
                        value=r"(?i)(phishing|suspicious email link|credential harvest|fake login)",
                    )
                ]
            ).model_dump(),
            "severity": EventSeverity.low,
            "mitre_technique": "T1566",
        },
    ]

    async with AsyncSessionLocal() as db:
        existing = (
            await db.execute(
                select(DetectionRule.name).where(DetectionRule.organization_id == org_id)
            )
        ).scalars().all()
        existing_names = set(existing)

        added = 0
        for r in custom_rules:
            if r["name"] not in existing_names:
                rule_row = DetectionRule(
                    organization_id=org_id,
                    name=r["name"],
                    description=r["description"],
                    rule_type=r["rule_type"],
                    condition=r["condition"],
                    severity=r["severity"],
                    mitre_technique=r["mitre_technique"],
                    enabled=True,
                    dedup_window_seconds=900,
                )
                db.add(rule_row)
                added += 1

        if added > 0:
            await db.commit()


async def get_or_create_ingestion_key(org: Organization) -> str:
    """Finds or creates an event source and ingestion API key for this organization."""
    async with AsyncSessionLocal() as db:
        # Check if simulator key is already cached locally
        key_cache_file = REPO_ROOT / ".simulator_key"
        if key_cache_file.exists():
            cached_key = key_cache_file.read_text().strip()
            import hashlib
            kh = hashlib.sha256(cached_key.encode("utf-8")).hexdigest()
            row = (
                await db.execute(
                    select(ApiKey).where(
                        ApiKey.key_hash == kh,
                        ApiKey.organization_id == org.id,
                        ApiKey.revoked_at.is_(None),
                    )
                )
            ).scalars().first()
            if row:
                return cached_key

        # Create new source and key
        source = EventSource(
            organization_id=org.id,
            name=SIMULATOR_SOURCE_NAME,
            source_type=EventSourceType.custom_json,
            status="active",
        )
        db.add(source)
        await db.flush()

        full_key, key_hash, prefix = generate_api_key()
        api_key = ApiKey(
            organization_id=org.id,
            event_source_id=source.id,
            key_hash=key_hash,
            prefix=prefix,
        )
        db.add(api_key)
        await db.commit()

        key_cache_file.write_text(full_key)
        return full_key


# ---------------------------------------------------------------------------
# INGESTION API SENDER
# ---------------------------------------------------------------------------

def send_events_to_api(api_url: str, api_key: str, events: list[dict]) -> tuple[int, int]:
    """POST batches of events to the real SentinelX Ingestion API."""
    endpoint = f"{api_url.rstrip('/')}/api/v1/events"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    batch_size = 250
    total_accepted = 0
    total_rejected = 0

    for i in range(0, len(events), batch_size):
        batch = events[i : i + batch_size]
        body = json.dumps({"events": batch}).encode("utf-8")
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                total_accepted += data.get("accepted", 0)
                total_rejected += data.get("rejected", 0)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")
            print(f"[!] API HTTP {exc.code} Error: {err_body}")
            raise
        except Exception as exc:
            print(f"[!] Network error sending events: {exc}")
            raise

    return total_accepted, total_rejected


# ---------------------------------------------------------------------------
# CLEAN COMMAND
# ---------------------------------------------------------------------------

async def clean_simulator_data() -> None:
    """
    Delete ONLY simulator-generated events, alerts, and custom rules.

    Every deletion here traces back to actual simulator provenance, not a
    name guess:
      - security events are matched by their raw_data.source == "simulator"
        tag (or the legacy nested raw_data.sim.source shape some older
        fixtures use);
      - alerts are matched by AlertEvent linkage to those tagged events --
        every alert the rule engine creates, pattern- or threshold-based,
        gets at least one AlertEvent row linking it back to the events that
        triggered it (see app/alerting.py), so this is a precise, verified
        set rather than a name/dedup_key guess;
      - the simulator's own custom detection rules are deleted only for
        organizations the simulator actually touched (those with a
        tagged event or its event source), not by rule name alone.
    An earlier version matched alerts and detection rules by rule_name/
    dedup_key with no such linkage at all, which could also delete a REAL
    alert from genuine (non-simulator) traffic that happened to trip a
    rule with the same name, or another organization's own, unrelated
    custom rule of the same name -- neither of which is actually
    simulator data.
    """
    print("\n[*] Cleaning simulator data from local database...")
    async with AsyncSessionLocal() as db:
        # 1. Identify simulator security events (and which orgs they're in).
        sim_event_rows = (
            await db.execute(
                select(SecurityEvent.id, SecurityEvent.organization_id).where(
                    or_(
                        SecurityEvent.raw_data["source"].as_string() == "simulator",
                        SecurityEvent.raw_data["sim"]["source"].as_string() == "simulator",
                    )
                )
            )
        ).all()
        sim_event_ids = {row[0] for row in sim_event_rows}
        sim_org_ids = {row[1] for row in sim_event_rows}
        cleaned_events = len(sim_event_ids)

        # 2. Alerts traced back to a simulator-tagged event via AlertEvent.
        linked_alert_ids = set()
        if sim_event_ids:
            alert_links = (
                await db.execute(
                    select(AlertEvent.alert_id).where(AlertEvent.event_id.in_(sim_event_ids))
                )
            ).scalars().all()
            linked_alert_ids = set(alert_links)

        # 3. Delete alerts (PostgreSQL cascades delete alert_events and alert_history)
        cleaned_alerts = 0
        if linked_alert_ids:
            res_del_alerts = await db.execute(
                delete(Alert).where(Alert.id.in_(linked_alert_ids))
            )
            cleaned_alerts = res_del_alerts.rowcount

        # 4. Delete security events
        if sim_event_ids:
            await db.execute(
                delete(SecurityEvent).where(SecurityEvent.id.in_(sim_event_ids))
            )

        # 5. Simulator event source(s) -- also folds their organization(s)
        # into sim_org_ids, so an org where the simulator provisioned a
        # source/key but (e.g. after an earlier clean) has no tagged event
        # left still gets its custom rules swept up below.
        sim_sources_rows = (
            await db.execute(
                select(EventSource.id, EventSource.organization_id).where(
                    EventSource.name == SIMULATOR_SOURCE_NAME
                )
            )
        ).all()
        sim_org_ids |= {row[1] for row in sim_sources_rows}
        sim_source_ids = [row[0] for row in sim_sources_rows]

        # 6. Delete the simulator's own custom detection rules -- restricted
        # to organizations the simulator actually touched, so a different
        # organization's own, identically-named custom rule is never caught.
        deleted_rules_count = 0
        if sim_org_ids:
            deleted_rules_res = await db.execute(
                delete(DetectionRule).where(
                    DetectionRule.organization_id.in_(sim_org_ids),
                    DetectionRule.name.in_([
                        "Port scan detected",
                        "SQL injection attempt",
                        "Cross-site scripting (XSS) attempt",
                        "Password spray attack",
                        "Phishing activity detected",
                    ]),
                )
            )
            deleted_rules_count = deleted_rules_res.rowcount

        # 7. Delete simulator event source(s) and their API key(s)
        if sim_source_ids:
            await db.execute(delete(ApiKey).where(ApiKey.event_source_id.in_(sim_source_ids)))
            await db.execute(delete(EventSource).where(EventSource.id.in_(sim_source_ids)))

        await db.commit()

        # Remove local cached key
        key_cache = REPO_ROOT / ".simulator_key"
        if key_cache.exists():
            key_cache.unlink()

        print(f"[OK] Clean complete:")
        print(f"    - Security Events removed: {cleaned_events}")
        print(f"    - Alerts removed:          {cleaned_alerts}")
        print(f"    - Custom Rules cleaned:    {deleted_rules_count}")


# ---------------------------------------------------------------------------
# MAIN EXECUTION & VERIFICATION
# ---------------------------------------------------------------------------

ATTACK_EXPECTED_RULES = {
    "brute_force": [
        "Repeated failed logins",
        "Successful login after many failures",
        "Privileged group membership change",
        "Brute force followed by privileged activity",
    ],
    "port_scan": ["Port scan detected"],
    "sql_injection": ["SQL injection attempt"],
    "xss": ["Cross-site scripting (XSS) attempt"],
    "password_spray": ["Password spray attack"],
    "phishing_email": ["Phishing activity detected"],
    "benign": [],
}


async def run_simulation(args: argparse.Namespace) -> None:
    api_url = args.api_url or os.environ.get("API_URL", "http://127.0.0.1:8001")
    org_name = args.org or os.environ.get("ORG", "demo")
    token = args.token or os.environ.get("API_KEY")

    verify_safety(api_url)

    if args.clean:
        await clean_simulator_data()
        return

    if args.seed is not None:
        random.seed(args.seed)

    attacks = load_attacks()

    target_attacks = []
    if args.attack == "all":
        target_attacks = [
            "brute_force",
            "port_scan",
            "sql_injection",
            "xss",
            "password_spray",
            "phishing_email",
            "benign",
        ]
    elif args.attack in attacks:
        target_attacks = [args.attack]
    else:
        print(f"[!] Unknown attack '{args.attack}'. Available: {', '.join(sorted(attacks.keys()))} or 'all'")
        sys.exit(1)

    # 1. Resolve organization and API key
    org = await get_or_create_org(org_name)
    await ensure_simulator_detection_rules(org.id)

    if not token:
        token = await get_or_create_ingestion_key(org)

    print(f"\n========================================================")
    print(f" SentinelX Attack Simulator")
    print(f" Target Org:   {org.name} ({org.id})")
    print(f" Ingestion API: {api_url}/api/v1/events")
    print(f" Attacks:      {', '.join(target_attacks)}")
    print(f" Event Count:  {args.count} per attack scenario")
    print(f"========================================================\n")

    results_table = []

    for atk_name in target_attacks:
        atk_meta = attacks[atk_name]
        generator_fn = atk_meta["func"]
        expected_rules = ATTACK_EXPECTED_RULES.get(atk_name, [])

        # Baseline alerts count for expected rules before this attack
        async with AsyncSessionLocal() as db:
            q = select(Alert.id).where(Alert.organization_id == org.id)
            if expected_rules:
                q = q.where(Alert.rule_name.in_(expected_rules))
            initial_alert_ids = set((await db.execute(q)).scalars().all())

        # Generate dynamic events
        events = generator_fn(args.count)

        # Send through REAL ingestion API
        accepted, rejected = send_events_to_api(api_url, token, events)

        # Poll database for newly created alerts matching this attack from background worker
        new_alerts = []
        max_wait = 1.0 if atk_name == "benign" else 8.0
        start_time = time.time()

        while time.time() - start_time < max_wait:
            time.sleep(0.4)
            async with AsyncSessionLocal() as db:
                q_cur = select(Alert).where(Alert.organization_id == org.id)
                if expected_rules:
                    q_cur = q_cur.where(Alert.rule_name.in_(expected_rules))
                current_alerts = (await db.execute(q_cur)).scalars().all()

                new_alerts = [a for a in current_alerts if a.id not in initial_alert_ids]
                if (new_alerts and expected_rules) or atk_name == "benign":
                    break

        new_count = len(new_alerts)
        severities = sorted({a.severity.value.capitalize() for a in new_alerts}, reverse=True)
        sev_str = ", ".join(severities) if severities else "None (Clean)"

        results_table.append({
            "attack": atk_name,
            "events": accepted,
            "alerts": new_count,
            "severity": sev_str,
        })

    # Render Table
    print("\n" + "=" * 65)
    print(f"{'Attack':<20} | {'Events Sent':<12} | {'Alerts Created':<15} | {'Severity':<15}")
    print("-" * 65)
    for r in results_table:
        print(f"{r['attack']:<20} | {r['events']:<12} | {r['alerts']:<15} | {r['severity']:<15}")
    print("=" * 65 + "\n")


def main():
    parser = argparse.ArgumentParser(
        description="SentinelX Attack Simulator: Send simulated attacks through the real ingestion API."
    )
    parser.add_argument("--attack", choices=["all", "brute_force", "port_scan", "sql_injection", "xss", "password_spray", "phishing_email", "benign"], help="Attack to simulate")
    parser.add_argument("--count", type=int, default=30, help="Number of events to generate per attack (default: 30)")
    parser.add_argument("--org", default=None, help="Organization name or slug (default: demo or from ORG env)")
    parser.add_argument("--api-url", default=None, help="Backend API base URL (default: http://127.0.0.1:8001)")
    parser.add_argument("--token", default=None, help="Event source API key (optional; auto-provisions if omitted)")
    parser.add_argument("--seed", type=int, default=None, help="Random seed for repeatable generation")
    parser.add_argument("--clean", action="store_true", help="Delete all simulator rows from database")

    args = parser.parse_args()

    if not args.clean and not args.attack:
        parser.error("Either --attack or --clean must be specified.")

    asyncio.run(run_simulation(args))


if __name__ == "__main__":
    main()
