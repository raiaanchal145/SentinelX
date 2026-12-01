import { Navigate, Route, Routes } from "react-router-dom"

import Login from "./pages/Login"
import VerifyEmail from "./pages/VerifyEmail"
import ForgotPassword from "./pages/ForgotPassword"
import ResetPassword from "./pages/ResetPassword"
import AcceptInvite from "./pages/AcceptInvite"
import OrganizationSuspended from "./pages/OrganizationSuspended"
import NoAccess from "./pages/NoAccess"

import DeviceConsentPage from "./pages/DeviceConsentPage"
import DevicesPage from "./features/devices/pages/DevicesPage"
import DeviceDetailPage from "./features/devices/pages/DeviceDetailPage"
import OwnerDevices from "./features/owner/pages/OwnerDevices"
import OwnerDeviceDetail from "./features/owner/pages/OwnerDeviceDetail"

import AdminDashboard from "./pages/AdminDashboard"
import OrganizationDashboard from "./pages/OrganizationDashboard"

import SocOversightAdmin from "./features/admin/pages/SocOversight"
import ItOversightAdmin from "./features/admin/pages/ItOversight"
import AdminAssets from "./features/admin/pages/AdminAssets"
import AdminSecurityOverview from "./features/admin/pages/AdminSecurityOverview"
import AdminEvents from "./features/admin/pages/AdminEvents"
import Organizations from "./features/admin/pages/Organizations"
import OrganizationDetail from "./features/admin/pages/OrganizationDetail"
import SocTeam from "./features/admin/pages/SocTeam"
import SocQueue from "./features/admin/pages/SocQueue"
import OwnerDashboard from "./features/owner/pages/OwnerDashboard"
import OwnerMembers from "./features/owner/pages/OwnerMembers"
import OwnerTeams from "./features/owner/pages/OwnerTeams"
import OwnerAccess from "./features/owner/pages/OwnerAccess"
import OwnerAssets from "./features/owner/pages/OwnerAssets"
import OwnerEventSources from "./features/owner/pages/OwnerEventSources"
import OwnerSettings from "./features/owner/pages/OwnerSettings"
import OwnerIncidents from "./features/owner/pages/OwnerIncidents"
import OwnerIncidentDetail from "./features/owner/pages/OwnerIncidentDetail"
import OwnerSecurityActivity from "./features/owner/pages/OwnerSecurityActivity"
import OwnerAutomation from "./features/owner/pages/OwnerAutomation"
import OwnerDetectionRules from "./features/owner/pages/OwnerDetectionRules"
import OwnerAssignmentRules from "./features/owner/pages/OwnerAssignmentRules"
import OwnerSlaPolicies from "./features/owner/pages/OwnerSlaPolicies"

import UserLayout from "./layouts/UserLayout"
import NotificationsPage from "./features/notifications/pages/NotificationsPage"
import NotificationPreferencesPage from "./features/notifications/pages/NotificationPreferencesPage"
import ModuleGuard from "./components/ModuleGuard"
import CommandPalette from "./components/CommandPalette"
import ProfilePage from "./pages/ProfilePage"

import SocOverview from "./features/soc/pages/SocOverview"
import SocAlerts from "./features/soc/pages/SocAlerts"
import SecurityActivity from "./features/soc/pages/SecurityActivity"
import SocIncidents from "./features/soc/pages/SocIncidents"
import IncidentDetail from "./features/soc/pages/IncidentDetail"
// IncidentDetail takes a `platform` prop for the /admin/soc-queue route
// (back-link target), rendered inline below.
import SocEvents from "./features/soc/pages/SocEvents"
import SocAssets from "./features/soc/pages/SocAssets"
import SocReports from "./features/soc/pages/SocReports"

import ItMyTasks from "./features/it/pages/ItMyTasks"
import ItTickets from "./features/it/pages/ItTickets"
import TicketDetail from "./features/it/pages/TicketDetail"
import ItAssets from "./features/it/pages/ItAssets"
import ItRunbooks from "./features/it/pages/ItRunbooks"

