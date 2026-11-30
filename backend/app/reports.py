"""
Aggregation behind the reports module (GET /api/v1/reports/summary and
POST /api/v1/reports/generate).

One function, build_report(), produces the full report payload from the
pipeline tables -- type-specific per `report_type` (docs/API_CONTRACT.md
"Reports" has every formula, docs/DECISIONS.md has the reasoning for
each ambiguous choice). Both the live summary endpoint and the
persisted reports table use it, so a saved report is exactly what the
caller saw when they generated it -- content is a snapshot (JSONB), not
a query replayed later.

Scoping is passed in as organization_ids: None means "every
organization" (super_admin), a list means those organizations only.
Callers must resolve that list from the request's Scope; this module
never reads the token itself.
"""

import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AgentRun,
    Alert,
    AlertHistory,
    Approval,
    ApprovalStatus,
    AuditLog,
    EventSeverity,
    Incident,
    IncidentAlert,
    IncidentStatus,
    OrganizationSettings,
    ReportType,
    Ticket,
    TicketStatus,
)
from app.timeutils import utcnow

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

# How far ahead of "now" a not-yet-breached ticket counts as at-risk.
AT_RISK_WINDOW = timedelta(hours=24)

# docs/DECISIONS.md "S2 Reports": the audit-log action strings that
# make up a "privileged action" for the audit report -- the project's
# existing vocabulary, not a new taxonomy.
PRIVILEGED_ACTIONS = (
    "member.access_update",
    "member.role_change",
    "organization.access_update",
    "organization.modules_update",
    "approval.decided",
    "device.revoked",
    "report.export",
)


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


# ---------------------------------------------------------------------------
# Shared metrics (docs/API_CONTRACT.md "Reports" has every formula).
# ---------------------------------------------------------------------------


async def _mtta_seconds(db: AsyncSession, organization_ids, start, end) -> int | None:
    """Average (first `alert_history` acknowledge row -> created_at)
    minus `alerts.created_at`, over alerts CREATED in the window. An
    alert never acknowledged is excluded, not counted as zero."""
    ack = (
        select(
            AlertHistory.alert_id.label("alert_id"),
            func.min(AlertHistory.created_at).label("acked_at"),
        )
        .where(AlertHistory.action == "acknowledge")
        .group_by(AlertHistory.alert_id)
        .subquery()
    )
    stmt = (
        select(func.avg(func.extract("epoch", ack.c.acked_at - Alert.created_at)))
        .select_from(Alert)
        .join(ack, ack.c.alert_id == Alert.id)
        .where(Alert.created_at >= start, Alert.created_at < end)
    )
    value = (await db.execute(_org_filter(stmt, Alert, organization_ids))).scalar()
    return round(float(value)) if value is not None else None


async def _mttr_seconds(db: AsyncSession, organization_ids, start, end) -> tuple[int, int | None]:
    """(resolved_count, average resolved_at - opened_at in seconds) over
    incidents RESOLVED in the window."""
    stmt = select(
        func.count(Incident.id),
        func.avg(func.extract("epoch", Incident.resolved_at - Incident.opened_at)),
    ).where(
        Incident.resolved_at.isnot(None),
        Incident.resolved_at >= start,
        Incident.resolved_at < end,
    )
    resolved_count, avg_seconds = (await db.execute(_org_filter(stmt, Incident, organization_ids))).one()
    return resolved_count or 0, (round(float(avg_seconds)) if avg_seconds is not None else None)


async def _sla_compliance(db: AsyncSession, organization_ids, start, end) -> dict:
    """Tickets resolved in the window WITH a due date set: how many met
    it. Due-dateless tickets are excluded from both sides -- see
    docs/DECISIONS.md."""
    resolved_with_due = (
        Ticket.resolved_at.isnot(None),
        Ticket.resolved_at >= start,
        Ticket.resolved_at < end,
        Ticket.resolve_due_at.isnot(None),
    )
    denominator = await _count(db, Ticket, organization_ids, *resolved_with_due)
    numerator = await _count(
        db, Ticket, organization_ids, *resolved_with_due, Ticket.resolved_at <= Ticket.resolve_due_at
    )
    pct = round(100.0 * numerator / denominator, 1) if denominator else None
    return {"met": numerator, "resolved_with_due_date": denominator, "compliance_pct": pct}


