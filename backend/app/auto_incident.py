"""
S8a -- the auto-incident rule (docs/DECISIONS.md "S8a Auto-incident
rule", docs/API_CONTRACT.md "Incidents").

Called from app.alerting right after a new alert is flushed -- in the
SAME transaction as the hit writes (see that module's own docstring:
"a failure rolls back hits and alerts together"). This module never
commits and never rolls back the outer transaction itself: the one
write path that can legitimately race (two concurrent batches landing
an alert that both think is unlinked) is wrapped in its own SAVEPOINT
(`db.begin_nested()`), so a duplicate-link IntegrityError unwinds only
that nested write and the caller's hits/alerts survive untouched.

Gate (per organization, via OrganizationSettings):
  - auto_incident_threshold and auto_incident_min_confidence both NULL
    => feature OFF (fail closed).
  - auto_incident_threshold set, auto_incident_min_confidence NULL =>
    the confidence check is skipped entirely. Unlike
    app.tickets.auto_ticket_eligible() (which requires BOTH columns --
    a pre-existing drift from its own docstring, not touched here),
    this gate genuinely treats either column being NULL as "skip that
    half" -- STEP 3's own wording. In practice that means leaving
    auto_incident_min_confidence NULL is the only way to get useful
    behavior today, since nothing in this codebase ever sets
    Alert.confidence yet (see the OrganizationSettings model comment).
  - alert.severity must rank >= auto_incident_threshold.
  - the alert must not be dismissed, and must not already be linked to
    an incident (incident_alerts.alert_id is unique -- see
    migrations/versions/f3a4b5c6d7e8_auto_incident_rule.py).

Linking vs creating:
  - an OPEN incident of the same organization that already covers the
    same asset OR the same detection rule, opened within the last 60
    minutes, gets the alert folded in: an IncidentAlert row plus a
    "link_change" timeline entry -- the SAME entry_type the manual
    PATCH .../link endpoint already uses for "an alert was linked to
    this incident" (incidents.py), so the SOC UI shows one consistent
    label ("Links changed") instead of a new ad-hoc string;
  - otherwise a new incident is created through the shared
    _create_incident builder (app.routers.incidents) so every path --
    manual POST, POST /incidents/from-alerts, and this one -- gets the
    same linked rows, opening timeline entry, audit row, and
    auto-ticket-gate evaluation (STEP 3: "let the existing auto-ticket
    gate run on the new incident unchanged" -- true for free, since
    _create_incident already runs it).

Idempotent: the unique index on incident_alerts.alert_id is the real
guarantee, enforced even across two concurrent calls for the same
alert; this module also checks IncidentAlert first so the overwhelming
common case (no race) never needs the SAVEPOINT at all.

Visibility: the incident's organization_id is set exactly like any
other incident's, and soc_visible_organization_ids() keys off that
column, not who/what created the row -- managed vs in-house routing
needs no special-casing here.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Alert,
    AlertEvent,
    AlertStatus,
    EventSeverity,
    Incident,
    IncidentAlert,
    IncidentEvent,
    IncidentStatus,
    OrganizationSettings,
)

logger = logging.getLogger("sentinelx.auto_incident")

# Declaration order is NOT severity order (critical is first in the
# enum) -- rank explicitly. Mirrors app.tickets.auto_ticket_eligible's
# local dict rather than importing it (that module is ticket-specific).
_SEVERITY_RANK = {
    EventSeverity.info: 0,
    EventSeverity.low: 1,
    EventSeverity.medium: 2,
    EventSeverity.high: 3,
    EventSeverity.critical: 4,
}

# "Still open" for the 60-minute linking window -- excludes the
# terminal states (resolved/closed/false_positive/duplicate). ESCALATED
# and REOPENED both transition onward to an active state in the
# incidents router's own status-transition map, so they count as open
# here too -- a judgment call, documented in docs/DECISIONS.md "S8a
# Auto-incident rule".
_OPEN_INCIDENT_STATUSES = {
    IncidentStatus.new,
    IncidentStatus.triaged,
    IncidentStatus.investigating,
    IncidentStatus.containment,
    IncidentStatus.remediation,
    IncidentStatus.verification,
    IncidentStatus.escalated,
    IncidentStatus.reopened,
}

_LINK_WINDOW = dt.timedelta(minutes=60)


async def _gate(db: AsyncSession, organization_id: uuid.UUID, alert: Alert) -> bool:
    """True when the organization's auto-incident settings admit this
    alert. Fail closed: a missing settings row or both thresholds NULL
    is OFF."""
    settings_row = (
        await db.execute(
            select(OrganizationSettings).where(
                OrganizationSettings.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if settings_row is None:
        return False

    threshold = settings_row.auto_incident_threshold
    min_confidence = settings_row.auto_incident_min_confidence
    if threshold is None and min_confidence is None:
        return False  # both NULL = feature off

    if threshold is not None:
        if alert.severity is None or _SEVERITY_RANK[alert.severity] < _SEVERITY_RANK[threshold]:
            return False

    if min_confidence is not None:
        # Gate set but the alert has no confidence recorded -- fail
        # closed rather than treat "unknown" as "passes".
        if alert.confidence is None or alert.confidence < min_confidence:
            return False

    if alert.status == AlertStatus.dismissed:
        return False

    return True


async def _find_linkable_incident(
    db: AsyncSession, *, organization_id: uuid.UUID, alert: Alert
) -> Incident | None:
    """An OPEN incident of the same org covering the same asset or the
    same detection rule, opened within the last _LINK_WINDOW. None of
    those keys exist on a correlation alert (no asset_id, no
    detection_rule_id) -- such an alert always creates a new incident."""
    conditions = []
    if alert.asset_id is not None:
        conditions.append(Incident.primary_asset_id == alert.asset_id)
    if alert.detection_rule_id is not None:
        same_rule_incident_ids = (
            select(IncidentAlert.incident_id)
            .join(Alert, Alert.id == IncidentAlert.alert_id)
            .where(Alert.detection_rule_id == alert.detection_rule_id)
        )
        conditions.append(Incident.id.in_(same_rule_incident_ids))
    if not conditions:
        return None

    cutoff = datetime.now(timezone.utc) - _LINK_WINDOW
    stmt = (
        select(Incident)
        .where(
            Incident.organization_id == organization_id,
            Incident.status.in_(_OPEN_INCIDENT_STATUSES),
            Incident.opened_at >= cutoff,
            or_(*conditions),
        )
        .order_by(Incident.opened_at.desc())
    )
    return (await db.execute(stmt)).scalars().first()


async def maybe_auto_incident(
    db: AsyncSession, *, organization_id: uuid.UUID, alert: Alert
) -> Incident | None:
    """Entry point called from app.alerting right after a new alert is
    flushed (both create_alerts_for_hits and run_correlations). Returns
    the incident the alert ended up linked to, or None when the gate
    was off, the alert already failed the gate, or the alert was
    already linked (including the concurrent-race case, which is
    swallowed here rather than raised -- the other caller already
    won)."""
    if not await _gate(db, organization_id, alert):
        return None

    # Captured once, up front: after a SAVEPOINT rollback below (the
    # concurrent-race path), SQLAlchemy expires every attribute on every
    # object tracked by the session, alert included -- re-accessing
    # alert.id past that point would need an async reload and blows up
    # with MissingGreenlet from a plain sync attribute access. alert_id
    # never changes, so capturing it now is always safe.
    alert_id = alert.id

    # The common, non-racy case: already linked, nothing to do. Checked
    # up front so the overwhelming majority of calls never touch the
    # SAVEPOINT machinery below.
    already = (
        await db.execute(select(IncidentAlert).where(IncidentAlert.alert_id == alert_id))
    ).scalar_one_or_none()
    if already is not None:
        return None

    # Deferred imports: app.routers.incidents does not import this
    # module, so there is no cycle, but every other cross-module call
    # in this codebase's worker/router paths uses a local import at the
    # call site (app.tickets, app.worker.ai_jobs) and this follows that
    # house convention rather than adding a new top-level coupling.
    from app.routers.incidents import CreatePayload, _append_timeline, _audit, _create_incident

    target = await _find_linkable_incident(db, organization_id=organization_id, alert=alert)

    try:
        async with db.begin_nested():
            if target is not None:
                db.add(IncidentAlert(incident_id=target.id, alert_id=alert.id))
                if alert.status == AlertStatus.new:
                    alert.status = AlertStatus.triaged
                await _append_timeline(
                    db,
                    target,
                    entry_type="link_change",
                    description="Added alert link.",
                    scope=None,
                    metadata={
                        "action": "add",
                        "kind": "alert",
                        "target_id": str(alert.id),
                        "reason": "auto-incident rule",
                    },
                )
                await _audit(
                    db,
                    None,
                    target,
                    action="incident.auto_create",
                    after={"linked_alert_id": str(alert.id)},
                )
                incident = target
            else:
                create_payload = CreatePayload(
                    title=alert.title,
                    description=alert.summary,
                    severity=alert.severity.value,
                    confidence=alert.confidence,
                    asset_id=alert.asset_id,
                )
                incident = await _create_incident(
                    db,
                    None,
                    organization_id=organization_id,
                    payload=create_payload,
                    alert_ids=[alert.id],
                    audit_action="incident.auto_create",
                )
                # Link the alert's supporting events too -- mirrors
                # POST /incidents/from-alerts (incidents.py): the
                # incident's evidence starts from what the alert
                # already collected.
                alert_event_ids = (
                    await db.execute(
                        select(AlertEvent.event_id).where(AlertEvent.alert_id == alert.id)
                    )
                ).scalars().all()
                for event_id in alert_event_ids:
                    db.add(IncidentEvent(incident_id=incident.id, event_id=event_id))
    except IntegrityError:
        logger.info(
            "auto_incident: alert %s was linked by a concurrent call -- skipping.",
            alert_id,
        )
        return None

    from app.notifications import notify

    await notify(
        db,
        "incident.auto_created",
        organization_id=organization_id,
        payload={
            "incident_title": incident.title,
            "incident_description": incident.summary,
            "related_type": "incident",
            "related_id": incident.id,
        },
    )
    return incident
