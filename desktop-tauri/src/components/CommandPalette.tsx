import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BookOpen,
  Check,
  Database,
  FolderUp,
  Globe,
  Laptop,
  MessageSquare,
  MessageSquarePlus,
  Moon,
  Network,
  PanelLeft,
  Plus,
  Search,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Sun,
  UploadCloud,
} from "lucide-react";
import type { KbSummaryItem, NavSection, ValidationMode } from "../api/types";
import { useAppStore, type ThemeMode } from "../store/useAppStore";
import { formatModShortcut } from "../utils/shortcuts";
import { Kbd, Modal } from "./ui";

export interface CommandItem {
  id: string;
  group: "导航空间" | "切换知识库" | "快捷操作" | "外观与校验策略";
  label: string;
  subtitle?: string;
  shortcut?: string;
  keywords?: string[];
  active?: boolean;
  icon: React.ReactNode;
  onSelect: () => void;
}

export interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  kbs: KbSummaryItem[];
  onQuickImportFiles?: () => void;
  onQuickImportFolder?: () => void;
  onOpenCreateKb?: () => void;
  onSwitchValidationMode?: (mode: ValidationMode) => void;
}

const NAV_COMMANDS: Array<{
  id: NavSection;
  label: string;
  subtitle: string;
  keywords: string[];
  icon: React.ReactNode;
}> = [
  {
    id: "chat",
    label: "AI 对话工作区",
    subtitle: "流式问答、思考检索轨迹与右侧原文核对抽屉",
    keywords: ["chat", "qa", "ask", "home", "对话", "问答", "首页"],
    icon: <MessageSquare className="h-4 w-4" aria-hidden="true" />,
  },
  {
    id: "import",
    label: "知识空间 · 资料与导入",
    subtitle: "已入库文档卡片、拖放直导、批量 URL 与移除预览",
    keywords: ["library", "import", "ingest", "sources", "资料", "导入", "知识空间"],
    icon: <UploadCloud className="h-4 w-4" aria-hidden="true" />,
  },
  {
    id: "wiki",
    label: "知识空间 · Wiki 笔记",
    subtitle: "专注阅读、分屏 Markdown / KaTeX / Mermaid 编辑与反链",
    keywords: ["wiki", "pages", "notes", "markdown", "笔记", "阅读"],
    icon: <BookOpen className="h-4 w-4" aria-hidden="true" />,
  },
  {
    id: "graph",
    label: "知识空间 · 知识图谱",
    subtitle: "交互式概念与实体关系网络可视化",
    keywords: ["graph", "network", "nodes", "图谱", "关系"],
    icon: <Network className="h-4 w-4" aria-hidden="true" />,
  },
  {
    id: "lint",
    label: "知识空间 · 健康检查",
    subtitle: "断链、孤儿页与语义一致性体检与修复预览",
    keywords: ["lint", "health", "check", "健康", "检查", "修复"],
    icon: <ShieldCheck className="h-4 w-4" aria-hidden="true" />,
  },
  {
    id: "studio",
    label: "创作工坊 (Studio)",
    subtitle: "编译 HTML 幻灯片 Deck 与导出标准化 Skill 包",
    keywords: ["studio", "deck", "skill", "创作", "幻灯片"],
    icon: <Sparkles className="h-4 w-4" aria-hidden="true" />,
  },
  {
    id: "settings",
    label: "配置中心",
    subtitle: "主流模型供应商、智能容错、文档解析器与外观",
    keywords: ["settings", "config", "model", "parser", "设置", "配置"],
    icon: <Settings className="h-4 w-4" aria-hidden="true" />,
  },
];

