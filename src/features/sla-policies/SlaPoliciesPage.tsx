import { useEffect, useState } from "react"

import DataTable, { type DataTableColumn } from "../../components/ui/DataTable"
import EmptyState from "../../components/EmptyState"
import ReadOnlyChip from "../../components/shared/ReadOnlyChip"
import Skeleton from "../../components/ui/Skeleton"
import { apiGetSlaPolicies, ApiError, type SlaPolicyRow } from "../../lib/api"

function minutesLabel(minutes: number): string {
  if (minutes < 60) return `${minutes} min`
  if (minutes % 60 === 0) return `${minutes / 60} h`
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

/**
 * The shared "SLA policies" screen (S5/P24): READ-ONLY. No write
 * endpoint exists for sla_policies yet -- per this milestone's own
 * prompt, that means showing a read-only table and noting the scope
 * decision (docs/DECISIONS.md "S5 SLA policies scope"), not building
 * an edit path here.
 */
function SlaPoliciesPage() {
  const [policies, setPolicies] = useState<SlaPolicyRow[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState("")

  function load() {
    setLoading(true)
    setLoadError("")
    apiGetSlaPolicies()
      .then((data) => setPolicies(data.sla_policies))
      .catch((err: unknown) => setLoadError(err instanceof ApiError ? err.message : "Could not load SLA policies."))
      .finally(() => setLoading(false))
  }

  useEffect(load, [])

  const columns: DataTableColumn<SlaPolicyRow>[] = [
    { key: "priority", header: "Priority", render: (r) => <span className="font-medium text-fg-primary">{r.priority}</span>, sortValue: (r) => r.priority },
    { key: "ack", header: "Acknowledge within", render: (r) => minutesLabel(r.acknowledge_minutes), sortValue: (r) => r.acknowledge_minutes },
    { key: "resolve", header: "Resolve within", render: (r) => minutesLabel(r.resolve_minutes), sortValue: (r) => r.resolve_minutes },
    { key: "hours", header: "Business hours only", render: (r) => (r.business_hours_only ? "Yes" : "No") },
  ]

  return (
    <div className="space-y-6 p-6 lg:p-8">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-fg-primary">SLA policies</h1>
          <p className="mt-1 text-sm text-fg-muted">Per-priority ticket acknowledge/resolve targets, applied by the SLA worker.</p>
        </div>
        <ReadOnlyChip />
      </div>

      {loading && <Skeleton count={4} className="h-12 w-full" />}
      {!loading && loadError && (
        <EmptyState title="Couldn't load SLA policies" description={loadError} action={{ label: "Retry", onClick: load }} />
      )}
      {!loading && !loadError && policies && (
        <DataTable
          ariaLabel="SLA policies"
          columns={columns}
          rows={policies}
          getRowId={(r) => r.id}
          emptyState={<EmptyState title="No SLA policies" description="Nothing is seeded yet for this organization." />}
        />
      )}
    </div>
  )
}

export default SlaPoliciesPage