import ManagerOverview from "./features/manager/pages/ManagerOverview"
import ManagerApprovals from "./features/manager/pages/ManagerApprovals"
import ManagerIncidents from "./features/manager/pages/ManagerIncidents"
import ManagerReports from "./features/manager/pages/ManagerReports"
import ManagerAssets from "./features/manager/pages/ManagerAssets"
import ManagerEventSources from "./features/manager/pages/ManagerEventSources"
import ManagerAudit from "./features/manager/pages/ManagerAudit"
import ManagerDetectionRules from "./features/manager/pages/ManagerDetectionRules"
import ManagerAssignmentRules from "./features/manager/pages/ManagerAssignmentRules"
import ManagerSlaPolicies from "./features/manager/pages/ManagerSlaPolicies"

import AuditorOverview from "./features/auditor/pages/AuditorOverview"
import AuditorAuditLogs from "./features/auditor/pages/AuditorAuditLogs"
import AuditorIncidents from "./features/auditor/pages/AuditorIncidents"
import AuditorAssets from "./features/auditor/pages/AuditorAssets"
import AuditorReports from "./features/auditor/pages/AuditorReports"

import { getSession, homePathFor } from "./lib/auth"

function ProtectedRoute({
  children,
  allowedRoles,
}: {
  children: React.ReactNode
  allowedRoles?: string[]
}) {
  const { loggedIn, role } = getSession()

  if (!loggedIn) {
    return (
      <Navigate
        to="/login"
        replace
      />
    )
  }

  /*
    ROLE RESTRICTIONS

    A logged-in user hitting a route that isn't theirs -- including
    super_admin hitting a /soc, /it, /manager or /auditor route -- is
    sent to THEIR OWN home instead of being bounced to /login (which
    they're already past) or, worse, rendered inside a layout with no
    matching nav for their role. homePathFor() is the single source of
    truth for what "home" means for every role, shared with Login's
    post-auth redirect.

    super_admin no longer gets a blanket bypass here: /admin and
    /organization-dashboard already list it in allowedRoles below, so
    this only changes behavior for the new user-side routes, which were
    never meant to be reachable by an admin account.
  */

  if (allowedRoles && !allowedRoles.includes(role ?? "")) {
    return (
      <Navigate
        to={homePathFor(role)}
        replace
      />
    )
  }

  return children
}

/** Logged-in users get sent home; anyone else lands on the login page. */
function CatchAllRoute() {
  const { loggedIn, role } = getSession()

  return (
    <Navigate
      to={loggedIn ? homePathFor(role) : "/login"}
      replace
    />
  )
}

/**
 * Universal profile & settings route.
 * - Admin/sidebar roles (super_admin, platform_soc_analyst, organization_admin)
 *   render ProfilePage directly (which integrates Sidebar + Topbar).
 * - UserLayout roles (soc_analyst, it_developer, security_manager, auditor)
 *   render ProfilePage wrapped inside UserLayout.
 */
function ProfileRoute() {
  const { role } = getSession()
  const isSidebarLayout =
    role === "super_admin" ||
    role === "platform_soc_analyst" ||
    role === "organization_admin"

  if (isSidebarLayout) {
    return <ProfilePage />
  }

  return (
    <UserLayout>
      <ProfilePage />
    </UserLayout>
  )
}

