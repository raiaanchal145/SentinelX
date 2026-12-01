"""
SentinelX QA Test Suite: Phishing Email Ingestion & Analysis.

Module: MAIL
Owners: Ansh, Riteka Singh, Aanchal Rai

S6 Part A5: these tests now exercise the real product code
(app.email_analysis.analyze_email) instead of a helper defined inside
this file -- MAIL-01/02/03 keep their original IDs and scenarios, with
assertions adapted to analyze_email's actual (richer) output shape.
MAIL-04 is new: a worker-level test proving an ingested phishing email
produces a real Alert (via the "Phishing email detected" built-in
rule) and a benign one does not.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.email_analysis import analyze_email, extract_domains
from app.models import Alert, ApiKey, EventSource
from app.routers.event_sources import generate_api_key
from app.worker.event_jobs import process_events, seed_builtin_rules
from backend.tests.helpers import make_organization
from config import TEST_DATABASE_URL
from tc import tc


@tc(
    id="MAIL-01",
    module="EmailAnalysis",
    description="Analyze phishing email with urgency lure and fake login URL",
    preconditions="Email analyzer (app.email_analysis.analyze_email) ready",
    steps="Pass an email with a credential-harvesting IP-host URL and urgency language to analyze_email",
    expected="At least 'suspicious' verdict, with url_ip_host/url_credential_path/urgency_language among the signals",
    type="automated",
    owner="Aanchal Rai",
)
def test_mail_01_credential_harvester_detected():
    org_domains = extract_domains("employee@targetcorp.com")
    email = {
        "sender": "security-support@paypa1-update.com",
        "subject": "URGENT: Your account has been suspended",
        "body": "Your access will be revoked within 2 hours. Please verify your credentials immediately.",
        "urls": [{"href": "http://192.168.1.50/login", "anchor_text": "Verify Account"}],
        "attachments": [],
    }

    result = analyze_email(email, org_domains)
    codes = {s["code"] for s in result["signals"]}

    assert result["verdict"] in ("suspicious", "malicious")
    assert result["score"] >= 35
    assert "url_ip_host" in codes
    assert "url_credential_path" in codes
    assert "urgency_language" in codes


@tc(
    id="MAIL-02",
    module="EmailAnalysis",
    description="Analyze phishing email with dual-extension executable attachment",
    preconditions="Email analyzer ready",
    steps="Pass an email with attachment 'Invoice_October_2026.pdf.exe' to analyze_email",
    expected="Verdict malicious (a disguised executable is a self-sufficient strong signal), severity high, attachment_double_extension fired",
    type="automated",
    owner="Ansh",
)
def test_mail_02_executable_attachment_flagged():
    org_domains = extract_domains("finance@targetcorp.com")
    email = {
        "sender": "accounts-billing@external-vendor.com",
        "subject": "Overdue invoice for review",
        "body": "Please find attached the past due balance statement.",
        "attachments": ["Invoice_October_2026.pdf.exe"],
    }

    result = analyze_email(email, org_domains)
    codes = {s["code"] for s in result["signals"]}

    assert result["verdict"] == "malicious"
    assert result["severity"] == "high"
    assert "attachment_double_extension" in codes
    assert "Invoice_October_2026.pdf.exe" in result["attachment_names"]


@tc(
    id="MAIL-03",
    module="EmailAnalysis",
    description="Analyze benign corporate newsletter email without threat indicators",
    preconditions="Email analyzer ready",
    steps="Pass a benign internal all-hands announcement email to analyze_email",
    expected="Verdict clean, severity info, zero signals",
    type="automated",
    owner="Riteka Singh",
)
def test_mail_03_benign_newsletter_cleared():
    org_domains = extract_domains("all-staff@targetcorp.com")
    email = {
        "sender": "internal-communications@targetcorp.com",
        "subject": "Company Town Hall Meeting This Friday",
        "body": "Join us on Friday at 3 PM in the auditorium for quarterly updates and team recognition.",
        "attachments": ["TownHall_Agenda.pdf"],
    }

    result = analyze_email(email, org_domains)

    assert result["verdict"] == "clean"
    assert result["severity"] == "info"
    assert result["signals"] == []


# ---------------------------------------------------------------------------
# MAIL-04: worker-level -- the real ingestion/detection pipeline, not just
# the analyzer function. No Redis/arq needed: process_events is invoked
# directly against the test database, the same technique
# backend/tests/test_events_ingestion.py uses for its own worker-level
# checks (a fresh sessionmaker over TEST_DATABASE_URL).
# ---------------------------------------------------------------------------


async def _make_email_source(db_session, org):
    source = EventSource(organization_id=org.id, name="Mail Gateway", source_type="custom_json", status="active")
    db_session.add(source)
    await db_session.flush()
    full_key, key_hash, prefix = generate_api_key()
    db_session.add(ApiKey(organization_id=org.id, event_source_id=source.id, key_hash=key_hash, prefix=prefix))
    await db_session.commit()
    return source


async def _run_process_events(payload: dict) -> dict:
    """process_events opens its own session; point it at the same test
    database as db_session (a separate connection, mirroring how the
    real worker process never shares the API's connection)."""
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        await seed_builtin_rules(factory)
        return await process_events({"session_factory": factory}, payload)
    finally:
        await engine.dispose()


def _email_record(*, recipient: str, malicious: bool) -> dict:
    if malicious:
        raw = {
            "sender": '"TargetCorp IT Support" <support@targetc0rp.com>',
            "recipient": recipient,
            "subject": "URGENT: Your account has been suspended",
            "body": "Verify your credentials immediately or your account will be locked.",
            "headers": {"spf": "fail", "dkim": "fail", "dmarc": "fail"},
            "urls": [{"href": "http://192.168.1.50/login", "anchor_text": "Verify Account"}],
        }
    else:
        raw = {
            "sender": "internal-communications@targetcorp.com",
            "recipient": recipient,
            "subject": "Company Town Hall Meeting This Friday",
            "body": "Join us on Friday at 3 PM in the auditorium for updates.",
            "headers": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
            "attachments": [{"name": "Agenda.pdf"}],
        }
    return {
        "schema_version": "1.0",
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source_type": "custom_json",
        "event_type": "email.received",
        "message": f"Email received: '{raw['subject']}' from {raw['sender']} to {recipient}",
        "raw": raw,
    }


@tc(
    id="MAIL-04",
    module="EmailAnalysis",
    description="Ingesting a real phishing email through the worker creates a detection alert; a benign one does not",
    preconditions="Event source provisioned; built-in detection rules seeded",
    steps="Run process_events with one malicious-looking email.received record, then one benign one, in separate organizations",
    expected="The malicious email's organization gets an Alert from 'Phishing email detected'; the benign email's organization gets none",
    type="automated",
    owner="Ansh",
)
@pytest.mark.asyncio
async def test_mail_04_phishing_ingestion_creates_alert_benign_does_not(db_session):
    org_bad = await make_organization(db_session, name="Mail Worker Org Bad")
    org_good = await make_organization(db_session, name="Mail Worker Org Good")
    source_bad = await _make_email_source(db_session, org_bad)
    source_good = await _make_email_source(db_session, org_good)

    bad_payload = {
        "organization_id": str(org_bad.id),
        "event_source_id": str(source_bad.id),
        "events": [_email_record(recipient="alice@targetcorp.com", malicious=True)],
    }
    good_payload = {
        "organization_id": str(org_good.id),
        "event_source_id": str(source_good.id),
        "events": [_email_record(recipient="bob@targetcorp.com", malicious=False)],
    }

    bad_result = await _run_process_events(bad_payload)
    good_result = await _run_process_events(good_payload)

    assert bad_result["stored"] == 1
    assert good_result["stored"] == 1

    bad_alerts = (
        await db_session.execute(select(Alert).where(Alert.organization_id == org_bad.id))
    ).scalars().all()
    good_alerts = (
        await db_session.execute(select(Alert).where(Alert.organization_id == org_good.id))
    ).scalars().all()

    assert len(bad_alerts) >= 1
    assert any(a.rule_name == "Phishing email detected" for a in bad_alerts)
    assert len(good_alerts) == 0
