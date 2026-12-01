import { useEffect, useState } from "react"
import { Download, RefreshCw } from "lucide-react"

import Badge from "../../components/ui/Badge"
import Button from "../../components/ui/Button"
import DataTable, { type DataTableColumn } from "../../components/ui/DataTable"
import Drawer from "../../components/ui/Drawer"
import EmptyState from "../../components/EmptyState"
import { useToast } from "../../components/ui/Toast"

import { ApiError } from "../../lib/api"
import {
  apiDownloadAuditLogsCsv,
  apiListAuditLogs,
  type AuditLogEntry,
  type AuditLogFilters,
} from "../../lib/auditLogsApi"

const ACTOR_TYPE_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Any actor" },
  { value: "admin", label: "Admin" },
  { value: "user", label: "User" },
  { value: "ai_agent", label: "AI agent" },
  { value: "system", label: "System" },
]

const ACTOR_TYPE_TONE: Record<string, "brand" | "neutral" | "success"> = {
  admin: "brand",
  user: "success",
  ai_agent: "neutral",
  system: "neutral",
}

const PAGE_SIZE = 50

type AuditLogTableProps = {
  /** Auditor: filters + Export CSV. Manager: read-only, no export
   * button -- see docs/reports/audit-logs-checklist.md. */
  canExport: boolean
}

/** Shared audit-log table used by ManagerAudit (read-only) and
 * AuditorAuditLogs (filters + export). Same data, same filters --
 * only the export affordance differs by role. */
