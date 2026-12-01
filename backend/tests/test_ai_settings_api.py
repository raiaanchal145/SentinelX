"""
S5 (P24): PATCH/GET /api/v1/organization/ai-settings now also carries
auto_ticket_threshold, auto_ticket_min_confidence, and
low_risk_automation_enabled (owner-only, validated, audited). Before
this milestone the endpoint only exposed ai_enabled and the two cost
caps even though organization_settings already had all five columns.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import AdminLevel, AuditLog, EventSeverity, OrganizationSettings, UserRole

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.helpers import auth, login, make_admin, make_organization, make_user  # noqa: E402

pytestmark = pytest.mark.asyncio

AI_SETTINGS_BASE = "/api/v1/organization/ai-settings"


async def _owner_token(client, db_session, org):
    admin = await make_admin(
        db_session, email=f"owner-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.organization_admin,
        organization_id=org.id,
    )
    return await login(client, admin.email)


async def _token_for(client, db_session, *, org, role):
    """A non-owner org member with the given role -- used by the
    owner-only permission check below. (This was referenced but never
    defined -- a pre-existing gap never caught because this suite
    hadn't been run against a live database before S8a.)"""
    user = await make_user(db_session, email=f"u-{uuid.uuid4().hex[:8]}@x.io", role=role, organization_id=org.id)
    return await login(client, user.email)


# ---------------------------------------------------------------------------
# ai-settings extension.
# ---------------------------------------------------------------------------


AI_SETTINGS_BASE = "/api/v1/organization/ai-settings"


async def test_owner_can_set_auto_ticket_gate_and_low_risk_automation(db_session, client):
    org = await make_organization(db_session, name="AI Settings Org")
    db_session.add(OrganizationSettings(organization_id=org.id))
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    resp = await client.patch(
        AI_SETTINGS_BASE,
        json={"auto_ticket_threshold": "high", "auto_ticket_min_confidence": 0.75, "low_risk_automation_enabled": True},
        headers=auth(token),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["auto_ticket_threshold"] == "high"
    assert body["auto_ticket_min_confidence"] == 0.75
    assert body["low_risk_automation_enabled"] is True

    get_resp = await client.get(AI_SETTINGS_BASE, headers=auth(token))
    assert get_resp.json()["auto_ticket_threshold"] == "high"
    assert get_resp.json()["low_risk_automation_enabled"] is True

    audits = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "ai_settings.update")))
        .scalars()
        .all()
    )
    assert audits[-1].details["after"]["auto_ticket_threshold"] == "high"
    assert audits[-1].details["before"]["auto_ticket_threshold"] is None


async def test_explicit_null_clears_auto_ticket_threshold_back_to_off(db_session, client):
    org = await make_organization(db_session, name="AI Settings Clear Org")
    db_session.add(OrganizationSettings(organization_id=org.id, auto_ticket_threshold=EventSeverity.high))
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    resp = await client.patch(AI_SETTINGS_BASE, json={"auto_ticket_threshold": None}, headers=auth(token))
    assert resp.status_code == 200, resp.text
    assert resp.json()["auto_ticket_threshold"] is None


async def test_owner_can_set_auto_incident_gate(db_session, client):
    """S8a: auto_incident_threshold/auto_incident_min_confidence ride
    the same owner-only PATCH as the auto-ticket pair."""
    org = await make_organization(db_session, name="Auto Incident Settings Org")
    db_session.add(OrganizationSettings(organization_id=org.id))
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    resp = await client.patch(
        AI_SETTINGS_BASE,
        json={"auto_incident_threshold": "high"},
        headers=auth(token),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["auto_incident_threshold"] == "high"
    assert body["auto_incident_min_confidence"] is None  # untouched, stays off

    get_resp = await client.get(AI_SETTINGS_BASE, headers=auth(token))
    assert get_resp.json()["auto_incident_threshold"] == "high"

    audits = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "ai_settings.update")))
        .scalars()
        .all()
    )
    assert audits[-1].details["after"]["auto_incident_threshold"] == "high"
    assert audits[-1].details["before"]["auto_incident_threshold"] is None


async def test_explicit_null_clears_auto_incident_threshold_back_to_off(db_session, client):
    org = await make_organization(db_session, name="Auto Incident Clear Org")
    db_session.add(OrganizationSettings(organization_id=org.id, auto_incident_threshold=EventSeverity.high))
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    resp = await client.patch(AI_SETTINGS_BASE, json={"auto_incident_threshold": None}, headers=auth(token))
    assert resp.status_code == 200, resp.text
    assert resp.json()["auto_incident_threshold"] is None


async def test_rejects_auto_incident_confidence_out_of_range(db_session, client):
    org = await make_organization(db_session, name="Auto Incident Bad Confidence Org")
    db_session.add(OrganizationSettings(organization_id=org.id))
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    resp = await client.patch(AI_SETTINGS_BASE, json={"auto_incident_min_confidence": -0.1}, headers=auth(token))
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_confidence"


async def test_rejects_confidence_out_of_range(db_session, client):
    org = await make_organization(db_session, name="AI Settings Bad Confidence Org")
    db_session.add(OrganizationSettings(organization_id=org.id))
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    resp = await client.patch(AI_SETTINGS_BASE, json={"auto_ticket_min_confidence": 1.5}, headers=auth(token))
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_confidence"


async def test_non_owner_cannot_patch_ai_settings(db_session, client):
    org = await make_organization(db_session, name="AI Settings Perms Org")
    db_session.add(OrganizationSettings(organization_id=org.id))
    await db_session.commit()
    token = await _token_for(client, db_session, org=org, role=UserRole.security_manager)

    resp = await client.patch(AI_SETTINGS_BASE, json={"low_risk_automation_enabled": True}, headers=auth(token))
    assert resp.status_code == 403


async def test_get_reports_who_and_when_last_changed(db_session, client):
    org = await make_organization(db_session, name="AI Settings Last Changed Org")
    db_session.add(OrganizationSettings(organization_id=org.id))
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    before_any_change = await client.get(AI_SETTINGS_BASE, headers=auth(token))
    assert before_any_change.json()["last_changed"] is None

    patch = await client.patch(AI_SETTINGS_BASE, json={"low_risk_automation_enabled": True}, headers=auth(token))
    assert patch.status_code == 200, patch.text

    after = await client.get(AI_SETTINGS_BASE, headers=auth(token))
    last_changed = after.json()["last_changed"]
    assert last_changed is not None
    assert last_changed["actor_name"]  # the owner's own admin name
    assert last_changed["changed_at"]
