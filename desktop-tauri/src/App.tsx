import React, { Suspense, useEffect } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { apiClient } from "./api/client";
import { RuntimeEventStream, sameSidecarInstance } from "./api/events";
import {
  getRuntimeEnvironment,
  isTauriRuntime,
  listenSidecarReady,
} from "./api/tauriBridge";
import type { SidecarConnection } from "./api/types";
import { LayoutShell } from "./components/LayoutShell";
import { Button, SkeletonBlock, ToastCenter } from "./components/ui";
import { ChatPage } from "./pages/ChatPage";
import { useAppStore } from "./store/useAppStore";
import { useChatStore } from "./store/useChatStore";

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
    kbOpening,
    openKb,
    dismissKbOpening,
    setKbRepairOpen,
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

    const updateConnection = (conn: SidecarConnection) => {
      if (!active) return;
      const previous = useAppStore.getState().connection;
      const changedInstance = !previous || !sameSidecarInstance(conn, previous);
      if (
        changedInstance || previous.online !== conn.online || previous.version !== conn.version ||
        previous.statusMessage !== conn.statusMessage
      ) setConnection(conn);
      if (conn.online && (changedInstance || !previous.online)) {
        void queryClient.invalidateQueries();
      }
    };

    const stream = new RuntimeEventStream({
      client: apiClient,
      callbacks: {
        onEvent: (ev) => {
          applyRuntimeEvent(ev);
          if (ev.type === "chat.final" && typeof ev.payload?.submission_id === "string") {
            useChatStore.getState().settleQueuedSubmission(ev);
            void queryClient.invalidateQueries({ queryKey: ["chat-sessions"] });
          }
        },
        onStateChange: (state) => {
          setSseState(state);
          if (state === "connected") useChatStore.getState().refreshQueuedSessions();
        },
        onConnection: updateConnection,
        onHeartbeat: (ts) => setLastHeartbeatAt(ts),
        onTaskReconciled: (task) => upsertTask(task),
        onSourceDiagnosticsReconciled: (diag) => upsertSourceDiagnostics(diag),
        getTrackedTaskIds: () => Object.keys(useAppStore.getState().tasksById),
        getTrackedSourceIds: () => {
          const { activeKb, diagnosticsBySource } = useAppStore.getState();
          return Object.values(diagnosticsBySource)
            .filter((diagnostics) => diagnostics.kb === activeKb)
            .map((diagnostics) => diagnostics.source_id);
        },
        getActiveKb: () => useAppStore.getState().activeKb || undefined,
      },
    });

    const pollUntilReady = async (attemptsLeft: number) => {
      if (!active) return;
      if (pollTimer !== null) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
      try {
        const conn = await apiClient.ensureConnection(true);
        if (!active) return;
        updateConnection(conn);
        if (conn.version !== "initializing") stream.triggerReconnect(conn);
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
      void listenSidecarReady(() => {
        void pollUntilReady(160);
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
  const firstKb = kbs[0];

  useEffect(() => {
    if (!activeKb && !kbOpening && firstKb) {
      void openKb(firstKb.name, firstKb.path, firstKb.storage_identity);
    }
  }, [activeKb, firstKb, kbOpening, openKb]);

  const retryKbOpening = async () => {
    if (!kbOpening) return;
    let { identity } = kbOpening;
    if (identity === null) {
      const { data } = await kbsQuery.refetch();
      if (useAppStore.getState().kbOpening !== kbOpening) return;
      identity = data?.knowledge_bases.find(
        (item) => item.name === kbOpening.kb && item.path === kbOpening.path,
      )?.storage_identity ?? null;
    }
    await openKb(kbOpening.kb, kbOpening.path, identity);
  };

  const renderKbOpening = () => {
    if (!kbOpening) return null;
    return (
      <div className="flex h-full min-h-0 items-center justify-center p-6">
        <section className="ukb-frosted w-full max-w-md space-y-4 rounded-[22px] p-6">
          {kbOpening.status === "opening" ? (
            <p role="status" className="font-medium">
              正在打开知识库「{kbOpening.kb}」
            </p>
          ) : (
            <>
              <div role="alert" className="space-y-2">
                <h2 className="font-medium">无法打开知识库「{kbOpening.kb}」</h2>
                <p className="break-words text-sm text-[var(--text-muted)]">{kbOpening.message}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="primary" onClick={() => void retryKbOpening()}>
                  重试打开
                </Button>
                <Button onClick={() => setKbRepairOpen(true)}>存储诊断</Button>
                {activeKb && (
                  <Button variant="ghost" onClick={dismissKbOpening}>
                    返回当前知识库
                  </Button>
                )}
              </div>
            </>
          )}
        </section>
      </div>
    );
  };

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
        <div className={kbOpening ? "hidden" : "contents"} hidden={Boolean(kbOpening)}>
          {(!kbOpening || activeKb) && renderSpace()}
        </div>
        {renderKbOpening()}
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