function AuditLogTable({ canExport }: AuditLogTableProps) {
  const toast = useToast()

  const [action, setAction] = useState("")
  const [actorType, setActorType] = useState("")
  const [targetType, setTargetType] = useState("")
  const [dateFrom, setDateFrom] = useState("")
  const [dateTo, setDateTo] = useState("")

  const filters: AuditLogFilters = {
    action: action.trim() || undefined,
    actor_type: actorType || undefined,
    target_type: targetType.trim() || undefined,
    time_from: dateFrom ? `${dateFrom}T00:00:00` : undefined,
    time_to: dateTo ? `${dateTo}T23:59:59` : undefined,
  }
  const filterKey = JSON.stringify(filters)

  const [entries, setEntries] = useState<AuditLogEntry[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState("")
  const [forbidden, setForbidden] = useState(false)
  const [exporting, setExporting] = useState(false)

  const [selected, setSelected] = useState<AuditLogEntry | null>(null)

  function load() {
    setLoading(true)
    setError("")
    setForbidden(false)
    apiListAuditLogs(filters, { limit: PAGE_SIZE })
      .then((res) => {
        setEntries(res.entries)
        setNextCursor(res.next_cursor)
      })
      .catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 403) {
          setForbidden(true)
          setError(err.message)
        } else {
          setError(err instanceof ApiError ? err.message : "Could not load the audit log.")
        }
      })
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
    // load() reads filters from the closure directly; filterKey is the
    // stable dependency so this only re-fires when a filter actually
    // changes value, not on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterKey])

  function loadMore() {
    if (!nextCursor) return
    setLoadingMore(true)
    apiListAuditLogs(filters, { cursor: nextCursor, limit: PAGE_SIZE })
      .then((res) => {
        setEntries((prev) => [...prev, ...res.entries])
        setNextCursor(res.next_cursor)
      })
      .catch((err: unknown) =>
        toast.show(err instanceof ApiError ? err.message : "Could not load more rows.", { tone: "danger" }),
      )
      .finally(() => setLoadingMore(false))
  }

  async function exportCsv() {
    setExporting(true)
    try {
      await apiDownloadAuditLogsCsv(filters)
    } catch (err) {
      if (err instanceof ApiError && err.code === "audit_export_too_large") {
        toast.show("That's too many rows to export at once -- narrow the date range or filters and try again.", { tone: "danger" })
      } else {
        toast.show(err instanceof ApiError ? err.message : "Could not export the audit log.", { tone: "danger" })
      }
    } finally {
      setExporting(false)
    }
  }

  const columns: DataTableColumn<AuditLogEntry>[] = [
    {
      key: "created_at",
      header: "When",
      render: (row) => (
        <span className="whitespace-nowrap text-xs text-fg-muted">
          {row.created_at ? new Date(row.created_at).toLocaleString() : "--"}
        </span>
      ),
      sortValue: (row) => row.created_at || "",
      width: "160px",
    },
    {
      key: "action",
      header: "Action",
      render: (row) => <span className="font-medium text-fg-primary">{row.action}</span>,
      sortValue: (row) => row.action,
    },
    {
      key: "actor",
      header: "Actor",
      render: (row) => (
        <div className="flex items-center gap-2">
          <Badge tone={ACTOR_TYPE_TONE[row.actor_type] || "neutral"}>{row.actor_type}</Badge>
          <span className="text-fg-secondary">{row.actor_name || "--"}</span>
        </div>
      ),
    },
    {
      key: "target",
      header: "Target",
      render: (row) => (
        <span className="text-fg-muted">
          {row.target_type ? `${row.target_type}${row.target_id ? ` (${row.target_id.slice(0, 8)})` : ""}` : "--"}
        </span>
      ),
    },
  ]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1 text-xs text-fg-muted">
            Action
            <input
              type="text"
              value={action}
              onChange={(event) => setAction(event.target.value)}
              placeholder="e.g. member."
              className="rounded-control border border-line bg-surface px-2 py-1.5 text-xs text-fg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-fg-muted">
            Actor
            <select
              value={actorType}
              onChange={(event) => setActorType(event.target.value)}
              className="rounded-control border border-line bg-surface px-2 py-1.5 text-xs text-fg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            >
              {ACTOR_TYPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-fg-muted">
            Target type
            <input
              type="text"
              value={targetType}
              onChange={(event) => setTargetType(event.target.value)}
              placeholder="e.g. user"
              className="rounded-control border border-line bg-surface px-2 py-1.5 text-xs text-fg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-fg-muted">
            From
            <input
              type="date"
              value={dateFrom}
              onChange={(event) => setDateFrom(event.target.value)}
              max={dateTo || undefined}
              className="rounded-control border border-line bg-surface px-2 py-1.5 text-xs text-fg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-fg-muted">
            To
            <input
              type="date"
              value={dateTo}
              onChange={(event) => setDateTo(event.target.value)}
              min={dateFrom || undefined}
              className="rounded-control border border-line bg-surface px-2 py-1.5 text-xs text-fg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
          </label>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="ghost" icon={<RefreshCw size={14} aria-hidden="true" />} loading={loading} onClick={load}>
            Refresh
          </Button>
          {canExport && (
            <Button
              variant="secondary"
              icon={<Download size={14} aria-hidden="true" />}
              loading={exporting}
              disabled={forbidden}
              onClick={exportCsv}
            >
              Export CSV
            </Button>
          )}
        </div>
      </div>

      {forbidden ? (
        <EmptyState title="No access to the audit log" description={error || "Your role doesn't include this module."} />
      ) : error ? (
        <div className="rounded-card border border-danger-fg/30 bg-surface p-6 text-center">
          <p className="text-sm text-danger-fg">{error}</p>
          <button
            type="button"
            onClick={load}
            className="mt-3 rounded-control border border-line px-3 py-1.5 text-xs text-fg-secondary hover:border-line-strong"
          >
            Try again
          </button>
        </div>
      ) : (
        <>
          <DataTable
            columns={columns}
            rows={entries}
            getRowId={(row) => row.id}
            ariaLabel="Audit log"
            loading={loading}
            onRowActivate={(row) => setSelected(row)}
            emptyState={<EmptyState title="No audit activity" description="Nothing matches these filters yet." />}
          />

          {nextCursor && (
            <div className="flex justify-center">
              <Button variant="ghost" loading={loadingMore} onClick={loadMore}>
                Load more
              </Button>
            </div>
          )}
        </>
      )}

      <Drawer
        open={selected !== null}
        onClose={() => setSelected(null)}
        title={selected ? selected.action : "Audit entry"}
        side="right"
        widthClassName="w-[28rem] max-w-[90vw]"
      >
        {selected && (
          <div className="space-y-3 text-sm">
            <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-xs">
              <span className="text-fg-muted">When</span>
              <span className="text-fg-secondary">{selected.created_at ? new Date(selected.created_at).toLocaleString() : "--"}</span>
              <span className="text-fg-muted">Actor</span>
              <span className="text-fg-secondary">
                {selected.actor_name || "--"} ({selected.actor_type}
                {selected.actor_role ? `, ${selected.actor_role}` : ""})
              </span>
              <span className="text-fg-muted">Target</span>
              <span className="text-fg-secondary">
                {selected.target_type || "--"}
                {selected.target_id ? ` (${selected.target_id})` : ""}
              </span>
            </div>
            <div>
              <p className="mb-1 text-xs font-semibold text-fg-muted">Details (redacted)</p>
              <pre className="overflow-x-auto rounded-control border border-line bg-surface-sunken p-3 text-xs text-fg-secondary">
                {selected.details ? JSON.stringify(selected.details, null, 2) : "No details recorded."}
              </pre>
            </div>
          </div>
        )}
      </Drawer>
    </div>
  )
}

export default AuditLogTable
