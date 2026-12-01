from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.routers import (
    admin_organizations,
    admin_oversight,
    admin_soc,
    agent,
    ai,
    alerts,
    approvals,
    assignment_rules,
    assets,
    audit_logs,
    auth,
    detection,
    devices,
    event_sources,
    events,
    incidents,
    invitations,
    notifications,
    organization,
    palette,
    profile,
    reports,
    sla_policies,
    stats,
    tickets,
)

app = FastAPI(title="SentinelX API")

# Allows the React dev server (Vite, running on port 5173) to call this API
# directly from the browser during development.
#
# Dev sharing (npm run dev:share) may add extra origins (a LAN IP or a
# tunnel URL) via the DEV_SHARE_ORIGINS env var for that one session. The
# extras are applied only when ENV=dev -- never a wildcard, and a non-
# allow-listed origin stays rejected even while sharing is active (see
# tests/test_cors.py).
def _cors_allow_origins() -> list[str]:
    if settings.env.lower() != "dev":
        return ["http://localhost:5173"]
    origins = ["http://localhost:5173"]
    for chunk in settings.dev_share_origins.split(","):
        origin = chunk.strip().rstrip("/")
        # "*" is refused explicitly -- sharing is opt-in per origin, never
        # an open proxy for any site.
        if origin and origin != "*" and origin not in origins:
            origins.append(origin)
    return origins


def configure_cors(target: FastAPI) -> None:
    """Applies the CORS middleware with the current allow-list. A function
    (not inline) so tests can build a scratch app with exactly the same
    configuration instead of mutating the real app's middleware stack."""
    target.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_allow_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


configure_cors(app)


# S9 STEP 4: a generic cap on request body size, applied to every route
# except the two kinds that already enforce their own, purpose-built
# limit -- event ingestion (events_max_request_bytes, batch-size aware;
# see routers/events.py) and the evidence-upload endpoints
# (evidence_max_upload_mb, file-content aware; see evidence.py). Without
# this, any other JSON endpoint (authenticated or anonymous) would
# accept an arbitrarily large body.
MAX_REQUEST_BODY_BYTES = 1_048_576  # ~1 MiB


def _body_limit_exempt(path: str) -> bool:
    return path == "/api/v1/events" or path.endswith("/evidence/upload")


@app.middleware("http")
async def limit_request_body_size(request: Request, call_next):
    if _body_limit_exempt(request.url.path):
        return await call_next(request)

    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_REQUEST_BODY_BYTES:
        return JSONResponse({"detail": "Request body too large."}, status_code=413)

    body = await request.body()
    if len(body) > MAX_REQUEST_BODY_BYTES:
        return JSONResponse({"detail": "Request body too large."}, status_code=413)

    return await call_next(request)


@app.middleware("http")
async def add_security_headers(request, call_next):
    """Basic hardening headers applied to every response."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    # "no-referrer" rather than the old "strict-origin-when-cross-origin"
    # (S9 STEP 4): this API never needs the Referer header itself, and a
    # cross-origin request from here (e.g. a link out of an alert/report)
    # should not leak which internal page the request came from either.
    response.headers["Referrer-Policy"] = "no-referrer"
    # Minimal allow-list: this is a JSON API with no first-party use of
    # any of these browser features, so every one of them is denied
    # outright rather than left to the browser's own defaults.
    response.headers["Permissions-Policy"] = (
        "geolocation=(), microphone=(), camera=(), payment=(), usb=(), interest-cohort=()"
    )
    if settings.env.lower() == "prod":
        # Only sent for ENV=prod (never dev, where the frontend is
        # plain http://localhost -- HSTS would otherwise force https on
        # a dev box that doesn't serve it): tells the browser to require
        # https for this host for a year, including subdomains.
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.get("/api/v1/health")
async def health(db: AsyncSession = Depends(get_db)):
    result = await db.execute(text("SELECT 1"))
    return {"status": "ok", "db": result.scalar() == 1}


app.include_router(auth.router)
app.include_router(stats.router)
app.include_router(admin_organizations.router)
app.include_router(admin_soc.router)
app.include_router(organization.router)
app.include_router(invitations.router)
app.include_router(assets.router)
app.include_router(event_sources.router)
app.include_router(events.router)
app.include_router(detection.router)
app.include_router(alerts.router)
app.include_router(incidents.router)
app.include_router(tickets.router)
app.include_router(approvals.router)
app.include_router(assignment_rules.router)
app.include_router(notifications.router)
app.include_router(ai.router)
app.include_router(devices.router)
app.include_router(agent.router)
app.include_router(admin_oversight.router)
app.include_router(profile.router)
app.include_router(reports.router)
app.include_router(sla_policies.router)
app.include_router(palette.router)
app.include_router(audit_logs.router)
