import { request } from "./api"

/**
 * GET /stats/manager-overview and GET /stats/auditor-overview (S4).
 * Both are the only module-gated endpoints in the API that never 403
 * for a missing module: each section below is optional and simply
 * absent from the response when the caller's effective modules don't
 * cover it (never present-but-empty) -- see docs/API_CONTRACT.md
 * "Overview stats". The pages that consume these treat a missing key
 * as "nothing to show for this section", not as a loading or error
 * state.
 */

export type ApprovalSummary = {
  id: string
  action_type: string
  risk_level: "read_only" | "low" | "high"
  requested_by_type: "admin" | "user" | "ai_agent" | "system"
  created_at: string | null
}

export type ManagerOverview = {
  approvals?: {
    pending_count: number
    oldest: ApprovalSummary[]
  }
  incidents?: {
    open_by_severity: Record<string, number>
    critical_or_high_open_count: number
  }
  tickets?: {
    at_risk_count: number
    breached_count: number
    workload: { assignee_id: string; assignee_name: string; open_count: number }[]
  }
  ai_usage?: {
    spend_this_month_usd: number
    monthly_cap_usd: number | null
  }
}

export type PrivilegedAction = {
  id: string
  action: string
  actor_type: "admin" | "user" | "ai_agent" | "system"
  actor_id: string | null
  target_type: string | null
  created_at: string | null
}

export type AuditorOverview = {
  audit_activity?: {
    last_24h: number
    last_7d: number
    top_actions: { action: string; count: number }[]
  }
  privileged_actions_7d?: PrivilegedAction[]
  incidents_by_status?: Record<string, number>
  asset_count?: number
}

export function apiGetManagerOverview() {
  return request<ManagerOverview>("/stats/manager-overview")
}

export function apiGetAuditorOverview() {
  return request<AuditorOverview>("/stats/auditor-overview")
}
