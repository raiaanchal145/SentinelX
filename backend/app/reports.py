"""
Aggregation behind the reports module (GET /api/v1/reports/summary and
POST /api/v1/reports).

One function, build_report(), produces the full report payload from the
pipeline tables. Both the live summary endpoint and the persisted
reports table use it, so a saved report is exactly what the caller saw
when they generated it -- content is a snapshot (JSONB), not a query
replayed later.

Scoping is passed in as organization_ids: None means "every
organization" (super_admin), a list means those organizations only.
Callers must resolve that list from the request's Scope; this module
never reads the token itself.
"""

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Alert,
    AuditLog,
    Incident,
    IncidentStatus,
    SecurityEvent,
    Ticket,
    TicketStatus,
)

# An incident counts as "open" until it reaches one of these states.
CLOSED_INCIDENT_STATUSES = (
    IncidentStatus.resolved,
    IncidentStatus.closed,
    IncidentStatus.false_positive,
    IncidentStatus.duplicate,
)

# Tickets are done once resolved or closed; every other state is open
# work as far as a report is concerned.
CLOSED_TICKET_STATUSES = (TicketStatus.resolved, TicketStatus.closed)


def _org_filter(stmt, model, organization_ids: list[uuid.UUID] | None):
    if organization_ids is None:
        return stmt
    return stmt.where(model.organization_id.in_(organization_ids))


async def _count(db: AsyncSession, model, organization_ids, *conditions) -> int:
    stmt = select(func.count(model.id)).where(*conditions)
    return (await db.execute(_org_filter(stmt, model, organization_ids))).scalar() or 0


async def _grouped_counts(db: AsyncSession, column, model, organization_ids, *conditions) -> dict[str, int]:
    stmt = (
        select(column, func.count(model.id))
        .where(*conditions)
        .group_by(column)
    )
    rows = (await db.execute(_org_filter(stmt, model, organization_ids))).all()
    # Grouped enum columns come back as enum members; normalise to their
    # stored string value so the JSON payload matches every other API
    # response (severity "high", status "NEW", ...).
    return {getattr(key, "value", key): count for key, count in rows if key is not None}


def _daily_buckets(rows, start: datetime, end: datetime) -> list[dict]:
    """Fill missing days with zero so a quiet week still renders as a
    continuous series instead of a two-point line."""
    counts = {day.date(): count for day, count in rows if day is not None}
    series: list[dict] = []
    cursor: date = start.date()
    last: date = end.date()
    while cursor <= last:
        series.append({"date": cursor.isoformat(), "count": counts.get(cursor, 0)})
        cursor += timedelta(days=1)
    return series


async def _daily_series(db: AsyncSession, column, model, organization_ids, start, end) -> list[dict]:
    day = func.date_trunc("day", column)
    stmt = (
        select(day.label("day"), func.count(model.id))
        .where(column >= start, column <= end)
        .group_by(day)
        .order_by(day)
    )
    rows = (await db.execute(_org_filter(stmt, model, organization_ids))).all()
    return _daily_buckets(rows, start, end)


