"""
Dashboard stats endpoints.

Split out of app/main.py. GET /stats/overview used to return
platform-wide counts to anyone merely authenticated -- a real
tenant-isolation gap on top of the missing auth check: an
organization_admin (or any `users` account) could see every
organization's user/asset counts, not just their own. It's now scoped
through app/scope.py: a super_admin still gets the platform-wide totals
(organization_id=None means "all"), everyone else gets counts for their
own organization only, and "organizations" becomes 1 (their own) rather
than the platform total.

S4 adds /manager-overview and /auditor-overview: unlike every other
module-gated endpoint in this app, neither requires a single module via
require_module() -- a manager might have approvals but not it_tickets,
an auditor might have audit_logs but not incidents, and the point of an
overview page is that each section shows up independently, keyed to
whatever the caller's effective modules actually cover. A section whose
module is missing is simply left out of the response, never a 403 --
see docs/API_CONTRACT.md "Overview stats" and docs/DECISIONS.md
"S4 Overviews".
"""

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import get_effective_access
from app.database import get_db
from app.models import (
    AgentRun,
    Approval,
    ApprovalStatus,
    Asset,
    AuditLog,
    Incident,
    Organization,
    OrganizationSettings,
    Ticket,
    User,
)
from app.reports import CLOSED_INCIDENT_STATUSES, CLOSED_TICKET_STATUSES, PRIVILEGED_ACTIONS
from app.scope import Scope, org_scope, scoped_to_org
from app.timeutils import utcnow

router = APIRouter(prefix="/api/v1/stats", tags=["stats"])

# How many privileged-action rows the auditor overview's 7-day list will
# ever return -- an overview card, not a paginated log (that's S3's
# /api/v1/audit-logs); 50 is generous for a 7-day window of the handful
# of action strings in PRIVILEGED_ACTIONS.
PRIVILEGED_ACTIONS_OVERVIEW_LIMIT = 50


def _err(code: str, message: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _require_org_scoped(scope: Scope) -> None:
    """Both overview endpoints are single-organization surfaces for an
    org's own account (owner or a `users` role) -- a platform account
    (super_admin/platform_soc_analyst, organization_id=None) has no
    "its own org" to summarize, and get_effective_access() must never
    be called for them (see its own docstring)."""
    if scope.organization_id is None:
        raise _err(
            "organization_required",
            "This overview is for a single organization's own account, not a platform-wide view.",
            400,
        )


async def _effective_modules(db: AsyncSession, scope: Scope) -> dict[str, str]:
    organization = await db.get(Organization, scope.organization_id)
    if organization is None:
        return {}
    access = await get_effective_access(db, scope.account, organization)
    return access["modules"]


@router.get("/overview")
async def stats_overview(
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(org_scope),
):
    """Real counts pulled straight from the database, for the dashboard stat cards.

    `users` counts now exclude admins (they moved to their own table).
    admins isn't in this response -- the dashboard cards this feeds were
    built around "how many analysts/assets/orgs" and don't have an admin
    card yet. The full pipeline tables (alerts/incidents/tickets/...) exist
    as of this migration but have no endpoints yet, so they're still left
    out here rather than always reporting 0.
    """
    users_count = (
        await db.execute(scoped_to_org(select(func.count(User.id)), User, scope))
    ).scalar()
    # Retired assets are excluded to match compute_org_counts() in
    # app/org_summary.py (the owner dashboard's and platform admin's
    # "Assets" count) -- the two surfaces must agree on what a count
    # means, and a soft-deleted (retired) asset is not inventory anymore.
    assets_count = (
        await db.execute(
            scoped_to_org(
                select(func.count(Asset.id)).where(Asset.status != "retired"), Asset, scope
            )
        )
    ).scalar()

    if scope.organization_id is None:
        organizations_count = (await db.execute(select(func.count(Organization.id)))).scalar()
    else:
        # Organization's own primary key IS the organization id, so the
        # scoped count is just "does my organization exist" -- see the
        # same note in app/routers/organizations.py.
        organizations_count = 1

    return {
        "users": users_count,
        "assets": assets_count,
        "organizations": organizations_count,
    }


@router.get("/manager-overview")
async def manager_overview(
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(org_scope),
):
    """Sections: approvals (module `approvals`), incidents (module
    `incidents`), tickets/workload (module `it_tickets`), AI spend
    (module `ai_agents`, and only when the organization has AI on)."""
    _require_org_scoped(scope)
    modules = await _effective_modules(db, scope)
    org_id = scope.organization_id
    now = utcnow()
    result: dict = {}

    if "approvals" in modules:
        pending_count = (
            await db.execute(
                select(func.count(Approval.id)).where(
                    Approval.organization_id == org_id, Approval.status == ApprovalStatus.pending
                )
            )
        ).scalar_one()
        oldest_rows = (
            await db.execute(
                select(Approval)
                .where(Approval.organization_id == org_id, Approval.status == ApprovalStatus.pending)
                .order_by(Approval.created_at.asc())
                .limit(5)
            )
        ).scalars().all()
        result["approvals"] = {
            "pending_count": pending_count,
            "oldest": [
                {
                    "id": str(row.id),
                    "action_type": row.action_type,
                    "risk_level": row.risk_level.value,
                    "requested_by_type": row.requested_by_type.value,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in oldest_rows
            ],
        }

    if "incidents" in modules:
        severity_rows = (
            await db.execute(
                select(Incident.severity, func.count(Incident.id))
                .where(Incident.organization_id == org_id, Incident.status.notin_(CLOSED_INCIDENT_STATUSES))
                .group_by(Incident.severity)
            )
        ).all()
        open_by_severity = {severity.value: count for severity, count in severity_rows}
        result["incidents"] = {
            "open_by_severity": open_by_severity,
            "critical_or_high_open_count": open_by_severity.get("critical", 0) + open_by_severity.get("high", 0),
        }

    if "it_tickets" in modules:
        at_risk_count = (
            await db.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.organization_id == org_id,
                    Ticket.sla_at_risk.is_(True),
                    Ticket.status.notin_(CLOSED_TICKET_STATUSES),
                )
            )
        ).scalar_one()
        breached_count = (
            await db.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.organization_id == org_id,
                    Ticket.sla_breached.is_(True),
                    Ticket.status.notin_(CLOSED_TICKET_STATUSES),
                )
            )
        ).scalar_one()
        workload_rows = (
            await db.execute(
                select(Ticket.assigned_user_id, User.name, func.count(Ticket.id))
                .join(User, User.id == Ticket.assigned_user_id)
                .where(
                    Ticket.organization_id == org_id,
                    Ticket.status.notin_(CLOSED_TICKET_STATUSES),
                    Ticket.assigned_user_id.isnot(None),
                )
                .group_by(Ticket.assigned_user_id, User.name)
                .order_by(func.count(Ticket.id).desc())
                .limit(5)
            )
        ).all()
        result["tickets"] = {
            "at_risk_count": at_risk_count,
            "breached_count": breached_count,
            "workload": [
                {"assignee_id": str(user_id), "assignee_name": name, "open_count": count}
                for user_id, name, count in workload_rows
            ],
        }

    if "ai_agents" in modules:
        settings_row = (
            await db.execute(
                select(OrganizationSettings.ai_enabled, OrganizationSettings.ai_monthly_cost_cap_usd).where(
                    OrganizationSettings.organization_id == org_id
                )
            )
        ).one_or_none()
        if settings_row is not None and settings_row.ai_enabled:
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            spend = (
                await db.execute(
                    select(func.coalesce(func.sum(AgentRun.cost_usd), 0.0)).where(
                        AgentRun.organization_id == org_id, AgentRun.started_at >= month_start
                    )
                )
            ).scalar_one()
            result["ai_usage"] = {
                "spend_this_month_usd": round(float(spend or 0.0), 4),
                "monthly_cap_usd": settings_row.ai_monthly_cost_cap_usd,
            }
        # ai disabled, or (shouldn't happen post-seed) no settings row: omit entirely.

    return result


