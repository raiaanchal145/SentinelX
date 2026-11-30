import { API_BASE } from "./apiBase"
import { ApiError, request } from "./api"

export type ReportSeverityCounts = Record<string, number>

export type ReportTimelinePoint = {
  date: string
  count: number
}

export type ReportSummary = {
  period: { start: string; end: string; days: number }
  alerts: {
    total: number
    by_severity: ReportSeverityCounts
    by_status: ReportSeverityCounts
    top_rules: { rule_name: string; count: number }[]
    timeline: ReportTimelinePoint[]
  }
  incidents: {
    total: number
    open: number
    resolved: number
    mttr_seconds: number | null
    by_severity: ReportSeverityCounts
    by_status: ReportSeverityCounts
    timeline: ReportTimelinePoint[]
  }
  tickets: {
    total: number
    open: number
    sla_breached: number
    by_status: ReportSeverityCounts
  }
  events: { total: number }
  audit: {
    total: number
    top_actions: { action: string; count: number }[]
  }
}

export type ReportRow = {
  id: string
  organization_id: string
  organization_name: string | null
  report_type: "incident" | "management" | "sla" | "audit"
  title: string
  period_start: string | null
  period_end: string | null
  generated_by_type: string
  generated_by_id: string | null
  created_at: string | null
}

export type SavedReport = ReportRow & { content: ReportSummary | null }

export function apiGetReportSummary(params: { days?: number; organization_id?: string } = {}) {
  const query = new URLSearchParams()
  if (params.days) query.set("days", String(params.days))
  if (params.organization_id) query.set("organization_id", params.organization_id)
  const qs = query.toString()
  return request<ReportSummary>(`/reports/summary${qs ? `?${qs}` : ""}`)
}

export function apiListReports(organizationId?: string) {
  const query = organizationId ? `?organization_id=${encodeURIComponent(organizationId)}` : ""
  return request<{ reports: ReportRow[] }>(`/reports${query}`)
}

export function apiGenerateReport(payload: {
  report_type: ReportRow["report_type"]
  days: number
  organization_id?: string
}) {
  return request<ReportRow>("/reports/generate", {
    method: "POST",
    body: JSON.stringify(payload),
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
