import { useEffect, useMemo, useState } from "react"
import { AlertTriangle, Bot, Ticket } from "lucide-react"

import Sidebar from "../../../components/Sidebar"
import Topbar from "../../../components/Topbar"
import Badge from "../../../components/ui/Badge"
import Button from "../../../components/ui/Button"
import ConfirmDialog from "../../../components/ui/ConfirmDialog"
import EmptyState from "../../../components/EmptyState"
import SegmentedControl from "../../../components/ui/SegmentedControl"
import Skeleton from "../../../components/ui/Skeleton"
import { useToast } from "../../../components/ui/Toast"
import {
  apiGetAiSettings,
  apiPatchAiSettings,
  ApiError,
  type AiSettings,
  type AiSettingsPatch,
} from "../../../lib/api"

const SEVERITY_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Off" },
  { value: "critical", label: "Critical" },
  { value: "high", label: "High" },
  { value: "medium", label: "Medium" },
  { value: "low", label: "Low" },
  { value: "info", label: "Info" },
]

type FormState = {
  aiEnabled: boolean
  lowRiskAutomationEnabled: boolean
  dailyCapInput: string
  monthlyCapInput: string
  thresholdSelect: string
  confidenceInput: string
}

function formFromSettings(settings: AiSettings): FormState {
  return {
    aiEnabled: settings.ai_enabled,
    lowRiskAutomationEnabled: settings.low_risk_automation_enabled,
    dailyCapInput: settings.explicit_daily_cap_usd === null ? "" : String(settings.explicit_daily_cap_usd),
    monthlyCapInput: settings.explicit_monthly_cap_usd === null ? "" : String(settings.explicit_monthly_cap_usd),
    thresholdSelect: settings.auto_ticket_threshold ?? "",
    confidenceInput: settings.auto_ticket_min_confidence === null ? "" : String(settings.auto_ticket_min_confidence),
  }
}

/**
 * Owner-only "Automation and AI" page (S5/P24): the AI toggle, the
 * low-risk-automation fails-closed toggle, cost caps with live spend,
 * and the auto-ticket severity/confidence gate. All five settings live
 * on organization_settings and go through the one PATCH
 * /organization/ai-settings endpoint (docs/API_CONTRACT.md "AI
 * settings").
 */
