import { useCallback, useEffect, useMemo, useState } from "react"
import { Download, FilePlus2, RefreshCw } from "lucide-react"

import EmptyState from "../../components/EmptyState"
import Button from "../../components/ui/Button"
import DataTable, { type DataTableColumn } from "../../components/ui/DataTable"
import IconButton from "../../components/ui/IconButton"
import KpiCard from "../../components/ui/KpiCard"
import SegmentedControl from "../../components/ui/SegmentedControl"
import BarStrip from "../../components/ui/BarStrip"
import Skeleton from "../../components/ui/Skeleton"
import Sparkline from "../../components/ui/Sparkline"
import { useToast } from "../../components/ui/Toast"

import { ApiError } from "../../lib/api"
import { useMe } from "../../lib/me"
import {
  apiDownloadReportCsv,
  apiGenerateReport,
  apiGetReportSummary,
  apiListReports,
  type ReportRow,
  type ReportSummary,
} from "../../lib/reportsApi"

type Range = "7d" | "30d" | "90d"
type ReportType = ReportRow["report_type"]

const RANGE_DAYS: Record<Range, number> = { "7d": 7, "30d": 30, "90d": 90 }
const RANGE_OPTIONS: { value: Range; label: string }[] = [
  { value: "7d", label: "7d" },
  { value: "30d", label: "30d" },
  { value: "90d", label: "90d" },
]

const REPORT_TYPE_LABELS: Record<ReportType, string> = {
  incident: "Incident",
  management: "Management",
  sla: "SLA",
  audit: "Audit",
}

const SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"]
const SEVERITY_TONE: Record<string, "critical" | "high" | "medium" | "low" | "info"> = {
  critical: "critical",
  high: "high",
  medium: "medium",
  low: "low",
  info: "info",
}

type ReportsWorkspaceProps = {
  title: string
  subtitle: string
  defaultReportType: ReportType
}

/** Shared reports workspace for the SOC, Manager and Auditor areas.
 * Same data, same API -- only the heading and the pre-selected report
 * type differ per role. Numbers are live for the selected range; saving
 * a report snapshots that summary into the reports table. */
