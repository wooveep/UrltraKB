import React, { useState } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import { useQuery } from "@tanstack/react-query";
import {
  Download,
  Monitor,
  Package,
  Presentation,
  RefreshCw,
  Sparkles,
  Tablet,
} from "lucide-react";
import { apiClient } from "../api/client";
import { buildAssetUrl } from "../api/tauriBridge";
import { Badge, Button, Card, CardHeader, EmptyState } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

export const StudioPage: React.FC = () => {
  const { activeKb, connection, pushToast } = useAppStore();
  const [selectedDeck, setSelectedDeck] = useState<string | null>(null);
  const [viewport, setViewport] = useState<"desktop" | "tablet">("desktop");
  const [iframeKey, setIframeKey] = useState(0);
  const [deckName, setDeckName] = useState("");
  const [deckIntent, setDeckIntent] = useState("");
  const [skillName, setSkillName] = useState("");
  const [skillIntent, setSkillIntent] = useState("");
  const [busy, setBusy] = useState(false);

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

  const handleCreateDeck = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeKb || !deckName.trim() || !deckIntent.trim()) return;
    setBusy(true);
    try {
      const res = await apiClient.createDeck({
        kb: activeKb,
        name: deckName.trim(),
        intent: deckIntent.trim(),
      });
      setSelectedDeck(res.name);
      setDeckName("");
      setDeckIntent("");
      pushToast({ title: `已生成幻灯片 Deck：${res.name}`, tone: "success" });
      void decksQuery.refetch();
    } catch (err) {
      pushToast({
        title: "生成 Deck 失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleCreateSkill = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeKb || !skillName.trim() || !skillIntent.trim()) return;
    setBusy(true);
    try {
      const res = await apiClient.createSkill({
        kb: activeKb,
        name: skillName.trim(),
        intent: skillIntent.trim(),
      });
      setSkillName("");
      setSkillIntent("");
      pushToast({ title: `已构建 Skill：${res.name}`, tone: "success" });
      void skillsQuery.refetch();
    } catch (err) {
      pushToast({
        title: "构建 Skill 失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setBusy(false);
    }
  };

  const previewDeckName = selectedDeck ?? decksQuery.data?.decks[0]?.name ?? null;
  const deckIframeUrl =
    previewDeckName && activeKb
      ? buildAssetUrl(
          `/api/v1/deck/${encodeURIComponent(previewDeckName)}`,
          { kb: activeKb },
          connection?.baseUrl,
        )
      : null;

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden p-6">
      <div className="mx-auto flex h-full w-full max-w-6xl flex-col space-y-5">
        <Tabs.Root defaultValue="deck" className="flex min-h-0 flex-1 flex-col space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h1 className="text-xl font-bold tracking-tight text-[var(--text-primary)]">
                创作工坊
              </h1>
              <p className="mt-1 text-xs text-[var(--text-muted)]">
                将知识库沉淀一键编排为交互式 HTML 幻灯片 Deck 或可复用 Agent Skill 技能包
              </p>
            </div>

            <Tabs.List className="inline-flex rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1 text-xs shadow-2xs">
              <Tabs.Trigger
                value="deck"
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--accent-soft)] data-[state=active]:font-semibold data-[state=active]:text-[var(--accent-text-soft)]"
              >
                <Presentation className="h-3.5 w-3.5" aria-hidden="true" />
                Deck 幻灯片
              </Tabs.Trigger>
              <Tabs.Trigger
                value="skill"
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--accent-soft)] data-[state=active]:font-semibold data-[state=active]:text-[var(--accent-text-soft)]"
              >
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                Skill 技能画廊
              </Tabs.Trigger>
            </Tabs.List>
          </div>

          {/* Deck Studio */}
          <Tabs.Content value="deck" className="flex min-h-0 flex-1 flex-col gap-4 lg:flex-row">
            <div className="flex w-full shrink-0 flex-col gap-4 lg:w-76">
              <Card padding="md">
                <form onSubmit={(e) => void handleCreateDeck(e)} className="space-y-3 text-xs">
                  <CardHeader title="生成新 Deck" subtitle="描述演示主题与目标受众" />
                  <div>
                    <label htmlFor="deck-name-input" className="mb-1 block text-[11px] font-medium">
                      Deck 名称
                    </label>
                    <input
                      id="deck-name-input"
                      type="text"
                      required
                      value={deckName}
                      onChange={(e) => setDeckName(e.target.value)}
                      placeholder="如 architecture-review"
                      className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3 py-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="deck-intent-input"
                      className="mb-1 block text-[11px] font-medium"
                    >
                      演示意图与大纲
                    </label>
                    <textarea
                      id="deck-intent-input"
                      rows={3}
                      required
                      value={deckIntent}
                      onChange={(e) => setDeckIntent(e.target.value)}
                      placeholder="说明受众背景、重点结论与页数节奏..."
                      className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 p-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                    />
                  </div>
                  <Button
                    type="submit"
                    variant="primary"
                    size="sm"
                    className="w-full"
                    loading={busy}
                    disabled={!activeKb}
                  >
                    {busy ? "编译生成中..." : "生成幻灯片"}
                  </Button>
                </form>
              </Card>

              <Card padding="sm" className="flex min-h-0 flex-1 flex-col overflow-hidden">
                <div className="mb-2 flex items-center justify-between px-1 text-xs font-semibold text-[var(--text-primary)]">
                  <span>Deck 画廊</span>
                  <Badge tone="accent">{decksQuery.data?.decks.length ?? 0}</Badge>
                </div>
                <div className="flex-1 overflow-y-auto">
                  {(decksQuery.data?.decks ?? []).length === 0 ? (
                    <p className="p-2 text-xs text-[var(--text-muted)]">暂无已生成的幻灯片</p>
                  ) : (
                    <div className="space-y-1">
                      {decksQuery.data?.decks.map((d) => {
                        const active = previewDeckName === d.name;
                        return (
                          <button
                            key={d.name}
                            type="button"
                            onClick={() => setSelectedDeck(d.name)}
                            className={`flex w-full cursor-pointer items-center gap-2 truncate rounded-xl px-3 py-2 text-left text-xs transition-colors ${
                              active
                                ? "bg-[var(--accent-soft)] font-semibold text-[var(--accent-text-soft)]"
                                : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                            }`}
                          >
                            <Presentation
                              className="h-3.5 w-3.5 shrink-0 opacity-75"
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
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 px-4 py-2.5">
                <div className="flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                  <span>实时沙箱预览</span>
                  {previewDeckName && <Badge tone="accent">{previewDeckName}</Badge>}
                </div>

                <div className="flex items-center gap-2">
                  <div
                    role="group"
                    aria-label="预览视口尺寸"
                    className="inline-flex rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-0.5 text-[11px]"
                  >
                    <button
                      type="button"
                      onClick={() => setViewport("desktop")}
                      aria-pressed={viewport === "desktop"}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 font-medium transition-colors ${
                        viewport === "desktop"
                          ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                          : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <Monitor className="h-3 w-3" aria-hidden="true" />
                      桌面端
                    </button>
                    <button
                      type="button"
                      onClick={() => setViewport("tablet")}
                      aria-pressed={viewport === "tablet"}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 font-medium transition-colors ${
                        viewport === "tablet"
                          ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                          : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <Tablet className="h-3 w-3" aria-hidden="true" />
                      平板
                    </button>
                  </div>

                  {deckIframeUrl && (
                    <button
                      type="button"
                      onClick={() => setIframeKey((k) => k + 1)}
                      aria-label="刷新幻灯片预览"
                      className="inline-flex h-7.5 w-7.5 cursor-pointer items-center justify-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                    >
                      <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  )}
                </div>
              </div>

              <div className="flex flex-1 items-stretch justify-center overflow-auto bg-[var(--bg-elevated)]/40 p-4">
                {deckIframeUrl ? (
                  <div
                    className={`flex h-full overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-white shadow-sm transition-[width] duration-200 ${
                      viewport === "tablet" ? "w-[768px] max-w-full" : "w-full"
                    }`}
                  >
                    <iframe
                      key={iframeKey}
                      title={`Deck 幻灯片沙箱预览：${previewDeckName}`}
                      src={deckIframeUrl}
                      sandbox="allow-scripts allow-same-origin"
                      className="h-full w-full border-0 bg-white"
                    />
                  </div>
                ) : (
                  <div className="flex flex-1 items-center justify-center">
                    <EmptyState
                      compact
                      icon={<Presentation className="h-5 w-5" aria-hidden="true" />}
                      title="选择或生成一个幻灯片 Deck"
                      description="生成的独立 HTML 幻灯片将通过 ultrakb-asset:// 安全沙箱直接预览。"
                    />
                  </div>
                )}
              </div>
            </Card>
          </Tabs.Content>

          {/* Skill Gallery */}
          <Tabs.Content
            value="skill"
            className="grid min-h-0 flex-1 grid-cols-1 gap-5 overflow-y-auto lg:grid-cols-5"
          >
            <Card padding="lg" className="h-fit lg:col-span-2">
              <form onSubmit={(e) => void handleCreateSkill(e)} className="space-y-3.5 text-xs">
                <CardHeader
                  title="构建新 Agent Skill"
                  subtitle="把知识库沉淀封装为标准可复用技能包"
                  icon={<Sparkles className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                />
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
                    placeholder="如 paper-reviewer"
                    className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3 py-2 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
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
                    className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 p-3 text-xs leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                </div>
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  className="w-full"
                  loading={busy}
                  disabled={!activeKb}
                >
                  {busy ? "构建中..." : "构建 Skill 技能包"}
                </Button>
              </form>
            </Card>

            <Card padding="lg" className="h-fit space-y-4 lg:col-span-3">
              <CardHeader
                title="Skill 卡片画廊与导出"
                subtitle="一键导出标准 ZIP 归档用于外部 AI Agent 运行时"
                icon={<Package className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                actions={<Badge tone="accent">{skillsQuery.data?.skills.length ?? 0} 项</Badge>}
              />

              {(skillsQuery.data?.skills ?? []).length === 0 ? (
                <EmptyState
                  compact
                  icon={<Package className="h-5 w-5" aria-hidden="true" />}
                  title="暂无已构建的 Skill"
                  description="在左侧填写名称与意图后即可基于当前知识库编译标准化 Skill 归档包。"
                />
              ) : (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  {skillsQuery.data?.skills.map((s) => (
                    <div
                      key={s.name}
                      className="flex flex-col justify-between gap-3.5 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 p-4 transition-all hover:border-[var(--accent-border)]"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
                            {s.name}
                          </span>
                          <Badge tone="repaired">ZIP</Badge>
                        </div>
                        <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                          来源工作区：{activeKb}
                        </p>
                      </div>
                      <a
                        href={buildAssetUrl(
                          `/api/v1/skill/${encodeURIComponent(s.name)}/archive`,
                          { kb: activeKb },
                          connection?.baseUrl,
                        )}
                        download={`${s.name}.zip`}
                        className="inline-flex min-h-8.5 items-center justify-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--accent-text-soft)] transition-colors hover:bg-[var(--accent-soft)]"
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        导出归档包
                      </a>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </Tabs.Content>
        </Tabs.Root>
      </div>
    </div>
  );
};
