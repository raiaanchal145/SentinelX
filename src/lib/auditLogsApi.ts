import { API_BASE } from "./apiBase"
import { ApiError, request } from "./api"

export type AuditLogEntry = {
  id: string
  action: string
  actor_type: "admin" | "user" | "ai_agent" | "system"
  actor_id: string | null
  actor_name: string | null
  actor_role: string | null
  target_type: string | null
  target_id: string | null
  organization_id: string | null
  ip: string | null
  created_at: string | null
  // Already redacted server-side -- never the raw row. See
  // docs/API_CONTRACT.md "Audit logs".
  details: Record<string, unknown> | null
}

export type AuditLogFilters = {
  action?: string
  q?: string
  actor_type?: string
  actor_id?: string
  target_type?: string
  target_id?: string
  time_from?: string
  time_to?: string
  organization_id?: string
}

function buildQuery(filters: AuditLogFilters, extra?: Record<string, string>): string {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) {
    if (value) query.set(key, value)
  }
  if (extra) {
    for (const [key, value] of Object.entries(extra)) {
      if (value) query.set(key, value)
    }
  }
  return query.toString()
}

export function apiListAuditLogs(
  filters: AuditLogFilters,
  options?: { cursor?: string; limit?: number },
) {
  const query = buildQuery(filters, {
    ...(options?.cursor ? { cursor: options.cursor } : {}),
    ...(options?.limit ? { limit: String(options.limit) } : {}),
  })
  return request<{ entries: AuditLogEntry[]; next_cursor: string | null }>(`/audit-logs?${query}`)
}

/** Download the filtered audit log as CSV through the authenticated
 * endpoint. Mirrors apiDownloadReportCsv's manual fetch+blob pattern --
 * this isn't JSON, so it can't go through request(). Throws ApiError
 * (status 413, code audit_export_too_large) if the filtered set is too
 * large; the caller should catch that and ask for narrower filters. */
export async function apiDownloadAuditLogsCsv(filters: AuditLogFilters) {
  const token = localStorage.getItem("sentinelx_token")
  const query = buildQuery(filters)
  const response = await fetch(`${API_BASE}/audit-logs/export?${query}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  })
  if (!response.ok) {
    let code: string | undefined
    let message = "The export failed."
    try {
      const body = await response.json()
      code = body?.detail?.code
      message = body?.detail?.message || message
    } catch {
      // non-JSON error body; fall through with the generic message
    }
    throw new ApiError(message, response.status, code)
  }
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = `sentinelx-audit-logs-${new Date().toISOString().slice(0, 10)}.csv`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}