async def _breached_tickets(db: AsyncSession, organization_ids, end, *, limit: int = 100) -> list[dict]:
    """Tickets whose due date had passed, as of the window's END (the
    same as-of-end snapshot every other open/pending count uses --
    see docs/DECISIONS.md). Still-open-and-overdue OR resolved late."""
    conditions = (
        Ticket.created_at < end,
        Ticket.resolve_due_at.isnot(None),
        Ticket.resolve_due_at < end,
        (Ticket.resolved_at.is_(None)) | (Ticket.resolved_at > Ticket.resolve_due_at),
    )
    stmt = (
        select(Ticket.ticket_number, Ticket.priority, Ticket.resolve_due_at, Ticket.resolved_at)
        .where(*conditions)
        .order_by(Ticket.resolve_due_at.asc())
        .limit(limit)
    )
    rows = (await db.execute(_org_filter(stmt, Ticket, organization_ids))).all()
    out = []
    for number, priority, due_at, resolved_at in rows:
        reference = resolved_at if resolved_at is not None else end
        out.append(
            {
                "ticket_number": number,
                "priority": priority,
                "due_at": due_at.isoformat(),
                "overdue_seconds": max(0, round((reference - due_at).total_seconds())),
            }
        )
    return out


async def _at_risk_tickets(db: AsyncSession, organization_ids, *, limit: int = 50) -> list[dict]:
    """Live (NOT window-scoped) snapshot: open, has a due date, not yet
    breached, due within AT_RISK_WINDOW of the actual current time."""
    now = utcnow()
    threshold = now + AT_RISK_WINDOW
    stmt = (
        select(Ticket.ticket_number, Ticket.priority, Ticket.resolve_due_at)
        .where(
            Ticket.status.notin_(CLOSED_TICKET_STATUSES),
            Ticket.resolve_due_at.isnot(None),
            Ticket.resolve_due_at >= now,
            Ticket.resolve_due_at <= threshold,
        )
        .order_by(Ticket.resolve_due_at.asc())
        .limit(limit)
    )
    rows = (await db.execute(_org_filter(stmt, Ticket, organization_ids))).all()
    return [
        {"ticket_number": number, "priority": priority, "due_at": due_at.isoformat()}
        for number, priority, due_at in rows
    ]


async def _incident_category_counts(db: AsyncSession, organization_ids, start, end) -> dict[str, int]:
    """docs/DECISIONS.md "Incident category": the rule_name of the
    incident's EARLIEST linked alert; "uncategorized" when an incident
    in the window has no linked alert at all."""
    in_period = (Incident.opened_at >= start, Incident.opened_at < end)

    all_ids_stmt = select(Incident.id).where(*in_period)
    all_ids = {row[0] for row in (await db.execute(_org_filter(all_ids_stmt, Incident, organization_ids))).all()}

    linked_stmt = (
        select(IncidentAlert.incident_id, Alert.rule_name, Alert.created_at)
        .select_from(IncidentAlert)
        .join(Incident, Incident.id == IncidentAlert.incident_id)
        .join(Alert, Alert.id == IncidentAlert.alert_id)
        .where(*in_period)
    )
    rows = (await db.execute(_org_filter(linked_stmt, Incident, organization_ids))).all()

    earliest: dict[uuid.UUID, tuple[datetime, str | None]] = {}
    for incident_id, rule_name, created_at in rows:
        current = earliest.get(incident_id)
        if current is None or created_at < current[0]:
            earliest[incident_id] = (created_at, rule_name)

    counts: dict[str, int] = {}
    for incident_id in all_ids:
        entry = earliest.get(incident_id)
        key = (entry[1] if entry else None) or "uncategorized"
        counts[key] = counts.get(key, 0) + 1
    return counts


async def _incident_top_rules(db: AsyncSession, organization_ids, start, end, limit: int = 5) -> list[dict]:
    """Top rule_names among alerts actually LINKED to incidents opened
    in the window (every contributing link counted, not one-per-incident
    like `category` above) -- "which rules are generating incidents"."""
    in_period = (Incident.opened_at >= start, Incident.opened_at < end)
    stmt = (
        select(Alert.rule_name, func.count(IncidentAlert.incident_id))
        .select_from(IncidentAlert)
        .join(Incident, Incident.id == IncidentAlert.incident_id)
        .join(Alert, Alert.id == IncidentAlert.alert_id)
        .where(*in_period, Alert.rule_name.isnot(None))
        .group_by(Alert.rule_name)
        .order_by(func.count(IncidentAlert.incident_id).desc())
        .limit(limit)
    )
    rows = (await db.execute(_org_filter(stmt, Incident, organization_ids))).all()
    return [{"rule_name": name, "count": count} for name, count in rows]


async def _linked_alert_count(db: AsyncSession, organization_ids, start, end) -> int:
    """Distinct alerts linked to incidents opened in the window."""
    in_period = (Incident.opened_at >= start, Incident.opened_at < end)
    stmt = (
        select(func.count(func.distinct(IncidentAlert.alert_id)))
        .select_from(IncidentAlert)
        .join(Incident, Incident.id == IncidentAlert.incident_id)
        .where(*in_period)
    )
    return (await db.execute(_org_filter(stmt, Incident, organization_ids))).scalar() or 0


