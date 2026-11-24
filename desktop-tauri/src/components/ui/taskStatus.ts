import type { BadgeTone } from "./Badge";

const TASK_STATUS_TONES: Record<string, BadgeTone> = {
  queued: "neutral",
  waiting: "neutral",
  running: "accent",
  stopping: "warning",
  paused: "warning",
  completed: "repaired",
  partial: "deferred",
  failed: "error",
  blocked: "error",
  interrupted: "warning",
  stopped: "neutral",
};

const TASK_STATUS_LABELS: Record<string, string> = {
  queued: "排队中",
  waiting: "等待知识库",
  running: "执行中",
  stopping: "停止中",
  paused: "已暂停",
  completed: "已完成",
  partial: "部分完成",
  failed: "失败",
  blocked: "需要修复",
  interrupted: "已中断",
  stopped: "已停止",
};

const UNIT_STATUS_TONES: Record<string, BadgeTone> = {
  PENDING: "neutral",
  RUNNING: "accent",
  SUCCEEDED: "repaired",
  SUCCEEDED_WITH_WARNINGS: "warning",
  PARTIAL_PUBLISHED: "deferred",
  RETAINED_ONLY: "warning",
  FAILED: "error",
  SKIPPED: "neutral",
};

const UNIT_STATUS_LABELS: Record<string, string> = {
  PENDING: "等待中",
  RUNNING: "处理中",
  SUCCEEDED: "已完成",
  SUCCEEDED_WITH_WARNINGS: "完成（含告警）",
  PARTIAL_PUBLISHED: "部分发布",
  RETAINED_ONLY: "仅保留原件",
  FAILED: "失败",
  SKIPPED: "已跳过",
};

export function getTaskStatusTone(status: string): BadgeTone {
  return TASK_STATUS_TONES[status.toLowerCase()] ?? "repaired";
}

export function getTaskStatusLabel(status: string): string {
  return TASK_STATUS_LABELS[status.toLowerCase()] ?? status;
}

export function getUnitStatusTone(status: string): BadgeTone {
  const normalized = status.toUpperCase();
  if (normalized in UNIT_STATUS_TONES) {
    return UNIT_STATUS_TONES[normalized];
  }
  return getTaskStatusTone(status);
}

export function getUnitStatusLabel(status: string): string {
  const normalized = status.toUpperCase();
  return UNIT_STATUS_LABELS[normalized] ?? status;
}

export function isUnitSucceeded(status: string): boolean {
  const normalized = status.toUpperCase();
  return normalized === "SUCCEEDED" || normalized === "SUCCEEDED_WITH_WARNINGS" || normalized === "COMPLETED";
}

export function isUnitFailed(status: string): boolean {
  const normalized = status.toUpperCase();
  return normalized === "FAILED" || normalized === "BLOCKED";
}

export function isUnitRetryable(status: string, deferredCount = 0): boolean {
  const normalized = status.toUpperCase();
  return (
    isUnitFailed(normalized) ||
    normalized === "PARTIAL_PUBLISHED" ||
    normalized === "RETAINED_ONLY" ||
    deferredCount > 0
  );
}
