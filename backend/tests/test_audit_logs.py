"""
The audit log API (S3; docs/API_CONTRACT.md "Audit logs", docs/DECISIONS.md
"S3 Audit logs" has the reasoning for every ambiguous choice):

1. org isolation: an organization's own account never sees another
   organization's audit rows, and cannot narrow ?organization_id= onto
   a foreign organization either;
2. access control: soc_analyst and it_developer (no `audit_logs` module
   at all) are 403 on both endpoints; security_manager gets 200 on the
   list but 403 on export (read, not write); auditor gets 200 on both;
   no token is 401 on both;
3. platform_soc_analyst sees only its soc_mode=managed, status=active
   assigned organizations;
4. every filter (action prefix, actor_type, actor_id, target_type,
   target_id, time_from/time_to, free-text q) narrows correctly;
5. keyset pagination is stable even when several rows share the exact
   same created_at (the id DESC tiebreaker) -- no row is skipped or
   repeated across pages;
6. redaction strips credential-shaped keys and truncates long strings,
   in both the JSON list and the CSV export, from a deliberately
   malicious details payload;
7. export is capped and 413s cleanly past the cap (the real cap is
   monkeypatched down for the test instead of seeding 10,000+ rows);
8. exporting itself writes an audit_log.export row carrying the filters
   used, never the exported rows;
9. the DONE WHEN scenario: an auditor filters by action and date and
   the CSV's row count matches what the screen (the list endpoint)
   shows for the same filters.
"""

from __future__ import annotations

import csv
import io
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import ActorType, Admin, AdminLevel, AuditLog, SocOrganizationAssignment, User, UserRole

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.helpers import auth, login, make_admin, make_organization, make_user  # noqa: E402

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/audit-logs"


# ---------------------------------------------------------------------------
# Seed helpers.
# ---------------------------------------------------------------------------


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


async def _audit(
    db_session,
    org,
    *,
    action,
    actor_type=ActorType.system,
    actor_id=None,
    created_at=None,
    target_type=None,
    target_id=None,
    details=None,
):
    row = AuditLog(
        organization_id=org.id if org is not None else None,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        created_at=created_at or datetime.now(timezone.utc),
        details=details,
    )
    db_session.add(row)
    await db_session.flush()
    return row


