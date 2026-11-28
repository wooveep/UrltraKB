import { apiClient } from "./client";
import { isTauriRuntime, saveOfficeExport, type OfficeExportRequest } from "./tauriBridge";

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function exportOfficeFile(request: OfficeExportRequest): Promise<string | null> {
  if (isTauriRuntime()) {
    return saveOfficeExport(request);
  }
  const { kb, name, format } = request;
  const blob = format === "pptx"
    ? await apiClient.downloadDeckPptx(kb, name)
    : await apiClient.downloadDocxDocument(kb, name, request.contentVersion);
  const filename = `${name}.${format}`;
  triggerBlobDownload(blob, filename);
  return filename;
}
