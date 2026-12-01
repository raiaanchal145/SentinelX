"""
Shared route-classification logic for S9's security hardening pass --
used by both backend/scripts/route_inventory.py (the human-readable
report, STEP 1) and backend/tests/test_route_matrix.py (the enforced
test matrix, STEP 2), so the two can never silently drift apart: one
route always gets one classification, read by both.

Classifies auth as:
  - "session": the route's dependency tree reaches
    app.scope.get_current_account, however many layers of org_scope /
    require_module / require_roles / require_admin /
    require_active_organization wrap it.
  - "manual-header": the endpoint's OWN signature declares a parameter
    literally named "authorization" with no Depends chain at all -- the
    event-source / device-agent API-key paths, which read the header
    and authenticate by hand inside the function body (never surfaces
    in route.dependant.dependencies, since FastAPI treats it as a plain
    header parameter, not a sub-dependency).
  - "none": no recognizable auth at all. Expected ONLY for the routes
    in EXPECTED_NO_SESSION_AUTH below -- anything else classified
    "none" is a bug (a route that forgot its auth dependency), which is
    exactly what test_route_matrix.py's
    test_every_unauthenticated_route_is_explicitly_allowlisted enforces
    as a hard failure, not just a report line.

Also recovers, for a require_module(key, write=...)-guarded route, the
module `key` and `write` flag straight from that dependency closure's
free variables (`require_module` returns an inner function named
`_check`; `key`/`write` live in its `__closure__`/`co_freevars`, not in
any attribute FastAPI exposes on the route itself) -- and similarly the
`roles` tuple for a require_roles(...)-guarded route.
"""

from __future__ import annotations

import inspect

from fastapi.routing import APIRoute

from app.scope import get_current_account

# The only routes this module expects to see classified "none" or
# "manual-header". Anything else in either bucket is an S9
# STOP-AFTER-STEP-1-style finding -- a route that forgot its auth.
#
# The two devices.py entries were confirmed deliberate (Dec 2026, S9
# STEP 1 live run): both sit under a `# Public / Preview Endpoints`
# comment in routers/devices.py. consent-categories is static,
# non-sensitive reference data (consent category definitions + the
# current disclosure text version) needed before any session exists.
# enrollment-tokens/{token}/preview is the device-enrollment analogue
# of the already-public invite lookup: a single-use token IN THE PATH
# is the de facto authentication (404 on unknown, 410 on
# revoked/expired), used to render the consent screen before the
# device has an API key or the user has a session.
EXPECTED_NO_SESSION_AUTH: dict[tuple[str, str], str] = {
    ("GET", "/api/v1/health"): "none",
    ("POST", "/api/v1/auth/login"): "none",
    ("POST", "/api/v1/auth/login-2fa"): "none",
    ("POST", "/api/v1/auth/forgot-password"): "none",
    ("POST", "/api/v1/auth/reset-password"): "none",
    ("POST", "/api/v1/auth/verify-email"): "none",
    ("POST", "/api/v1/auth/resend-verification"): "none",
    ("GET", "/api/v1/invitations/{token}"): "none",
    ("POST", "/api/v1/invitations/accept"): "none",
    ("POST", "/api/v1/events"): "manual-header",
    ("POST", "/api/v1/agent/enroll"): "none",
    ("POST", "/api/v1/agent/heartbeat"): "manual-header",
    ("GET", "/api/v1/agent/config"): "manual-header",
    ("GET", "/api/v1/devices/consent-categories"): "none",
    ("GET", "/api/v1/devices/enrollment-tokens/{token}/preview"): "none",
}


def closure_vars(fn) -> dict:
    """The free-variable values closed over by `fn`, keyed by name --
    the only way to recover require_module(key, write)'s/require_roles(
    *roles)'s own arguments once they're buried in a closure FastAPI
    hands back as a plain callable."""
    if not getattr(fn, "__closure__", None):
        return {}
    return dict(zip(fn.__code__.co_freevars, (c.cell_contents for c in fn.__closure__)))


def walk_dependencies(dependant, seen=None) -> list:
    """Flattens FastAPI's whole dependency tree (sub-dependencies of
    sub-dependencies, recursively) into one list of Dependant objects,
    so a dependency buried under 2-3 wrapping layers (require_module ->
    org_scope -> get_current_account) is still found."""
    if seen is None:
        seen = set()
    out = []
    for dep in getattr(dependant, "dependencies", []) or []:
        if id(dep) in seen:
            continue
        seen.add(id(dep))
        out.append(dep)
        out.extend(walk_dependencies(dep, seen))
    return out


def classify_route(route: APIRoute) -> dict:
    """Returns {"auth": ..., "module": ..., "write": ..., "role_gate":
    ..., "org_scoped": ...} for one route -- see the module docstring
    for what each auth value means."""
    deps = walk_dependencies(route.dependant)
    calls = [d.call for d in deps if d.call is not None]

    session = any(c is get_current_account for c in calls)

    module_key = None
    module_write = None
    role_gate = None
    for c in calls:
        qualname = getattr(c, "__qualname__", "")
        if qualname.startswith("require_module.<locals>"):
            cv = closure_vars(c)
            module_key = cv.get("key", module_key)
            module_write = cv.get("write", module_write)
        elif qualname.startswith("require_roles.<locals>"):
            cv = closure_vars(c)
            role_gate = cv.get("roles", role_gate)

    try:
        sig = inspect.signature(route.endpoint)
        manual_header = any(p.name == "authorization" for p in sig.parameters.values())
    except (TypeError, ValueError):
        manual_header = False

    if session:
        auth = "session"
    elif manual_header:
        auth = "manual-header"
    else:
        auth = "none"

    try:
        src = inspect.getsource(route.endpoint)
        org_scoped = "yes" if "organization_id" in src else "no"
    except (OSError, TypeError):
        org_scoped = "unknown"

    return {
        "auth": auth,
        "module": module_key,
        "write": module_write,
        "role_gate": sorted(role_gate) if role_gate else None,
        "org_scoped": org_scoped,
    }


def list_routes(app) -> list[dict]:
    """One row per (method, APIRoute) -- `route` is the live APIRoute
    object itself (callers build request paths/bodies from it), plus
    the classify_route() fields, for every APIRoute registered on
    `app`. Sorted by (path, method) for stable, readable output."""
    rows = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        methods = sorted(m for m in route.methods if m != "HEAD")
        info = classify_route(route)
        for method in methods:
            rows.append({"method": method, "path": route.path, "route": route, **info})
    rows.sort(key=lambda r: (r["path"], r["method"]))
    return rows
