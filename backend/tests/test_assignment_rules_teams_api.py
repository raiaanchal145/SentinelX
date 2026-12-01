"""
S5 (P24): GET /api/v1/assignment-rules/teams -- the Assignment rules
page's own minimal team picker (id/name only), added because
GET /organization/teams is owner-only and security_manager also needs
to pick a team here. Same owner-or-security_manager gate as the rules
themselves.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

from app.models import AdminLevel, Team, UserRole

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.helpers import auth, login, make_admin, make_organization, make_team, make_user  # noqa: E402

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/assignment-rules/teams"


async def test_owner_and_security_manager_can_list_teams(db_session, client):
    org = await make_organization(db_session, name="Assignment Teams Org")
    await make_team(db_session, organization_id=org.id, name="Blue Team")

    owner = await make_admin(
        db_session, email=f"o-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.organization_admin,
        organization_id=org.id,
    )
    owner_token = await login(client, owner.email)
    resp = await client.get(BASE, headers=auth(owner_token))
    assert resp.status_code == 200, resp.text
    assert [t["name"] for t in resp.json()["teams"]] == ["Blue Team"]

    manager = await make_user(db_session, email=f"m-{uuid.uuid4().hex[:8]}@x.io", role=UserRole.security_manager, organization_id=org.id)
    manager_token = await login(client, manager.email)
    resp2 = await client.get(BASE, headers=auth(manager_token))
    assert resp2.status_code == 200


async def test_other_roles_forbidden(db_session, client):
    org = await make_organization(db_session, name="Assignment Teams Perms Org")
    analyst = await make_user(db_session, email=f"a-{uuid.uuid4().hex[:8]}@x.io", role=UserRole.soc_analyst, organization_id=org.id)
    token = await login(client, analyst.email)
    resp = await client.get(BASE, headers=auth(token))
    assert resp.status_code == 403


async def test_isolated_by_organization(db_session, client):
    org_a = await make_organization(db_session, name="Teams Org A")
    org_b = await make_organization(db_session, name="Teams Org B")
    await make_team(db_session, organization_id=org_a.id, name="Org A Team")
    await make_team(db_session, organization_id=org_b.id, name="Org B Team")

    owner_a = await make_admin(
        db_session, email=f"oa-{uuid.uuid4().hex[:8]}@x.io", admin_level=AdminLevel.organization_admin,
        organization_id=org_a.id,
    )
    token_a = await login(client, owner_a.email)
    resp = await client.get(BASE, headers=auth(token_a))
    assert [t["name"] for t in resp.json()["teams"]] == ["Org A Team"]
