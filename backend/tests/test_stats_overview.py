"""
The overview stats endpoints (S4; docs/API_CONTRACT.md "Overview stats"):

GET /api/v1/stats/manager-overview and GET /api/v1/stats/auditor-overview
are the only module-gated endpoints in this app that never 403 for a
missing module -- each section is independently gated and simply
omitted from the response when the caller's effective modules don't
cover it, which is what every test here checks: not just "the numbers
are right" but "the right keys are present or absent for this role."

1. numbers against hand-computed literals on seeded data, for every
   section of both endpoints;
2. a role missing a section's module gets that key omitted, never 403
   (it_developer: no approvals/incidents/audit_logs/ai_agents);
3. AI spend is omitted when the organization has AI off, even for a
   caller who does have the ai_agents module;
4. org isolation: one organization's numbers never include another's;
5. a platform account (super_admin, no single organization) gets 400
   organization_required, never a 500 from calling
   get_effective_access() with no organization;
6. no token is 401.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.models import (
    ActorType,
    AdminLevel,
    Agent,
    AgentRun,
    AgentType,
    Approval,
    ApprovalRiskLevel,
    ApprovalStatus,
    Asset,
    AssetCriticality,
    AssetType,
    AuditLog,
    EventSeverity,
    Incident,
    IncidentStatus,
    OrganizationSettings,
    Ticket,
    TicketStatus,
    UserRole,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.helpers import auth, login, make_admin, make_organization, make_user  # noqa: E402

pytestmark = pytest.mark.asyncio

MANAGER_BASE = "/api/v1/stats/manager-overview"
AUDITOR_BASE = "/api/v1/stats/auditor-overview"


# ---------------------------------------------------------------------------
# Seed helpers.
# ---------------------------------------------------------------------------


async def _owner_token(client, db_session, org) -> str:
    admin = await make_admin(
        db_session, email=f"owner-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.organization_admin, organization_id=org.id
    )
    return await login(client, admin.email)


async def _user_token(client, db_session, org, role: UserRole) -> str:
    user = await make_user(db_session, email=f"u-{uuid.uuid4().hex[:8]}@x.io", role=role, organization_id=org.id)
    return await login(client, user.email)


async def _approval(db_session, org, *, status, created_at, action_type="ticket_close", risk_level=ApprovalRiskLevel.low):
    row = Approval(
        organization_id=org.id,
        requested_by_type=ActorType.user,
        action_type=action_type,
        action_payload={"note": "test"},
        risk_level=risk_level,
        status=status,
        created_at=created_at,
    )
    db_session.add(row)
    await db_session.flush()
    return row


async def _incident(db_session, org, *, severity, status, opened_at=None, title="Incident"):
    inc = Incident(
        organization_id=org.id,
        title=title,
        severity=severity,
        status=status,
        opened_at=opened_at or datetime.now(timezone.utc),
    )
    db_session.add(inc)
    await db_session.flush()
    return inc


_ticket_seq = 0


async def _ticket(db_session, org, *, status, assigned_user_id=None, sla_at_risk=False, sla_breached=False):
    global _ticket_seq
    _ticket_seq += 1
    ticket = Ticket(
        organization_id=org.id,
        ticket_number=f"TICK-{_ticket_seq}",
        title=f"Ticket {_ticket_seq}",
        severity=EventSeverity.medium,
        status=status,
        assigned_user_id=assigned_user_id,
        sla_at_risk=sla_at_risk,
        sla_breached=sla_breached,
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(ticket)
    await db_session.flush()
    return ticket


async def _audit(db_session, org, *, action, created_at):
    row = AuditLog(organization_id=org.id, actor_type=ActorType.system, action=action, created_at=created_at)
    db_session.add(row)
    await db_session.flush()
    return row


async def _asset(db_session, org, *, status="active"):
    asset = Asset(
        organization_id=org.id,
        name=f"Asset-{uuid.uuid4().hex[:6]}",
        asset_type=AssetType.server,
        criticality=AssetCriticality.medium,
        status=status,
    )
    db_session.add(asset)
    await db_session.flush()
    return asset


# ---------------------------------------------------------------------------
# Manager overview.
# ---------------------------------------------------------------------------


async def test_manager_overview_numbers(db_session, client):
    org = await make_organization(db_session, name="Manager Overview Org")
    db_session.add(OrganizationSettings(organization_id=org.id, ai_enabled=True, ai_monthly_cost_cap_usd=50.0))
    await db_session.flush()

    now = datetime.now(timezone.utc)
    await _approval(db_session, org, status=ApprovalStatus.pending, created_at=now - timedelta(hours=3))
    await _approval(db_session, org, status=ApprovalStatus.pending, created_at=now - timedelta(hours=1))
    await _approval(db_session, org, status=ApprovalStatus.approved, created_at=now - timedelta(hours=5))  # not pending

    await _incident(db_session, org, severity=EventSeverity.critical, status=IncidentStatus.new)
    await _incident(db_session, org, severity=EventSeverity.high, status=IncidentStatus.triaged)
    await _incident(db_session, org, severity=EventSeverity.medium, status=IncidentStatus.investigating)
    await _incident(db_session, org, severity=EventSeverity.critical, status=IncidentStatus.closed)  # excluded: closed

    alice = await make_user(db_session, email=f"alice-{uuid.uuid4().hex[:6]}@x.io", role=UserRole.it_developer, organization_id=org.id)
    bob = await make_user(db_session, email=f"bob-{uuid.uuid4().hex[:6]}@x.io", role=UserRole.it_developer, organization_id=org.id)
    await _ticket(db_session, org, status=TicketStatus.open, assigned_user_id=alice.id, sla_at_risk=True)
    await _ticket(db_session, org, status=TicketStatus.open, assigned_user_id=alice.id, sla_breached=True)
    await _ticket(db_session, org, status=TicketStatus.open, assigned_user_id=bob.id)
    await _ticket(db_session, org, status=TicketStatus.resolved, assigned_user_id=alice.id, sla_breached=True)  # excluded: resolved
    await db_session.commit()

    agent = Agent(name=f"Agent-{uuid.uuid4().hex[:6]}", agent_type=AgentType.triage, model="test-model")
    db_session.add(agent)
    await db_session.flush()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    db_session.add(AgentRun(organization_id=org.id, agent_id=agent.id, target_type="alert", status="succeeded", tokens_used=10, cost_usd=2.5, started_at=month_start + timedelta(hours=1)))
    db_session.add(AgentRun(organization_id=org.id, agent_id=agent.id, target_type="alert", status="succeeded", tokens_used=10, cost_usd=1.5, started_at=month_start - timedelta(days=1)))  # last month: excluded
    await db_session.commit()

    owner_token = await _owner_token(client, db_session, org)
    resp = await client.get(MANAGER_BASE, headers=auth(owner_token))
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["approvals"]["pending_count"] == 2
    assert [a["created_at"] for a in body["approvals"]["oldest"]] == sorted(a["created_at"] for a in body["approvals"]["oldest"])

    assert body["incidents"]["open_by_severity"] == {"critical": 1, "high": 1, "medium": 1}
    assert body["incidents"]["critical_or_high_open_count"] == 2

    assert body["tickets"]["at_risk_count"] == 1
    assert body["tickets"]["breached_count"] == 1
    workload = {w["assignee_name"]: w["open_count"] for w in body["tickets"]["workload"]}
    assert workload == {alice.name: 2, bob.name: 1}

    assert body["ai_usage"] == {"spend_this_month_usd": 2.5, "monthly_cap_usd": 50.0}


async def test_manager_overview_omits_sections_without_the_module(db_session, client):
    org = await make_organization(db_session, name="IT Dev Overview Org")
    db_session.add(OrganizationSettings(organization_id=org.id, ai_enabled=True))
    await db_session.flush()
    await _ticket(db_session, org, status=TicketStatus.open)
    await db_session.commit()

    token = await _user_token(client, db_session, org, UserRole.it_developer)
    resp = await client.get(MANAGER_BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "tickets" in body  # it_developer has it_tickets
    assert "approvals" not in body  # no approvals module
    assert "incidents" not in body  # no incidents module
    assert "ai_usage" not in body  # no ai_agents module


async def test_manager_overview_ai_usage_omitted_when_ai_disabled_even_with_module(db_session, client):
    org = await make_organization(db_session, name="AI Off Org")
    db_session.add(OrganizationSettings(organization_id=org.id, ai_enabled=False))
    await db_session.commit()

    # soc_analyst has ai_agents by default -- confirms the omission is
    # the org's ai_enabled flag, not a missing module.
    token = await _user_token(client, db_session, org, UserRole.soc_analyst)
    resp = await client.get(MANAGER_BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text
    assert "ai_usage" not in resp.json()


async def test_manager_overview_org_isolation(db_session, client):
    org_a = await make_organization(db_session, name="Overview Isolation A")
    org_b = await make_organization(db_session, name="Overview Isolation B")
    await _incident(db_session, org_a, severity=EventSeverity.critical, status=IncidentStatus.new)
    await _incident(db_session, org_b, severity=EventSeverity.critical, status=IncidentStatus.new)
    await _incident(db_session, org_b, severity=EventSeverity.critical, status=IncidentStatus.new)
    await db_session.commit()

    token_a = await _owner_token(client, db_session, org_a)
    resp = await client.get(MANAGER_BASE, headers=auth(token_a))
    assert resp.json()["incidents"]["critical_or_high_open_count"] == 1


async def test_manager_overview_platform_account_requires_an_organization(db_session, client):
    super_admin = await make_admin(db_session, email=f"sa-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.super_admin)
    await db_session.commit()
    token = await login(client, super_admin.email)
    resp = await client.get(MANAGER_BASE, headers=auth(token))
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "organization_required"


async def test_manager_overview_no_token_is_unauthorized(client):
    resp = await client.get(MANAGER_BASE)
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Auditor overview.
# ---------------------------------------------------------------------------


async def test_auditor_overview_numbers(db_session, client):
    org = await make_organization(db_session, name="Auditor Overview Org")
    now = datetime.now(timezone.utc)

    await _audit(db_session, org, action="member.update", created_at=now - timedelta(hours=1))
    await _audit(db_session, org, action="member.update", created_at=now - timedelta(hours=2))
    await _audit(db_session, org, action="organization.update", created_at=now - timedelta(hours=3))
    await _audit(db_session, org, action="member.role_change", created_at=now - timedelta(days=2))  # in 7d, not 24h
    await _audit(db_session, org, action="member.update", created_at=now - timedelta(days=10))  # outside 7d entirely

    await _incident(db_session, org, severity=EventSeverity.high, status=IncidentStatus.new)
    await _incident(db_session, org, severity=EventSeverity.high, status=IncidentStatus.new)
    await _incident(db_session, org, severity=EventSeverity.critical, status=IncidentStatus.resolved)

    await _asset(db_session, org, status="active")
    await _asset(db_session, org, status="active")
    await _asset(db_session, org, status="retired")  # excluded
    await db_session.commit()

    token = await _user_token(client, db_session, org, UserRole.auditor)
    resp = await client.get(AUDITOR_BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["audit_activity"]["last_24h"] == 3
    assert body["audit_activity"]["last_7d"] == 4
    assert body["audit_activity"]["top_actions"][0] == {"action": "member.update", "count": 2}

    privileged_actions = {row["action"] for row in body["privileged_actions_7d"]}
    assert privileged_actions == {"member.role_change"}  # the only PRIVILEGED_ACTIONS entry seeded within 7d

    assert body["incidents_by_status"] == {"NEW": 2, "RESOLVED": 1}
    assert body["asset_count"] == 2


async def test_auditor_overview_omits_sections_without_the_module(db_session, client):
    org = await make_organization(db_session, name="IT Dev Auditor Overview Org")
    await _asset(db_session, org, status="active")
    await db_session.commit()

    token = await _user_token(client, db_session, org, UserRole.it_developer)
    resp = await client.get(AUDITOR_BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "asset_count" in body  # it_developer has assets
    assert "audit_activity" not in body
    assert "privileged_actions_7d" not in body
    assert "incidents_by_status" not in body


async def test_auditor_overview_org_isolation(db_session, client):
    org_a = await make_organization(db_session, name="Auditor Isolation A")
    org_b = await make_organization(db_session, name="Auditor Isolation B")
    await _audit(db_session, org_a, action="member.update", created_at=datetime.now(timezone.utc))
    await _audit(db_session, org_b, action="member.update", created_at=datetime.now(timezone.utc))
    await _audit(db_session, org_b, action="member.update", created_at=datetime.now(timezone.utc))
    await db_session.commit()

    token_a = await _user_token(client, db_session, org_a, UserRole.auditor)
    resp = await client.get(AUDITOR_BASE, headers=auth(token_a))
    assert resp.json()["audit_activity"]["last_24h"] == 1


async def test_auditor_overview_platform_account_requires_an_organization(db_session, client):
    super_admin = await make_admin(db_session, email=f"sa2-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.super_admin)
    await db_session.commit()
    token = await login(client, super_admin.email)
    resp = await client.get(AUDITOR_BASE, headers=auth(token))
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "organization_required"


async def test_auditor_overview_no_token_is_unauthorized(client):
    resp = await client.get(AUDITOR_BASE)
    assert resp.status_code == 401
