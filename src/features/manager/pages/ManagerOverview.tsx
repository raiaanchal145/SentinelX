import { useEffect, useState } from "react"
import { Link } from "react-router-dom"
import { Bot, ShieldAlert, SquareCheck, Ticket as TicketIcon } from "lucide-react"

import Badge from "../../../components/ui/Badge"
import EmptyState from "../../../components/EmptyState"
import KpiCard from "../../../components/ui/KpiCard"
import Skeleton from "../../../components/ui/Skeleton"
import SeverityBadge from "../../../components/SeverityBadge"
import { ApiError } from "../../../lib/api"
import { apiGetManagerOverview, type ManagerOverview as ManagerOverviewData } from "../../../lib/overviewApi"

function riskTone(risk: string): "brand" | "neutral" | "danger" | "success" {
  if (risk === "high") return "danger"
  if (risk === "read_only") return "brand"
  return "neutral"
}

/**
 * The security manager's home page (S4). GET /stats/manager-overview
 * never 403s for a missing module -- it omits that section -- so every
 * block below is independently optional, keyed to whichever sections
 * the signed-in account's effective modules actually cover. See
 * docs/API_CONTRACT.md "Overview stats".
 */
function ManagerOverview() {
  const [overview, setOverview] = useState<ManagerOverviewData | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState("")

  function load() {
    setLoading(true)
    setLoadError("")
    apiGetManagerOverview()
      .then(setOverview)
      .catch((err: unknown) => setLoadError(err instanceof ApiError ? err.message : "Could not load the overview."))
      .finally(() => setLoading(false))
  }

  useEffect(load, [])

  const hasAnySection = overview ? Object.keys(overview).length > 0 : false

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-fg-primary">Overview</h1>
        <p className="mt-1 text-sm text-fg-muted">Pending approvals, open incidents and team workload at a glance.</p>
      </div>

      {loading && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
          <Skeleton count={4} className="h-24 w-full rounded-card" />
        </div>
      )}

      {!loading && loadError && (
        <EmptyState title="Couldn't load the overview" description={loadError} action={{ label: "Retry", onClick: load }} />
      )}

      {!loading && !loadError && overview && !hasAnySection && (
        <EmptyState
          title="Nothing to show yet"
          description="None of the overview sections (approvals, incidents, tickets, AI usage) are available for your account."
        />
      )}

      {!loading && !loadError && overview && hasAnySection && (
        <>
          <section aria-label="Key metrics" className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
            {overview.approvals && (
              <KpiCard
                label="Pending approvals"
                value={overview.approvals.pending_count}
                link="/manager/approvals"
                tone={overview.approvals.pending_count > 0 ? "medium" : "neutral"}
              />
            )}
            {overview.incidents && (
              <KpiCard
                label="Critical/high open incidents"
                value={overview.incidents.critical_or_high_open_count}
                link="/manager/incidents"
                tone={overview.incidents.critical_or_high_open_count > 0 ? "critical" : "neutral"}
              />
            )}
            {overview.tickets && (
              <>
                <KpiCard
                  label="Tickets at risk"
                  value={overview.tickets.at_risk_count}
                  link="/it/tickets"
                  tone={overview.tickets.at_risk_count > 0 ? "medium" : "neutral"}
                />
                <KpiCard
                  label="Tickets breached"
                  value={overview.tickets.breached_count}
                  link="/it/tickets"
                  tone={overview.tickets.breached_count > 0 ? "high" : "neutral"}
                />
              </>
            )}
            {overview.ai_usage && (
              <KpiCard
                label="AI spend this month"
                value={
                  overview.ai_usage.monthly_cap_usd != null
                    ? `$${overview.ai_usage.spend_this_month_usd.toFixed(2)} / $${overview.ai_usage.monthly_cap_usd.toFixed(2)}`
                    : `$${overview.ai_usage.spend_this_month_usd.toFixed(2)}`
                }
                tone={
                  overview.ai_usage.monthly_cap_usd != null &&
                  overview.ai_usage.spend_this_month_usd >= overview.ai_usage.monthly_cap_usd
                    ? "high"
                    : "neutral"
                }
              />
            )}
          </section>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {overview.approvals && (
              <section aria-label="Approvals needing attention" className="rounded-card border border-line bg-surface p-4">
                <div className="flex items-center gap-2">
                  <SquareCheck size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">Oldest pending approvals</h2>
                </div>
                {overview.approvals.oldest.length === 0 ? (
                  <p className="mt-3 text-sm text-fg-muted">No pending approvals.</p>
                ) : (
                  <ul className="mt-3 space-y-2">
                    {overview.approvals.oldest.map((item) => (
                      <li key={item.id}>
                        <Link
                          to="/manager/approvals"
                          className="flex items-center justify-between gap-3 rounded-control border border-line bg-surface-sunken p-2.5 text-xs hover:border-line-strong hover:bg-surface-hover"
                        >
                          <span className="min-w-0 flex-1 truncate font-medium text-fg-primary">{item.action_type}</span>
                          <Badge tone={riskTone(item.risk_level)}>{item.risk_level.replace("_", " ")}</Badge>
                          <span className="whitespace-nowrap text-fg-muted">
                            {item.created_at ? new Date(item.created_at).toLocaleString() : "--"}
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}

            {overview.incidents && (
              <section aria-label="Open incidents by severity" className="rounded-card border border-line bg-surface p-4">
                <div className="flex items-center gap-2">
                  <ShieldAlert size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">Open incidents by severity</h2>
                </div>
                {Object.keys(overview.incidents.open_by_severity).length === 0 ? (
                  <p className="mt-3 text-sm text-fg-muted">No open incidents.</p>
                ) : (
                  <Link to="/manager/incidents" className="mt-3 flex flex-wrap gap-2 hover:opacity-80">
                    {Object.entries(overview.incidents.open_by_severity).map(([severity, count]) => (
                      <span key={severity} className="inline-flex items-center gap-1.5">
                        <SeverityBadge severity={severity as "critical" | "high" | "medium" | "low" | "info"} showIcon />
                        <span className="text-xs text-fg-muted">{count}</span>
                      </span>
                    ))}
                  </Link>
                )}
              </section>
            )}

            {overview.tickets && (
              <section aria-label="Ticket workload" className="rounded-card border border-line bg-surface p-4">
                <div className="flex items-center gap-2">
                  <TicketIcon size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">Open ticket workload</h2>
                </div>
                {overview.tickets.workload.length === 0 ? (
                  <p className="mt-3 text-sm text-fg-muted">No open tickets are currently assigned.</p>
                ) : (
                  <ul className="mt-3 space-y-2">
                    {overview.tickets.workload.map((row) => (
                      <li key={row.assignee_id}>
                        <Link
                          to="/it/tickets"
                          className="flex items-center justify-between rounded-control border border-line bg-surface-sunken p-2.5 text-xs hover:border-line-strong hover:bg-surface-hover"
                        >
                          <span className="font-medium text-fg-primary">{row.assignee_name}</span>
                          <span className="text-fg-muted">{row.open_count} open</span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}

            {overview.ai_usage && (
              <section aria-label="AI usage" className="rounded-card border border-line bg-surface p-4">
                <div className="flex items-center gap-2">
                  <Bot size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">AI usage this month</h2>
                </div>
                <p className="mt-3 text-sm text-fg-muted">
                  ${overview.ai_usage.spend_this_month_usd.toFixed(2)} spent
                  {overview.ai_usage.monthly_cap_usd != null && <> of a ${overview.ai_usage.monthly_cap_usd.toFixed(2)} monthly cap</>}
                  .
                </p>
              </section>
            )}
          </div>
        </>
      )}
    </div>
  )
}

export default ManagerOverview
