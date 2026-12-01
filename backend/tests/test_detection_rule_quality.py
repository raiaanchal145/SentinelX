"""
S7 STEP 4 (docs/API_CONTRACT.md "Detection rules", "Detection quality"):

GET /api/v1/detection/rules/quality -- production-side precision per
rule, from real analyst outcomes, needing no labelled ground truth:

- alerts_created / dismissed / converted per rule, windowed;
- incidents_false_positive: converted alerts whose incident was later
  marked FALSE_POSITIVE;
- analyst_confirmed_precision = converted / (converted + dismissed),
  null when that denominator is 0;
- every builtin + the org's own rule is listed, including zero-data
  rules; org-isolated; window_days is configurable and bounded.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.models import (
    AdminLevel,
    Alert,
    AlertStatus,
    DetectionRule,
    DetectionRuleType,
    EventSeverity,
    Incident,
    IncidentAlert,
    IncidentStatus,
    UserRole,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.helpers import auth, login, make_admin, make_organization, make_user  # noqa: E402

pytestmark = pytest.mark.asyncio

NOW = datetime.now(timezone.utc)
QUALITY_URL = "/api/v1/detection/rules/quality"


async def _token_for(client, db_session, *, org, level=None, role=None):
    if level is not None:
        admin = await make_admin(
            db_session, email=f"a-{uuid.uuid4().hex[:8]}@x.io", admin_level=level, organization_id=org.id
        )
        return await login(client, admin.email)
    user = await make_user(db_session, email=f"u-{uuid.uuid4().hex[:8]}@x.io", role=role, organization_id=org.id)
    return await login(client, user.email)


async def _owner_token(client, db_session, org):
    return await _token_for(client, db_session, org=org, level=AdminLevel.organization_admin)


def _builtin_rule(name="Repeated login failures"):
    return DetectionRule(
        organization_id=None,
        name=name,
        rule_type=DetectionRuleType.threshold,
        condition={"event_types": ["login_failed"], "threshold": 5, "window_seconds": 300, "group_by": "user"},
        severity=EventSeverity.high,
    )


def _alert(org, rule, *, status, when, title="Test alert"):
    return Alert(
        organization_id=org.id,
        detection_rule_id=rule.id,
        rule_name=rule.name,
        kind="detection",
        severity=EventSeverity.high,
        status=status,
        title=title,
        first_seen_at=when,
        last_seen_at=when,
        created_at=when,
    )


async def test_rule_with_no_alerts_reports_zero_counts_and_null_precision(db_session, client):
    org = await make_organization(db_session, name="Quality Org Empty")
    rule = _builtin_rule()
    db_session.add(rule)
    await db_session.flush()
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    resp = await client.get(QUALITY_URL, headers=auth(token))
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["rules"] if r["id"] == str(rule.id))
    assert row["alerts_created"] == 0
    assert row["dismissed"] == 0
    assert row["converted"] == 0
    assert row["incidents_false_positive"] == 0
    assert row["analyst_confirmed_precision"] is None
    assert row["builtin"] is True


async def test_analyst_confirmed_precision_is_converted_over_converted_plus_dismissed(db_session, client):
    org = await make_organization(db_session, name="Quality Org Precision")
    rule = _builtin_rule()
    db_session.add(rule)
    await db_session.flush()

    when = NOW - timedelta(days=1)
    db_session.add(_alert(org, rule, status=AlertStatus.converted, when=when))
    db_session.add(_alert(org, rule, status=AlertStatus.converted, when=when))
    db_session.add(_alert(org, rule, status=AlertStatus.converted, when=when))
    db_session.add(_alert(org, rule, status=AlertStatus.dismissed, when=when))
    db_session.add(_alert(org, rule, status=AlertStatus.new, when=when))  # still open -- neither bucket
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await client.get(QUALITY_URL, headers=auth(token))
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["rules"] if r["id"] == str(rule.id))
    assert row["alerts_created"] == 5
    assert row["converted"] == 3
    assert row["dismissed"] == 1
    assert row["analyst_confirmed_precision"] == pytest.approx(3 / 4)


async def test_converted_alert_whose_incident_turns_false_positive_is_counted(db_session, client):
    org = await make_organization(db_session, name="Quality Org FP")
    rule = _builtin_rule()
    db_session.add(rule)
    await db_session.flush()

    when = NOW - timedelta(days=1)
    converted_alert = _alert(org, rule, status=AlertStatus.converted, when=when)
    db_session.add(converted_alert)
    await db_session.flush()

    incident = Incident(
        organization_id=org.id,
        title="Turned out to be nothing",
        severity=EventSeverity.high,
        status=IncidentStatus.false_positive,
        closure_reason="Benign admin activity, confirmed with the user.",
    )
    db_session.add(incident)
    await db_session.flush()
    db_session.add(IncidentAlert(incident_id=incident.id, alert_id=converted_alert.id))
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await client.get(QUALITY_URL, headers=auth(token))
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["rules"] if r["id"] == str(rule.id))
    assert row["converted"] == 1
    assert row["incidents_false_positive"] == 1
    # Still converted/(converted+dismissed) = 1/1 -- this is a known,
    # documented limitation (docs/reports/detection-eval-howto.md):
    # analyst_confirmed_precision does not subtract a later
    # FALSE_POSITIVE closure. incidents_false_positive is reported
    # alongside it precisely so a reader isn't misled by the headline
    # number alone.
    assert row["analyst_confirmed_precision"] == pytest.approx(1.0)


async def test_alerts_outside_window_are_excluded(db_session, client):
    org = await make_organization(db_session, name="Quality Org Window")
    rule = _builtin_rule()
    db_session.add(rule)
    await db_session.flush()

    db_session.add(_alert(org, rule, status=AlertStatus.converted, when=NOW - timedelta(days=5)))
    db_session.add(_alert(org, rule, status=AlertStatus.converted, when=NOW - timedelta(days=40)))
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await client.get(f"{QUALITY_URL}?window_days=30", headers=auth(token))
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["rules"] if r["id"] == str(rule.id))
    assert row["alerts_created"] == 1
    assert row["converted"] == 1


async def test_isolated_by_organization(db_session, client):
    org_a = await make_organization(db_session, name="Quality Org A")
    org_b = await make_organization(db_session, name="Quality Org B")
    rule = _builtin_rule()
    db_session.add(rule)
    await db_session.flush()

    when = NOW - timedelta(days=1)
    db_session.add(_alert(org_a, rule, status=AlertStatus.converted, when=when))
    db_session.add(_alert(org_b, rule, status=AlertStatus.dismissed, when=when))
    db_session.add(_alert(org_b, rule, status=AlertStatus.dismissed, when=when))
    await db_session.commit()

    token_a = await _owner_token(client, db_session, org_a)
    resp = await client.get(QUALITY_URL, headers=auth(token_a))
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["rules"] if r["id"] == str(rule.id))
    assert row["alerts_created"] == 1  # only org A's alert
    assert row["converted"] == 1
    assert row["dismissed"] == 0


async def test_security_manager_can_read_rule_quality(db_session, client):
    """Read-only, same bar as GET /rules: owner or security_manager,
    not locked to owner-only like the custom-rule write endpoints."""
    org = await make_organization(db_session, name="Quality Org Manager Read")
    token = await _token_for(client, db_session, org=org, role=UserRole.security_manager)

    resp = await client.get(QUALITY_URL, headers=auth(token))
    assert resp.status_code == 200, resp.text


async def test_window_days_is_bounded(db_session, client):
    org = await make_organization(db_session, name="Quality Org Bounds")
    token = await _owner_token(client, db_session, org)

    resp = await client.get(f"{QUALITY_URL}?window_days=0", headers=auth(token))
    assert resp.status_code == 422

    resp = await client.get(f"{QUALITY_URL}?window_days=9999", headers=auth(token))
    assert resp.status_code == 422
