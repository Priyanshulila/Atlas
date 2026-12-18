import { useEffect, useState } from "react";
import type { ReactElement } from "react";

import { AuthProvider, useAuth } from "./auth";
import AuditPage from "./pages/Audit";
import AuthPage from "./pages/AuthPage";
import CloudPage from "./pages/Cloud";
import ContainersPage from "./pages/Containers";
import MonitoringPage from "./pages/Monitoring";
import OverviewPage from "./pages/Overview";
import ProjectDetailPage from "./pages/ProjectDetail";
import ProjectsPage from "./pages/Projects";
import UsersPage from "./pages/Users";
import { Button } from "./ui";

type Page = {
  id: string;
  label: string;
  adminOnly?: boolean;
  element: (param?: string) => ReactElement;
};

// Only sections that really work are listed. New phases add entries here.
const PAGES: Page[] = [
  { id: "overview", label: "Overview", element: () => <OverviewPage /> },
  {
    id: "projects",
    label: "Projects",
    // #/projects shows the list, #/projects/<id> one project
    element: (param) =>
      param ? <ProjectDetailPage key={param} projectId={param} /> : <ProjectsPage />,
  },
  { id: "monitoring", label: "Monitoring", element: () => <MonitoringPage /> },
  { id: "cloud", label: "Cloud", element: () => <CloudPage /> },
  { id: "containers", label: "Containers", adminOnly: true, element: () => <ContainersPage /> },
  { id: "audit", label: "Audit log", adminOnly: true, element: () => <AuditPage /> },
  { id: "users", label: "Users", adminOnly: true, element: () => <UsersPage /> },
];

function currentRoute(): { id: string; param?: string } {
  const [id, param] = window.location.hash.replace(/^#\/?/, "").split("/");
  return { id: id || "overview", param: param || undefined };
}

function Shell() {
  const { user, logout } = useAuth();
  const [route, setRoute] = useState(currentRoute);

  useEffect(() => {
    const onChange = () => setRoute(currentRoute());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);

  const visible = PAGES.filter((p) => !p.adminOnly || user?.role === "admin");
  const page = visible.find((p) => p.id === route.id) ?? visible[0];
  const param = page.id === route.id ? route.param : undefined;

  return (
    <div className="min-h-screen md:flex">
      <aside className="border-b border-slate-800 bg-slate-900 md:w-56 md:border-r md:border-b-0">
        <div className="flex items-center justify-between px-4 py-3 md:block md:py-6">
          <span className="text-lg font-semibold tracking-tight">ATLAS</span>
        </div>
        <nav aria-label="Main" className="flex gap-1 px-2 pb-2 md:block md:space-y-1 md:pb-0">
          {visible.map((p) => (
            <a
              key={p.id}
              href={`#/${p.id}`}
              aria-current={p.id === page.id ? "page" : undefined}
              className={`block rounded-md px-3 py-2 text-sm ${
                p.id === page.id
                  ? "bg-slate-800 text-white"
                  : "text-slate-400 hover:bg-slate-800 hover:text-white"
              }`}
            >
              {p.label}
            </a>
          ))}
        </nav>
        <div className="hidden border-t border-slate-800 p-4 text-sm md:mt-8 md:block">
          <p className="truncate">{user?.full_name}</p>
          <p className="mb-3 truncate text-xs text-slate-500">{user?.email}</p>
          <Button onClick={logout}>Sign out</Button>
        </div>
      </aside>
      <main className="flex-1 px-6 py-8 md:px-10">
        <div className="mx-auto max-w-4xl">{page.element(param)}</div>
        <div className="mt-10 md:hidden">
          <Button onClick={logout}>Sign out</Button>
        </div>
        <footer className="mt-12 text-sm">
          <a href="/docs" className="text-sky-400 hover:underline">
            API documentation
          </a>
        </footer>
      </main>
    </div>
  );
}

function Gate() {
  const { user, loading } = useAuth();
  if (loading) return <p className="p-8 text-sm text-slate-400">Loading…</p>;
  return user ? <Shell /> : <AuthPage />;
}

export default function App() {
  return (
    <AuthProvider>
      <Gate />
    </AuthProvider>
  );
}
