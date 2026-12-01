"""
Detection rules API (P23, docs/API_CONTRACT.md "Detection rules").

GET    /api/v1/detection/rules        -- module `soc` read: the built-in
                                      rules plus this organization's own
                                      (custom rules arrive in P24), each
                                      row carrying the organization's
                                      EFFECTIVE enabled state.
PATCH  /api/v1/detection/rules/{id}/enabled -- the organization owner
                                      (organization_admin) or a
                                      security_manager toggles a rule for
                                      their organization; audited
                                      (detection_rule.enable /
                                      detection_rule.disable).
GET    /api/v1/detection/rules/quality -- S7: production-side,
                                      no-ground-truth-needed precision
                                      per rule over a window, from real
                                      analyst outcomes (dismissed vs.
                                      converted-to-incident), not from
                                      the synthetic eval in
                                      backend/scripts/detection_eval.py.

Custom rule creation is deliberately NOT here (P24): this router only
reads rules and flips per-organization settings. Platform accounts are
rejected -- a per-organization read view belongs on an admin-side
endpoint in a later milestone (same convention as event sources).
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError as PydanticValidationError, field_validator, model_validator
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import require_active_organization
from app.audit import audit_from_scope
from app.database import get_db
from app.detection.definitions import parse_definition
from app.detection.engine import _normalized_event_view
from app.detection.evaluators import evaluate
from app.models import (
    Alert,
    AlertStatus,
    DetectionRule,
    EventSeverity,
    Incident,
    IncidentAlert,
    IncidentStatus,
    OrganizationRuleSetting,
    RuleHit,
    SecurityEvent,
    UserRole,
)
from app.scope import Scope
from app.timeutils import utcnow

router = APIRouter(prefix="/api/v1/detection", tags=["detection"])

# S5 (P24): custom rules are organization-owned data a non-developer can
# create, so they get hard limits the seeded built-ins don't need.
MAX_CUSTOM_RULES_PER_ORG = 50
MITRE_TECHNIQUE_RE = re.compile(r"^T\d{4}(\.\d{3})?$")
HITS_WINDOW_DAYS = 7
DRY_RUN_EVENT_LIMIT = 500


def _err(code: str, message: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


async def require_detection_write(
    scope: Scope = Depends(require_active_organization),
) -> Scope:
    """The event-sources guard pattern: minting/toggling detections is
    security administration, not soc-write -- owner + security_manager
    only (docs/DECISIONS.md)."""
    if scope.organization_id is None:
        raise _err("platform_admin_not_supported", "Platform accounts cannot manage detection rules here.", 403)
    if scope.account_type == "admin":
        return scope  # organization_admin
    if scope.role == UserRole.security_manager.value:
        return scope
    raise _err(
        "detection_rules_write_required",
        "Only the organization owner or a security manager can manage detection rules.",
        403,
    )


async def _rule_for_organization(db: AsyncSession, rule_id: uuid.UUID, scope: Scope) -> DetectionRule:
    """The rule the caller may act on: a built-in (org NULL) or their
    own organization's rule. Anything else is 404 -- existence is never
    leaked across organizations."""
    rule = (
        await db.execute(
            select(DetectionRule).where(
                DetectionRule.id == rule_id,
                (DetectionRule.organization_id.is_(None)) | (DetectionRule.organization_id == scope.organization_id),
            )
        )
    ).scalar_one_or_none()
    if rule is None:
        raise _err("detection_rule_not_found", "Detection rule not found.", 404)
    return rule


def _row(rule: DetectionRule, effective_enabled: bool, hits_7d: int = 0) -> dict:
    return {
        "id": str(rule.id),
        "name": rule.name,
        "description": rule.description,
        "rule_type": rule.rule_type.value if hasattr(rule.rule_type, "value") else rule.rule_type,
        "condition": rule.condition,
        "severity": rule.severity.value if hasattr(rule.severity, "value") else rule.severity,
        "mitre_technique": rule.mitre_technique,
        "builtin": rule.organization_id is None,
        # The rule row's own flag (what seeding wrote); the effective
        # flag layers the organization's override on top.
        "default_enabled": rule.enabled,
        "enabled": effective_enabled,
        "organization_id": str(rule.organization_id) if rule.organization_id else None,
        "created_at": rule.created_at.isoformat() if rule.created_at else None,
        # S5 (P24): how often this rule actually fired for THIS org in
        # the last 7 days (rule_hits is org-scoped even for a built-in
        # rule shared by everyone -- a hit row always carries the org
        # that matched it).
        "hits_7d": hits_7d,
    }


@router.get("/rules")
async def list_rules(
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_active_organization),
) -> dict:
    """Built-in + this organization's own rules with the organization's
    effective enabled state. The `condition` definitions are included so
    the UI (and tests) can show exactly what each rule matches."""
    if scope.organization_id is None:
        raise _err("platform_admin_not_supported", "Platform accounts cannot read detection rules here.", 403)

    rules = (
        (
            await db.execute(
                select(DetectionRule).where(
                    (DetectionRule.organization_id.is_(None))
                    | (DetectionRule.organization_id == scope.organization_id)
                )
            )
        )
        .scalars()
        .all()
    )
    settings_rows = (
        (
            await db.execute(
                select(OrganizationRuleSetting).where(
                    OrganizationRuleSetting.organization_id == scope.organization_id
                )
            )
        )
        .scalars()
        .all()
    )
    overrides = {row.rule_id: row.enabled for row in settings_rows}

    hit_count_rows = (
        await db.execute(
            select(RuleHit.rule_id, func.count(RuleHit.id))
            .where(
                RuleHit.organization_id == scope.organization_id,
                RuleHit.created_at >= utcnow() - timedelta(days=HITS_WINDOW_DAYS),
            )
            .group_by(RuleHit.rule_id)
        )
    ).all()
    hits_by_rule = {rule_id: count for rule_id, count in hit_count_rows}

    rows = [
        _row(rule, overrides.get(rule.id, rule.enabled), hits_by_rule.get(rule.id, 0))
        for rule in sorted(rules, key=lambda r: r.name)
    ]
    return {"rules": rows}


class EnabledPatch(BaseModel):
    enabled: bool


@router.patch("/rules/{rule_id}/enabled")
async def patch_rule_enabled(
    rule_id: uuid.UUID,
    payload: EnabledPatch,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_detection_write),
) -> dict:
    """Enable/disable a rule FOR THIS ORGANIZATION. Never touches the
    rule row itself (that's platform data shared by everyone); the
    override lives in organization_rule_settings, so the caller's
    choice survives re-seeding and other organizations are unaffected.
    Audited."""
    rule = await _rule_for_organization(db, rule_id, scope)

    setting = (
        await db.execute(
            select(OrganizationRuleSetting).where(
                OrganizationRuleSetting.organization_id == scope.organization_id,
                OrganizationRuleSetting.rule_id == rule.id,
            )
        )
    ).scalar_one_or_none()

    before = {"enabled": setting.enabled if setting else rule.enabled}
    if setting is None:
        setting = OrganizationRuleSetting(
            organization_id=scope.organization_id,
            rule_id=rule.id,
            enabled=payload.enabled,
            updated_by_admin_id=scope.user_id if scope.account_type == "admin" else None,
        )
        db.add(setting)
    else:
        setting.enabled = payload.enabled
        setting.updated_by_admin_id = scope.user_id if scope.account_type == "admin" else None
    await db.commit()

    await audit_from_scope(
        db,
        scope,
        "detection_rule.enable" if payload.enabled else "detection_rule.disable",
        target_type="detection_rule",
        target_id=rule.id,
        before=before,
        after={"enabled": payload.enabled},
    )
    await db.commit()

    return {"id": str(rule.id), "name": rule.name, "enabled": payload.enabled}


# ---------------------------------------------------------------------------
# S5 (P24): organization-owned custom rules. Built-ins (organization_id
# NULL) are read-only and only ever toggled per-org through the existing
# PATCH /rules/{id}/enabled above -- everything below only ever creates,
# edits, or deletes a rule that already has this org's own id.
# ---------------------------------------------------------------------------


async def require_custom_rule_write(
    scope: Scope = Depends(require_active_organization),
) -> Scope:
    """Narrower than require_detection_write: minting a NEW rule (or
    editing/deleting an existing custom one) is owner-only. The
    existing enabled-toggle above still lets security_manager flip any
    rule (built-in or custom) on/off for their org -- that gate is
    unchanged and deliberately wider than this one."""
    if scope.organization_id is None:
        raise _err("platform_admin_not_supported", "Platform accounts cannot manage detection rules here.", 403)
    if scope.account_type == "admin":
        return scope  # organization_admin
    raise _err(
        "custom_rule_write_required",
        "Only the organization owner can create, edit, or delete custom detection rules.",
        403,
    )


async def _custom_rule_for_organization(db: AsyncSession, rule_id: uuid.UUID, scope: Scope) -> DetectionRule:
    """Only a rule this organization actually owns -- never a built-in
    (organization_id NULL) and never another organization's. A
    built-in matched by id is reported 404 here exactly like a
    nonexistent id: this endpoint has nothing to say about it either
    way, and the existing toggle endpoint is the only writer a
    built-in ever gets."""
    rule = (
        await db.execute(
            select(DetectionRule).where(
                DetectionRule.id == rule_id,
                DetectionRule.organization_id == scope.organization_id,
            )
        )
    ).scalar_one_or_none()
    if rule is None:
        raise _err("detection_rule_not_found", "Detection rule not found.", 404)
    return rule


def _validate_condition_shape(rule_type: str, condition: dict) -> None:
    """Shared by create (rule_type is fixed in the payload) and patch
    (rule_type comes from the existing row, since it's not editable).
    Raises ValueError -- callers decide how to turn that into a 400."""
    try:
        parse_definition(rule_type, condition)
    except PydanticValidationError as exc:
        raise ValueError(f"condition is not a valid '{rule_type}' definition: {exc}") from exc


class DetectionRuleCreatePayload(BaseModel):
    name: str = Field(min_length=3, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    # Sequence rules stay built-in only (docs/DECISIONS.md): ordering
    # logic over arbitrary org-supplied steps is a much bigger attack
    # surface than threshold/pattern, and this milestone's own prompt
    # scopes custom rules to the other two.
    rule_type: Literal["threshold", "pattern"]
    condition: dict
    severity: EventSeverity = EventSeverity.medium
    mitre_technique: str | None = None
    dedup_window_seconds: int = Field(default=900, ge=60, le=86400)

    @field_validator("name")
    @classmethod
    def _name_clean(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("name must be at least 3 characters")
        return cleaned

    @field_validator("mitre_technique")
    @classmethod
    def _mitre_format(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not MITRE_TECHNIQUE_RE.match(value):
            raise ValueError("mitre_technique must look like 'T1110' or 'T1110.001'")
        return value

    @model_validator(mode="after")
    def _condition_matches_rule_type(self) -> "DetectionRuleCreatePayload":
        _validate_condition_shape(self.rule_type, self.condition)
        return self


class DetectionRulePatchPayload(BaseModel):
    """rule_type is intentionally not editable: a threshold definition
    and a pattern definition share no fields, so changing it would
    always orphan the existing condition. Delete and recreate instead."""

    name: str | None = Field(default=None, min_length=3, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    condition: dict | None = None
    severity: EventSeverity | None = None
    mitre_technique: str | None = None
    dedup_window_seconds: int | None = Field(default=None, ge=60, le=86400)

    @field_validator("name")
    @classmethod
    def _name_clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("name must be at least 3 characters")
        return cleaned

    @field_validator("mitre_technique")
    @classmethod
    def _mitre_format(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not MITRE_TECHNIQUE_RE.match(value):
            raise ValueError("mitre_technique must look like 'T1110' or 'T1110.001'")
        return value


@router.post("/rules", status_code=201)
async def create_custom_rule(
    payload: DetectionRuleCreatePayload,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_custom_rule_write),
) -> dict:
    existing_count = (
        await db.execute(
            select(func.count(DetectionRule.id)).where(DetectionRule.organization_id == scope.organization_id)
        )
    ).scalar_one()
    if existing_count >= MAX_CUSTOM_RULES_PER_ORG:
        raise _err(
            "custom_rule_limit_reached",
            f"This organization already has {MAX_CUSTOM_RULES_PER_ORG} custom rules, the maximum allowed.",
        )

    rule = DetectionRule(
        organization_id=scope.organization_id,
        name=payload.name,
        description=payload.description,
        rule_type=payload.rule_type,
        condition=payload.condition,
        severity=payload.severity,
        mitre_technique=payload.mitre_technique,
        dedup_window_seconds=payload.dedup_window_seconds,
        enabled=True,
        created_by_admin_id=scope.user_id if scope.account_type == "admin" else None,
    )
    db.add(rule)
    await db.flush()

    await audit_from_scope(
        db, scope, "detection_rule.create",
        target_type="detection_rule", target_id=rule.id,
        after={
            "name": rule.name, "rule_type": payload.rule_type, "severity": payload.severity.value,
            "condition": payload.condition, "mitre_technique": payload.mitre_technique,
            "dedup_window_seconds": payload.dedup_window_seconds,
        },
    )
    await db.commit()
    await db.refresh(rule)
    return _row(rule, rule.enabled, 0)


@router.patch("/rules/{rule_id}")
async def patch_custom_rule(
    rule_id: uuid.UUID,
    payload: DetectionRulePatchPayload,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_custom_rule_write),
) -> dict:
    rule = await _custom_rule_for_organization(db, rule_id, scope)
    provided = payload.model_fields_set

    if "condition" in provided and payload.condition is not None:
        # rule_type never changes, so validate the new condition against
        # the row's EXISTING type.
        _validate_condition_shape(rule.rule_type.value, payload.condition)

    before = {
        "name": rule.name, "description": rule.description, "condition": rule.condition,
        "severity": rule.severity.value, "mitre_technique": rule.mitre_technique,
        "dedup_window_seconds": rule.dedup_window_seconds,
    }

    if "name" in provided and payload.name is not None:
        rule.name = payload.name
    if "description" in provided:
        rule.description = payload.description
    if "condition" in provided and payload.condition is not None:
        rule.condition = payload.condition
    if "severity" in provided and payload.severity is not None:
        rule.severity = payload.severity
    if "mitre_technique" in provided:
        rule.mitre_technique = payload.mitre_technique
    if "dedup_window_seconds" in provided and payload.dedup_window_seconds is not None:
        rule.dedup_window_seconds = payload.dedup_window_seconds

    after = {
        "name": rule.name, "description": rule.description, "condition": rule.condition,
        "severity": rule.severity.value, "mitre_technique": rule.mitre_technique,
        "dedup_window_seconds": rule.dedup_window_seconds,
    }

    await audit_from_scope(
        db, scope, "detection_rule.update",
        target_type="detection_rule", target_id=rule.id,
        before=before, after=after,
    )
    await db.commit()
    await db.refresh(rule)
    return _row(rule, rule.enabled, 0)


@router.delete("/rules/{rule_id}", status_code=204)
async def delete_custom_rule(
    rule_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_custom_rule_write),
):
    rule = await _custom_rule_for_organization(db, rule_id, scope)
    await audit_from_scope(
        db, scope, "detection_rule.delete",
        target_type="detection_rule", target_id=rule.id,
        before={"name": rule.name, "rule_type": rule.rule_type.value, "condition": rule.condition},
    )
    await db.delete(rule)
    await db.commit()


class DetectionRuleDryRunPayload(BaseModel):
    """A DRAFT rule, not yet created -- used both before the first save
    and to preview an edit. Same shape/validation as create's payload
    minus the fields that don't matter for a dry run (dedup window,
    MITRE id)."""

    rule_type: Literal["threshold", "pattern"]
    condition: dict

    @model_validator(mode="after")
    def _condition_matches_rule_type(self) -> "DetectionRuleDryRunPayload":
        _validate_condition_shape(self.rule_type, self.condition)
        return self


def _event_to_stored_dict(row: SecurityEvent) -> dict:
    return {
        "id": row.id,
        "event_type": row.event_type,
        "username": row.username,
        "source_ip": row.source_ip,
        "normalized_data": row.normalized_data,
        "raw_data": row.raw_data,
        "occurred_at": row.occurred_at,
    }


@router.post("/rules/test-dry-run")
async def test_rule_dry_run(
    payload: DetectionRuleDryRunPayload,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_custom_rule_write),
) -> dict:
    """Side-effect free: evaluates the draft against this organization's
    last DRY_RUN_EVENT_LIMIT events and reports how many groups/events
    would match. Never writes a RuleHit, never touches the real
    sliding-window state in Redis, never fires an alert."""
    rows = (
        (
            await db.execute(
                select(SecurityEvent)
                .where(SecurityEvent.organization_id == scope.organization_id)
                .order_by(SecurityEvent.occurred_at.desc())
                .limit(DRY_RUN_EVENT_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    rows = list(reversed(rows))  # oldest first, same convention the real engine uses
    events = [_normalized_event_view(_event_to_stored_dict(row)) for row in rows]

    if not events:
        return {"events_considered": 0, "match_count": 0, "matches": []}

    definition = parse_definition(payload.rule_type, payload.condition)
    occurred_ats = [row.occurred_at for row in rows]
    window_end = max(occurred_ats)
    earliest = min(occurred_ats)
    window_seconds = getattr(definition, "window_seconds", None)
    window_start = max(earliest, window_end - timedelta(seconds=window_seconds)) if window_seconds else earliest

    matches = evaluate(payload.rule_type, definition, events, window_start=window_start, window_end=window_end)
    return {
        "events_considered": len(events),
        "match_count": len(matches),
        "matches": [
            {"group_key": m.group_key, "event_count": len(m.event_ids)}
            for m in matches[:20]
        ],
    }


# ---------------------------------------------------------------------------
# S7 STEP 4: analyst-confirmed precision per rule (production data, no
# ground truth needed -- the synthetic confusion matrix lives in
# backend/scripts/detection_eval.py / docs/reports/detection-quality.md
# instead).
# ---------------------------------------------------------------------------

QUALITY_WINDOW_DEFAULT_DAYS = 30
QUALITY_WINDOW_MAX_DAYS = 365


@router.get("/rules/quality")
async def rule_quality(
    window_days: int = Query(QUALITY_WINDOW_DEFAULT_DAYS, ge=1, le=QUALITY_WINDOW_MAX_DAYS),
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_active_organization),
) -> dict:
    """Per-rule, org-scoped, over the trailing `window_days`:

    - alerts_created: every alert this org got from the rule in the
      window (kind="detection" only -- correlation alerts have no
      detection_rule_id).
    - dismissed / converted: the analyst's own call on each alert --
      the proxy for a real false positive / true positive, since there
      is no labelled ground truth in production.
    - incidents_false_positive: of the alerts converted into an
      incident, how many of those incidents were LATER marked
      FALSE_POSITIVE by an analyst -- catches the case where
      conversion looked right at the time but the investigation proved
      otherwise.
    - analyst_confirmed_precision = converted / (converted + dismissed),
      null when that denominator is 0 (nothing to judge the rule on yet
      -- never reported as 0, which would read as "this rule is bad"
      rather than "no data").

    Every builtin + this organization's own rule is listed, including
    ones with zero alerts in the window (counts 0, precision null) --
    same "show every rule" convention as GET /rules.
    """
    if scope.organization_id is None:
        raise _err("platform_admin_not_supported", "Platform accounts cannot read detection rules here.", 403)

    window_start = utcnow() - timedelta(days=window_days)

    rules = (
        (
            await db.execute(
                select(DetectionRule).where(
                    (DetectionRule.organization_id.is_(None))
                    | (DetectionRule.organization_id == scope.organization_id)
                )
            )
        )
        .scalars()
        .all()
    )

    counts_rows = (
        await db.execute(
            select(
                Alert.detection_rule_id,
                func.count().label("alerts_created"),
                func.sum(case((Alert.status == AlertStatus.dismissed, 1), else_=0)).label("dismissed"),
                func.sum(case((Alert.status == AlertStatus.converted, 1), else_=0)).label("converted"),
            )
            .where(
                Alert.organization_id == scope.organization_id,
                Alert.detection_rule_id.isnot(None),
                Alert.created_at >= window_start,
            )
            .group_by(Alert.detection_rule_id)
        )
    ).all()
    counts_by_rule = {
        row.detection_rule_id: {
            "alerts_created": row.alerts_created,
            "dismissed": row.dismissed,
            "converted": row.converted,
        }
        for row in counts_rows
    }

    fp_rows = (
        await db.execute(
            select(Alert.detection_rule_id, func.count(func.distinct(Alert.id)))
            .join(IncidentAlert, IncidentAlert.alert_id == Alert.id)
            .join(Incident, Incident.id == IncidentAlert.incident_id)
            .where(
                Alert.organization_id == scope.organization_id,
                Alert.detection_rule_id.isnot(None),
                Alert.created_at >= window_start,
                Incident.status == IncidentStatus.false_positive,
            )
            .group_by(Alert.detection_rule_id)
        )
    ).all()
    fp_by_rule = {rule_id: count for rule_id, count in fp_rows}

    out = []
    for rule in rules:
        c = counts_by_rule.get(rule.id, {"alerts_created": 0, "dismissed": 0, "converted": 0})
        denom = c["converted"] + c["dismissed"]
        out.append(
            {
                "id": str(rule.id),
                "name": rule.name,
                "severity": rule.severity.value if hasattr(rule.severity, "value") else rule.severity,
                "builtin": rule.organization_id is None,
                "alerts_created": c["alerts_created"],
                "dismissed": c["dismissed"],
                "converted": c["converted"],
                "incidents_false_positive": fp_by_rule.get(rule.id, 0),
                "analyst_confirmed_precision": (c["converted"] / denom) if denom > 0 else None,
            }
        )

    return {
        "window_days": window_days,
        "window_start": window_start.isoformat(),
        "rules": out,
    }
