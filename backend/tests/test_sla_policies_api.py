"""
S5 (P24) SLA policies: read-only (docs/DECISIONS.md "S5 SLA policies
scope"). No write endpoint exists for sla_policies -- by this
milestone's own prompt, that means a read-only view, not a new edit
endpoint, so these tests only cover GET.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

from app.models import AdminLevel, UserRole

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.helpers import auth, login, make_admin, make_organization, make_user  # noqa: E402

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/sla-policies"


async def _owner_token(client, db_session, org):
    admin = await make_admin(
        db_session, email=f"owner-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.organization_admin,
        organization_id=org.id,
    )
    return await login(client, admin.email)


async def test_owner_sees_the_four_seeded_default_policies(db_session, client):
    from app.tickets import seed_default_sla_policies

    org = await make_organization(db_session, name="SLA Policies Org")
    await seed_default_sla_policies(db_session, org.id)
    await db_session.commit()
    token = await _owner_token(client, db_session, org)

    resp = await client.get(BASE, headers=auth(token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["editable"] is False
    priorities = {row["priority"] for row in body["sla_policies"]}
    assert priorities == {"P1", "P2", "P3", "P4"}


async def test_security_manager_can_read_but_other_roles_cannot(db_session, client):
    from app.tickets import seed_default_sla_policies

    org = await make_organization(db_session, name="SLA Policies Perms Org")
    await seed_default_sla_policies(db_session, org.id)
    await db_session.commit()

    manager = await make_user(db_session, email=f"m-{uuid.uuid4().hex[:8]}@x.io", role=UserRole.security_manager, organization_id=org.id)
    manager_token = await login(client, manager.email)
    resp = await client.get(BASE, headers=auth(manager_token))
    assert resp.status_code == 200, resp.text

    analyst = await make_user(db_session, email=f"a-{uuid.uuid4().hex[:8]}@x.io", role=UserRole.soc_analyst, organization_id=org.id)
    analyst_token = await login(client, analyst.email)
    resp2 = await client.get(BASE, headers=auth(analyst_token))
    assert resp2.status_code == 403


async def test_isolated_by_organization(db_session, client):
    from app.tickets import seed_default_sla_policies

    org_a = await make_organization(db_session, name="SLA Org A")
    org_b = await make_organization(db_session, name="SLA Org B")
    await seed_default_sla_policies(db_session, org_a.id)
    await seed_default_sla_policies(db_session, org_b.id)
    await db_session.commit()

    token_a = await _owner_token(client, db_session, org_a)
    resp = await client.get(BASE, headers=auth(token_a))
    assert resp.status_code == 200
    assert len(resp.json()["sla_policies"]) == 4  # not 8 -- org A's own rows only


async def test_no_write_endpoint_exists(db_session, client):
    org = await make_organization(db_session, name="SLA No Write Org")
    token = await _owner_token(client, db_session, org)
    resp = await client.patch(BASE, json={}, headers=auth(token))
    assert resp.status_code == 405
