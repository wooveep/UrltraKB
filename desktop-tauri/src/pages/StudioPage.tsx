import React, { useRef, useState } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  Eye,
  FileText,
  Layers,
  Maximize2,
  Monitor,
  Package,
  Presentation,
  RefreshCw,
  Sparkles,
  Tablet,
} from "lucide-react";
import { apiClient } from "../api/client";
import { exportOfficeFile, triggerBlobDownload } from "../api/officeExport";
import { isTauriRuntime } from "../api/tauriBridge";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import { DeckPreviewFrame } from "../components/studio/DeckPreviewFrame";
import { DocxStudioTab } from "../components/studio/DocxStudioTab";
import { Badge, Button, Card, CardHeader, EmptyState, SkeletonBlock } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

export interface DeckThemeOption {
  id: string;
  label: string;
  tagline: string;
  swatch: string;
  accent: string;
}

export const DECK_THEME_OPTIONS: DeckThemeOption[] = [
  {
    id: "ultrakb-deck-business",
    label: "清爽商务",
    tagline: "浅色蓝白 · 汇报/专题评审",
    swatch: "#f8fafc",
    accent: "#2563eb",
  },
  {
    id: "ultrakb-deck-editorial",
    label: "暖白杂志",
    tagline: "衬线编辑 · 深度专题分享",
    swatch: "#f3eee1",
    accent: "#a4341c",
  },
  {
    id: "ultrakb-deck-neon",
    label: "暗黑霓虹",
    tagline: "深色玻璃 · 科技发布演示",
    swatch: "#080b11",
    accent: "#2dd4bf",
  },
];

export interface SkillPresetTemplate {
  name: string;
  label: string;
  summary: string;
  intent: string;
}

export const SKILL_PRESET_TEMPLATES: SkillPresetTemplate[] = [
  {
    name: "domain-qa-advisor",
    label: "领域决策顾问",
    summary: "通用专业问答、方案判断与结论推演（不限学科）",
    intent:
      "作为该知识库所属领域的资深专家顾问，在用户提出专业咨询、方案选型、策略判断或疑难分析时触发。严格依据知识库事实，按「核心结论 → 关键推理与依据 → 适用条件与风险边界 → 原文参考」给出可直接落地的清晰建议。",
  },
  {
    name: "comparative-analyst",
    label: "横向对比分析",
    summary: "多方案、多方法、多观点或竞品/政策的结构化对比",
    intent:
      "当用户需要对比知识库中的多个方案、方法、理论、产品或政策时触发。提炼核心比较维度，输出结构化对比矩阵、各自优缺点、适用前提与选型建议，严禁编造知识库中未出现的指标或结论。",
  },
  {
    name: "compliance-spec-checker",
    label: "条款核查比对",
    summary: "对照需求清单、标准规范或合同/评审条款逐项核验",
    intent:
      "面向方案评审、标准合规与需求核对场景。接收用户给出的检查清单、约束条件或评审条目后，逐项检索知识库核实支持情况，输出结构化核验表（核查项 / 结论：符合·部分符合·缺口 / 说明与风险 / 依据出处）。",
  },
  {
    name: "sop-troubleshooting-guide",
    label: "流程与排障手册",
    summary: "将规范文档提炼为分步骤操作清单与异常排查指南",
    intent:
      "面向一线执行、实验操作或运维支持场景，将知识库中的操作流程、方法规范与常见问题整理为按优先级排序的执行步骤、关键检查点、常见误区与异常处理建议。",
  },
  {
    name: "topic-onboarding-mentor",
    label: "专题速成导师",
    summary: "把长篇资料拆解为学习路线、核心概念脉络与高频 Q&A",
    intent:
      "面向新成员培训、跨学科快速入门或对外讲解场景，将知识库中的长篇资料提炼为循序渐进的学习路径、核心概念关系与高频问答话术，表达自然通俗，避免生硬罗列文档目录。",
  },
];

interface InlineFeedback {
  tone: "info" | "success" | "error";
  text: string;
}

