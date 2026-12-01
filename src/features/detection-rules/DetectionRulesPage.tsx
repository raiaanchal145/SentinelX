import { useEffect, useMemo, useState } from "react"
import { FlaskConical, Plus, Trash2 } from "lucide-react"

import Badge from "../../components/ui/Badge"
import Button from "../../components/ui/Button"
import ConfirmDialog from "../../components/ui/ConfirmDialog"
import DataTable, { type DataTableColumn } from "../../components/ui/DataTable"
import Dialog from "../../components/ui/Dialog"
import EmptyState from "../../components/EmptyState"
import IconButton from "../../components/ui/IconButton"
import SegmentedControl from "../../components/ui/SegmentedControl"
import Skeleton from "../../components/ui/Skeleton"
import { useToast } from "../../components/ui/Toast"
import { useMe } from "../../lib/me"
import {
  apiCreateDetectionRule,
  apiDeleteDetectionRule,
  apiGetDetectionRuleQuality,
  apiGetDetectionRules,
  apiPatchDetectionRule,
  apiPatchDetectionRuleEnabled,
  apiTestDetectionRuleDryRun,
  ApiError,
  type CustomDetectionRulePayload,
  type DetectionRuleQualityRow,
  type DetectionRuleRow,
} from "../../lib/api"

const SEVERITIES = ["critical", "high", "medium", "low", "info"] as const
const SEVERITY_TONE: Record<string, "danger" | "brand" | "neutral" | "success"> = {
  critical: "danger",
  high: "danger",
  medium: "brand",
  low: "neutral",
  info: "neutral",
}

type MatchRow = { field: string; op: string; value: string }

type DraftState = {
  name: string
  description: string
  ruleType: "threshold" | "pattern"
  severity: (typeof SEVERITIES)[number]
  mitreTechnique: string
  dedupWindowSeconds: string
  // threshold
  eventTypes: string
  threshold: string
  windowSeconds: string
  groupBy: "user" | "ip" | "host"
  // pattern
  match: MatchRow[]
  exclude: MatchRow[]
}

const EMPTY_DRAFT: DraftState = {
  name: "",
  description: "",
  ruleType: "threshold",
  severity: "medium",
  mitreTechnique: "",
  dedupWindowSeconds: "900",
  eventTypes: "",
  threshold: "5",
  windowSeconds: "300",
  groupBy: "user",
  match: [{ field: "username", op: "eq", value: "" }],
  exclude: [],
}

function draftFromRule(rule: DetectionRuleRow): DraftState {
  const cond = rule.condition as Record<string, unknown>
  if (rule.rule_type === "pattern") {
    return {
      ...EMPTY_DRAFT,
      name: rule.name,
      description: rule.description ?? "",
      ruleType: "pattern",
      severity: rule.severity,
      mitreTechnique: rule.mitre_technique ?? "",
      match: (cond.match as MatchRow[] | undefined)?.length ? (cond.match as MatchRow[]) : EMPTY_DRAFT.match,
      exclude: (cond.exclude as MatchRow[] | undefined) ?? [],
    }
  }
  return {
    ...EMPTY_DRAFT,
    name: rule.name,
    description: rule.description ?? "",
    ruleType: "threshold",
    severity: rule.severity,
    mitreTechnique: rule.mitre_technique ?? "",
    eventTypes: ((cond.event_types as string[] | undefined) ?? []).join(", "),
    threshold: String(cond.threshold ?? 5),
    windowSeconds: String(cond.window_seconds ?? 300),
    groupBy: (cond.group_by as DraftState["groupBy"] | undefined) ?? "user",
  }
}

function draftToCondition(draft: DraftState): Record<string, unknown> {
  if (draft.ruleType === "pattern") {
    return {
      match: draft.match.filter((m) => m.field.trim() && m.value.trim()),
      exclude: draft.exclude.filter((m) => m.field.trim() && m.value.trim()),
    }
  }
  return {
    event_types: draft.eventTypes.split(",").map((s) => s.trim()).filter(Boolean),
    threshold: Number(draft.threshold) || 2,
    window_seconds: Number(draft.windowSeconds) || 300,
    group_by: draft.groupBy,
  }
}

