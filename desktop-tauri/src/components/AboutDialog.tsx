import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../api/client";
import type { DistributionFile } from "../api/types";
import { Button, Modal } from "./ui";

function MaterialIdentity({ file }: { file: DistributionFile }) {
  return (
    <div className="min-w-0 space-y-0.5">
      <p className="break-all font-medium">{file.name}</p>
      <p className="break-all font-mono text-xs text-[var(--text-muted)]">
        SHA-256 {file.sha256}
      </p>
    </div>
  );
}

export function AboutDialog({ open, onOpenChange }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [selected, setSelected] = useState<string>();
  const [downloading, setDownloading] = useState<string>();
  const [downloadError, setDownloadError] = useState<string>();
  const summary = useQuery({
    queryKey: ["distribution"],
    queryFn: ({ signal }) => apiClient.getDistribution(signal),
    enabled: open,
    retry: false,
  });
  const release = summary.data;
  const fileText = useQuery({
    queryKey: ["distribution-text", release?.version, release?.commit, selected],
    queryFn: async ({ signal }) => (await apiClient.getDistributionFile(selected!, signal)).text(),
    enabled: open && Boolean(selected),
    retry: false,
  });

  async function download(name: string) {
    setDownloading(name);
    setDownloadError(undefined);
    try {
      const response = await apiClient.getDistributionFile(name);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = name;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      setDownloadError(`无法下载 ${name}。`);
    } finally {
      setDownloading(undefined);
    }
  }

  function changeOpen(next: boolean) {
    if (!next) {
      setSelected(undefined);
      setDownloadError(undefined);
    }
    onOpenChange(next);
  }

  return (
    <Modal open={open} onOpenChange={changeOpen} title="关于 UltraKB · 源码与许可" size="lg">
      <div className="max-h-[65vh] space-y-4 overflow-y-auto px-5 py-4 text-sm">
        {summary.isPending && <p role="status">正在读取发行信息…</p>}
        {summary.isError && (
          <div className="space-y-2">
            <p role="alert">无法读取匹配的发行资料。</p>
            <Button onClick={() => void summary.refetch()}>重试</Button>
          </div>
        )}
        {release && (
          <>
            <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1">
              <dt className="text-[var(--text-muted)]">构建版本</dt>
              <dd className="break-all font-mono">{release.version}</dd>
              {release.commit && (
                <>
                  <dt className="text-[var(--text-muted)]">源码提交</dt>
                  <dd className="break-all font-mono">{release.commit}</dd>
                </>
              )}
              <dt className="text-[var(--text-muted)]">原始源码许可</dt>
              <dd>{release.source_license}</dd>
            </dl>
            <p className="text-[var(--text-secondary)]">
              {release.status === "development" ? "开发环境尚未配置发行资料。" : release.distribution_terms}
            </p>
            {release.source_archive && (
              <section className="space-y-1 border-t border-[var(--border-divider)] pt-3">
                <h2 className="font-semibold">配套源码归档</h2>
                <MaterialIdentity file={release.source_archive} />
                {/^(\d+\.){2}\d+$/.test(release.version) && (
                  <a
                    className="text-[var(--accent-text-soft)] underline"
                    href={`https://github.com/wooveep/UrltraKB/releases/tag/v${release.version}`}
                    target="_blank"
                    rel="noreferrer"
                  >
                    查看发行附件
                  </a>
                )}
              </section>
            )}
            {release.files.length > 0 && (
              <ul className="divide-y divide-[var(--border-divider)] border-y border-[var(--border-divider)]">
                {release.files.map((file) => (
                  <li key={file.name} className="flex items-center justify-between gap-3 py-2">
                    <MaterialIdentity file={file} />
                    <Button
                      size="sm"
                      disabled={Boolean(downloading)}
                      onClick={() => {
                        if (file.name.endsWith(".txt")) setSelected(file.name);
                        else void download(file.name);
                      }}
                    >
                      {file.name.endsWith(".txt") ? "查看" : downloading === file.name ? "正在下载…" : "下载"}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            {selected && (
              <section aria-label={selected}>
                {fileText.isPending && <p role="status">正在读取 {selected}…</p>}
                {fileText.isError && <p role="alert">无法读取 {selected}。</p>}
                {fileText.data && (
                  <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-[var(--bg-elevated)] p-3 text-xs">
                    {fileText.data}
                  </pre>
                )}
              </section>
            )}
            {downloadError && <p role="alert">{downloadError}</p>}
          </>
        )}
      </div>
    </Modal>
  );
}
