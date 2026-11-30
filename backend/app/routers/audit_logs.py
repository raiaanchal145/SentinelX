"""
Audit log API (S3; docs/API_CONTRACT.md "Audit logs").

GET  /api/v1/audit-logs         -- filtered, keyset-paginated read of
                                    audit_logs, gated by the `audit_logs`
                                    module (security_manager and the
                                    auditor get read; the auditor's
                                    write level is export only -- there
                                    is no write/edit path to audit_logs
                                    from this API at all, it is
                                    append-only).
GET  /api/v1/audit-logs/export  -- same filters as CSV, capped at
                                    AUDIT_EXPORT_MAX_ROWS rows, gated at
                                    write level (export-only "write").

Scoping is the usual one: an organization's own accounts (owner,
security_manager, auditor) see only their organization; a
platform_soc_analyst sees only soc_visible_organization_ids(); a
super_admin sees every organization, optionally narrowed with
?organization_id=.

Redaction: `details` never goes out verbatim -- _redact_details() strips
any key that looks like a credential (password/token/secret/key/code/
hash/authorization, case-insensitively) and truncates long string
values, both in the JSON response and the CSV export.
"""

from __future__ import annotations

import base64
import csv
import io
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import require_module, soc_visible_organization_ids
from app.audit import audit_from_scope
from app.database import get_db
from app.models import Admin, AdminLevel, AuditLog, User
from app.modules import ModuleKey
from app.scope import Scope, org_scope
from app.timeutils import parse_query_time

router = APIRouter(prefix="/api/v1/audit-logs", tags=["audit-logs"])

AUDIT_EXPORT_MAX_ROWS = 10_000
DEFAULT_LIMIT = 50
MAX_LIMIT = 200

# Case-insensitive substring match against the detail key name -- this
# catches "password", "new_password", "api_key", "auth_token",
# "secret_key", "password_hash", "Authorization", etc. without having
# to enumerate every field name that will ever be logged.
_REDACTED_KEY_MARKERS = ("password", "token", "secret", "key", "code", "hash", "authorization")
_MAX_DETAIL_STRING = 500


def _err(code: str, message: str, status_code: int = 400):
    from fastapi import HTTPException

    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _looks_sensitive(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _REDACTED_KEY_MARKERS)


def _redact_details(value):
    """Recursively strip credential-shaped keys and truncate long
    strings. `details` is always a small plain JSON value (see
    app/audit.py's own docstring: "short plain-dict summaries, not full
    row dumps"), so a straightforward recursive walk is enough -- no
    need to guard against pathological depth or size here."""
    if isinstance(value, dict):
        out = {}
        for key, inner in value.items():
            if _looks_sensitive(str(key)):
                out[key] = "[redacted]"
            else:
                out[key] = _redact_details(inner)
        return out
    if isinstance(value, list):
        return [_redact_details(item) for item in value]
    if isinstance(value, str) and len(value) > _MAX_DETAIL_STRING:
        return value[:_MAX_DETAIL_STRING] + "...[truncated]"
    return value


