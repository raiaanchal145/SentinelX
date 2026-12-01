"""
S8a -- the auto-incident rule (app.auto_incident). Unit-level tests
against maybe_auto_incident() directly (no HTTP layer): the gate, the
link-vs-create decision, idempotency, and the concurrent-call race.
See docs/DECISIONS.md "S8a Auto-incident rule" for the design.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.auto_incident import maybe_auto_incident
from app.models import (
    Alert,
    AlertStatus,
    DetectionRule,
    DetectionRuleType,
    EventSeverity,
    Incident,
    IncidentAlert,
    IncidentStatus,
    OrganizationSettings,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.conftest import TestSessionLocal  # noqa: E402
from tests.helpers import make_organization  # noqa: E402

pytestmark = pytest.mark.asyncio

NOW = datetime.now(timezone.utc)


async def _make_rule(db_session, org, *, name="Repeated failed logins", severity=EventSeverity.high):
    rule = DetectionRule(
        organization_id=org.id,
        name=name,
        rule_type=DetectionRuleType.threshold,
        condition={},
        severity=severity,
    )
    db_session.add(rule)
    await db_session.commit()
    await db_session.refresh(rule)
    return rule


async def _make_alert(
    db_session,
    org,
    *,
    rule=None,
    severity=EventSeverity.critical,
    confidence=None,
    status=AlertStatus.new,
    asset_id=None,
):
    alert = Alert(
        organization_id=org.id,
        detection_rule_id=rule.id if rule else None,
        rule_name=rule.name if rule else "Test rule",
        kind="detection",
        asset_id=asset_id,
        severity=severity,
        confidence=confidence,
        status=status,
        title=f"{rule.name if rule else 'Test rule'} -- user=test",
        first_seen_at=NOW,
        last_seen_at=NOW,
        event_count=1,
        dedup_key=f"test:{uuid.uuid4()}",
    )
    db_session.add(alert)
    await db_session.commit()
    await db_session.refresh(alert)
    return alert


async def _set_gate(db_session, org, *, threshold=None, min_confidence=None):
    settings_row = OrganizationSettings(
        organization_id=org.id,
        auto_incident_threshold=threshold,
        auto_incident_min_confidence=min_confidence,
    )
    db_session.add(settings_row)
    await db_session.commit()


# ---------------------------------------------------------------------------
# The gate.
# ---------------------------------------------------------------------------


async def test_off_by_default_no_settings_row(db_session):
    """No OrganizationSettings row at all -- fail closed."""
    org = await make_organization(db_session)
    alert = await _make_alert(db_session, org, severity=EventSeverity.critical)

    result = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)

    assert result is None
    assert (await db_session.execute(select(Incident))).scalar_one_or_none() is None


async def test_off_when_both_thresholds_null(db_session):
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=None, min_confidence=None)
    alert = await _make_alert(db_session, org, severity=EventSeverity.critical)

    result = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)

    assert result is None
    assert (await db_session.execute(select(Incident))).scalar_one_or_none() is None


async def test_threshold_high_creates_exactly_one_incident_for_critical_alert(db_session):
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high)
    alert = await _make_alert(db_session, org, severity=EventSeverity.critical)

    result = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)
    await db_session.commit()

    assert result is not None
    incidents = (await db_session.execute(select(Incident))).scalars().all()
    assert len(incidents) == 1
    assert incidents[0].id == result.id
    assert incidents[0].severity == EventSeverity.critical
    assert incidents[0].title == alert.title
    links = (await db_session.execute(select(IncidentAlert).where(IncidentAlert.alert_id == alert.id))).scalars().all()
    assert len(links) == 1
    assert links[0].incident_id == incidents[0].id


async def test_low_severity_creates_none(db_session):
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high)
    alert = await _make_alert(db_session, org, severity=EventSeverity.low)

    result = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)

    assert result is None
    assert (await db_session.execute(select(Incident))).scalar_one_or_none() is None


async def test_dismissed_alert_creates_none(db_session):
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high)
    alert = await _make_alert(db_session, org, severity=EventSeverity.critical, status=AlertStatus.dismissed)

    result = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)

    assert result is None
    assert (await db_session.execute(select(Incident))).scalar_one_or_none() is None


async def test_confidence_gate_half_off_when_min_confidence_null(db_session):
    """auto_incident_min_confidence NULL -- the confidence check is
    skipped even though alert.confidence is also NULL (genuinely
    half-off, unlike app.tickets.auto_ticket_eligible)."""
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high, min_confidence=None)
    alert = await _make_alert(db_session, org, severity=EventSeverity.critical, confidence=None)

    result = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)

    assert result is not None


async def test_confidence_gate_blocks_when_set_and_alert_confidence_too_low(db_session):
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high, min_confidence=0.8)
    alert = await _make_alert(db_session, org, severity=EventSeverity.critical, confidence=0.5)

    result = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)

    assert result is None


# ---------------------------------------------------------------------------
# Link vs create.
# ---------------------------------------------------------------------------


async def test_second_alert_same_rule_folds_into_open_incident(db_session):
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high)
    rule = await _make_rule(db_session, org)

    alert1 = await _make_alert(db_session, org, rule=rule, severity=EventSeverity.critical)
    incident1 = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert1)
    await db_session.commit()
    assert incident1 is not None

    alert2 = await _make_alert(db_session, org, rule=rule, severity=EventSeverity.critical)
    incident2 = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert2)
    await db_session.commit()

    assert incident2 is not None
    assert incident2.id == incident1.id  # folded, not a second incident
    incidents = (await db_session.execute(select(Incident).where(Incident.organization_id == org.id))).scalars().all()
    assert len(incidents) == 1
    links = (
        await db_session.execute(select(IncidentAlert).where(IncidentAlert.incident_id == incident1.id))
    ).scalars().all()
    assert {l.alert_id for l in links} == {alert1.id, alert2.id}


async def test_second_alert_does_not_fold_into_closed_incident(db_session):
    """A terminal-status incident is not a valid fold target -- a new
    incident is created instead."""
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high)
    rule = await _make_rule(db_session, org)

    alert1 = await _make_alert(db_session, org, rule=rule, severity=EventSeverity.critical)
    incident1 = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert1)
    await db_session.commit()
    incident1.status = IncidentStatus.closed
    await db_session.commit()

    alert2 = await _make_alert(db_session, org, rule=rule, severity=EventSeverity.critical)
    incident2 = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert2)
    await db_session.commit()

    assert incident2 is not None
    assert incident2.id != incident1.id


async def test_isolation_between_organizations(db_session):
    """Same detection rule *name*, but two different DetectionRule rows
    (one per org) -- never cross-link."""
    org_a = await make_organization(db_session, name="Org A")
    org_b = await make_organization(db_session, name="Org B")
    await _set_gate(db_session, org_a, threshold=EventSeverity.high)
    await _set_gate(db_session, org_b, threshold=EventSeverity.high)
    rule_a = await _make_rule(db_session, org_a)
    rule_b = await _make_rule(db_session, org_b)

    alert_a = await _make_alert(db_session, org_a, rule=rule_a, severity=EventSeverity.critical)
    alert_b = await _make_alert(db_session, org_b, rule=rule_b, severity=EventSeverity.critical)

    incident_a = await maybe_auto_incident(db_session, organization_id=org_a.id, alert=alert_a)
    incident_b = await maybe_auto_incident(db_session, organization_id=org_b.id, alert=alert_b)
    await db_session.commit()

    assert incident_a is not None and incident_b is not None
    assert incident_a.id != incident_b.id
    assert incident_a.organization_id == org_a.id
    assert incident_b.organization_id == org_b.id


# ---------------------------------------------------------------------------
# Idempotency.
# ---------------------------------------------------------------------------


async def test_idempotent_reprocessing_the_same_alert_never_makes_a_second_incident(db_session):
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high)
    alert = await _make_alert(db_session, org, severity=EventSeverity.critical)

    first = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)
    await db_session.commit()
    second = await maybe_auto_incident(db_session, organization_id=org.id, alert=alert)
    await db_session.commit()

    assert first is not None
    assert second is None  # already linked -- short-circuited before any write
    incidents = (await db_session.execute(select(Incident).where(Incident.organization_id == org.id))).scalars().all()
    assert len(incidents) == 1
    links = (await db_session.execute(select(IncidentAlert).where(IncidentAlert.alert_id == alert.id))).scalars().all()
    assert len(links) == 1


async def test_concurrent_calls_for_the_same_alert_create_exactly_one_incident(db_session):
    """Two separate sessions both evaluate the gate for the SAME alert
    before either has committed its decision -- the unique index on
    incident_alerts.alert_id is the real guarantee (the IncidentAlert
    pre-check above can't see the other session's uncommitted write)."""
    org = await make_organization(db_session)
    await _set_gate(db_session, org, threshold=EventSeverity.high)
    alert = await _make_alert(db_session, org, severity=EventSeverity.critical)
    await db_session.commit()
    alert_id, organization_id = alert.id, org.id

    async def _run_in_new_session():
        async with TestSessionLocal() as session:
            fresh_alert = await session.get(Alert, alert_id)
            result = await maybe_auto_incident(session, organization_id=organization_id, alert=fresh_alert)
            await session.commit()
            return result.id if result is not None else None

    results = await asyncio.gather(_run_in_new_session(), _run_in_new_session())

    successes = [r for r in results if r is not None]
    # At least one call must succeed; both may "succeed" by returning
    # the SAME incident id if the second ran after the first committed
    # (gather does not guarantee true overlap) -- either way, exactly
    # one incident/link must exist afterward.
    assert len(successes) >= 1
    assert len(set(successes)) == 1

    async with TestSessionLocal() as session:
        incidents = (
            await session.execute(select(Incident).where(Incident.organization_id == organization_id))
        ).scalars().all()
        assert len(incidents) == 1
        links = (
            await session.execute(select(IncidentAlert).where(IncidentAlert.alert_id == alert_id))
        ).scalars().all()
        assert len(links) == 1