function MatchRowsEditor({
  label,
  rows,
  onChange,
}: {
  label: string
  rows: MatchRow[]
  onChange: (rows: MatchRow[]) => void
}) {
  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <span className="text-xs font-medium text-fg-muted">{label}</span>
        <button
          type="button"
          onClick={() => onChange([...rows, { field: "", op: "eq", value: "" }])}
          className="text-xs font-medium text-brand-400 hover:underline"
        >
          + Add condition
        </button>
      </div>
      <div className="space-y-2">
        {rows.map((row, i) => (
          <div key={i} className="flex items-center gap-2">
            <input
              value={row.field}
              onChange={(e) => onChange(rows.map((r, j) => (j === i ? { ...r, field: e.target.value } : r)))}
              placeholder="field (e.g. username)"
              className="w-1/3 rounded-control border border-line bg-surface-sunken px-2 py-1.5 text-xs text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
            <select
              value={row.op}
              onChange={(e) => onChange(rows.map((r, j) => (j === i ? { ...r, op: e.target.value } : r)))}
              className="rounded-control border border-line bg-surface-sunken px-2 py-1.5 text-xs text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            >
              {["eq", "contains", "starts_with", "ends_with", "regex"].map((op) => (
                <option key={op} value={op}>
                  {op}
                </option>
              ))}
            </select>
            <input
              value={row.value}
              onChange={(e) => onChange(rows.map((r, j) => (j === i ? { ...r, value: e.target.value } : r)))}
              placeholder="value"
              className="flex-1 rounded-control border border-line bg-surface-sunken px-2 py-1.5 text-xs text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
            <IconButton icon={Trash2} label="Remove condition" size={14} onClick={() => onChange(rows.filter((_, j) => j !== i))} />
          </div>
        ))}
        {rows.length === 0 && <p className="text-xs text-fg-subtle">None.</p>}
      </div>
    </div>
  )
}

type RuleFormDialogProps = {
  open: boolean
  onClose: () => void
  existingRule: DetectionRuleRow | null
  onSaved: (rule: DetectionRuleRow) => void
}

