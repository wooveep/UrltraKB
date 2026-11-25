import type { ApiProtocol, BuiltinProviderCatalogItem } from "../../api/providerTypes";
import type { SelectOption } from "../ui";

export const PROVIDER_ROUTE_PATTERN = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;

export const PROTOCOL_OPTIONS: SelectOption[] = [
  {
    value: "openai-completions",
    label: "OpenAI Chat Completions",
    description: "兼容 OpenAI /v1/chat/completions 的主流中转站与网关",
  },
  {
    value: "openai-responses",
    label: "OpenAI Responses",
    description: "兼容 OpenAI Responses API 协议端点",
  },
  {
    value: "anthropic-messages",
    label: "Anthropic Messages",
    description: "兼容 Claude /v1/messages 协议端点",
  },
  {
    value: "google-generative-ai",
    label: "Gemini API",
    description: "兼容 Google Generative Language /v1beta 协议",
  },
];

export const PROTOCOL_PLACEHOLDERS: Record<ApiProtocol, string> = {
  "openai-completions": "https://gateway.example.com/v1",
  "openai-responses": "https://gateway.example.com/v1",
  "anthropic-messages": "https://gateway.example.com",
  "google-generative-ai": "https://gateway.example.com/v1beta",
};

export function getProtocolLabel(protocol: ApiProtocol): string {
  return PROTOCOL_OPTIONS.find((opt) => opt.value === protocol)?.label ?? protocol;
}

export function isValidHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw.trim());
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export function formatCapacity(value?: number | null): string {
  if (!value || !Number.isFinite(value) || value <= 0) return "";
  if (value % 1_000_000 === 0) return `${value / 1_000_000}M`;
  if (value % 1_000 === 0 && value >= 10_000) return `${value / 1_000}K`;
  return String(value);
}

/**
 * Parse human-friendly token counts like `128K`, `256k`, `1M`, or `131072`.
 * Returns `null` when empty, `undefined` when invalid.
 */
export function parseCapacity(raw: string): number | null | undefined {
  const trimmed = raw.trim().toUpperCase();
  if (!trimmed) return null;
  const match = /^(\d+(?:\.\d+)?)\s*([KM])?$/.exec(trimmed);
  if (!match) return undefined;
  const num = Number(match[1]);
  if (!Number.isFinite(num) || num <= 0) return undefined;
  const suffix = match[2];
  if (suffix === "M") return Math.round(num * 1_000_000);
  if (suffix === "K") return Math.round(num * 1_000);
  return Math.round(num);
}

export function buildLiteLlmModelId(
  providerId: string,
  modelId: string,
  protocol: ApiProtocol,
  baseUrl?: string,
): string {
  const cleaned = modelId.trim();
  if (!cleaned) return "";
  if (cleaned.includes("/")) return cleaned;
  if (providerId === "ollama") return `ollama/${cleaned}`;
  if (providerId === "deepseek" && (!baseUrl || baseUrl.toLowerCase().includes("deepseek.com"))) {
    return `deepseek/${cleaned}`;
  }
  if (protocol === "anthropic-messages") return `anthropic/${cleaned}`;
  if (protocol === "google-generative-ai") return `gemini/${cleaned}`;
  return `openai/${cleaned}`;
}

export const FALLBACK_CATALOG: BuiltinProviderCatalogItem[] = [
  {
    id: "deepseek",
    display_name: "DeepSeek",
    api_protocol: "openai-completions",
    default_base_url: "https://api.deepseek.com/v1",
    key_required: true,
    env_hints: ["DEEPSEEK_API_KEY"],
    default_models: [
      { id: "deepseek-chat", name: "DeepSeek Chat", context_window: 128000, max_tokens: 8192, input_types: ["text"] },
      { id: "deepseek-reasoner", name: "DeepSeek Reasoner", context_window: 128000, max_tokens: 64000, input_types: ["text"] },
    ],
  },
  {
    id: "openai",
    display_name: "OpenAI",
    api_protocol: "openai-completions",
    default_base_url: "https://api.openai.com/v1",
    key_required: true,
    env_hints: ["OPENAI_API_KEY"],
    default_models: [
      { id: "gpt-4.1-mini", name: "GPT-4.1 mini", context_window: 1000000, max_tokens: 32768, input_types: ["text", "image"] },
      { id: "gpt-4.1", name: "GPT-4.1", context_window: 1000000, max_tokens: 32768, input_types: ["text", "image"] },
      { id: "o4-mini", name: "o4-mini", context_window: 200000, max_tokens: 100000, input_types: ["text", "image"] },
    ],
  },
  {
    id: "anthropic",
    display_name: "Anthropic",
    api_protocol: "anthropic-messages",
    default_base_url: "https://api.anthropic.com",
    key_required: true,
    env_hints: ["ANTHROPIC_API_KEY"],
    default_models: [
      { id: "claude-sonnet-4-20250514", name: "Claude Sonnet 4", context_window: 200000, max_tokens: 64000, input_types: ["text", "image"] },
    ],
  },
  {
    id: "gemini",
    display_name: "Google Gemini",
    api_protocol: "google-generative-ai",
    default_base_url: "https://generativelanguage.googleapis.com/v1beta",
    key_required: true,
    env_hints: ["GEMINI_API_KEY"],
    default_models: [
      { id: "gemini-2.5-flash", name: "Gemini 2.5 Flash", context_window: 1000000, max_tokens: 65536, input_types: ["text", "image"] },
    ],
  },
  {
    id: "qwen",
    display_name: "通义千问",
    api_protocol: "openai-completions",
    default_base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    key_required: true,
    env_hints: ["DASHSCOPE_API_KEY"],
    default_models: [
      { id: "qwen-plus", name: "Qwen Plus", context_window: 131072, max_tokens: 16384, input_types: ["text"] },
      { id: "qwen-max", name: "Qwen Max", context_window: 131072, max_tokens: 16384, input_types: ["text"] },
    ],
  },
  {
    id: "kimi",
    display_name: "Kimi (Moonshot)",
    api_protocol: "openai-completions",
    default_base_url: "https://api.moonshot.cn/v1",
    key_required: true,
    env_hints: ["MOONSHOT_API_KEY"],
    default_models: [
      { id: "kimi-k2-0711-preview", name: "Kimi K2", context_window: 128000, max_tokens: 16384, input_types: ["text"] },
    ],
  },
  {
    id: "zhipu",
    display_name: "智谱 GLM",
    api_protocol: "openai-completions",
    default_base_url: "https://open.bigmodel.cn/api/paas/v4",
    key_required: true,
    env_hints: ["ZHIPUAI_API_KEY"],
    default_models: [
      { id: "glm-4.5", name: "GLM-4.5", context_window: 128000, max_tokens: 16384, input_types: ["text"] },
    ],
  },
  {
    id: "ollama",
    display_name: "Ollama 本地",
    api_protocol: "openai-completions",
    default_base_url: "http://127.0.0.1:11434/v1",
    key_required: false,
    env_hints: [],
    default_models: [
      { id: "qwen2.5:14b", name: "Qwen 2.5 14B", context_window: 32768, max_tokens: 8192, input_types: ["text"] },
    ],
  },
];