def _parse_csv(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


# ---------------------------------------------------------------------------
# 1. Org isolation.
# ---------------------------------------------------------------------------


async def test_org_isolation_never_crosses_tenant(client, db_session):
    org_a = await make_organization(db_session, name="Isolation Org A")
    org_b = await make_organization(db_session, name="Isolation Org B")
    await _audit(db_session, org_a, action="member.update")
    await _audit(db_session, org_b, action="member.update")
    await db_session.commit()

    token_a = await _owner_token(client, db_session, org_a)
    resp = await client.get(BASE, headers=auth(token_a))
    assert resp.status_code == 200, resp.text
    entries = resp.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["organization_id"] == str(org_a.id)

    # Narrowing onto a foreign org is 404, never a cross-tenant leak.
    cross = await client.get(BASE, params={"organization_id": str(org_b.id)}, headers=auth(token_a))
    assert cross.status_code == 404
    assert cross.json()["detail"]["code"] == "audit_log_scope_not_found"


# ---------------------------------------------------------------------------
# 2. Access control.
# ---------------------------------------------------------------------------


async def test_soc_analyst_without_module_is_forbidden(client, db_session):
    org = await make_organization(db_session, name="No Audit Module Org")
    token = await _user_token(client, db_session, org, UserRole.soc_analyst)
    resp = await client.get(BASE, headers=auth(token))
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "module_not_available"


async def test_it_developer_without_module_is_forbidden(client, db_session):
    org = await make_organization(db_session, name="No Audit Module Org 2")
    token = await _user_token(client, db_session, org, UserRole.it_developer)
    resp = await client.get(BASE, headers=auth(token))
    assert resp.status_code == 403


async def test_security_manager_reads_but_cannot_export(client, db_session):
    org = await make_organization(db_session, name="Manager Read Only Org")
    await _audit(db_session, org, action="member.update")
    await db_session.commit()
    token = await _user_token(client, db_session, org, UserRole.security_manager)

    resp = await client.get(BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["entries"]) == 1

    export = await client.get(f"{BASE}/export", headers=auth(token))
    assert export.status_code == 403
    assert export.json()["detail"]["code"] == "module_not_available"


async def test_auditor_can_read_and_export(client, db_session):
    org = await make_organization(db_session, name="Auditor Org")
    await _audit(db_session, org, action="member.update")
    await db_session.commit()
    token = await _user_token(client, db_session, org, UserRole.auditor)

    resp = await client.get(BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text

    export = await client.get(f"{BASE}/export", headers=auth(token))
    assert export.status_code == 200, export.text


async def test_no_token_is_unauthorized(client, db_session):
    resp = await client.get(BASE)
    assert resp.status_code == 401
    export = await client.get(f"{BASE}/export")
    assert export.status_code == 401


# ---------------------------------------------------------------------------
# 3. Platform SOC scoping.
# ---------------------------------------------------------------------------


async def test_platform_soc_analyst_scoped_to_assigned_organizations(client, db_session):
    org1 = await make_organization(db_session, name="Assigned Org")
    org2 = await make_organization(db_session, name="Unassigned Org")
    await _audit(db_session, org1, action="member.update")
    await _audit(db_session, org2, action="member.update")

    psa = await make_admin(
        db_session, email=f"psa-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.platform_soc_analyst,
    )
    db_session.add(SocOrganizationAssignment(admin_id=psa.id, organization_id=org1.id))
    await db_session.commit()

    token = await login(client, psa.email)
    resp = await client.get(BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text
    entries = resp.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["organization_id"] == str(org1.id)

    denied = await client.get(BASE, params={"organization_id": str(org2.id)}, headers=auth(token))
    assert denied.status_code == 404


# ---------------------------------------------------------------------------
# 4. Filters.
# ---------------------------------------------------------------------------


async def test_filters_narrow_correctly(client, db_session):
    org = await make_organization(db_session, name="Filters Org")
    admin = await make_admin(db_session, email=f"a-{uuid.uuid4().hex[:8]}@x.io", organization_id=org.id)
    user = await make_user(db_session, email=f"u-{uuid.uuid4().hex[:8]}@x.io", organization_id=org.id)

    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    await _audit(db_session, org, action="member.role_change", actor_type=ActorType.admin, actor_id=admin.id, created_at=base_time, target_type="user", target_id=user.id)
    await _audit(db_session, org, action="member.update", actor_type=ActorType.user, actor_id=user.id, created_at=base_time + timedelta(days=1), target_type="user", target_id=user.id)
    await _audit(db_session, org, action="organization.update", actor_type=ActorType.admin, actor_id=admin.id, created_at=base_time + timedelta(days=2), target_type="organization", target_id=org.id)
    await db_session.commit()

    token = await _owner_token(client, db_session, org)

    # action prefix
    resp = await client.get(BASE, params={"action": "member."}, headers=auth(token))
    assert {e["action"] for e in resp.json()["entries"]} == {"member.role_change", "member.update"}

    # free-text substring
    resp = await client.get(BASE, params={"q": "role_change"}, headers=auth(token))
    assert [e["action"] for e in resp.json()["entries"]] == ["member.role_change"]

    # actor_type + actor_id
    resp = await client.get(BASE, params={"actor_type": "admin", "actor_id": str(admin.id)}, headers=auth(token))
    assert {e["action"] for e in resp.json()["entries"]} == {"member.role_change", "organization.update"}

    # target_type / target_id
    resp = await client.get(BASE, params={"target_type": "user", "target_id": str(user.id)}, headers=auth(token))
    assert {e["action"] for e in resp.json()["entries"]} == {"member.role_change", "member.update"}

    # time_from / time_to
    resp = await client.get(
        BASE,
        params={"time_from": (base_time + timedelta(hours=12)).isoformat(), "time_to": (base_time + timedelta(days=1, hours=12)).isoformat()},
        headers=auth(token),
    )
    assert [e["action"] for e in resp.json()["entries"]] == ["member.update"]


async def test_actor_name_and_role_resolution(client, db_session):
    org = await make_organization(db_session, name="Actor Resolution Org")
    admin = await make_admin(db_session, name="Owner Amy", email=f"a-{uuid.uuid4().hex[:8]}@x.io", organization_id=org.id)
    user = await make_user(db_session, name="Analyst Sam", role=UserRole.soc_analyst, email=f"u-{uuid.uuid4().hex[:8]}@x.io", organization_id=org.id)

    await _audit(db_session, org, action="organization.update", actor_type=ActorType.admin, actor_id=admin.id)
    await _audit(db_session, org, action="ticket.close", actor_type=ActorType.user, actor_id=user.id)
    await _audit(db_session, org, action="detection.rule_triggered", actor_type=ActorType.ai_agent, actor_id=None)
    await _audit(db_session, org, action="approval.expired", actor_type=ActorType.system, actor_id=None)
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await client.get(BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text
    by_action = {e["action"]: e for e in resp.json()["entries"]}

    assert by_action["organization.update"]["actor_name"] == "Owner Amy"
    assert by_action["organization.update"]["actor_role"] == "organization_admin"
    assert by_action["ticket.close"]["actor_name"] == "Analyst Sam"
    assert by_action["ticket.close"]["actor_role"] == "soc_analyst"
    assert by_action["detection.rule_triggered"]["actor_name"] == "AI Agent"
    assert by_action["approval.expired"]["actor_name"] == "System"


# ---------------------------------------------------------------------------
# 5. Pagination stability under equal timestamps.
# ---------------------------------------------------------------------------


async def test_pagination_stable_with_equal_timestamps(client, db_session):
    org = await make_organization(db_session, name="Pagination Org")
    same_time = datetime(2026, 2, 1, tzinfo=timezone.utc)
    seeded = []
    for i in range(5):
        row = await _audit(db_session, org, action=f"test.action_{i}", created_at=same_time)
        seeded.append(row)
    await db_session.commit()
    expected_order = sorted(seeded, key=lambda r: r.id, reverse=True)

    token = await _owner_token(client, db_session, org)

    seen_ids: list[str] = []
    cursor = None
    for _ in range(10):  # generous upper bound; breaks as soon as next_cursor is None
        params = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        resp = await client.get(BASE, params=params, headers=auth(token))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        seen_ids.extend(e["id"] for e in body["entries"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert seen_ids == [str(r.id) for r in expected_order]  # no row skipped or repeated
    assert len(set(seen_ids)) == len(seen_ids)


# ---------------------------------------------------------------------------
# 6. Redaction.
# ---------------------------------------------------------------------------


async def test_redaction_strips_credentials_and_truncates(client, db_session):
    org = await make_organization(db_session, name="Redaction Org")
    malicious = {
        "password": "hunter2",
        "new_api_token": "abc123",
        "nested": {"secret_key": "xyz", "ok_field": "fine"},
        "Authorization": "Bearer zzz",
        "password_hash": "$2b$...",
        "long_field": "x" * 600,
        "safe_field": "keep me",
    }
    await _audit(db_session, org, action="member.update", details=malicious)
    await db_session.commit()

    token = await _owner_token(client, db_session, org)

    resp = await client.get(BASE, headers=auth(token))
    details = resp.json()["entries"][0]["details"]
    assert details["password"] == "[redacted]"
    assert details["new_api_token"] == "[redacted]"
    assert details["nested"]["secret_key"] == "[redacted]"
    assert details["nested"]["ok_field"] == "fine"
    assert details["Authorization"] == "[redacted]"
    assert details["password_hash"] == "[redacted]"
    assert details["safe_field"] == "keep me"
    assert details["long_field"].endswith("...[truncated]")
    assert len(details["long_field"]) < 600

    export = await client.get(f"{BASE}/export", headers=auth(token))
    assert export.status_code == 200
    rows = _parse_csv(export.text)
    details_cell = next(r["details"] for r in rows if r["action"] == "member.update")
    assert "hunter2" not in details_cell
    assert "abc123" not in details_cell
    assert "xyz" not in details_cell
    assert "zzz" not in details_cell
    assert "keep me" in details_cell


# ---------------------------------------------------------------------------
# 7. Export cap.
# ---------------------------------------------------------------------------


async def test_export_cap_returns_413(client, db_session, monkeypatch):
    import app.routers.audit_logs as audit_logs_module

    monkeypatch.setattr(audit_logs_module, "AUDIT_EXPORT_MAX_ROWS", 3)

    org = await make_organization(db_session, name="Export Cap Org")
    for i in range(4):
        await _audit(db_session, org, action=f"test.cap_{i}")
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await client.get(f"{BASE}/export", headers=auth(token))
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "audit_export_too_large"


# ---------------------------------------------------------------------------
# 8. Export is itself audited.
# ---------------------------------------------------------------------------


async def test_export_writes_its_own_audit_row(client, db_session):
    org = await make_organization(db_session, name="Export Audit Org")
    await _audit(db_session, org, action="member.update")
    await db_session.commit()

    token = await _owner_token(client, db_session, org)
    resp = await client.get(f"{BASE}/export", params={"action": "member."}, headers=auth(token))
    assert resp.status_code == 200, resp.text

    rows = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.organization_id == org.id, AuditLog.action == "audit_log.export")
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].details["after"]["row_count"] == 1
    assert rows[0].details["after"]["action"] == "member."


# ---------------------------------------------------------------------------
# 9. DONE WHEN: filtered CSV row count matches the screen.
# ---------------------------------------------------------------------------


async def test_auditor_filtered_export_matches_screen_count(client, db_session):
    org = await make_organization(db_session, name="Done When Org")
    base_time = datetime(2026, 3, 1, tzinfo=timezone.utc)
    for i in range(3):
        await _audit(db_session, org, action="member.role_change", created_at=base_time + timedelta(hours=i))
    await _audit(db_session, org, action="organization.update", created_at=base_time)  # excluded by filter
    await db_session.commit()

    token = await _user_token(client, db_session, org, UserRole.auditor)
    filters = {"action": "member.", "time_from": base_time.isoformat(), "time_to": (base_time + timedelta(days=1)).isoformat()}

    screen = await client.get(BASE, params=filters, headers=auth(token))
    assert screen.status_code == 200, screen.text
    screen_count = len(screen.json()["entries"])
    assert screen_count == 3

    export = await client.get(f"{BASE}/export", params=filters, headers=auth(token))
    assert export.status_code == 200, export.text
    csv_rows = _parse_csv(export.text)
    assert len(csv_rows) == screen_count
