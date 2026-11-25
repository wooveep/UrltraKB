import type {
  DeferredPageItem,
  DiagnosticItem,
  PipelineStage,
  RuntimeTaskDetail,
  RuntimeTaskUnit,
} from "./types";

const STAGE_ALIAS_MAP: Record<string, PipelineStage> = {
  acquiring: "acquiring",
  preparing: "acquiring",
  "waiting-input": "acquiring",
  parsing: "parsing",
  converting: "parsing",
  indexing: "indexing",
  compiling_summary: "compiling_summary",
  compiling_pages: "compiling_pages",
  compiling: "compiling_pages",
  publishing: "publishing",
  committed: "publishing",
  "results-confirmed": "publishing",
};

function normalizePipelineStage(rawStage: unknown): PipelineStage | null {
  if (typeof rawStage !== "string" || !rawStage.trim()) return null;
  return STAGE_ALIAS_MAP[rawStage.trim().toLowerCase()] ?? null;
}

function normalizeUnitStatus(rawStatus: unknown, hasQualityNotes: boolean): string {
  const status = typeof rawStatus === "string" ? rawStatus.trim() : "";
  if (!status) return "PENDING";
  switch (status.toLowerCase()) {
    case "completed":
      return hasQualityNotes ? "SUCCEEDED_WITH_WARNINGS" : "SUCCEEDED";
    case "partial":
      return "PARTIAL_PUBLISHED";
    case "failed":
    case "blocked":
      return "FAILED";
    case "skipped":
      return "SKIPPED";
    case "running":
      return "RUNNING";
    case "queued":
    case "waiting":
    case "pending":
      return "PENDING";
    case "stopped":
      return "SKIPPED";
    default:
      return status;
  }
}

function extractSourceIdFromChanges(changes: unknown): string | undefined {
  if (!Array.isArray(changes)) return undefined;
  for (const line of changes) {
    if (typeof line !== "string") continue;
    const m = /^Source:\s*([0-9a-f]{16,})/i.exec(line.trim());
    if (m?.[1]) return m[1];
  }
  return undefined;
}

function extractDiagnosticLineFromChanges(changes: unknown): string | undefined {
  if (!Array.isArray(changes)) return undefined;
  for (const line of changes) {
    if (typeof line !== "string") continue;
    const trimmed = line.trim();
    if (trimmed.startsWith("Diagnostic:")) {
      return trimmed.slice("Diagnostic:".length).trim();
    }
  }
  return undefined;
}

function extractUsageFromModelUsage(
  modelUsage: unknown,
): RuntimeTaskDetail["usage"] {
  if (!modelUsage || typeof modelUsage !== "object") return null;
  const rec = modelUsage as Record<string, unknown>;
  const bucket =
    (rec.current && typeof rec.current === "object"
      ? (rec.current as Record<string, unknown>)
      : null) ??
    (rec.cumulative && typeof rec.cumulative === "object"
      ? (rec.cumulative as Record<string, unknown>)
      : null);
  if (!bucket) return null;
  const promptTokens = Number(bucket.input_total ?? 0);
  const completionTokens = Number(bucket.output_total ?? 0);
  const calls = Number(bucket.requests ?? bucket.actual_sends ?? 0);
  if (!Number.isFinite(promptTokens) || !Number.isFinite(completionTokens)) return null;
  if (promptTokens === 0 && completionTokens === 0 && calls === 0) return null;
  return {
    prompt_tokens: promptTokens,
    completion_tokens: completionTokens,
    calls,
  };
}

