"""
S9 STEP 4 (HTTP hardening) regression tests.

Covers the gaps found and fixed against the STEP 4 prompt text:
  - login-2fa code guessing had no attempt cap (now MAX_2FA_ATTEMPTS)
  - password-reset code guessing had no attempt cap (now MAX_RESET_ATTEMPTS)
  - forgot-password had no rate limiting at all (now per-email + per-IP)
  - login had no per-IP throttle, only per-account lockout (now both)
  - accept_invitation minted a session-less, unrevokable token (now goes
    through the same _create_user_session path as every other login)
  - invite-accept had no rate limiting (now a light per-IP throttle)
  - the security-headers middleware was missing Permissions-Policy and
    a prod-only Strict-Transport-Security, and used a referrer policy
    that still leaked the origin cross-site
  - no endpoint enforced a generic request-body-size cap

invite-accept already had single-use + expiring tokens before this step
(covered by tests/test_invitations_public.py) -- not re-tested here.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import Invitation, Session
from app.security import generate_invitation_token
from tests.helpers import TEST_PASSWORD, auth, login, make_organization, make_user

AUTH_BASE = "/api/v1/auth"
PROFILE_BASE = "/api/v1/profile"
INVITATIONS_BASE = "/api/v1/invitations"


async def _seed_invitation(db_session, *, organization_id, email, kind="member", role=None):
    raw_token, token_hash = generate_invitation_token()
    invitation = Invitation(
        organization_id=organization_id, email=email, kind=kind, role=role,
        token_hash=token_hash, status="pending",
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db_session.add(invitation)
    await db_session.commit()
    await db_session.refresh(invitation)
    return raw_token


async def _enable_2fa(client, db_session, token, user):
    res_send = await client.post(f"{PROFILE_BASE}/2fa/send-code", headers=auth(token))
    assert res_send.status_code == 200
    await db_session.refresh(user)
    res_toggle = await client.post(
        f"{PROFILE_BASE}/2fa/toggle",
        json={"enable": True, "code": user.two_factor_code},
        headers=auth(token),
    )
    assert res_toggle.status_code == 200


async def test_login_2fa_code_is_invalidated_after_max_attempts(client, db_session):
    org = await make_organization(db_session)
    user = await make_user(db_session, email="dana@example.com", organization_id=org.id)
    token = await login(client, user.email)
    await _enable_2fa(client, db_session, token, user)

    res_login = await client.post(AUTH_BASE + "/login", json={"email": user.email, "password": TEST_PASSWORD})
    assert res_login.status_code == 200
    temp_token = res_login.json()["temp_token"]

    await db_session.refresh(user)
    real_code = user.two_factor_code
    assert real_code is not None

    # 5 wrong guesses (MAX_2FA_ATTEMPTS) -- all 400s, code still "alive"
    # from the client's point of view until the cap trips.
    for _ in range(5):
        resp = await client.post(
            AUTH_BASE + "/login-2fa", json={"temp_token": temp_token, "code": "000000"}
        )
        assert resp.status_code == 400

    # The 6th call, even with the genuinely correct code, must now be
    # refused -- the cap invalidated the code, not just the 6th guess.
    resp = await client.post(
        AUTH_BASE + "/login-2fa", json={"temp_token": temp_token, "code": real_code}
    )
    assert resp.status_code == 400
    assert "Too many incorrect codes" in resp.json()["detail"]

    await db_session.refresh(user)
    assert user.two_factor_code is None


async def test_reset_password_code_is_invalidated_after_max_attempts(client, db_session):
    org = await make_organization(db_session)
    user = await make_user(db_session, email="erin@example.com", organization_id=org.id)

    res_forgot = await client.post(AUTH_BASE + "/forgot-password", json={"email": user.email})
    assert res_forgot.status_code == 200

    await db_session.refresh(user)
    real_code = user.password_reset_code
    assert real_code is not None

    for _ in range(5):
        resp = await client.post(
            AUTH_BASE + "/reset-password",
            json={"email": user.email, "code": "000000", "new_password": "irrelevant1"},
        )
        assert resp.status_code == 400

    resp = await client.post(
        AUTH_BASE + "/reset-password",
        json={"email": user.email, "code": real_code, "new_password": "brand-new-pw1"},
    )
    assert resp.status_code == 400
    assert "Too many incorrect codes" in resp.json()["detail"]

    await db_session.refresh(user)
    assert user.password_reset_code is None


async def test_forgot_password_is_throttled_per_email(client, db_session):
    org = await make_organization(db_session)
    user = await make_user(db_session, email="frank@example.com", organization_id=org.id)

    res_first = await client.post(AUTH_BASE + "/forgot-password", json={"email": user.email})
    assert res_first.status_code == 200
    await db_session.refresh(user)
    first_code = user.password_reset_code
    assert first_code is not None

    # Immediate second call: throttled, so it must NOT rotate the code
    # (the only externally-observable proof, since the response body is
    # the same generic message either way by design).
    res_second = await client.post(AUTH_BASE + "/forgot-password", json={"email": user.email})
    assert res_second.status_code == 200
    await db_session.refresh(user)
    assert user.password_reset_code == first_code


async def test_login_is_throttled_per_ip_across_different_accounts(client, db_session):
    org = await make_organization(db_session)
    users = [
        await make_user(db_session, email=f"spray-{i}@example.com", organization_id=org.id)
        for i in range(11)
    ]
    spray_ip = {"X-Forwarded-For": "203.0.113.55"}

    statuses = []
    for user in users:
        resp = await client.post(
            AUTH_BASE + "/login",
            json={"email": user.email, "password": "definitely-wrong"},
            headers=spray_ip,
        )
        statuses.append(resp.status_code)

    # Every one of these is a different account with exactly one bad
    # guess, so the per-account (3-strikes) lockout never fires -- only
    # the per-IP cap (MAX_LOGIN_FAILURES_PER_IP = 10) can catch this
    # pattern, and it must do so by the 11th attempt from this IP.
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429


async def test_accept_invitation_creates_a_revocable_session(client, db_session):
    org = await make_organization(db_session)
    raw_token = await _seed_invitation(db_session, organization_id=org.id, email="grace@example.com")

    resp = await client.post(
        INVITATIONS_BASE + "/accept",
        json={"token": raw_token, "full_name": "Grace Hopper", "password": "a-real-password1"},
    )
    assert resp.status_code == 200
    account_id = resp.json()["user"]["id"]

    sessions = (
        await db_session.execute(select(Session).where(Session.account_id == account_id))
    ).scalars().all()
    assert len(sessions) == 1
    assert sessions[0].revoked_at is None


async def test_accept_invitation_is_throttled_per_ip(client, db_session):
    org = await make_organization(db_session)
    raw_token = await _seed_invitation(db_session, organization_id=org.id, email="henry@example.com")
    spray_ip = {"X-Forwarded-For": "203.0.113.90"}

    # A bogus token first, from the same IP, immediately followed by the
    # real accept -- the throttle keys on IP alone (there's no account
    # yet to key on), so the second call must be rejected with 429
    # before it ever reaches token validation.
    await client.post(
        INVITATIONS_BASE + "/accept",
        json={"token": "not-a-real-token", "full_name": "Henry Ford", "password": "a-real-password1"},
        headers=spray_ip,
    )
    resp = await client.post(
        INVITATIONS_BASE + "/accept",
        json={"token": raw_token, "full_name": "Henry Ford", "password": "a-real-password1"},
        headers=spray_ip,
    )
    assert resp.status_code == 429


async def test_oversized_request_body_is_rejected(client, db_session):
    org = await make_organization(db_session)
    user = await make_user(db_session, email="iris@example.com", organization_id=org.id)
    token = await login(client, user.email)

    oversized_name = "x" * (1_048_576 + 1)
    resp = await client.put(
        f"{PROFILE_BASE}", json={"name": oversized_name}, headers=auth(token)
    )
    assert resp.status_code == 413


async def test_security_headers_present(client):
    resp = await client.get("/api/v1/health")
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert "geolocation=()" in resp.headers["permissions-policy"]
    assert resp.headers["x-content-type-options"] == "nosniff"
    # ENV=dev in the test settings -- HSTS must stay absent so a dev
    # box (serving plain http://localhost) is never told to force https.
    assert "strict-transport-security" not in resp.headers