export const CommandPalette: React.FC<CommandPaletteProps> = ({
  open,
  onOpenChange,
  kbs,
  onQuickImportFiles,
  onQuickImportFolder,
  onOpenCreateKb,
  onSwitchValidationMode,
}) => {
  const {
    activeNav,
    activeKb,
    themeMode,
    setActiveNav,
    setActiveKb,
    setThemeMode,
    toggleSidebar,
    startNewChat,
    setTaskDrawerOpen,
    setQuickImportOpen,
    runtimeEnv,
    pushToast,
  } = useAppStore();

  const runtimeOs = runtimeEnv?.os;

  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const onGlobalKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        onOpenChange(!open);
      }
    };
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, [open, onOpenChange]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIndex(0);
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  const commands = useMemo<CommandItem[]>(() => {
    const closeAnd = (fn: () => void) => () => {
      onOpenChange(false);
      fn();
    };

    const items: CommandItem[] = [
      ...NAV_COMMANDS.map((nav) => ({
        id: `nav:${nav.id}`,
        group: "导航空间" as const,
        label: nav.label,
        subtitle: nav.subtitle,
        shortcut: nav.id === "settings" ? formatModShortcut(",", runtimeOs) : undefined,
        keywords: nav.keywords,
        active: activeNav === nav.id,
        icon: nav.icon,
        onSelect: closeAnd(() => setActiveNav(nav.id)),
      })),
      ...kbs.map((kb) => ({
        id: `kb:${kb.name}`,
        group: "切换知识库" as const,
        label: kb.name,
        subtitle: `${kb.path} · ${kb.document_count} 篇资料`,
        keywords: ["kb", "workspace", "知识库", kb.name, kb.path],
        active: activeKb === kb.name,
        icon: <Database className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => {
          setActiveKb(kb.name);
          pushToast({ title: `已切换知识库：${kb.name}`, tone: "info" });
        }),
      })),
      {
        id: "action:new-chat",
        group: "快捷操作",
        label: "新建 AI 对话",
        subtitle: "回到纯净问答首页并开启新会话",
        shortcut: formatModShortcut("N", runtimeOs),
        keywords: ["new", "chat", "ask", "新建对话"],
        icon: <MessageSquarePlus className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => startNewChat()),
      },
      {
        id: "action:task-drawer",
        group: "快捷操作",
        label: "打开任务与容错诊断抽屉",
        subtitle: "查看实时 6 阶段编译进度、心跳、Token 与单页补跑",
        keywords: ["task", "progress", "diagnostic", "drawer", "任务", "诊断", "抽屉"],
        icon: <Activity className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => setTaskDrawerOpen(true)),
      },
      {
        id: "action:import-files",
        group: "快捷操作",
        label: "快速导入本地文件",
        subtitle: "打开原生选择器零拷贝导入 PDF / Office / Markdown",
        shortcut: formatModShortcut("I", runtimeOs),
        keywords: ["import", "file", "pdf", "导入文件"],
        icon: <UploadCloud className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => {
          if (onQuickImportFiles) onQuickImportFiles();
          else setQuickImportOpen(true);
        }),
      },
      {
        id: "action:import-folder",
        group: "快捷操作",
        label: "快速导入整个目录",
        subtitle: "递归扫描文件夹内支持文档并入队",
        keywords: ["import", "folder", "directory", "导入目录"],
        icon: <FolderUp className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => {
          if (onQuickImportFolder) onQuickImportFolder();
          else setQuickImportOpen(true);
        }),
      },
      {
        id: "action:import-url",
        group: "快捷操作",
        label: "批量导入网页 / PDF URL",
        subtitle: "打开快速导入窗口并粘贴网页链接",
        keywords: ["url", "web", "link", "网址", "导入"],
        icon: <Globe className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => setQuickImportOpen(true)),
      },
      {
        id: "action:create-kb",
        group: "快捷操作",
        label: "新建或挂载本地知识库",
        subtitle: "初始化新知识库或关联任意本机目录",
        keywords: ["new", "create", "kb", "init", "新建"],
        icon: <Plus className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => onOpenCreateKb?.()),
      },
      {
        id: "action:toggle-sidebar",
        group: "快捷操作",
        label: "折叠 / 展开左侧边栏",
        subtitle: "进入更宽敞的阅读、对话或图谱视野",
        shortcut: formatModShortcut("B", runtimeOs),
        keywords: ["sidebar", "collapse", "expand", "侧边栏"],
        icon: <PanelLeft className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => toggleSidebar()),
      },
      ...(
        [
          {
            mode: "light" as ThemeMode,
            label: "切换为浅色主题（晨雾蓝白）",
            icon: <Sun className="h-4 w-4" aria-hidden="true" />,
            kw: ["theme", "light", "蓝白", "浅色", "日间"],
          },
          {
            mode: "dark" as ThemeMode,
            label: "切换为深色主题（深邃午夜蓝）",
            icon: <Moon className="h-4 w-4" aria-hidden="true" />,
            kw: ["theme", "dark", "午夜蓝", "深色", "夜间"],
          },
          {
            mode: "system" as ThemeMode,
            label: "主题跟随系统外观",
            icon: <Laptop className="h-4 w-4" aria-hidden="true" />,
            kw: ["theme", "system", "auto", "系统"],
          },
        ] as const
      ).map((t) => ({
        id: `theme:${t.mode}`,
        group: "外观与校验策略" as const,
        label: t.label,
        keywords: [...t.kw],
        active: themeMode === t.mode,
        icon: t.icon,
        onSelect: closeAnd(() => {
          setThemeMode(t.mode);
          pushToast({ title: t.label, tone: "info" });
        }),
      })),
      {
        id: "validation:lenient",
        group: "外观与校验策略",
        label: "切换校验模式：智能容错 (lenient · 推荐)",
        subtitle: "自动修复格式偏差，局部失败转待补队列",
        keywords: ["validation", "lenient", "容错", "宽松", "智能"],
        icon: <ShieldCheck className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => onSwitchValidationMode?.("lenient")),
      },
      {
        id: "validation:strict",
        group: "外观与校验策略",
        label: "切换校验模式：严格审计 (strict)",
        subtitle: "启用全量 Schema 与双链白名单强校验",
        keywords: ["validation", "strict", "严格", "审计"],
        icon: <ShieldAlert className="h-4 w-4" aria-hidden="true" />,
        onSelect: closeAnd(() => onSwitchValidationMode?.("strict")),
      },
    ];

    return items;
  }, [
    activeKb,
    activeNav,
    kbs,
    onOpenChange,
    onOpenCreateKb,
    onQuickImportFiles,
    onQuickImportFolder,
    onSwitchValidationMode,
    pushToast,
    runtimeOs,
    setActiveKb,
    setActiveNav,
    setQuickImportOpen,
    setTaskDrawerOpen,
    setThemeMode,
    startNewChat,
    themeMode,
    toggleSidebar,
  ]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter((cmd) => {
      const hay = `${cmd.label} ${cmd.subtitle ?? ""} ${(cmd.keywords ?? []).join(" ")}`.toLowerCase();
      return hay.includes(q);
    });
  }, [commands, query]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  const grouped = useMemo(() => {
    const map = new Map<CommandItem["group"], CommandItem[]>();
    for (const item of filtered) {
      const list = map.get(item.group) ?? [];
      list.push(item);
      map.set(item.group, list);
    }
    return Array.from(map.entries());
  }, [filtered]);

  const handleInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((prev) => (filtered.length ? (prev + 1) % filtered.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((prev) =>
        filtered.length ? (prev - 1 + filtered.length) % filtered.length : 0,
      );
    } else if (e.key === "Enter" && filtered[activeIndex]) {
      e.preventDefault();
      filtered[activeIndex].onSelect();
    }
  };

  let flatCursor = -1;

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      ariaLabel="全局命令面板"
      size="command"
      hideHeader
    >
      <div className="ukb-glass flex flex-col" data-testid="command-palette">
        <div className="flex items-center gap-3 border-b border-[var(--border-divider)] px-4 py-3.5">
          <Search className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
          <input
            ref={inputRef}
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleInputKeyDown}
            placeholder="搜索命令、空间、知识库或切换主题..."
            aria-label="搜索命令、页面或知识库"
            className="w-full bg-transparent text-[0.9375rem] font-normal text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none focus-visible:outline-none"
          />
          <Kbd>Esc</Kbd>
        </div>

        <div
          role="listbox"
          aria-label="命令结果列表"
          className="max-h-[420px] overflow-y-auto p-2"
        >
          {filtered.length === 0 ? (
            <div className="py-10 text-center text-sm text-[var(--text-muted)]">
              未找到匹配“{query}”的命令或知识库
            </div>
          ) : (
            grouped.map(([groupName, items]) => (
              <div key={groupName} className="mb-2.5 last:mb-0">
                <div className="px-3 py-1.5 text-xs font-medium tracking-wide text-[var(--text-muted)]">
                  {groupName}
                </div>
                <div className="space-y-0.5">
                  {items.map((item) => {
                    flatCursor += 1;
                    const idx = flatCursor;
                    const selected = idx === activeIndex;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        role="option"
                        aria-selected={selected}
                        onMouseEnter={() => setActiveIndex(idx)}
                        onClick={item.onSelect}
                        className={`flex min-h-10 w-full cursor-pointer items-center gap-3 rounded-xl px-3 py-2 text-left transition-colors ${
                          selected
                            ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                            : "text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                        }`}
                      >
                        <span
                          className={
                            selected ? "text-[var(--accent-text-soft)]" : "text-[var(--text-muted)]"
                          }
                        >
                          {item.icon}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-sm font-medium">{item.label}</div>
                          {item.subtitle && (
                            <div className="truncate text-[0.8125rem] font-normal text-[var(--text-muted)]">
                              {item.subtitle}
                            </div>
                          )}
                        </div>
                        {item.shortcut && <Kbd>{item.shortcut}</Kbd>}
                        {item.active && (
                          <Check
                            className="h-4 w-4 shrink-0 stroke-[2.2] text-[var(--accent)]"
                            aria-hidden="true"
                          />
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[var(--border-divider)] bg-[var(--bg-elevated)]/45 px-4 py-2.5 text-xs font-medium text-[var(--text-muted)]">
          <div className="flex items-center gap-3">
            <span className="inline-flex items-center gap-1">
              <Kbd>↑</Kbd>
              <Kbd>↓</Kbd> 选择
            </span>
            <span className="inline-flex items-center gap-1">
              <Kbd>↵</Kbd> 执行
            </span>
          </div>
          <span className="tabular-nums">{filtered.length} 项可用</span>
        </div>
      </div>
    </Modal>
  );
};