async def _ai_usage(db: AsyncSession, organization_ids, start, end) -> dict | None:
    """Omitted entirely for a single organization with AI off -- see
    docs/DECISIONS.md. Always included (possibly all-zero) for a
    platform-wide (every organization) summary."""
    if organization_ids is not None and len(organization_ids) == 1:
        settings_row = (
            await db.execute(
                select(OrganizationSettings.ai_enabled).where(
                    OrganizationSettings.organization_id == organization_ids[0]
                )
            )
        ).scalar_one_or_none()
        if not settings_row:
            return None

    stmt = select(
        func.count(AgentRun.id),
        func.coalesce(func.sum(AgentRun.tokens_used), 0),
        func.coalesce(func.sum(AgentRun.cost_usd), 0.0),
    ).where(AgentRun.started_at >= start, AgentRun.started_at < end)
    run_count, tokens, cost = (await db.execute(_org_filter(stmt, AgentRun, organization_ids))).one()
    return {"runs": run_count or 0, "tokens_used": int(tokens or 0), "cost_usd": round(float(cost or 0.0), 4)}


async def _approvals_pending_as_of(db: AsyncSession, organization_ids, end) -> int:
    return await _count(
        db, Approval, organization_ids, Approval.status == ApprovalStatus.pending, Approval.created_at < end
    )


async def _approvals_decided(db: AsyncSession, organization_ids, start, end) -> dict[str, int]:
    return await _grouped_counts(
        db,
        Approval.status,
        Approval,
        organization_ids,
        Approval.reviewed_at.isnot(None),
        Approval.reviewed_at >= start,
        Approval.reviewed_at < end,
    )


async def _privileged_actions(db: AsyncSession, organization_ids, start, end, limit: int = 100) -> list[dict]:
    stmt = (
        select(AuditLog.action, AuditLog.actor_type, AuditLog.actor_id, AuditLog.target_type, AuditLog.created_at)
        .where(
            AuditLog.created_at >= start,
            AuditLog.created_at < end,
            AuditLog.action.in_(PRIVILEGED_ACTIONS),
        )
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    )
    rows = (await db.execute(_org_filter(stmt, AuditLog, organization_ids))).all()
    return [
        {
            "action": action,
            "actor_type": getattr(actor_type, "value", actor_type),
            "actor_id": str(actor_id) if actor_id else None,
            "target_type": target_type,
            "created_at": created_at.isoformat() if created_at else None,
        }
        for action, actor_type, actor_id, target_type, created_at in rows
    ]


# ---------------------------------------------------------------------------
# Per-type report content.
# ---------------------------------------------------------------------------


async def _incident_report(db, organization_ids, start, end) -> dict:
    in_period = (Incident.opened_at >= start, Incident.opened_at < end)
    total = await _count(db, Incident, organization_ids, *in_period)
    by_status = await _grouped_counts(db, Incident.status, Incident, organization_ids, *in_period)
    by_severity = await _grouped_counts(db, Incident.severity, Incident, organization_ids, *in_period)
    by_category = await _incident_category_counts(db, organization_ids, start, end)
    resolved_count, mttr_seconds = await _mttr_seconds(db, organization_ids, start, end)
    open_now = await _count(
        db, Incident, organization_ids, Incident.status.notin_(CLOSED_INCIDENT_STATUSES), Incident.opened_at < end
    )
    return {
        "total": total,
        "open": open_now,
        "resolved": resolved_count,
        "mttr_seconds": mttr_seconds,
        "by_status": by_status,
        "by_severity": by_severity,
        "by_category": by_category,
        "top_rules": await _incident_top_rules(db, organization_ids, start, end),
        "linked_alert_count": await _linked_alert_count(db, organization_ids, start, end),
        "timeline": await _daily_series(db, Incident.opened_at, Incident, organization_ids, start, end),
    }