function OwnerAutomation() {
  const toast = useToast()
  const [settings, setSettings] = useState<AiSettings | null>(null)
  const [form, setForm] = useState<FormState | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState("")
  const [saving, setSaving] = useState(false)
  const [confirmEnableOpen, setConfirmEnableOpen] = useState(false)

  function load() {
    setLoading(true)
    setLoadError("")
    apiGetAiSettings()
      .then((data) => {
        setSettings(data)
        setForm(formFromSettings(data))
      })
      .catch((err: unknown) => setLoadError(err instanceof ApiError ? err.message : "Could not load automation settings."))
      .finally(() => setLoading(false))
  }

  useEffect(load, [])

  const dirty = useMemo(() => {
    if (!settings || !form) return false
    const baseline = formFromSettings(settings)
    return (
      baseline.aiEnabled !== form.aiEnabled ||
      baseline.lowRiskAutomationEnabled !== form.lowRiskAutomationEnabled ||
      baseline.dailyCapInput !== form.dailyCapInput ||
      baseline.monthlyCapInput !== form.monthlyCapInput ||
      baseline.thresholdSelect !== form.thresholdSelect ||
      baseline.confidenceInput !== form.confidenceInput
    )
  }, [settings, form])

  function buildPatch(current: FormState): AiSettingsPatch {
    return {
      ai_enabled: current.aiEnabled,
      ai_daily_cost_cap_usd: current.dailyCapInput.trim() === "" ? null : Number(current.dailyCapInput),
      ai_monthly_cost_cap_usd: current.monthlyCapInput.trim() === "" ? null : Number(current.monthlyCapInput),
      auto_ticket_threshold: (current.thresholdSelect || null) as AiSettings["auto_ticket_threshold"],
      auto_ticket_min_confidence: current.confidenceInput.trim() === "" ? null : Number(current.confidenceInput),
      low_risk_automation_enabled: current.lowRiskAutomationEnabled,
    }
  }

  async function save() {
    if (!form) return
    setSaving(true)
    try {
      const updated = await apiPatchAiSettings(buildPatch(form))
      setSettings(updated)
      setForm(formFromSettings(updated))
      toast.show("Automation and AI settings saved.", { tone: "success" })
    } catch (err) {
      toast.show(err instanceof ApiError ? err.message : "Could not save automation settings.", { tone: "danger" })
    } finally {
      setSaving(false)
      setConfirmEnableOpen(false)
    }
  }

  function handleSaveClick() {
    if (!settings || !form) return
    if (!settings.ai_enabled && form.aiEnabled) {
      setConfirmEnableOpen(true)
      return
    }
    void save()
  }

  return (
    <div className="flex min-h-screen bg-canvas text-white">
      <Sidebar />
      <main className="min-w-0 flex-1">
        <Topbar />
        <div className="space-y-6 p-6 lg:p-8">
          <div>
            <h1 className="text-2xl font-semibold text-fg-primary">Automation and AI</h1>
            <p className="mt-1 text-sm text-fg-muted">
              AI analysis, auto-ticketing, cost caps, and low-risk automation for this organization.
            </p>
          </div>

          {loading && <Skeleton count={4} className="h-20 w-full rounded-card" />}

          {!loading && loadError && (
            <EmptyState title="Couldn't load automation settings" description={loadError} action={{ label: "Retry", onClick: load }} />
          )}

          {!loading && !loadError && settings && form && (
            <div className="max-w-2xl space-y-6">
              {!settings.platform_module_enabled && (
                <div className="flex items-start gap-3 rounded-card border border-line bg-surface p-4">
                  <AlertTriangle size={18} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
                  <p className="text-sm text-fg-muted">
                    The platform administrator has not enabled the AI module for this organization yet. AI analysis
                    cannot be turned on until that happens; the settings below can still be configured ahead of time.
                  </p>
                </div>
              )}

              <section className="rounded-card border border-line bg-surface p-5">
                <div className="flex items-center gap-2">
                  <Bot size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">AI analysis</h2>
                </div>
                <div className="mt-4 flex items-center justify-between gap-4">
                  <div>
                    <p className="text-sm text-fg-primary">Enable AI analysis</p>
                    <p className="mt-0.5 text-xs text-fg-muted">
                      Lets the AI triage and incident agents run after alerts are created.
                    </p>
                  </div>
                  <SegmentedControl
                    ariaLabel="AI analysis enabled"
                    value={form.aiEnabled ? "on" : "off"}
                    onChange={(value) => setForm({ ...form, aiEnabled: value === "on" })}
                    options={[
                      { value: "on", label: "On" },
                      { value: "off", label: "Off" },
                    ]}
                  />
                </div>

                <div className="mt-4 grid grid-cols-2 gap-4 border-t border-line pt-4">
                  <label className="block">
                    <span className="mb-1 block text-xs font-medium text-fg-muted">Daily cost cap (USD)</span>
                    <input
                      type="number"
                      min={0}
                      step="0.01"
                      value={form.dailyCapInput}
                      onChange={(e) => setForm({ ...form, dailyCapInput: e.target.value })}
                      placeholder={`Platform default: $${settings.platform_defaults.daily_cost_cap_usd}`}
                      className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                    />
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-xs font-medium text-fg-muted">Monthly cost cap (USD)</span>
                    <input
                      type="number"
                      min={0}
                      step="0.01"
                      value={form.monthlyCapInput}
                      onChange={(e) => setForm({ ...form, monthlyCapInput: e.target.value })}
                      placeholder={`Platform default: $${settings.platform_defaults.monthly_cost_cap_usd}`}
                      className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                    />
                  </label>
                </div>
                <p className="mt-2 text-xs text-fg-muted">Leave a cap blank to use the platform default.</p>

                <div className="mt-4 grid grid-cols-2 gap-4 border-t border-line pt-4 text-sm">
                  <div>
                    <p className="text-fg-muted">Spent today</p>
                    <p className="mt-0.5 font-medium text-fg-primary">
                      ${settings.spent_today_usd.toFixed(2)}{" "}
                      <span className="text-fg-muted">/ ${settings.daily_cost_cap_usd}</span>
                    </p>
                  </div>
                  <div>
                    <p className="text-fg-muted">Spent this month</p>
                    <p className="mt-0.5 font-medium text-fg-primary">
                      ${settings.spent_this_month_usd.toFixed(2)}{" "}
                      <span className="text-fg-muted">/ ${settings.monthly_cost_cap_usd}</span>
                    </p>
                  </div>
                </div>
              </section>

              <section className="rounded-card border border-line bg-surface p-5">
                <div className="flex items-center justify-between gap-4">
                  <div>
                    <p className="text-sm font-medium text-fg-primary">Low-risk automation</p>
                    <p className="mt-1 text-xs text-fg-muted">
                      When off (the default), every AI-suggested action -- even a low-risk one like adding a comment
                      or tag -- waits for a manager's approval. <strong className="text-fg-secondary">Fails
                      closed:</strong> if this is ever unclear or the policy check itself fails, the action is held
                      for approval rather than run automatically.
                    </p>
                  </div>
                  <SegmentedControl
                    ariaLabel="Low-risk automation enabled"
                    value={form.lowRiskAutomationEnabled ? "on" : "off"}
                    onChange={(value) => setForm({ ...form, lowRiskAutomationEnabled: value === "on" })}
                    options={[
                      { value: "on", label: "On" },
                      { value: "off", label: "Off" },
                    ]}
                  />
                </div>
              </section>

              <section className="rounded-card border border-line bg-surface p-5">
                <div className="flex items-center gap-2">
                  <Ticket size={16} className="text-brand-400" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-fg-primary">Auto-ticket gate</h2>
                </div>
                <p className="mt-1 text-xs text-fg-muted">
                  Automatically create a ticket when an alert reaches this severity and (if set) this AI confidence.
                  Either side left off disables auto-ticketing entirely.
                </p>
                <div className="mt-4 grid grid-cols-2 gap-4">
                  <label className="block">
                    <span className="mb-1 block text-xs font-medium text-fg-muted">Severity threshold</span>
                    <select
                      value={form.thresholdSelect}
                      onChange={(e) => setForm({ ...form, thresholdSelect: e.target.value })}
                      className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                    >
                      {SEVERITY_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block">
                    <span className="mb-1 block text-xs font-medium text-fg-muted">Minimum confidence (0-1)</span>
                    <input
                      type="number"
                      min={0}
                      max={1}
                      step="0.05"
                      value={form.confidenceInput}
                      onChange={(e) => setForm({ ...form, confidenceInput: e.target.value })}
                      placeholder="Not required"
                      className="w-full rounded-control border border-line bg-surface-sunken px-3 py-2 text-sm text-fg-primary outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                    />
                  </label>
                </div>
              </section>

              <div className="flex items-center justify-between gap-4">
                <p className="text-xs text-fg-muted">
                  {settings.last_changed ? (
                    <>
                      Last changed by{" "}
                      <span className="font-medium text-fg-secondary">{settings.last_changed.actor_name ?? "someone"}</span>{" "}
                      {settings.last_changed.changed_at && (
                        <>on {new Date(settings.last_changed.changed_at).toLocaleString()}</>
                      )}
                    </>
                  ) : (
                    "Never changed from the defaults."
                  )}
                </p>
                <div className="flex items-center gap-3">
                  {dirty && <Badge tone="brand">Unsaved changes</Badge>}
                  <Button variant="primary" disabled={!dirty} loading={saving} onClick={handleSaveClick}>
                    Save changes
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>
      </main>

      <ConfirmDialog
        open={confirmEnableOpen}
        onClose={() => setConfirmEnableOpen(false)}
        onConfirm={() => void save()}
        title="Turn on AI analysis?"
        impact="AI triage and incident agents will start running after new alerts, within the cost caps configured above. You can turn this off again at any time."
        confirmLabel="Turn on AI"
        danger={false}
      />
    </div>
  )
}

export default OwnerAutomation
