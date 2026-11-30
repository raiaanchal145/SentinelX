"""
The reports module (S2; docs/API_CONTRACT.md "Reports" has every
formula, docs/DECISIONS.md "S2 Reports" has the reasoning for every
ambiguous choice):

1. each of the four report types computes real, type-specific numbers
   against hand-seeded data with HAND-COMPUTED literal expectations
   (never recomputed with the module's own code);
2. org isolation: an organization's report never includes another
   organization's data, and a report id from one organization is
   invisible (404) to another;
3. scoping: platform_soc_analyst sees only its assigned organizations,
   super_admin must pick one to generate a report for;
4. access control: a role without the `reports` module is 403, no
   token is 401, an unknown report_type is 400, the auditor role may
   only generate incident/audit reports;
5. time-window validation: from > to, a window over 366 days, and
   passing both `days` and an explicit range are all 400
   invalid_time_range;
6. a saved report's content is a snapshot -- it does not change when
   the underlying data changes later;
7. report.generate/report.export audit rows exist and never carry the
   report's actual numbers;
8. CSV export escapes values that would otherwise execute as a
   spreadsheet formula (CSV injection).

Every test anchors its own time window freshly inside the test function
(never a module-level "now" constant) -- the exact flakiness class
fixed in S1's test_detection_engine.py, where a frozen timestamp drifted
past a rule's own window as a long suite ran.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import (
    ActorType,
    AdminLevel,
    Agent,
    AgentRun,
    AgentType,
    Alert,
    AlertHistory,
    AlertStatus,
    Approval,
    ApprovalRiskLevel,
    ApprovalStatus,
    AuditLog,
    EventSeverity,
    Incident,
    IncidentAlert,
    IncidentStatus,
    OrganizationSettings,
    SocOrganizationAssignment,
    Ticket,
    TicketStatus,
    UserRole,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.helpers import auth, login, make_admin, make_organization, make_user  # noqa: E402

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/reports"


# ---------------------------------------------------------------------------
# Seed helpers -- direct ORM construction so timestamps are exact and
# hand-computable, following the _make_alert precedent in
# tests/test_incidents.py (which also passes explicit timestamps to the
# ORM constructor rather than going through the live API).
# ---------------------------------------------------------------------------


def _window() -> tuple[datetime, datetime]:
    """A fresh 30-day window, computed NOW -- never at import time."""
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=30)
    return start, end


async def _owner_token(client, db_session, org) -> str:
    admin = await make_admin(
        db_session,
        email=f"owner-{uuid.uuid4().hex[:8]}@x.io",
        admin_level=AdminLevel.organization_admin,
        organization_id=org.id,
    )
    return await login(client, admin.email)


async def _user_token(client, db_session, org, role: UserRole) -> str:
    user = await make_user(
        db_session,
        email=f"u-{uuid.uuid4().hex[:8]}@x.io",
        role=role,
        organization_id=org.id,
    )
    return await login(client, user.email)


async def _incident(db_session, org, *, opened_at, severity, status, resolved_at=None, title="Incident"):
    inc = Incident(
        organization_id=org.id,
        title=title,
        severity=severity,
        status=status,
        opened_at=opened_at,
        resolved_at=resolved_at,
    )
    db_session.add(inc)
    await db_session.flush()
    return inc


async def _alert(db_session, org, *, rule_name, created_at, severity=EventSeverity.medium):
    alert = Alert(
        organization_id=org.id,
        rule_name=rule_name,
        kind="detection",
        severity=severity,
        status=AlertStatus.new,
        title=f"{rule_name} -- test",
        first_seen_at=created_at,
        last_seen_at=created_at,
        created_at=created_at,
        event_count=1,
        dedup_key=f"{rule_name}:{uuid.uuid4()}",
    )
    db_session.add(alert)
    await db_session.flush()
    return alert


async def _link(db_session, incident, alert):
    db_session.add(IncidentAlert(incident_id=incident.id, alert_id=alert.id))
    await db_session.flush()


async def _ack(db_session, org, alert, *, acked_at):
    db_session.add(
        AlertHistory(
            alert_id=alert.id,
            organization_id=org.id,
            action="acknowledge",
            actor_type=ActorType.system,
            status_from=AlertStatus.new,
            status_to=AlertStatus.triaged,
            created_at=acked_at,
        )
    )
    await db_session.flush()


async def _ticket(db_session, org, *, number, priority, status, created_at, resolve_due_at=None, resolved_at=None):
    ticket = Ticket(
        organization_id=org.id,
        ticket_number=number,
        title=f"Ticket {number}",
        priority=priority,
        severity=EventSeverity.medium,
        status=status,
        created_at=created_at,
        resolve_due_at=resolve_due_at,
        resolved_at=resolved_at,
    )
    db_session.add(ticket)
    await db_session.flush()
    return ticket


async def _approval(db_session, org, *, status, created_at, reviewed_at=None):
    approval = Approval(
        organization_id=org.id,
        requested_by_type=ActorType.user,
        action_type="ticket_close",
        action_payload={"note": "test"},
        risk_level=ApprovalRiskLevel.low,
        status=status,
        created_at=created_at,
        reviewed_at=reviewed_at,
    )
    db_session.add(approval)
    await db_session.flush()
    return approval


async def _agent(db_session):
    agent = Agent(name=f"Agent-{uuid.uuid4().hex[:8]}", agent_type=AgentType.triage, model="test-model")
    db_session.add(agent)
    await db_session.flush()
    return agent


async def _agent_run(db_session, org, agent, *, started_at, tokens_used, cost_usd):
    run = AgentRun(
        organization_id=org.id,
        agent_id=agent.id,
        target_type="alert",
        status="succeeded",
        tokens_used=tokens_used,
        cost_usd=cost_usd,
        started_at=started_at,
    )
    db_session.add(run)
    await db_session.flush()
    return run


async def _audit(db_session, org, *, action, actor_type, created_at, target_type=None):
    row = AuditLog(
        organization_id=org.id,
        actor_type=actor_type,
        actor_id=uuid.uuid4(),
        action=action,
        target_type=target_type,
        created_at=created_at,
    )
    db_session.add(row)
    await db_session.flush()
    return row


async def _generate(client, token, *, report_type, start=None, end=None, days=None, organization_id=None, extra=None):
    payload: dict = {"report_type": report_type}
    if days is not None:
        payload["days"] = days
    if start is not None:
        payload["date_from"] = start.isoformat()
    if end is not None:
        payload["date_to"] = end.isoformat()
    if organization_id is not None:
        payload["organization_id"] = str(organization_id)
    if extra:
        payload.update(extra)
    return await client.post(f"{BASE}/generate", json=payload, headers=auth(token))


# ---------------------------------------------------------------------------
# 1. Type-specific content, against hand-computed literals.
# ---------------------------------------------------------------------------


async def test_incident_report_numbers(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Incident Report Org")

    inc1 = await _incident(db_session, org, opened_at=s + timedelta(days=5), severity=EventSeverity.critical, status=IncidentStatus.investigating)
    inc2 = await _incident(db_session, org, opened_at=s + timedelta(days=2), severity=EventSeverity.high, status=IncidentStatus.resolved, resolved_at=s + timedelta(days=2, hours=1))
    inc3 = await _incident(db_session, org, opened_at=s + timedelta(days=10), severity=EventSeverity.critical, status=IncidentStatus.resolved, resolved_at=s + timedelta(days=10, hours=2))

    alert1 = await _alert(db_session, org, rule_name="Brute Force SSH", created_at=s + timedelta(days=4))
    alert2 = await _alert(db_session, org, rule_name="Brute Force SSH", created_at=s + timedelta(days=6))
    alert3 = await _alert(db_session, org, rule_name="Malware Detected", created_at=s + timedelta(days=1))
    alert4 = await _alert(db_session, org, rule_name="Brute Force SSH", created_at=s + timedelta(days=9))

    await _link(db_session, inc1, alert1)
    await _link(db_session, inc1, alert2)
    await _link(db_session, inc2, alert3)
    await _link(db_session, inc3, alert4)
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await _generate(client, token, report_type="incident", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id = resp.json()["id"]

    detail = await client.get(f"{BASE}/{report_id}", headers=auth(token))
    assert detail.status_code == 200, detail.text
    content = detail.json()["content"]

    assert content["report_type"] == "incident"
    assert content["total"] == 3
    assert content["open"] == 1
    assert content["resolved"] == 2
    assert content["mttr_seconds"] == 5400  # avg(3600, 7200)
    assert content["by_status"] == {"INVESTIGATING": 1, "RESOLVED": 2}
    assert content["by_severity"] == {"critical": 2, "high": 1}
    assert content["by_category"] == {"Brute Force SSH": 2, "Malware Detected": 1}
    assert content["top_rules"] == [
        {"rule_name": "Brute Force SSH", "count": 3},
        {"rule_name": "Malware Detected", "count": 1},
    ]
    assert content["linked_alert_count"] == 4


async def test_sla_report_numbers_and_breaches(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="SLA Report Org")

    await _ticket(
        db_session, org, number="TICK-3001", priority="P1", status=TicketStatus.resolved,
        created_at=s + timedelta(days=1), resolve_due_at=s + timedelta(days=2),
        resolved_at=s + timedelta(days=1, hours=12),
    )
    t2 = await _ticket(
        db_session, org, number="TICK-3002", priority="P2", status=TicketStatus.resolved,
        created_at=s + timedelta(days=1), resolve_due_at=s + timedelta(days=3),
        resolved_at=s + timedelta(days=3, hours=6),
    )
    await _ticket(
        db_session, org, number="TICK-3003", priority="P1", status=TicketStatus.resolved,
        created_at=s + timedelta(days=2), resolve_due_at=s + timedelta(days=5),
        resolved_at=s + timedelta(days=4),
    )
    t4 = await _ticket(
        db_session, org, number="TICK-3004", priority="P3", status=TicketStatus.investigating,
        created_at=s + timedelta(days=2), resolve_due_at=s + timedelta(days=6),
    )
    now_real = datetime.now(timezone.utc)
    t5 = await _ticket(
        db_session, org, number="TICK-3005", priority="P2", status=TicketStatus.investigating,
        created_at=s - timedelta(days=5), resolve_due_at=now_real + timedelta(hours=12),
    )
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await _generate(client, token, report_type="sla", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id = resp.json()["id"]

    detail = await client.get(f"{BASE}/{report_id}", headers=auth(token))
    content = detail.json()["content"]

    assert content["total"] == 4
    assert content["by_priority"] == {"P1": 2, "P2": 1, "P3": 1}
    assert content["sla"] == {"met": 2, "resolved_with_due_date": 3, "compliance_pct": 66.7}

    assert content["breached_count"] == 2
    breached = content["breached"]
    assert [b["ticket_number"] for b in breached] == ["TICK-3002", "TICK-3004"]
    assert breached[0]["overdue_seconds"] == 21600  # 6h late
    expected_t4_overdue = (e - (s + timedelta(days=6))).total_seconds()
    assert breached[1]["overdue_seconds"] == pytest.approx(expected_t4_overdue, abs=5)

    assert content["at_risk"] == [
        {"ticket_number": "TICK-3005", "priority": "P2", "due_at": t5.resolve_due_at.isoformat()}
    ]
    # Sanity: TICK-3004 itself never leaks into at_risk (it's a window
    # breach, not a live due-within-24h one) and TICK-3002 doesn't either.
    assert "TICK-3004" not in [a["ticket_number"] for a in content["at_risk"]]
    assert t2.ticket_number == "TICK-3002"
    assert t4.ticket_number == "TICK-3004"


async def test_management_report_numbers(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Management Report Org")
    db_session.add(OrganizationSettings(organization_id=org.id, ai_enabled=True))
    await db_session.flush()

    a1 = await _alert(db_session, org, rule_name="Rule A", created_at=s + timedelta(days=2))
    a2 = await _alert(db_session, org, rule_name="Rule B", created_at=s + timedelta(days=3))
    await _alert(db_session, org, rule_name="Rule C", created_at=s + timedelta(days=4))
    await _alert(db_session, org, rule_name="Rule D", created_at=s + timedelta(days=5))
    await _alert(db_session, org, rule_name="Rule E", created_at=s + timedelta(days=6))
    await _ack(db_session, org, a1, acked_at=s + timedelta(days=2) + timedelta(minutes=30))
    await _ack(db_session, org, a2, acked_at=s + timedelta(days=3) + timedelta(hours=1))

    await _incident(db_session, org, opened_at=s + timedelta(days=1), severity=EventSeverity.critical, status=IncidentStatus.investigating)
    await _incident(
        db_session, org, opened_at=s + timedelta(days=8), severity=EventSeverity.high,
        status=IncidentStatus.resolved, resolved_at=s + timedelta(days=8, hours=2),
    )

    await _approval(db_session, org, status=ApprovalStatus.pending, created_at=s + timedelta(days=5))
    await _approval(db_session, org, status=ApprovalStatus.approved, created_at=s + timedelta(days=1), reviewed_at=s + timedelta(days=6))
    await _approval(db_session, org, status=ApprovalStatus.rejected, created_at=s + timedelta(days=1), reviewed_at=s + timedelta(days=7))

    agent = await _agent(db_session)
    await _agent_run(db_session, org, agent, started_at=s + timedelta(days=2), tokens_used=1000, cost_usd=0.01)
    await _agent_run(db_session, org, agent, started_at=s + timedelta(days=9), tokens_used=500, cost_usd=0.02)
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await _generate(client, token, report_type="management", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id = resp.json()["id"]

    detail = await client.get(f"{BASE}/{report_id}", headers=auth(token))
    content = detail.json()["content"]

    assert content["kpis"] == {
        "alerts": 5,
        "incidents": 2,
        "mtta_seconds": 2700,  # avg(1800, 3600)
        "mttr_seconds": 7200,
        "open_critical_incidents": 1,
    }
    assert content["approvals"] == {
        "pending": 1,
        "decided": {"approved": 1, "rejected": 1},
    }
    assert content["ai_usage"] == {"runs": 2, "tokens_used": 1500, "cost_usd": 0.03}


async def test_management_report_omits_ai_usage_when_disabled(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="No AI Org")
    db_session.add(OrganizationSettings(organization_id=org.id, ai_enabled=False))
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await _generate(client, token, report_type="management", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id = resp.json()["id"]

    detail = await client.get(f"{BASE}/{report_id}", headers=auth(token))
    content = detail.json()["content"]
    assert "ai_usage" not in content
    assert content["kpis"]["alerts"] == 0


async def test_audit_report_numbers(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Audit Report Org")

    await _audit(db_session, org, action="organization.access_update", actor_type=ActorType.admin, created_at=s + timedelta(days=1), target_type="organization")
    await _audit(db_session, org, action="member.role_change", actor_type=ActorType.admin, created_at=s + timedelta(days=2), target_type="member")
    await _audit(db_session, org, action="device.revoked", actor_type=ActorType.user, created_at=s + timedelta(days=3), target_type="device")
    await _audit(db_session, org, action="approval.decided", actor_type=ActorType.user, created_at=s + timedelta(days=4), target_type="approval")
    await _audit(db_session, org, action="alert.dismiss", actor_type=ActorType.user, created_at=s + timedelta(days=5), target_type="alert")
    await _audit(db_session, org, action="report.generate", actor_type=ActorType.admin, created_at=s + timedelta(days=6), target_type="report")
    await _audit(db_session, org, action="organization.access_update", actor_type=ActorType.admin, created_at=s + timedelta(days=20), target_type="organization")
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await _generate(client, token, report_type="audit", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id = resp.json()["id"]

    detail = await client.get(f"{BASE}/{report_id}", headers=auth(token))
    content = detail.json()["content"]

    assert content["total"] == 7
    assert content["by_action"] == {
        "organization.access_update": 2,
        "member.role_change": 1,
        "device.revoked": 1,
        "approval.decided": 1,
        "alert.dismiss": 1,
        "report.generate": 1,
    }
    assert content["by_actor_type"] == {"admin": 4, "user": 3}

    privileged = content["privileged_actions"]
    assert len(privileged) == 5
    assert [p["action"] for p in privileged] == [
        "organization.access_update",  # s+20d, newest first
        "approval.decided",
        "device.revoked",
        "member.role_change",
        "organization.access_update",  # s+1d, oldest
    ]


# ---------------------------------------------------------------------------
# 2-3. Org isolation and scoping.
# ---------------------------------------------------------------------------


async def test_org_isolation_reports_never_cross_tenant(client, db_session):
    s, e = _window()
    org_a = await make_organization(db_session, name="Isolation Org A")
    org_b = await make_organization(db_session, name="Isolation Org B")

    await _incident(db_session, org_a, opened_at=s + timedelta(days=1), severity=EventSeverity.high, status=IncidentStatus.new)
    await _incident(db_session, org_b, opened_at=s + timedelta(days=1), severity=EventSeverity.high, status=IncidentStatus.new)
    await db_session.commit()

    token_a = await _owner_token(client, db_session, org_a)
    resp = await _generate(client, token_a, report_type="incident", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id_a = resp.json()["id"]

    detail = await client.get(f"{BASE}/{report_id_a}", headers=auth(token_a))
    assert detail.json()["content"]["total"] == 1  # never org_b's incident too

    # org_a's owner cannot generate a report scoped to org_b.
    cross = await _generate(client, token_a, report_type="incident", start=s, end=e, organization_id=org_b.id)
    assert cross.status_code == 404
    assert cross.json()["detail"]["code"] == "report_scope_not_found"

    # org_b's owner cannot read org_a's report by id.
    token_b = await _owner_token(client, db_session, org_b)
    cross_get = await client.get(f"{BASE}/{report_id_a}", headers=auth(token_b))
    assert cross_get.status_code == 404
    assert cross_get.json()["detail"]["code"] == "report_not_found"


async def test_platform_soc_analyst_scoped_to_assigned_organizations(client, db_session):
    s, e = _window()
    org1 = await make_organization(db_session, name="Assigned Org")
    org2 = await make_organization(db_session, name="Unassigned Org")

    await _incident(db_session, org1, opened_at=s + timedelta(days=1), severity=EventSeverity.high, status=IncidentStatus.new)
    await _incident(db_session, org2, opened_at=s + timedelta(days=1), severity=EventSeverity.high, status=IncidentStatus.new)

    psa = await make_admin(
        db_session, email=f"psa-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.platform_soc_analyst,
    )
    db_session.add(SocOrganizationAssignment(admin_id=psa.id, organization_id=org1.id))
    await db_session.commit()

    token = await login(client, psa.email)
    resp = await _generate(client, token, report_type="incident", start=s, end=e)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["organization_id"] == str(org1.id)

    detail = await client.get(f"{BASE}/{body['id']}", headers=auth(token))
    assert detail.json()["content"]["total"] == 1  # org1's incident only

    denied = await _generate(client, token, report_type="incident", start=s, end=e, organization_id=org2.id)
    assert denied.status_code == 404
    assert denied.json()["detail"]["code"] == "report_scope_not_found"


async def test_super_admin_must_choose_organization(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Super Admin Org")
    super_admin = await make_admin(
        db_session, email=f"sa-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.super_admin,
    )
    await db_session.commit()

    token = await login(client, super_admin.email)
    missing = await _generate(client, token, report_type="incident", start=s, end=e)
    assert missing.status_code == 400
    assert missing.json()["detail"]["code"] == "organization_required"

    ok = await _generate(client, token, report_type="incident", start=s, end=e, organization_id=org.id)
    assert ok.status_code == 201, ok.text


# ---------------------------------------------------------------------------
# 4. Access control.
# ---------------------------------------------------------------------------


async def test_role_without_reports_module_is_forbidden(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="No Reports Module Org")
    token = await _user_token(client, db_session, org, UserRole.it_developer)

    resp = await _generate(client, token, report_type="incident", start=s, end=e)
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "module_not_available"


async def test_no_token_is_unauthorized(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="No Token Org")
    resp = await client.post(
        f"{BASE}/generate",
        json={"report_type": "incident", "date_from": s.isoformat(), "date_to": e.isoformat(), "organization_id": str(org.id)},
    )
    assert resp.status_code == 401


async def test_invalid_report_type_is_rejected(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Invalid Type Org")
    token = await _owner_token(client, db_session, org)

    resp = await _generate(client, token, report_type="not_a_real_type", start=s, end=e)
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "invalid_report_type"


async def test_auditor_restricted_to_incident_and_audit_reports(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Auditor Org")
    token = await _user_token(client, db_session, org, UserRole.auditor)

    for denied_type in ("management", "sla"):
        resp = await _generate(client, token, report_type=denied_type, start=s, end=e)
        assert resp.status_code == 403, denied_type
        assert resp.json()["detail"]["code"] == "report_type_not_allowed_for_role"

    for allowed_type in ("incident", "audit"):
        resp = await _generate(client, token, report_type=allowed_type, start=s, end=e)
        assert resp.status_code == 201, (allowed_type, resp.text)


async def test_invalid_time_range_rejected(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Time Range Org")
    token = await _owner_token(client, db_session, org)

    backwards = await _generate(client, token, report_type="incident", start=e, end=s)
    assert backwards.status_code == 400
    assert backwards.json()["detail"]["code"] == "invalid_time_range"

    too_wide = await _generate(client, token, report_type="incident", start=e - timedelta(days=400), end=e)
    assert too_wide.status_code == 400
    assert too_wide.json()["detail"]["code"] == "invalid_time_range"

    both = await _generate(client, token, report_type="incident", start=s, days=30)
    assert both.status_code == 400
    assert both.json()["detail"]["code"] == "invalid_time_range"


# ---------------------------------------------------------------------------
# 5. Snapshot immutability and audit hygiene.
# ---------------------------------------------------------------------------


async def test_report_snapshot_is_immutable(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Snapshot Org")
    await _incident(db_session, org, opened_at=s + timedelta(days=1), severity=EventSeverity.high, status=IncidentStatus.new)
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await _generate(client, token, report_type="incident", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id = resp.json()["id"]

    detail_before = await client.get(f"{BASE}/{report_id}", headers=auth(token))
    assert detail_before.json()["content"]["total"] == 1

    # Data changes after the snapshot was taken.
    await _incident(db_session, org, opened_at=s + timedelta(days=15), severity=EventSeverity.high, status=IncidentStatus.new)
    await db_session.commit()

    detail_after = await client.get(f"{BASE}/{report_id}", headers=auth(token))
    assert detail_after.json()["content"]["total"] == 1  # unchanged -- a snapshot, not a live query


async def test_audit_rows_do_not_contain_report_content(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="Audit Hygiene Org")
    await _incident(db_session, org, opened_at=s + timedelta(days=1), severity=EventSeverity.high, status=IncidentStatus.new)
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await _generate(client, token, report_type="incident", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id = resp.json()["id"]

    csv_resp = await client.get(f"{BASE}/{report_id}/csv", headers=auth(token))
    assert csv_resp.status_code == 200

    rows = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.organization_id == org.id,
                AuditLog.action.in_(["report.generate", "report.export"]),
            )
        )
    ).scalars().all()
    assert len(rows) == 2
    for row in rows:
        assert set(row.details.keys()) <= {"after"}
        assert set(row.details["after"].keys()) <= {"report_type", "period_start", "period_end"}
        # None of the actual numbers (total, open, by_status, ...) leak in.
        assert "total" not in row.details["after"]
        assert "content" not in row.details["after"]


async def test_csv_injection_is_escaped(client, db_session):
    s, e = _window()
    org = await make_organization(db_session, name="CSV Injection Org")
    inc = await _incident(db_session, org, opened_at=s + timedelta(days=1), severity=EventSeverity.medium, status=IncidentStatus.new)
    alert = await _alert(db_session, org, rule_name="=2+2(malicious)", created_at=s + timedelta(days=1))
    await _link(db_session, inc, alert)
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await _generate(client, token, report_type="incident", start=s, end=e)
    assert resp.status_code == 201, resp.text
    report_id = resp.json()["id"]

    csv_resp = await client.get(f"{BASE}/{report_id}/csv", headers=auth(token))
    assert csv_resp.status_code == 200
    assert csv_resp.headers["content-type"].startswith("text/csv")
    text = csv_resp.text

    assert "by_category,'=2+2(malicious),1" in text  # leading quote neutralizes the formula
    assert "by_category,=2+2(malicious),1" not in text  # never the raw, executable form
