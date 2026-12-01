"""
S9 STEP 2 -- the generated route-security matrix (docs/API_CONTRACT.md
"Security", docs/SECURITY.md once S9 STEP 7 writes it).

Built from app.routes at collection time via app.route_audit (the same
classification logic backend/scripts/route_inventory.py's human report
uses, STEP 1), so a newly added route is automatically covered without
anyone remembering to update a hand-written list:

  (a) test_route_requires_auth_401_without_token -- every route NOT
      classified "none" (i.e. "session" or "manual-header") returns
      401 with no Authorization header.
  (b) test_module_gate_matches_get_effective_access -- for a
      representative account per UserRole (+ the organization_admin
      owner) in both soc_mode in_house and managed, every
      require_module(...)-guarded route's response agrees with what
      app.access.get_effective_access() says that account's level is
      (403 module_not_available exactly when blocked, never that code
      when not).
  (c) test_tenant_isolation_for_every_registered_resource_type -- org
      B's token gets 404 for org A's resource id, for every GET-by-id
      route this pass built a fixture for; routes without one print as
      "NOT COVERED" rather than silently passing.
  test_every_unauthenticated_route_is_explicitly_allowlisted -- the
      hard gate: a route that classifies as "none"/"manual-header" and
      ISN'T in app.route_audit.EXPECTED_NO_SESSION_AUTH fails this test
      by name. This is what makes "a new route forgot its auth
      dependency" a CI failure instead of a silent hole.

Design note on (a)/(b) parametrization (why they're shaped differently):
every backend test in this suite pays a full schema create/drop per
test FUNCTION (see conftest.py's db_session fixture docstring -- NullPool,
one event loop per test). (a) is parametrized one test id per route
(roughly 155 of them): cheap per-instance (one HTTP call, no extra DB
writes) and gives an immediately named regression target, which matters
most for a security gate. (b) would be the same number of routes times
5 account kinds times 2 soc_modes if parametrized the same way (on the
order of 1500 schema create/drops) for a check that's cheap to batch
internally -- so (b) parametrizes only by (account kind, soc_mode) (10
instances) and loops every module-gated route inside each, collecting
every mismatch into one assertion so a single run still names every
offending route, just inside one failure message instead of one test
id per route. (c) is a single test for the same reason, plus it needs
two orgs/two logins set up once and reused across every resource type.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.access import get_effective_access
from app.main import app
from app.models import (
    ActorType,
    AdminLevel,
    Alert,
    AlertStatus,
    Approval,
    ApprovalRiskLevel,
    ApprovalStatus,
    Asset,
    DeviceEnrollment,
    EventSeverity,
    EventSource,
    Incident,
    IncidentStatus,
    SecurityEvent,
    SocMode,
    UserRole,
)
from app.route_audit import EXPECTED_NO_SESSION_AUTH, list_routes

from tests.helpers import auth, login, make_admin, make_organization, make_user

# Computed once at collection time from the real, live app -- this is
# what makes the matrix "generated": a route added to any router shows
# up here automatically on the next test run, with no list to update.
ROUTE_ROWS = list_routes(app)

_PATH_PARAM_RE = re.compile(r"\{[^}]+\}")


def _dummy_path(path: str) -> str:
    """Every {param} replaced with a fresh random UUID4 -- safe
    regardless of whether the real param is typed as a UUID or a plain
    string (a plain-string path segment accepts anything), and FastAPI
    resolves every Depends(...) sub-dependency -- including auth --
    before it ever validates path/query/body params for the route's
    own signature (confirmed by reading solve_dependencies() in this
    venv's fastapi/dependencies/utils.py: the `for sub_dependant in
    dependant.dependencies` loop runs to completion, or raises, before
    path_values/query_values/header_values/body are touched at all) --
    so an auth failure fires first no matter what value stands in for
    a path param this test doesn't know the "real" shape of."""
    return _PATH_PARAM_RE.sub(lambda _: str(uuid.uuid4()), path)


async def _hit(client, method: str, path: str, **kwargs):
    return await getattr(client, method.lower())(path, **kwargs)


# ---------------------------------------------------------------------------
# Hard gate: a route with no recognized auth must be explicitly
# allowlisted, or this fails by name. No client/db_session needed --
# pure introspection of the already-computed ROUTE_ROWS.
# ---------------------------------------------------------------------------


def test_every_unauthenticated_route_is_explicitly_allowlisted():
    mismatches = []
    for row in ROUTE_ROWS:
        if row["auth"] in ("none", "manual-header"):
            key = (row["method"], row["path"])
            expected = EXPECTED_NO_SESSION_AUTH.get(key)
            if expected != row["auth"]:
                mismatches.append(
                    f"{row['method']} {row['path']}: classified {row['auth']!r}, "
                    "not in app.route_audit.EXPECTED_NO_SESSION_AUTH (or listed there "
                    "with a different auth value)"
                )
    assert not mismatches, (
        f"{len(mismatches)} route(s) have no recognized auth dependency and are not "
        "explicitly allowlisted. Either this route forgot its auth (fix the route), "
        "or it's deliberately public (add it to EXPECTED_NO_SESSION_AUTH in "
        "app/route_audit.py, after confirming with a human):\n" + "\n".join(mismatches)
    )


# ---------------------------------------------------------------------------
# (a) Every non-public route 401s with no token.
# ---------------------------------------------------------------------------

_AUTH_REQUIRED_ROWS = [r for r in ROUTE_ROWS if r["auth"] != "none"]


@pytest.mark.parametrize(
    "row",
    _AUTH_REQUIRED_ROWS,
    ids=[f"{r['method']}_{r['path']}" for r in _AUTH_REQUIRED_ROWS],
)
async def test_route_requires_auth_401_without_token(client, row):
    path = _dummy_path(row["path"])
    kwargs = {}
    if row["method"] in ("POST", "PUT", "PATCH"):
        kwargs["json"] = {}
    resp = await _hit(client, row["method"], path, **kwargs)
    assert resp.status_code == 401, (
        f"{row['method']} {row['path']} (auth={row['auth']}) returned {resp.status_code} "
        f"with no Authorization header, expected 401: {resp.text[:300]}"
    )


# ---------------------------------------------------------------------------
# (b) Module gate matches get_effective_access, for every
# require_module(...)-guarded route, across every role + the owner, in
# both soc_mode in_house and managed.
# ---------------------------------------------------------------------------

_MODULE_GATED_ROWS = [r for r in ROUTE_ROWS if r["module"] is not None]

# super_admin and platform_soc_analyst are excluded on purpose:
# require_module's own _check() returns early for them ("if
# scope.account_type == 'admin' and scope.role != organization_admin:
# return scope") -- they never go through get_effective_access() at
# all, by design (access.py's own module docstring), so there is no
# (role, module) outcome here to assert for either of them.
_ACCOUNT_KINDS = [
    ("user", UserRole.soc_analyst),
    ("user", UserRole.security_manager),
    ("user", UserRole.it_developer),
    ("user", UserRole.auditor),
    ("admin", AdminLevel.organization_admin),
]
_SOC_MODES = [SocMode.in_house, SocMode.managed]
_B_PARAMS = [(kind, mode) for kind in _ACCOUNT_KINDS for mode in _SOC_MODES]
_B_IDS = [f"{kind[0]}-{kind[1].value}-{mode.value}" for kind, mode in _B_PARAMS]


@pytest.mark.parametrize("kind,soc_mode", _B_PARAMS, ids=_B_IDS)
async def test_module_gate_matches_get_effective_access(client, db_session, kind, soc_mode):
    account_type, role_or_level = kind
    org = await make_organization(db_session, soc_mode=soc_mode, name=f"Matrix Org {uuid.uuid4().hex[:8]}")

    if account_type == "admin":
        account = await make_admin(
            db_session,
            email=f"owner-{uuid.uuid4().hex[:8]}@x.io",
            admin_level=role_or_level,
            organization_id=org.id,
        )
    else:
        account = await make_user(
            db_session,
            email=f"u-{uuid.uuid4().hex[:8]}@x.io",
            role=role_or_level,
            organization_id=org.id,
        )
    token = await login(client, account.email)

    # The oracle: the EXACT function require_module's _check() calls in
    # production. The test independently re-derives "should this be
    # blocked" from its result (not from require_module's own
    # pass/fail logic), so a bug in _check() itself -- e.g. an inverted
    # comparison -- would still be caught.
    access = await get_effective_access(db_session, account, org)
    modules = access["modules"]

    mismatches = []
    for row in _MODULE_GATED_ROWS:
        level = modules.get(row["module"])
        expected_blocked = level is None or (row["write"] and level != "write")

        path = _dummy_path(row["path"])
        kwargs = {"headers": auth(token)}
        if row["method"] in ("POST", "PUT", "PATCH"):
            kwargs["json"] = {}
        resp = await _hit(client, row["method"], path, **kwargs)

        actual_blocked = False
        if resp.status_code == 403:
            try:
                actual_blocked = resp.json().get("detail", {}).get("code") == "module_not_available"
            except Exception:
                actual_blocked = False

        if expected_blocked != actual_blocked:
            mismatches.append(
                f"{row['method']} {row['path']} (module={row['module']}, write={bool(row['write'])}): "
                f"effective level={level!r} -> expected_blocked={expected_blocked}, but got "
                f"status={resp.status_code} body={resp.text[:200]}"
            )

    assert not mismatches, (
        f"{len(mismatches)} route(s) disagree with get_effective_access for account="
        f"{account_type}:{role_or_level.value} soc_mode={soc_mode.value}:\n" + "\n".join(mismatches)
    )


# ---------------------------------------------------------------------------
# (c) Tenant isolation -- org B's token gets 404 for org A's resource id.
# ---------------------------------------------------------------------------


async def _make_incident(client, token, db_session, org):
    inc = Incident(
        organization_id=org.id,
        title="Isolation probe incident",
        severity=EventSeverity.high,
        status=IncidentStatus.new,
        opened_at=datetime.now(timezone.utc),
    )
    db_session.add(inc)
    await db_session.flush()
    return inc.id


async def _make_alert(client, token, db_session, org):
    now = datetime.now(timezone.utc)
    alert = Alert(
        organization_id=org.id,
        rule_name="Isolation probe rule",
        kind="detection",
        severity=EventSeverity.high,
        status=AlertStatus.new,
        title="Isolation probe alert",
        first_seen_at=now,
        last_seen_at=now,
        event_count=1,
        dedup_key=f"isolation-probe:{uuid.uuid4()}",
    )
    db_session.add(alert)
    await db_session.flush()
    return alert.id


async def _make_asset(client, token, db_session, org):
    asset = Asset(
        organization_id=org.id,
        name="Isolation probe asset",
        hostname=f"iso-probe-{uuid.uuid4().hex[:6]}",
        asset_type="server",
        status="active",
    )
    db_session.add(asset)
    await db_session.flush()
    return asset.id


async def _make_device(client, token, db_session, org):
    asset_id = await _make_asset(client, token, db_session, org)
    now = datetime.now(timezone.utc)
    device = DeviceEnrollment(
        organization_id=org.id,
        asset_id=asset_id,
        token_hash=f"iso-hash-{uuid.uuid4().hex}",
        token_prefix="sxe_iso",
        status="enrolled",
        expires_at=now + timedelta(days=1),
        created_by_account_type="admin",
        created_by_account_id=uuid.uuid4(),
        last_heartbeat_at=now,
    )
    db_session.add(device)
    await db_session.flush()
    return device.id


async def _make_event_source(client, token, db_session, org):
    source = EventSource(
        organization_id=org.id,
        name="Isolation probe source",
        source_type="test",
        status="active",
    )
    db_session.add(source)
    await db_session.flush()
    return source.id


async def _make_security_event(client, token, db_session, org):
    source_id = await _make_event_source(client, token, db_session, org)
    event = SecurityEvent(
        organization_id=org.id,
        event_source_id=source_id,
        occurred_at=datetime.now(timezone.utc),
        event_type="isolation_probe",
        severity="info",
        username="isoprobe",
        source_ip="10.9.9.9",
        dedup_hash=uuid.uuid4().hex,
        raw_data={"seed": "isolation-probe"},
        normalized_data={"message": "isolation probe event"},
    )
    db_session.add(event)
    await db_session.flush()
    return event.id


async def _make_approval(client, token, db_session, org):
    approval = Approval(
        organization_id=org.id,
        requested_by_type=ActorType.user,
        action_type="ticket_close",
        action_payload={"note": "isolation probe"},
        risk_level=ApprovalRiskLevel.low,
        status=ApprovalStatus.pending,
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(approval)
    await db_session.flush()
    return approval.id


async def _make_ticket(client, token, db_session, org):
    # Ticket WRITE is gated stricter than the "it_tickets" module alone:
    # app/routers/tickets.py's _require_ticket_soc_write() explicitly
    # limits it to super_admin / an assigned platform_soc_analyst / an
    # in-house org's own soc_analyst -- "Owner/security_manager are
    # read-only (oversight)" per that function's own docstring. The
    # shared isolation-test accounts are security_manager (needed for
    # the approvals fixture, which is the opposite restriction --
    # _decide_gate there allows only security_manager/owner, not
    # soc_analyst), so ticket creation needs its own throwaway
    # soc_analyst in the SAME org instead of the passed-in `token`.
    soc_user = await make_user(
        db_session,
        email=f"iso-ticket-{uuid.uuid4().hex[:8]}@x.io",
        role=UserRole.soc_analyst,
        organization_id=org.id,
    )
    soc_token = await login(client, soc_user.email)
    resp = await client.post(
        "/api/v1/tickets",
        json={"title": "Isolation probe ticket", "organization_id": str(org.id)},
        headers=auth(soc_token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _make_report(client, token, db_session, org):
    resp = await client.post(
        "/api/v1/reports/generate",
        json={"report_type": "incident", "days": 30},
        headers=auth(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# One factory per GET-by-id route this pass covers. Each factory's
# signature is (client, token, db_session, org) -> resource_id, so API-
# driven and direct-ORM fixtures are interchangeable here; which one
# each uses mirrors how the existing test suite already builds that
# model (Incident/Alert/Asset/DeviceEnrollment/EventSource/
# SecurityEvent/Approval: direct ORM, per test_incidents.py/
# test_admin_oversight.py/test_events_access.py/test_stats_overview.py;
# Ticket/Report: the real API, per test_tickets_api.py/test_reports.py
# -- both have enough creation-time business logic, e.g. ticket number
# assignment, that duplicating it here would drift from the real thing).
_ISOLATION_FIXTURES = {
    ("GET", "/api/v1/incidents/{incident_id}"): _make_incident,
    ("GET", "/api/v1/alerts/{alert_id}"): _make_alert,
    ("GET", "/api/v1/assets/{asset_id}"): _make_asset,
    ("GET", "/api/v1/devices/{id}"): _make_device,
    ("GET", "/api/v1/event-sources/{source_id}"): _make_event_source,
    ("GET", "/api/v1/event-sources/{source_id}/keys"): _make_event_source,
    ("GET", "/api/v1/events/{event_id}"): _make_security_event,
    ("GET", "/api/v1/approvals/{approval_id}"): _make_approval,
    ("GET", "/api/v1/tickets/{ticket_id}"): _make_ticket,
    ("GET", "/api/v1/reports/{report_id}"): _make_report,
    ("GET", "/api/v1/reports/{report_id}/csv"): _make_report,
}

# Deliberately excluded -- NOT "not covered" gaps, each has a specific
# reason (see the module docstring's (c) summary and docs/DECISIONS.md
# "S9 Security hardening" for the full reasoning):
#   - admin_organizations.py's 5 /{organization_id}... routes are
#     platform-admin-gated (require_platform_admin/require_super_admin),
#     never reachable by an ordinary organization_admin/user session
#     token at all -- there is no "org B's own token" shape for them.
#     The real analogous risk (platform_soc_analyst's assigned-vs-
#     unassigned organization visibility) is already covered by
#     existing tests (test_assets.py, test_incidents.py, etc).
_ISOLATION_DELIBERATELY_EXCLUDED = {
    ("GET", "/api/v1/admin/organizations/{organization_id}"),
    ("GET", "/api/v1/admin/organizations/{organization_id}/members"),
    ("GET", "/api/v1/admin/organizations/{organization_id}/assets"),
    ("GET", "/api/v1/admin/organizations/{organization_id}/invitations"),
    ("GET", "/api/v1/admin/organizations/{organization_id}/activity"),
}

# Path param names that are opaque single-use TOKENS, not org-owned
# resource ids -- these authenticate themselves (see
# EXPECTED_NO_SESSION_AUTH) and are already excluded from "session"-
# auth routes entirely; listed here only for clarity.
_TOKEN_PARAM_NAMES = {"token"}


def _routes_needing_isolation_check():
    out = []
    for row in ROUTE_ROWS:
        if row["method"] != "GET" or row["auth"] != "session":
            continue
        names = re.findall(r"\{([^}]+)\}", row["path"])
        if not names:
            continue
        if all(n in _TOKEN_PARAM_NAMES for n in names):
            continue
        out.append(row)
    return out


_ISOLATION_CANDIDATE_ROWS = _routes_needing_isolation_check()


async def test_tenant_isolation_for_every_registered_resource_type(client, db_session):
    org_a = await make_organization(db_session, soc_mode=SocMode.in_house, name=f"Isolation Org A {uuid.uuid4().hex[:6]}")
    org_b = await make_organization(db_session, soc_mode=SocMode.in_house, name=f"Isolation Org B {uuid.uuid4().hex[:6]}")
    user_a = await make_user(
        db_session, email=f"iso-a-{uuid.uuid4().hex[:8]}@x.io",
        role=UserRole.security_manager, organization_id=org_a.id,
    )
    user_b = await make_user(
        db_session, email=f"iso-b-{uuid.uuid4().hex[:8]}@x.io",
        role=UserRole.security_manager, organization_id=org_b.id,
    )
    token_a = await login(client, user_a.email)
    token_b = await login(client, user_b.email)

    failures = []
    covered_keys = set()
    for (method, path_pattern), factory in _ISOLATION_FIXTURES.items():
        covered_keys.add((method, path_pattern))
        resource_id = await factory(client, token_a, db_session, org_a)
        real_path = _PATH_PARAM_RE.sub(str(resource_id), path_pattern)

        resp_a = await client.get(real_path, headers=auth(token_a))
        if resp_a.status_code >= 400:
            failures.append(
                f"{method} {path_pattern}: org A's OWN token got {resp_a.status_code} "
                f"({resp_a.text[:200]}) -- the fixture itself may be broken"
            )
            continue

        resp_b = await client.get(real_path, headers=auth(token_b))
        if resp_b.status_code != 404:
            failures.append(
                f"{method} {path_pattern}: org B's token got {resp_b.status_code} for "
                f"org A's resource id, expected 404 ({resp_b.text[:200]})"
            )

    assert not failures, "tenant isolation failures:\n" + "\n".join(failures)

    uncovered = [
        (row["method"], row["path"])
        for row in _ISOLATION_CANDIDATE_ROWS
        if (row["method"], row["path"]) not in covered_keys
        and (row["method"], row["path"]) not in _ISOLATION_DELIBERATELY_EXCLUDED
    ]
    if uncovered:
        print(
            "\nNOT COVERED by tenant-isolation fixtures (needs a fixture added to "
            "_ISOLATION_FIXTURES in this file -- not a security finding by itself, "
            "just an untested gap):"
        )
        for method, path in uncovered:
            print(f"  {method} {path}")
