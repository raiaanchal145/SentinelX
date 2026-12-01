"""
SLA policies: READ-ONLY for now (S5/P24).

CONTEXT: sla_policies already exists as its own table (seeded with 4
default rows -- P1..P4 -- on organization creation by
app/tickets.py::seed_default_sla_policies) and is already read by the
ticket pipeline's SLA stamping, but no endpoint exposed it at all
before this milestone. S5's own prompt is explicit: if no read/write
endpoint exists yet, add a read-only view and note the scope decision
in docs/DECISIONS.md rather than building the edit path too. That's
what this router is -- GET only, no PATCH.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import SlaPolicy, UserRole
from app.scope import Scope, org_scope

router = APIRouter(prefix="/api/v1/sla-policies", tags=["sla-policies"])


def _err(code: str, message: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


async def _sla_read_gate(scope: Scope = Depends(org_scope)) -> Scope:
    """Same administrative audience as assignment rules and detection
    rules: owner or security_manager. Not widened beyond that -- this
    is read-only config info, not a per-ticket SLA status view (that's
    the ticket detail page's job)."""
    if scope.organization_id is None:
        raise _err("platform_admin_not_supported", "Platform accounts cannot read SLA policies here.", 403)
    if scope.account_type == "admin":
        return scope  # organization_admin
    if scope.role == UserRole.security_manager.value:
        return scope
    raise _err("sla_policies_read_required", "Only the organization owner or a security manager can view SLA policies.", 403)


def _row(policy: SlaPolicy) -> dict:
    return {
        "id": str(policy.id),
        "priority": policy.priority,
        "acknowledge_minutes": policy.acknowledge_minutes,
        "resolve_minutes": policy.resolve_minutes,
        "business_hours_only": policy.business_hours_only,
        "created_at": policy.created_at.isoformat() if policy.created_at else None,
    }


@router.get("")
async def list_sla_policies(
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(_sla_read_gate),
) -> dict:
    rows = (
        await db.execute(
            select(SlaPolicy).where(SlaPolicy.organization_id == scope.organization_id).order_by(SlaPolicy.priority)
        )
    ).scalars().all()
    return {"sla_policies": [_row(r) for r in rows], "editable": False}