@router.get("/auditor-overview")
async def auditor_overview(
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(org_scope),
):
    """Sections: audit activity + privileged actions (module
    `audit_logs`), incidents by status (module `incidents`), asset
    count (module `assets`)."""
    _require_org_scoped(scope)
    modules = await _effective_modules(db, scope)
    org_id = scope.organization_id
    now = utcnow()
    result: dict = {}

    if "audit_logs" in modules:
        day_ago = now - timedelta(hours=24)
        week_ago = now - timedelta(days=7)
        last_24h = (
            await db.execute(
                select(func.count(AuditLog.id)).where(
                    AuditLog.organization_id == org_id, AuditLog.created_at >= day_ago
                )
            )
        ).scalar_one()
        last_7d = (
            await db.execute(
                select(func.count(AuditLog.id)).where(
                    AuditLog.organization_id == org_id, AuditLog.created_at >= week_ago
                )
            )
        ).scalar_one()
        top_action_rows = (
            await db.execute(
                select(AuditLog.action, func.count(AuditLog.id))
                .where(AuditLog.organization_id == org_id, AuditLog.created_at >= week_ago)
                .group_by(AuditLog.action)
                .order_by(func.count(AuditLog.id).desc())
                .limit(5)
            )
        ).all()
        result["audit_activity"] = {
            "last_24h": last_24h,
            "last_7d": last_7d,
            "top_actions": [{"action": action, "count": count} for action, count in top_action_rows],
        }

        privileged_rows = (
            await db.execute(
                select(AuditLog)
                .where(
                    AuditLog.organization_id == org_id,
                    AuditLog.created_at >= week_ago,
                    AuditLog.action.in_(PRIVILEGED_ACTIONS),
                )
                .order_by(AuditLog.created_at.desc())
                .limit(PRIVILEGED_ACTIONS_OVERVIEW_LIMIT)
            )
        ).scalars().all()
        result["privileged_actions_7d"] = [
            {
                "id": str(row.id),
                "action": row.action,
                "actor_type": row.actor_type.value,
                "actor_id": str(row.actor_id) if row.actor_id else None,
                "target_type": row.target_type,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in privileged_rows
        ]

    if "incidents" in modules:
        status_rows = (
            await db.execute(
                select(Incident.status, func.count(Incident.id))
                .where(Incident.organization_id == org_id)
                .group_by(Incident.status)
            )
        ).all()
        result["incidents_by_status"] = {status.value: count for status, count in status_rows}

    if "assets" in modules:
        result["asset_count"] = (
            await db.execute(
                select(func.count(Asset.id)).where(Asset.organization_id == org_id, Asset.status != "retired")
            )
        ).scalar_one()

    return result
