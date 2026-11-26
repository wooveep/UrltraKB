import React, { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  FileText,
  RefreshCw,
  Trash2,
  Upload,
} from "lucide-react";
import { apiClient } from "../../api/client";
import { Badge, Button, Card, CardHeader, EmptyState, SkeletonBlock } from "../ui";

interface DocxStudioTabProps {
  activeKb: string;
  onNotify: (toast: {
    title: string;
    description?: string;
    tone: "success" | "error" | "info" | "warning";
  }) => void;
  onDownloadBlob: (blob: Blob, filename: string) => void;
}

function wrapDocxPreviewHtml(bodyHtml: string, title: string): string {
  const safeTitle = title.replace(/[<>&"]/g, "");
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>${safeTitle}</title>
<style>
  :root { color-scheme: light; }
  body {
    margin: 0;
    padding: 36px 48px;
    background: #ffffff;
    color: #1e293b;
    font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif;
    font-size: 14.5px;
    line-height: 1.78;
  }
  h1 { font-size: 24px; color: #0f172a; margin: 0 0 12px; font-weight: 700; }
  h2 { font-size: 18px; color: #1d4ed8; margin: 24px 0 10px; font-weight: 700; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; }
  h3 { font-size: 15.5px; color: #0f172a; margin: 18px 0 8px; font-weight: 600; }
  p { margin: 0 0 10px; }
  ul, ol { margin: 0 0 12px; padding-left: 22px; }
  li { margin-bottom: 4px; }
  table { width: 100%; border-collapse: collapse; margin: 14px 0; font-size: 13.5px; }
  th, td { border: 1px solid #cbd5e1; padding: 7px 10px; text-align: left; vertical-align: top; }
  tr:first-child td, th { background: #eff6ff; font-weight: 600; color: #0f172a; }
</style>
</head>
<body>${bodyHtml || "<p>暂无预览内容</p>"}</body>
</html>`;
}

export const DocxStudioTab: React.FC<DocxStudioTabProps> = ({
  activeKb,
  onNotify,
  onDownloadBlob,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>("builtin-report");
  const [selectedDocName, setSelectedDocName] = useState<string | null>(null);
  const [docName, setDocName] = useState("");
  const [docIntent, setDocIntent] = useState("");
  const [replaceExisting, setReplaceExisting] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [feedback, setFeedback] = useState<{
    tone: "info" | "success" | "error";
    text: string;
  } | null>(null);

  const templatesQuery = useQuery({
    queryKey: ["docx-templates", activeKb],
    queryFn: () => apiClient.listDocxTemplates(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const documentsQuery = useQuery({
    queryKey: ["docx-documents", activeKb],
    queryFn: () => apiClient.listDocxDocuments(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const templates = templatesQuery.data?.templates ?? [];
  const activeTemplate = useMemo(
    () => templates.find((t) => t.id === selectedTemplateId) ?? templates[0] ?? null,
    [templates, selectedTemplateId],
  );

  const previewDocName = selectedDocName ?? documentsQuery.data?.documents[0]?.name ?? null;

  const previewQuery = useQuery({
    queryKey: ["docx-preview", activeKb, previewDocName],
    queryFn: () => apiClient.getDocxPreview(activeKb, previewDocName!),
    enabled: Boolean(activeKb && previewDocName),
    retry: false,
  });

  const handleUploadTemplate = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !activeKb) return;
    setUploading(true);
    setFeedback({ tone: "info", text: `正在解析模板 ${file.name}...` });
    try {
      const res = await apiClient.uploadDocxTemplate({
        kb: activeKb,
        file,
        name: file.name.replace(/\.docx$/i, ""),
      });
      setSelectedTemplateId(res.template.id);
      setFeedback({
        tone: "success",
        text: `模板「${res.template.name}」已上传（${
          res.template.placeholders.length > 0
            ? `识别到 ${res.template.placeholders.length} 个占位符`
            : `识别到 ${res.template.headings.length} 个章节样式`
        }）`,
      });
      onNotify({ title: `已上传 Word 模板：${res.template.name}`, tone: "success" });
      void templatesQuery.refetch();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setFeedback({ tone: "error", text: `上传模板失败：${msg}` });
      onNotify({ title: "上传模板失败", description: msg, tone: "error" });
    } finally {
      setUploading(false);
    }
  };

  const handleDeleteTemplate = async (templateId: string, label: string) => {
    if (!activeKb) return;
    try {
      await apiClient.deleteDocxTemplate(activeKb, templateId);
      if (selectedTemplateId === templateId) {
        setSelectedTemplateId("builtin-report");
      }
      onNotify({ title: `已删除模板：${label}`, tone: "info" });
      void templatesQuery.refetch();
    } catch (err) {
      onNotify({
        title: "删除模板失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const handleGenerate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeKb || !docName.trim() || !docIntent.trim()) return;
    setGenerating(true);
    setFeedback({
      tone: "info",
      text: `正在基于知识库与模板「${activeTemplate?.name || "内置标准报告模板"}」生成 Word 文档，请稍候...`,
    });
    try {
      const res = await apiClient.generateDocxDocument({
        kb: activeKb,
        name: docName.trim(),
        intent: docIntent.trim(),
        template_id: activeTemplate?.id ?? "builtin-report",
        replace: replaceExisting,
      });
      setSelectedDocName(res.document.name);
      setDocName("");
      setDocIntent("");
      setFeedback({ tone: "success", text: `已生成 Word 文档：${res.document.name}.docx` });
      onNotify({ title: `已生成文档：${res.document.name}.docx`, tone: "success" });
      void documentsQuery.refetch();
      void previewQuery.refetch();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setFeedback({ tone: "error", text: `生成文档失败：${msg}` });
      onNotify({ title: "生成文档失败", description: msg, tone: "error" });
    } finally {
      setGenerating(false);
    }
  };

  const handleDownload = async () => {
    const preview = previewQuery.data;
    if (!activeKb || !preview || preview.name !== previewDocName || previewQuery.isError) return;
    setDownloading(true);
    try {
      const blob = await apiClient.downloadDocxDocument(activeKb, preview.name, preview.content_version);
      onDownloadBlob(blob, `${previewDocName}.docx`);
      onNotify({ title: `已导出 ${previewDocName}.docx`, tone: "success" });
    } catch (err) {
      onNotify({
        title: "导出 .docx 失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setDownloading(false);
    }
  };

  const previewSrcDoc = useMemo(
    () =>
      previewQuery.data
        ? wrapDocxPreviewHtml(previewQuery.data.preview_html, previewQuery.data.title)
        : "",
    [previewQuery.data],
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 lg:flex-row">
      <div className="flex w-full shrink-0 flex-col gap-4 overflow-y-auto lg:w-88">
        {/* Template Upload & Selector */}
        <Card padding="md" className="space-y-3 text-sm">
          <CardHeader
            title="Word 模板（.docx）"
            subtitle="上传企业/学术/项目 .docx 模板，保留页眉页脚与标题样式"
            actions={
              <Button
                variant="secondary"
                size="xs"
                loading={uploading}
                disabled={!activeKb}
                icon={<Upload className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => fileInputRef.current?.click()}
              >
                上传模板
              </Button>
            }
          />
          <input
            ref={fileInputRef}
            type="file"
            accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            aria-label="上传 docx 模板文件"
            className="hidden"
            onChange={(e) => void handleUploadTemplate(e)}
          />

          <div className="space-y-1.5" role="radiogroup" aria-label="选择 Word 文档模板">
            {templates.map((tpl) => {
              const checked = (activeTemplate?.id ?? "builtin-report") === tpl.id;
              return (
                <div
                  key={tpl.id}
                  className={`flex items-center justify-between gap-2 rounded-xl border px-3 py-2 transition-colors ${
                    checked
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  <button
                    type="button"
                    role="radio"
                    aria-checked={checked}
                    onClick={() => setSelectedTemplateId(tpl.id)}
                    className="flex min-w-0 flex-1 cursor-pointer flex-col items-start text-left"
                  >
                    <span className="truncate text-xs font-semibold">{tpl.name}</span>
                    <span className="truncate text-[11px] opacity-80">
                      {tpl.placeholders.length > 0
                        ? `占位符模式 · ${tpl.placeholders.length} 项`
                        : tpl.headings.length > 0
                          ? `样式大纲模式 · ${tpl.headings.length} 章节`
                          : "通用样式模板"}
                    </span>
                  </button>
                  {!tpl.builtin && (
                    <button
                      type="button"
                      aria-label={`删除模板 ${tpl.name}`}
                      onClick={() => void handleDeleteTemplate(tpl.id, tpl.name)}
                      className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--status-error)]"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  )}
                </div>
              );
            })}
          </div>

          {activeTemplate && (activeTemplate.placeholders.length > 0 || activeTemplate.headings.length > 0) && (
            <div className="rounded-xl bg-[var(--bg-elevated)]/70 p-2.5 text-xs text-[var(--text-muted)]">
              {activeTemplate.placeholders.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1">
                  <span className="font-medium text-[var(--text-secondary)]">识别占位符：</span>
                  {activeTemplate.placeholders.slice(0, 6).map((ph) => (
                    <Badge key={ph} tone="neutral" className="font-mono">
                      {`{{${ph}}}`}
                    </Badge>
                  ))}
                </div>
              ) : (
                <div className="truncate">
                  <span className="font-medium text-[var(--text-secondary)]">模板大纲：</span>
                  {activeTemplate.headings.slice(0, 4).join(" / ")}
                </div>
              )}
            </div>
          )}
        </Card>

        {/* Generate Form */}
        <Card padding="md">
          <form onSubmit={(e) => void handleGenerate(e)} className="space-y-3 text-sm">
            <CardHeader title="按模板生成文档" subtitle="基于知识库内容自动撰写并套用模板" />
            <div>
              <label htmlFor="docx-name-input" className="mb-1 block text-sm font-medium">
                文档名称
              </label>
              <input
                id="docx-name-input"
                type="text"
                required
                value={docName}
                onChange={(e) => setDocName(e.target.value)}
                placeholder="如 quarterly-analysis"
                className="ukb-field min-h-9 w-full rounded-[10px] px-3 py-2 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
            </div>
            <div>
              <label htmlFor="docx-intent-input" className="mb-1 block text-sm font-medium">
                写作意图与内容要求
              </label>
              <textarea
                id="docx-intent-input"
                rows={3}
                required
                value={docIntent}
                onChange={(e) => setDocIntent(e.target.value)}
                placeholder="说明文档用途、受众对象、重点分析维度与需要包含的数据或表格..."
                className="ukb-field w-full rounded-[10px] p-3 text-sm leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
            </div>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-secondary)]">
              <input
                type="checkbox"
                checked={replaceExisting}
                onChange={(e) => setReplaceExisting(e.target.checked)}
                className="rounded border-[var(--border-strong)]"
              />
              <span>同名文档已存在时直接覆盖</span>
            </label>
            <Button
              type="submit"
              variant="primary"
              size="sm"
              className="w-full"
              loading={generating}
              disabled={!activeKb}
            >
              {generating ? "生成 Word 文档中..." : "生成 Word 文档"}
            </Button>

            {feedback && (
              <div
                role="status"
                data-testid="docx-feedback-banner"
                className={`flex items-start gap-2 rounded-xl border px-3 py-2 text-xs leading-relaxed ${
                  feedback.tone === "error"
                    ? "border-[var(--status-error)]/30 bg-[var(--status-error)]/10 text-[var(--status-error)]"
                    : feedback.tone === "success"
                      ? "border-[var(--status-repaired)]/30 bg-[var(--status-repaired)]/10 text-[var(--status-repaired)]"
                      : "border-[var(--accent)]/30 bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                }`}
              >
                {feedback.tone === "error" ? (
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                ) : (
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                )}
                <span>{feedback.text}</span>
              </div>
            )}
          </form>
        </Card>

        {/* Generated Documents List */}
        <Card padding="sm" className="flex min-h-[140px] flex-1 flex-col overflow-hidden">
          <div className="mb-2 flex items-center justify-between px-1 text-sm font-semibold text-[var(--text-primary)]">
            <span>文档画廊</span>
            <Badge tone="accent">{documentsQuery.data?.documents.length ?? 0}</Badge>
          </div>
          <div className="flex-1 overflow-y-auto">
            {(documentsQuery.data?.documents ?? []).length === 0 ? (
              <p className="p-2 text-sm text-[var(--text-muted)]">暂无已生成的 Word 文档</p>
            ) : (
              <div className="space-y-1">
                {documentsQuery.data?.documents.map((doc) => {
                  const active = previewDocName === doc.name;
                  return (
                    <button
                      key={doc.name}
                      type="button"
                      onClick={() => setSelectedDocName(doc.name)}
                      className={`flex min-h-9 w-full cursor-pointer items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-sm transition-colors ${
                        active
                          ? "bg-[var(--accent-soft)] font-medium text-[var(--accent-text-soft)]"
                          : "font-normal text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <FileText className="h-4 w-4 shrink-0 opacity-75" aria-hidden="true" />
                        <span className="truncate">{doc.title || doc.name}</span>
                      </span>
                      <span className="shrink-0 font-mono text-[11px] opacity-70">.docx</span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </Card>
      </div>

      {/* Right Preview Pane */}
      <Card padding="none" className="flex min-h-[420px] min-w-0 flex-1 flex-col overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-divider)] bg-[var(--bg-elevated)]/35 px-4 py-2.5">
          <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
            <span>Word 文档实时预览</span>
            {previewDocName && <Badge tone="accent">{previewDocName}.docx</Badge>}
            {previewQuery.data?.template_name && (
              <span className="hidden text-xs font-normal text-[var(--text-muted)] xl:inline">
                模板：{previewQuery.data.template_name}
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            {previewDocName && (
              <>
                <Button
                  variant="secondary"
                  size="xs"
                  loading={downloading}
                  disabled={!previewQuery.data?.content_version || previewQuery.isError}
                  icon={<Download className="h-3.5 w-3.5" aria-hidden="true" />}
                  onClick={() => void handleDownload()}
                >
                  导出 .docx
                </Button>
                <button
                  type="button"
                  onClick={() => void previewQuery.refetch()}
                  aria-label="刷新文档预览"
                  className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                >
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                </button>
              </>
            )}
          </div>
        </div>

        <div className="flex flex-1 items-stretch justify-center overflow-auto bg-[var(--bg-elevated)]/35 p-4">
          {!previewDocName ? (
            <div className="flex flex-1 items-center justify-center">
              <EmptyState
                compact
                icon={<FileText className="h-5 w-5" aria-hidden="true" />}
                title="上传 .docx 模板或直接使用内置模板生成文档"
                description="支持自动识别 {{占位符}} 与原有标题样式，完整保留模板的页眉、页脚、字体与版式，生成后可直接预览并导出 .docx。"
              />
            </div>
          ) : previewQuery.isLoading ? (
            <div className="flex w-full items-center justify-center p-8">
              <SkeletonBlock lines={8} />
            </div>
          ) : previewQuery.isError ? (
            <div className="flex flex-1 items-center justify-center">
              <EmptyState
                compact
                icon={<FileText className="h-5 w-5" aria-hidden="true" />}
                title="加载文档预览失败"
                description={
                  previewQuery.error instanceof Error
                    ? previewQuery.error.message
                    : "无法读取文档预览，请点击右上角刷新重试。"
                }
              />
            </div>
          ) : (
            <div className="flex h-full w-full max-w-[840px] overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-white shadow-sm">
              <iframe
                title={`Word 文档预览：${previewDocName}`}
                srcDoc={previewSrcDoc}
                sandbox=""
                className="h-full w-full border-0 bg-white"
              />
            </div>
          )}
        </div>
      </Card>
    </div>
  );
};
