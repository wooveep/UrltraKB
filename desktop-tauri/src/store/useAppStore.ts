import { create } from "zustand";
import { apiClient } from "../api/client";
import { currentPendingDeferredPages } from "../api/deferredPages";
import type { StreamConnectionState } from "../api/events";
import { normalizePipelineStage, normalizeUnitStatus } from "../api/taskNormalizer";
import type {
  AnswerStyle,
  DiagnosticItem,
  EventUsage,
  KbStorageIdentity,
  NavSection,
  RuntimeEnvironmentInfo,
  RuntimeEvent,
  RuntimeTaskDetail,
  SidecarConnection,
  SourceDiagnosticsResponse,
  ValidationMode,
} from "../api/types";

export type ThemeMode = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";
export type LibraryTab = "import" | "wiki" | "graph" | "lint";

export type ToastTone = "info" | "success" | "warning" | "error";

export interface ToastItem {
  id: string;
  title: string;
  description?: string;
  tone: ToastTone;
  durationMs?: number;
}

export interface ChatFocusContext {
  id: string;
  label: string;
  kind: "document" | "wiki";
}

export interface TaskStatusCapsule {
  running: number;
  autoRepaired: number;
  softWarnings: number;
  deferredPages: number;
  failed: number;
}

type KbOpening = { kb: string; path?: string; identity?: KbStorageIdentity | null } & (
  | { status: "opening" }
  | { status: "failed"; message: string }
);

interface AppState {
  /** Effective resolved theme ("light" | "dark") */
  theme: ResolvedTheme;
  /** User preference ("light" default | "dark" | "system") */
  themeMode: ThemeMode;
  sidebarCollapsed: boolean;
  commandPaletteOpen: boolean;
  taskDrawerOpen: boolean;
  quickImportOpen: boolean;
  kbRepairOpen: boolean;
  newKbModalOpen: boolean;
  newKbPrefill: { name: string; path: string };
  activeNav: NavSection;
  lastLibraryTab: LibraryTab;
  activeKb: string;
  kbOpening: KbOpening | null;
  selectedWikiPath: string | null;
  activeChatSessionId: string | null;
  chatNewSessionNonce: number;
  chatFocusContext: ChatFocusContext | null;
  chatDraftPrompt: string;
  preferredValidationMode: ValidationMode;
  preferredAnswerStyle: AnswerStyle;
  connection: SidecarConnection | null;
  runtimeEnv: RuntimeEnvironmentInfo | null;
  sseState: StreamConnectionState;
  lastHeartbeatAt: number | null;
  activeTaskId: string | null;
  tasksById: Record<string, RuntimeTaskDetail>;
  diagnosticsBySource: Record<string, SourceDiagnosticsResponse>;
  recentEvents: RuntimeEvent[];
  liveUsage: EventUsage;
  toasts: ToastItem[];

  setTheme: (theme: ResolvedTheme) => void;
  setThemeMode: (mode: ThemeMode) => void;
  toggleTheme: () => void;
  syncSystemTheme: () => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  toggleSidebar: () => void;
  setCommandPaletteOpen: (open: boolean) => void;
  setTaskDrawerOpen: (open: boolean) => void;
  setQuickImportOpen: (open: boolean) => void;
  setKbRepairOpen: (open: boolean) => void;
  setNewKbModalOpen: (open: boolean) => void;
  openNewKbModal: (prefill?: { name?: string; path?: string }) => void;
  setActiveNav: (nav: NavSection) => void;
  openLibrarySpace: (tab?: LibraryTab) => void;
  setActiveKb: (kb: string) => void;
  openKb: (kb: string, path?: string, identity?: KbStorageIdentity | null) => Promise<void>;
  dismissKbOpening: () => void;
  navigateToWikiPage: (pagePath: string) => void;
  setActiveChatSessionId: (sessionId: string | null) => void;
  startNewChat: () => void;
  focusContextInChat: (ctx: ChatFocusContext | null, presetPrompt?: string) => void;
  setChatDraftPrompt: (draft: string) => void;
  setPreferredValidationMode: (mode: ValidationMode) => void;
  setPreferredAnswerStyle: (style: AnswerStyle) => void;
  setConnection: (conn: SidecarConnection | null) => void;
  setRuntimeEnv: (env: RuntimeEnvironmentInfo) => void;
  setSseState: (state: StreamConnectionState) => void;
  setLastHeartbeatAt: (ts: number) => void;
  setActiveTaskId: (taskId: string | null) => void;
  upsertTask: (task: RuntimeTaskDetail) => void;
  upsertSourceDiagnostics: (diag: SourceDiagnosticsResponse) => void;
  applyRuntimeEvent: (event: RuntimeEvent) => void;
  getTaskCapsule: () => TaskStatusCapsule;
  pushToast: (toast: Omit<ToastItem, "id">) => string;
  dismissToast: (id: string) => void;
}

