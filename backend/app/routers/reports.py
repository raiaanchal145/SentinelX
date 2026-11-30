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
looks like now. Generation is audited like every other write.
"""

import io
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import require_module, soc_visible_organization_ids
from app.audit import audit_from_scope
from app.database import get_db
from app.models import ActorType, AdminLevel, Organization, Report, ReportType
from app.modules import ModuleKey
from app.reports import build_report, report_csv
from app.scope import Scope

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

REPORT_LABELS = {
    ReportType.incident.value: "Incident",
    ReportType.management.value: "Management",
    ReportType.sla.value: "SLA",
    ReportType.audit.value: "Audit",
}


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


def _period(days: int) -> tuple[datetime, datetime]:
    end = datetime.now(timezone.utc)
    return end - timedelta(days=days), end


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


@router.get("/summary")
async def reports_summary(
    days: int = Query(default=30, ge=1, le=365),
    organization_id: uuid.UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.reports.value)),
):
    """Live aggregate over the last `days` days -- not persisted."""
    org_ids = await _visible_organization_ids(db, scope, organization_id)
    start, end = _period(days)
    return await build_report(db, org_ids, start, end)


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
    days: int = Field(default=30, ge=1, le=365)
    organization_id: uuid.UUID | None = None


@router.post("/generate", status_code=201)
async def generate_report(
    payload: GenerateReportRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.reports.value, write=True)),
):
    try:
        report_type = ReportType(payload.report_type)
    except ValueError:
        raise _err(
            "invalid_report_type",
            f"report_type must be one of: {', '.join(REPORT_LABELS)}.",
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
    start, end = _period(payload.days)
    content = await build_report(db, [organization_id], start, end)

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
        after={"report_type": report_type.value, "days": payload.days},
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
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.reports.value)),
):
    report, _organization_name = await _get_visible_report(db, scope, report_id)
    buffer = io.StringIO()
    buffer.write(report_csv(report.content or {}))
    filename = f"sentinelx-{report.report_type.value}-{report.id}.csv"
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
