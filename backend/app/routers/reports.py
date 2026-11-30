"""
Reports module: live summary, saved report snapshots and CSV export.

Every role whose effective access includes the `reports` module can read
the summary and generate a report; scoping is the usual one -- an
organization's own accounts see only their organization, a
platform_soc_analyst only their assigned organizations, super_admin
every organization (optionally narrowed with ?organization_id=).

Generated reports are persisted in `reports` (content is a JSONB
snapshot of the summary at generation time), so a report handed to an
auditor later still says what the data looked like then, not what it
looks like now. Generation and CSV export are both audited; neither
audit row's `details` carries the report's actual content.

See docs/API_CONTRACT.md "Reports" for every formula and
docs/DECISIONS.md "S2 Reports" for why each ambiguous choice was made
the way it was.
"""

import io
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import require_module, soc_visible_organization_ids
from app.audit import audit_from_scope
from app.database import get_db
from app.models import ActorType, AdminLevel, Organization, Report, ReportType, UserRole
from app.modules import ModuleKey
from app.reports import build_report, report_csv
from app.scope import Scope
from app.timeutils import parse_query_time, utcnow

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

REPORT_LABELS = {
    ReportType.incident.value: "Incident",
    ReportType.management.value: "Management",
    ReportType.sla.value: "SLA",
    ReportType.audit.value: "Audit",
}

# docs/DECISIONS.md "Auditor's visible report types": the auditor role
# is compliance-facing, not operational -- management (AI spend,
# approvals) and sla (ticket/assignee workload) stay out of reach.
# Enforced here, in generate_report, not only in the frontend.
AUDITOR_ALLOWED_TYPES = {ReportType.incident, ReportType.audit}

MAX_WINDOW_DAYS = 366
DEFAULT_WINDOW_DAYS = 30


def _err(code: str, message: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


async def _visible_organization_ids(
    db: AsyncSession, scope: Scope, organization_id: uuid.UUID | None
) -> list[uuid.UUID] | None:
    """Resolve the report's organization scope, rejecting an id the
    caller can't see. Returns None for super_admin's "all organizations".
    """
    if scope.organization_id is not None:
        if organization_id is not None and organization_id != scope.organization_id:
            raise _err("report_scope_not_found", "Organization not found.", status_code=404)
        return [scope.organization_id]

    if scope.role == AdminLevel.super_admin.value:
        visible: list[uuid.UUID] | None = None
    else:
        visible = await soc_visible_organization_ids(db, scope)

    if organization_id is None:
        return visible

    if visible is not None and organization_id not in visible:
        raise _err("report_scope_not_found", "Organization not found.", status_code=404)
    return [organization_id]


def _resolve_period(
    days: int | None, date_from: str | None, date_to: str | None
) -> tuple[datetime, datetime]:
    """Either `days` (1..366, counting back from now) or an explicit
    `date_from`/`date_to` pair -- never both. `date_from > date_to` or
    a window over 366 days is 400 invalid_time_range (this module's own
    check, not the general require_ordered_range helper, which uses
    422 -- see docs/DECISIONS.md)."""
    has_range = date_from is not None or date_to is not None
    if has_range and days is not None:
        raise _err(
            "invalid_time_range",
            "Pass either days, or date_from/date_to, not both.",
        )
    if has_range:
        if date_from is None or date_to is None:
            raise _err("invalid_time_range", "date_from and date_to must both be given together.")
        start = parse_query_time(date_from, "date_from")
        end = parse_query_time(date_to, "date_to")
    else:
        end = utcnow()
        start = end - timedelta(days=days if days is not None else DEFAULT_WINDOW_DAYS)

    if start > end:
        raise _err("invalid_time_range", "date_from must not be after date_to.")
    if (end - start).days > MAX_WINDOW_DAYS:
        raise _err("invalid_time_range", f"The report window must not exceed {MAX_WINDOW_DAYS} days.")
    return start, end


def _row(report: Report, organization_name: str | None) -> dict:
    return {
        "id": str(report.id),
        "organization_id": str(report.organization_id),
        "organization_name": organization_name,
        "report_type": report.report_type.value,
        "title": report.title,
        "period_start": report.period_start.isoformat() if report.period_start else None,
        "period_end": report.period_end.isoformat() if report.period_end else None,
        "generated_by_type": report.generated_by_type.value,
        "generated_by_id": str(report.generated_by_id) if report.generated_by_id else None,
        "created_at": report.created_at.isoformat() if report.created_at else None,
    }


async def _get_visible_report(
    db: AsyncSession, scope: Scope, report_id: uuid.UUID
) -> tuple[Report, str | None]:
    report = (await db.execute(select(Report).where(Report.id == report_id))).scalar_one_or_none()
    if report is None:
        raise _err("report_not_found", "Report not found.", status_code=404)

    if scope.organization_id is not None:
        if report.organization_id != scope.organization_id:
            raise _err("report_not_found", "Report not found.", status_code=404)
    elif scope.role != AdminLevel.super_admin.value:
        visible = await soc_visible_organization_ids(db, scope)
        if report.organization_id not in (visible or []):
            raise _err("report_not_found", "Report not found.", status_code=404)

    organization = await db.get(Organization, report.organization_id)
    return report, organization.name if organization else None


def _parse_report_type(raw: str) -> ReportType:
    try:
        return ReportType(raw)
    except ValueError:
        raise _err(
            "invalid_report_type",
            f"report_type must be one of: {', '.join(REPORT_LABELS)}.",
        )


@router.get("/summary")
async def reports_summary(
    report_type: str = Query(default=ReportType.incident.value),
    days: int | None = Query(default=None, ge=1, le=MAX_WINDOW_DAYS),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    organization_id: uuid.UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.reports.value)),
):
    """Live aggregate over the resolved window -- not persisted."""
    rtype = _parse_report_type(report_type)
    org_ids = await _visible_organization_ids(db, scope, organization_id)
    start, end = _resolve_period(days, date_from, date_to)
    return await build_report(db, org_ids, rtype, start, end)


