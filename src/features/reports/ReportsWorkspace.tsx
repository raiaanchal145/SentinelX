import { useEffect, useMemo, useState, type ReactNode } from "react"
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
import Tabs, { type TabItem } from "../../components/ui/Tabs"
import { useToast } from "../../components/ui/Toast"

import { ApiError } from "../../lib/api"
import { useMe } from "../../lib/me"
import {
  apiDownloadReportCsv,
  apiGenerateReport,
  apiGetReportSummary,
  apiListReports,
  type AtRiskTicket,
  type AuditReportContent,
  type BreachedTicket,
  type IncidentReportContent,
  type ManagementReportContent,
  type PrivilegedAction,
  type ReportContent,
  type ReportRow,
  type ReportType,
  type ReportWindow,
  type SlaReportContent,
} from "../../lib/reportsApi"

type Range = "7d" | "30d" | "90d" | "custom"

const RANGE_DAYS: Record<"7d" | "30d" | "90d", number> = { "7d": 7, "30d": 30, "90d": 90 }
const RANGE_OPTIONS: { value: Range; label: string }[] = [
  { value: "7d", label: "7d" },
  { value: "30d", label: "30d" },
  { value: "90d", label: "90d" },
  { value: "custom", label: "Custom" },
]

const REPORT_TYPE_LABELS: Record<ReportType, string> = {
  incident: "Incident",
  management: "Management",
  sla: "SLA",
  audit: "Audit",
}

const ALL_TYPES: ReportType[] = ["incident", "management", "sla", "audit"]

// docs/DECISIONS.md "S2 Reports": the auditor role is compliance-facing,
// not operational -- management (AI spend, approvals) and sla (ticket
// workload) stay out of reach. This mirrors AUDITOR_ALLOWED_TYPES in
// routers/reports.py, which is the real gate -- hiding the tabs here is
// defense in depth, not the only enforcement.
const AUDITOR_VISIBLE_TYPES: ReportType[] = ["incident", "audit"]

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

/** Shared reports workspace for the SOC, Manager and Auditor areas. Same
 * API, same four report types -- the tabs pick which type's live summary
 * is showing (and which type "Generate report" saves), the segmented
 * control plus an optional custom range pick the window. Saving a report
 * snapshots that summary into the reports table; the saved list below
 * never recomputes it. */