function formatStudioError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  if (raw.includes("RateLimitError") || raw.includes("429")) {
    return "模型接口触发限流（RateLimitError），请稍后重试、降低并发或在「设置 → 模型」中切换可用模型。";
  }
  if (raw.includes("409") || raw.includes("already exists")) {
    return "同名产物已存在，请勾选「覆盖同名旧版本」或更换名称后重试。";
  }
  return raw;
}

export const StudioPage: React.FC = () => {
  const { activeKb, connection, pushToast } = useAppStore();
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [selectedDeck, setSelectedDeck] = useState<string | null>(null);
  const [selectedDeckSkill, setSelectedDeckSkill] = useState<string>(DECK_THEME_OPTIONS[0].id);
  const [viewport, setViewport] = useState<"desktop" | "tablet">("desktop");
  const [iframeKey, setIframeKey] = useState(0);
  const [deckName, setDeckName] = useState("");
  const [deckIntent, setDeckIntent] = useState("");
  const [deckReplace, setDeckReplace] = useState(true);
  const [skillName, setSkillName] = useState("");
  const [skillIntent, setSkillIntent] = useState("");
  const [skillReplace, setSkillReplace] = useState(true);
  const [selectedSkill, setSelectedSkill] = useState<string | null>(null);
  const [deckBusy, setDeckBusy] = useState(false);
  const [exportingPptx, setExportingPptx] = useState(false);
  const [skillBusy, setSkillBusy] = useState(false);
  const [downloadingSkill, setDownloadingSkill] = useState<string | null>(null);
  const [deckFeedback, setDeckFeedback] = useState<InlineFeedback | null>(null);
  const [skillFeedback, setSkillFeedback] = useState<InlineFeedback | null>(null);

  const decksQuery = useQuery({
    queryKey: ["decks", activeKb],
    queryFn: () => apiClient.listDecks(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const skillsQuery = useQuery({
    queryKey: ["skills", activeKb],
    queryFn: () => apiClient.listSkills(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const previewDeckName = selectedDeck ?? decksQuery.data?.decks[0]?.name ?? null;
  const previewSkillName = selectedSkill ?? skillsQuery.data?.skills[0]?.name ?? null;

  const deckHtmlQuery = useQuery({
    queryKey: ["deck-html", activeKb, previewDeckName, iframeKey],
    queryFn: () => apiClient.getDeckHtml(activeKb, previewDeckName!),
    enabled: Boolean(activeKb && previewDeckName),
    retry: false,
  });

  const skillContentQuery = useQuery({
    queryKey: ["skill-content", activeKb, previewSkillName],
    queryFn: () => apiClient.getSkillContent(activeKb, previewSkillName!),
    enabled: Boolean(activeKb && previewSkillName),
    retry: false,
  });

  const handleCreateDeck = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeKb || !deckName.trim() || !deckIntent.trim()) return;
    setDeckBusy(true);
    setDeckFeedback({ tone: "info", text: `正在编译生成幻灯片「${deckName.trim()}」，通常需要 30–90 秒...` });
    try {
      const res = await apiClient.createDeck({
        kb: activeKb,
        name: deckName.trim(),
        intent: deckIntent.trim(),
        skill_name: selectedDeckSkill,
        replace: deckReplace,
      });
      setSelectedDeck(res.name);
      setDeckName("");
      setDeckIntent("");
      setDeckFeedback({ tone: "success", text: `已生成幻灯片 Deck：${res.name}` });
      pushToast({ title: `已生成幻灯片 Deck：${res.name}`, tone: "success" });
      void decksQuery.refetch();
    } catch (err) {
      const msg = formatStudioError(err);
      setDeckFeedback({ tone: "error", text: msg });
      pushToast({ title: "生成 Deck 失败", description: msg, tone: "error" });
    } finally {
      setDeckBusy(false);
    }
  };

  const handleCreateSkill = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeKb || !skillName.trim() || !skillIntent.trim()) return;
    setSkillBusy(true);
    setSkillFeedback({
      tone: "info",
      text: `正在检索知识库并编译 Skill「${skillName.trim()}」，请稍候（通常需要 30–90 秒）...`,
    });
    try {
      const res = await apiClient.createSkill({
        kb: activeKb,
        name: skillName.trim(),
        intent: skillIntent.trim(),
        replace: skillReplace,
      });
      setSelectedSkill(res.name);
      setSkillName("");
      setSkillIntent("");
      setSkillFeedback({ tone: "success", text: `已成功构建 Skill 技能包：${res.name}` });
      pushToast({ title: `已构建 Skill：${res.name}`, tone: "success" });
      void skillsQuery.refetch();
    } catch (err) {
      const msg = formatStudioError(err);
      setSkillFeedback({ tone: "error", text: msg });
      pushToast({ title: "构建 Skill 失败", description: msg, tone: "error" });
    } finally {
      setSkillBusy(false);
    }
  };

  const handleFullscreenDeck = async () => {
    const iframe = iframeRef.current;
    if (!iframe || typeof iframe.requestFullscreen !== "function") {
      pushToast({
        title: "当前窗口不支持直接全屏，可导出 HTML 后在浏览器中按 F 全屏演示",
        tone: "info",
      });
      return;
    }
    try {
      await iframe.requestFullscreen();
    } catch {
      pushToast({
        title: "浏览器限制了全屏请求，请导出 HTML 后打开演示",
        tone: "info",
      });
    }
  };

  const handleExportDeckHtml = () => {
    if (!previewDeckName || !deckHtmlQuery.data) return;
    const blob = new Blob([deckHtmlQuery.data], { type: "text/html;charset=utf-8" });
    triggerBlobDownload(blob, `${previewDeckName}.html`);
    pushToast({ title: `已导出 ${previewDeckName}.html`, tone: "success" });
  };

  const handleExportDeckPptx = async () => {
    if (!activeKb || !previewDeckName) return;
    setExportingPptx(true);
    try {
      const name = await exportOfficeFile({ kb: activeKb, name: previewDeckName, format: "pptx" });
      if (name) pushToast({ title: `已导出 ${name}`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "导出 PPTX 失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setExportingPptx(false);
    }
  };

  const handleDownloadSkillZip = async (name: string) => {
    if (!activeKb) return;
    setDownloadingSkill(name);
    try {
      const blob = await apiClient.downloadSkillArchive(activeKb, name);
      triggerBlobDownload(blob, `${name}.zip`);
      pushToast({ title: `已导出 ${name}.zip`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "导出 Skill 归档包失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setDownloadingSkill((prev) => (prev === name ? null : prev));
    }
  };

  const handleApplySkillPreset = (preset: SkillPresetTemplate) => {
    setSkillName(preset.name);
    setSkillIntent(preset.intent);
    setSkillFeedback(null);
  };

  const renderFeedbackBanner = (fb: InlineFeedback | null, testId: string) => {
    if (!fb) return null;
    return (
      <div
        role="status"
        data-testid={testId}
        className={`flex items-start gap-2 rounded-xl border px-3 py-2 text-xs leading-relaxed ${
          fb.tone === "error"
            ? "border-[var(--status-error)]/30 bg-[var(--status-error)]/10 text-[var(--status-error)]"
            : fb.tone === "success"
              ? "border-[var(--status-repaired)]/30 bg-[var(--status-repaired)]/10 text-[var(--status-repaired)]"
              : "border-[var(--accent)]/30 bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
        }`}
      >
        {fb.tone === "error" ? (
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        ) : (
          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        )}
        <span>{fb.text}</span>
      </div>
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden p-6">
      <div className="mx-auto flex h-full w-full max-w-6xl flex-col space-y-5">
        <Tabs.Root defaultValue="deck" className="flex min-h-0 flex-1 flex-col space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h1 className="text-[1.375rem] font-semibold tracking-[-0.015em] text-[var(--text-primary)]">
                创作工坊
              </h1>
              <p className="mt-1 text-sm font-normal text-[var(--text-muted)]">
                将知识库沉淀一键编排为 HTML 幻灯片 Deck、按模板定制的 Word 文档或通用 Agent Skill 技能包
              </p>
            </div>

            <Tabs.List className="inline-flex rounded-[9px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-1 text-sm">
              <Tabs.Trigger
                value="deck"
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-[6px] px-3.5 py-1.5 font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--bg-surface)] data-[state=active]:text-[var(--text-primary)] data-[state=active]:shadow-[var(--shadow-xs)]"
              >
                <Presentation className="h-4 w-4" aria-hidden="true" />
                Deck 幻灯片
              </Tabs.Trigger>
              <Tabs.Trigger
                value="docx"
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-[6px] px-3.5 py-1.5 font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--bg-surface)] data-[state=active]:text-[var(--text-primary)] data-[state=active]:shadow-[var(--shadow-xs)]"
              >
                <FileText className="h-4 w-4" aria-hidden="true" />
                文档 Word
              </Tabs.Trigger>
              <Tabs.Trigger
                value="skill"
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-[6px] px-3.5 py-1.5 font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--bg-surface)] data-[state=active]:text-[var(--text-primary)] data-[state=active]:shadow-[var(--shadow-xs)]"
              >
                <Layers className="h-4 w-4" aria-hidden="true" />
                Skill 技能画廊
              </Tabs.Trigger>
            </Tabs.List>
          </div>

          {/* Deck Studio */}
          <Tabs.Content value="deck" className="flex min-h-0 flex-1 flex-col gap-4 lg:flex-row">
            <div className="flex w-full shrink-0 flex-col gap-4 lg:w-84">
              <Card padding="md">
                <form onSubmit={(e) => void handleCreateDeck(e)} className="space-y-3.5 text-sm">
                  <CardHeader title="生成新 Deck" subtitle="选择视觉风格并描述演示主题与受众" />

                  <div>
                    <span className="mb-1.5 block text-sm font-medium">视觉风格</span>
                    <div
                      role="radiogroup"
                      aria-label="幻灯片视觉风格"
                      className="grid grid-cols-3 gap-1.5"
                    >
                      {DECK_THEME_OPTIONS.map((theme) => {
                        const checked = selectedDeckSkill === theme.id;
                        return (
                          <button
                            key={theme.id}
                            type="button"
                            role="radio"
                            aria-checked={checked}
                            title={theme.tagline}
                            onClick={() => setSelectedDeckSkill(theme.id)}
                            className={`flex cursor-pointer flex-col items-start gap-1 rounded-[10px] border p-2 text-left transition-colors ${
                              checked
                                ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                                : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                            }`}
                          >
                            <span className="flex items-center gap-1.5">
                              <span
                                className="inline-flex h-3.5 w-5 items-center justify-end overflow-hidden rounded border border-black/15"
                                style={{ backgroundColor: theme.swatch }}
                                aria-hidden="true"
                              >
                                <span
                                  className="h-full w-1.5"
                                  style={{ backgroundColor: theme.accent }}
                                />
                              </span>
                              <span className="text-xs font-semibold">{theme.label}</span>
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div>
                    <label htmlFor="deck-name-input" className="mb-1.5 block text-sm font-medium">
                      Deck 名称
                    </label>
                    <input
                      id="deck-name-input"
                      type="text"
                      required
                      value={deckName}
                      onChange={(e) => setDeckName(e.target.value)}
                      placeholder="如 季度复盘 2026"
                      className="ukb-field min-h-9 w-full rounded-[10px] px-3 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="deck-intent-input"
                      className="mb-1.5 block text-sm font-medium"
                    >
                      演示意图与大纲
                    </label>
                    <textarea
                      id="deck-intent-input"
                      rows={3}
                      required
                      value={deckIntent}
                      onChange={(e) => setDeckIntent(e.target.value)}
                      placeholder="说明受众背景、核心结论与页数节奏（如：面向决策层的 10 页专题汇报）..."
                      className="ukb-field w-full rounded-[10px] p-3 text-sm leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                    />
                  </div>
                  <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-secondary)]">
                    <input
                      type="checkbox"
                      checked={deckReplace}
                      onChange={(e) => setDeckReplace(e.target.checked)}
                      className="rounded border-[var(--border-strong)]"
                    />
                    <span>覆盖同名旧版本</span>
                  </label>
                  <Button
                    type="submit"
                    variant="primary"
                    size="sm"
                    className="w-full"
                    loading={deckBusy}
                    disabled={!activeKb}
                  >
                    {deckBusy ? "编译生成中..." : "生成幻灯片"}
                  </Button>
                  {renderFeedbackBanner(deckFeedback, "deck-feedback-banner")}
                </form>
              </Card>

              <Card padding="sm" className="flex min-h-0 flex-1 flex-col overflow-hidden">
                <div className="mb-2 flex items-center justify-between px-1 text-sm font-semibold text-[var(--text-primary)]">
                  <span>Deck 画廊</span>
                  <Badge tone="accent">{decksQuery.data?.decks.length ?? 0}</Badge>
                </div>
                <div className="flex-1 overflow-y-auto">
                  {(decksQuery.data?.decks ?? []).length === 0 ? (
                    <p className="p-2 text-sm text-[var(--text-muted)]">暂无已生成的幻灯片</p>
                  ) : (
                    <div className="space-y-1">
                      {decksQuery.data?.decks.map((d) => {
                        const active = previewDeckName === d.name;
                        return (
                          <button
                            key={d.name}
                            type="button"
                            onClick={() => setSelectedDeck(d.name)}
                            className={`flex min-h-9 w-full cursor-pointer items-center gap-2 truncate rounded-xl px-3 py-2 text-left text-sm transition-colors ${
                              active
                                ? "bg-[var(--accent-soft)] font-medium text-[var(--accent-text-soft)]"
                                : "font-normal text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                            }`}
                          >
                            <Presentation
                              className="h-4 w-4 shrink-0 opacity-75"
                              aria-hidden="true"
                            />
                            <span className="truncate">{d.name}</span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              </Card>
            </div>

            <Card
              padding="none"
              className="flex min-h-[420px] min-w-0 flex-1 flex-col overflow-hidden"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-divider)] bg-[var(--bg-elevated)]/35 px-4 py-2.5">
                <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                  <span>实时沙箱预览</span>
                  {previewDeckName && <Badge tone="accent">{previewDeckName}</Badge>}
                  <span className="hidden text-xs font-normal text-[var(--text-muted)] xl:inline">
                    ← / → 翻页 · F 全屏 · P 打印 PDF
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <div
                    role="group"
                    aria-label="预览视口尺寸"
                    className="inline-flex rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-0.5 text-[0.8125rem]"
                  >
                    <button
                      type="button"
                      onClick={() => setViewport("desktop")}
                      aria-pressed={viewport === "desktop"}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-3 py-1 font-medium transition-colors ${
                        viewport === "desktop"
                          ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                          : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <Monitor className="h-3.5 w-3.5" aria-hidden="true" />
                      桌面端
                    </button>
                    <button
                      type="button"
                      onClick={() => setViewport("tablet")}
                      aria-pressed={viewport === "tablet"}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-3 py-1 font-medium transition-colors ${
                        viewport === "tablet"
                          ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                          : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <Tablet className="h-3.5 w-3.5" aria-hidden="true" />
                      平板
                    </button>
                  </div>

                  {previewDeckName && deckHtmlQuery.data && (
                    <>
                      <Button
                        variant="secondary"
                        size="xs"
                        icon={<Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />}
                        onClick={() => void handleFullscreenDeck()}
                      >
                        全屏演示
                      </Button>
                      <Button
                        variant="secondary"
                        size="xs"
                        icon={<Download className="h-3.5 w-3.5" aria-hidden="true" />}
                        onClick={handleExportDeckHtml}
                      >
                        导出 HTML
                      </Button>
                    </>
                  )}

                  {previewDeckName && (
                    <Button
                      variant="secondary"
                      size="xs"
                      loading={exportingPptx}
                      icon={<Download className="h-3.5 w-3.5" aria-hidden="true" />}
                      onClick={() => void handleExportDeckPptx()}
                    >
                      导出 PPTX
                    </Button>
                  )}

                  {previewDeckName && (
                    <button
                      type="button"
                      onClick={() => setIframeKey((k) => k + 1)}
                      aria-label="刷新幻灯片预览"
                      className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                    >
                      <RefreshCw className="h-4 w-4" aria-hidden="true" />
                    </button>
                  )}
                </div>
              </div>

              <div className="flex flex-1 items-stretch justify-center overflow-auto bg-[var(--bg-elevated)]/35 p-4">
                {!previewDeckName ? (
                  <div className="flex flex-1 items-center justify-center">
                    <EmptyState
                      compact
                      icon={<Presentation className="h-5 w-5" aria-hidden="true" />}
                      title="选择或生成一个幻灯片 Deck"
                      description="支持清爽商务、暖白杂志、暗黑霓虹三种内置主题，生成单文件 HTML，可直接全屏演示或导出打印为 PDF。"
                    />
                  </div>
                ) : deckHtmlQuery.isLoading ? (
                  <div className="flex w-full items-center justify-center p-8">
                    <SkeletonBlock lines={8} />
                  </div>
                ) : deckHtmlQuery.isError ? (
                  <div className="flex flex-1 items-center justify-center">
                    <EmptyState
                      compact
                      icon={<Presentation className="h-5 w-5" aria-hidden="true" />}
                      title="加载幻灯片预览失败"
                      description={
                        deckHtmlQuery.error instanceof Error
                          ? deckHtmlQuery.error.message
                          : "无法读取 Deck HTML 文件，请点击右上角刷新重试。"
                      }
                    />
                  </div>
                ) : (
                  <div
                    className={`flex h-full overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-white shadow-sm transition-[width] duration-200 ${
                      viewport === "tablet" ? "w-[768px] max-w-full" : "w-full"
                    }`}
                  >
                    <DeckPreviewFrame
                      frameRef={iframeRef}
                      key={`${activeKb}:${previewDeckName}:${iframeKey}:${connection?.baseUrl}`}
                      title={`Deck 幻灯片沙箱预览：${previewDeckName}`}
                      html={deckHtmlQuery.data ?? ""}
                      baseUrl={isTauriRuntime() ? connection?.baseUrl : undefined}
                    />
                  </div>
                )}
              </div>
            </Card>
          </Tabs.Content>

          {/* Word DOCX Document Studio */}
          <Tabs.Content value="docx" className="flex min-h-0 flex-1 flex-col">
            <DocxStudioTab activeKb={activeKb} onNotify={pushToast} />
          </Tabs.Content>

          {/* Skill Gallery */}
          <Tabs.Content
            value="skill"
            className="grid min-h-0 flex-1 grid-cols-1 gap-5 overflow-y-auto lg:grid-cols-5"
          >
            <Card padding="lg" className="h-fit space-y-4 lg:col-span-2">
              <form onSubmit={(e) => void handleCreateSkill(e)} className="space-y-4 text-sm">
                <CardHeader
                  title="构建新 Agent Skill"
                  subtitle="点选通用技能模板一键填入，适用于任意学科与业务知识库"
                  icon={<Layers className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />}
                />

                <div>
                  <div className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-[var(--text-muted)]">
                    <Sparkles className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                    <span>通用实用模板（不限学科，点击一键填入）</span>
                  </div>
                  <div className="flex flex-wrap gap-1.5" aria-label="推荐 Skill 场景模板">
                    {SKILL_PRESET_TEMPLATES.map((preset) => {
                      const active = skillName === preset.name;
                      return (
                        <button
                          key={preset.name}
                          type="button"
                          title={preset.summary}
                          onClick={() => handleApplySkillPreset(preset)}
                          className={`inline-flex cursor-pointer items-center rounded-full border px-2.5 py-1 text-xs font-medium transition-colors ${
                            active
                              ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                              : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                          }`}
                        >
                          {preset.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <label htmlFor="skill-name-input" className="mb-1.5 block font-medium">
                    Skill 名称
                  </label>
                  <input
                    id="skill-name-input"
                    type="text"
                    required
                    value={skillName}
                    onChange={(e) => setSkillName(e.target.value)}
                    placeholder="如 domain-qa-advisor"
                    className="ukb-field min-h-9 w-full rounded-[10px] px-3 py-2 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                </div>
                <div>
                  <label htmlFor="skill-intent-input" className="mb-1.5 block font-medium">
                    触发场景与工作流要求
                  </label>
                  <textarea
                    id="skill-intent-input"
                    rows={5}
                    required
                    value={skillIntent}
                    onChange={(e) => setSkillIntent(e.target.value)}
                    placeholder="描述该 Skill 面向的任务、输出规范与知识引用要求..."
                    className="ukb-field w-full rounded-[10px] p-3 text-sm leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                </div>
                <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-secondary)]">
                  <input
                    type="checkbox"
                    checked={skillReplace}
                    onChange={(e) => setSkillReplace(e.target.checked)}
                    className="rounded border-[var(--border-strong)]"
                  />
                  <span>覆盖同名旧版本</span>
                </label>
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  className="w-full"
                  loading={skillBusy}
                  disabled={!activeKb}
                >
                  {skillBusy ? "构建中..." : "构建 Skill 技能包"}
                </Button>
                {renderFeedbackBanner(skillFeedback, "skill-feedback-banner")}
              </form>
            </Card>

            <div className="space-y-4 lg:col-span-3">
              <Card padding="lg" className="h-fit space-y-4">
                <CardHeader
                  title="Skill 卡片画廊与导出"
                  subtitle="支持在线预览 SKILL.md，一键导出标准 ZIP 用于 Claude Code / Codex / OpenAI Agents"
                  icon={<Package className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                  actions={<Badge tone="accent">{skillsQuery.data?.skills.length ?? 0} 项</Badge>}
                />

                {(skillsQuery.data?.skills ?? []).length === 0 ? (
                  <EmptyState
                    compact
                    icon={<Package className="h-5 w-5" aria-hidden="true" />}
                    title="暂无已构建的 Skill"
                    description="可在左侧点选「领域决策顾问 / 横向对比分析 / 条款核查比对」等通用模板一键生成。"
                  />
                ) : (
                  <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                    {skillsQuery.data?.skills.map((s) => {
                      const active = previewSkillName === s.name;
                      return (
                        <div
                          key={s.name}
                          className={`ukb-card-interactive ukb-surface-transition flex flex-col justify-between gap-3.5 rounded-2xl border p-4 ${
                            active
                              ? "border-[var(--accent)] bg-[var(--accent-soft)]/30"
                              : "border-transparent"
                          }`}
                        >
                          <div>
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate font-mono text-sm font-semibold text-[var(--text-primary)]">
                                {s.name}
                              </span>
                              <Badge tone="repaired">SKILL</Badge>
                            </div>
                            <p className="mt-1 text-[0.8125rem] text-[var(--text-muted)]">
                              来源工作区：{activeKb}
                            </p>
                          </div>
                          <div className="flex items-center gap-2">
                            <Button
                              variant={active ? "subtle" : "secondary"}
                              size="xs"
                              className="flex-1"
                              icon={<Eye className="h-3.5 w-3.5" aria-hidden="true" />}
                              onClick={() => setSelectedSkill(s.name)}
                            >
                              预览说明
                            </Button>
                            <Button
                              variant="secondary"
                              size="xs"
                              className="flex-1"
                              loading={downloadingSkill === s.name}
                              icon={<Download className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />}
                              onClick={() => void handleDownloadSkillZip(s.name)}
                            >
                              导出 ZIP
                            </Button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </Card>

              {previewSkillName && (
                <Card padding="lg" className="space-y-3" data-testid="skill-preview-card">
                  <CardHeader
                    title={`SKILL.md 预览 · ${previewSkillName}`}
                    subtitle="生成的标准 Agent 技能指令与知识库触发规范"
                    icon={<Eye className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                  />
                  {skillContentQuery.isLoading ? (
                    <SkeletonBlock lines={6} />
                  ) : skillContentQuery.isError ? (
                    <p className="text-sm text-[var(--status-error)]">
                      {skillContentQuery.error instanceof Error
                        ? skillContentQuery.error.message
                        : "读取 SKILL.md 失败"}
                    </p>
                  ) : (
                    <div className="max-h-[420px] overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60 p-4">
                      <MarkdownRenderer
                        content={skillContentQuery.data?.content || ""}
                        kb={activeKb}
                        apiBaseUrl={connection?.baseUrl}
                      />
                    </div>
                  )}
                </Card>
              )}
            </div>
          </Tabs.Content>
        </Tabs.Root>
      </div>
    </div>
  );
};