async def build_report(
    db: AsyncSession,
    organization_ids: list[uuid.UUID] | None,
    start: datetime,
    end: datetime,
) -> dict:
    """Build the full report payload for [start, end).

    `end` is exclusive for the totals (a report for "the last 30 days"
    covers 30 whole days, not 30 days plus the current partial one) and
    inclusive for the day-bucket series, which walks start.date() ..
    end.date() - 1 day.
    """
    in_period_alerts = (Alert.created_at >= start, Alert.created_at < end)
    in_period_incidents = (Incident.opened_at >= start, Incident.opened_at < end)
    in_period_tickets = (Ticket.created_at >= start, Ticket.created_at < end)

    alert_by_severity = await _grouped_counts(db, Alert.severity, Alert, organization_ids, *in_period_alerts)
    alert_by_status = await _grouped_counts(db, Alert.status, Alert, organization_ids, *in_period_alerts)
    alert_total = sum(alert_by_status.values())

    rule_rows = (
        await db.execute(
            _org_filter(
                select(Alert.rule_name, func.count(Alert.id))
                .where(*in_period_alerts, Alert.rule_name.isnot(None))
                .group_by(Alert.rule_name)
                .order_by(func.count(Alert.id).desc())
                .limit(5),
                Alert,
                organization_ids,
            )
        )
    ).all()

    incident_total = await _count(db, Incident, organization_ids, *in_period_incidents)
    incident_by_severity = await _grouped_counts(
        db, Incident.severity, Incident, organization_ids, *in_period_incidents
    )
    incident_by_status = await _grouped_counts(
        db, Incident.status, Incident, organization_ids, *in_period_incidents
    )
    open_incidents = await _count(
        db,
        Incident,
        organization_ids,
        Incident.status.notin_(CLOSED_INCIDENT_STATUSES),
        *in_period_incidents,
    )
    resolved_rows = (
        await db.execute(
            _org_filter(
                select(func.count(Incident.id), func.avg(func.extract("epoch", Incident.resolved_at - Incident.opened_at)))
                .where(
                    Incident.resolved_at.isnot(None),
                    Incident.resolved_at >= start,
                    Incident.resolved_at < end,
                ),
                Incident,
                organization_ids,
            )
        )
    ).one()
    resolved_count = resolved_rows[0] or 0
    mttr_seconds = round(float(resolved_rows[1])) if resolved_rows[1] is not None else None

    ticket_total = await _count(db, Ticket, organization_ids, *in_period_tickets)
    ticket_by_status = await _grouped_counts(
        db, Ticket.status, Ticket, organization_ids, *in_period_tickets
    )
    open_tickets = sum(
        count for status, count in ticket_by_status.items()
        if status not in {s.value for s in CLOSED_TICKET_STATUSES}
    )
    now = datetime.now(timezone.utc)
    sla_breached = await _count(
        db,
        Ticket,
        organization_ids,
        *in_period_tickets,
        Ticket.resolve_due_at.isnot(None),
        Ticket.resolve_due_at < now,
        (Ticket.resolved_at.is_(None)) | (Ticket.resolved_at > Ticket.resolve_due_at),
    )

    event_total = await _count(
        db,
        SecurityEvent,
        organization_ids,
        SecurityEvent.occurred_at >= start,
        SecurityEvent.occurred_at < end,
    )
    audit_total = await _count(
        db, AuditLog, organization_ids, AuditLog.created_at >= start, AuditLog.created_at < end
    )
    audit_rows = (
        await db.execute(
            _org_filter(
                select(AuditLog.action, func.count(AuditLog.id))
                .where(AuditLog.created_at >= start, AuditLog.created_at < end)
                .group_by(AuditLog.action)
                .order_by(func.count(AuditLog.id).desc())
                .limit(5),
                AuditLog,
                organization_ids,
            )
        )
    ).all()

    return {
        "period": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": (end - start).days,
        },
        "alerts": {
            "total": alert_total,
            "by_severity": alert_by_severity,
            "by_status": alert_by_status,
            "top_rules": [{"rule_name": name, "count": count} for name, count in rule_rows],
            "timeline": await _daily_series(db, Alert.created_at, Alert, organization_ids, start, end),
        },
        "incidents": {
            "total": incident_total,
            "open": open_incidents,
            "resolved": resolved_count,
            "mttr_seconds": mttr_seconds,
            "by_severity": incident_by_severity,
            "by_status": incident_by_status,
            "timeline": await _daily_series(db, Incident.opened_at, Incident, organization_ids, start, end),
        },
        "tickets": {
            "total": ticket_total,
            "open": open_tickets,
            "sla_breached": sla_breached,
            "by_status": ticket_by_status,
        },
        "events": {"total": event_total},
        "audit": {
            "total": audit_total,
            "top_actions": [{"action": action, "count": count} for action, count in audit_rows],
        },
    }


def report_csv(content: dict) -> str:
    """Flatten a saved report's content into section,metric,value rows.

    Deliberately one shape for every report type -- a spreadsheet can
    pivot this, and it doesn't need a different parser per report_type.
    """
    lines = ["section,metric,value"]

    def add(section: str, metric: str, value) -> None:
        text = "" if value is None else str(value)
        lines.append(f'{section},"{metric}","{text}"')

    period = content.get("period", {})
    add("period", "start", period.get("start"))
    add("period", "end", period.get("end"))
    add("period", "days", period.get("days"))

    alerts = content.get("alerts", {})
    add("alerts", "total", alerts.get("total"))
    for severity, count in sorted(alerts.get("by_severity", {}).items()):
        add("alerts", f"by_severity.{severity}", count)
    for status, count in sorted(alerts.get("by_status", {}).items()):
        add("alerts", f"by_status.{status}", count)
    for rule in alerts.get("top_rules", []):
        add("alerts", f"top_rule.{rule.get('rule_name')}", rule.get("count"))

    incidents = content.get("incidents", {})
    for key in ("total", "open", "resolved", "mttr_seconds"):
        add("incidents", key, incidents.get(key))
    for severity, count in sorted(incidents.get("by_severity", {}).items()):
        add("incidents", f"by_severity.{severity}", count)
    for status, count in sorted(incidents.get("by_status", {}).items()):
        add("incidents", f"by_status.{status}", count)

    tickets = content.get("tickets", {})
    for key in ("total", "open", "sla_breached"):
        add("tickets", key, tickets.get(key))
    for status, count in sorted(tickets.get("by_status", {}).items()):
        add("tickets", f"by_status.{status}", count)

    add("events", "total", content.get("events", {}).get("total"))
    add("audit", "total", content.get("audit", {}).get("total"))
    for entry in content.get("audit", {}).get("top_actions", []):
        add("audit", f"top_action.{entry.get('action')}", entry.get("count"))

    return "\n".join(lines) + "\n"