function ReportsWorkspace({ title, subtitle, defaultReportType }: ReportsWorkspaceProps) {
  const { me } = useMe()
  const toast = useToast()
  const canWrite = me?.effective_modules?.reports === "write"
  const visibleTypes = me?.role === "auditor" ? AUDITOR_VISIBLE_TYPES : ALL_TYPES

  const [reportType, setReportType] = useState<ReportType>(
    visibleTypes.includes(defaultReportType) ? defaultReportType : visibleTypes[0],
  )
  useEffect(() => {
    if (!visibleTypes.includes(reportType)) setReportType(visibleTypes[0])
    // Only re-check when the role's visible-type set can have changed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me?.role])

  const [range, setRange] = useState<Range>("30d")
  const [customFrom, setCustomFrom] = useState("")
  const [customTo, setCustomTo] = useState("")

  // Either a day count or an explicit range -- null while a custom range
  // is selected but not yet fully entered, so nothing fetches on a
  // half-filled date pair.
  const window = useMemo<ReportWindow | null>(() => {
    if (range === "custom") {
      if (!customFrom || !customTo) return null
      return { date_from: `${customFrom}T00:00:00`, date_to: `${customTo}T23:59:59` }
    }
    return { days: RANGE_DAYS[range] }
  }, [range, customFrom, customTo])

  const [summary, setSummary] = useState<ReportContent | null>(null)
  const [loading, setLoading] = useState(true)
  const [summaryError, setSummaryError] = useState("")
  const [forbidden, setForbidden] = useState(false)

  const [saved, setSaved] = useState<ReportRow[]>([])
  const [savedLoading, setSavedLoading] = useState(true)
  const [savedError, setSavedError] = useState("")

  const [generating, setGenerating] = useState(false)
  const [downloadingId, setDownloadingId] = useState<string | null>(null)

  function loadSummary() {
    if (!window) return
    setLoading(true)
    setSummaryError("")
    setForbidden(false)
    apiGetReportSummary({ report_type: reportType, window })
      .then((res) => setSummary(res))
      .catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 403) {
          setForbidden(true)
          setSummaryError(err.message)
        } else {
          setSummaryError(err instanceof ApiError ? err.message : "Could not load the report summary.")
        }
      })
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    setSummary(null)
    loadSummary()
    // loadSummary reads reportType/window from the closure directly.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reportType, range, customFrom, customTo])

  function loadSaved() {
    setSavedLoading(true)
    setSavedError("")
    apiListReports()
      .then((res) => setSaved(res.reports))
      .catch((err: unknown) =>
        setSavedError(err instanceof ApiError ? err.message : "Could not load saved reports."),
      )
      .finally(() => setSavedLoading(false))
  }

  useEffect(() => {
    loadSaved()
  }, [])

  async function generate() {
    if (!window) {
      toast.show("Choose a start and end date first.", { tone: "danger" })
      return
    }
    setGenerating(true)
    try {
      const created = await apiGenerateReport({ report_type: reportType, window })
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

  function renderSummary(): ReactNode {
    if (forbidden) {
      return (
        <EmptyState
          title="No access to this report"
          description={summaryError || "Your role doesn't include this report type."}
        />
      )
    }
    if (!window) {
      return (
        <EmptyState
          title="Pick a date range"
          description="Choose a start and end date to see this report's numbers."
        />
      )
    }
    if (summaryError) {
      return (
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
      )
    }
    if (loading && !summary) {
      return (
        <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
          <Skeleton count={5} className="h-24 w-full" />
        </div>
      )
    }
    if (!summary) return null
    switch (summary.report_type) {
      case "incident":
        return <IncidentSummary content={summary} />
      case "management":
        return <ManagementSummary content={summary} />
      case "sla":
        return <SlaSummary content={summary} />
      case "audit":
        return <AuditSummary content={summary} />
      default:
        return null
    }
  }

  const tabs: TabItem[] = visibleTypes.map((type) => ({
    id: type,
    label: REPORT_TYPE_LABELS[type],
    content: type === reportType ? renderSummary() : null,
  }))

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

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-fg-primary">{title}</h1>
          <p className="mt-0.5 text-xs text-fg-muted">{subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl options={RANGE_OPTIONS} value={range} onChange={setRange} ariaLabel="Report period" />
          {range === "custom" && (
            <div className="flex items-center gap-1.5">
              <input
                type="date"
                value={customFrom}
                onChange={(event) => setCustomFrom(event.target.value)}
                max={customTo || undefined}
                aria-label="Start date"
                className="rounded-control border border-line bg-surface px-2 py-1.5 text-xs text-fg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
              />
              <span className="text-xs text-fg-muted">to</span>
              <input
                type="date"
                value={customTo}
                onChange={(event) => setCustomTo(event.target.value)}
                min={customFrom || undefined}
                aria-label="End date"
                className="rounded-control border border-line bg-surface px-2 py-1.5 text-xs text-fg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
              />
            </div>
          )}
          <IconButton icon={RefreshCw} label="Refresh report" onClick={loadSummary} />
          {canWrite && (
            <Button
              variant="primary"
              icon={<FilePlus2 size={16} aria-hidden="true" />}
              loading={generating}
              disabled={!window}
              onClick={() => void generate()}
            >
              Generate report
            </Button>
          )}
        </div>
      </div>

      <Tabs tabs={tabs} ariaLabel="Report type" value={reportType} onChange={(id) => setReportType(id as ReportType)} />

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

// ---------------------------------------------------------------------------
// Per-type summary bodies.
// ---------------------------------------------------------------------------

function IncidentSummary({ content }: { content: IncidentReportContent }) {
  const statusItems = Object.entries(content.by_status)
    .sort(([, a], [, b]) => b - a)
    .map(([status, count]) => ({ label: humanize(status), value: count }))
  const severityItems = SEVERITY_ORDER.filter((severity) => severity in content.by_severity).map((severity) => ({
    label: humanize(severity),
    value: content.by_severity[severity],
    tone: SEVERITY_TONE[severity],
  }))
  const categoryItems = Object.entries(content.by_category)
    .sort(([, a], [, b]) => b - a)
    .map(([category, count]) => ({ label: category === "uncategorized" ? "Uncategorized" : category, value: count }))
  const series = content.timeline.map((point) => ({ label: point.date, value: point.count }))

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        <KpiCard label="Total incidents" value={content.total} tone="critical" />
        <KpiCard label="Open" value={content.open} tone="high" />
        <KpiCard label="Resolved" value={content.resolved} tone="low" />
        <KpiCard label="Mean time to resolve" value={formatDuration(content.mttr_seconds)} />
        <KpiCard label="Linked alerts" value={content.linked_alert_count} />
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <section aria-label="Incidents opened over time" className="rounded-card border border-line bg-surface p-4 xl:col-span-2">
          <h2 className="text-sm font-semibold text-fg-primary">Opened over time</h2>
          <div className="mt-4">
            <Sparkline points={series} summary={`${content.total} incidents opened in the selected period`} />
          </div>
        </section>
        <section aria-label="Incidents by severity" className="rounded-card border border-line bg-surface p-4">
          <h2 className="text-sm font-semibold text-fg-primary">By severity</h2>
          <div className="mt-4">
            {severityItems.length > 0 ? (
              <BarStrip
                items={severityItems}
                summary={severityItems.map((item) => `${item.label}: ${item.value}`).join(", ")}
              />
            ) : (
              <p className="text-xs text-fg-muted">No incidents opened in the selected period.</p>
            )}
          </div>
        </section>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section aria-label="Incidents by status" className="rounded-card border border-line bg-surface p-4">
          <h2 className="text-sm font-semibold text-fg-primary">By status</h2>
          <div className="mt-4">
            {statusItems.length > 0 ? (
              <BarStrip items={statusItems} summary={statusItems.map((item) => `${item.label}: ${item.value}`).join(", ")} />
            ) : (
              <p className="text-xs text-fg-muted">No incidents opened in the selected period.</p>
            )}
          </div>
        </section>
        <section aria-label="Incidents by category" className="rounded-card border border-line bg-surface p-4">
          <h2 className="text-sm font-semibold text-fg-primary">By category</h2>
          <p className="mt-0.5 text-xs text-fg-muted">The rule that first linked each incident.</p>
          <div className="mt-4">
            {categoryItems.length > 0 ? (
              <BarStrip
                items={categoryItems}
                summary={categoryItems.map((item) => `${item.label}: ${item.value}`).join(", ")}
              />
            ) : (
              <p className="text-xs text-fg-muted">No incidents opened in the selected period.</p>
            )}
          </div>
        </section>
      </div>

      <section aria-label="Top detection rules" className="rounded-card border border-line bg-surface p-4">
        <h2 className="text-sm font-semibold text-fg-primary">Top detection rules</h2>
        {content.top_rules.length > 0 ? (
          <ol className="mt-3 space-y-2">
            {content.top_rules.map((rule) => (
              <li key={rule.rule_name} className="flex items-center justify-between gap-3 text-xs">
                <span className="truncate text-fg-secondary">{rule.rule_name}</span>
                <span className="font-medium text-fg-primary">{rule.count}</span>
              </li>
            ))}
          </ol>
        ) : (
          <p className="mt-3 text-xs text-fg-muted">No detection rules linked to incidents in the selected period.</p>
        )}
      </section>
    </div>
  )
}

function ManagementSummary({ content }: { content: ManagementReportContent }) {
  const decidedItems = Object.entries(content.approvals.decided)
    .sort(([, a], [, b]) => b - a)
    .map(([status, count]) => ({ label: humanize(status), value: count }))

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        <KpiCard label="Alerts" value={content.kpis.alerts} tone="high" />
        <KpiCard label="Incidents" value={content.kpis.incidents} tone="critical" />
        <KpiCard
          label="Open critical incidents"
          value={content.kpis.open_critical_incidents}
          tone={content.kpis.open_critical_incidents ? "critical" : "neutral"}
        />
        <KpiCard label="Mean time to acknowledge" value={formatDuration(content.kpis.mtta_seconds)} />
        <KpiCard label="Mean time to resolve" value={formatDuration(content.kpis.mttr_seconds)} />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section aria-label="Approvals" className="rounded-card border border-line bg-surface p-4">
          <h2 className="text-sm font-semibold text-fg-primary">Approvals</h2>
          <p className="mt-1 text-xs text-fg-muted">{content.approvals.pending} pending as of the end of this period.</p>
          <div className="mt-4">
            {decidedItems.length > 0 ? (
              <BarStrip items={decidedItems} summary={decidedItems.map((item) => `${item.label}: ${item.value}`).join(", ")} />
            ) : (
              <p className="text-xs text-fg-muted">No approvals decided in the selected period.</p>
            )}
          </div>
        </section>

        <section aria-label="AI usage" className="rounded-card border border-line bg-surface p-4">
          <h2 className="text-sm font-semibold text-fg-primary">AI usage</h2>
          {content.ai_usage ? (
            <dl className="mt-3 grid grid-cols-3 gap-3 text-center">
              <div>
                <dt className="text-xs text-fg-muted">Runs</dt>
                <dd className="mt-1 text-lg font-semibold text-fg-primary">{content.ai_usage.runs}</dd>
              </div>
              <div>
                <dt className="text-xs text-fg-muted">Tokens</dt>
                <dd className="mt-1 text-lg font-semibold text-fg-primary">{content.ai_usage.tokens_used.toLocaleString()}</dd>
              </div>
              <div>
                <dt className="text-xs text-fg-muted">Cost</dt>
                <dd className="mt-1 text-lg font-semibold text-fg-primary">${content.ai_usage.cost_usd.toFixed(2)}</dd>
              </div>
            </dl>
          ) : (
            <p className="mt-3 text-xs text-fg-muted">AI analysis isn't enabled for this organization.</p>
          )}
        </section>
      </div>
    </div>
  )
}

function SlaSummary({ content }: { content: SlaReportContent }) {
  const priorityItems = Object.entries(content.by_priority)
    .sort(([, a], [, b]) => b - a)
    .map(([priority, count]) => ({ label: priority, value: count }))

  const breachedColumns: DataTableColumn<BreachedTicket>[] = [
    {
      key: "ticket_number",
      header: "Ticket",
      render: (row) => <span className="font-mono text-xs text-fg-primary">{row.ticket_number}</span>,
      sortValue: (row) => row.ticket_number,
    },
    { key: "priority", header: "Priority", render: (row) => row.priority ?? "--" },
    { key: "due_at", header: "Was due", render: (row) => formatDate(row.due_at), sortValue: (row) => row.due_at },
    {
      key: "overdue",
      header: "Overdue by",
      render: (row) => formatDuration(row.overdue_seconds),
      sortValue: (row) => row.overdue_seconds,
    },
  ]

  const atRiskColumns: DataTableColumn<AtRiskTicket>[] = [
    {
      key: "ticket_number",
      header: "Ticket",
      render: (row) => <span className="font-mono text-xs text-fg-primary">{row.ticket_number}</span>,
      sortValue: (row) => row.ticket_number,
    },
    { key: "priority", header: "Priority", render: (row) => row.priority ?? "--" },
    { key: "due_at", header: "Due", render: (row) => formatDate(row.due_at), sortValue: (row) => row.due_at },
  ]

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        <KpiCard label="Total tickets" value={content.total} />
        <KpiCard
          label="SLA compliance"
          value={content.sla.compliance_pct !== null ? `${content.sla.compliance_pct}%` : "--"}
          tone={content.sla.compliance_pct !== null && content.sla.compliance_pct < 90 ? "critical" : "low"}
        />
        <KpiCard label="Met SLA" value={`${content.sla.met}/${content.sla.resolved_with_due_date}`} />
        <KpiCard label="Breached" value={content.breached_count} tone={content.breached_count ? "critical" : "neutral"} />
        <KpiCard label="At risk (24h)" value={content.at_risk.length} tone={content.at_risk.length ? "medium" : "neutral"} />
      </div>

      <section aria-label="Tickets by priority" className="rounded-card border border-line bg-surface p-4">
        <h2 className="text-sm font-semibold text-fg-primary">By priority</h2>
        <div className="mt-4">
          {priorityItems.length > 0 ? (
            <BarStrip items={priorityItems} summary={priorityItems.map((item) => `${item.label}: ${item.value}`).join(", ")} />
          ) : (
            <p className="text-xs text-fg-muted">No tickets opened in the selected period.</p>
          )}
        </div>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section aria-label="Breached tickets">
          <h2 className="mb-2 text-sm font-semibold text-fg-primary">Breached</h2>
          <DataTable
            columns={breachedColumns}
            rows={content.breached}
            getRowId={(row) => row.ticket_number}
            ariaLabel="Breached tickets"
            emptyState={<EmptyState title="No breaches" description="No ticket missed its due date in the selected period." />}
          />
        </section>
        <section aria-label="At-risk tickets">
          <h2 className="mb-2 text-sm font-semibold text-fg-primary">At risk</h2>
          <p className="mb-2 text-xs text-fg-muted">Live, due within the next 24 hours -- not limited to the selected period.</p>
          <DataTable
            columns={atRiskColumns}
            rows={content.at_risk}
            getRowId={(row) => row.ticket_number}
            ariaLabel="At-risk tickets"
            emptyState={<EmptyState title="Nothing at risk" description="No open ticket is due within the next 24 hours." />}
          />
        </section>
      </div>
    </div>
  )
}

function AuditSummary({ content }: { content: AuditReportContent }) {
  const actionItems = Object.entries(content.by_action)
    .sort(([, a], [, b]) => b - a)
    .slice(0, 10)
    .map(([action, count]) => ({ label: action, value: count }))
  const actorItems = Object.entries(content.by_actor_type)
    .sort(([, a], [, b]) => b - a)
    .map(([actorType, count]) => ({ label: humanize(actorType), value: count }))

  const privilegedRows: (PrivilegedAction & { _rowId: string })[] = content.privileged_actions.map((row, index) => ({
    ...row,
    _rowId: `${index}-${row.action}`,
  }))
  const columns: DataTableColumn<PrivilegedAction & { _rowId: string }>[] = [
    {
      key: "action",
      header: "Action",
      render: (row) => <span className="font-mono text-xs text-fg-secondary">{row.action}</span>,
      sortValue: (row) => row.action,
    },
    { key: "actor_type", header: "Actor", render: (row) => humanize(row.actor_type) },
    { key: "target_type", header: "Target", render: (row) => (row.target_type ? humanize(row.target_type) : "--") },
    {
      key: "created_at",
      header: "When",
      render: (row) => formatDate(row.created_at),
      sortValue: (row) => row.created_at ?? "",
    },
  ]

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3">
        <KpiCard label="Total entries" value={content.total} />
        <KpiCard
          label="Privileged actions"
          value={content.privileged_actions.length}
          tone={content.privileged_actions.length ? "high" : "neutral"}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section aria-label="Top audit actions" className="rounded-card border border-line bg-surface p-4">
          <h2 className="text-sm font-semibold text-fg-primary">Top actions</h2>
          <div className="mt-4">
            {actionItems.length > 0 ? (
              <BarStrip items={actionItems} summary={actionItems.map((item) => `${item.label}: ${item.value}`).join(", ")} />
            ) : (
              <p className="text-xs text-fg-muted">No audit activity in the selected period.</p>
            )}
          </div>
        </section>
        <section aria-label="By actor type" className="rounded-card border border-line bg-surface p-4">
          <h2 className="text-sm font-semibold text-fg-primary">By actor type</h2>
          <div className="mt-4">
            {actorItems.length > 0 ? (
              <BarStrip items={actorItems} summary={actorItems.map((item) => `${item.label}: ${item.value}`).join(", ")} />
            ) : (
              <p className="text-xs text-fg-muted">No audit activity in the selected period.</p>
            )}
          </div>
        </section>
      </div>

      <section aria-label="Privileged actions">
        <h2 className="mb-2 text-sm font-semibold text-fg-primary">Privileged actions</h2>
        <p className="mb-2 text-xs text-fg-muted">
          Access changes, approvals, device revokes and report exports -- the actions this report treats as privileged.
        </p>
        <DataTable
          columns={columns}
          rows={privilegedRows}
          getRowId={(row) => row._rowId}
          ariaLabel="Privileged actions"
          emptyState={<EmptyState title="No privileged actions" description="None of the tracked privileged actions occurred in the selected period." />}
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
