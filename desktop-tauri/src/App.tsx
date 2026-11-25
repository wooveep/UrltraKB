import React, { Suspense, useEffect } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { apiClient } from "./api/client";
import { RuntimeEventStream } from "./api/events";
import {
  getRuntimeEnvironment,
  isTauriRuntime,
  listenSidecarReady,
} from "./api/tauriBridge";
import type { SidecarConnection } from "./api/types";
import { LayoutShell } from "./components/LayoutShell";
import { SkeletonBlock, ToastCenter } from "./components/ui";
import { ChatPage } from "./pages/ChatPage";
import { useAppStore } from "./store/useAppStore";

const LibraryWorkspacePage = React.lazy(() =>
  import("./pages/LibraryWorkspacePage").then((m) => ({ default: m.LibraryWorkspacePage })),
);
const SettingsPage = React.lazy(() =>
  import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage })),
);
const StudioPage = React.lazy(() =>
  import("./pages/StudioPage").then((m) => ({ default: m.StudioPage })),
);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      refetchOnWindowFocus: false,
    },
  },
});

const SpaceLoadingFallback: React.FC = () => (
  <div
    aria-label="正在加载工作区"
    className="flex h-full w-full items-start justify-center overflow-y-auto px-6 py-10"
  >
    <div className="ukb-frosted w-full max-w-4xl space-y-5 rounded-[22px] p-6">
      <div className="h-6 w-48 rounded-lg bg-[var(--bg-elevated)] ukb-motion-pulse" />
      <SkeletonBlock lines={5} />
    </div>
  </div>
);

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

  useEffect(() => {
    if (typeof window === "undefined") return;
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    const onMediaChange = () => syncSystemTheme();
    const onStorage = (e: StorageEvent) => {
      if (e.key === "ultrakb-theme") {
        if (e.newValue === "light" || e.newValue === "dark" || e.newValue === "system") {
          setThemeMode(e.newValue);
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
    let pollTimer: ReturnType<typeof setTimeout> | null = null;
    let unlistenReady: (() => void) | null = null;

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

    const handleReadyConnection = (conn: SidecarConnection) => {
      if (!active) return;
      apiClient.setConnection(conn);
      setConnection(conn);
      if (conn.online) {
        if (pollTimer !== null) {
          clearTimeout(pollTimer);
          pollTimer = null;
        }
        stream.triggerReconnect();
        void queryClient.invalidateQueries({ queryKey: ["kbs"] });
        void queryClient.invalidateQueries({ queryKey: ["global-config"] });
      }
    };

    const pollUntilReady = async (attemptsLeft: number) => {
      if (!active) return;
      try {
        const conn = await apiClient.ensureConnection(true);
        if (!active) return;
        handleReadyConnection(conn);
        if (!conn.online && conn.version === "initializing" && attemptsLeft > 0) {
          pollTimer = setTimeout(() => {
            void pollUntilReady(attemptsLeft - 1);
          }, 120);
        }
      } catch {
        // Keep UI responsive; user can manually retry via Sidecar dot
      }
    };

    void pollUntilReady(160);

    if (isTauriRuntime()) {
      void listenSidecarReady((conn) => {
        handleReadyConnection(conn);
      }).then((fn) => {
        if (!active) fn();
        else unlistenReady = fn;
      });
    }

    void getRuntimeEnvironment().then((env) => {
      if (active) setRuntimeEnv(env);
    });

    stream.start();

    return () => {
      active = false;
      if (pollTimer !== null) clearTimeout(pollTimer);
      unlistenReady?.();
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

  const renderSpace = () => {
    switch (activeNav) {
      case "chat":
      case "overview":
        return <ChatPage />;
      case "import":
      case "wiki":
      case "graph":
      case "lint":
        return (
          <Suspense fallback={<SpaceLoadingFallback />}>
            <LibraryWorkspacePage />
          </Suspense>
        );
      case "studio":
        return (
          <Suspense fallback={<SpaceLoadingFallback />}>
            <StudioPage />
          </Suspense>
        );
      case "settings":
        return (
          <Suspense fallback={<SpaceLoadingFallback />}>
            <SettingsPage />
          </Suspense>
        );
    }
  };

  return (
    <>
      <LayoutShell
        kbs={kbs}
        kbRoot={kbsQuery.data?.root}
        onRefreshKbs={() => void kbsQuery.refetch()}
      >
        {renderSpace()}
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
