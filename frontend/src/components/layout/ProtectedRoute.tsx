import { Navigate, Outlet } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";

export function ProtectedRoute() {
  const { user, isLoading } = useAuth();

  if (isLoading) {
    return (
      <div className="min-h-screen bg-slate-950 flex items-center justify-center">
        <div className="flex flex-col items-center gap-3">
          <div className="w-8 h-8 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" />
          <p className="text-sm text-slate-400">Verifying session...</p>
        </div>
      </div>
    );
  }

  // If in development mode without configured Google OAuth, allow guest access for workflow tests
  // or redirect to /login
  if (!user && import.meta.env.VITE_REQUIRE_AUTH === "true") {
    return <Navigate to="/login" replace />;
  }

  return <Outlet />;
}
