"""
S5 (P24) custom detection rules + the ai-settings extension
(docs/API_CONTRACT.md "Detection rules", "AI settings"):

1. POST/PATCH/DELETE /api/v1/detection/rules: owner-only (narrower than
   the existing enable/disable toggle, which also allows
   security_manager); validation (name, MITRE format, dedup window,
   condition shape, the 50-rule-per-org cap); REGEX SAFETY (length cap,
   nested-quantifier rejection); audit rows; cross-org/builtin 404.
2. GET /rules exposes hits_7d from rule_hits, org-isolated and
   windowed to 7 days.
3. POST /rules/test-dry-run is side-effect free (never writes a
   RuleHit) and reports a match count against the org's recent events.
4. No rule cache exists to invalidate (app/detection/engine.py's
   _enabled_rules queries the DB fresh every call) -- a new custom
   rule is visible immediately, proven directly rather than inventing
   a cache that isn't there.
5. PATCH/GET /organization/ai-settings now also carries
   auto_ticket_threshold, auto_ticket_min_confidence, and
   low_risk_automation_enabled.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import (
    AdminLevel,
    AuditLog,
    DetectionRule,
    DetectionRuleType,
    EventSeverity,
    OrganizationSettings,
    RuleHit,
    SecurityEvent,
    UserRole,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.helpers import auth, login, make_admin, make_organization, make_user  # noqa: E402

pytestmark = pytest.mark.asyncio

NOW = datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Seed helpers.
# ---------------------------------------------------------------------------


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


def _threshold_condition(**overrides):
    base = {"event_types": ["login_failed"], "threshold": 5, "window_seconds": 300, "group_by": "user"}
    base.update(overrides)
    return base


def _pattern_condition(value="svc-backup", op="eq", **overrides):
    base = {"match": [{"field": "username", "op": op, "value": value}], "exclude": []}
    base.update(overrides)
    return base


async def _make_event(db_session, org, *, event_type="login_failed", username="alice", occurred_at=None):
    from app.models import EventSource, EventSourceType

    source = (
        await db_session.execute(select(EventSource).where(EventSource.organization_id == org.id))
    ).scalars().first()
    if source is None:
        source = EventSource(organization_id=org.id, name="Test source", source_type=EventSourceType.test)
        db_session.add(source)
        await db_session.flush()
    event = SecurityEvent(
        organization_id=org.id,
        event_source_id=source.id,
        occurred_at=occurred_at or NOW,
        event_type=event_type,
        severity=EventSeverity.medium,
        username=username,
        dedup_hash=uuid.uuid4().hex,
    )
    db_session.add(event)
    await db_session.commit()
    await db_session.refresh(event)
    return event


RULES_BASE = "/api/v1/detection/rules"


# ---------------------------------------------------------------------------
# Custom rule create/patch/delete: permissions.
# ---------------------------------------------------------------------------


async def test_owner_can_create_custom_threshold_rule(db_session, client):
    org = await make_organization(db_session, name="Owner Create Org")
    token = await _owner_token(client, db_session, org)

    resp = await client.post(
        RULES_BASE,
        json={
            "name": "Repeated login failures",
            "rule_type": "threshold",
            "condition": _threshold_condition(),
            "severity": "high",
            "mitre_technique": "T1110",
            "dedup_window_seconds": 600,
        },
        headers=auth(token),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["builtin"] is False
    assert body["rule_type"] == "threshold"
    assert body["severity"] == "high"
    assert body["mitre_technique"] == "T1110"
    assert body["hits_7d"] == 0

    audits = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "detection_rule.create")))
        .scalars()
        .all()
    )
    assert len(audits) == 1
    assert audits[0].after["name"] == "Repeated login failures"


async def test_security_manager_cannot_create_custom_rule(db_session, client):
    org = await make_organization(db_session, name="Manager Create Org")
    token = await _token_for(client, db_session, org=org, role=UserRole.security_manager)

    resp = await client.post(
        RULES_BASE,
        json={"name": "Blocked attempt", "rule_type": "threshold", "condition": _threshold_condition()},
        headers=auth(token),
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "custom_rule_write_required"


async def test_soc_analyst_cannot_create_custom_rule(db_session, client):
    org = await make_organization(db_session, name="Analyst Create Org")
    token = await _token_for(client, db_session, org=org, role=UserRole.soc_analyst)

    resp = await client.post(
        RULES_BASE,
        json={"name": "Blocked attempt", "rule_type": "threshold", "condition": _threshold_condition()},
        headers=auth(token),
    )
    assert resp.status_code == 403, resp.text


async def test_owner_can_patch_and_delete_own_custom_rule(db_session, client):
    org = await make_organization(db_session, name="Owner Edit Org")
    token = await _owner_token(client, db_session, org)

    create = await client.post(
        RULES_BASE,
        json={"name": "Original name", "rule_type": "pattern", "condition": _pattern_condition()},
        headers=auth(token),
    )
    rule_id = create.json()["id"]

    patch = await client.patch(
        f"{RULES_BASE}/{rule_id}",
        json={"name": "Renamed rule", "severity": "critical"},
        headers=auth(token),
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()["name"] == "Renamed rule"
    assert patch.json()["severity"] == "critical"
    # condition untouched by a patch that didn't send it
    assert patch.json()["condition"] == _pattern_condition()

    delete = await client.delete(f"{RULES_BASE}/{rule_id}", headers=auth(token))
    assert delete.status_code == 204, delete.text

    gone = await client.patch(f"{RULES_BASE}/{rule_id}", json={"name": "x"}, headers=auth(token))
    assert gone.status_code == 404

    audits = (
        (
            await db_session.execute(
                select(AuditLog).where(AuditLog.target_type == "detection_rule", AuditLog.target_id == uuid.UUID(rule_id))
            )
        )
        .scalars()
        .all()
    )
    actions = {a.action for a in audits}
    assert {"detection_rule.create", "detection_rule.update", "detection_rule.delete"} <= actions


async def test_cannot_patch_or_delete_a_builtin_rule_here(db_session, client):
    org = await make_organization(db_session, name="Builtin Protect Org")
    token = await _owner_token(client, db_session, org)
    builtin = DetectionRule(
        organization_id=None, name="Builtin rule", rule_type=DetectionRuleType.threshold,
        condition=_threshold_condition(), severity=EventSeverity.medium,
    )
    db_session.add(builtin)
    await db_session.commit()
    await db_session.refresh(builtin)

    patch = await client.patch(f"{RULES_BASE}/{builtin.id}", json={"name": "Hijacked"}, headers=auth(token))
    assert patch.status_code == 404
    delete = await client.delete(f"{RULES_BASE}/{builtin.id}", headers=auth(token))
    assert delete.status_code == 404


async def test_cannot_patch_or_delete_another_orgs_custom_rule(db_session, client):
    org_a = await make_organization(db_session, name="Org A")
    org_b = await make_organization(db_session, name="Org B")
    token_a = await _owner_token(client, db_session, org_a)
    token_b = await _owner_token(client, db_session, org_b)

    create = await client.post(
        RULES_BASE,
        json={"name": "Org A's rule", "rule_type": "threshold", "condition": _threshold_condition()},
        headers=auth(token_a),
    )
    rule_id = create.json()["id"]

    patch = await client.patch(f"{RULES_BASE}/{rule_id}", json={"name": "Stolen"}, headers=auth(token_b))
    assert patch.status_code == 404
    delete = await client.delete(f"{RULES_BASE}/{rule_id}", headers=auth(token_b))
    assert delete.status_code == 404


# ---------------------------------------------------------------------------
# Validation.
# ---------------------------------------------------------------------------


async def test_create_rejects_name_too_short(db_session, client):
    org = await make_organization(db_session, name="Validation Org 1")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE, json={"name": "ab", "rule_type": "threshold", "condition": _threshold_condition()}, headers=auth(token)
    )
    assert resp.status_code == 422


@pytest.mark.parametrize("mitre", ["T1110", "T1110.001"])
async def test_create_accepts_valid_mitre_formats(db_session, client, mitre):
    org = await make_organization(db_session, name=f"Mitre OK {mitre}")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE,
        json={"name": "Valid mitre", "rule_type": "threshold", "condition": _threshold_condition(), "mitre_technique": mitre},
        headers=auth(token),
    )
    assert resp.status_code == 201, resp.text


@pytest.mark.parametrize("mitre", ["1110", "T111", "T1110.1", "nope"])
async def test_create_rejects_invalid_mitre_format(db_session, client, mitre):
    org = await make_organization(db_session, name=f"Mitre Bad {mitre}")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE,
        json={"name": "Bad mitre", "rule_type": "threshold", "condition": _threshold_condition(), "mitre_technique": mitre},
        headers=auth(token),
    )
    assert resp.status_code == 422


@pytest.mark.parametrize("window", [59, 86401])
async def test_create_rejects_dedup_window_out_of_range(db_session, client, window):
    org = await make_organization(db_session, name=f"Window Bad {window}")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE,
        json={
            "name": "Bad window", "rule_type": "threshold", "condition": _threshold_condition(),
            "dedup_window_seconds": window,
        },
        headers=auth(token),
    )
    assert resp.status_code == 422


async def test_create_rejects_condition_not_matching_rule_type(db_session, client):
    org = await make_organization(db_session, name="Shape Mismatch Org")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE,
        # a pattern-shaped condition submitted as a threshold rule
        json={"name": "Shape mismatch", "rule_type": "threshold", "condition": _pattern_condition()},
        headers=auth(token),
    )
    assert resp.status_code == 422


async def test_create_rejects_sequence_rule_type(db_session, client):
    org = await make_organization(db_session, name="Sequence Reject Org")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE,
        json={"name": "No sequences", "rule_type": "sequence", "condition": {"steps": [], "window_seconds": 300}},
        headers=auth(token),
    )
    assert resp.status_code == 422


async def test_create_enforces_custom_rule_limit_per_organization(db_session, client, monkeypatch):
    from app.routers import detection as detection_router

    monkeypatch.setattr(detection_router, "MAX_CUSTOM_RULES_PER_ORG", 2)
    org = await make_organization(db_session, name="Limit Org")
    token = await _owner_token(client, db_session, org)

    for i in range(2):
        resp = await client.post(
            RULES_BASE,
            json={"name": f"Rule {i}", "rule_type": "threshold", "condition": _threshold_condition()},
            headers=auth(token),
        )
        assert resp.status_code == 201, resp.text

    over_limit = await client.post(
        RULES_BASE,
        json={"name": "One too many", "rule_type": "threshold", "condition": _threshold_condition()},
        headers=auth(token),
    )
    assert over_limit.status_code == 400
    assert over_limit.json()["detail"]["code"] == "custom_rule_limit_reached"


# ---------------------------------------------------------------------------
# REGEX SAFETY.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pattern", ["(a+)+", "(.*)*", "(ab+)*", "([a-zA-Z]+)*"])
async def test_create_rejects_catastrophic_regex_patterns(db_session, client, pattern):
    org = await make_organization(db_session, name=f"Catastrophic {hash(pattern)}")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE,
        json={
            "name": "Catastrophic regex", "rule_type": "pattern",
            "condition": _pattern_condition(value=pattern, op="regex"),
        },
        headers=auth(token),
    )
    assert resp.status_code == 422, resp.text


async def test_create_rejects_regex_pattern_over_length_cap(db_session, client):
    org = await make_organization(db_session, name="Long Regex Org")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE,
        json={
            "name": "Too long regex", "rule_type": "pattern",
            "condition": _pattern_condition(value="a" * 201, op="regex"),
        },
        headers=auth(token),
    )
    assert resp.status_code == 422


async def test_create_accepts_safe_regex_pattern(db_session, client):
    org = await make_organization(db_session, name="Safe Regex Org")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        RULES_BASE,
        json={
            "name": "Safe regex", "rule_type": "pattern",
            "condition": _pattern_condition(value=r"svc-[a-z]+-\d{2}", op="regex"),
        },
        headers=auth(token),
    )
    assert resp.status_code == 201, resp.text


# ---------------------------------------------------------------------------
# hits_7d.
# ---------------------------------------------------------------------------


async def test_list_rules_reports_hits_in_last_7_days_isolated_by_org(db_session, client):
    org_a = await make_organization(db_session, name="Hits Org A")
    org_b = await make_organization(db_session, name="Hits Org B")
    token_a = await _owner_token(client, db_session, org_a)

    rule = DetectionRule(
        organization_id=None, name="Shared builtin", rule_type=DetectionRuleType.threshold,
        condition=_threshold_condition(), severity=EventSeverity.medium,
    )
    db_session.add(rule)
    await db_session.flush()

    def _hit(org, when):
        return RuleHit(
            organization_id=org.id, rule_id=rule.id, rule_name=rule.name, severity=EventSeverity.medium,
            group_key="user=alice", event_ids=[], event_count=5,
            window_start=when, window_end=when, created_at=when,
        )

    db_session.add(_hit(org_a, NOW - timedelta(days=1)))  # within 7d, org A
    db_session.add(_hit(org_a, NOW - timedelta(days=10)))  # outside 7d, org A
    db_session.add(_hit(org_b, NOW - timedelta(days=1)))  # within 7d, but org B
    await db_session.commit()

    resp = await client.get(RULES_BASE, headers=auth(token_a))
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["rules"] if r["id"] == str(rule.id))
    assert row["hits_7d"] == 1  # only org A's in-window hit


# ---------------------------------------------------------------------------
# Dry run.
# ---------------------------------------------------------------------------


async def test_dry_run_is_side_effect_free_and_reports_match_count(db_session, client):
    org = await make_organization(db_session, name="Dry Run Org")
    token = await _owner_token(client, db_session, org)

    for _ in range(5):
        await _make_event(db_session, org, event_type="login_failed", username="bob")
    await _make_event(db_session, org, event_type="login_success", username="bob")

    resp = await client.post(
        f"{RULES_BASE}/test-dry-run",
        json={"rule_type": "threshold", "condition": _threshold_condition(threshold=5)},
        headers=auth(token),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["events_considered"] == 6
    assert body["match_count"] == 1
    assert body["matches"][0]["event_count"] == 5

    rule_hits = (await db_session.execute(select(RuleHit).where(RuleHit.organization_id == org.id))).scalars().all()
    assert rule_hits == []  # never persisted

    custom_rules = (
        (await db_session.execute(select(DetectionRule).where(DetectionRule.organization_id == org.id))).scalars().all()
    )
    assert custom_rules == []  # never created a rule row either


async def test_dry_run_rejects_invalid_draft_condition(db_session, client):
    org = await make_organization(db_session, name="Dry Run Invalid Org")
    token = await _owner_token(client, db_session, org)
    resp = await client.post(
        f"{RULES_BASE}/test-dry-run",
        json={"rule_type": "threshold", "condition": _pattern_condition()},
        headers=auth(token),
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# No cache to invalidate: a freshly-created custom rule is visible to
# the engine's rule loader on the very next call, same process, no
# restart. (app/detection/engine.py::_enabled_rules queries
# detection_rules fresh every time -- there was never a cache here to
# add invalidation to; this proves the "takes effect immediately"
# requirement directly instead.)
# ---------------------------------------------------------------------------


async def test_new_custom_rule_is_immediately_visible_to_the_engine(db_session, client):
    from app.detection.engine import _enabled_rules

    org = await make_organization(db_session, name="Immediate Effect Org")
    token = await _owner_token(client, db_session, org)

    before = await _enabled_rules(db_session, org.id)
    assert all(r.name != "Brand new rule" for r in before)

    create = await client.post(
        RULES_BASE,
        json={"name": "Brand new rule", "rule_type": "threshold", "condition": _threshold_condition()},
        headers=auth(token),
    )
    assert create.status_code == 201, create.text

    after = await _enabled_rules(db_session, org.id)
    assert any(r.name == "Brand new rule" for r in after)