function ReportsWorkspace({ title, subtitle, defaultReportType }: ReportsWorkspaceProps) {
  const { me } = useMe()
  const toast = useToast()
  const canWrite = me?.effective_modules?.reports === "write"

  const [range, setRange] = useState<Range>("30d")
  const [summary, setSummary] = useState<ReportSummary | null>(null)
  const [summaryError, setSummaryError] = useState("")
  const [loading, setLoading] = useState(true)

  const [saved, setSaved] = useState<ReportRow[]>([])
  const [savedLoading, setSavedLoading] = useState(true)
  const [savedError, setSavedError] = useState("")

  const [reportType, setReportType] = useState<ReportType>(defaultReportType)
  const [generating, setGenerating] = useState(false)
  const [downloadingId, setDownloadingId] = useState<string | null>(null)

  const loadSummary = useCallback(() => {
    setLoading(true)
    setSummaryError("")
    apiGetReportSummary({ days: RANGE_DAYS[range] })
      .then((res) => setSummary(res))
      .catch((err: unknown) =>
        setSummaryError(err instanceof ApiError ? err.message : "Could not load the report summary."),
      )
      .finally(() => setLoading(false))
  }, [range])

  const loadSaved = useCallback(() => {
    setSavedLoading(true)
    setSavedError("")
    apiListReports()
      .then((res) => setSaved(res.reports))
      .catch((err: unknown) =>
        setSavedError(err instanceof ApiError ? err.message : "Could not load saved reports."),
      )
      .finally(() => setSavedLoading(false))
  }, [])

  useEffect(() => {
    loadSummary()
  }, [loadSummary])

  useEffect(() => {
    loadSaved()
  }, [loadSaved])

  const alertSeries = useMemo(
    () => (summary?.alerts.timeline ?? []).map((point) => ({ label: point.date, value: point.count })),
    [summary],
  )

  async function generate() {
    setGenerating(true)
    try {
      const created = await apiGenerateReport({ report_type: reportType, days: RANGE_DAYS[range] })
      toast.show(`Generated "${created.title}".`, { tone: "success" })
      loadSaved()
    } catch (err) {
      toast.show(err instanceof ApiError ? err.message : "Could not generate the report.", { tone: "danger" })
    } finally {
      setGenerating(false)
    }
  }

  async function download(row: ReportRow) {
    setDownloadingId(row.id)
    try {
      await apiDownloadReportCsv(row)
    } catch (err) {
      toast.show(err instanceof ApiError ? err.message : "Could not download the report.", { tone: "danger" })
    } finally {
      setDownloadingId(null)
    }
  }

  const columns: DataTableColumn<ReportRow>[] = [
    {
      key: "title",
      header: "Report",
      render: (row) => <span className="font-medium text-fg-primary">{row.title}</span>,
      sortValue: (row) => row.title,
    },
    {
      key: "type",
      header: "Type",
      render: (row) => REPORT_TYPE_LABELS[row.report_type],
      sortValue: (row) => row.report_type,
    },
    {
      key: "period",
      header: "Period",
      render: (row) => `${formatDate(row.period_start)} - ${formatDate(row.period_end)}`,
    },
    {
      key: "created",
      header: "Generated",
      render: (row) => formatDate(row.created_at),
      sortValue: (row) => row.created_at ?? "",
    },
    {
      key: "download",
      header: "",
      width: "140px",
      render: (row) => (
        <Button
          variant="ghost"
          icon={<Download size={14} aria-hidden="true" />}
          loading={downloadingId === row.id}
          onClick={() => void download(row)}
          aria-label={`Download ${row.title} as CSV`}
        >
          CSV
        </Button>
      ),
    },
  ]

  const severityItems = SEVERITY_ORDER.map((severity) => ({
    label: humanize(severity),
    value: summary?.alerts.by_severity[severity] ?? 0,
    tone: SEVERITY_TONE[severity],
  }))

  const incidentStatusItems = Object.entries(summary?.incidents.by_status ?? {})
    .sort(([, a], [, b]) => b - a)
    .map(([status, count]) => ({ label: humanize(status), value: count }))

  const ticketStatusItems = Object.entries(summary?.tickets.by_status ?? {})
    .sort(([, a], [, b]) => b - a)
    .map(([status, count]) => ({ label: humanize(status), value: count }))

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-fg-primary">{title}</h1>
          <p className="mt-0.5 text-xs text-fg-muted">{subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl options={RANGE_OPTIONS} value={range} onChange={setRange} ariaLabel="Report period" />
          <IconButton icon={RefreshCw} label="Refresh report" onClick={loadSummary} />
          {canWrite && (
            <>
              <select
                value={reportType}
                onChange={(event) => setReportType(event.target.value as ReportType)}
                aria-label="Report type"
                className="rounded-control border border-line bg-surface px-3 py-2 text-sm text-fg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
              >
                {(Object.keys(REPORT_TYPE_LABELS) as ReportType[]).map((type) => (
                  <option key={type} value={type}>
                    {REPORT_TYPE_LABELS[type]}
                  </option>
                ))}
              </select>
              <Button
                variant="primary"
                icon={<FilePlus2 size={16} aria-hidden="true" />}
                loading={generating}
                onClick={() => void generate()}
              >
                Generate report
              </Button>
            </>
          )}
        </div>
      </div>

      {summaryError ? (
        <div className="rounded-card border border-danger-fg/30 bg-surface p-6 text-center">
          <p className="text-sm text-danger-fg">{summaryError}</p>
          <button
            type="button"
            onClick={loadSummary}
            className="mt-3 rounded-control border border-line px-3 py-1.5 text-xs text-fg-secondary hover:border-line-strong"
          >
            Try again
          </button>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
            {loading && !summary ? (
              <Skeleton count={6} className="h-24 w-full" />
            ) : (
              <>
                <KpiCard label="Alerts" value={summary?.alerts.total ?? 0} tone="high" />
                <KpiCard label="Incidents" value={summary?.incidents.total ?? 0} tone="critical" />
                <KpiCard label="Open incidents" value={summary?.incidents.open ?? 0} tone="medium" />
                <KpiCard label="Open tickets" value={summary?.tickets.open ?? 0} tone="low" />
                <KpiCard label="SLA breaches" value={summary?.tickets.sla_breached ?? 0} tone={summary?.tickets.sla_breached ? "critical" : "neutral"} />
                <KpiCard label="Mean time to resolve" value={formatDuration(summary?.incidents.mttr_seconds ?? null)} />
              </>
            )}
          </div>

          <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
            <section aria-label="Alert volume" className="rounded-card border border-line bg-surface p-4 xl:col-span-2">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-fg-primary">Alert volume</h2>
                <span className="text-xs text-fg-muted">
                  {summary ? `${summary.period.days} days` : ""}
                </span>
              </div>
              {!summary ? (
                <Skeleton className="mt-4 h-12 w-full" />
              ) : (
                <>
                  <div className="mt-4">
                    <Sparkline
                      points={alertSeries}
                      summary={`${summary.alerts.total} alerts in the last ${summary.period.days} days`}
                    />
                  </div>
                  <p className="mt-2 text-xs text-fg-muted">
                    {summary.alerts.total} alert{summary.alerts.total === 1 ? "" : "s"} and{" "}
                    {summary.events.total} securit{summary.events.total === 1 ? "y event" : "y events"} in the selected period.
                  </p>
                </>
              )}
            </section>

            <section aria-label="Alerts by severity" className="rounded-card border border-line bg-surface p-4">
              <h2 className="text-sm font-semibold text-fg-primary">Alerts by severity</h2>
              <div className="mt-4">
                {summary ? (
                  <BarStrip
                    items={severityItems}
                    summary={severityItems.map((item) => `${item.label}: ${item.value}`).join(", ")}
                  />
                ) : (
                  <Skeleton count={5} className="h-4 w-full" />
                )}
              </div>
            </section>
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <section aria-label="Incidents by status" className="rounded-card border border-line bg-surface p-4">
              <h2 className="text-sm font-semibold text-fg-primary">Incidents by status</h2>
              <div className="mt-4">
                {incidentStatusItems.length > 0 ? (
                  <BarStrip
                    items={incidentStatusItems}
                    summary={incidentStatusItems.map((item) => `${item.label}: ${item.value}`).join(", ")}
                  />
                ) : (
                  <p className="text-xs text-fg-muted">No incidents opened in the selected period.</p>
                )}
              </div>
            </section>

            <section aria-label="Tickets by status" className="rounded-card border border-line bg-surface p-4">
              <h2 className="text-sm font-semibold text-fg-primary">Tickets by status</h2>
              <div className="mt-4">
                {ticketStatusItems.length > 0 ? (
                  <BarStrip
                    items={ticketStatusItems}
                    summary={ticketStatusItems.map((item) => `${item.label}: ${item.value}`).join(", ")}
                  />
                ) : (
                  <p className="text-xs text-fg-muted">No tickets opened in the selected period.</p>
                )}
              </div>
            </section>
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <section aria-label="Top detection rules" className="rounded-card border border-line bg-surface p-4">
              <h2 className="text-sm font-semibold text-fg-primary">Top detection rules</h2>
              {summary && summary.alerts.top_rules.length > 0 ? (
                <ol className="mt-3 space-y-2">
                  {summary.alerts.top_rules.map((rule) => (
                    <li key={rule.rule_name} className="flex items-center justify-between gap-3 text-xs">
                      <span className="truncate text-fg-secondary">{rule.rule_name}</span>
                      <span className="font-medium text-fg-primary">{rule.count}</span>
                    </li>
                  ))}
                </ol>
              ) : (
                <p className="mt-3 text-xs text-fg-muted">No detection rules fired in the selected period.</p>
              )}
            </section>

            <section aria-label="Audit activity" className="rounded-card border border-line bg-surface p-4">
              <h2 className="text-sm font-semibold text-fg-primary">Top audit actions</h2>
              <p className="mt-1 text-xs text-fg-muted">{summary?.audit.total ?? 0} audit entries recorded.</p>
              {summary && summary.audit.top_actions.length > 0 ? (
                <ol className="mt-3 space-y-2">
                  {summary.audit.top_actions.map((entry) => (
                    <li key={entry.action} className="flex items-center justify-between gap-3 text-xs">
                      <span className="truncate font-mono text-fg-secondary">{entry.action}</span>
                      <span className="font-medium text-fg-primary">{entry.count}</span>
                    </li>
                  ))}
                </ol>
              ) : (
                <p className="mt-3 text-xs text-fg-muted">No audit activity in the selected period.</p>
              )}
            </section>
          </div>
        </>
      )}

      <section aria-label="Saved reports" className="space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-semibold text-fg-primary">Saved reports</h2>
            <p className="mt-0.5 text-xs text-fg-muted">
              Snapshots keep the numbers from the day they were generated.
            </p>
          </div>
          <IconButton icon={RefreshCw} label="Refresh saved reports" onClick={loadSaved} />
        </div>

        {savedError && (
          <div className="rounded-card border border-danger-fg/30 bg-surface p-4 text-sm text-danger-fg">
            {savedError}
          </div>
        )}

        <DataTable
          columns={columns}
          rows={saved}
          getRowId={(row) => row.id}
          ariaLabel="Saved reports"
          loading={savedLoading}
          emptyState={
            <EmptyState
              title="No saved reports yet"
              description={
                canWrite
                  ? "Choose a report type and period, then select Generate report to keep a snapshot."
                  : "Reports generated by your team will appear here."
              }
            />
          }
        />
      </section>
    </div>
  )
}

function humanize(value: string): string {
  return value
    .toLowerCase()
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ")
}

function formatDuration(seconds: number | null): string {
  if (seconds === null || Number.isNaN(seconds)) return "--"
  if (seconds < 60) return `${Math.round(seconds)}s`
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  if (hours < 24) return rest ? `${hours}h ${rest}m` : `${hours}h`
  const days = Math.floor(hours / 24)
  const restHours = hours % 24
  return restHours ? `${days}d ${restHours}h` : `${days}d`
}

function formatDate(iso: string | null): string {
  if (!iso) return "--"
  return new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" })
}

export default ReportsWorkspace
