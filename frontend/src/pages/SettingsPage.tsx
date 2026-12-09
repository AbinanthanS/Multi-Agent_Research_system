import { LogOut, Shield } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "../components/ui/button";
import { PageHeader } from "../components/ui/PageHeader";
import { useAuth } from "../context/AuthContext";
import { useWorkspace, WORKSPACES } from "../context/WorkspaceContext";
import { useHealth } from "../hooks/useResearch";

export function SettingsPage() {
  const health = useHealth();
  const { user, logout } = useAuth();
  const { workspaceId, setWorkspaceId } = useWorkspace();

  return (
    <div className="max-w-2xl space-y-6">
      <PageHeader
        title="Settings"
        description="Manage your authenticated Google OIDC session, workspace context, and ResearchOS backend status."
      />

      <section className="rounded-xl border border-line bg-elevated p-5">
        <h2 className="flex items-center gap-2 text-sm font-medium">
          <Shield size={15} className="text-accent" />
          Account & Authentication
        </h2>
        {user ? (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              {user.picture ? (
                <img src={user.picture} alt={user.name || user.email} className="h-10 w-10 rounded-full" />
              ) : null}
              <div>
                <p className="text-sm font-medium text-fg">{user.name || "Researcher"}</p>
                <p className="text-xs text-fg-muted">{user.email}</p>
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => void logout()} className="gap-2">
              <LogOut size={14} />
              Sign out
            </Button>
          </div>
        ) : (
          <div className="mt-3 flex items-center justify-between gap-4">
            <p className="text-sm text-fg-secondary">Not signed in via Google OIDC.</p>
            <Button asChild size="sm">
              <Link to="/login">Sign in with Google</Link>
            </Button>
          </div>
        )}
      </section>

      <section className="rounded-xl border border-line bg-elevated p-5">
        <h2 className="text-sm font-medium">Workspace</h2>
        <p className="mt-1 text-sm text-fg-secondary">
          Select the active research workspace context.
        </p>
        <select
          value={workspaceId}
          onChange={(e) => setWorkspaceId(e.target.value)}
          className="mt-3 h-10 w-full rounded-lg border border-line bg-app px-3 text-sm"
        >
          {WORKSPACES.map((ws) => (
            <option key={ws.id} value={ws.id}>
              {ws.name}
            </option>
          ))}
        </select>
      </section>

      <section className="rounded-xl border border-line bg-elevated p-5">
        <h2 className="text-sm font-medium">API connection</h2>
        <dl className="mt-3 space-y-2 font-mono text-xs text-fg-secondary">
          <div className="flex justify-between">
            <dt>Base URL</dt>
            <dd>/api/v1</dd>
          </div>
          <div className="flex justify-between">
            <dt>Health</dt>
            <dd>
              {health.isLoading
                ? "checking"
                : health.isError
                  ? "unreachable"
                  : health.data?.status ?? "unknown"}
            </dd>
          </div>
          <div className="flex justify-between">
            <dt>Service</dt>
            <dd>{health.data?.service ?? "—"}</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
