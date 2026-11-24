import { create } from "zustand";
import type { StreamConnectionState } from "../api/events";
import type {
  DiagnosticItem,
  EventUsage,
  NavSection,
  RuntimeEnvironmentInfo,
  RuntimeEvent,
  RuntimeTaskDetail,
  SidecarConnection,
  SourceDiagnosticsResponse,
} from "../api/types";

interface TaskStatusCapsule {
  running: number;
  autoRepaired: number;
  softWarnings: number;
  deferredPages: number;
  failed: number;
}

interface AppState {
  theme: "dark" | "light";
  activeNav: NavSection;
  activeKb: string;
  selectedWikiPath: string | null;
  connection: SidecarConnection | null;
  runtimeEnv: RuntimeEnvironmentInfo | null;
  sseState: StreamConnectionState;
  lastHeartbeatAt: number | null;
  activeTaskId: string | null;
  tasksById: Record<string, RuntimeTaskDetail>;
  diagnosticsBySource: Record<string, SourceDiagnosticsResponse>;
  recentEvents: RuntimeEvent[];
  liveUsage: EventUsage;

  setTheme: (theme: "dark" | "light") => void;
  toggleTheme: () => void;
  setActiveNav: (nav: NavSection) => void;
  setActiveKb: (kb: string) => void;
  navigateToWikiPage: (pagePath: string) => void;
  setConnection: (conn: SidecarConnection | null) => void;
  setRuntimeEnv: (env: RuntimeEnvironmentInfo) => void;
  setSseState: (state: StreamConnectionState) => void;
  setLastHeartbeatAt: (ts: number) => void;
  setActiveTaskId: (taskId: string | null) => void;
  upsertTask: (task: RuntimeTaskDetail) => void;
  upsertSourceDiagnostics: (diag: SourceDiagnosticsResponse) => void;
  applyRuntimeEvent: (event: RuntimeEvent) => void;
  getTaskCapsule: () => TaskStatusCapsule;
}

function getInitialTheme(): "dark" | "light" {
  if (typeof window === "undefined") return "dark";
  const saved = window.localStorage.getItem("ultrakb-theme");
  if (saved === "light" || saved === "dark") return saved;
  return "dark";
}

function applyThemeClass(theme: "dark" | "light"): void {
  if (typeof document === "undefined") return;
  document.documentElement.classList.toggle("dark", theme === "dark");
  if (typeof window !== "undefined") {
    window.localStorage.setItem("ultrakb-theme", theme);
  }
}

