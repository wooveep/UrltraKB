import { Compass, FileSearch, Layers } from "lucide-react";

export const OUTCOME_LABELS: Record<string, { label: string; tone: "repaired" | "warning" | "error" }> = {
  answered: { label: "证据充分", tone: "repaired" },
  partial: { label: "部分命中", tone: "warning" },
  insufficient_evidence: { label: "证据不足", tone: "warning" },
  evidence_rejected: { label: "证据冲突", tone: "error" },
};

export const SUGGESTION_CARDS = [
  {
    icon: Compass,
    title: "梳理核心概念脉络",
    subtitle: "总结当前知识库里最关键的架构与术语关系",
    prompt: "请基于当前知识库梳理核心概念之间的关系，并列出最值得精读的原始章节与出处。",
  },
  {
    icon: Layers,
    title: "对比多篇文档观点",
    subtitle: "定位不同来源在关键结论上的异同与依据",
    prompt: "请对比知识库中不同资料在同一核心问题上的观点差异，并逐条标注引用来源。",
  },
  {
    icon: FileSearch,
    title: "提炼可落地的行动清单",
    subtitle: "从已索引资料中提取关键步骤、公式与最佳实践",
    prompt: "请从知识库提炼一份可直接执行的最佳实践与关键指标清单，并给出对应文档依据。",
  },
] as const;