function getSystemTheme(): ResolvedTheme {
  if (typeof window === "undefined" || !window.matchMedia) return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function getInitialThemeMode(): ThemeMode {
  if (typeof window === "undefined") return "light";
  try {
    const saved = window.localStorage.getItem("ultrakb-theme");
    if (saved === "light" || saved === "dark" || saved === "system") return saved;
  } catch {
    // Ignore storage access errors
  }
  return "light";
}

function resolveTheme(mode: ThemeMode): ResolvedTheme {
  return mode === "system" ? getSystemTheme() : mode;
}

function applyThemeToDom(mode: ThemeMode): ResolvedTheme {
  const resolved = resolveTheme(mode);
  if (typeof document !== "undefined") {
    document.documentElement.classList.toggle("dark", resolved === "dark");
    let meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
    if (!meta) {
      meta = document.createElement("meta");
      meta.name = "color-scheme";
      document.head.appendChild(meta);
    }
    meta.content = mode === "system" ? "light dark" : mode;
  }
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem("ultrakb-theme", mode);
    } catch {
      // Ignore storage persistence errors
    }
  }
  return resolved;
}

function isLibraryNav(nav: NavSection): nav is LibraryTab {
  return nav === "import" || nav === "wiki" || nav === "graph" || nav === "lint";
}

const STAGE_RANK: Record<string, number> = {
  acquiring: 0,
  parsing: 1,
  indexing: 2,
  compiling_summary: 3,
  compiling_pages: 4,
  publishing: 5,
};

let toastSeq = 0;

