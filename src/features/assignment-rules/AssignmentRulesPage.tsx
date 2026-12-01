import { useEffect, useMemo, useState } from "react"
import { Plus, Trash2 } from "lucide-react"

import Badge from "../../components/ui/Badge"
import Button from "../../components/ui/Button"
import ConfirmDialog from "../../components/ui/ConfirmDialog"
import DataTable, { type DataTableColumn } from "../../components/ui/DataTable"
import Dialog from "../../components/ui/Dialog"
import EmptyState from "../../components/EmptyState"
import IconButton from "../../components/ui/IconButton"
import Skeleton from "../../components/ui/Skeleton"
import { useToast } from "../../components/ui/Toast"
import {
  apiCreateAssignmentRule,
  apiDeleteAssignmentRule,
  apiGetAssignmentRuleTeams,
  apiGetAssignmentRules,
  apiPatchAssignmentRule,
  ApiError,
  type AssignmentRulePayload,
  type AssignmentRuleRow,
} from "../../lib/api"

const VALID_FIELDS = ["severity", "priority", "category", "asset_criticality"] as const
const VALID_OPS = ["eq", "ne", "in"] as const

type ConditionRow = { field: string; op: string; value: string }

type Draft = {
  name: string
  conditions: ConditionRow[]
  assignToTeamId: string
  priorityOrder: string
  enabled: boolean
}

function emptyDraft(defaultTeamId: string): Draft {
  return {
    name: "",
    conditions: [{ field: "severity", op: "eq", value: "" }],
    assignToTeamId: defaultTeamId,
    priorityOrder: "0",
    enabled: true,
  }
}

function draftFromRule(rule: AssignmentRuleRow): Draft {
  return {
    name: rule.name,
    conditions: rule.match_conditions.map((c) => ({ field: c.field, op: c.op, value: String(c.value) })),
    assignToTeamId: rule.assign_to_team_id ?? "",
    priorityOrder: String(rule.priority_order),
    enabled: rule.enabled,
  }
}

type FormDialogProps = {
  open: boolean
  onClose: () => void
  existingRule: AssignmentRuleRow | null
  teams: { id: string; name: string }[]
  onSaved: (rule: AssignmentRuleRow) => void
}

function RuleFormDialog({ open, onClose, existingRule, teams, onSaved }: FormDialogProps) {
  const toast = useToast()
  const [draft, setDraft] = useState<Draft>(emptyDraft(teams[0]?.id ?? ""))
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (open) {
      setDraft(existingRule ? draftFromRule(existingRule) : emptyDraft(teams[0]?.id ?? ""))
      setError(null)
    }
  }, [open, existingRule, teams])

  async function submit() {
    if (!draft.name.trim()) {
      setError("A name is required.")
      return
    }
    if (!draft.assignToTeamId) {
      setError("Pick a team to assign to.")
      return
    }
    setSubmitting(true)
    setError(null)
    const payload: AssignmentRulePayload = {
      name: draft.name.trim(),
      match_conditions: draft.conditions.filter((c) => c.field && c.value.trim()),
      assign_to_team_id: draft.assignToTeamId,
      priority_order: Number(draft.priorityOrder) || 0,
      enabled: draft.enabled,
    }
    try {
      const saved = existingRule
        ? await apiPatchAssignmentRule(existingRule.id, {
            name: payload.name,
            assign_to_team_id: payload.assign_to_team_id,
            priority_order: payload.priority_order,
            enabled: payload.enabled,
          })
        : await apiCreateAssignmentRule(payload)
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
      title={existingRule ? "Edit assignment rule" : "New assignment rule"}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={() => void submit()} loading={submitting}>
            {existingRule ? "Save changes" : "Create rule"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <p className="text-sm text-danger-fg">{error}</p>}

        <label className="block">
          <span className="mb-1 block text-xs font-medium text-fg-muted">Name</span>
          <input
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
          />
        </label>

        {!existingRule && (
          <div>
            <div className="mb-1 flex items-center justify-between">
              <span className="text-xs font-medium text-fg-muted">When ALL of these match a ticket</span>
              <button
                type="button"
                onClick={() => setDraft({ ...draft, conditions: [...draft.conditions, { field: "severity", op: "eq", value: "" }] })}
                className="text-xs font-medium text-brand-400 hover:underline"
              >
                + Add condition
              </button>
            </div>
            <div className="space-y-2">
              {draft.conditions.map((row, i) => (
                <div key={i} className="flex items-center gap-2">
                  <select
                    value={row.field}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        conditions: draft.conditions.map((r, j) => (j === i ? { ...r, field: e.target.value } : r)),
                      })
                    }
                    className="rounded-control border border-line bg-surface-sunken px-2 py-1.5 text-xs text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                  >
                    {VALID_FIELDS.map((f) => (
                      <option key={f} value={f}>
                        {f}
                      </option>
                    ))}
                  </select>
                  <select
                    value={row.op}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        conditions: draft.conditions.map((r, j) => (j === i ? { ...r, op: e.target.value } : r)),
                      })
                    }
                    className="rounded-control border border-line bg-surface-sunken px-2 py-1.5 text-xs text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                  >
                    {VALID_OPS.map((op) => (
                      <option key={op} value={op}>
                        {op}
                      </option>
                    ))}
                  </select>
                  <input
                    value={row.value}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        conditions: draft.conditions.map((r, j) => (j === i ? { ...r, value: e.target.value } : r)),
                      })
                    }
                    placeholder={row.op === "in" ? "comma,separated,values" : "value"}
                    className="flex-1 rounded-control border border-line bg-surface-sunken px-2 py-1.5 text-xs text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                  />
                  <IconButton
                    icon={Trash2}
                    label="Remove condition"
                    size={14}
                    onClick={() => setDraft({ ...draft, conditions: draft.conditions.filter((_, j) => j !== i) })}
                  />
                </div>
              ))}
            </div>
            <p className="mt-1 text-[11px] text-fg-subtle">Conditions can't be changed after creation -- delete and recreate instead.</p>
          </div>
        )}

        <div className="grid grid-cols-2 gap-4">
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-fg-muted">Assign to team</span>
            <select
              value={draft.assignToTeamId}
              onChange={(e) => setDraft({ ...draft, assignToTeamId: e.target.value })}
              className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            >
              <option value="">Select a team</option>
              {teams.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-fg-muted">Priority order (checked first = lowest)</span>
            <input
              type="number"
              min={0}
              max={10000}
              value={draft.priorityOrder}
              onChange={(e) => setDraft({ ...draft, priorityOrder: e.target.value })}
              className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
            />
          </label>
        </div>
      </div>
    </Dialog>
  )
}

