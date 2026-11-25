import React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  CheckCircle2,
  Database,
  Keyboard,
  Laptop,
  Moon,
  Palette,
  Radar,
  Sun,
  Wrench,
} from "lucide-react";
import { apiClient } from "../../api/client";
import { useAppStore, type ThemeMode } from "../../store/useAppStore";
import { getModShortcutKeys } from "../../utils/shortcuts";
import { Badge, Button, Card, CardHeader, Kbd } from "../ui";

export const WorkspaceAppearancePanel: React.FC = () => {
  const { activeKb, themeMode, setThemeMode, setKbRepairOpen, runtimeEnv, pushToast } =
    useAppStore();

  const shortcuts = [
    { keys: getModShortcutKeys("K", runtimeEnv?.os), desc: "唤起全局命令面板（跳转空间、切库、切主题）" },
    { keys: getModShortcutKeys("N", runtimeEnv?.os), desc: "新建 AI 对话会话" },
    { keys: getModShortcutKeys("I", runtimeEnv?.os), desc: "打开快速导入资料弹窗" },
    { keys: getModShortcutKeys("B", runtimeEnv?.os), desc: "折叠 / 展开左侧导航栏" },
    { keys: getModShortcutKeys(",", runtimeEnv?.os), desc: "直达配置中心" },
    { keys: getModShortcutKeys("S", runtimeEnv?.os), desc: "在 Wiki 笔记编辑模式中安全保存当前页面" },
    { keys: ["↵"], desc: "在 AI 输入浮岛中直接发送问题" },
    { keys: ["⇧", "↵"], desc: "在 AI 输入浮岛中插入换行" },
    { keys: ["Esc"], desc: "快速关闭抽屉、命令面板或对话框" },
  ];

  const watchQuery = useQuery({
    queryKey: ["watch-status", activeKb],
    queryFn: () => apiClient.getWatchStatus(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const osPrefersDark =
    typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-color-scheme: dark)").matches;

  const handleToggleWatch = async () => {
    if (!activeKb) return;
    try {
      if (watchQuery.data?.active) {
        await apiClient.stopWatch(activeKb);
        pushToast({ title: "已停止目录自动监听", tone: "info" });
      } else {
        await apiClient.startWatch(activeKb);
        pushToast({ title: "已开启 raw/ 目录自动监听", tone: "success" });
      }
      void watchQuery.refetch();
    } catch (err) {
      pushToast({
        title: "切换监听状态失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const themeCards: Array<{
    mode: ThemeMode;
    title: string;
    subtitle: string;
    icon: React.ComponentType<{ className?: string }>;
    previewBg: string;
    previewSidebar: string;
    previewCard: string;
    previewAccent: string;
  }> = [
    {
      mode: "light",
      title: "晨雾蓝白（默认）",
      subtitle: "清透亮白瓷感画布与晴空蓝点缀",
      icon: Sun,
      previewBg: "#FDFEFF",
      previewSidebar: "#F6F8FC",
      previewCard: "#FFFFFF",
      previewAccent: "#4E7FC4",
    },
    {
      mode: "dark",
      title: "深邃午夜蓝",
      subtitle: "通透深蓝玻璃感与微光银蓝描边",
      icon: Moon,
      previewBg: "#141923",
      previewSidebar: "#171D29",
      previewCard: "#1F2737",
      previewAccent: "#7CA6DB",
    },
    {
      mode: "system",
      title: "跟随系统",
      subtitle: `当前系统外观：${osPrefersDark ? "深色" : "浅色"}`,
      icon: Laptop,
      previewBg: osPrefersDark ? "#141923" : "#FDFEFF",
      previewSidebar: osPrefersDark ? "#171D29" : "#F6F8FC",
      previewCard: osPrefersDark ? "#1F2737" : "#FFFFFF",
      previewAccent: osPrefersDark ? "#7CA6DB" : "#4E7FC4",
    },
  ];

  return (
    <div className="space-y-5">
      {/* 3-State Visual Theme Preview Cards */}
      <Card padding="lg" className="space-y-4">
        <CardHeader
          title="主题与视觉外观"
          subtitle="默认采用纯粹晨雾蓝白主视觉，可随时切换深邃午夜蓝或跟随系统"
          icon={<Palette className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
        />

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
          {themeCards.map((card) => {
            const Icon = card.icon;
            const selected = themeMode === card.mode;
            return (
              <button
                key={card.mode}
                type="button"
                onClick={() => setThemeMode(card.mode)}
                aria-pressed={selected}
                className={`ukb-surface-transition flex cursor-pointer flex-col overflow-hidden rounded-2xl border text-left ${
                  selected
                    ? "border-[var(--accent-border)] bg-[var(--bg-surface)] shadow-[var(--shadow-card)] ring-2 ring-[var(--accent-soft)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
                }`}
              >
                {/* Mini Client Preview Thumbnail */}
                <div
                  className="flex h-20 w-full gap-1.5 p-2.5"
                  style={{ backgroundColor: card.previewBg }}
                  aria-hidden="true"
                >
                  <div
                    className="flex w-10 flex-col gap-1 rounded-lg p-1.5"
                    style={{ backgroundColor: card.previewSidebar }}
                  >
                    <span
                      className="h-2 w-full rounded-full"
                      style={{ backgroundColor: card.previewAccent }}
                    />
                    <span className="h-1.5 w-3/4 rounded-full bg-current opacity-15" />
                    <span className="h-1.5 w-2/3 rounded-full bg-current opacity-10" />
                  </div>
                  <div
                    className="flex flex-1 flex-col justify-between rounded-lg p-2 shadow-2xs"
                    style={{ backgroundColor: card.previewCard }}
                  >
                    <div className="space-y-1">
                      <span className="block h-1.5 w-1/2 rounded-full bg-current opacity-20" />
                      <span className="block h-1.5 w-3/4 rounded-full bg-current opacity-10" />
                    </div>
                    <span
                      className="ml-auto h-2.5 w-8 rounded-full"
                      style={{ backgroundColor: card.previewAccent }}
                    />
                  </div>
                </div>

                <div className="flex w-full items-start justify-between gap-2 p-4">
                  <div>
                    <div className="flex items-center gap-1.5 text-sm font-semibold text-[var(--text-primary)]">
                      <Icon className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                      <span>{card.title}</span>
                    </div>
                    <p className="mt-1 text-[0.8125rem] leading-normal text-[var(--text-muted)]">
                      {card.subtitle}
                    </p>
                  </div>
                  {selected && (
                    <CheckCircle2
                      className="h-4 w-4 shrink-0 text-[var(--accent)]"
                      aria-hidden="true"
                    />
                  )}
                </div>
              </button>
            );
          })}
        </div>
      </Card>

      {/* KB Storage Integrity & Directory Watch */}
      <Card padding="lg" className="space-y-4">
        <CardHeader
          title="知识库存储体检与目录监听"
          subtitle={activeKb ? `当前工作区：${activeKb}` : "请先选择一个知识库"}
          icon={<Database className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
        />

        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
          <div className="flex flex-col justify-between gap-3.5 rounded-2xl bg-[var(--bg-elevated)]/55 p-4.5">
            <div>
              <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                <Wrench className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                <span>SQLite 无打开诊断与一键恢复</span>
              </div>
              <p className="mt-1.5 text-[0.8125rem] leading-normal text-[var(--text-muted)]">
                检测网盘同步或异常断电导致的 -wal/-shm 缺失与修复标记，执行无损一致性恢复。
              </p>
            </div>
            <div>
              <Button
                variant="subtle"
                size="sm"
                disabled={!activeKb}
                icon={<Wrench className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => setKbRepairOpen(true)}
              >
                立即体检 / 修复
              </Button>
            </div>
          </div>

          <div className="flex flex-col justify-between gap-3.5 rounded-2xl bg-[var(--bg-elevated)]/55 p-4.5">
            <div>
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                  <Radar className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                  <span>raw/ 目录自动监听</span>
                </div>
                <Badge tone={watchQuery.data?.active ? "repaired" : "neutral"} dot>
                  {watchQuery.data?.active ? "监听中" : "已停止"}
                </Badge>
              </div>
              <p className="mt-1.5 text-[0.8125rem] leading-normal text-[var(--text-muted)]">
                自动感知知识库 raw/ 文件夹中的新增和变更文档，防抖后自动增量编译。
              </p>
            </div>
            <div>
              <Button
                variant={watchQuery.data?.active ? "danger" : "secondary"}
                size="sm"
                disabled={!activeKb}
                onClick={() => void handleToggleWatch()}
              >
                {watchQuery.data?.active ? "停止监听" : "开启自动监听"}
              </Button>
            </div>
          </div>
        </div>
      </Card>

      {/* Keyboard Shortcuts Cheat Sheet */}
      <Card padding="lg" className="space-y-3">
        <CardHeader
          title="快捷键盘操作"
          icon={<Keyboard className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
        />
        <div className="divide-y divide-[var(--border-divider)]">
          {shortcuts.map((row) => (
            <div
              key={row.desc}
              className="flex items-center justify-between gap-3 py-3 text-sm"
            >
              <span className="text-[var(--text-secondary)]">{row.desc}</span>
              <span className="inline-flex shrink-0 items-center gap-1">
                {row.keys.map((k, idx) => (
                  <Kbd key={`${k}-${idx}`}>{k}</Kbd>
                ))}
              </span>
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
};