def _encode_cursor(created_at: datetime, id_: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{id_}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created_at_raw, id_raw = raw.split("|", 1)
        return datetime.fromisoformat(created_at_raw), uuid.UUID(id_raw)
    except Exception as exc:  # noqa: BLE001 -- any malformed cursor is 400
        raise _err("invalid_cursor", "Invalid pagination cursor.", 400) from exc


async def _visible_organization_ids(
    db: AsyncSession, scope: Scope, organization_id: uuid.UUID | None
) -> list[uuid.UUID] | None:
    """None means "every organization" (super_admin only)."""
    if scope.organization_id is not None:
        if organization_id is not None and organization_id != scope.organization_id:
            raise _err("audit_log_scope_not_found", "Organization not found.", 404)
        return [scope.organization_id]

    if scope.role == AdminLevel.super_admin.value:
        visible: list[uuid.UUID] | None = None
    else:
        visible = await soc_visible_organization_ids(db, scope)

    if organization_id is None:
        return visible
    if visible is not None and organization_id not in visible:
        raise _err("audit_log_scope_not_found", "Organization not found.", 404)
    return [organization_id]


def _apply_filters(
    stmt,
    *,
    action: str | None,
    q: str | None,
    actor_type: str | None,
    actor_id: uuid.UUID | None,
    target_type: str | None,
    target_id: uuid.UUID | None,
    time_from: datetime | None,
    time_to: datetime | None,
):
    if action:
        stmt = stmt.where(AuditLog.action.like(f"{action}%"))
    if q:
        stmt = stmt.where(AuditLog.action.ilike(f"%{q}%"))
    if actor_type:
        stmt = stmt.where(AuditLog.actor_type == actor_type)
    if actor_id:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if target_type:
        stmt = stmt.where(AuditLog.target_type == target_type)
    if target_id:
        stmt = stmt.where(AuditLog.target_id == target_id)
    if time_from:
        stmt = stmt.where(AuditLog.created_at >= time_from)
    if time_to:
        stmt = stmt.where(AuditLog.created_at <= time_to)
    return stmt


async def _actor_lookup(db: AsyncSession, rows: list[AuditLog]) -> dict[tuple[str, uuid.UUID], dict]:
    """One batched query per actor table (never one query per row) --
    returns {(actor_type_value, actor_id): {"name": ..., "role": ...}}."""
    admin_ids = {row.actor_id for row in rows if row.actor_type.value == "admin" and row.actor_id}
    user_ids = {row.actor_id for row in rows if row.actor_type.value == "user" and row.actor_id}

    out: dict[tuple[str, uuid.UUID], dict] = {}
    if admin_ids:
        admins = (await db.execute(select(Admin).where(Admin.id.in_(admin_ids)))).scalars().all()
        for admin in admins:
            out[("admin", admin.id)] = {"name": admin.name, "role": admin.admin_level.value}
    if user_ids:
        users = (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()
        for user in users:
            out[("user", user.id)] = {"name": user.name, "role": user.role.value}
    return out


def _actor_name_role(entry: AuditLog, lookup: dict) -> tuple[str | None, str | None]:
    actor_type = entry.actor_type.value
    if actor_type == "ai_agent":
        return "AI Agent", "ai_agent"
    if actor_type == "system":
        return "System", "system"
    found = lookup.get((actor_type, entry.actor_id)) if entry.actor_id else None
    if found is None:
        return None, None
    return found["name"], found["role"]


def _row(entry: AuditLog, lookup: dict) -> dict:
    actor_name, actor_role = _actor_name_role(entry, lookup)
    return {
        "id": str(entry.id),
        "action": entry.action,
        "actor_type": entry.actor_type.value,
        "actor_id": str(entry.actor_id) if entry.actor_id else None,
        "actor_name": actor_name,
        "actor_role": actor_role,
        "target_type": entry.target_type,
        "target_id": str(entry.target_id) if entry.target_id else None,
        "organization_id": str(entry.organization_id) if entry.organization_id else None,
        "ip": entry.ip,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
        "details": _redact_details(entry.details) if entry.details is not None else None,
    }


@router.get("")
async def list_audit_logs(
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.audit_logs.value)),
    organization_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    q: str | None = Query(default=None),
    actor_type: str | None = Query(default=None),
    actor_id: uuid.UUID | None = Query(default=None),
    target_type: str | None = Query(default=None),
    target_id: uuid.UUID | None = Query(default=None),
    time_from: str | None = Query(default=None),
    time_to: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
):
    org_ids = await _visible_organization_ids(db, scope, organization_id)
    parsed_from = parse_query_time(time_from, "time_from") if time_from else None
    parsed_to = parse_query_time(time_to, "time_to") if time_to else None

    stmt = select(AuditLog)
    if org_ids is not None:
        stmt = stmt.where(AuditLog.organization_id.in_(org_ids))
    stmt = _apply_filters(
        stmt,
        action=action,
        q=q,
        actor_type=actor_type,
        actor_id=actor_id,
        target_type=target_type,
        target_id=target_id,
        time_from=parsed_from,
        time_to=parsed_to,
    )

    if cursor:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        stmt = stmt.where(
            (AuditLog.created_at < cursor_created_at)
            | ((AuditLog.created_at == cursor_created_at) & (AuditLog.id < cursor_id))
        )

    stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    rows = (await db.execute(stmt.limit(limit + 1))).scalars().all()

    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = _encode_cursor(last.created_at, last.id)

    lookup = await _actor_lookup(db, rows)
    return {"entries": [_row(row, lookup) for row in rows], "next_cursor": next_cursor}