function normalizeRuntimeTaskUnit(
  rawUnit: Record<string, unknown>,
  index: number,
  fallbackStage: PipelineStage | null,
): RuntimeTaskUnit {
  const importUnits = Array.isArray(rawUnit.import_units) ? rawUnit.import_units : [];
  const firstImportUnit =
    importUnits.length > 0 && typeof importUnits[0] === "object" && importUnits[0] !== null
      ? (importUnits[0] as Record<string, unknown>)
      : undefined;
  const resources = Array.isArray(rawUnit.resources)
    ? rawUnit.resources.filter((item): item is string => typeof item === "string" && item.length > 0)
    : [];
  const firstResource = resources[0];

  const modelUsage =
    (firstImportUnit?.model_usage && typeof firstImportUnit.model_usage === "object"
      ? (firstImportUnit.model_usage as Record<string, unknown>)
      : undefined) ??
    (rawUnit.model_usage && typeof rawUnit.model_usage === "object"
      ? (rawUnit.model_usage as Record<string, unknown>)
      : undefined);
  const usageSourceIds = Array.isArray(modelUsage?.source_ids) ? modelUsage.source_ids : [];
  const firstUsageSourceId =
    usageSourceIds.length > 0 && typeof usageSourceIds[0] === "string"
      ? usageSourceIds[0]
      : undefined;

  const sourceId = String(
    rawUnit.source_id ??
      firstImportUnit?.source_id ??
      firstUsageSourceId ??
      extractSourceIdFromChanges(rawUnit.changes) ??
      firstImportUnit?.unit_id ??
      rawUnit.id ??
      firstResource ??
      `unit-${index}`,
  );

  const resourceBasename = firstResource
    ? firstResource.split(/[\\/]/).filter(Boolean).pop() ?? firstResource
    : undefined;

  const name = String(
    rawUnit.name ??
      rawUnit.label ??
      firstImportUnit?.name ??
      firstImportUnit?.doc_name ??
      resourceBasename ??
      sourceId,
  );

  const qualityNotes = Array.isArray(rawUnit.quality) ? rawUnit.quality : [];
  const status = normalizeUnitStatus(
    rawUnit.status ?? firstImportUnit?.status ?? "PENDING",
    qualityNotes.length > 0,
  );

  const completedStages = Array.isArray(firstImportUnit?.completed_stages)
    ? firstImportUnit.completed_stages
    : [];
  const lastCompletedStage =
    completedStages.length > 0 ? completedStages[completedStages.length - 1] : undefined;
  const unfinished = Array.isArray(rawUnit.unfinished)
    ? rawUnit.unfinished.filter((x): x is string => typeof x === "string")
    : [];
  const stage =
    normalizePipelineStage(rawUnit.stage) ??
    normalizePipelineStage(lastCompletedStage) ??
    (unfinished.includes("compilation") ? "compiling_pages" : null) ??
    fallbackStage;

  const rawErrorText =
    typeof rawUnit.message === "string"
      ? rawUnit.message
      : typeof rawUnit.error === "string"
        ? rawUnit.error
        : null;
  const unitDetailText =
    typeof firstImportUnit?.message === "string" ? firstImportUnit.message : null;
  const message =
    rawErrorText && unitDetailText && !rawErrorText.includes(unitDetailText)
      ? `${rawErrorText}（${unitDetailText}）`
      : (rawErrorText ?? unitDetailText);

  const inputPath =
    typeof rawUnit.input_path === "string" ? rawUnit.input_path : (firstResource ?? null);

  let diagnostics: DiagnosticItem[] = Array.isArray(rawUnit.diagnostics)
    ? (rawUnit.diagnostics as DiagnosticItem[])
    : [];

  if (diagnostics.length === 0 && status === "FAILED") {
    const errorType =
      typeof firstImportUnit?.error_type === "string" && firstImportUnit.error_type.trim()
        ? firstImportUnit.error_type.trim()
        : "import_failed";
    const diagLine = extractDiagnosticLineFromChanges(rawUnit.changes);
    const fallbackMessage =
      message ||
      diagLine ||
      "导入未完成，未能生成完整知识，请检查任务详情或点击重试文档继续执行。";
    diagnostics = [
      {
        code: errorType,
        severity: "hard_error",
        stage: stage ?? "compiling_pages",
        message: fallbackMessage,
        target_path: name,
        repair_action: null,
        recoverable: true,
        suggested_action: "retry_item",
      },
    ];
  }

  const unitUsage =
    (rawUnit.usage as RuntimeTaskUnit["usage"]) ?? extractUsageFromModelUsage(modelUsage);

  return {
    source_id: sourceId,
    name,
    input_path: inputPath,
    stage,
    status,
    progress: (rawUnit.progress as RuntimeTaskUnit["progress"]) ?? null,
    usage: unitUsage,
    diagnostics,
    deferred_pages: Array.isArray(rawUnit.deferred_pages)
      ? (rawUnit.deferred_pages as DeferredPageItem[])
      : [],
    message,
    last_heartbeat_at:
      typeof rawUnit.last_heartbeat_at === "string" ? rawUnit.last_heartbeat_at : null,
  };
}

/**
 * Normalize backend `serialize_task_view` payloads into `RuntimeTaskDetail`.
 * Prefers `raw.results` (the canonical backend contract in `task_status.py`)
 * while preserving fallback compatibility with `raw.units`.
 */
export function normalizeRuntimeTask(raw: Record<string, unknown>): RuntimeTaskDetail {
  const taskId = String(raw.task_id ?? raw.id ?? "");
  const kbDir = typeof raw.kb_dir === "string" ? raw.kb_dir : "";
  const kb =
    typeof raw.kb === "string" && raw.kb
      ? raw.kb
      : kbDir.split(/[\\/]/).filter(Boolean).pop() ?? kbDir;
  const kind = String(raw.kind ?? raw.operation ?? "import");
  const status = String(raw.status ?? raw.state ?? "queued");
  const taskStage = normalizePipelineStage(raw.stage);

  const rawList = Array.isArray(raw.results)
    ? raw.results.length > 0 || !Array.isArray(raw.units)
      ? raw.results
      : raw.units
    : Array.isArray(raw.units)
      ? raw.units
      : [];

  const units: RuntimeTaskUnit[] = rawList
    .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null)
    .map((item, idx) => normalizeRuntimeTaskUnit(item, idx, taskStage));

  const explicitSummary =
    raw.summary && typeof raw.summary === "object"
      ? (raw.summary as RuntimeTaskDetail["summary"])
      : undefined;

  const inferredSummary: RuntimeTaskDetail["summary"] =
    explicitSummary ??
    (typeof raw.total === "number"
      ? {
          total: raw.total,
          succeeded: typeof raw.succeeded === "number" ? raw.succeeded : 0,
          auto_repaired: 0,
          soft_warnings: 0,
          deferred_pages: 0,
          failed: typeof raw.failed === "number" ? raw.failed : 0,
        }
      : undefined);

  const explicitProgress = (raw.progress as RuntimeTaskDetail["progress"]) ?? null;
  const inferredProgress =
    explicitProgress ??
    (typeof raw.total === "number" && raw.total > 0
      ? {
          current: units.length,
          total: raw.total,
          unit: "docs",
          percent: Math.min(100, Math.round((units.length / raw.total) * 100)),
        }
      : null);

  const inferredUsage =
    (raw.usage as RuntimeTaskDetail["usage"]) ??
    extractUsageFromModelUsage(raw.model_usage) ??
    units.find((u) => u.usage && u.usage.calls > 0)?.usage ??
    null;

  return {
    task_id: taskId,
    kb,
    kind,
    status,
    created_at:
      typeof raw.created_at === "string"
        ? raw.created_at
        : typeof raw.started_at === "string"
          ? raw.started_at
          : undefined,
    updated_at: typeof raw.updated_at === "string" ? raw.updated_at : undefined,
    progress: inferredProgress,
    usage: inferredUsage,
    units,
    summary: inferredSummary,
  };
}
