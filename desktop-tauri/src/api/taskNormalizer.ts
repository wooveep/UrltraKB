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

  const sourceId = String(
    rawUnit.source_id ??
      firstImportUnit?.source_id ??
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
  const stage =
    normalizePipelineStage(rawUnit.stage) ??
    normalizePipelineStage(lastCompletedStage) ??
    fallbackStage;

  const message =
    typeof rawUnit.message === "string"
      ? rawUnit.message
      : typeof rawUnit.error === "string"
        ? rawUnit.error
        : typeof firstImportUnit?.message === "string"
          ? firstImportUnit.message
          : null;

  const inputPath =
    typeof rawUnit.input_path === "string" ? rawUnit.input_path : (firstResource ?? null);

  return {
    source_id: sourceId,
    name,
    input_path: inputPath,
    stage,
    status,
    progress: (rawUnit.progress as RuntimeTaskUnit["progress"]) ?? null,
    usage: (rawUnit.usage as RuntimeTaskUnit["usage"]) ?? null,
    diagnostics: Array.isArray(rawUnit.diagnostics)
      ? (rawUnit.diagnostics as DiagnosticItem[])
      : [],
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
    usage: (raw.usage as RuntimeTaskDetail["usage"]) ?? null,
    units,
    summary: inferredSummary,
  };
}
