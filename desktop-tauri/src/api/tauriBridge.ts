import { convertFileSrc } from "@tauri-apps/api/core";
import type { RuntimeEnvironmentInfo, SidecarConnection } from "./types";

declare global {
  interface Window {
    __TAURI_INTERNALS__?: unknown;
  }
}

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && Boolean(window.__TAURI_INTERNALS__);
}

async function tauriInvoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(command, args);
}

/**
 * Resolve Sidecar connection details:
 * - Inside Tauri: calls Rust IPC `get_sidecar_connection()`.
 * - Outside Tauri (browser dev / tests): reads `VITE_API_BASE` & `VITE_API_TOKEN`.
 */
export async function resolveSidecarConnection(): Promise<SidecarConnection> {
  if (isTauriRuntime()) {
    return tauriInvoke<SidecarConnection>("get_sidecar_connection");
  }

  const env = (import.meta as unknown as { env?: Record<string, string | undefined> }).env ?? {};
  const baseUrl = (env.VITE_API_BASE || "http://127.0.0.1:8765").replace(/\/+$/, "");
  const token = env.VITE_API_TOKEN || "";
  const portMatch = baseUrl.match(/:(\d+)$/);

  return {
    baseUrl,
    token,
    port: portMatch ? Number(portMatch[1]) : 8765,
    pid: 0,
    version: "browser-dev",
    devMode: true,
    online: true,
    statusMessage: null,
  };
}

export async function restartSidecarHost(): Promise<SidecarConnection> {
  if (isTauriRuntime()) {
    return tauriInvoke<SidecarConnection>("restart_sidecar");
  }
  return resolveSidecarConnection();
}

export async function pickImportPaths(directories = false): Promise<string[]> {
  if (isTauriRuntime()) {
    return tauriInvoke<string[]>("pick_import_paths", { directories });
  }
  return [];
}

export async function pickDirectory(title?: string): Promise<string | null> {
  if (isTauriRuntime()) {
    return tauriInvoke<string | null>("pick_directory", { title: title ?? null });
  }
  return null;
}

export async function pickFile(options?: {
  title?: string;
  filterName?: string;
  extensions?: string[];
}): Promise<string | null> {
  if (!isTauriRuntime()) {
    return null;
  }
  const { open } = await import("@tauri-apps/plugin-dialog");
  const selected = await open({
    title: options?.title ?? "选择文件",
    multiple: false,
    directory: false,
    filters:
      options?.extensions && options.extensions.length > 0
        ? [{ name: options.filterName ?? "文件", extensions: options.extensions }]
        : undefined,
  });
  return typeof selected === "string" ? selected : null;
}

export async function saveFile(options?: {
  title?: string;
  defaultPath?: string;
  filterName?: string;
  extensions?: string[];
}): Promise<string | null> {
  if (!isTauriRuntime()) {
    return null;
  }
  const { save } = await import("@tauri-apps/plugin-dialog");
  const selected = await save({
    title: options?.title ?? "保存文件",
    defaultPath: options?.defaultPath,
    filters:
      options?.extensions && options.extensions.length > 0
        ? [{ name: options.filterName ?? "文件", extensions: options.extensions }]
        : undefined,
  });
  return typeof selected === "string" ? selected : null;
}

export type OfficeExportRequest =
  | { format: "pptx"; kb: string; name: string }
  | { format: "docx"; kb: string; name: string; contentVersion: string };

export async function saveOfficeExport(request: OfficeExportRequest): Promise<string | null> {
  return tauriInvoke("save_office_export", { request });
}

export async function getRuntimeEnvironment(): Promise<RuntimeEnvironmentInfo> {
  if (isTauriRuntime()) {
    return tauriInvoke<RuntimeEnvironmentInfo>("get_runtime_environment");
  }
  return {
    os: "web",
    arch: "unknown",
    webkitDmabufDisabled: false,
    webkitDmabufHint: null,
    webview2Installed: null,
    webview2Version: null,
    webview2DownloadUrl: null,
    webview2Hint: null,
  };
}

export type NativeDragDropEvent =
  | { type: "enter"; paths: string[] }
  | { type: "over" }
  | { type: "drop"; paths: string[] }
  | { type: "leave" };

/**
 * Subscribe to Tauri v2 native Webview drag-and-drop events (`enter`/`over`/`drop`/`leave`)
 * which provide true absolute local filesystem paths (`event.payload.paths`) for zero-copy import.
 * Returns an async unsubscribe handle; safely no-ops in browser dev mode.
 */
export async function subscribeNativeDragDrop(
  handler: (event: NativeDragDropEvent) => void,
): Promise<() => void> {
  if (!isTauriRuntime()) {
    return () => {};
  }
  try {
    const { getCurrentWebview } = await import("@tauri-apps/api/webview");
    const unlisten = await getCurrentWebview().onDragDropEvent((event) => {
      const payload = event.payload;
      if (payload.type === "enter") {
        handler({ type: "enter", paths: Array.isArray(payload.paths) ? payload.paths : [] });
      } else if (payload.type === "over") {
        handler({ type: "over" });
      } else if (payload.type === "drop") {
        handler({ type: "drop", paths: Array.isArray(payload.paths) ? payload.paths : [] });
      } else {
        handler({ type: "leave" });
      }
    });
    return unlisten;
  } catch {
    return () => {};
  }
}

/**
 * Wake callers to read the latest Sidecar connection from the trusted IPC command.
 */
export async function listenSidecarReady(
  handler: () => void,
): Promise<() => void> {
  if (!isTauriRuntime()) {
    return () => {};
  }
  try {
    const { listen } = await import("@tauri-apps/api/event");
    return await listen("sidecar://ready", () => handler());
  } catch {
    return () => {};
  }
}

/**
 * Build a secure asset URL routed through Rust custom protocol `ultrakb-asset://`
 * when inside Tauri (so the Bearer token is injected by Rust and never leaks into URLs).
 */
export function buildAssetUrl(
  apiPath: string,
  params: Record<string, string | undefined | null>,
  fallbackBaseUrl?: string,
): string {
  const normalizedPath = apiPath.startsWith("/") ? apiPath : `/${apiPath}`;
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      search.set(k, v);
    }
  }
  const qs = search.toString();
  const suffix = qs ? `${normalizedPath}?${qs}` : normalizedPath;

  if (isTauriRuntime()) {
    // Tauri selects the platform origin. The Sidecar route keeps its path separators.
    const origin = convertFileSrc("", "ultrakb-asset").replace(/\/$/, "");
    return `${origin}${suffix}`;
  }
  const base = (fallbackBaseUrl || "http://127.0.0.1:8765").replace(/\/+$/, "");
  return `${base}${suffix}`;
}