@router.get("/export")
async def export_audit_logs(
    request: Request,
    db: AsyncSession = Depends(get_db),
    scope: Scope = Depends(require_module(ModuleKey.audit_logs.value, write=True)),
    organization_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    q: str | None = Query(default=None),
    actor_type: str | None = Query(default=None),
    actor_id: uuid.UUID | None = Query(default=None),
    target_type: str | None = Query(default=None),
    target_id: uuid.UUID | None = Query(default=None),
    time_from: str | None = Query(default=None),
    time_to: str | None = Query(default=None),
):
    org_ids = await _visible_organization_ids(db, scope, organization_id)
    parsed_from = parse_query_time(time_from, "time_from") if time_from else None
    parsed_to = parse_query_time(time_to, "time_to") if time_to else None

    stmt = select(AuditLog)
    if org_ids is not None:
        stmt = stmt.where(AuditLog.organization_id.in_(org_ids))
    stmt = _apply_filters(
        stmt,
        action=action,
        q=q,
        actor_type=actor_type,
        actor_id=actor_id,
        target_type=target_type,
        target_id=target_id,
        time_from=parsed_from,
        time_to=parsed_to,
    )
    stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())

    rows = (await db.execute(stmt.limit(AUDIT_EXPORT_MAX_ROWS + 1))).scalars().all()
    if len(rows) > AUDIT_EXPORT_MAX_ROWS:
        raise _err(
            "audit_export_too_large",
            f"This export would include more than {AUDIT_EXPORT_MAX_ROWS} rows. Narrow the filters (date range, action, actor) and try again.",
            413,
        )

    lookup = await _actor_lookup(db, rows)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "created_at", "action", "actor_type", "actor_name", "actor_role", "target_type", "target_id", "organization_id", "ip", "details"])
    for entry in rows:
        actor_name, actor_role = _actor_name_role(entry, lookup)
        redacted = _redact_details(entry.details) if entry.details is not None else None
        writer.writerow(
            [
                str(entry.id),
                entry.created_at.isoformat() if entry.created_at else "",
                entry.action,
                entry.actor_type.value,
                actor_name or "",
                actor_role or "",
                entry.target_type or "",
                str(entry.target_id) if entry.target_id else "",
                str(entry.organization_id) if entry.organization_id else "",
                entry.ip or "",
                "" if redacted is None else _json_dumps(redacted),
            ]
        )

    await audit_from_scope(
        db,
        scope,
        "audit_log.export",
        request=request,
        after={
            "row_count": len(rows),
            "action": action,
            "q": q,
            "actor_type": actor_type,
            "target_type": target_type,
            "time_from": time_from,
            "time_to": time_to,
            "organization_id": str(organization_id) if organization_id else None,
        },
    )
    await db.commit()

    filename = f"audit-logs-{_now_date_str()}.csv"
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _json_dumps(value) -> str:
    import json

    return json.dumps(value, separators=(",", ":"), default=str)


def _now_date_str() -> str:
    from app.timeutils import utcnow

    return utcnow().strftime("%Y-%m-%d")
