import { API_BASE } from "./apiBase"
import { ApiError, request } from "./api"

export type ReportType = "incident" | "management" | "sla" | "audit"

export type ReportPeriod = { start: string; end: string; days: number }

export type ReportTimelinePoint = { date: string; count: number }

export type IncidentReportContent = {
  report_type: "incident"
  period: ReportPeriod
  total: number
  open: number
  resolved: number
  mttr_seconds: number | null
  by_status: Record<string, number>
  by_severity: Record<string, number>
  by_category: Record<string, number>
  top_rules: { rule_name: string; count: number }[]
  linked_alert_count: number
  timeline: ReportTimelinePoint[]
}

export type ManagementReportContent = {
  report_type: "management"
  period: ReportPeriod
  kpis: {
    alerts: number
    incidents: number
    mtta_seconds: number | null
    mttr_seconds: number | null
    open_critical_incidents: number
  }
  approvals: {
    pending: number
    decided: Record<string, number>
  }
  // Omitted entirely when the organization has AI off -- see
  // docs/DECISIONS.md "S2 Reports".
  ai_usage?: { runs: number; tokens_used: number; cost_usd: number }
}

export type BreachedTicket = {
  ticket_number: string
  priority: string | null
  due_at: string
  overdue_seconds: number
}

export type AtRiskTicket = {
  ticket_number: string
  priority: string | null
  due_at: string
}

export type SlaReportContent = {
  report_type: "sla"
  period: ReportPeriod
  total: number
  by_priority: Record<string, number>
  sla: { met: number; resolved_with_due_date: number; compliance_pct: number | null }
  breached: BreachedTicket[]
  breached_count: number
  at_risk: AtRiskTicket[]
}

export type PrivilegedAction = {
  action: string
  actor_type: string
  actor_id: string | null
  target_type: string | null
  created_at: string | null
}

export type AuditReportContent = {
  report_type: "audit"
  period: ReportPeriod
  total: number
  by_action: Record<string, number>
  by_actor_type: Record<string, number>
  privileged_actions: PrivilegedAction[]
}

export type ReportContent = IncidentReportContent | ManagementReportContent | SlaReportContent | AuditReportContent

export type ReportRow = {
  id: string
  organization_id: string
  organization_name: string | null
  report_type: ReportType
  title: string
  period_start: string | null
  period_end: string | null
  generated_by_type: string
  generated_by_id: string | null
  created_at: string | null
}

export type SavedReport = ReportRow & { content: ReportContent | null }

/** Either a day count (1-366, counting back from now) or an explicit
 * date_from/date_to pair -- never both. Matches the backend's
 * _resolve_period(). */
export type ReportWindow = { days: number } | { date_from: string; date_to: string }

export function apiGetReportSummary(params: {
  report_type: ReportType
  window: ReportWindow
  organization_id?: string
}) {
  const query = new URLSearchParams()
  query.set("report_type", params.report_type)
  if ("days" in params.window) {
    query.set("days", String(params.window.days))
  } else {
    query.set("date_from", params.window.date_from)
    query.set("date_to", params.window.date_to)
  }
  if (params.organization_id) query.set("organization_id", params.organization_id)
  return request<ReportContent>(`/reports/summary?${query.toString()}`)
}

export function apiListReports(organizationId?: string) {
  const query = organizationId ? `?organization_id=${encodeURIComponent(organizationId)}` : ""
  return request<{ reports: ReportRow[] }>(`/reports${query}`)
}

export function apiGenerateReport(payload: {
  report_type: ReportType
  window: ReportWindow
  organization_id?: string
}) {
  const body: Record<string, unknown> = { report_type: payload.report_type }
  if ("days" in payload.window) {
    body.days = payload.window.days
  } else {
    body.date_from = payload.window.date_from
    body.date_to = payload.window.date_to
  }
  if (payload.organization_id) body.organization_id = payload.organization_id
  return request<ReportRow>("/reports/generate", {
    method: "POST",
    body: JSON.stringify(body),
  })
}

export function apiGetReport(reportId: string) {
  return request<SavedReport>(`/reports/${reportId}`)
}

/** Download a saved report as CSV through the authenticated endpoint. */
export async function apiDownloadReportCsv(report: Pick<ReportRow, "id" | "report_type">) {
  const token = localStorage.getItem("sentinelx_token")
  const response = await fetch(`${API_BASE}/reports/${report.id}/csv`, {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  })
  if (!response.ok) throw new ApiError("The download failed.", response.status)
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = `sentinelx-${report.report_type}-${report.id}.csv`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}
