/**
 * Actionable Chinese error formatter for common API, authentication, Sidecar, storage, and KB failures.
 */

export type RecoveryActionKind =
  | "open_settings"
  | "restart_sidecar"
  | "create_kb"
  | "repair_kb"
  | "retry";

export interface FriendlyErrorInfo {
  title: string;
  description: string;
  action?: RecoveryActionKind;
  actionLabel?: string;
  code?: string;
  rawDetail?: string;
}

interface ErrorLike {
  status?: number;
  detail?: string;
  message?: string;
  code?: string;
}

export function formatFriendlyError(
  error: unknown,
  context?: { activeKb?: string; sidecarOnline?: boolean },
): FriendlyErrorInfo {
  const errObj = (error && typeof error === "object" ? error : {}) as ErrorLike;
  const status = typeof errObj.status === "number" ? errObj.status : undefined;
  const code = typeof errObj.code === "string" && errObj.code.trim() ? errObj.code.trim() : undefined;
  const rawDetail =
    typeof errObj.detail === "string"
      ? errObj.detail
      : typeof errObj.message === "string"
        ? errObj.message
        : error != null
          ? String(error)
          : "";
  const lower = `${code ?? ""} ${rawDetail}`.toLowerCase();

  if (context && !context.activeKb) {
    return {
      title: "尚未选择知识库",
      description: "请先选择一个本地文件夹创建或打开知识库，再开始对话与导入。",
      action: "create_kb",
      actionLabel: "选择文件夹创建/打开",
    };
  }

  if (
    lower.includes("storageformaterror") ||
    lower.includes("wal coordination") ||
    lower.includes("restore a verified backup") ||
    lower.includes("missing_wal_shm") ||
    lower.includes("recoveryrequired") ||
    lower.includes("needs recovery") ||
    lower.includes("database disk image is malformed")
  ) {
    return {
      title: "知识库存储协调文件缺失，需要安全恢复",
      description:
        "检测到当前知识库缺少 SQLite WAL 协调文件或处于待恢复状态，无法继续读写。点击右侧按钮即可打开体检工具并一键安全重建。",
      action: "repair_kb",
      actionLabel: "一键体检并恢复",
      code: code ?? "StorageFormatError",
      rawDetail: rawDetail || undefined,
    };
  }

  if (
    context?.sidecarOnline === false ||
    lower.includes("failed to fetch") ||
    lower.includes("networkerror") ||
    lower.includes("econnrefused") ||
    lower.includes("load failed") ||
    lower.includes("sidecar") ||
    lower.includes("127.0.0.1:0")
  ) {
    return {
      title: "本地引擎 (Sidecar) 暂未就绪或已离线",
      description: "请点击右侧按钮重新拉起本地后端进程；若正在冷启动，稍等片刻即可自动重连。",
      action: "restart_sidecar",
      actionLabel: "重启并重连引擎",
      code,
      rawDetail: rawDetail || undefined,
    };
  }

  if (
    status === 401 ||
    lower.includes("unauthorized") ||
    lower.includes("invalid api key") ||
    lower.includes("authentication") ||
    lower.includes("api_key") ||
    lower.includes("api key") ||
    lower.includes("未配置密钥") ||
    lower.includes("missing credentials") ||
    lower.includes("connectionrequired")
  ) {
    return {
      title: "模型鉴权失败或尚未配置 API Key",
      description: "请检查当前模型供应商的 API Key、Base URL 是否填写正确，或切换为本地 Ollama。",
      action: "open_settings",
      actionLabel: "前往模型设置",
      code,
      rawDetail: rawDetail || undefined,
    };
  }

  if (
    lower.includes("apiconnectionerror") ||
    lower.includes("connecterror") ||
    lower.includes("connection error") ||
    lower.includes("name or service not known") ||
    lower.includes("nodename nor servname")
  ) {
    return {
      title: "无法连接到上游模型接口",
      description: "请检查模型供应商的 API 地址、网络代理或自定义网关是否可正常访问。",
      action: "open_settings",
      actionLabel: "检查模型配置",
      code,
      rawDetail: rawDetail || undefined,
    };
  }

  if (
    lower.includes("timeout") ||
    lower.includes("timed out") ||
    lower.includes("deadline") ||
    lower.includes("apitimeouterror")
  ) {
    return {
      title: "模型请求响应超时",
      description: "上游模型响应时间过长，请稍后重试，或在输入框左下角切换响应更快的模型。",
      action: "retry",
      actionLabel: "立即重试",
      code,
      rawDetail: rawDetail || undefined,
    };
  }

  if (
    lower.includes("contextcapacityerror") ||
    lower.includes("context_length_exceeded") ||
    lower.includes("maximum context length")
  ) {
    return {
      title: "超出当前模型上下文窗口限制",
      description: rawDetail || "当前会话或检索上下文过长，建议新建对话或聚焦单个文档后提问。",
      action: "retry",
      actionLabel: "重试提问",
      code: code ?? "ContextCapacityError",
      rawDetail: rawDetail || undefined,
    };
  }

  if (status === 404 && (lower.includes("kb") || lower.includes("knowledge base"))) {
    return {
      title: "未找到对应知识库目录",
      description: "目标知识库可能已移动或移除，请重新选择或挂载本地目录。",
      action: "create_kb",
      actionLabel: "重新挂载目录",
      code,
      rawDetail: rawDetail || undefined,
    };
  }

  if (status === 400) {
    return {
      title: "请求参数或模型配置有误 (HTTP 400)",
      description: rawDetail || "请检查模型标识格式（如 deepseek/deepseek-chat）及接口地址是否正确。",
      action: "open_settings",
      actionLabel: "检查模型配置",
      code,
      rawDetail: rawDetail || undefined,
    };
  }

  if (status === 429 || lower.includes("rate limit")) {
    return {
      title: "模型服务请求频率受限 (HTTP 429)",
      description: "供应商接口触发了限流，请稍候片刻后重试。",
      action: "retry",
      actionLabel: "立即重试",
      code,
      rawDetail: rawDetail || undefined,
    };
  }

  if (status && status >= 500) {
    return {
      title: `后端处理异常 (HTTP ${status})`,
      description: rawDetail || "请稍后重试，或在配置中心测试模型连通性。",
      action: "retry",
      actionLabel: "重试请求",
      code,
      rawDetail: rawDetail || undefined,
    };
  }

  return {
    title: "操作未能完成",
    description: rawDetail || "请检查网络或本地配置后重试。",
    action: "retry",
    actionLabel: "重试",
    code,
    rawDetail: rawDetail || undefined,
  };
}