export const useAppStore = create<AppState>((set, get) => {
  const initialTheme = getInitialTheme();
  applyThemeClass(initialTheme);

  return {
    theme: initialTheme,
    activeNav: "overview",
    activeKb: "",
    selectedWikiPath: null,
    connection: null,
    runtimeEnv: null,
    sseState: "idle",
    lastHeartbeatAt: null,
    activeTaskId: null,
    tasksById: {},
    diagnosticsBySource: {},
    recentEvents: [],
    liveUsage: { prompt_tokens: 0, completion_tokens: 0, calls: 0 },

    setTheme: (theme) => {
      applyThemeClass(theme);
      set({ theme });
    },

    toggleTheme: () => {
      const next = get().theme === "dark" ? "light" : "dark";
      applyThemeClass(next);
      set({ theme: next });
    },

    setActiveNav: (activeNav) => set({ activeNav }),

    setActiveKb: (activeKb) => set({ activeKb, selectedWikiPath: null }),

    navigateToWikiPage: (pagePath) => {
      const normalized = pagePath.replace(/\.md$/i, "");
      set({ activeNav: "wiki", selectedWikiPath: normalized });
    },

    setConnection: (connection) => set({ connection }),

    setRuntimeEnv: (runtimeEnv) => set({ runtimeEnv }),

    setSseState: (sseState) => set({ sseState }),

    setLastHeartbeatAt: (lastHeartbeatAt) => set({ lastHeartbeatAt }),

    setActiveTaskId: (activeTaskId) => set({ activeTaskId }),

    upsertTask: (task) =>
      set((state) => ({
        tasksById: { ...state.tasksById, [task.task_id]: task },
        activeTaskId: state.activeTaskId ?? task.task_id,
      })),

    upsertSourceDiagnostics: (diag) =>
      set((state) => ({
        diagnosticsBySource: {
          ...state.diagnosticsBySource,
          [diag.source_id]: diag,
        },
      })),

    applyRuntimeEvent: (event) =>
      set((state) => {
        const recentEvents = [event, ...state.recentEvents].slice(0, 120);
        const nextTasks = { ...state.tasksById };
        const nextDiagnostics = { ...state.diagnosticsBySource };
        let liveUsage = state.liveUsage;

        if (event.usage) {
          liveUsage = {
            prompt_tokens: Math.max(state.liveUsage.prompt_tokens, event.usage.prompt_tokens),
            completion_tokens: Math.max(
              state.liveUsage.completion_tokens,
              event.usage.completion_tokens,
            ),
            calls: Math.max(state.liveUsage.calls, event.usage.calls),
          };
        }

        if (event.task_id) {
          const existing: RuntimeTaskDetail = nextTasks[event.task_id] ?? {
            task_id: event.task_id,
            kb: event.kb_id ?? state.activeKb,
            kind: "import",
            status: "running",
            units: [],
          };

          const updatedTask: RuntimeTaskDetail = {
            ...existing,
            status: event.status ?? existing.status,
            progress: event.progress ?? existing.progress,
            usage: event.usage ?? existing.usage,
            updated_at: event.ts,
            units: [...existing.units],
          };

          if (event.source_id) {
            const idx = updatedTask.units.findIndex((u) => u.source_id === event.source_id);
            const currentUnit =
              idx >= 0
                ? { ...updatedTask.units[idx] }
                : {
                    source_id: event.source_id,
                    name:
                      (typeof event.payload?.name === "string" && event.payload.name) ||
                      event.source_id,
                    stage: event.stage ?? null,
                    status: "RUNNING",
                    diagnostics: [],
                    deferred_pages: [],
                  };

            if (event.stage) currentUnit.stage = event.stage;
            if (event.progress) currentUnit.progress = event.progress;
            if (event.usage) currentUnit.usage = event.usage;
            if (event.status) currentUnit.status = event.status;
            if (event.message) currentUnit.message = event.message;
            if (event.type === "unit.heartbeat") currentUnit.last_heartbeat_at = event.ts;

            if (event.diagnostic) {
              const diagItem: DiagnosticItem = {
                code: event.diagnostic.code,
                severity: event.diagnostic.severity,
                stage: event.diagnostic.stage ?? event.stage ?? "compiling_pages",
                message: event.diagnostic.message,
                target_path: event.diagnostic.target_path ?? null,
                repair_action: event.diagnostic.repair_action ?? null,
                recoverable: event.diagnostic.recoverable,
                suggested_action: event.diagnostic.suggested_action,
              };
              currentUnit.diagnostics = [...currentUnit.diagnostics, diagItem];

              const existingSourceDiag = nextDiagnostics[event.source_id] ?? {
                kb: event.kb_id ?? state.activeKb,
                source_id: event.source_id,
                source_name: currentUnit.name,
                diagnostics: [],
                deferred_pages: [],
              };
              nextDiagnostics[event.source_id] = {
                ...existingSourceDiag,
                diagnostics: [...existingSourceDiag.diagnostics, diagItem],
              };
            }

            if (idx >= 0) updatedTask.units[idx] = currentUnit;
            else updatedTask.units.push(currentUnit);
          }

          nextTasks[event.task_id] = updatedTask;
        }

        return {
          recentEvents,
          tasksById: nextTasks,
          diagnosticsBySource: nextDiagnostics,
          activeTaskId: event.task_id ?? state.activeTaskId,
          liveUsage,
        };
      }),

    getTaskCapsule: () => {
      const state = get();
      let running = 0;
      let autoRepaired = 0;
      let softWarnings = 0;
      let deferredPages = 0;
      let failed = 0;

      for (const task of Object.values(state.tasksById)) {
        if (task.status === "running" || task.status === "queued") running += 1;
        for (const unit of task.units) {
          if (unit.status === "FAILED") failed += 1;
          deferredPages += unit.deferred_pages.length;
          for (const d of unit.diagnostics) {
            if (d.severity === "auto_repaired") autoRepaired += 1;
            else if (d.severity === "soft_warning") softWarnings += 1;
            else if (d.severity === "hard_error") failed += 1;
          }
        }
      }

      return { running, autoRepaired, softWarnings, deferredPages, failed };
    },
  };
});