function RuleFormDialog({ open, onClose, existingRule, onSaved }: RuleFormDialogProps) {
  const toast = useToast()
  const [draft, setDraft] = useState<DraftState>(EMPTY_DRAFT)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [dryRun, setDryRun] = useState<{ events_considered: number; match_count: number } | null>(null)
  const [dryRunning, setDryRunning] = useState(false)

  useEffect(() => {
    if (open) {
      setDraft(existingRule ? draftFromRule(existingRule) : EMPTY_DRAFT)
      setError(null)
      setDryRun(null)
    }
  }, [open, existingRule])

  async function runDryRun() {
    setDryRunning(true)
    setError(null)
    try {
      const result = await apiTestDetectionRuleDryRun({ rule_type: draft.ruleType, condition: draftToCondition(draft) })
      setDryRun(result)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not test this rule.")
    } finally {
      setDryRunning(false)
    }
  }

  async function submit() {
    if (!draft.name.trim()) {
      setError("A name is required.")
      return
    }
    setSubmitting(true)
    setError(null)
    const payload: CustomDetectionRulePayload = {
      name: draft.name.trim(),
      description: draft.description.trim() || null,
      rule_type: draft.ruleType,
      condition: draftToCondition(draft),
      severity: draft.severity,
      mitre_technique: draft.mitreTechnique.trim() || null,
      dedup_window_seconds: Number(draft.dedupWindowSeconds) || 900,
    }
    try {
      const saved = existingRule
        ? await apiPatchDetectionRule(existingRule.id, payload)
        : await apiCreateDetectionRule(payload)
      toast.show(existingRule ? "Rule updated." : "Rule created.", { tone: "success" })
      onSaved(saved)
      onClose()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save this rule.")
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={existingRule ? "Edit custom rule" : "New custom rule"}
      footer={
        <>
          <Button variant="ghost" onClick={() => void runDryRun()} loading={dryRunning} icon={<FlaskConical size={14} />}>
            Test against recent events
          </Button>
          <Button variant="primary" onClick={() => void submit()} loading={submitting}>
            {existingRule ? "Save changes" : "Create rule"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <p className="text-sm text-danger-fg">{error}</p>}
        {dryRun && (
          <div className="rounded-control border border-line bg-surface-sunken p-2.5 text-xs text-fg-secondary">
            Would have matched <strong className="text-fg-primary">{dryRun.match_count}</strong> time(s) across the
            last <strong className="text-fg-primary">{dryRun.events_considered}</strong> events. Nothing was created.
          </div>
        )}

        <label className="block">
          <span className="mb-1 block text-xs font-medium text-fg-muted">Name</span>
          <input
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
          />
        </label>

        <label className="block">
          <span className="mb-1 block text-xs font-medium text-fg-muted">Description (optional)</span>
          <textarea
            value={draft.description}
            onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            rows={2}
            className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
          />
        </label>

        {!existingRule && (
          <div>
            <span className="mb-1 block text-xs font-medium text-fg-muted">Rule type</span>
            <SegmentedControl
              ariaLabel="Rule type"
              value={draft.ruleType}
              onChange={(value) => setDraft({ ...draft, ruleType: value as DraftState["ruleType"] })}
              options={[
                { value: "threshold", label: "Threshold" },
                { value: "pattern", label: "Pattern" },
              ]}
            />
          </div>
        )}

        {draft.ruleType === "threshold" ? (
          <div className="space-y-3 rounded-card border border-line bg-surface-sunken/50 p-3">
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-fg-muted">Event types (comma separated)</span>
              <input
                value={draft.eventTypes}
                onChange={(e) => setDraft({ ...draft, eventTypes: e.target.value })}
                placeholder="login_failed"
                className="w-full rounded-control border border-line bg-surface px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
              />
            </label>
            <div className="grid grid-cols-3 gap-3">
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-fg-muted">Threshold</span>
                <input
                  type="number"
                  min={2}
                  value={draft.threshold}
                  onChange={(e) => setDraft({ ...draft, threshold: e.target.value })}
                  className="w-full rounded-control border border-line bg-surface px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-fg-muted">Window (seconds)</span>
                <input
                  type="number"
                  min={60}
                  max={86400}
                  value={draft.windowSeconds}
                  onChange={(e) => setDraft({ ...draft, windowSeconds: e.target.value })}
                  className="w-full rounded-control border border-line bg-surface px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-fg-muted">Group by</span>
                <select
                  value={draft.groupBy}
                  onChange={(e) => setDraft({ ...draft, groupBy: e.target.value as DraftState["groupBy"] })}
                  className="w-full rounded-control border border-line bg-surface px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                >
                  {["user", "ip", "host"].map((g) => (
                    <option key={g} value={g}>
                      {g}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>
        ) : (
          <div className="space-y-3 rounded-card border border-line bg-surface-sunken/50 p-3">
            <MatchRowsEditor label="Match (all must hold)" rows={draft.match} onChange={(rows) => setDraft({ ...draft, match: rows })} />
            <MatchRowsEditor label="Exclude (none may hold)" rows={draft.exclude} onChange={(rows) => setDraft({ ...draft, exclude: rows })} />
            <p className="text-[11px] text-fg-subtle">
              A regex pattern is capped at 200 characters and rejected if it has a nested quantifier (e.g. (a+)+).
            </p>
          </div>
        )}

        <div className="grid grid-cols-3 gap-3">
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-fg-muted">Severity</span>
            <select
              value={draft.severity}
              onChange={(e) => setDraft({ ...draft, severity: e.target.value as DraftState["severity"] })}
              className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            >
              {SEVERITIES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-fg-muted">MITRE ID (optional)</span>
            <input
              value={draft.mitreTechnique}
              onChange={(e) => setDraft({ ...draft, mitreTechnique: e.target.value })}
              placeholder="T1110"
              className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-fg-muted">Dedup window (s)</span>
            <input
              type="number"
              min={60}
              max={86400}
              value={draft.dedupWindowSeconds}
              onChange={(e) => setDraft({ ...draft, dedupWindowSeconds: e.target.value })}
              className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
          </label>
        </div>
      </div>
    </Dialog>
  )
}

/**
 * The shared "Detection rules" screen (S5/P24): owner + security_manager
 * both reach it (thin wrappers in features/owner and features/manager
 * mount it), but only the owner gets the create/edit/delete controls --
 * the backend's require_custom_rule_write is owner-only, narrower than
 * the enable/disable toggle's owner-or-security_manager gate, which
 * both roles can use here.
 */
function DetectionRulesPage() {
  const toast = useToast()
  const { me } = useMe()
  const isOwner = me?.role === "organization_admin"

  const [rules, setRules] = useState<DetectionRuleRow[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState("")
  const [formOpen, setFormOpen] = useState(false)
  const [editingRule, setEditingRule] = useState<DetectionRuleRow | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<DetectionRuleRow | null>(null)
  // S7 STEP 5: analyst-confirmed precision per rule, keyed by rule id.
  // Empty object (not null) when quality data hasn't loaded yet or the
  // call failed -- the "Rule quality" column then just reads as "No
  // data" per row instead of breaking the page.
  const [quality, setQuality] = useState<Record<string, DetectionRuleQualityRow>>({})

  function load() {
    setLoading(true)
    setLoadError("")
    apiGetDetectionRules()
      .then((data) => setRules(data.rules))
      .catch((err: unknown) => setLoadError(err instanceof ApiError ? err.message : "Could not load detection rules."))
      .finally(() => setLoading(false))

    apiGetDetectionRuleQuality()
      .then((data) => setQuality(Object.fromEntries(data.rules.map((r) => [r.id, r]))))
      .catch(() => setQuality({}))
  }

  useEffect(load, [])

  async function toggleEnabled(rule: DetectionRuleRow) {
    try {
      await apiPatchDetectionRuleEnabled(rule.id, !rule.enabled)
      setRules((prev) => prev?.map((r) => (r.id === rule.id ? { ...r, enabled: !rule.enabled } : r)) ?? prev)
    } catch (err) {
      toast.show(err instanceof ApiError ? err.message : "Could not change this rule.", { tone: "danger" })
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return
    try {
      await apiDeleteDetectionRule(deleteTarget.id)
      setRules((prev) => prev?.filter((r) => r.id !== deleteTarget.id) ?? prev)
      toast.show("Rule deleted.", { tone: "success" })
    } catch (err) {
      toast.show(err instanceof ApiError ? err.message : "Could not delete this rule.", { tone: "danger" })
    } finally {
      setDeleteTarget(null)
    }
  }

  const columns = useMemo<DataTableColumn<DetectionRuleRow>[]>(() => {
    const base: DataTableColumn<DetectionRuleRow>[] = [
      { key: "name", header: "Name", render: (r) => <span className="font-medium text-fg-primary">{r.name}</span>, sortValue: (r) => r.name },
      {
        key: "type",
        header: "Type",
        render: (r) => <Badge tone={r.builtin ? "neutral" : "brand"}>{r.builtin ? "Built-in" : "Custom"}</Badge>,
      },
      {
        key: "severity",
        header: "Severity",
        render: (r) => <Badge tone={SEVERITY_TONE[r.severity]}>{r.severity}</Badge>,
      },
      { key: "mitre", header: "MITRE", render: (r) => r.mitre_technique ?? "--" },
      { key: "hits", header: "Hits (7d)", render: (r) => r.hits_7d, sortValue: (r) => r.hits_7d },
      {
        key: "rule_quality",
        header: "Rule quality",
        render: (r) => {
          const q = quality[r.id]
          if (!q || q.analyst_confirmed_precision === null) {
            return <span className="text-xs text-fg-muted">No data yet</span>
          }
          const pct = Math.round(q.analyst_confirmed_precision * 100)
          return (
            <div className="flex flex-col gap-0.5">
              <Badge tone={pct >= 80 ? "success" : pct >= 50 ? "brand" : "danger"}>{pct}% confirmed</Badge>
              <span className="text-[11px] text-fg-muted">
                {q.converted} converted / {q.dismissed} dismissed
              </span>
            </div>
          )
        },
        sortValue: (r) => quality[r.id]?.analyst_confirmed_precision ?? -1,
      },
      {
        key: "enabled",
        header: "Enabled for this org",
        render: (r) => (
          <SegmentedControl
            ariaLabel={`${r.name} enabled`}
            value={r.enabled ? "on" : "off"}
            onChange={() => void toggleEnabled(r)}
            options={[
              { value: "on", label: "On" },
              { value: "off", label: "Off" },
            ]}
          />
        ),
      },
    ]
    if (isOwner) {
      base.push({
        key: "actions",
        header: "",
        render: (r) =>
          r.builtin ? null : (
            <div className="flex items-center gap-2">
              <Button
                variant="ghost"
                onClick={() => {
                  setEditingRule(r)
                  setFormOpen(true)
                }}
              >
                Edit
              </Button>
              <IconButton icon={Trash2} label={`Delete ${r.name}`} size={14} onClick={() => setDeleteTarget(r)} />
            </div>
          ),
      })
    }
    return base
  }, [isOwner, quality])

  return (
    <div className="space-y-6 p-6 lg:p-8">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-fg-primary">Detection rules</h1>
          <p className="mt-1 text-sm text-fg-muted">Built-in and custom rules, and how often each has fired this week.</p>
        </div>
        {isOwner && (
          <Button
            variant="primary"
            icon={<Plus size={16} />}
            onClick={() => {
              setEditingRule(null)
              setFormOpen(true)
            }}
          >
            New custom rule
          </Button>
        )}
      </div>

      {loading && <Skeleton count={5} className="h-12 w-full" />}
      {!loading && loadError && (
        <EmptyState title="Couldn't load detection rules" description={loadError} action={{ label: "Retry", onClick: load }} />
      )}
      {!loading && !loadError && rules && (
        <DataTable
          ariaLabel="Detection rules"
          columns={columns}
          rows={rules}
          getRowId={(r) => r.id}
          emptyState={<EmptyState title="No detection rules" description="Nothing is seeded yet." />}
        />
      )}

      <RuleFormDialog
        open={formOpen}
        onClose={() => setFormOpen(false)}
        existingRule={editingRule}
        onSaved={(saved) =>
          setRules((prev) => {
            if (!prev) return prev
            const exists = prev.some((r) => r.id === saved.id)
            return exists ? prev.map((r) => (r.id === saved.id ? saved : r)) : [...prev, saved]
          })
        }
      />

      <ConfirmDialog
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => void confirmDelete()}
        title="Delete this custom rule?"
        impact={`"${deleteTarget?.name}" will stop matching events immediately. This cannot be undone.`}
        confirmLabel="Delete"
      />
    </div>
  )
}

export default DetectionRulesPage
