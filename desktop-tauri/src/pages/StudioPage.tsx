import React, { useState } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import { useQuery } from "@tanstack/react-query";
import { Download, Presentation, Sparkles } from "lucide-react";
import { apiClient } from "../api/client";
import { buildAssetUrl } from "../api/tauriBridge";
import { useAppStore } from "../store/useAppStore";

export const StudioPage: React.FC = () => {
  const { activeKb, connection } = useAppStore();
  const [selectedDeck, setSelectedDeck] = useState<string | null>(null);
  const [deckName, setDeckName] = useState("");
  const [deckIntent, setDeckIntent] = useState("");
  const [skillName, setSkillName] = useState("");
  const [skillIntent, setSkillIntent] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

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
    setNotice(null);
    try {
      const res = await apiClient.createDeck({
        kb: activeKb,
        name: deckName.trim(),
        intent: deckIntent.trim(),
      });
      setSelectedDeck(res.name);
      setDeckName("");
      setDeckIntent("");
      setNotice(`已生成幻灯片 Deck：${res.name}`);
      void decksQuery.refetch();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "生成 Deck 失败");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateSkill = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeKb || !skillName.trim() || !skillIntent.trim()) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await apiClient.createSkill({
        kb: activeKb,
        name: skillName.trim(),
        intent: skillIntent.trim(),
      });
      setSkillName("");
      setSkillIntent("");
      setNotice(`已生成 Skill：${res.name}`);
      void skillsQuery.refetch();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "生成 Skill 失败");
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
    <div className="mx-auto flex h-full max-w-6xl flex-col space-y-4">
      <div>
        <h1 className="text-xl font-bold tracking-tight">创作工坊（Deck &amp; Skill）</h1>
        <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
          基于当前知识库编译可视化 HTML 幻灯片（沙箱实时预览）与可复用 Agent Skill 包。
        </p>
      </div>

      {notice && (
        <div className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-3.5 py-2 text-xs text-sky-700 dark:text-sky-300">
          {notice}
        </div>
      )}

      <Tabs.Root defaultValue="deck" className="flex min-h-0 flex-1 flex-col space-y-3">
        <Tabs.List className="inline-flex w-fit rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs dark:border-slate-800 dark:bg-slate-900">
          <Tabs.Trigger
            value="deck"
            className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 font-medium text-slate-600 data-[state=active]:bg-white data-[state=active]:text-slate-900 dark:text-slate-400 dark:data-[state=active]:bg-slate-800 dark:data-[state=active]:text-white"
          >
            <Presentation className="h-3.5 w-3.5" />
            Deck 幻灯片预览
          </Tabs.Trigger>
          <Tabs.Trigger
            value="skill"
            className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 font-medium text-slate-600 data-[state=active]:bg-white data-[state=active]:text-slate-900 dark:text-slate-400 dark:data-[state=active]:bg-slate-800 dark:data-[state=active]:text-white"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Skill 工厂与导出
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="deck" className="flex min-h-0 flex-1 gap-4">
          <div className="flex w-72 shrink-0 flex-col gap-3">
            <form
              onSubmit={(e) => void handleCreateDeck(e)}
              className="space-y-2.5 rounded-xl border border-slate-200 bg-white p-3.5 text-xs dark:border-slate-800 dark:bg-slate-900/70"
            >
              <div className="font-semibold">新建 Deck</div>
              <input
                type="text"
                required
                value={deckName}
                onChange={(e) => setDeckName(e.target.value)}
                placeholder="名称（如 architecture-review）"
                className="w-full rounded-lg border border-slate-300 bg-transparent px-2.5 py-1.5 outline-none focus:border-sky-500 dark:border-slate-700"
              />
              <textarea
                rows={3}
                required
                value={deckIntent}
                onChange={(e) => setDeckIntent(e.target.value)}
                placeholder="说明受众与演示目标..."
                className="w-full rounded-lg border border-slate-300 bg-transparent p-2.5 outline-none focus:border-sky-500 dark:border-slate-700"
              />
              <button
                type="submit"
                disabled={!activeKb || busy}
                className="w-full rounded-lg bg-sky-600 py-1.5 font-medium text-white hover:bg-sky-500 disabled:opacity-40"
              >
                {busy ? "生成中..." : "生成幻灯片"}
              </button>
            </form>

            <div className="flex-1 overflow-y-auto rounded-xl border border-slate-200 bg-white p-3 text-xs dark:border-slate-800 dark:bg-slate-900/70">
              <div className="mb-2 font-semibold">已有 Decks</div>
              {(decksQuery.data?.decks ?? []).length === 0 ? (
                <p className="text-slate-400">暂无生成的幻灯片</p>
              ) : (
                <div className="space-y-1">
                  {decksQuery.data?.decks.map((d) => (
                    <button
                      key={d.name}
                      type="button"
                      onClick={() => setSelectedDeck(d.name)}
                      className={`block w-full truncate rounded-lg px-2.5 py-1.5 text-left ${
                        previewDeckName === d.name
                          ? "bg-sky-500/15 font-medium text-sky-700 dark:text-sky-300"
                          : "hover:bg-slate-100 dark:hover:bg-slate-800"
                      }`}
                    >
                      {d.name}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900/70">
            <div className="border-b border-slate-200 px-3.5 py-2 text-xs font-medium dark:border-slate-800">
              沙箱实时预览 {previewDeckName ? `· ${previewDeckName}` : ""}
            </div>
            {deckIframeUrl ? (
              <iframe
                title={`Deck preview ${previewDeckName}`}
                src={deckIframeUrl}
                sandbox="allow-scripts allow-same-origin"
                className="h-full w-full flex-1 border-0 bg-white"
              />
            ) : (
              <div className="flex flex-1 items-center justify-center text-xs text-slate-400">
                选择或生成一个 Deck 以在安全沙箱中预览。
              </div>
            )}
          </div>
        </Tabs.Content>

        <Tabs.Content value="skill" className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <form
            onSubmit={(e) => void handleCreateSkill(e)}
            className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 text-xs dark:border-slate-800 dark:bg-slate-900/70"
          >
            <h2 className="text-sm font-semibold">生成新 Skill</h2>
            <input
              type="text"
              required
              value={skillName}
              onChange={(e) => setSkillName(e.target.value)}
              placeholder="Skill 名称（如 paper-reviewer）"
              className="w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 outline-none focus:border-sky-500 dark:border-slate-700"
            />
            <textarea
              rows={4}
              required
              value={skillIntent}
              onChange={(e) => setSkillIntent(e.target.value)}
              placeholder="描述该 Skill 的触发场景、工作流与约束..."
              className="w-full rounded-lg border border-slate-300 bg-transparent p-3 outline-none focus:border-sky-500 dark:border-slate-700"
            />
            <button
              type="submit"
              disabled={!activeKb || busy}
              className="rounded-lg bg-sky-600 px-4 py-2 font-medium text-white hover:bg-sky-500 disabled:opacity-40"
            >
              {busy ? "构建中..." : "构建 Skill"}
            </button>
          </form>

          <div className="space-y-2.5 rounded-xl border border-slate-200 bg-white p-4 text-xs dark:border-slate-800 dark:bg-slate-900/70">
            <h2 className="text-sm font-semibold">已生成 Skills</h2>
            {(skillsQuery.data?.skills ?? []).length === 0 ? (
              <p className="text-slate-400">暂无已生成的 Skill。</p>
            ) : (
              skillsQuery.data?.skills.map((s) => (
                <div
                  key={s.name}
                  className="flex items-center justify-between rounded-lg border border-slate-200 px-3 py-2.5 dark:border-slate-800"
                >
                  <span className="font-mono font-medium">{s.name}</span>
                  <a
                    href={buildAssetUrl(
                      `/api/v1/skill/${encodeURIComponent(s.name)}/archive`,
                      { kb: activeKb },
                      connection?.baseUrl,
                    )}
                    download={`${s.name}.zip`}
                    className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-white dark:bg-sky-600"
                  >
                    <Download className="h-3 w-3" />
                    导出 ZIP
                  </a>
                </div>
              ))
            )}
          </div>
        </Tabs.Content>
      </Tabs.Root>
    </div>
  );
};