function App() {
  return (
    <>
      <CommandPalette />
      <Routes>

      {/* DEFAULT */}

      <Route
        path="/"
        element={
          <Navigate
            to="/login"
            replace
          />
        }
      />

      {/* AUTHENTICATION */}

      <Route
        path="/login"
        element={<Login />}
      />

      <Route
        path="/verify-email"
        element={<VerifyEmail />}
      />

      <Route
        path="/forgot-password"
        element={<ForgotPassword />}
      />

      <Route
        path="/reset-password"
        element={<ResetPassword />}
      />

      <Route
        path="/accept-invite"
        element={<AcceptInvite />}
      />

      {/* ORGANIZATION STATUS SCREENS -- reachable with or without an
          active session (Login redirects here on
          organization_suspended/organization_archived; a later guard on
          protected routes will also redirect here if an
          already-logged-in session's organization changes status). */}

      <Route
        path="/organization-suspended"
        element={<OrganizationSuspended />}
      />

      <Route
        path="/no-access"
        element={<NoAccess />}
      />

      {/* ENDPOINT DEVICE CONSENT SCREEN -- public / token-based (P20) */}
      <Route
        path="/consent/enroll"
        element={<DeviceConsentPage />}
      />

      {/* PLATFORM ADMIN: ORGANIZATIONS (Prompt B section A -- super_admin's
          new home; see homePathFor() in lib/auth.ts) */}

      <Route
        path="/admin/organizations"
        element={
          <ProtectedRoute allowedRoles={["super_admin"]}>
            <Organizations />
          </ProtectedRoute>
        }
      />

      <Route
        path="/admin/organizations/:id"
        element={
          <ProtectedRoute allowedRoles={["super_admin"]}>
            <OrganizationDetail />
          </ProtectedRoute>
        }
      />

      <Route
        path="/admin/soc-team"
        element={
          <ProtectedRoute allowedRoles={["super_admin"]}>
            <SocTeam />
          </ProtectedRoute>
        }
      />

      <Route
        path="/admin/soc-queue"
        element={
          <ProtectedRoute allowedRoles={["platform_soc_analyst"]}>
            <SocQueue />
          </ProtectedRoute>
        }
      />

      {/* The platform SOC analyst's incident detail (backlink returns to
          the queue's Incidents tab). The page itself guards on module and
          renders from allowed_next_states, so it doubles as the analyst's
          working view. */}
      <Route
        path="/admin/soc-queue/incidents/:id"
        element={
          <ProtectedRoute allowedRoles={["platform_soc_analyst"]}>
            <IncidentDetail platform />
          </ProtectedRoute>
        }
      />

      {/* ORGANIZATION OWNER (Prompt B section B -- organization_admin's new
          home; see homePathFor() in lib/auth.ts). Distinct from the
          legacy /organization-dashboard route below, kept as-is. */}

      <Route
        path="/organization"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerDashboard />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/members"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerMembers />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/teams"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerTeams />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/access"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerAccess />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/assets"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerAssets />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/devices"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerDevices />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/devices/:id"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerDeviceDetail />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/event-sources"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerEventSources />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/settings"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerSettings />
          </ProtectedRoute>
        }
      />

      {/* READ-ONLY SECURITY ACTIVITY (managed-mode oversight): the owner
          sees their organization's alert counts and details but never
          action buttons -- the platform SOC team works a managed
          organization's queue. */}
      <Route
        path="/organization/security-activity"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerSecurityActivity />
          </ProtectedRoute>
        }
      />

      {/* READ-ONLY INCIDENT OVERSIGHT (owner): same shared component set,
          no write controls -- the backend refuses owner writes. */}
      <Route
        path="/organization/incidents"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerIncidents />
          </ProtectedRoute>
        }
      />

      <Route
        path="/organization/incidents/:id"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerIncidentDetail />
          </ProtectedRoute>
        }
      />

      {/* S5 (P24): automation/AI settings, detection rules, assignment
          rules, and the read-only SLA policies table -- all owner-only
          routes; DetectionRulesPage/AssignmentRulesPage are shared with
          the security_manager's own routes below. */}
      <Route
        path="/organization/automation"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerAutomation />
          </ProtectedRoute>
        }
      />
      <Route
        path="/organization/detection-rules"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerDetectionRules />
          </ProtectedRoute>
        }
      />
      <Route
        path="/organization/assignment-rules"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerAssignmentRules />
          </ProtectedRoute>
        }
      />
      <Route
        path="/organization/sla-policies"
        element={
          <ProtectedRoute allowedRoles={["organization_admin"]}>
            <OwnerSlaPolicies />
          </ProtectedRoute>
        }
      />

      {/* SUPER ADMIN DASHBOARD (admin side -- unchanged) */}

      <Route
        path="/admin"
        element={
          <ProtectedRoute
            allowedRoles={[
              "super_admin",
            ]}
          >
            <AdminDashboard />
          </ProtectedRoute>
        }
      />

      {/* ORGANIZATION DASHBOARD (admin side -- unchanged) */}

      <Route
        path="/organization-dashboard"
        element={
          <ProtectedRoute
            allowedRoles={[
              "super_admin",
              // Login already sends organization_admin here; without this,
              // removing the super_admin bypass above would leave them
              // stuck in a redirect loop back to this same route.
              "organization_admin",
            ]}
          >
            <OrganizationDashboard />
          </ProtectedRoute>
        }
      />

      {/* SOC / IT OVERSIGHT (admin side, P22 -- aggregates/workload/coverage/SLA
          rollups for super_admin and organization_admin; distinct from the
          analyst/IT-developer dashboards at /soc and /it) */}

      <Route
        path="/admin/soc-oversight"
        element={
          <ProtectedRoute allowedRoles={["super_admin", "organization_admin"]}>
            <SocOversightAdmin />
          </ProtectedRoute>
        }
      />

      <Route
        path="/admin/it-oversight"
        element={
          <ProtectedRoute allowedRoles={["super_admin", "organization_admin"]}>
            <ItOversightAdmin />
          </ProtectedRoute>
        }
      />

      <Route
        path="/admin/assets"
        element={
          <ProtectedRoute allowedRoles={["super_admin"]}>
            <AdminAssets />
          </ProtectedRoute>
        }
      />

      <Route
        path="/admin/security-overview"
        element={
          <ProtectedRoute allowedRoles={["super_admin"]}>
            <AdminSecurityOverview />
          </ProtectedRoute>
        }
      />

      <Route
        path="/admin/events"
        element={
          <ProtectedRoute allowedRoles={["super_admin"]}>
            <AdminEvents />
          </ProtectedRoute>
        }
      />

      {/* NOTIFICATIONS -- every UserLayout role's bell lands here (P16).
          One shared shell group: the page is role-agnostic, the layout
          adapts its nav to whoever is signed in. */}
      <Route
        element={
          <ProtectedRoute allowedRoles={["soc_analyst", "it_developer", "security_manager", "auditor"]}>
            <UserLayout />
          </ProtectedRoute>
        }
      >
        <Route path="/notifications" element={<NotificationsPage />} />
        <Route path="/notifications/preferences" element={<NotificationPreferencesPage />} />
        <Route path="/devices" element={<ModuleGuard module="device_agents"><DevicesPage /></ModuleGuard>} />
        <Route path="/devices/:id" element={<ModuleGuard module="device_agents"><DeviceDetailPage /></ModuleGuard>} />
      </Route>

      {/* PROFILE & SETTINGS -- universal route for every authenticated role */}
      <Route
        path="/profile"
        element={
          <ProtectedRoute>
            <ProfileRoute />
          </ProtectedRoute>
        }
      />
      <Route path="/settings" element={<Navigate to="/profile" replace />} />
      <Route path="/admin/settings" element={<Navigate to="/profile" replace />} />

      {/* SOC ANALYST -- top navigation shell */}

      <Route
        element={
          <ProtectedRoute allowedRoles={["soc_analyst"]}>
            <UserLayout />
          </ProtectedRoute>
        }
      >
        <Route path="/soc" element={<SocOverview />} />
        <Route path="/soc/alerts" element={<ModuleGuard module="soc"><SocAlerts /></ModuleGuard>} />
        <Route path="/soc/incidents" element={<ModuleGuard module="incidents"><SocIncidents /></ModuleGuard>} />
        <Route path="/soc/incidents/:id" element={<ModuleGuard module="incidents"><IncidentDetail /></ModuleGuard>} />
        {/* Manager/owner read-only detail reuses the same page: the API's
            allowed_next_states renders no write buttons for them. */}
        <Route path="/manager/incidents/:id" element={<ModuleGuard module="incidents"><IncidentDetail /></ModuleGuard>} />
        <Route path="/soc/events" element={<ModuleGuard module="soc"><SocEvents /></ModuleGuard>} />
        <Route path="/soc/assets" element={<ModuleGuard module="assets"><SocAssets /></ModuleGuard>} />
        <Route path="/soc/reports" element={<ModuleGuard module="reports"><SocReports /></ModuleGuard>} />
      </Route>

      {/* IT / DEVELOPER -- top navigation shell */}

      <Route
        element={
          <ProtectedRoute allowedRoles={["it_developer"]}>
            <UserLayout />
          </ProtectedRoute>
        }
      >
        <Route path="/it" element={<ItMyTasks />} />
        <Route path="/it/tickets" element={<ModuleGuard module="it_tickets"><ItTickets /></ModuleGuard>} />
        <Route path="/it/tickets/:id" element={<ModuleGuard module="it_tickets"><TicketDetail /></ModuleGuard>} />
        <Route path="/it/assets" element={<ModuleGuard module="assets"><ItAssets /></ModuleGuard>} />
        <Route path="/it/runbooks" element={<ModuleGuard module="it_tickets"><ItRunbooks /></ModuleGuard>} />
      </Route>

      {/* SECURITY MANAGER -- top navigation shell */}

      <Route
        element={
          <ProtectedRoute allowedRoles={["security_manager"]}>
            <UserLayout />
          </ProtectedRoute>
        }
      >
        <Route path="/manager" element={<ManagerOverview />} />
        <Route path="/manager/incidents" element={<ModuleGuard module="incidents"><ManagerIncidents /></ModuleGuard>} />
        <Route path="/manager/approvals" element={<ModuleGuard module="approvals"><ManagerApprovals /></ModuleGuard>} />
        <Route path="/manager/reports" element={<ModuleGuard module="reports"><ManagerReports /></ModuleGuard>} />
        <Route path="/manager/assets" element={<ModuleGuard module="assets"><ManagerAssets /></ModuleGuard>} />
        <Route path="/manager/event-sources" element={<ManagerEventSources />} />
        {/* Managed-mode oversight for the security_manager -- read-only,
            same shared page as the owner's (soc_mode decides the note). */}
        <Route path="/manager/security-activity" element={<SecurityActivity />} />
        <Route path="/manager/audit" element={<ModuleGuard module="audit_logs"><ManagerAudit /></ModuleGuard>} />
        {/* S5 (P24): no ModuleGuard -- same pattern as event-sources
            above, these are role-gated by the backend, not module-gated. */}
        <Route path="/manager/detection-rules" element={<ManagerDetectionRules />} />
        <Route path="/manager/assignment-rules" element={<ManagerAssignmentRules />} />
        <Route path="/manager/sla-policies" element={<ManagerSlaPolicies />} />
      </Route>

      {/* AUDITOR -- top navigation shell */}

      <Route
        element={
          <ProtectedRoute allowedRoles={["auditor"]}>
            <UserLayout />
          </ProtectedRoute>
        }
      >
        <Route path="/auditor" element={<AuditorOverview />} />
        <Route path="/auditor/audit-logs" element={<ModuleGuard module="audit_logs"><AuditorAuditLogs /></ModuleGuard>} />
        <Route path="/auditor/incidents" element={<ModuleGuard module="incidents"><AuditorIncidents /></ModuleGuard>} />
        <Route path="/auditor/incidents/:id" element={<ModuleGuard module="incidents"><IncidentDetail /></ModuleGuard>} />
        <Route path="/auditor/assets" element={<ModuleGuard module="assets"><AuditorAssets /></ModuleGuard>} />
        <Route path="/auditor/reports" element={<ModuleGuard module="reports"><AuditorReports /></ModuleGuard>} />
      </Route>

      {/* LEGACY URL REDIRECTS */}

      <Route
        path="/soc-dashboard"
        element={
          <Navigate
            to="/soc"
            replace
          />
        }
      />

      <Route
        path="/it-dashboard"
        element={
          <Navigate
            to="/it"
            replace
          />
        }
      />

      {/* UNKNOWN ROUTES */}

      <Route
        path="*"
        element={<CatchAllRoute />}
      />

    </Routes>
    </>
  )
}

export default App