async def _management_report(db, organization_ids, start, end) -> dict:
    in_period_alerts = (Alert.created_at >= start, Alert.created_at < end)
    in_period_incidents = (Incident.opened_at >= start, Incident.opened_at < end)
    alert_total = await _count(db, Alert, organization_ids, *in_period_alerts)
    incident_total = await _count(db, Incident, organization_ids, *in_period_incidents)
    _resolved_count, mttr_seconds = await _mttr_seconds(db, organization_ids, start, end)
    open_critical = await _count(
        db,
        Incident,
        organization_ids,
        Incident.status.notin_(CLOSED_INCIDENT_STATUSES),
        Incident.opened_at < end,
        Incident.severity == EventSeverity.critical,
    )
    content = {
        "kpis": {
            "alerts": alert_total,
            "incidents": incident_total,
            "mtta_seconds": await _mtta_seconds(db, organization_ids, start, end),
            "mttr_seconds": mttr_seconds,
            "open_critical_incidents": open_critical,
        },
        "approvals": {
            "pending": await _approvals_pending_as_of(db, organization_ids, end),
            "decided": await _approvals_decided(db, organization_ids, start, end),
        },
    }
    ai_usage = await _ai_usage(db, organization_ids, start, end)
    if ai_usage is not None:
        content["ai_usage"] = ai_usage
    return content


async def _sla_report(db, organization_ids, start, end) -> dict:
    in_period_tickets = (Ticket.created_at >= start, Ticket.created_at < end)
    total = await _count(db, Ticket, organization_ids, *in_period_tickets)
    by_priority = await _grouped_counts(db, Ticket.priority, Ticket, organization_ids, *in_period_tickets)
    breached = await _breached_tickets(db, organization_ids, end)
    return {
        "total": total,
        "by_priority": by_priority,
        "sla": await _sla_compliance(db, organization_ids, start, end),
        "breached": breached,
        "breached_count": len(breached),
        "at_risk": await _at_risk_tickets(db, organization_ids),
    }


async def _audit_report(db, organization_ids, start, end) -> dict:
    in_period = (AuditLog.created_at >= start, AuditLog.created_at < end)
    total = await _count(db, AuditLog, organization_ids, *in_period)
    by_action = await _grouped_counts(db, AuditLog.action, AuditLog, organization_ids, *in_period)
    by_actor_type = await _grouped_counts(db, AuditLog.actor_type, AuditLog, organization_ids, *in_period)
    return {
        "total": total,
        "by_action": by_action,
        "by_actor_type": by_actor_type,
        "privileged_actions": await _privileged_actions(db, organization_ids, start, end),
    }


_BUILDERS = {
    ReportType.incident: _incident_report,
    ReportType.management: _management_report,
    ReportType.sla: _sla_report,
    ReportType.audit: _audit_report,
}


async def build_report(
    db: AsyncSession,
    organization_ids: list[uuid.UUID] | None,
    report_type: ReportType,
    start: datetime,
    end: datetime,
) -> dict:
    """Build the type-specific report payload for [start, end).

    `end` is exclusive for the totals (a report for "the last 30 days"
    covers 30 whole days, not 30 days plus the current partial one) and
    inclusive for the day-bucket series, which walks start.date() ..
    end.date().
    """
    builder = _BUILDERS[report_type]
    section = await builder(db, organization_ids, start, end)
    return {
        "report_type": report_type.value,
        "period": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": (end - start).days,
        },
        **section,
    }


def _csv_escape(value) -> str:
    """RFC 4180 quoting plus a leading `'` on any cell that starts with
    a CSV-injection trigger character (=, +, -, @, tab, CR) -- opening
    the value in Excel/Sheets must never execute it as a formula."""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        text = "'" + text
    if any(ch in text for ch in (',', '"', "\n", "\r")):
        text = '"' + text.replace('"', '""') + '"'
    return text


def report_csv(content: dict) -> str:
    """Flatten a saved report's content into section,metric,value rows.

    Deliberately one shape for every report type -- a spreadsheet can
    pivot this, and it doesn't need a different parser per report_type.
    Every cell goes through `_csv_escape` -- values ultimately trace
    back to rule names, ticket numbers and similar user-influenced
    strings, so this is not optional hardening.
    """
    lines = ["section,metric,value"]

    def add(section: str, metric: str, value) -> None:
        lines.append(f"{_csv_escape(section)},{_csv_escape(metric)},{_csv_escape(value)}")

    def add_nested(section: str, data) -> None:
        if isinstance(data, dict):
            for key, value in sorted(data.items(), key=lambda kv: str(kv[0])):
                if isinstance(value, (dict, list)):
                    add_nested(f"{section}.{key}", value)
                else:
                    add(section, key, value)
        elif isinstance(data, list):
            for index, item in enumerate(data):
                add_nested(f"{section}[{index}]", item)
        else:
            add(section, "value", data)

    period = content.get("period", {})
    add("period", "start", period.get("start"))
    add("period", "end", period.get("end"))
    add("period", "days", period.get("days"))
    add("report", "type", content.get("report_type"))

    for key, value in content.items():
        if key in ("period", "report_type"):
            continue
        add_nested(key, value)

    return "\n".join(lines) + "\n"