/** The shared "Assignment rules" screen (S5/P24): owner + security_manager
 * both get full CRUD here -- the backend gates both roles identically
 * (docs/DECISIONS.md), unlike detection rules' narrower owner-only
 * custom-rule write. */
function AssignmentRulesPage() {
  const toast = useToast()
  const [rules, setRules] = useState<AssignmentRuleRow[] | null>(null)
  const [teams, setTeams] = useState<{ id: string; name: string }[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState("")
  const [formOpen, setFormOpen] = useState(false)
  const [editingRule, setEditingRule] = useState<AssignmentRuleRow | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<AssignmentRuleRow | null>(null)

  function load() {
    setLoading(true)
    setLoadError("")
    Promise.all([apiGetAssignmentRules(), apiGetAssignmentRuleTeams()])
      .then(([rulesResp, teamsResp]) => {
        setRules(rulesResp.assignment_rules)
        setTeams(teamsResp.teams)
      })
      .catch((err: unknown) => setLoadError(err instanceof ApiError ? err.message : "Could not load assignment rules."))
      .finally(() => setLoading(false))
  }

  useEffect(load, [])

  const teamName = useMemo(() => new Map(teams.map((t) => [t.id, t.name])), [teams])

  async function confirmDelete() {
    if (!deleteTarget) return
    try {
      await apiDeleteAssignmentRule(deleteTarget.id)
      setRules((prev) => prev?.filter((r) => r.id !== deleteTarget.id) ?? prev)
      toast.show("Rule deleted.", { tone: "success" })
    } catch (err) {
      toast.show(err instanceof ApiError ? err.message : "Could not delete this rule.", { tone: "danger" })
    } finally {
      setDeleteTarget(null)
    }
  }

  const columns: DataTableColumn<AssignmentRuleRow>[] = [
    { key: "name", header: "Name", render: (r) => <span className="font-medium text-fg-primary">{r.name}</span>, sortValue: (r) => r.name },
    {
      key: "conditions",
      header: "When",
      render: (r) => (
        <span className="text-xs text-fg-muted">
          {r.match_conditions.map((c) => `${c.field} ${c.op} ${String(c.value)}`).join(" AND ") || "--"}
        </span>
      ),
    },
    {
      key: "team",
      header: "Assign to",
      render: (r) => (r.assign_to_team_id ? teamName.get(r.assign_to_team_id) ?? "Unknown team" : "--"),
    },
    { key: "priority", header: "Priority", render: (r) => r.priority_order, sortValue: (r) => r.priority_order },
    { key: "enabled", header: "Enabled", render: (r) => <Badge tone={r.enabled ? "success" : "neutral"}>{r.enabled ? "Yes" : "No"}</Badge> },
    {
      key: "actions",
      header: "",
      render: (r) => (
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
    },
  ]

  return (
    <div className="space-y-6 p-6 lg:p-8">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-fg-primary">Assignment rules</h1>
          <p className="mt-1 text-sm text-fg-muted">Checked in priority order to auto-assign a new ticket to a team.</p>
        </div>
        <Button
          variant="primary"
          icon={<Plus size={16} />}
          onClick={() => {
            setEditingRule(null)
            setFormOpen(true)
          }}
        >
          New rule
        </Button>
      </div>

      {loading && <Skeleton count={4} className="h-12 w-full" />}
      {!loading && loadError && (
        <EmptyState title="Couldn't load assignment rules" description={loadError} action={{ label: "Retry", onClick: load }} />
      )}
      {!loading && !loadError && rules && (
        <DataTable
          ariaLabel="Assignment rules"
          columns={columns}
          rows={rules}
          getRowId={(r) => r.id}
          emptyState={<EmptyState title="No assignment rules" description="Tickets fall back to least-loaded assignment within their team." />}
        />
      )}

      <RuleFormDialog
        open={formOpen}
        onClose={() => setFormOpen(false)}
        existingRule={editingRule}
        teams={teams}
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
        title="Delete this assignment rule?"
        impact={`"${deleteTarget?.name}" will stop being considered for new tickets. This cannot be undone.`}
        confirmLabel="Delete"
      />
    </div>
  )
}

export default AssignmentRulesPage