@router.get("")
async def list_reports(
    organization_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.reports.value)),
):
    org_ids = await _visible_organization_ids(db, scope, organization_id)
    stmt = select(Report, Organization.name).join(Organization, Organization.id == Report.organization_id)
    if org_ids is not None:
        stmt = stmt.where(Report.organization_id.in_(org_ids))
    stmt = stmt.order_by(Report.created_at.desc()).limit(limit)
    rows = (await db.execute(stmt)).all()
    return {"reports": [_row(report, name) for report, name in rows]}


class GenerateReportRequest(BaseModel):
    report_type: str
    days: int | None = Field(default=None, ge=1, le=MAX_WINDOW_DAYS)
    date_from: str | None = None
    date_to: str | None = None
    organization_id: uuid.UUID | None = None


@router.post("/generate", status_code=201)
async def generate_report(
    payload: GenerateReportRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.reports.value, write=True)),
):
    report_type = _parse_report_type(payload.report_type)

    if scope.role == UserRole.auditor.value and report_type not in AUDITOR_ALLOWED_TYPES:
        raise _err(
            "report_type_not_allowed_for_role",
            "The auditor role may only generate incident and audit reports.",
            status_code=403,
        )

    org_ids = await _visible_organization_ids(db, scope, payload.organization_id)
    if not org_ids:
        # A snapshot belongs to exactly one organization -- super_admin
        # and a platform SOC analyst with several assignments must pick one.
        raise _err(
            "organization_required",
            "Choose an organization to generate a report for.",
        )

    organization_id = org_ids[0]
    start, end = _resolve_period(payload.days, payload.date_from, payload.date_to)
    content = await build_report(db, [organization_id], report_type, start, end)

    label = REPORT_LABELS[report_type.value]
    title = f"{label} report - {start:%b %d, %Y} to {end:%b %d, %Y}"
    report = Report(
        organization_id=organization_id,
        report_type=report_type,
        title=title,
        period_start=start,
        period_end=end,
        generated_by_type=ActorType.admin if scope.account_type == "admin" else ActorType.user,
        generated_by_id=scope.user_id,
        content=content,
    )
    db.add(report)
    await db.flush()

    await audit_from_scope(
        db,
        scope,
        "report.generate",
        organization_id=organization_id,
        target_type="report",
        target_id=report.id,
        request=request,
        after={
            "report_type": report_type.value,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
        },
    )
    await db.commit()
    await db.refresh(report)

    organization = await db.get(Organization, organization_id)
    return _row(report, organization.name if organization else None)


@router.get("/{report_id}")
async def get_report(
    report_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.reports.value)),
):
    report, organization_name = await _get_visible_report(db, scope, report_id)
    body = _row(report, organization_name)
    body["content"] = report.content
    return body


@router.get("/{report_id}/csv")
async def download_report_csv(
    report_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.reports.value)),
):
    report, _organization_name = await _get_visible_report(db, scope, report_id)
    buffer = io.StringIO()
    buffer.write(report_csv(report.content or {}))

    await audit_from_scope(
        db,
        scope,
        "report.export",
        organization_id=report.organization_id,
        target_type="report",
        target_id=report.id,
        request=request,
        after={"report_type": report.report_type.value},
    )
    await db.commit()

    # Fixed, non-user-controlled filename pattern -- never built from
    # report.title or any other user-influenced text.
    filename = f"report-{report.report_type.value}-{report.created_at:%Y-%m-%d}.csv"
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