export const useAppStore = create<AppState>((set, get) => {
  const initialMode = getInitialThemeMode();
  const initialResolved = applyThemeToDom(initialMode);

  return {
    theme: initialResolved,
    themeMode: initialMode,
    sidebarCollapsed: false,
    commandPaletteOpen: false,
    taskDrawerOpen: false,
    quickImportOpen: false,
    kbRepairOpen: false,
    newKbModalOpen: false,
    newKbPrefill: { name: "", path: "" },
    activeNav: "chat",
    lastLibraryTab: "import",
    activeKb: "",
    kbOpening: null,
    selectedWikiPath: null,
    activeChatSessionId: null,
    chatNewSessionNonce: 0,
    chatFocusContext: null,
    chatDraftPrompt: "",
    preferredValidationMode: "lenient",
    preferredAnswerStyle: "natural",
    connection: null,
    runtimeEnv: null,
    sseState: "idle",
    lastHeartbeatAt: null,
    activeTaskId: null,
    tasksById: {},
    diagnosticsBySource: {},
    recentEvents: [],
    liveUsage: { prompt_tokens: 0, completion_tokens: 0, calls: 0 },
    toasts: [],

    setTheme: (theme) => {
      const resolved = applyThemeToDom(theme);
      set({ theme: resolved, themeMode: theme });
    },

    setThemeMode: (mode) => {
      const resolved = applyThemeToDom(mode);
      set({ theme: resolved, themeMode: mode });
    },

    toggleTheme: () => {
      const currentResolved = get().theme;
      const target: ResolvedTheme = currentResolved === "dark" ? "light" : "dark";
      const resolved = applyThemeToDom(target);
      set({ theme: resolved, themeMode: target });
    },

    syncSystemTheme: () => {
      const mode = get().themeMode;
      const resolved = applyThemeToDom(mode);
      set({ theme: resolved });
    },

    setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),

    toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),

    setCommandPaletteOpen: (commandPaletteOpen) => set({ commandPaletteOpen }),

    setTaskDrawerOpen: (taskDrawerOpen) => set({ taskDrawerOpen }),

    setQuickImportOpen: (quickImportOpen) => set({ quickImportOpen }),

    setKbRepairOpen: (kbRepairOpen) => set({ kbRepairOpen }),

    setNewKbModalOpen: (newKbModalOpen) => set({ newKbModalOpen }),

    openNewKbModal: (prefill) =>
      set({
        newKbPrefill: {
          name: prefill?.name ?? "",
          path: prefill?.path ?? "",
        },
        newKbModalOpen: true,
      }),

    setActiveNav: (activeNav) =>
      set((s) => ({
        activeNav: activeNav === "overview" ? "chat" : activeNav,
        lastLibraryTab: isLibraryNav(activeNav) ? activeNav : s.lastLibraryTab,
      })),

    openLibrarySpace: (tab) =>
      set((s) => {
        const target = tab ?? s.lastLibraryTab;
        return { activeNav: target, lastLibraryTab: target };
      }),

    setActiveKb: (activeKb) =>
      set({
        activeKb,
        kbOpening: null,
        selectedWikiPath: null,
        activeChatSessionId: null,
        chatFocusContext: null,
      }),

    openKb: async (kb, path, identity) => {
      const pending = get().kbOpening;
      if (
        pending?.kb === kb && pending.path === path && pending.status === "opening"
        && pending.identity?.kb_id === identity?.kb_id
        && pending.identity?.generation === identity?.generation
      ) return;
      const opening = { kb, path, identity, status: "opening" } as const;
      set({ kbOpening: opening });
      try {
        const opened = await apiClient.openKb(kb, path, identity);
        if (get().kbOpening !== opening) return;
        get().setActiveKb(kb);
        if (opened.upgraded_from != null) {
          get().pushToast({ title: `知识库已升级至 v${opened.schema_version}`, tone: "success" });
        }
      } catch (error) {
        if (get().kbOpening !== opening) return;
        const message = error instanceof Error ? error.message : "无法连接到知识库。";
        set({ kbOpening: { ...opening, status: "failed", message } });
      }
    },

    dismissKbOpening: () => set({ kbOpening: null }),

    navigateToWikiPage: (pagePath) => {
      const normalized = pagePath.replace(/\.md$/i, "");
      set({ activeNav: "wiki", lastLibraryTab: "wiki", selectedWikiPath: normalized });
    },

    setActiveChatSessionId: (activeChatSessionId) => set({ activeChatSessionId }),

    startNewChat: () =>
      set((s) => ({
        activeNav: "chat",
        activeChatSessionId: null,
        chatFocusContext: null,
        chatDraftPrompt: "",
        chatNewSessionNonce: s.chatNewSessionNonce + 1,
      })),

    focusContextInChat: (ctx, presetPrompt) =>
      set((s) => ({
        activeNav: "chat",
        chatFocusContext: ctx,
        chatDraftPrompt: presetPrompt !== undefined ? presetPrompt : s.chatDraftPrompt,
      })),

    setChatDraftPrompt: (chatDraftPrompt) => set({ chatDraftPrompt }),

    setPreferredValidationMode: (preferredValidationMode) => set({ preferredValidationMode }),

    setPreferredAnswerStyle: (preferredAnswerStyle) => set({ preferredAnswerStyle }),

    setConnection: (connection) => set({ connection }),

    setRuntimeEnv: (runtimeEnv) => set({ runtimeEnv }),

    setSseState: (sseState) => set({ sseState }),

    setLastHeartbeatAt: (lastHeartbeatAt) => set({ lastHeartbeatAt }),

    setActiveTaskId: (activeTaskId) => set({ activeTaskId }),

    upsertTask: (task) =>
      set((state) => {
        const existing = state.tasksById[task.task_id];
        let mergedTask = task;
        const isTaskActive = ["running", "queued", "waiting", "stopping"].includes(
          task.status.toLowerCase(),
        );
        if (existing && isTaskActive) {
          if (task.units.length === 0 && existing.units.length > 0) {
            mergedTask = { ...task, units: existing.units };
          } else if (task.units.length > 0 && existing.units.length > 0) {
            const existingById = new Map(existing.units.map((u) => [u.source_id, u]));
            mergedTask = {
              ...task,
              units: task.units.map((incoming) => {
                const prev = existingById.get(incoming.source_id);
                if (!prev) return incoming;
                const prevRank = prev.stage ? (STAGE_RANK[prev.stage] ?? -1) : -1;
                const incomingRank = incoming.stage ? (STAGE_RANK[incoming.stage] ?? -1) : -1;
                const prevAhead = prevRank > incomingRank;
                const mergedProgress =
                  prev.progress && incoming.progress
                    ? prev.progress.current > incoming.progress.current
                      ? prev.progress
                      : incoming.progress
                    : (incoming.progress ?? prev.progress);
                return {
                  ...incoming,
                  stage: prevAhead ? prev.stage : (incoming.stage ?? prev.stage),
                  progress: prevAhead ? (prev.progress ?? mergedProgress) : mergedProgress,
                  usage: incoming.usage ?? prev.usage,
                  message: prevAhead
                    ? (prev.message ?? incoming.message)
                    : (incoming.message ?? prev.message),
                  last_heartbeat_at: incoming.last_heartbeat_at ?? prev.last_heartbeat_at,
                  diagnostics:
                    incoming.diagnostics.length > 0 ? incoming.diagnostics : prev.diagnostics,
                  deferred_pages: incoming.deferred_pages ?? prev.deferred_pages,
                };
              }),
            };
          }
        }
        return {
          tasksById: { ...state.tasksById, [task.task_id]: mergedTask },
          activeTaskId: state.activeTaskId ?? task.task_id,
        };
      }),

    upsertSourceDiagnostics: (diag) =>
      set((state) => {
        const previous = state.diagnosticsBySource[diag.source_id];
        if (diag.storage_available === false && previous?.kb === diag.kb &&
            previous.storage_available !== false) return state;
        return {
          diagnosticsBySource: { ...state.diagnosticsBySource, [diag.source_id]: diag },
        };
      }),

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

          const taskStatus =
            event.type === "task.updated" && event.status ? event.status : existing.status;

          const updatedTask: RuntimeTaskDetail = {
            ...existing,
            status: taskStatus,
            progress:
              event.type === "task.updated" && event.progress ? event.progress : existing.progress,
            usage: event.usage ?? existing.usage,
            updated_at: event.ts,
            units: [...existing.units],
          };

          const normalizedEventStage = normalizePipelineStage(event.stage);
          const payloadSource =
            typeof event.payload?.current_source === "string"
              ? event.payload.current_source
              : typeof event.payload?.source === "string"
                ? event.payload.source
                : null;
          const payloadName =
            (typeof event.payload?.name === "string" && event.payload.name.trim()) ||
            (payloadSource
              ? (payloadSource.split(/[\\/]/).filter(Boolean).pop() ?? payloadSource)
              : null);

          let targetSourceId = event.source_id ?? null;
          if (!targetSourceId && event.type === "task.updated") {
            const runningUnit = updatedTask.units.find(
              (u) => u.status === "RUNNING" || u.status === "PENDING",
            );
            if (runningUnit) {
              targetSourceId = runningUnit.source_id;
            } else if (
              updatedTask.units.length === 0 &&
              ["running", "queued", "waiting", "stopping"].includes(taskStatus.toLowerCase())
            ) {
              targetSourceId = "unit-0";
            }
          }

          if (targetSourceId) {
            let idx = updatedTask.units.findIndex((u) => u.source_id === targetSourceId);
            // Upgrade placeholder `unit-*` in-place when a real source_id arrives for the active unit.
            if (idx < 0 && !targetSourceId.startsWith("unit-")) {
              idx = updatedTask.units.findIndex(
                (u) =>
                  u.source_id.startsWith("unit-") &&
                  (u.status === "RUNNING" || u.status === "PENDING"),
              );
            }
            const currentUnit =
              idx >= 0
                ? { ...updatedTask.units[idx], source_id: targetSourceId }
                : {
                    source_id: targetSourceId,
                    name: payloadName || targetSourceId,
                    stage: normalizedEventStage ?? "acquiring",
                    status: "RUNNING",
                    diagnostics: [],
                    deferred_pages: [],
                  };

            if (payloadName && (currentUnit.name === currentUnit.source_id || currentUnit.name.startsWith("unit-"))) {
              currentUnit.name = payloadName;
            }
            if (normalizedEventStage) currentUnit.stage = normalizedEventStage;
            if (event.type !== "task.updated" && event.progress) {
              currentUnit.progress = event.progress;
            }
            if (event.usage) currentUnit.usage = event.usage;
            if (event.status) {
              currentUnit.status = normalizeUnitStatus(event.status);
            }
            if (event.message) currentUnit.message = event.message;
            if (event.type === "unit.heartbeat") currentUnit.last_heartbeat_at = event.ts;

            if (event.diagnostic) {
              const diagItem: DiagnosticItem = {
                code: event.diagnostic.code,
                severity: event.diagnostic.severity,
                stage: event.diagnostic.stage ?? normalizedEventStage ?? "compiling_pages",
                message: event.diagnostic.message,
                target_path: event.diagnostic.target_path ?? null,
                repair_action: event.diagnostic.repair_action ?? null,
                recoverable: event.diagnostic.recoverable,
                suggested_action: event.diagnostic.suggested_action,
              };
              currentUnit.diagnostics = [...currentUnit.diagnostics, diagItem];

              const existingSourceDiag = nextDiagnostics[targetSourceId] ?? {
                kb: event.kb_id ?? state.activeKb,
                source_id: targetSourceId,
                source_name: currentUnit.name,
                diagnostics: [],
                deferred_pages: [],
              };
              nextDiagnostics[targetSourceId] = {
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
      const deferredTargets = new Set<string>();
      let failed = 0;

      for (const task of Object.values(state.tasksById)) {
        if (task.status === "running" || task.status === "queued") running += 1;
        for (const unit of task.units) {
          if (unit.status === "FAILED") failed += 1;
          const diagnostics = state.diagnosticsBySource[unit.source_id];
          for (const page of currentPendingDeferredPages(
            diagnostics?.kb === task.kb ? diagnostics : undefined,
            unit.deferred_pages,
          )) {
            deferredTargets.add(JSON.stringify([
              task.kb, unit.source_id, page.unit_revision_id ?? page.unit_id, page.page_path,
            ]));
          }
          for (const d of unit.diagnostics) {
            if (d.severity === "auto_repaired") autoRepaired += 1;
            else if (d.severity === "soft_warning") softWarnings += 1;
            else if (d.severity === "hard_error") failed += 1;
          }
        }
      }

      return { running, autoRepaired, softWarnings, deferredPages: deferredTargets.size, failed };
    },

    pushToast: (toast) => {
      const id = `toast-${++toastSeq}`;
      set((s) => ({ toasts: [...s.toasts.slice(-4), { ...toast, id }] }));
      const ttl = toast.durationMs ?? 4200;
      if (ttl > 0 && typeof window !== "undefined") {
        window.setTimeout(() => {
          get().dismissToast(id);
        }, ttl);
      }
      return id;
    },

    dismissToast: (id) =>
      set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
  };
});
