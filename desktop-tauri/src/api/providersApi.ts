import { apiClient } from "./client";
import type {
  ModelDiscoverPayload,
  ModelProvidersResponse,
  ProviderModelEntry,
  ProviderUpsertPayload,
} from "./providerTypes";

export const providersApi = {
  listProviders(kb?: string): Promise<ModelProvidersResponse> {
    return apiClient.requestJson<ModelProvidersResponse>("GET", "/api/v1/connections/providers", {
      query: { kb },
    });
  },

  upsertProvider(
    providerId: string,
    payload: ProviderUpsertPayload,
  ): Promise<ModelProvidersResponse> {
    return apiClient.requestJson<ModelProvidersResponse>(
      "PUT",
      `/api/v1/connections/providers/${encodeURIComponent(providerId)}`,
      { body: payload },
    );
  },

  deleteProvider(providerId: string): Promise<ModelProvidersResponse> {
    return apiClient.requestJson<ModelProvidersResponse>(
      "DELETE",
      `/api/v1/connections/providers/${encodeURIComponent(providerId)}`,
    );
  },

  activateProvider(providerId: string, modelId?: string): Promise<ModelProvidersResponse> {
    return apiClient.requestJson<ModelProvidersResponse>(
      "POST",
      "/api/v1/connections/providers/activate",
      {
        body: {
          provider_id: providerId,
          ...(modelId ? { model_id: modelId } : {}),
        },
      },
    );
  },

  discoverModels(payload: ModelDiscoverPayload): Promise<{ models: ProviderModelEntry[] }> {
    return apiClient.requestJson<{ models: ProviderModelEntry[] }>(
      "POST",
      "/api/v1/connections/models/discover",
      { body: payload },
    );
  },
};
