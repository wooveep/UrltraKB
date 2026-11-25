export type ApiProtocol =
  | "openai-completions"
  | "openai-responses"
  | "anthropic-messages"
  | "google-generative-ai";

export type ModelInputType = "text" | "image";

export interface ProviderModelEntry {
  id: string;
  name?: string | null;
  context_window?: number | null;
  max_tokens?: number | null;
  input_types?: ModelInputType[];
}

export interface ModelProviderRecord {
  id: string;
  display_name: string;
  declared: boolean;
  api_protocol: ApiProtocol;
  base_url: string;
  default_base_url?: string | null;
  key_required: boolean;
  has_api_key: boolean;
  masked_api_key?: string | null;
  models: ProviderModelEntry[];
  active_model: string;
  is_active: boolean;
  removable: boolean;
  legacy_inferred?: boolean;
}

export interface BuiltinProviderCatalogItem {
  id: string;
  display_name: string;
  api_protocol: ApiProtocol;
  default_base_url: string;
  key_required: boolean;
  env_hints: string[];
  default_models: ProviderModelEntry[];
}

export interface ModelProvidersResponse {
  active_provider: string | null;
  active_model: string | null;
  effective_model: string | null;
  providers: ModelProviderRecord[];
  catalog: BuiltinProviderCatalogItem[];
  protocols: ApiProtocol[];
}

export interface ProviderUpsertPayload {
  display_name?: string;
  declared?: boolean;
  api_protocol: ApiProtocol;
  base_url?: string;
  models?: ProviderModelEntry[];
  api_key?: string;
  clear_api_key?: boolean;
  active_model?: string;
  set_active?: boolean;
}

export interface ModelDiscoverPayload {
  provider_id?: string;
  base_url?: string;
  api_protocol?: ApiProtocol;
  api_key?: string;
  timeout?: number;
}
