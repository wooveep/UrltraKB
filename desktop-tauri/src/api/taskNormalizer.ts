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
  "import.freeze.v1": "acquiring",
  "import.preflight.v1": "acquiring",
  "import.admit.v1": "acquiring",
  parsing: "parsing",
  converting: "parsing",
  "import.process.v1": "parsing",
  "import.reprocess.v1": "parsing",
  "import.retain_original.v1": "parsing",
  "workbook.inventory.v1": "parsing",
  "worksheet.normalize.v1": "parsing",
  "worksheet.validate.v1": "parsing",
  indexing: "indexing",
  "compile.inputs.v1": "indexing",
  compiling_summary: "compiling_summary",
  "compile.summary": "compiling_summary",
  summary: "compiling_summary",
  compiling_pages: "compiling_pages",
  compiling: "compiling_pages",
  "compile.generate.v1": "compiling_pages",
  "compile.validate.v1": "compiling_pages",
  "compile.persist.v1": "compiling_pages",
  publishing: "publishing",
  committed: "publishing",
  saving: "publishing",
  "knowledge.publish.v1": "publishing",
  "wiki.sync.v1": "publishing",
  "execution.cleanup.v1": "publishing",
  "results-confirmed": "publishing",
};

export function normalizePipelineStage(rawStage: unknown): PipelineStage | null {
  if (typeof rawStage !== "string" || !rawStage.trim()) return null;
  return STAGE_ALIAS_MAP[rawStage.trim().toLowerCase()] ?? null;
}

export function normalizeUnitStatus(rawStatus: unknown, hasQualityNotes = false): string {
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
      : undefined,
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

  const confirmedUnits = rawList.filter(
    (item): item is Record<string, unknown> => typeof item === "object" && item !== null,
  );
  const units = confirmedUnits.map((item, idx) => normalizeRuntimeTaskUnit(item, idx, taskStage));
  const sourceIds = confirmedUnits
    .map((item) => item.source_id ?? extractSourceIdFromChanges(item.changes))
    .filter((id): id is string => typeof id === "string" && id.length > 0);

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

  // Synthesize the currently executing unit while a task is still running/queued
  // because backend `raw.results` only contains finished units.
  const isActiveTask = ["running", "queued", "waiting", "stopping"].includes(status.toLowerCase());
  const expectedTotal = typeof raw.total === "number" && raw.total > 0 ? raw.total : 1;
  if (isActiveTask && units.length < expectedTotal) {
    const rawActivities = Array.isArray(raw.activities) ? raw.activities : [];
    const latestActivity =
      rawActivities.length > 0 && typeof rawActivities[rawActivities.length - 1] === "object"
        ? (rawActivities[rawActivities.length - 1] as Record<string, unknown>)
        : null;
    const rawCompileWork =
      raw.compile_work && typeof raw.compile_work === "object"
        ? (raw.compile_work as Record<string, unknown>)
        : null;
    const compileCompleted =
      typeof rawCompileWork?.completed === "number" ? rawCompileWork.completed : null;
    const compilePending =
      typeof rawCompileWork?.pending === "number" ? rawCompileWork.pending : null;
    const compileTotal =
      compileCompleted !== null && compilePending !== null && compilePending >= 0
        ? compileCompleted + compilePending
        : null;
    const compileProgress =
      compileCompleted !== null
        ? {
            current: compileCompleted,
            total: compileTotal,
            unit: "pages",
            percent:
              compileTotal && compileTotal > 0
                ? Math.min(100, Math.round((compileCompleted / compileTotal) * 100))
                : null,
          }
        : null;

    const activeStage =
      normalizePipelineStage(rawCompileWork?.stage) ??
      normalizePipelineStage(latestActivity?.stage) ??
      taskStage ??
      "acquiring";
    const currentSourcePath =
      typeof raw.current_source === "string" && raw.current_source.trim()
        ? raw.current_source.trim()
        : null;
    const currentSourceName =
      typeof raw.current_source_name === "string" && raw.current_source_name.trim()
        ? raw.current_source_name.trim()
        : currentSourcePath
          ? (currentSourcePath.split(/[\\/]/).filter(Boolean).pop() ?? currentSourcePath)
          : `处理中的资料 (${units.length + 1}/${expectedTotal})`;
    const stepMessage =
      (typeof raw.progress_label === "string" && raw.progress_label.trim()) ||
      (typeof raw.stage_label === "string" && raw.stage_label.trim()) ||
      null;

    units.push({
      source_id: `unit-${units.length}`,
      name: currentSourceName,
      input_path: currentSourcePath,
      stage: activeStage,
      status: status.toLowerCase() === "queued" || status.toLowerCase() === "waiting"
        ? "PENDING"
        : "RUNNING",
      progress: compileProgress,
      usage: inferredUsage,
      diagnostics: [],
      deferred_pages: [],
      message: stepMessage,
      last_heartbeat_at: null,
    });
  }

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
    updated_at:
      typeof raw.updated_at === "string"
        ? raw.updated_at
        : typeof raw.started_at === "string"
          ? raw.started_at
          : undefined,
    progress: inferredProgress,
    usage: inferredUsage,
    units,
    source_ids: [...new Set(sourceIds)],
    queued_retry_recoverable: raw.queued_retry_recoverable === true,
    retry_of: typeof raw.retry_of === "string" ? raw.retry_of : null,
    summary: inferredSummary,
  };
}
