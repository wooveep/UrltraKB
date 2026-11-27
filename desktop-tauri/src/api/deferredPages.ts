import type { DeferredPageItem, SourceDiagnosticsResponse } from "./types";

export function pendingDeferredPages(
  pages: readonly DeferredPageItem[] = [],
  legacyTask = false,
): DeferredPageItem[] {
  return pages.filter((page) => page.status === "pending" || (legacyTask && page.status == null));
}

export function hasPersistedDiagnostics(
  diagnostics: SourceDiagnosticsResponse | undefined,
): diagnostics is SourceDiagnosticsResponse {
  return diagnostics !== undefined && diagnostics.storage_available !== false;
}

export function currentPendingDeferredPages(
  diagnostics: SourceDiagnosticsResponse | undefined,
  taskPages?: readonly DeferredPageItem[],
): DeferredPageItem[] {
  return hasPersistedDiagnostics(diagnostics)
    ? pendingDeferredPages(diagnostics.deferred_pages)
    : pendingDeferredPages(taskPages, true);
}
