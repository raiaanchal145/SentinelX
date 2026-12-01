import { useEffect, useState } from "react"
import { Link } from "react-router-dom"
import { Activity, ScrollText, Server, ShieldAlert } from "lucide-react"

import EmptyState from "../../../components/EmptyState"
import KpiCard from "../../../components/ui/KpiCard"
import Skeleton from "../../../components/ui/Skeleton"
import { INCIDENT_STATUS_LABELS } from "../../soc/components/incidentShared"
import { ApiError } from "../../../lib/api"
import { apiGetAuditorOverview, type AuditorOverview as AuditorOverviewData } from "../../../lib/overviewApi"

/**
 * The auditor's home page (S4). GET /stats/auditor-overview never 403s
 * for a missing module -- it omits that section -- so every block below
 * is independently optional, keyed to whichever sections the signed-in
 * account's effective modules actually cover. See
 * docs/API_CONTRACT.md "Overview stats".
 */
function AuditorOverview() {
  const [overview, setOverview] = useState<AuditorOverviewData | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState("")

  function load() {
    setLoading(true)
    setLoadError("")
    apiGetAuditorOverview()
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
        <p className="mt-1 text-sm text-fg-muted">A summary of this organization's security and audit activity.</p>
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
          description="None of the overview sections (audit logs, incidents, assets) are available for your account."
        />
      )}

      {!loading && !loadError && overview && hasAnySection && (
        <>
          <section aria-label="Key metrics" className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
            {overview.audit_activity && (
              <>
                <KpiCard label="Audit entries (24h)" value={overview.audit_activity.last_24h} link="/auditor/audit-logs" />
                <KpiCard label="Audit entries (7d)" value={overview.audit_activity.last_7d} link="/auditor/audit-logs" />
              </>
            )}
            {overview.incidents_by_status && (
              <KpiCard
                label="Open incidents"
                value={Object.entries(overview.incidents_by_status)
                  .filter(([status]) => status !== "RESOLVED" && status !== "CLOSED" && status !== "FALSE_POSITIVE" && status !== "DUPLICATE")
                  .reduce((sum, [, count]) => sum + count, 0)}
                link="/auditor/incidents"
              />
            )}
            {overview.asset_count !== undefined && <KpiCard label="Assets" value={overview.asset_count} link="/auditor/assets" />}
          </section>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {overview.audit_activity && (
              <section aria-label="Top audit actions" className="rounded-card border border-line bg-surface p-4">
                <div className="flex items-center gap-2">
                  <Activity size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">Top actions (7 days)</h2>
                </div>
                {overview.audit_activity.top_actions.length === 0 ? (
                  <p className="mt-3 text-sm text-fg-muted">No audit activity in the last 7 days.</p>
                ) : (
                  <ul className="mt-3 space-y-2">
                    {overview.audit_activity.top_actions.map((row) => (
                      <li key={row.action}>
                        <Link
                          to="/auditor/audit-logs"
                          className="flex items-center justify-between rounded-control border border-line bg-surface-sunken p-2.5 text-xs hover:border-line-strong hover:bg-surface-hover"
                        >
                          <span className="font-medium text-fg-primary">{row.action}</span>
                          <span className="text-fg-muted">{row.count}</span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}

            {overview.privileged_actions_7d && (
              <section aria-label="Privileged actions needing review" className="rounded-card border border-line bg-surface p-4">
                <div className="flex items-center gap-2">
                  <ScrollText size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">Privileged actions (7 days)</h2>
                </div>
                {overview.privileged_actions_7d.length === 0 ? (
                  <p className="mt-3 text-sm text-fg-muted">No privileged actions in the last 7 days.</p>
                ) : (
                  <ul className="mt-3 space-y-2">
                    {overview.privileged_actions_7d.map((row) => (
                      <li key={row.id}>
                        <Link
                          to="/auditor/audit-logs"
                          className="flex items-center justify-between gap-3 rounded-control border border-line bg-surface-sunken p-2.5 text-xs hover:border-line-strong hover:bg-surface-hover"
                        >
                          <span className="min-w-0 flex-1 truncate font-medium text-fg-primary">{row.action}</span>
                          <span className="whitespace-nowrap text-fg-muted">
                            {row.created_at ? new Date(row.created_at).toLocaleString() : "--"}
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}

            {overview.incidents_by_status && (
              <section aria-label="Incidents by status" className="rounded-card border border-line bg-surface p-4">
                <div className="flex items-center gap-2">
                  <ShieldAlert size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">Incidents by status</h2>
                </div>
                {Object.keys(overview.incidents_by_status).length === 0 ? (
                  <p className="mt-3 text-sm text-fg-muted">No incidents recorded.</p>
                ) : (
                  <Link to="/auditor/incidents" className="mt-3 flex flex-wrap gap-2 hover:opacity-80">
                    {Object.entries(overview.incidents_by_status).map(([status, count]) => (
                      <span
                        key={status}
                        className="inline-flex items-center gap-1 rounded-control border border-line bg-surface-sunken px-2 py-1 text-xs"
                      >
                        <span className="font-medium text-fg-primary">
                          {INCIDENT_STATUS_LABELS[status as keyof typeof INCIDENT_STATUS_LABELS] ?? status}
                        </span>
                        <span className="text-fg-muted">{count}</span>
                      </span>
                    ))}
                  </Link>
                )}
              </section>
            )}

            {overview.asset_count !== undefined && (
              <section aria-label="Assets" className="rounded-card border border-line bg-surface p-4">
                <div className="flex items-center gap-2">
                  <Server size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">Assets</h2>
                </div>
                <p className="mt-3 text-sm text-fg-muted">
                  <Link to="/auditor/assets" className="font-medium text-fg-primary hover:underline">
                    {overview.asset_count} active assets
                  </Link>{" "}
                  in this organization's inventory.
                </p>
              </section>
            )}
          </div>
        </>
      )}
    </div>
  )
}

export default AuditorOverview
