import React, { useEffect } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { apiClient } from "./api/client";
import { RuntimeEventStream } from "./api/events";
import { getRuntimeEnvironment } from "./api/tauriBridge";
import { LayoutShell } from "./components/LayoutShell";
import { ToastCenter } from "./components/ui";
import { ChatPage } from "./pages/ChatPage";
import { GraphPage } from "./pages/GraphPage";
import { ImportCenterPage } from "./pages/ImportCenterPage";
import { LintPage } from "./pages/LintPage";
import { OverviewPage } from "./pages/OverviewPage";
import { SettingsPage } from "./pages/SettingsPage";
import { StudioPage } from "./pages/StudioPage";
import { WikiPage } from "./pages/WikiPage";
import { useAppStore } from "./store/useAppStore";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      refetchOnWindowFocus: false,
    },
  },
});

const WorkbenchRoot: React.FC = () => {
  const {
    activeNav,
    activeKb,
    setActiveKb,
    setConnection,
    setRuntimeEnv,
    setSseState,
    setLastHeartbeatAt,
    applyRuntimeEvent,
    upsertTask,
    upsertSourceDiagnostics,
    syncSystemTheme,
    setThemeMode,
  } = useAppStore();

  // Sync system prefers-color-scheme changes & cross-window storage overrides
  useEffect(() => {
    if (typeof window === "undefined") return;
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    const onMediaChange = () => syncSystemTheme();
    const onStorage = (e: StorageEvent) => {
      if (e.key === "ultrakb-theme") {
        if (e.newValue === "light" || e.newValue === "dark") {
          setThemeMode(e.newValue);
        } else {
          setThemeMode("system");
        }
      }
    };

    mq?.addEventListener?.("change", onMediaChange);
    window.addEventListener("storage", onStorage);
    return () => {
      mq?.removeEventListener?.("change", onMediaChange);
      window.removeEventListener("storage", onStorage);
    };
  }, [setThemeMode, syncSystemTheme]);

  useEffect(() => {
    let active = true;

    void apiClient.ensureConnection().then((conn) => {
      if (active) setConnection(conn);
    });

    void getRuntimeEnvironment().then((env) => {
      if (active) setRuntimeEnv(env);
    });

    const stream = new RuntimeEventStream({
      client: apiClient,
      callbacks: {
        onEvent: (ev) => applyRuntimeEvent(ev),
        onStateChange: (state) => setSseState(state),
        onHeartbeat: (ts) => setLastHeartbeatAt(ts),
        onTaskReconciled: (task) => upsertTask(task),
        onSourceDiagnosticsReconciled: (diag) => upsertSourceDiagnostics(diag),
        getTrackedTaskIds: () => Object.keys(useAppStore.getState().tasksById),
        getTrackedSourceIds: () => Object.keys(useAppStore.getState().diagnosticsBySource),
        getActiveKb: () => useAppStore.getState().activeKb || undefined,
      },
    });
    stream.start();

    return () => {
      active = false;
      stream.stop();
    };
  }, [
    applyRuntimeEvent,
    setConnection,
    setLastHeartbeatAt,
    setRuntimeEnv,
    setSseState,
    upsertSourceDiagnostics,
    upsertTask,
  ]);

  const kbsQuery = useQuery({
    queryKey: ["kbs"],
    queryFn: () => apiClient.listKbs(),
    retry: false,
  });

  const kbs = kbsQuery.data?.knowledge_bases ?? [];

  useEffect(() => {
    if (!activeKb && kbs.length > 0) {
      setActiveKb(kbs[0].name);
    }
  }, [activeKb, kbs, setActiveKb]);

  const renderPage = () => {
    switch (activeNav) {
      case "overview":
        return <OverviewPage />;
      case "import":
        return <ImportCenterPage />;
      case "wiki":
        return <WikiPage />;
      case "chat":
        return <ChatPage />;
      case "graph":
        return <GraphPage />;
      case "lint":
        return <LintPage />;
      case "studio":
        return <StudioPage />;
      case "settings":
        return <SettingsPage />;
    }
  };

  return (
    <>
      <LayoutShell kbs={kbs} onRefreshKbs={() => void kbsQuery.refetch()}>
        {renderPage()}
      </LayoutShell>
      <ToastCenter />
    </>
  );
};

export const App: React.FC = () => (
  <QueryClientProvider client={queryClient}>
    <WorkbenchRoot />
  </QueryClientProvider>
);

export default App;
